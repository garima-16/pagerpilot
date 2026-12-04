---
id: rb-03-memory-leak
type: runbook
status: current
services: [orders, inventory]
faults: [memory_leak]
updated: 2026-11-22
---

# Memory leak (instance killed for exceeding memory)

## Symptoms
- Errors come in bursts every few seconds, not on every request.
- Logs show `Request cache grew to <N> MiB` warnings with N rising, then
  `Memory limit of <limit> MiB exceeded with <used> MiB used.`
- After each kill the service logs `<service> starting` again: the instance
  restarts and the cycle repeats.

## Checks
1. Find the first revision where `Request cache grew` appears. The leak was
   introduced in that revision's config or code.
2. Compare it with the revision before it.

## Fix
Action: `rollback_revision`, params `{"to_revision": "<revision before the leak started>"}`.

## What does not work
- `set_memory_limit` only delays the crash: the cache keeps growing until it
  hits the new limit. Error bursts become less frequent but do not stop
  (see pm-03). Use it only as a stopgap when no healthy revision exists.
- `restart_service` resets memory, then the leak starts again.

## Verify
No `Memory limit ... exceeded` lines and no repeated `starting` lines for 60
seconds; frontend error rate under 5%.
