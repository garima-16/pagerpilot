#!/usr/bin/env bash
# One-time setup for the Commander in the shared project. Safe to re-run.
# Run in Cloud Shell (bash + gcloud, already signed in) or Git Bash / WSL on Windows.
#
# Least privilege for commander-sa (what the guarded executor can do in GCP):
#   run.developer       on pp-frontend, pp-orders, pp-inventory only (the services it may fix)
#   run.viewer          project-wide, read-only (gcloud lists revisions for rollback checks)
#   serviceAccountUser  on victim-sa only (new revisions run as victim-sa)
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

# Secrets. Shared values (same as Garima's) are asked for if missing; Commander-only
# values are generated. Nothing is printed or written to disk.
ask() {  # name, prompt
  if ! gcloud secrets describe "$1" >/dev/null 2>&1; then
    read -rsp "$2: " v; echo
    printf '%s' "$v" | gcloud secrets create "$1" --data-file=- --replication-policy=automatic >/dev/null
  fi
}
gen() {  # name (random hex; Telegram allows [A-Za-z0-9_-] in webhook secrets)
  if ! gcloud secrets describe "$1" >/dev/null 2>&1; then
    openssl rand -hex 32 | tr -d '\n' | gcloud secrets create "$1" --data-file=- --replication-policy=automatic >/dev/null
  fi
}
ask nvidia-api-key        "NVIDIA_API_KEY (same as the Investigator's)"
ask investigator-token    "INVESTIGATOR_TOKEN (the Investigator's bearer token)"
ask fault-token           "FAULT_TOKEN (MUST equal the one the pp-* services were deployed with)"
ask telegram-bot-token    "Telegram bot token from @BotFather"
gen telegram-webhook-secret
gen approval-hmac-secret
gen alert-token
gen eval-token
for s in nvidia-api-key investigator-token fault-token telegram-bot-token telegram-webhook-secret \
         approval-hmac-secret alert-token eval-token; do
  gcloud secrets add-iam-policy-binding "$s" --member "serviceAccount:$SA" \
    --role roles/secretmanager.secretAccessor >/dev/null
done
echo "setup done: commander-sa, Firestore, IAM, secrets"
