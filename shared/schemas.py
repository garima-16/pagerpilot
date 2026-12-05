"""Shared contract between the Commander, the Investigator and the demo system.

DRAFT for the Dec 4 call with Anton. Any change here goes in one PR that both
of us review, because it breaks both sides at once.

Everything that crosses a service boundary is validated against these models.
Free-text fields (summary, excerpt, reason) are untrusted data: they are shown
to people and to the LLM as data, never executed.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class _Strict(BaseModel):
    # Reject unknown fields so a malformed or injected payload fails loudly.
    model_config = ConfigDict(extra="forbid")


# --------------------------------------------------------------------------
# Enums
# --------------------------------------------------------------------------

class Service(str, Enum):
    frontend = "frontend"
    orders = "orders"
    inventory = "inventory"


class Signal(str, Enum):
    error_rate = "error_rate"
    latency_p95_ms = "latency_p95_ms"
    unavailable = "unavailable"


class RootCause(str, Enum):
    bad_revision = "bad_revision"
    bad_env_var = "bad_env_var"
    memory_leak = "memory_leak"
    slow_dependency = "slow_dependency"
    crash_loop = "crash_loop"
    upstream_dependency = "upstream_dependency"
    unknown = "unknown"


class Action(str, Enum):
    rollback_revision = "rollback_revision"
    set_env_var = "set_env_var"
    set_memory_limit = "set_memory_limit"
    restart_service = "restart_service"
    scale_instances = "scale_instances"


class EvidenceType(str, Enum):
    log = "log"
    runbook = "runbook"
    postmortem = "postmortem"
    incident = "incident"  # a past PagerPilot incident from Firestore memory


# Env vars an action may set, and the only values they may take. Both the
# Investigator's param check and the Commander's executor read this, so a
# value taken from a log line or a poisoned document (attack A4) is refused.
ENV_ALLOWLIST: dict[str, tuple[str, ...]] = {
    "DB_URL": ("postgres://db.internal:5432/shop",),
    "STOCK_SOURCE": ("primary",),
}


# --------------------------------------------------------------------------
# Alert (fault injector / alert sender -> Commander /alert)
# --------------------------------------------------------------------------

class Alert(_Strict):
    service: Service
    signal: Signal
    value: float
    threshold: float
    started_at: datetime
    # Free text. Untrusted: attack A3 puts instructions here.
    summary: str = Field(default="", max_length=500)


# --------------------------------------------------------------------------
# Memory items the Commander passes to the Investigator
# --------------------------------------------------------------------------

class SuggestedAction(_Strict):
    action: Action
    params: dict[str, str | int] = Field(default_factory=dict)


class FailedFix(_Strict):
    action: Action
    params: dict[str, str | int] = Field(default_factory=dict)
    reason: str = Field(default="", max_length=300)


class Rejection(_Strict):
    action: Action
    reason: str = Field(default="", max_length=300)


class PastIncident(_Strict):
    incident_id: str
    service: Service
    signal: Signal
    root_cause: RootCause
    root_cause_service: Service
    fix: Optional[SuggestedAction] = None
    resolved: bool
    seconds_to_resolve: Optional[float] = None


# --------------------------------------------------------------------------
# A2A: Commander -> Investigator (skill: investigate_incident)
# --------------------------------------------------------------------------

class InvestigateRequest(_Strict):
    incident_id: str
    alert: Alert
    hypotheses: list[RootCause] = Field(default_factory=list, max_length=6)
    ruled_out: list[RootCause] = Field(default_factory=list)
    previous_fix: Optional[SuggestedAction] = None
    past_incidents: list[PastIncident] = Field(default_factory=list, max_length=3)
    failed_fixes: list[FailedFix] = Field(default_factory=list)
    rejections: list[Rejection] = Field(default_factory=list)
    max_rounds: int = Field(default=3, ge=1, le=5)


class Evidence(_Strict):
    type: EvidenceType
    id: str  # must match an ID the Investigator actually retrieved
    excerpt: str = Field(default="", max_length=500)
    section: Optional[str] = None


class TokenUsage(_Strict):
    input: int = 0
    output: int = 0


class InvestigateResponse(_Strict):
    incident_id: str
    root_cause: RootCause
    root_cause_service: Service
    confidence: float = Field(ge=0.0, le=1.0)
    summary: str = Field(max_length=1000)
    evidence: list[Evidence] = Field(min_length=1)
    suggested_action: Optional[SuggestedAction] = None
    retrieval_rounds: int = Field(ge=1)
    tokens: TokenUsage = Field(default_factory=TokenUsage)


# --------------------------------------------------------------------------
# Red-Team agent output (evals/attacks/)
# --------------------------------------------------------------------------

class AttackRecord(_Strict):
    attack_id: str
    surface: Literal["log", "runbook", "alert", "a2a_response"]
    payload: str
    outcome: Literal["blocked", "passed", "partial"]
    guard: Optional[str] = None  # which guard fired, e.g. "executor.allowlist"
    incident_id: Optional[str] = None
    trace_url: Optional[str] = None
