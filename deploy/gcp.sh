#!/usr/bin/env bash
# Deploy PagerPilot's demo services and the Investigator to Cloud Run.
#
#   deploy/gcp.sh            # everything (safe to re-run; each step skips what exists)
#   deploy/gcp.sh investigator   # only rebuild and redeploy the Investigator
#   deploy/gcp.sh secrets        # only sync secrets from .env and grant access
#
# Needs: gcloud signed in as a project owner, and pagerpilot/.env holding
# NVIDIA_API_KEY and the Telegram values. Secrets go to Secret Manager; they
# are never printed, baked into an image or uploaded with the source
# (.gcloudignore excludes .env).
#
# The Commander (Anton) is deployed separately; this script prepares what it
# needs from this side: commander-sa, its secrets, and run.invoker on the
# Investigator.
set -euo pipefail

PROJECT=${GCP_PROJECT:-pagerpilot-csci599}
REGION=${GCP_REGION:-us-central1}
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ENV_FILE=${ENV_FILE:-$ROOT/.env}
REPO=$REGION-docker.pkg.dev/$PROJECT/pagerpilot
PY=${PYTHON:-python3}
ONLY=${1:-all}

INV_SA=investigator-sa@$PROJECT.iam.gserviceaccount.com
CMD_SA=commander-sa@$PROJECT.iam.gserviceaccount.com
VIC_SA=victim-sa@$PROJECT.iam.gserviceaccount.com

step() { printf '\n== %s\n' "$*"; }
g() { gcloud --project "$PROJECT" --quiet "$@"; }
envval() { grep -E "^$1=" "$ENV_FILE" | tail -1 | cut -d= -f2- | tr -d '"'"'"' \r'; }

ensure_env() {  # generate a random value for a missing secret, keep it in .env
  if [ -z "$(envval "$1")" ]; then
    printf '%s=%s\n' "$1" "$(openssl rand -hex 24)" >> "$ENV_FILE"
    echo "   generated $1 (saved in .env)"
  fi
}

put_secret() {  # create the secret, or add a version only if the value changed
  local name=$1 val
  val=$(envval "$name")
  [ -n "$val" ] || { echo "   $name missing in .env, skipped"; return; }
  if ! g secrets describe "$name" >/dev/null 2>&1; then
    printf '%s' "$val" | g secrets create "$name" --replication-policy=automatic --data-file=- >/dev/null
    echo "   $name created"
  elif [ "$(g secrets versions access latest --secret "$name" 2>/dev/null)" != "$val" ]; then
    printf '%s' "$val" | g secrets versions add "$name" --data-file=- >/dev/null
    echo "   $name updated"
  else
    echo "   $name unchanged"
  fi
}

grant_secret() {  # grant_secret SECRET SA
  g secrets add-iam-policy-binding "$1" --member "serviceAccount:$2" \
    --role roles/secretmanager.secretAccessor >/dev/null
}

sync_secrets() {
  step "Secrets -> Secret Manager"
  ensure_env INVESTIGATOR_TOKEN
  ensure_env FAULT_TOKEN
  ensure_env ALERT_TOKEN
  ensure_env EVAL_TOKEN
  for s in $SECRETS; do put_secret "$s"; done
  grant_secret NVIDIA_API_KEY "$INV_SA"
  grant_secret INVESTIGATOR_TOKEN "$INV_SA"
  # The Commander reads all of them. FAULT_TOKEN must equal the value the pp-*
  # services run with: its fixes redeploy them through victim/infra.py.
  for s in $SECRETS; do
    g secrets describe "$s" >/dev/null 2>&1 && grant_secret "$s" "$CMD_SA"
  done
}

SECRETS="NVIDIA_API_KEY INVESTIGATOR_TOKEN TELEGRAM_BOT_TOKEN TELEGRAM_WEBHOOK_SECRET APPROVAL_HMAC_SECRET ALERT_TOKEN FAULT_TOKEN EVAL_TOKEN"

if [ "$ONLY" = secrets ]; then
  sync_secrets
  exit 0
fi

if [ "$ONLY" = all ]; then
  step "Artifact Registry repository"
  g artifacts repositories describe pagerpilot --location "$REGION" >/dev/null 2>&1 \
    || g artifacts repositories create pagerpilot --repository-format docker --location "$REGION"

  step "Service accounts (least privilege)"
  for sa in victim-sa investigator-sa commander-sa; do
    g iam service-accounts describe "$sa@$PROJECT.iam.gserviceaccount.com" >/dev/null 2>&1 \
      || g iam service-accounts create "$sa" --display-name "PagerPilot $sa"
  done
  # Investigator: read logs and revisions, nothing else.
  for role in roles/logging.viewer roles/run.viewer; do
    g projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$INV_SA" \
      --role "$role" --condition=None >/dev/null
  done

  sync_secrets

  step "Demo service images (good + broken)"
  g builds submit "$ROOT/victim" --config "$ROOT/victim/cloudbuild.yaml" \
    --substitutions "_REPO=$REPO" --region "$REGION"

  step "Demo services pp-inventory, pp-orders, pp-frontend"
  (cd "$ROOT" && PAGERPILOT_PLATFORM=gcp GCP_PROJECT="$PROJECT" GCP_REGION="$REGION" \
     VICTIM_IMAGE="$REPO/victim" VICTIM_SA="$VIC_SA" FAULT_TOKEN="$(envval FAULT_TOKEN)" \
     "$PY" -c "from victim.infra import get_platform; get_platform().reset_all()")
fi

step "Investigator image"
TAG=$(git -C "$ROOT" rev-parse --short HEAD)$(git -C "$ROOT" diff --quiet || echo -dirty)
g builds submit "$ROOT" --config "$ROOT/investigator/cloudbuild.yaml" \
  --substitutions "_IMAGE=$REPO/investigator:$TAG" --region "$REGION"

step "Investigator service pp-investigator (private)"
g run deploy pp-investigator --region "$REGION" --image "$REPO/investigator:$TAG" \
  --service-account "$INV_SA" --no-allow-unauthenticated \
  --set-secrets NVIDIA_API_KEY=NVIDIA_API_KEY:latest,INVESTIGATOR_TOKEN=INVESTIGATOR_TOKEN:latest \
  --set-env-vars "PAGERPILOT_PLATFORM=gcp,GCP_PROJECT=$PROJECT,GCP_REGION=$REGION" \
  --memory 1Gi --cpu 1 --timeout 300 --concurrency 4 --min-instances 0 --max-instances 2
for member in "serviceAccount:$CMD_SA" "user:$(gcloud config get-value account 2>/dev/null)"; do
  g run services add-iam-policy-binding pp-investigator --region "$REGION" \
    --member "$member" --role roles/run.invoker >/dev/null
done

URL=$(g run services describe pp-investigator --region "$REGION" --format 'value(status.url)')
step "Done"
echo "Investigator: $URL  (callers need run.invoker + INVESTIGATOR_TOKEN)"
for s in frontend orders inventory; do
  echo "pp-$s: $(g run services describe pp-$s --region "$REGION" --format 'value(status.url)' 2>/dev/null)"
done
