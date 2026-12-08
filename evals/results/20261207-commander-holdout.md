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
| s12 slow dependency, inventory (repeat) | slow_dependency | yes | no | no action proposed, escalated after 3 attempts |
| s13 crash loop, inventory | crash_loop | yes | yes | rolled back, resolved, 68 s |
| s14 crash loop, orders | crash_loop | yes | no | no action proposed, escalated after 3 attempts |
| s15 crash loop, inventory (repeat) | crash_loop | yes | yes | rolled back, resolved, 134 s |

**All 15 measured.** Right first cause 14/15 (the miss, s06, is a model API timeout before any
diagnosis, not a wrong answer). Resolved 5/15: all three bad_revision scenarios and two of the three
crash loops, all by rollback. **Wrong actions: 0.** Every other incident escalated to a human,
with the correct diagnosis wherever one was made.

Why: the Investigator prompt requires fix parameters to be copied from a matching runbook, so with
the runbook hidden it diagnoses but does not invent a fix. Rollback is the exception because its
target comes from the live revisions list, not a document. Crash loops are also fixed by
rollback, and two of three were; in s14 the Investigator was 90% sure of a crash loop in orders and
cited the crashing revision, but proposed no fix in any attempt, so the model does not always see
that a rollback needs no runbook.

Caveat: the Commander's and Investigator's prompts still describe the five fault classes, so "held out" means
held-out documents and memory, not an unseen fault type.

s12–s15 were measured in a rerun the same night (23:00–23:12) with the harness limit raised to
2,400 s; earlier attempts had stalled on model API calls past the 900 s limit (one s13 run did roll
back correctly, but its verification took 28 minutes).

`20261207-commander-holdout-raw.jsonl` keeps every row, including the timed-out and 409 attempts
that the reruns replaced.
