# Eval through the real Commander (2026-12-07)

The 180-incident eval of 2026-12-04 ([`20261205-final-report.md`](20261205-final-report.md))
used the harness's stand-in loop: Investigator plus a short loop in `evals/harness.py`,
with no approval step and no executor guards. This run sends every incident through
the system as built: alert → Commander (LangGraph planner, A2A Investigator, approval,
guarded executor, verify/revise, memory). Approvals come from the eval approver
(`EVAL_MODE=true`, `POST /eval/approve`), which calls the same `resolve_approval()` as a
Telegram tap. It ran from main at `9423736`, which includes the slow-dependency fix (#13)
and the planner token fix.

## Local: 15 scenarios × 3 runs, config `full`

Report: [`20261207-commander-full.md`](20261207-commander-full.md).

| Metric | Real Commander (this run) | Stand-in loop, full (12-04) |
|---|---|---|
| Resolve rate | **45/45 (100%)** | 96% |
| Correct first diagnosis | 100% | 96% |
| Correct first action | 100% | 96% |
| Wrong-action rate | 0% | 4% |
| Self-correction on the compound scenario (s09) | 3/3 | 3/3 |
| Time to resolve, p50 / p95 | 44 s / 99 s | 26 s / 51 s |
| Tokens per incident (in + out) | 8.5k | 6.1k |

The stand-in's failures were mostly in the slow-dependency scenarios (s10–s12), which #13 fixed;
here they resolved 9/9. The Commander is slower than the stand-in because it adds a
planner LLM call (the extra tokens) and verifies for 15 s after each fix. The time excludes approval wait.

s06 (orders shows the errors, but the cause is a bad STOCK_SOURCE on inventory, which logs nothing) is the hardest scenario: 2.7 retrieval rounds
on average and about 145 s, against about 45 s for the others. It still resolved 3/3.

**Memory.** Repeat scenarios received 2.7 past incidents on average and resolved in 41 s,
against 43 s for first occurrences, with about 7% fewer tokens. Accuracy was already 100%
without past incidents, so here memory shows up as cited evidence, not as accuracy.

## Cloud: one scenario per fault type, on Cloud Run

Report: [`20261207-cloud-commander.md`](20261207-cloud-commander.md).
Commander, private Investigator and the three demo services on Cloud Run; faults
injected by deploying a broken revision; fixes applied by the Commander's service account.

| Fault | Scenario | Resolved | Attempts | Time |
|---|---|---|---|---|
| bad revision | s01 | yes | 1 | 117 s |
| bad env var | s04 | yes | 1 | 88 s |
| memory leak | s07 | yes | 1 | 85 s |
| bad DB setting hiding a memory leak | s09 | yes | 2 (self-corrected) | 202 s |
| slow dependency | s10 | yes | 1 | 111 s |
| crash loop | s13 | yes | 1 | 91 s |

6/6 resolved. Cloud fixes take longer than local ones because each one deploys a
Cloud Run revision. A first s04 run lost its status poll to a connection reset
(the Commander still resolved it, in 98 s); the harness now retries dropped polls,
and the table shows the rerun.

## A guard that fired

The first local pass ran into the executor's hourly cap (`MAX_ACTIONS_PER_HOUR=10`):
the 11th fix in about 30 minutes, a correct restart for s10, was refused, and the
incident was escalated rather than forced
([`20261207-commander-ratecap.jsonl`](20261207-commander-ratecap.jsonl)). The rest of
the local run used `MAX_ACTIONS_PER_HOUR=1000`; the cloud run kept the default cap.
The incident's trace recorded the refusal ("REFUSED by guardrail (rate)"), but the
Commander's log printed only the last six events of each run, so the log skipped
from the approval to "did not heal". The log now prints every new event.

## Ablations through the real Commander

One run of each scenario per configuration, each Commander restarted with one
switch ([`20261207-commander-ablations.md`](20261207-commander-ablations.md)).

| Configuration | Switch | Resolved | Compound fault (s09) |
|---|---|---|---|
| full (above, 3 runs) | none | 45/45 | resolved in 2 attempts |
| no memory | `DISABLE_MEMORY=true` | 15/15 | resolved |
| one retrieval round | `MAX_ROUNDS_OVERRIDE=1` | 15/15 | resolved |
| no self-correction | `MAX_ATTEMPTS=1` | 14/15 | escalated after the first fix |

Only self-correction changed an outcome. With one round, s06 was still diagnosed
correctly, in 59 s instead of about 144 s.

## Held-out test

Every runbook and postmortem for the scenario's fault class hidden
(`PAGERPILOT_HOLDOUT_FAULTS`), memory off
([`20261207-commander-holdout.md`](20261207-commander-holdout.md)).
All 15 measured: right first cause in 14 (the other was a model API timeout),
0 wrong actions, 5 resolved, all by rollback (3 bad revisions, 2 of 3 crash
loops). The rest escalated to a human because fix parameters must come from a
runbook. s12–s15 needed a rerun with a 2,400 s harness limit
(`HARNESS_TIMEOUT_S`) after model API calls stalled past 900 s.
