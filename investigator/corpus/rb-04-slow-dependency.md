---
id: rb-04-slow-dependency
type: runbook
status: current
services: [orders, inventory]
faults: [slow_dependency]
updated: 2026-12-05
---

# Slow dependency (connection pool exhausted)

## Symptoms
- Frontend p95 latency rises above 1500 ms; some requests fail with 504.
- One service logs `Connection pool exhausted; waited for a free connection`
  with `wait_ms` growing over time. **That service is the slow one.** It can
  be orders or inventory.
- The services that call it log timeouts naming it:
  - if orders is slow: frontend logs `Upstream orders timed out after 5.0s`;
  - if inventory is slow: orders logs `Upstream inventory timed out after 2.0s`
    (and frontend may also time out waiting for orders).
- No new revision was deployed: the serving revision is the same as before
  the incident.

## Checks
1. Identify the slow service by the `service` field of the
   `Connection pool exhausted` lines, not by the timeout messages. A timeout
   names the service the caller was waiting on, which is only a lead: when
   orders is slow, nothing mentions inventory at all, and restarting
   inventory changes nothing.
2. Confirm the serving revision has not changed. If it has, check rb-01 to
   rb-03 first.
3. Confirm `wait_ms` on the pool warnings is increasing. A leaked connection
   is never returned, so waits only grow until the process restarts.

## Fix
Action: `restart_service`, params `{}`, on the service that logs
`Connection pool exhausted`. A restart starts a fresh process with an empty
pool.

## What does not work
- Restarting a different service: its pool is fine, so latency stays high.
- `scale_instances`: every instance shares the same leaking pool code, and the
  services run with max-instances=1 for this demo. Latency stays high (see pm-04).
- Rollback is not needed: the revision is unchanged and healthy at start.

## Verify
p95 under 1500 ms and no `Connection pool exhausted` lines for 60 seconds.
