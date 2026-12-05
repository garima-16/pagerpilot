---
id: pm-05-inventory-warmup-crash
type: postmortem
status: current
services: [inventory]
faults: [crash_loop]
date: 2026-11-16
---

# Postmortem: inventory crash loop on cache warm-up

## Summary
A config change made inventory run a cache warm-up that failed a few seconds
after start. The process exited with code 1, restarted and failed again.
About a quarter of frontend searches failed for 17 minutes.

## Timeline
- 18:30 inventory revision 00021 goes live.
- 18:31 frontend alert, error rate 25%, in waves.
- 18:34 inventory restarted. Same pattern within seconds.
- 18:40 logs show `starting` every ~6 seconds and
  `Fatal: worker exited during cache warm-up`.
- 18:47 rollback to revision 00020. Stable.

## Root cause
crash_loop on inventory, introduced by revision 00021.

## Fix
rollback_revision to the previous revision.

## Lessons
- Repeated `starting` lines with a `Fatal` line between them mean a crash
  loop; restarting cannot break it.
- No `Memory limit` line, so this was not a memory problem.
