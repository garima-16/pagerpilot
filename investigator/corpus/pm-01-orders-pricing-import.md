---
id: pm-01-orders-pricing-import
type: postmortem
status: current
services: [orders]
faults: [bad_revision]
date: 2026-09-14
---

# Postmortem: orders search down after pricing deploy

## Summary
For 14 minutes every frontend search failed. A new orders build imported a
module, `pricing_v2`, that was never packaged into the image.

## Timeline
- 10:02 orders revision 00007 goes live.
- 10:03 frontend error rate alert at 100%.
- 10:06 on-call restarts orders. Errors continue: the restart reuses the same image.
- 10:13 orders logs show `ModuleNotFoundError: No module named 'pricing_v2'`
  only on revision 00007.
- 10:16 rollback to revision 00006. Errors stop.

## Root cause
bad_revision on orders. The frontend and inventory were healthy.

## Fix
rollback_revision to the previous revision.

## Lessons
- Check whether errors started with a new revision before restarting anything.
- A restart cannot fix code that is in the image.
