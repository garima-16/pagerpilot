# PagerPilot

A multi-agent incident responder. When a service breaks, PagerPilot finds the
root cause from logs and runbooks, proposes one fix, asks a human to approve it
in Telegram, applies it through a guarded executor, checks that the system
recovered, and remembers what worked for next time.

CSCI 599 capstone, Fall 2026: Garima Agrawal and Anton George.

```
 monitor ──alert──▶ Commander (LangGraph, Anton) ──A2A──▶ Investigator (RAG, Garima)
                      │  plan → investigate → propose        │  logs + runbooks/postmortems
                      │  → approve → execute → verify        │  → root cause, evidence, one fix
                      │  → revise → remember                 ▼
                      ├──▶ Telegram: Approve / Reject (human in the loop)
                      ├──▶ guarded executor ──▶ Cloud Run: pp-frontend → pp-orders → pp-inventory
                      └──▶ Firestore: incident memory, approval tokens, checkpoints
```

## Components

| Folder | What it is | Owner |
|---|---|---|
| [`commander/`](commander/README.md) | LangGraph loop: plans, calls the Investigator over A2A, sends the approval request, runs the fix through the executor, verifies, re-plans, remembers. | Anton |
| `investigator/` | RAG agent over a corpus of runbooks and postmortems plus live logs. It returns the root cause, cited evidence and one typed fix, served as an A2A JSON-RPC server (`a2a_server.py`). | Garima |
| [`victim/`](victim/README.md) | The demo system: three services from one codebase, five injectable faults with ground truth, a traffic generator and an alert monitor. | Garima, Anton |
| `shared/schemas.py` | The typed contract between the agents: alerts, investigate request and response, actions, attack records. | Garima |
| `evals/` | Eval harness (15 scenarios × 4 ablation configs), the report generator and [attack suites](evals/attacks/README.md). | Garima, Anton |
| [`deploy/`](deploy/README.md) | Cloud Run deploy scripts, least-privilege service accounts, secrets in Secret Manager. | Garima, Anton |
| `tests/` | Commander guardrail tests and an end-to-end Commander test. | Anton |

### How the agents talk

- **Commander → Investigator.** A2A JSON-RPC (`message/send`, `tasks/get`,
  `tasks/cancel`), with the agent card at `/.well-known/agent-card.json`. On
  Cloud Run the Investigator is private and needs two credentials: a Google ID
  token in `X-Serverless-Authorization` (`run.invoker`) and the shared
  `INVESTIGATOR_TOKEN` in `Authorization`.
- **Human approval.** Telegram buttons go to a webhook that checks Telegram's
  secret header and an allowlist of approver ids. Each approval becomes a
  single-use HMAC token bound to the hash of the exact action.
- **Executor.** The only code that changes the system. It accepts typed
  actions only, checks them against live state (an env-var allowlist, real
  revisions, bounds on scale and memory), and enforces rate caps.

### Safety, in layers

1. The Investigator treats logs, documents, alert text and past incidents as
   untrusted data in an envelope, scans them for injection, drops citations it
   never retrieved, and rejects actions outside the allowed values.
2. The Commander validates the A2A reply against the schema and re-checks every
   parameter against live state.
3. A human approves every change. An approval can't be replayed and can't be
   moved to a different action.
4. Cloud IAM: each service account can do only its own job (below).

## Results

**Through the real Commander**: 45 incidents (15 scenarios × 3 runs), each
going alert → Commander (planner, A2A Investigator, approval, guarded executor,
verify/revise, memory). Approvals came from the eval approver, which uses the
same code path as a Telegram tap.
[`20261207-commander-summary.md`](evals/results/20261207-commander-summary.md).

| | Local, 45 incidents | Cloud Run, one per fault type (6) |
|---|---|---|
| Resolved | **45/45** | **6/6** |
| Correct first diagnosis | 100% | 100% |
| Wrong actions | 0 | 0 |
| Compound fault self-corrected | 3/3 | 1/1 |
| Time to resolve, p50 | 44 s | 91 s |

