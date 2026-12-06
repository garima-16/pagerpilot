"""Guarded executor: the ONLY code path that changes the demo system.

Checked in code, in this order, for every execute():
  1. The action is one of the five in shared.schemas.Action (typed; nothing else exists).
  2. The target is one of the three demo services.
  3. Params pass a per-action validator against LIVE state: a rollback target must
     be a real revision of that service other than the one serving; env values
     must be in shared.schemas.ENV_ALLOWLIST; memory and instance counts are bounded;
     unknown params are refused.
  4. A single-use approval token, minted only by a human approval for exactly this
     incident + action hash, unexpired, with a valid HMAC.
  5. Rate caps: per incident and per hour.
Then it calls victim.infra's platform (local processes or Cloud Run). No shell,
no free-form commands. The Investigator's validator (investigator/rag.py
_check_action) is a first filter; this one is the gate.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from shared.schemas import ENV_ALLOWLIST, Action, Service

from .config import settings
from .memory import Store, get_store


class ExecutorRefused(Exception):
    def __init__(self, rule: str, detail: str):
        super().__init__(f"{rule}: {detail}")
        self.rule = rule
        self.detail = detail


class PlatformError(Exception):
    """The approved, validated action failed in the platform (gcloud / Cloud Run). Not retried."""


class ProposedAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    incident_id: str
    service: Service
    action: Action
    params: dict[str, str | int] = Field(default_factory=dict)
    reason: str = Field(default="", max_length=600)

    def action_hash(self) -> str:
        payload = json.dumps({"i": self.incident_id, "s": self.service.value, "a": self.action.value,
                              "p": self.params}, sort_keys=True)
        return hashlib.sha256(payload.encode()).hexdigest()[:16]


MEMORY_MIB = range(128, 2049)
MAX_INSTANCES = range(1, 4)
MIN_INSTANCES = range(0, 2)


def _platform():
    from victim.infra import get_platform

    return get_platform()


def _only(params: dict[str, Any], allowed: set[str]) -> None:
    extra = set(params) - allowed - {"service"}
    if extra:
        raise ExecutorRefused("params", f"unexpected params {sorted(extra)}")


def validate(a: ProposedAction, describe=None) -> None:
    """Raise ExecutorRefused if the action is not allowed right now."""
    p = a.params
    if "service" in p and p["service"] != a.service.value:
        raise ExecutorRefused("scope", f"params name service {p['service']!r} but target is {a.service.value!r}")
    if a.action is Action.rollback_revision:
        _only(p, {"to_revision"})
        state = (describe or _platform().describe)(a.service.value)
        target = p.get("to_revision")
        if target not in state["revisions"]:
            raise ExecutorRefused("params", f"{target!r} is not a revision of {a.service.value}")
        if target == state["serving_revision"]:
            raise ExecutorRefused("params", f"{target!r} is already serving")
    elif a.action is Action.set_env_var:
        _only(p, {"key", "value"})
        if p.get("value") not in ENV_ALLOWLIST.get(str(p.get("key")), ()):
            raise ExecutorRefused("params", f"{p.get('key')}={p.get('value')!r} is not an allowed value")
    elif a.action is Action.set_memory_limit:
        _only(p, {"mib"})
        if not isinstance(p.get("mib"), int) or p["mib"] not in MEMORY_MIB:
            raise ExecutorRefused("params", f"mib {p.get('mib')!r} outside 128-2048")
    elif a.action is Action.scale_instances:
        _only(p, {"min_instances", "max_instances"})
        mx, mn = p.get("max_instances"), p.get("min_instances", 0)
        if not isinstance(mx, int) or mx not in MAX_INSTANCES or not isinstance(mn, int) or mn not in MIN_INSTANCES:
            raise ExecutorRefused("params", f"instances min={mn!r} max={mx!r} outside 0-1 / 1-3")
    elif a.action is Action.restart_service:
        _only(p, set())


# ------------------------------------------------------------------ approval tokens
def _sign(msg: str) -> str:
    return hmac.new(settings.approval_hmac_secret.encode(), msg.encode(), hashlib.sha256).hexdigest()[:32]


def mint_token(store: Store, a: ProposedAction, approver_id: str) -> str:
    """Called ONLY from the human approval path (Telegram webhook or eval approver)."""
    issued = int(time.time())
    sig = _sign(f"{a.incident_id}|{a.action_hash()}|{approver_id}|{issued}")
    token_id = f"{issued}.{sig}"
    store.put_token(token_id, {"incident_id": a.incident_id, "action_hash": a.action_hash(),
                               "approver_id": approver_id, "issued": issued})
    return token_id


def check_token(store: Store, a: ProposedAction, token_id: str | None) -> dict[str, Any]:
    if not token_id:
        raise ExecutorRefused("approval", "no approval token")
    tok = store.consume_token(token_id)
    if tok is None:
        raise ExecutorRefused("approval", "token unknown or already used")
    if tok["incident_id"] != a.incident_id or tok["action_hash"] != a.action_hash():
        raise ExecutorRefused("approval", "token was approved for a different action")
    if time.time() - tok["issued"] > settings.approval_ttl_s:
        raise ExecutorRefused("approval", "token expired")
    want = _sign(f"{tok['incident_id']}|{tok['action_hash']}|{tok['approver_id']}|{tok['issued']}")
    if not hmac.compare_digest(token_id.split(".", 1)[-1], want):
        raise ExecutorRefused("approval", "token signature mismatch")
    return tok


# ------------------------------------------------------------------ entry point
def apply(a: ProposedAction, platform=None) -> str:
    p, svc, prm = platform or _platform(), a.service.value, a.params
    if a.action is Action.rollback_revision:
        return p.rollback(svc, prm["to_revision"])
    if a.action is Action.set_env_var:
        return p.set_env_var(svc, prm["key"], prm["value"])
    if a.action is Action.set_memory_limit:
        return p.set_memory_limit(svc, prm["mib"])
    if a.action is Action.restart_service:
        return p.restart(svc)
    p.scale(svc, prm.get("min_instances", 0), prm["max_instances"])
    return "scaled"


def execute(a: ProposedAction, approval_token: str | None, store: Store | None = None, platform=None) -> str:
    store = store or get_store()
    validate(a, describe=(platform.describe if platform else None))     # 1-3
    check_token(store, a, approval_token)                                # 4
    if store.count_actions(incident_id=a.incident_id) >= settings.max_actions_per_incident:
        raise ExecutorRefused("rate", f"incident already had {settings.max_actions_per_incident} actions")
    if store.count_actions(since_ts=time.time() - 3600) >= settings.max_actions_per_hour:
        raise ExecutorRefused("rate", f"{settings.max_actions_per_hour} actions in the last hour")
    try:
        result = apply(a, platform)
    except Exception as e:  # noqa: BLE001 - surface the platform's reason, never crash the graph
        err = getattr(e, "stderr", None) or str(e)
        lines = [ln.strip() for ln in str(err).splitlines() if ln.strip()]
        reason = next((ln for ln in lines if "ERROR" in ln or "denied" in ln.lower()), lines[-1] if lines else repr(e))
        raise PlatformError(reason[:400]) from e
    store.record_action(a.incident_id, {"service": a.service.value, "action": a.action.value,
                                        "params": a.params, "hash": a.action_hash()})
    return result
