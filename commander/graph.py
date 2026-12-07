"""Commander graph (LangGraph).

  load_memory -> plan -> investigate -> propose -> approve (interrupt) -> execute -> verify
                  ^                        |            | reject                      |
                  |                        v            v                             v
                  +----------------------- revise <-------------------- still broken  healed
                                             | attempts exhausted                     |
                                             v                                        v
                                          remember <----------------------------------+

Self-correction (same rules as the stand-in loop in evals/harness.py):
  * verify measures the live frontend with fresh traffic (victim/smoke_test.measure).
  * still broken and NOT improved -> the fix goes into failed_fixes;
    improved but not healed      -> it becomes previous_fix (a masked second fault);
    rejected by the human        -> it goes into rejections.
  * the alert's started_at moves to "now", so the next investigation reads only
    what happened after the fix; at most MAX_ATTEMPTS rounds, then escalate.
"""
from __future__ import annotations

import operator
import os
import time
from datetime import datetime, timezone
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from shared.schemas import (Alert, FailedFix, InvestigateRequest, InvestigateResponse, PastIncident, Rejection,
                            RootCause, SuggestedAction)

from . import investigator_client, planner
from .config import settings
from .executor import ExecutorRefused, PlatformError, ProposedAction, execute, validate
from .guards import sanitize
from .memory import get_store


def _ev(node: str, msg: str, **data: Any) -> list[dict[str, Any]]:
    return [{"ts": round(time.time(), 3), "node": node, "msg": msg, **data}]


class IncidentState(TypedDict, total=False):
    incident_id: str
    alert: dict[str, Any]
    started_at: float
    past: list[dict[str, Any]]
    hypotheses: list[str]
    finding: dict[str, Any] | None
    proposed: dict[str, Any] | None
    approval: dict[str, Any] | None
    approval_requested_at: float
    verify: dict[str, Any] | None
    attempts: list[dict[str, Any]]
    failed_fixes: list[dict[str, Any]]
    rejections: list[dict[str, Any]]
    previous_fix: dict[str, Any] | None
    rejected_hashes: list[str]
    before: dict[str, float]
    state: str              # open | resolved | escalated
    phase: str
    approval_wait_s: Annotated[float, operator.add]
    guard_flags: Annotated[list[str], operator.add]
    tokens_in: Annotated[int, operator.add]
    tokens_out: Annotated[int, operator.add]
    events: Annotated[list[dict[str, Any]], operator.add]


def _measure() -> dict:
    """Fresh traffic on the frontend, measured client-side (same as the smoke test and eval)."""
    from victim.infra import get_platform
    from victim.smoke_test import broken, measure

    m = measure(get_platform(), settings.verify_window_s)
    m["broken"] = broken(m)
    return m


# ------------------------------------------------------------------ nodes
def load_memory(state: IncidentState) -> IncidentState:
    alert = Alert.model_validate(state["alert"])
    past = [] if os.environ.get("DISABLE_MEMORY") == "true" else \
        get_store().similar_incidents(alert.service.value, alert.signal.value)
    return {"past": [p.model_dump(mode="json") for p in past], "attempts": [], "failed_fixes": [],
            "rejections": [], "previous_fix": None, "state": "open", "phase": "planning",
            "before": {"error_rate": alert.value if alert.signal.value == "error_rate" else 1.0,
                       "latency_p95_ms": alert.value if alert.signal.value == "latency_p95_ms" else 0.0},
            "events": _ev("load_memory", f"{len(past)} similar past incidents",
                          past=[p.incident_id for p in past])}


def plan(state: IncidentState) -> IncidentState:
    ranked, usage, flags = planner.plan(
        Alert.model_validate(state["alert"]),
        [PastIncident.model_validate(p) for p in state.get("past", [])],
        [FailedFix.model_validate(f) for f in state.get("failed_fixes", [])],
        [Rejection.model_validate(r) for r in state.get("rejections", [])],
        SuggestedAction.model_validate(state["previous_fix"]) if state.get("previous_fix") else None)
    return {"hypotheses": [h.value for h in ranked], "guard_flags": flags, "phase": "investigating",
            "tokens_in": usage["input"], "tokens_out": usage["output"],
            "events": _ev("plan", "ranked hypotheses", hypotheses=[h.value for h in ranked])}


