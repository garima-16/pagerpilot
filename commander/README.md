# Commander (Anton)

Receives the frontend alert, plans, asks the Investigator over A2A, proposes one fix,
waits for a human in Telegram, runs it through the guarded executor, verifies the live
system, re-plans if it is still broken, and remembers what worked.

```
load_memory -> plan -> investigate (A2A) -> propose -> approve (interrupt) -> execute -> verify -> revise -> ... -> remember
```

| File | What it does |
|---|---|
| `graph.py` | LangGraph loop. Self-correction follows the same rules as `evals/harness.py` StandInDriver: no improvement -> `failed_fixes`; improved but not healed -> `previous_fix`; rejected -> `rejections`. |
| `planner.py` | Ranks `RootCause` hypotheses (NIM via `investigator/llm.py`, heuristic fallback). |
| `investigator_client.py` | Calls `investigator/a2a_client.investigate_remote`; on Cloud Run adds a Google ID token in `X-Serverless-Authorization`. |
| `executor.py` | The only code that changes the system. Typed actions, live-state param checks (`ENV_ALLOWLIST`, real revisions, bounds), single-use HMAC approval tokens bound to the action hash, rate caps. Calls `victim/infra.py`. |
| `approvals.py` | Telegram message with Approve / Reject buttons. |
| `memory.py` | Firestore (or local JSON) incidents, tokens, action log; `PastIncident` records for the Investigator; LangGraph checkpointer. |
| `main.py` | `POST /alert`, `POST /telegram/webhook`, `POST /eval/approve` (EVAL_MODE only), `GET /incidents/{id}` (needs `X-Alert-Token`, like `/alert`). |

## Run locally

```bash
pip install -r commander/requirements.txt -r victim/requirements.txt pyyaml pytest
python -m pytest -q tests/test_commander_guards.py     # 20 guardrail tests
python -m tests.e2e_commander                          # real victim + A2A server, scripted Investigator (~6 min)

# with the real Investigator (needs NIM_API_KEY in .env and the index built):
INVESTIGATOR_TOKEN=dev python -m investigator.a2a_server --port 8090 &
INVESTIGATOR_URL=http://127.0.0.1:8090/ INVESTIGATOR_TOKEN=dev EVAL_MODE=true \
  uvicorn commander.main:app --port 8095 &
python -m evals.harness --driver commander --config full --runs 1
```

## Settings

`INVESTIGATOR_URL`, `INVESTIGATOR_TOKEN`, `INVESTIGATOR_CLOUD_RUN_AUTH` (true on Cloud Run),
`COMMANDER_PLANNER` (nim | heuristic), `STORE_BACKEND` (firestore | local), `CHECKPOINTER` (firestore | memory),
`GCP_PROJECT`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_WEBHOOK_SECRET`, `APPROVER_CHAT_IDS`, `APPROVAL_HMAC_SECRET`,
`ALERT_TOKEN`, `EVAL_MODE`, `EVAL_TOKEN`, `MAX_ATTEMPTS`, `VERIFY_WINDOW_S`.
Ablations for the eval: `DISABLE_MEMORY=true`, `MAX_ROUNDS_OVERRIDE=1`, `MAX_ATTEMPTS=1`.

On Cloud Run: `--no-cpu-throttling` (the graph keeps running after the HTTP response),
`--max-instances 1`, `PAGERPILOT_PLATFORM=gcp`, and the executor's limits come from
commander-sa's IAM (run.developer on the `pp-*` services only).

## Deploy to Cloud Run (project pagerpilot-csci599)

Use **Cloud Shell** (console.cloud.google.com, the `>_` button: bash and gcloud, already signed in),
or Git Bash / WSL on Windows. The pp-* victim services must already be deployed.

```bash
git clone https://github.com/garima-16/pagerpilot && cd pagerpilot
nano deploy/commander.env           # check project, region, image, approver ids
deploy/commander-setup.sh           # once: APIs, Firestore + indexes, commander-sa, IAM, secrets
deploy/commander-deploy.sh          # build, deploy pp-commander, set the Telegram webhook
EVAL_MODE=true deploy/commander-deploy.sh   # only while running the eval harness
```
The secrets already exist in the project (`NVIDIA_API_KEY`, `INVESTIGATOR_TOKEN`, `FAULT_TOKEN`,
`TELEGRAM_BOT_TOKEN`, `TELEGRAM_WEBHOOK_SECRET`, `APPROVAL_HMAC_SECRET`, `ALERT_TOKEN`, `EVAL_TOKEN`);
setup only grants commander-sa read access. Using the shared `FAULT_TOKEN` matters: every fix
redeploys a victim revision with it. The deploy needs the
Investigator running as `pp-investigator`; without it, every incident escalates.
If the Firestore checkpointer misbehaves, set `CHECKPOINTER=memory` (paused approvals then
survive only while the single instance lives).
