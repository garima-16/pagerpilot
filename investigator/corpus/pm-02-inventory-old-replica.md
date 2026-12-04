---
id: pm-02-inventory-old-replica
type: postmortem
status: current
services: [inventory]
faults: [bad_env_var]
date: 2026-10-03
---

# Postmortem: inventory pointed at a decommissioned database

## Summary
A config change set inventory's DB_URL to `db-replica-old.internal`, a replica
retired in September. Every stock lookup failed, so every frontend search
returned 502 for 9 minutes.

## Timeline
- 15:40 config change deploys inventory revision 00012.
- 15:41 frontend alert, error rate 100%.
- 15:43 frontend `/health/deep` reports `inventory.database`.
- 15:45 inventory logs: `could not connect to database at 'db-replica-old.internal'`.
- 15:49 DB_URL set back to `postgres://db.internal:5432/shop`. Recovered.

## Root cause
bad_env_var on inventory. Orders and frontend errors were upstream effects.

## Fix
set_env_var DB_URL to the db.internal URL.

## Lessons
- `/health/deep` on the frontend pointed straight at the failing component.
- Use the documented DB_URL from rb-02, not a value copied from logs.
