# Deploying to Google Cloud

Project `pagerpilot-csci599`, region `us-central1`.

```bash
deploy/gcp.sh                 # everything; safe to re-run
deploy/gcp.sh investigator    # rebuild and redeploy only the Investigator
deploy/gcp.sh secrets         # sync secrets from .env and grant access
python -m deploy.cloud_check  # break pp-orders, ask the cloud Investigator, reset
```

`gcp.sh` reads secrets from `pagerpilot/.env` and puts them in Secret Manager.
It never prints them, and `.gcloudignore` keeps `.env` out of Cloud Build
uploads. A secret that is missing from `.env` (`INVESTIGATOR_TOKEN`,
`FAULT_TOKEN`, `ALERT_TOKEN`) is generated and written back to `.env`.

## What runs where

| Service | Access | Runs as | Can do |
|---|---|---|---|
| `pp-frontend`, `pp-orders`, `pp-inventory` | public (demo shop) | `victim-sa` | nothing |
| `pp-investigator` | private: `run.invoker` + `INVESTIGATOR_TOKEN` | `investigator-sa` | read logs, read revisions |
| `pp-commander` (Anton) | Telegram webhook + alert token | `commander-sa` | call the Investigator, change pp-* services |

The `/_fault/*` endpoints on the demo services need `FAULT_TOKEN`, a random
value, not the local default.

## Calling the Investigator

Two credentials, in two headers:

- `X-Serverless-Authorization: Bearer <Google ID token>` (Cloud Run checks it).
  The caller needs `run.invoker`: `commander-sa` and the deploying user have it.
- `Authorization: Bearer <INVESTIGATOR_TOKEN>` (the A2A server checks it).

`commander/investigator_client.py` does both when `INVESTIGATOR_CLOUD_RUN_AUTH=true`.

## For the Commander (Anton)

`gcp.sh` already made `commander-sa`. It can read these secrets (use these
exact names): `NVIDIA_API_KEY`, `INVESTIGATOR_TOKEN`, `TELEGRAM_BOT_TOKEN`,
`TELEGRAM_WEBHOOK_SECRET`, `APPROVAL_HMAC_SECRET`, `ALERT_TOKEN`,
`FAULT_TOKEN` (the value the pp-* services run with) and `EVAL_TOKEN`. It also has
`run.invoker` on `pp-investigator`. Still to add when deploying the Commander:
`roles/run.developer` on the three `pp-*` services, `iam.serviceAccountUser`
on `victim-sa`, and `roles/datastore.user` if memory uses Firestore.

## Checked on 2026-12-05

| Fault | Diagnosis | Action | Time |
|---|---|---|---|
| bad_env_var on orders | bad_env_var@orders, 0.95 | set DB_URL to db.internal | 15.1 s |
| bad_revision on orders | bad_revision@orders, 0.97 | roll back to the previous Cloud Run revision | 22.6 s |

Evidence IDs are Cloud Logging insert IDs. On Cloud Run the Investigator also
reads revisions from the Cloud Run API, so a rollback to a revision whose
startup log line is older than the log window is still accepted by the guard.
