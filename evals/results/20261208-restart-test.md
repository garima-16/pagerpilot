# Restart test: a pending approval survives a Commander redeploy (2026-12-08)

**Claim tested:** incident state does not live in the Commander's process. A
paused run can be finished by a different Cloud Run revision after a redeploy.
This is the assignment's §4 requirement that "long-term state must survive instance
replacement, restarts, and redeployment".

**Setup:** Cloud Run, project `pagerpilot-csci599`, `CHECKPOINTER=firestore`
(`commander/memory.py`, `make_checkpointer()` → `FirestoreSaver`). Fault:
`bad_env_var` on `pp-orders` (`python -m victim.faults inject bad_env_var --service orders`).
Alert sent by `python -m victim.monitor watch --once`. Approval by a real Telegram tap.

**Procedure:**
1. Inject the fault and send the alert.
2. Wait for the Telegram approval request. Don't tap it.
3. Redeploy the Commander with `gcloud run services update pp-commander --update-env-vars RESTART_TEST=<ts>`,
   which creates a new revision and moves 100% of traffic to it.
4. Tap Approve on the original Telegram message.

## Result: passed (incident `inc-20261208-074955-09c9`)

From Cloud Logging, filtered on `jsonPayload.incident_id` (times UTC):

| Time | Revision | Node | Event |
|---|---|---|---|
| 07:49:55 | `pp-commander-00011-zq5` | – | alert received |
| 07:50:19 | `pp-commander-00011-zq5` | load_memory | 3 similar past incidents |
| 07:50:19 | `pp-commander-00011-zq5` | investigate | root cause bad_env_var in orders |
| 07:50:19 | `pp-commander-00011-zq5` | propose | set_env_var {'key': 'DB_URL', ...} on orders; approval request sent, graph paused at `interrupt()` |
| – | – | – | **Commander redeployed → `pp-commander-00012-lv4`** |
| 07:52:05 | `pp-commander-00012-lv4` | – | Telegram callback received by the new revision |
| 07:53:03 | `pp-commander-00012-lv4` | approve | approved by a human (Telegram) |
| 07:53:03 | `pp-commander-00012-lv4` | execute | applied set_env_var on orders |
| 07:53:03 | `pp-commander-00012-lv4` | verify | healthy |
| 07:53:03 | `pp-commander-00012-lv4` | remember | saved as resolved |

The run was proposed and paused by revision `00011`, then resumed, executed and
verified by revision `00012`. The new revision had never seen the incident in
memory. Two stores made that possible:

- **The paused graph** was in Firestore (`lg_checkpoints`). `Command(resume=...)` in
  `commander/main.py`, `resolve_approval()`, loaded it on the new revision.
- **The approval check** could run on the new revision. The action hash the tap had
  to match is part of that checkpoint. The single-use approval token is minted into
  Firestore (`approval_tokens`), signed with `APPROVAL_HMAC_SECRET` from Secret Manager.

Telegram showed the approval request at 23:50 PT and "resolved after 1 attempt(s),
error rate after 0.0" at 23:53 PT.

## A second observation (incident `inc-20261208-074256-32d5`)

In an earlier attempt the approval was tapped at 07:44:11, before the redeploy at
07:44:44. Cloud Run let the old revision `00010` finish the run it already had in
progress. It applied the fix, verified it and saved the incident at 07:45:10, even
though the new revision was already serving. Redeploying the Commander therefore does
not cut off a fix that is already running.
