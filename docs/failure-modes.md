# Failure modes and mitigations

Each failure below was found by our own evals, attack suites or cloud runs. For each,
we list what triggered it and what we did about it. Evidence files are linked.

| # | Failure | Trigger | Mitigation | Status |
|---|---|---|---|---|
| F1 | **A broken A2A reply blocked all later alerts.** A contract-breaking reply crashed the graph and left the incident `open`; the one-open-incident rule then refused every alert for 30 min. | Red-team A4 (compromised Investigator) | The client raises `A2AError`, the graph escalates, and a crashed run is marked `escalated` (`commander/main.py`, `run_graph()`) | Fixed (Dec 4) |
| F2 | **The Commander asked twice for an action a human had rejected.** | Reject in Telegram, then re-plan | `rejected_hashes`; `propose()` blocks an identical action (`commander/graph.py`) | Fixed |
| F3 | **A platform error looked like "fix didn't heal",** so the Commander retried an action that could never work. | Missing IAM grant on Cloud Run | `PlatformError` escalates at once with the error text (`revise()`) | Fixed (#10) |
| F4 | **The planner ran out of tokens** while reasoning and fell back to the heuristic. | NIM model's long reasoning (900–1,700 tokens) | `PLANNER_MAX_TOKENS=4000` (`commander/planner.py`) | Fixed (#13) |
| F5 | **Slow-dependency faults were misdiagnosed** (stand-in eval: 96% resolve, 4% wrong actions, most in s10–s12). | Latency without errors; logs point at the caller | Investigator handling for slow dependencies; real Commander now 9/9 on s10–s12 | Fixed (#13) |
| F6 | **The bot token was written to the logs.** httpx logged request URLs, which include the token. | Default httpx INFO logging | httpx logging silenced (#12); all tokens rotated and old versions disabled (Dec 8) | Fixed |
| F7 | **A refused fix read as "did not heal"** in the trace and log. | Executor hourly cap refused the 11th fix ([`ratecap`](../evals/results/20261207-commander-ratecap.jsonl)) | Every new event is logged (#16); the trace says "was refused by the executor (rate)" (#17) | Fixed |
| F8 | **A single dropped poll failed a cloud eval run** that had actually resolved. | Connection reset from Cloud Run | The harness retries polls and approve calls (#16) | Fixed |
| F9 | **Without a runbook, the system diagnoses but doesn't fix.** Held-out test: right cause 14/15, resolved 5/15, 0 wrong actions ([`holdout`](../evals/results/20261207-commander-holdout.md)). | Fix parameters must come from a runbook | By design, it escalates rather than invent parameters. Rollbacks still work, because the target comes from live state. Future work: fall back to a rollback when a fresh deploy precedes the alert. | Known limitation, deliberate |
| F10 | **A wrong but allowed action can run** if the Investigator is fooled and the human approves without reading, e.g. `restart_service` on the wrong service. | Red-team, `partial` outcome | Code can't tell a legitimate restart from a misdirected one. The Telegram message shows root cause, service and cited evidence so the human can catch it. Rate caps limit the damage. | Known limitation |
| F11 | **The model API stalls or times out.** | NIM latency spikes (held-out s06, s11) | Investigator call timeout; the incident escalates instead of hanging. The harness limit is configurable (`HARNESS_TIMEOUT_S`). | Mitigated |
| F12 | **Rate cap reached during bursts:** the 11th fix in an hour is refused. | 15 scenarios back to back | Working as intended: the incident escalates. The eval used `MAX_ACTIONS_PER_HOUR=1000` locally; the cloud run kept the default of 10. | Guard working |
