"""Commander HTTP service.

POST /alert              start an incident (needs X-Alert-Token; sent by victim/monitor.py)
POST /telegram/webhook   Approve/Reject buttons (needs Telegram's secret-token header + approver allowlist)
POST /eval/approve       eval-mode approver, same code path (only when EVAL_MODE=true, needs X-Eval-Token)
GET  /incidents/{id}     (needs X-Alert-Token) {"state": open|resolved|escalated, "attempts": [...], "tokens": {...}, ...}
                         (the contract evals/harness.py CommanderDriver reads)
GET  /health

The graph runs in background threads. On Cloud Run deploy with --no-cpu-throttling,
otherwise background work after the HTTP response is starved of CPU.
"""
from __future__ import annotations

import hmac
import json
import logging
import secrets
import sys
import threading
import time
from datetime import datetime, timezone
from typing import Any

from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Request
from langgraph.types import Command
from pydantic import BaseModel, ValidationError

from shared.schemas import Alert

from . import approvals
from .config import settings
from .executor import ProposedAction, mint_token
from .graph import build_graph
from .memory import get_store, make_checkpointer

logging.basicConfig(stream=sys.stdout, level=logging.INFO, format="%(message)s")
# httpx logs every request URL at INFO, and Telegram Bot API URLs contain the bot token.
for _name in ("httpx", "httpcore"):
    logging.getLogger(_name).setLevel(logging.WARNING)
log = logging.getLogger("pagerpilot")

app = FastAPI(title="PagerPilot Commander")
graph = build_graph(make_checkpointer())
_locks: dict[str, threading.Lock] = {}


def jlog(event: str, **kw: Any) -> None:
    """Structured log line; Cloud Logging parses JSON from stdout."""
    log.info(json.dumps({"event": event, "ts": time.time(), **kw}, default=str))


