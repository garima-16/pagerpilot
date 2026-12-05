---
id: pm-08-orders-pool-exhaustion
type: postmortem
status: current
services: [orders]
faults: [slow_dependency]
date: 2026-11-18
---

# Postmortem: slow order searches from orders pool exhaustion

## Summary
Orders leaked database connections. Waits for a free connection grew until
the frontend's 5-second timeout fired. Frontend p95 reached 5 seconds for
14 minutes. No deploy was involved. Inventory was healthy throughout.

## Timeline
- 09:10 frontend latency alert, p95 4950 ms; frontend logs
  `Upstream orders timed out after 5.0s`.
- 09:13 on-call restarted inventory, because a similar incident (pm-04) had
  been in inventory. No change: inventory logged nothing unusual.
- 09:20 noticed orders itself logging `Connection pool exhausted` with
  `wait_ms` rising.
- 09:24 orders restarted. p95 back to 110 ms.

## Root cause
slow_dependency on orders: a connection leak exhausted orders' own pool.

## Fix
restart_service on orders.

## Lessons
- The service that logs `Connection pool exhausted` is the one to restart.
  Do not pick the service from an earlier, similar incident.
- A timeout message names the service the caller waited on. Here the only
  timeouts named orders; inventory was never involved.
