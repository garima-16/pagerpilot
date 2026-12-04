---
id: pm-07-orders-keyerror-deploy
type: postmortem
status: current
services: [orders]
faults: [bad_revision]
date: 2026-07-18
---

# Postmortem: orders KeyError after a checkout refactor

## Summary
A new orders build expected an `available` field in inventory's stock
response that inventory did not send. Every search that found a product
failed with `KeyError: 'available'` for 11 minutes.

## Timeline
- 13:05 orders revision 00004 goes live.
- 13:06 frontend alert, error rate 88%.
- 13:09 orders logs `KeyError: 'available'` on `/orders/search`.
- 13:16 rollback of orders to revision 00003. Recovered.

## Root cause
bad_revision on orders: new code read a field that did not exist.

## Fix
rollback_revision on orders.

## Lessons
- A KeyError while parsing a downstream response is a contract mismatch.
  In this incident orders had changed; inventory had not.
