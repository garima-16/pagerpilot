---
id: rb-00-triage-cascading-errors
type: runbook
status: current
services: [frontend, orders, inventory]
faults: [upstream_dependency]
updated: 2026-11-20
---

# Triage: errors at the frontend

## When to use
Use this first for any frontend alert (error_rate or latency_p95_ms). The
frontend is the only service with a user-facing alert, so it is usually where
symptoms appear, not where the cause is.

## Call chain
frontend `/api/search` calls orders `/orders/search`, which calls inventory
`/stock` once per matching product. A failure anywhere downstream returns 502
or 504 to every service above it.

## Checks
1. Call `/health/deep` on the frontend. Its `problems` list names the deepest
   component that is failing, e.g. `inventory.database`.
2. Follow upstream log lines down the chain. A frontend line
   `Upstream orders returned 502` means look at orders; an orders line
   `Upstream inventory returned 500` means look at inventory.
3. Stop at the first service whose errors do NOT come from an upstream call.
   That service holds the root cause. Note its serving revision.
4. Compare that service's current revision with the previous one. Most
   incidents start within a few minutes of a new revision going live.

## Fix
Do not change the frontend or orders when the errors come from upstream. A
fix applied to the service that alerted, instead of the service at fault, is
the most common wasted action in past incidents (see pm-06).

## Verify
Frontend error rate under 5% and p95 under 1500 ms for 60 seconds, and
`/health/deep` on the frontend returns an empty `problems` list.
