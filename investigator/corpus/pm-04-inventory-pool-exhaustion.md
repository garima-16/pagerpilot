---
id: pm-04-inventory-pool-exhaustion
type: postmortem
status: current
services: [inventory]
faults: [slow_dependency]
date: 2026-11-02
---

# Postmortem: slow searches from inventory pool exhaustion

## Summary
Inventory leaked database connections. Waits for a free connection grew
until orders' 2-second timeout fired. Frontend p95 reached 2 seconds for
22 minutes. No deploy was involved.

## Timeline
- 14:00 frontend latency alert, p95 2010 ms.
- 14:04 orders logs `Upstream inventory timed out after 2.0s`.
- 14:07 inventory scaled to 3 instances. No change: latency stays at 2 s.
- 14:15 inventory logs `Connection pool exhausted` with `wait_ms` rising.
- 14:22 inventory restarted. p95 back to 120 ms.

## Root cause
slow_dependency on inventory: a connection leak exhausted the pool.

## Fix
restart_service on inventory.

## Lessons
- Same serving revision as before the incident means a runtime problem, not a
  deploy. Rollback will not help; restart will.
- Scaling did not help in our setup (max-instances=1, shared pool code).
