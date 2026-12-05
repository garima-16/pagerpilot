---
id: rb-06-response-format-mismatch
type: runbook
status: current
services: [orders, inventory]
faults: [bad_revision, bad_env_var]
updated: 2026-11-28
---

# KeyError in orders while reading a downstream response

## Symptoms
- orders fails with `KeyError` (for example `KeyError: 'quantity'`) on every
  search that finds a product.
- inventory returns 200 and logs no errors, so it looks healthy.
- Frontend shows `Upstream orders returned 500`.

## Two possible causes
The error is raised in orders, but it means orders and inventory disagree on
the response format. Either side can be the one that changed:
1. **orders changed:** a new orders revision expects a field inventory never
   sent. See rb-01; fix with a rollback of orders.
2. **inventory changed:** inventory is serving the old response format, which
   names the field `qty` instead of `quantity`. This happens when inventory's
   `STOCK_SOURCE` is set to `legacy`.

## Checks
Do not act on the error location alone. Before proposing a fix:
1. Compare when orders and inventory last got a new revision. The side that
   changed just before the errors began is the suspect.
2. Read inventory's INFO startup line for the serving revision and check its
   `stock_source` field. `primary` is correct; `legacy` confirms cause 2.

## Fix
- Cause 1 (orders changed): `rollback_revision` on orders.
- Cause 2 (inventory changed): `set_env_var` on inventory,
  params `{"key": "STOCK_SOURCE", "value": "primary"}`. Rolling back inventory
  also works.

## What does not work
- Rolling back or restarting orders when inventory changed: orders is
  correct, and the KeyError continues.

## Verify
No `KeyError` lines in orders for 60 seconds; frontend error rate under 5%.