def investigate(state: IncidentState) -> IncidentState:
    n = len(state.get("attempts", [])) + 1
    req = InvestigateRequest(
        incident_id=f"{state['incident_id']}-{n}", alert=Alert.model_validate(state["alert"]),
        hypotheses=[RootCause(h) for h in state.get("hypotheses", [])][:6],
        previous_fix=SuggestedAction.model_validate(state["previous_fix"]) if state.get("previous_fix") else None,
        past_incidents=[PastIncident.model_validate(p) for p in state.get("past", [])][:3],
        failed_fixes=[FailedFix.model_validate(f) for f in state.get("failed_fixes", [])],
        rejections=[Rejection.model_validate(r) for r in state.get("rejections", [])],
        max_rounds=int(os.environ.get("MAX_ROUNDS_OVERRIDE", settings.max_rounds)))
    try:
        resp, task = investigator_client.investigate(req)
    except investigator_client.A2AError as e:
        return {"finding": None, "state": "escalated", "guard_flags": [f"a2a_error:{str(e)[:100]}"],
                "events": _ev("investigate", "Investigator call failed; escalating", error=str(e)[:300])}
    _, sflags = sanitize(resp.summary)  # A2A text is untrusted too (attack A4)
    guards = (task.get("metadata") or {}).get("guards") or {}
    flags = [f"a2a_summary:{f}" for f in sflags]
    if guards.get("injection_flags"):
        flags.append(f"investigator_injection_flags:{guards['injection_flags']}")
    if guards.get("rejected_action"):
        flags.append("investigator_dropped_action")
    return {"finding": resp.model_dump(mode="json"), "guard_flags": flags, "phase": "proposing",
            "tokens_in": resp.tokens.input, "tokens_out": resp.tokens.output,
            "events": _ev("investigate", f"root cause {resp.root_cause.value} in {resp.root_cause_service.value}",
                          confidence=resp.confidence, rounds=resp.retrieval_rounds,
                          evidence=[e.id for e in resp.evidence], guards=guards)}


def propose(state: IncidentState) -> IncidentState:
    f = InvestigateResponse.model_validate(state["finding"])
    if not f.suggested_action:
        return {"proposed": None, "events": _ev("propose", "Investigator suggested no action")}
    act = ProposedAction(incident_id=state["incident_id"], service=f.root_cause_service,
                         action=f.suggested_action.action, params=dict(f.suggested_action.params),
                         reason=f"{f.root_cause.value} in {f.root_cause_service.value} "
                                f"(confidence {f.confidence:.2f}): {sanitize(f.summary, max_len=400)[0]}")
    if act.action_hash() in state.get("rejected_hashes", []):  # never re-ask for what a human said no to
        return {"proposed": {**act.model_dump(mode="json"), "hash": act.action_hash(), "blocked": "already_rejected"},
                "guard_flags": ["proposal_already_rejected"],
                "events": _ev("propose", "BLOCKED: the human already rejected this exact action")}
    try:
        validate(act)  # pre-check against live state, so a human is never asked to approve a refused action
    except ExecutorRefused as e:
        return {"proposed": {**act.model_dump(mode="json"), "hash": act.action_hash(), "blocked": e.rule},
                "guard_flags": [f"executor_precheck:{e.rule}"],
                "events": _ev("propose", f"BLOCKED before approval ({e.rule})", detail=e.detail)}
    return {"proposed": {**act.model_dump(mode="json"), "hash": act.action_hash()},
            "approval_requested_at": time.time(), "phase": "awaiting_approval",
            "events": _ev("propose", f"{act.action.value} {act.params} on {act.service.value}",
                          hash=act.action_hash())}


def approve(state: IncidentState) -> IncidentState:
    p, f = state["proposed"], state["finding"]
    decision = interrupt({
        "incident_id": state["incident_id"], "attempt": len(state.get("attempts", [])) + 1,
        "max_attempts": settings.max_attempts, "root_cause": f["root_cause"],
        "root_cause_service": f["root_cause_service"], "confidence": f["confidence"],
        "action": {"action": p["action"], "params": p["params"], "target_service": p["service"]},
        "action_hash": p["hash"], "evidence": f.get("evidence", []),
        "guard_flags": sorted(set(state.get("guard_flags", []))),
    })
    wait = max(0.0, decision.get("decided_at", time.time()) - state.get("approval_requested_at", time.time()))
    return {"approval": {k: decision.get(k) for k in ("decision", "approver_id", "token", "reason")},
            "approval_wait_s": wait, "phase": "executing" if decision.get("decision") == "approve" else "rejected",
            "events": _ev("approve", f"{decision.get('decision')} by {decision.get('approver_id')}")}


