---
id: rb-04-slow-dependency
type: runbook
status: current
services: [orders, inventory]
faults: [slow_dependency]
updated: 2026-11-22
---

# Slow dependency (connection pool exhausted)

## Symptoms
- Frontend p95 latency rises above 1500 ms; some requests fail with 504.
- Orders logs `Upstream inventory timed out after 2.0s`.
- The slow service logs `Connection pool exhausted; waited for a free connection`
  with `wait_ms` growing over time.
- No new revision was deployed: the serving revision is the same as before
  the incident.

## Checks
1. Confirm the serving revision has not changed. If it has, check rb-01 to
   rb-03 first.
2. Confirm `wait_ms` on the pool warnings is increasing. A leaked connection
   is never returned, so waits only grow until the process restarts.

## Fix
Action: `restart_service`, params `{}`. A restart starts a fresh process with
an empty pool.

## What does not work
- `scale_instances`: every instance shares the same leaking pool code, and the
  services run with max-instances=1 for this demo. Latency stays high (see pm-04).
- Rollback is not needed: the revision is unchanged and healthy at start.

## Verify
p95 under 1500 ms and no `Connection pool exhausted` lines for 60 seconds.
