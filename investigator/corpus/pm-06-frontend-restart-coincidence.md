---
id: pm-06-frontend-restart-coincidence
type: postmortem
status: current
services: [frontend]
faults: [unknown]
date: 2026-08-29
---

# Postmortem: frontend 502s "fixed" by restarting the frontend

## Summary
Frontend 502s for 12 minutes. On-call restarted the frontend and the errors
stopped a minute later, so the incident was closed as "frontend instability,
fixed by restart". A later review found that inventory had been briefly
unreachable during a network change that finished at the same time. The
frontend restart did nothing.

## Timeline
- 11:20 frontend alert, error rate 63%.
- 11:24 frontend logs: `Upstream orders returned 502`.
- 11:29 frontend restarted.
- 11:30 errors stop. Incident closed.
- (review, next day) inventory was unreachable 11:18-11:30 due to a network change.

## Root cause
Recorded at the time as frontend instability. Corrected in review: upstream
inventory outage. Classified as unknown because the logs needed were gone.

## Fix
Recorded as restart_service on frontend. That action did not cause the recovery.

## Lessons
- A recovery right after an action does not prove the action caused it.
- `Upstream ... returned 502` on the frontend means the cause is downstream;
  follow rb-00 before acting on the frontend.
