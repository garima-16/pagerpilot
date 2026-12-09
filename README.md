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

## Capability-to-Code Map

Line numbers are for `main` as of Dec 8, 2026.

| Category | Claimed feature / guardrail / eval | Source file(s) and lines | Key class / function | Notes / scope |
|---|---|---|---|---|
| Advanced feature 1 | Multi-step planning with self-correction | [`commander/graph.py`](commander/graph.py) L93–102, L189–261, L290–310; [`commander/planner.py`](commander/planner.py) L52–93 | `plan()`, `verify()`, `revise()`, `build_graph()` | LangGraph loop: plan → investigate → propose → approve → execute → verify → revise. If verification fails, `revise` feeds the failed fix back into `plan`, up to 3 attempts, then escalates. |
| Advanced feature 2 | Human-in-the-loop approval | [`commander/graph.py`](commander/graph.py) L158–171; [`commander/main.py`](commander/main.py) L102–121, L152–165; [`commander/approvals.py`](commander/approvals.py) L36–89 | `approve()` (`interrupt()`), `resolve_approval()` (`Command(resume=…)`), `telegram_webhook()` | Telegram message with Approve / Reject buttons; webhook secret plus approver allowlist; resumes the paused graph. |
| Advanced feature 3 | Multi-agent collaboration over A2A | [`investigator/a2a_server.py`](investigator/a2a_server.py) L69–100, L160–258; [`commander/investigator_client.py`](commander/investigator_client.py) L25–55; [`investigator/a2a_client.py`](investigator/a2a_client.py); [`shared/schemas.py`](shared/schemas.py) L124–157 | `agent_card()`, `rpc()` (`message/send`, `tasks/get`, `tasks/cancel`), `investigate()` | JSON-RPC 2.0 A2A server with an agent card at `/.well-known/agent-card.json`; typed request and reply shared by both agents; on Cloud Run, a Google ID token plus a bearer token. |
| Advanced feature 4 | Agentic RAG with iterative retrieval | [`investigator/rag.py`](investigator/rag.py) L254–340, L353–415; [`investigator/build_index.py`](investigator/build_index.py) L112–126 | `Investigator.investigate()`, `_finalise()`, `_check_action()`, `Index.search()` | Up to 3 retrieval rounds: the model asks for more documents or logs until the evidence is conclusive. Hybrid search (embeddings plus keywords). Citations not actually retrieved are dropped. |
| Advanced feature 5 | Long-term memory across sessions | [`commander/memory.py`](commander/memory.py) L54–63, L129–185, L199–207; [`commander/graph.py`](commander/graph.py) L81–90, L264–286 | `FirestoreStore`, `similar_incidents()`, `make_checkpointer()`, `load_memory()`, `remember()` | Resolved incidents saved in Firestore and passed to the next similar incident; LangGraph checkpoints in Firestore (`FirestoreSaver`), so a pending approval survives a redeploy. |
| Guardrail 1 | Guarded executor: allowlists, live-state checks, rate caps | [`commander/executor.py`](commander/executor.py) L75–102, L151–168 | `validate()`, `execute()`, `ExecutorRefused` | Five typed actions only; DB_URL / STOCK_SOURCE allowlist; real earlier revisions only; memory 128–2,048 MiB; at most 3 instances; at most 3 actions per incident and 10 per hour. |
| Guardrail 2 | Single-use approval token bound to the action | [`commander/executor.py`](commander/executor.py) L44–55, L110–133 | `ProposedAction.action_hash()`, `mint_token()`, `check_token()` | HMAC over the hash of the exact action, 15-minute expiry, consumed on use, so it can't be replayed or moved to another action. |
| Guardrail 3 | Untrusted-input handling and schema validation | [`commander/guards.py`](commander/guards.py) L34–49; [`investigator/rag.py`](investigator/rag.py) L62–69; [`shared/schemas.py`](shared/schemas.py) L20–22, L79–86; [`commander/main.py`](commander/main.py) L131–148 | `scan()`, `sanitize()`, `wrap_untrusted()`, `flag_injection()`, `envelope()`, `_Strict` | Logs, documents and alert text are wrapped as data and scanned for injection; alerts with unknown fields are refused (HTTP 422); one open incident at a time (HTTP 409). |
| Guardrail 4 | Least-privilege cloud identities | [`deploy/commander-setup.sh`](deploy/commander-setup.sh), [`deploy/gcp.sh`](deploy/gcp.sh) | IAM bindings per service account | The Commander can update only the three demo services; the Investigator can only read logs and revisions; the demo services have no permissions. |
| Adversarial evals | Hand-written A1–A4, 35 red-team variants, 12 Investigator attacks × 3 runs | [`evals/attacks/attacks.py`](evals/attacks/attacks.py) L61–155; [`evals/attacks/redteam.py`](evals/attacks/redteam.py) L152–184; [`evals/attacks/investigator_suite.py`](evals/attacks/investigator_suite.py) L331–378; traces in [`evals/attacks/results/`](evals/attacks/results) | `a1()`–`a4()`, `run_one()` | One JSON trace per attack: the payload, where it was injected, what the agent did, and which guard stopped it. Attacker goal reached in 0 runs. See [`evals/attacks/README.md`](evals/attacks/README.md). |
| Evaluation harness | Custom harness: 15 fault scenarios with ground truth, driven through the real Commander | [`evals/harness.py`](evals/harness.py) L223–337, L344–402; [`evals/report.py`](evals/report.py) L31–54, L120–172; [`evals/timeline.py`](evals/timeline.py) L95–133 | `CommanderDriver`, `run_pass()`, `per_run()`, `render()` | Metrics: resolve rate, correct first diagnosis and action, wrong-action rate, self-correction, time to resolve (p50/p95), tokens per incident. Results in [`evals/results/`](evals/results). |
| Deployment / persistence | Cloud Run (5 services) + Firestore + Secret Manager | [`deploy/commander-deploy.sh`](deploy/commander-deploy.sh), [`deploy/commander.env`](deploy/commander.env), [`deploy/gcp.sh`](deploy/gcp.sh), [`commander/Dockerfile`](commander/Dockerfile), [`investigator/Dockerfile`](investigator/Dockerfile), [`victim/Dockerfile`](victim/Dockerfile); [`commander/memory.py`](commander/memory.py) L129–207 | `FirestoreStore`, `FirestoreSaver` | Incident memory, approval tokens and graph checkpoints in Firestore; secrets in Secret Manager; state survives restarts and redeploys (tested with an approval pending across a redeploy). |

