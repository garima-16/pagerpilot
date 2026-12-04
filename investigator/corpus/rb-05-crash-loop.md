---
id: rb-05-crash-loop
type: runbook
status: current
services: [orders, inventory]
faults: [crash_loop]
updated: 2026-11-22
---

# Crash loop (process exits shortly after start)

## Symptoms
- The service logs `<service> starting` repeatedly, a few seconds apart.
- Between starts it logs `Fatal: worker exited during cache warm-up` with
  `RuntimeError: cache warm-up failed`.
- Callers see `Upstream <service> unreachable` while the instance restarts.
- Errors come in waves that match the restart interval.

## Checks
1. Count `starting` lines per minute on the current revision. More than two
   means a crash loop.
2. Check whether the previous revision also crashed. If not, the latest
   change caused it.

## Fix
Action: `rollback_revision`, params `{"to_revision": "<last revision without crashes>"}`.

## What does not work
- `restart_service` runs the same configuration and crashes again within seconds.
- `set_memory_limit` does not help: the exit is a startup error, not out of memory.
  Check for `Memory limit ... exceeded` to tell the two apart (see rb-03).

## Verify
At most one `starting` line in 60 seconds and no `Fatal` lines; frontend
error rate under 5%.