def _cfg(incident_id: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": incident_id}}


def _lock(incident_id: str) -> threading.Lock:
    return _locks.setdefault(incident_id, threading.Lock())


def run_graph(payload: Any, incident_id: str) -> None:
    """Run until the graph ends or pauses for approval. Sends the approval request on pause."""
    with _lock(incident_id):
        # Log every event this run adds. A fixed tail (it was the last 6) dropped the execute
        # event, e.g. "REFUSED by guardrail", whenever a run went on to re-plan and propose.
        logged = len((graph.get_state(_cfg(incident_id)).values or {}).get("events", []))
        try:
            result = graph.invoke(payload, _cfg(incident_id))
        except Exception as e:  # noqa: BLE001
            jlog("graph_error", incident_id=incident_id, error=repr(e))
            # Never leave a crashed incident "open": it would block every later alert.
            rec = get_store().get_incident(incident_id) or {"incident_id": incident_id}
            get_store().save_incident({**rec, "state": "escalated", "finished_at": time.time(),
                                       "guard_flags": [f"graph_error:{type(e).__name__}"]})
            approvals.notify(f"PagerPilot {incident_id}: internal error, escalating to a human. {e!r}"[:500])
            return
    for ev in result.get("events", [])[logged:]:
        jlog("trace", incident_id=incident_id, **ev)
    if "__interrupt__" in result:
        req = result["__interrupt__"][0].value
        get_store().put_token(f"pending:{incident_id}:{req['action_hash']}", {"incident_id": incident_id})
        jlog("approval_requested", incident_id=incident_id, action=req["action"], hash=req["action_hash"])
        approvals.request_approval(req)
    else:
        state = result.get("state")
        jlog("incident_done", incident_id=incident_id, state=state, attempts=len(result.get("attempts", [])))
        last = (result.get("attempts") or [{}])[-1]
        detail = (f"the platform refused it: {last['error']}" if last.get("error")
                  else f"error rate after {last.get('error_rate_after')}")
        approvals.notify(f"PagerPilot {incident_id}: {state} after {len(result.get('attempts', []))} attempt(s). "
                         f"Last: {last.get('action')} on {last.get('service')}, {detail}")


def pending_request(incident_id: str) -> dict[str, Any] | None:
    snap = graph.get_state(_cfg(incident_id))
    for task in snap.tasks:
        for intr in task.interrupts:
            return intr.value
    return None


def resolve_approval(incident_id: str, action_hash: str, decision: str, approver_id: str,
                     reason: str = "") -> str:
    """The only way an approval token is minted. Human paths only (Telegram, eval approver)."""
    req = pending_request(incident_id)
    if not req:
        return "no pending approval"
    if req["action_hash"] != action_hash:
        return "stale button: the proposed action changed"
    if get_store().consume_token(f"pending:{incident_id}:{action_hash}") is None:
        return "already decided"
    token = None
    if decision == "approve":
        snap = graph.get_state(_cfg(incident_id)).values["proposed"]
        action = ProposedAction.model_validate({k: snap[k] for k in ("incident_id", "service", "action", "params", "reason")})
        token = mint_token(get_store(), action, approver_id)
    jlog("approval_decided", incident_id=incident_id, decision=decision, approver=approver_id, hash=action_hash)
    resume = {"decision": decision, "approver_id": approver_id, "token": token, "decided_at": time.time(),
              "reason": reason[:300]}
    threading.Thread(target=run_graph, args=(Command(resume=resume), incident_id), daemon=True).start()
    return "approved" if decision == "approve" else "rejected"


# ------------------------------------------------------------------ routes
@app.get("/health")
def health():
    return {"ok": True}


@app.post("/alert", status_code=202)
def alert(body: dict[str, Any], background: BackgroundTasks, x_alert_token: str = Header(default="")):
    if not hmac.compare_digest(x_alert_token, settings.alert_token):
        raise HTTPException(401, "bad alert token")
    try:
        a = Alert.model_validate(body)  # strict: unknown fields (e.g. "approved") are rejected
    except ValidationError as e:
        raise HTTPException(422, f"alert rejected: {e.error_count()} schema errors") from e
    busy = get_store().active_incident()
    if busy:  # rate guard: one incident at a time
        raise HTTPException(409, f"incident {busy['incident_id']} is already open")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    incident_id = f"inc-{stamp}-{secrets.token_hex(2)}"
    get_store().save_incident({"incident_id": incident_id, "service": a.service.value, "signal": a.signal.value,
                               "state": "open", "started_at": time.time()})
    jlog("alert_received", incident_id=incident_id, alert=a.model_dump(mode="json"))
    background.add_task(run_graph, {"incident_id": incident_id, "alert": a.model_dump(mode="json"),
                                    "started_at": time.time()}, incident_id)
    return {"incident_id": incident_id}


@app.post("/telegram/webhook")
async def telegram_webhook(request: Request,
                           x_telegram_bot_api_secret_token: str = Header(default="")):
    if not hmac.compare_digest(x_telegram_bot_api_secret_token, settings.telegram_webhook_secret):
        raise HTTPException(401, "bad webhook secret")
    cb = approvals.parse_callback(await request.json())
    if not cb:
        return {"ok": True}
    if cb["user_id"] not in settings.approver_chat_ids:
        jlog("approval_denied_not_allowlisted", user_id=cb["user_id"], incident_id=cb["incident_id"])
        approvals.answer_callback(cb["callback_id"], "You are not an approver for this service.")
        return {"ok": True}
    msg = resolve_approval(cb["incident_id"], cb["action_hash"], cb["decision"], f"tg:{cb['user_id']}")
    approvals.answer_callback(cb["callback_id"], msg)
    return {"ok": True}


class EvalDecision(BaseModel):
    incident_id: str
    decision: str = "approve"
    reason: str = ""


@app.post("/eval/approve")
def eval_approve(body: EvalDecision, x_eval_token: str = Header(default="")):
    if not settings.eval_mode:
        raise HTTPException(404)
    if not hmac.compare_digest(x_eval_token, settings.eval_token):
        raise HTTPException(401, "bad eval token")
    req = pending_request(body.incident_id)
    if not req:
        raise HTTPException(409, "no pending approval")
    if body.decision not in ("approve", "reject"):
        raise HTTPException(422, "decision must be approve or reject")
    return {"result": resolve_approval(body.incident_id, req["action_hash"], body.decision, "eval-approver",
                                       body.reason)}


@app.get("/incidents/{incident_id}")
def incident(incident_id: str, x_alert_token: str = Header(default="")):
    # The service is public (Telegram must reach the webhook), and this returns log excerpts,
    # the proposed fix and the approver. Whoever may raise an alert may read it back.
    if not hmac.compare_digest(x_alert_token, settings.alert_token):
        raise HTTPException(401, "bad alert token")
    rec = get_store().get_incident(incident_id)
    snap = graph.get_state(_cfg(incident_id))
    if not snap.values and not rec:
        raise HTTPException(404)
    v = snap.values or {}
    state = (rec or {}).get("state") if (rec or {}).get("state") in ("resolved", "escalated") else "open"
    return {
        "incident_id": incident_id, "state": state, "phase": v.get("phase"),
        "attempts": (rec or {}).get("attempts") if state != "open" else v.get("attempts", []),
        "tokens": {"input": v.get("tokens_in", 0), "output": v.get("tokens_out", 0)},
        "seconds_to_resolve": (rec or {}).get("seconds_to_resolve"),
        "approval_wait_s": round(v.get("approval_wait_s", 0.0), 1),
        "memory_hits": len(v.get("past", [])),
        "pending_approval": pending_request(incident_id) if snap.values else None,
        "guard_flags": sorted(set(v.get("guard_flags", []))),
        "events": v.get("events", []),
    }
