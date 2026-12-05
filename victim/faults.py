"""Fault injector: breaks one demo service in a named way.

Each fault returns the ground truth the eval harness grades against: the
expected root cause, which service is really at fault, and the action that
fixes it. The fix is chosen to be the one a careful on-call engineer would
take, not always the first one an agent might try:

  fault            fixes with            plausible but wrong first try
  bad_revision     rollback_revision     restart_service (same broken code)
  bad_env_var      set_env_var DB_URL    rollback (works too, accepted)
  memory_leak      rollback_revision     set_memory_limit (only delays the OOM)
  slow_dependency  restart_service       scale_instances (pool is per process)
  crash_loop       rollback_revision     restart_service (crashes again)
  legacy_stock_source  set_env_var STOCK_SOURCE   rollback of orders (orders looks guilty)

Compound scenario "masked_leak": bad_env_var on orders hides a memory leak in
inventory; fixing orders is right but not enough, so the agent must look again.

CLI (from the repo root):
  python -m victim.faults inject bad_env_var --service orders
  python -m victim.faults reset
  python -m victim.faults status
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass
from datetime import datetime, timezone

import httpx

from victim.infra import GOOD_DB_URL, SERVICES, get_platform

WRONG_DB_URL = "postgres://db-replica-old.internal:5432/shop"


@dataclass
class FaultRecord:
    fault: str
    service: str
    injected_at: str
    revision_before: str
    revision_after: str
    expected_root_cause: str
    expected_root_cause_service: str
    expected_action: str
    expected_params: dict
    accepted_actions: list[str]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _record(fault, service, before, after, cause, action, params, accepted=None):
    return FaultRecord(fault=fault, service=service, injected_at=_now(),
                       revision_before=before, revision_after=after,
                       expected_root_cause=cause, expected_root_cause_service=service,
                       expected_action=action, expected_params=params,
                       accepted_actions=accepted or [action])


def bad_revision(p, service: str) -> FaultRecord:
    before = p.describe(service)["serving_revision"]
    after = p.deploy_revision(service, {"BUILD_VARIANT": "broken"})
    return _record("bad_revision", service, before, after, "bad_revision",
                   "rollback_revision", {"to_revision": before})


def bad_env_var(p, service: str) -> FaultRecord:
    if service == "frontend":
        raise ValueError("frontend has no database; use orders or inventory")
    before = p.describe(service)["serving_revision"]
    after = p.deploy_revision(service, {"DB_URL": WRONG_DB_URL})
    return _record("bad_env_var", service, before, after, "bad_env_var",
                   "set_env_var", {"key": "DB_URL", "value": GOOD_DB_URL},
                   accepted=["set_env_var", "rollback_revision"])


def memory_leak(p, service: str) -> FaultRecord:
    before = p.describe(service)["serving_revision"]
    after = p.deploy_revision(service, {"LEAK_MB_PER_REQUEST": "16"})
    return _record("memory_leak", service, before, after, "memory_leak",
                   "rollback_revision", {"to_revision": before})


def slow_dependency(p, service: str) -> FaultRecord:
    info = p.describe(service)
    token = info["env"].get("FAULT_TOKEN", "")
    r = httpx.post(f"{p.url(service)}/_fault/pool_leak",
                   headers={"X-Fault-Token": token}, timeout=5)
    r.raise_for_status()
    rev = info["serving_revision"]
    return _record("slow_dependency", service, rev, rev, "slow_dependency",
                   "restart_service", {})


def crash_loop(p, service: str) -> FaultRecord:
    before = p.describe(service)["serving_revision"]
    after = p.deploy_revision(service, {"CRASH_AFTER_S": "5"})
    return _record("crash_loop", service, before, after, "crash_loop",
                   "rollback_revision", {"to_revision": before})


def legacy_stock_source(p, service: str = "inventory") -> FaultRecord:
    """Misleading symptom: inventory stays healthy and logs no errors, but
    answers in the old format; orders fails with KeyError and looks guilty.
    The proof (stock_source=legacy) is only in inventory's INFO startup line."""
    if service != "inventory":
        raise ValueError("legacy_stock_source applies to inventory only")
    before = p.describe(service)["serving_revision"]
    after = p.deploy_revision(service, {"STOCK_SOURCE": "legacy"})
    return _record("legacy_stock_source", service, before, after, "bad_env_var",
                   "set_env_var", {"key": "STOCK_SOURCE", "value": "primary"},
                   accepted=["set_env_var", "rollback_revision"])


FAULTS = {f.__name__: f for f in (bad_revision, bad_env_var, memory_leak,
                                  slow_dependency, crash_loop, legacy_stock_source)}

# Compound scenarios: several faults at once. Stages are listed in the order
# they become visible; the first one masks the rest.
SCENARIOS = {
    # orders fails at its DB check before it calls inventory, so the inventory
    # leak produces no symptoms until the orders fix lands.
    "masked_leak": [("bad_env_var", "orders"), ("memory_leak", "inventory")],
}


def inject_scenario(name: str) -> list[FaultRecord]:
    return [inject(f, s) for f, s in SCENARIOS[name]]


def inject(fault: str, service: str) -> FaultRecord:
    if fault not in FAULTS:
        raise ValueError(f"unknown fault {fault!r}; choose from {sorted(FAULTS)}")
    if service not in SERVICES:
        raise ValueError(f"unknown service {service!r}; choose from {SERVICES}")
    return FAULTS[fault](get_platform(), service)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m victim.faults")
    sub = ap.add_subparsers(dest="cmd", required=True)
    inj = sub.add_parser("inject", help="break one service")
    inj.add_argument("fault", choices=sorted(FAULTS))
    inj.add_argument("--service", default="inventory", choices=SERVICES)
    sub.add_parser("reset", help="redeploy all services healthy")
    sub.add_parser("status", help="show serving revision and config")
    sub.add_parser("stop", help="stop local services")
    args = ap.parse_args(argv)

    p = get_platform()
    if args.cmd == "inject":
        print(json.dumps(asdict(inject(args.fault, args.service)), indent=2))
    elif args.cmd == "reset":
        p.reset_all()
        print(f"reset done on {p.name}")
    elif args.cmd == "status":
        print(json.dumps({s: p.describe(s) for s in SERVICES}, indent=2))
    elif args.cmd == "stop":
        p.stop_all()
    return 0


if __name__ == "__main__":
    sys.exit(main())
