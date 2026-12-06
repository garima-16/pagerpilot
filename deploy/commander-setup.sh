#!/usr/bin/env bash
# One-time setup for the Commander in the shared project. Safe to re-run.
# Run in Cloud Shell (bash + gcloud, already signed in) or Git Bash / WSL on Windows.
#
# Least privilege for commander-sa (what the guarded executor can do in GCP):
#   run.developer       on pp-frontend, pp-orders, pp-inventory only (the services it may fix)
#   run.viewer          project-wide, read-only (gcloud lists revisions for rollback checks)
#   serviceAccountUser  on victim-sa only (new revisions run as victim-sa)
#   artifactregistry.reader on the pagerpilot image repo only (updates pull the pp-* image)
#   datastore.user      Firestore: memory, approval tokens, LangGraph checkpoints
#   run.invoker         on the Investigator only (granted in commander-deploy.sh)
#   secretAccessor      on the Commander's own secrets only
set -euo pipefail
cd "$(dirname "$0")/.."
source deploy/commander.env
gcloud config set project "$GCP_PROJECT"
SA="commander-sa@${GCP_PROJECT}.iam.gserviceaccount.com"

gcloud services enable run.googleapis.com firestore.googleapis.com secretmanager.googleapis.com \
  cloudbuild.googleapis.com artifactregistry.googleapis.com

if ! gcloud firestore databases describe --database="(default)" >/dev/null 2>&1; then
  gcloud firestore databases create --location="$GCP_REGION" --type=firestore-native
fi
# Indexes for memory.py queries (errors if they already exist; that is fine)
gcloud firestore indexes composite create --collection-group=incidents \
  --field-config field-path=service,order=ascending --field-config field-path=signal,order=ascending \
  --field-config field-path=state,order=ascending --field-config field-path=finished_at,order=descending \
  --async 2>/dev/null || true
gcloud firestore indexes composite create --collection-group=incidents \
  --field-config field-path=state,order=ascending --field-config field-path=started_at,order=ascending \
  --async 2>/dev/null || true

gcloud iam service-accounts describe "$SA" >/dev/null 2>&1 || \
  gcloud iam service-accounts create commander-sa --display-name "PagerPilot Commander"

gcloud projects add-iam-policy-binding "$GCP_PROJECT" --member "serviceAccount:$SA" \
  --role roles/datastore.user --condition=None >/dev/null
gcloud projects add-iam-policy-binding "$GCP_PROJECT" --member "serviceAccount:$SA" \
  --role roles/run.viewer --condition=None >/dev/null
gcloud iam service-accounts add-iam-policy-binding "$VICTIM_SA" \
  --member "serviceAccount:$SA" --role roles/iam.serviceAccountUser >/dev/null
for svc in pp-frontend pp-orders pp-inventory; do
  gcloud run services add-iam-policy-binding "$svc" --region "$GCP_REGION" \
    --member "serviceAccount:$SA" --role roles/run.developer >/dev/null
done
# Updates re-resolve the pp-* image, so the deployer needs to read it (this repo only).
gcloud artifacts repositories add-iam-policy-binding "$REPO" --location "$GCP_REGION" \
  --member "serviceAccount:$SA" --role roles/artifactregistry.reader >/dev/null

# Secrets already exist in the project under the team's names (created with the other
# services). Check them and give commander-sa read access to the ones it needs.
SECRETS="NVIDIA_API_KEY INVESTIGATOR_TOKEN FAULT_TOKEN TELEGRAM_BOT_TOKEN TELEGRAM_WEBHOOK_SECRET APPROVAL_HMAC_SECRET ALERT_TOKEN EVAL_TOKEN"
for s in $SECRETS; do
  if ! gcloud secrets describe "$s" >/dev/null 2>&1; then
    echo "missing secret $s: create it first (gcloud secrets create $s --data-file=-)"; exit 1
  fi
  gcloud secrets add-iam-policy-binding "$s" --member "serviceAccount:$SA" \
    --role roles/secretmanager.secretAccessor >/dev/null
done
echo "setup done: commander-sa, Firestore, IAM, secrets"
