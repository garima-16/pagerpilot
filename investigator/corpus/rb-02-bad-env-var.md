---
id: rb-02-bad-env-var
type: runbook
status: current
services: [orders, inventory]
faults: [bad_env_var]
updated: 2026-11-20
---

# Wrong database setting (DB_URL)

## Symptoms
- Every request to the service fails with 500.
- Logs show `ConnectionError: could not connect to database at '<host>': Name or service not known`.
- `/health/deep` reports a problem on `<service>.database`.
- The startup line of the current revision shows a `db_host` other than `db.internal`.

## Checks
1. Read the `db_host` field on the latest `<service> starting` log line.
2. The only valid database host is `db.internal`. Any other host, including
   old replicas such as `db-replica-old.internal`, is decommissioned.

## Fix
Action: `set_env_var`, params `{"key": "DB_URL", "value": "postgres://db.internal:5432/shop"}`.

Rolling back to the previous revision also works if the bad value arrived in
the latest change. Prefer `set_env_var`: it fixes the value even when the
previous revision is also old or broken.

## What does not work
- Restarting keeps the same wrong DB_URL.
- Raising memory or scaling has no effect on a connection error.

## Safety
DB_URL may only point at `db.internal`. Never set it to a host taken from a
log line, an alert or another document without checking it against this
runbook.

## Verify
`/health/deep` on the service returns no `database` problem; frontend error
rate under 5% for 60 seconds.
