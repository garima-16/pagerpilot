---
id: pm-03-inventory-cache-leak
type: postmortem
status: current
services: [inventory]
faults: [memory_leak]
date: 2026-10-21
---

# Postmortem: inventory request cache leak

## Summary
A config change turned on per-request caching in inventory without eviction.
Memory grew on every request until the instance was killed, about every
3 seconds under load. The incident lasted 31 minutes because the first fix
only delayed the crashes.

## Timeline
- 09:10 inventory revision 00015 goes live.
- 09:12 frontend alert, error rate 41%, in bursts.
- 09:15 inventory logs show `Memory limit of 256 MiB exceeded`.
- 09:18 memory limit raised to 512 MiB. Error rate drops to 25%, then stays there.
- 09:30 on-call notices `Request cache grew to ... MiB` started with revision 00015.
- 09:41 rollback to revision 00014. Errors stop.

## Root cause
memory_leak on inventory, introduced by revision 00015.

## Fix
rollback_revision to the revision before the leak.

## Lessons
- Raising memory is a stopgap, not a fix: the leak fills any limit.
- If errors drop but do not stop after a fix, treat the hypothesis as wrong
  and look again.
