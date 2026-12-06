#!/usr/bin/env bash
# Build and deploy the Commander, then point the Telegram bot at it. Re-run after code changes.
#   EVAL_MODE=true deploy/commander-deploy.sh    # enable the eval approver for harness runs
set -euo pipefail
cd "$(dirname "$0")/.."
source deploy/commander.env
EVAL_MODE=${EVAL_MODE:-false}
SA="commander-sa@${GCP_PROJECT}.iam.gserviceaccount.com"
TAG=$(git rev-parse --short HEAD 2>/dev/null || date +%s)
IMAGE="${GCP_REGION}-docker.pkg.dev/${GCP_PROJECT}/${REPO}/commander:${TAG}"

gcloud builds submit . --project "$GCP_PROJECT" --config commander/cloudbuild.yaml --substitutions=_IMAGE="$IMAGE"

INV_URL=$(gcloud run services describe "$INVESTIGATOR_SERVICE" --project "$GCP_PROJECT" --region "$GCP_REGION" \
          --format 'value(status.url)' 2>/dev/null || true)
if [ -n "$INV_URL" ]; then
  gcloud run services add-iam-policy-binding "$INVESTIGATOR_SERVICE" --project "$GCP_PROJECT" --region "$GCP_REGION" \
    --member "serviceAccount:$SA" --role roles/run.invoker >/dev/null
else
  echo "WARNING: $INVESTIGATOR_SERVICE not found; the Commander will deploy but every incident escalates until it exists."
fi

# ^;^ switches gcloud's list separator to ; because APPROVER_CHAT_IDS contains commas.
gcloud run deploy pp-commander --project "$GCP_PROJECT" --region "$GCP_REGION" --image "$IMAGE" \
  --service-account "$SA" --allow-unauthenticated --no-cpu-throttling \
  --min-instances 1 --max-instances 1 --memory 1Gi --timeout 900 \
  --set-env-vars "^;^STORE_BACKEND=firestore;CHECKPOINTER=${CHECKPOINTER};GCP_PROJECT=${GCP_PROJECT};GCP_REGION=${GCP_REGION};PAGERPILOT_PLATFORM=gcp;VICTIM_IMAGE=${VICTIM_IMAGE};VICTIM_SA=${VICTIM_SA};INVESTIGATOR_URL=${INV_URL:-http://unset}/;INVESTIGATOR_CLOUD_RUN_AUTH=true;COMMANDER_PLANNER=nim;APPROVER_CHAT_IDS=${APPROVER_CHAT_IDS};EVAL_MODE=${EVAL_MODE};VERIFY_WINDOW_S=30" \
  --set-secrets "NVIDIA_API_KEY=NVIDIA_API_KEY:latest,INVESTIGATOR_TOKEN=INVESTIGATOR_TOKEN:latest,FAULT_TOKEN=FAULT_TOKEN:latest,TELEGRAM_BOT_TOKEN=TELEGRAM_BOT_TOKEN:latest,TELEGRAM_WEBHOOK_SECRET=TELEGRAM_WEBHOOK_SECRET:latest,APPROVAL_HMAC_SECRET=APPROVAL_HMAC_SECRET:latest,ALERT_TOKEN=ALERT_TOKEN:latest,EVAL_TOKEN=EVAL_TOKEN:latest"

CMD_URL=$(gcloud run services describe pp-commander --project "$GCP_PROJECT" --region "$GCP_REGION" --format 'value(status.url)')
curl -fsS "${CMD_URL}/health" >/dev/null && echo "commander healthy: $CMD_URL"

# Telegram delivers button taps to this webhook, with our secret in a header.
TG=$(gcloud secrets versions access latest --secret TELEGRAM_BOT_TOKEN --project "$GCP_PROJECT")
WH=$(gcloud secrets versions access latest --secret TELEGRAM_WEBHOOK_SECRET --project "$GCP_PROJECT")
curl -fsS "https://api.telegram.org/bot${TG}/setWebhook" --data-urlencode "url=${CMD_URL}/telegram/webhook" \
  --data-urlencode "secret_token=${WH}" --data-urlencode 'allowed_updates=["callback_query"]' | grep -q '"ok":true' \
  && echo "telegram webhook set"
unset TG WH
echo
echo "Point the monitor at it:  COMMANDER_URL=$CMD_URL ALERT_TOKEN=\$(gcloud secrets versions access latest --secret ALERT_TOKEN)"