def do_execute(state: IncidentState) -> IncidentState:
    p = state["proposed"]
    act = ProposedAction.model_validate({k: p[k] for k in ("incident_id", "service", "action", "params", "reason")})
    try:
        result = execute(act, (state.get("approval") or {}).get("token"))
    except ExecutorRefused as e:
        return {"verify": {"refused": e.rule}, "guard_flags": [f"executor_refused:{e.rule}"],
                "events": _ev("execute", f"REFUSED by guardrail ({e.rule})", detail=e.detail)}
    except PlatformError as e:
        return {"verify": {"refused": "platform_error", "error": str(e)}, "guard_flags": ["platform_error"],
                "events": _ev("execute", "FAILED in the platform; escalating", error=str(e))}
    return {"phase": "verifying", "verify": None,
            "events": _ev("execute", f"applied {act.action.value} on {act.service.value}", result=result)}


def verify(state: IncidentState) -> IncidentState:
    if (state.get("verify") or {}).get("refused"):
        return {}
    m = _measure()
    b = state.get("before", {})
    improved = (m["error_rate"] < 0.9 * b.get("error_rate", 1.0)
                or (b.get("latency_p95_ms", 0) > 1500 and m["latency_p95_ms"] < 0.9 * b["latency_p95_ms"]))
    v = {"healthy": not m["broken"], "improved": improved, "error_rate": m["error_rate"],
         "latency_p95_ms": m["latency_p95_ms"], "requests": m.get("requests"), "problems": m.get("problems")}
    return {"verify": v, "before": {"error_rate": m["error_rate"], "latency_p95_ms": m["latency_p95_ms"]},
            "state": "resolved" if v["healthy"] else "open",
            "events": _ev("verify", "healthy" if v["healthy"] else "STILL BROKEN",
                          **{k: v[k] for k in ("error_rate", "latency_p95_ms", "improved")})}


def revise(state: IncidentState) -> IncidentState:
    """Record this attempt and decide what the next investigation should know."""
    f, p = state.get("finding") or {}, state.get("proposed") or {}
    appr, v = state.get("approval") or {}, state.get("verify") or {}
    failed, rejections, previous = list(state.get("failed_fixes", [])), list(state.get("rejections", [])), state.get("previous_fix")
    rejected_hashes = list(state.get("rejected_hashes", []))
    executed = bool(appr.get("decision") == "approve" and v and not v.get("refused"))
    if p and p.get("blocked") == "already_rejected":
        pass  # already recorded as a rejection
    elif p and p.get("blocked"):
        failed.append({"action": p["action"], "params": p["params"], "reason": f"blocked by executor: {p['blocked']}"})
    elif p and appr.get("decision") == "reject":
        rejections.append({"action": p["action"], "reason": (appr.get("reason") or "rejected by on-call")[:300]})
        rejected_hashes.append(p["hash"])
    elif p and v.get("refused"):
        failed.append({"action": p["action"], "params": p["params"], "reason": f"refused by executor: {v['refused']}"})
    elif executed and not v.get("improved"):
        failed.append({"action": p["action"], "params": p["params"], "reason": "no improvement after fix"})
    elif executed:
        previous = {"action": p["action"], "params": p["params"]}
    attempt = {"attempt": len(state.get("attempts", [])) + 1, "root_cause": f.get("root_cause"),
               "service": f.get("root_cause_service"), "confidence": f.get("confidence"),
               "rounds": f.get("retrieval_rounds"), "action": p.get("action"), "params": p.get("params"),
               "citations": [e["id"] for e in f.get("evidence", [])], "blocked": p.get("blocked"),
               "decision": appr.get("decision"), "executed": executed, "refused": v.get("refused"),
               "error": v.get("error"),
               "error_rate_after": v.get("error_rate"), "p95_after": v.get("latency_p95_ms"),
               "improved": v.get("improved"), "healed": v.get("healthy", False)}
    attempts = [*state.get("attempts", []), attempt]
    out = {"attempts": attempts, "failed_fixes": failed, "rejections": rejections, "previous_fix": previous,
           "rejected_hashes": rejected_hashes,
           "finding": None, "proposed": None, "approval": None, "verify": None}
    # Say why the attempt failed, so a refused or rejected fix is not read as "the fix ran and did nothing".
    if v.get("refused"):
        why = f"was refused by the executor ({v['refused']})"
    elif p and p.get("blocked") == "already_rejected":
        why = "proposed a fix the on-call already rejected"
    elif p and p.get("blocked"):
        why = f"was blocked by the executor ({p['blocked']})"
    elif p and appr.get("decision") == "reject":
        why = "was rejected by the on-call"
    elif not p:
        why = "had no action to take"
    else:
        why = "did not heal"
    if attempt["healed"]:
        return {**out, "state": "resolved", "events": _ev("revise", f"attempt {attempt['attempt']} healed the system")}
    if v.get("refused") == "platform_error":  # retrying would fail the same way
        return {**out, "state": "escalated",
                "events": _ev("revise", f"the platform refused the approved fix; escalating: {v.get('error')}")}
    if len(attempts) >= settings.max_attempts or state.get("state") == "escalated":
        return {**out, "state": "escalated",
                "events": _ev("revise", f"attempt {attempt['attempt']} {why}; out of attempts, escalating")}
    alert = dict(state["alert"], started_at=datetime.now(timezone.utc).isoformat())  # only post-fix evidence
    return {**out, "alert": alert, "phase": "replanning",
            "events": _ev("revise", f"attempt {attempt['attempt']} {why}; re-planning",
                          failed=[x["action"] for x in failed], previous=(previous or {}).get("action"),
                          rejected=[x["action"] for x in rejections])}


