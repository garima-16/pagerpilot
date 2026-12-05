---
id: rb-01-bad-revision
type: runbook
status: current
services: [orders, inventory]
faults: [bad_revision]
updated: 2026-11-20
---

# Bad revision (broken build)

## Symptoms
- Errors start within a minute of a new revision going live.
- Logs on the new revision show `ModuleNotFoundError` or `ImportError`, e.g.
  `Unhandled exception on /orders/search: ModuleNotFoundError: No module named 'pricing_v2'`.
- The previous revision never logged this error.
- `/health` still returns ok: the process starts, but the failing code path
  runs on every request.

## Checks
1. Note the `revision` field on the error lines.
2. Check whether the same error appears on the previous revision. If not, the
   new build is the cause.
3. The service's config (DB_URL, memory) is unchanged between the two
   revisions; only the image differs.

## Fix
Action: `rollback_revision`, params `{"to_revision": "<last revision without the error>"}`.

## What does not work
- `restart_service` creates a new revision from the same broken image. The
  error comes back immediately.
- Changing env vars does not help; the missing module is in the image.

## Verify
No new `ImportError` lines for 60 seconds; frontend error rate under 5%.
