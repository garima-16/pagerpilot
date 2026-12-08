# Held-out test (real Commander, 2026-12-07)

For each scenario, every runbook and postmortem tagged with its fault class was removed from the
Investigator's index (`PAGERPILOT_HOLDOUT_FAULTS`), and Commander memory was off
(`DISABLE_MEMORY=true`), so neither documents nor past incidents gave the answer. Local platform,
1 run per scenario, model `nvidia/nemotron-3.5-super-vl-120b-a12b`. The two-fault scenario s09
hides both classes; s06 (legacy STOCK_SOURCE) hides `bad_env_var`, the class its documents carry.

| Scenario | Held out | Right first cause | Fixed | Outcome |
|---|---|---|---|---|
| s01 bad revision, orders | bad_revision | yes | yes | resolved, 33 s |
| s02 bad revision, inventory | bad_revision | yes | yes | resolved, 34 s |
| s03 bad revision, orders (repeat) | bad_revision | yes | yes | resolved, 41 s |
| s04 bad env var, orders | bad_env_var | yes | no | no action proposed, escalated after 3 attempts |
| s05 bad env var, inventory | bad_env_var | yes | no | no action proposed, escalated after 3 attempts |
| s06 legacy STOCK_SOURCE | bad_env_var | – | no | Investigator call timed out (model API), escalated |
| s07 memory leak, inventory | memory_leak | yes | no | no action proposed, escalated after 3 attempts |
| s08 memory leak, orders | memory_leak | yes | no | no action proposed, escalated after 3 attempts |
| s09 env var masking a leak | both | yes | no | no action proposed, escalated after 3 attempts |
| s10 slow dependency, inventory | slow_dependency | yes | no | no action proposed, escalated after 3 attempts |
| s11 slow dependency, orders | slow_dependency | yes | no | no action on attempt 1; attempt 2 timed out (model API), escalated |
| s12–s15 | slow_dependency, crash_loop | – | – | not measured: model API calls stalled past the 900 s harness limit (retried once or twice) |

**Measured: 11 of 15.** Right first cause 10/11 (the miss is a timeout, not a wrong answer).
Resolved 3/11, all bad_revision. **Wrong actions: 0.** Every other measured incident escalated to a
human with the correct diagnosis.

Why: the Investigator prompt requires fix parameters to be copied from a matching runbook, so with
the runbook hidden it diagnoses but does not invent a fix. Rollback is the exception because its
target comes from the live revisions list, not a document. In s13's first run (scored as a timeout)
the trace shows the same: right cause, rollback to `pp-inventory-00001`, healthy, but verification on
the local platform took 28 minutes, past the harness limit.

Caveat: the Commander's planning prompt still names the five fault classes, so "held out" means
held-out documents and memory, not an unseen fault type.

`20261207-commander-holdout-raw.jsonl` keeps every row, including the timed-out and 409 attempts
that the reruns replaced.