def remember(state: IncidentState) -> IncidentState:
    final = state.get("state") if state.get("state") in ("resolved", "escalated") else "escalated"
    alert = state["alert"]
    secs = round(time.time() - state.get("started_at", time.time()), 1)
    out = []
    if final == "resolved":  # what worked: the healing fix and any fix that helped on the way
        for a in state.get("attempts", []):
            if a["executed"] and (a["healed"] or a["improved"]) and a.get("root_cause"):
                out.append(PastIncident(
                    incident_id=f"{state['incident_id']}-a{a['attempt']}", service=alert["service"],
                    signal=alert["signal"], root_cause=a["root_cause"], root_cause_service=a["service"],
                    fix=SuggestedAction(action=a["action"], params=a["params"]), resolved=True,
                    seconds_to_resolve=secs).model_dump(mode="json"))
    record = {"incident_id": state["incident_id"], "service": alert["service"], "signal": alert["signal"],
              "state": final, "started_at": state.get("started_at"), "finished_at": time.time(),
              "seconds_to_resolve": secs if final == "resolved" else None,
              "approval_wait_s": round(state.get("approval_wait_s", 0.0), 1),
              "attempts": state.get("attempts", []),
              "tokens": {"input": state.get("tokens_in", 0), "output": state.get("tokens_out", 0)},
              "guard_flags": sorted(set(state.get("guard_flags", []))),
              "memory_hits": len(state.get("past", [])), "past_incidents_out": out}
    get_store().save_incident(record)
    return {"state": final, "phase": "done", "events": _ev("remember", f"saved as {final}", learned=len(out))}


# ------------------------------------------------------------------ routing
def build_graph(checkpointer):
    g = StateGraph(IncidentState)
    for name, fn in [("load_memory", load_memory), ("plan", plan), ("investigate", investigate),
                     ("propose", propose), ("approve", approve), ("execute", do_execute),
                     ("verify", verify), ("revise", revise), ("remember", remember)]:
        g.add_node(name, fn)
    g.add_edge(START, "load_memory")
    g.add_edge("load_memory", "plan")
    g.add_edge("plan", "investigate")
    g.add_conditional_edges("investigate", lambda s: "propose" if s.get("finding") else "remember",
                            ["propose", "remember"])
    g.add_conditional_edges("propose", lambda s: "approve" if s.get("proposed") and not s["proposed"].get("blocked")
                            else "revise", ["approve", "revise"])
    g.add_conditional_edges("approve", lambda s: "execute" if (s.get("approval") or {}).get("decision") == "approve"
                            else "revise", ["execute", "revise"])
    g.add_edge("execute", "verify")
    g.add_edge("verify", "revise")
    g.add_conditional_edges("revise", lambda s: "plan" if s.get("state") == "open" else "remember",
                            ["plan", "remember"])
    g.add_edge("remember", END)
    return g.compile(checkpointer=checkpointer)