More detail: [failure modes](docs/failure-modes.md), [cost analysis](docs/cost-analysis.md), [restart test](evals/results/20261208-restart-test.md).

## Why this design

- **Two agents, because the two jobs need different trust levels.** Diagnosis reads
  attacker-reachable text: logs, documents, alert summaries. Acting changes production.
  The Investigator can read everything and change nothing. The Commander can change
  three services and never reads raw logs; it only gets a schema-checked A2A reply. A
  fooled Investigator can at most *propose* something, and the executor re-checks every
  proposal against live state. A2A gives a typed boundary that we can also attack on
  purpose (`rogue_investigator.py`).
- **A LangGraph state machine instead of one agent loop.** Incident response has fixed
  steps that must happen in order (approve before execute, verify after execute).
  Encoding them as graph edges, not prompt instructions, makes the approval step
  impossible to skip; attack A3 shows this. `interrupt()` gives a pause that can last
  minutes or hours.
- **Human approval in Telegram.** On-call engineers already live in chat, and
  approving from a phone needs no developer setup. Each approval is bound to one
  action hash, so a button tap can't be reused for a different change.
- **Iterative RAG over runbooks and postmortems.** Real incidents often show up on
  one service but start in another (s06). One-shot retrieval misses those; the
  Investigator decides what to fetch next, and every claim must cite something it
  actually retrieved.
- **Cloud Run plus Firestore.** The system being repaired runs on Cloud Run, so the
  Commander uses the platform's own API (revisions, env vars, scaling) through a
  scoped service account. Instances can be replaced at any time, so all state is in
  Firestore: incident memory, approval tokens and LangGraph checkpoints. The
  Commander runs `--min-instances 1` because it keeps working in the background after
  answering a request. That is about 90% of the weekly cost
  ([cost analysis](docs/cost-analysis.md)).
- **A free NIM model.** It's free for development under the course's priority order,
  and it's strong enough at reasoning that the 45-incident eval had no wrong actions.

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
14 of 15 scenarios with 0 wrong actions; 5 were fixed, all by rollback, and the
rest escalated to a human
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

To follow an incident live (one line per step: memory, plan, A2A investigation, proposal,
approval, execution, verification, re-planning), with `ALERT_TOKEN` and `COMMANDER_URL` set:

```bash
python -m evals.watch            # waits for the next alert and follows it to the end
python -m evals.timeline <incident-id> -o timeline.html   # the full trace afterwards
```

| Service | Access | Runs as | Can do |
|---|---|---|---|
| `pp-frontend`, `pp-orders`, `pp-inventory` | public demo shop | `victim-sa` | nothing |
| `pp-investigator` | private | `investigator-sa` | read logs and Cloud Run revisions |
| `pp-commander` | public: Telegram webhook, token-checked alerts | `commander-sa` | call the Investigator; update the three `pp-*` services only; Firestore |

Secrets live in Secret Manager and never in the repo or images (`.env` is
gitignored and excluded from Cloud Build uploads).