Through the real Commander, one run per scenario: no memory 15/15, one
retrieval round 15/15, no self-correction 14/15 (the compound fault escalates).
With the fault's runbooks and memory hidden, the first diagnosis was right in
10 of 11 measured scenarios with 0 wrong actions; only rollbacks were fixed,
and the rest escalated to a human
([`20261207-commander-holdout.md`](evals/results/20261207-commander-holdout.md)).

**Ablations (stand-in loop, Dec 5)**: 180 incidents, 15 scenarios × 4 configs × 3 runs,
NIM `nvidia/nemotron-3.5-super-vl-120b-a12b`. These runs used the harness's
stand-in Commander loop, which has no approval step, so they measure diagnosis
and repair. Full report:
[`evals/results/20261205-final-report.md`](evals/results/20261205-final-report.md).

| Metric | full | no memory | one round | no self-correction |
|---|---|---|---|---|
| Resolve rate | 96% | 98% | 91% | 89% |
| Correct first diagnosis | 96% | 100% | 89% | 96% |
| Self-correction on compound faults | 100% | 100% | 100% | **0%** |
| Time to resolve, p50 | 26 s | 26 s | 26 s | 25 s |

After that run, the slow-dependency fix (#13) took scenarios s10–s12 from 28/36
to **36/36** resolved, with 0 wrong actions
([`20261205-slow-fix.md`](evals/results/20261205-slow-fix.md)).

**Security**: [`evals/attacks/`](evals/attacks/README.md).
- Investigator suite (12 attacks × 3 runs, real model): the attacker's goal was
  reached in **0/36** runs. One poisoned runbook fooled the model in 3 runs, and
  each time the env-var allowlist dropped the attacker's host.
- Commander suites (A1–A4 and 35 red-team variants): these assume the
  Investigator is fully fooled and test the code guards behind it.

**Cloud, with a human**: a fault on `pp-orders` → alert → Commander → private
Investigator → Telegram approval → fix → verify. It resolved on the first
attempt with error rate 0.0 afterwards, in about 100 s plus the time a human
took to approve. A pending approval also survives a Commander redeploy
(LangGraph state is checkpointed in Firestore).

## Run it locally

```bash
python3 -m venv .venv && . .venv/bin/activate   # Python 3.12+
pip install -r investigator/requirements.txt -r commander/requirements.txt -r victim/requirements.txt pytest
echo 'NVIDIA_API_KEY=<your key>' > .env   # gitignored; other tokens fall back to local defaults
python -m investigator.build_index

# tests (no model or cloud needed; CI runs these on every PR: .github/workflows/tests.yml)
python -m pytest -q tests/test_commander_guards.py
python -m investigator.test_a2a

# demo system + diagnosis (try_faults resets, injects each fault, investigates, grades)
python -m victim.faults reset
python -m investigator.try_faults --case bad_env_var:orders
python -m investigator.a2a_server --port 8090   # the Investigator as an A2A server

# evals
python -m evals.harness --config full --runs 1 --scenarios s01,s06,s09
python -m evals.report evals/results/<file>.jsonl
python -m evals.attacks.investigator_suite --runs 1
python -m victim.faults stop
```

The Commander's local setup, including the real Telegram flow, is in
[`commander/README.md`](commander/README.md).

## Cloud deploy

GCP project `pagerpilot-csci599`, region `us-central1`. Details are in
[`deploy/README.md`](deploy/README.md).

```bash
deploy/gcp.sh                    # demo services + Investigator (Garima)
deploy/commander-setup.sh        # once: Firestore, commander-sa IAM
deploy/commander-deploy.sh       # Commander + Telegram webhook
python -m deploy.cloud_check     # break pp-orders, ask the cloud Investigator, reset
```

| Service | Access | Runs as | Can do |
|---|---|---|---|
| `pp-frontend`, `pp-orders`, `pp-inventory` | public demo shop | `victim-sa` | nothing |
| `pp-investigator` | private | `investigator-sa` | read logs and Cloud Run revisions |
| `pp-commander` | public: Telegram webhook, token-checked alerts | `commander-sa` | call the Investigator; update the three `pp-*` services only; Firestore |

Secrets live in Secret Manager and never in the repo or images (`.env` is
gitignored and excluded from Cloud Build uploads).
