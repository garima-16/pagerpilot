# Demo system (victim)

Three services from one codebase: `frontend -> orders -> inventory`. A fault in
inventory shows up as 502s at the frontend, so the agent must trace it upstream.

## Run locally (no GCP needed)

From the repo root, with a venv that has `victim/requirements.txt`, `pydantic` and `pyyaml`:

```bash
python -m victim.faults reset                       # start all 3 healthy on :8081-8083
python -m victim.faults inject bad_env_var --service inventory
python -m victim.monitor watch --once               # traffic + alert to $COMMANDER_URL/alert
python -m victim.faults status                      # serving revision + config per service
python -m victim.smoke_test                         # break, wrong fix, right fix, for every fault
python -m victim.faults stop
```

Local logs (one JSON object per line, same shape as Cloud Logging) are in
`victim/.local/logs/<service>.log`.

## Faults and ground truth

| Fault | Fix (expected action) | Plausible wrong first fix |
|---|---|---|
| `bad_revision` | `rollback_revision` | `restart_service` |
| `bad_env_var` (orders, inventory) | `set_env_var DB_URL` (rollback also accepted) | none |
| `memory_leak` | `rollback_revision` | `set_memory_limit` (only delays the OOM) |
| `slow_dependency` | `restart_service` | `scale_instances` |
| `crash_loop` | `rollback_revision` | `restart_service` |

`python -m victim.smoke_test` checks every row: the fault breaks the frontend,
the wrong fix leaves it broken, the expected fix heals it.

## For the Commander's guarded executor

`victim/infra.py` exposes the five allowlisted actions on both platforms
(`PAGERPILOT_PLATFORM=local|gcp`): `rollback`, `set_env_var`, `set_memory_limit`,
`restart`, `scale`. The executor can call these instead of shelling out to gcloud.

## Deploy to Cloud Run

```bash
gcloud builds submit victim/ --config victim/cloudbuild.yaml \
  --substitutions=_REPO=$GCP_REGION-docker.pkg.dev/$GCP_PROJECT/pagerpilot
export PAGERPILOT_PLATFORM=gcp GCP_PROJECT=... GCP_REGION=us-central1 \
  VICTIM_IMAGE=$GCP_REGION-docker.pkg.dev/$GCP_PROJECT/pagerpilot/victim FAULT_TOKEN=...
python -m victim.faults reset
```

Services deploy with `max-instances=1` so `/metrics` describes the whole service.
