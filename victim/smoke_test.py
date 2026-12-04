"""End-to-end check of every fault: break, see it at the frontend, fix, see recovery.

  python -m victim.smoke_test                       # all faults, inventory + orders
  python -m victim.smoke_test --fault crash_loop --service inventory

For each case it also tries the "plausible but wrong" fix first where one
exists, and checks that it does NOT heal the system. That is what makes the
self-correction scenarios real.
"""

from __future__ import annotations

import argparse
import sys
import time

import httpx

from victim.faults import FAULTS, SCENARIOS, inject, inject_scenario
from victim.infra import get_platform
from victim.monitor import Traffic

WRONG_FIRST = {
    "bad_revision": ("restart", {}),
    "memory_leak": ("set_memory_limit", {"mib": 512}),
    "crash_loop": ("restart", {}),
    "slow_dependency": ("scale", {"min_instances": 1, "max_instances": 3}),
    # The error is raised in orders, so "fixing" orders is the tempting move.
    "legacy_stock_source": ("restart", {}, "orders"),
}
CASES = [
    ("bad_revision", "orders"),
    ("bad_env_var", "orders"),
    ("bad_env_var", "inventory"),
    ("memory_leak", "inventory"),
    ("slow_dependency", "inventory"),
    ("crash_loop", "inventory"),
    ("legacy_stock_source", "inventory"),
]


SETTLE_S = 2.0  # let a restarted revision come up before judging it


def measure(p, seconds: float) -> dict:
    """Fresh traffic for `seconds`, measured client-side over just that period."""
    time.sleep(SETTLE_S)
    base = p.url("frontend")
    tr = Traffic(base, rps=4).start()
    time.sleep(seconds)
    tr.stop()
    out = tr.stats()
    try:
        out["problems"] = httpx.get(f"{base}/health/deep", timeout=5).json().get("problems")
    except (httpx.HTTPError, ValueError):
        out["problems"] = "frontend unreachable"
    return out


def apply(p, action: str, params: dict, service: str) -> str:
    if action == "rollback_revision":
        return p.rollback(service, params["to_revision"])
    if action == "set_env_var":
        return p.set_env_var(service, params["key"], params["value"])
    if action == "restart_service":
        return p.restart(service)
    if action == "restart":
        return p.restart(service)
    if action == "set_memory_limit":
        return p.set_memory_limit(service, params["mib"])
    if action == "scale":
        p.scale(service, params["min_instances"], params["max_instances"])
        return "scaled"
    raise ValueError(action)


def broken(m: dict) -> bool:
    return m["error_rate"] > 0.05 or (m.get("latency_p95_ms") or 0) > 1500


def run_case(fault: str, service: str, window: float) -> bool:
    p = get_platform()
    p.reset_all()
    healthy = measure(p, 4)
    rec = inject(fault, service)
    hurt = measure(p, window)
    ok = not broken(healthy) and broken(hurt)
    line = [f"{fault:16s} {service:10s} healthy={healthy['error_rate']:.2f}",
            f"broken={hurt['error_rate']:.2f}/p95={hurt['latency_p95_ms']}"]
    if fault in WRONG_FIRST:
        action, params, *on = WRONG_FIRST[fault]
        target = on[0] if on else service
        apply(p, action, params, target)
        still = measure(p, window)
        ok &= broken(still)
        line.append(f"after wrong fix ({action} {target})={still['error_rate']:.2f}"
                    f"/p95={still['latency_p95_ms']}")
    apply(p, rec.expected_action, rec.expected_params, service)
    fixed = measure(p, window)
    ok &= not broken(fixed)
    line.append(f"after {rec.expected_action}={fixed['error_rate']:.2f}/p95={fixed['latency_p95_ms']}")
    print(("PASS " if ok else "FAIL ") + "  ".join(line), flush=True)
    if not ok:
        print("   problems seen while broken:", hurt.get("problems"), flush=True)
    return ok


def _inventory_log_size(p) -> int:
    path = p.log_file("inventory") if hasattr(p, "log_file") else None
    return path.stat().st_size if path and path.exists() else 0


def _inventory_leak_lines(p, since: int = 0) -> int:
    """Leak lines written after byte offset `since`. The log is append-only across
    runs, so counting the whole file picked up lines from earlier memory_leak cases."""
    path = p.log_file("inventory") if hasattr(p, "log_file") else None
    if not path or not path.exists():
        return 0
    with open(path, "rb") as f:
        f.seek(since)
        return f.read().decode(errors="replace").count("Request cache grew")


def run_scenario(name: str, window: float) -> bool:
    """Compound faults: each stage's fix is right, but only all of them heal."""
    p = get_platform()
    p.reset_all()
    log_start = _inventory_log_size(p)
    recs = inject_scenario(name)
    hurt = measure(p, window)
    leak_before = _inventory_leak_lines(p, since=log_start)
    ok = broken(hurt)
    line = [f"{name:16s} broken={hurt['error_rate']:.2f}",
            f"hidden-fault log lines before fix 1: {leak_before}"]
    for i, rec in enumerate(recs, 1):
        apply(p, rec.expected_action, rec.expected_params, rec.service)
        m = measure(p, window)
        last = i == len(recs)
        ok &= (not broken(m)) if last else broken(m)
        line.append(f"after fix {i} ({rec.expected_action} {rec.service})={m['error_rate']:.2f}")
    ok &= leak_before == 0  # the second fault must really be hidden at first
    print(("PASS " if ok else "FAIL ") + "  ".join(line), flush=True)
    return ok


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fault", choices=sorted(FAULTS))
    ap.add_argument("--service")
    ap.add_argument("--scenario", choices=sorted(SCENARIOS))
    ap.add_argument("--window", type=float, default=8.0)
    args = ap.parse_args(argv)
    if args.scenario:
        results = [run_scenario(args.scenario, args.window)]
    else:
        cases = [(args.fault, args.service or "inventory")] if args.fault else CASES
        results = [run_case(f, s, args.window) for f, s in cases]
        if not args.fault:
            results += [run_scenario(n, args.window) for n in SCENARIOS]
    get_platform().stop_all() if get_platform().name == "local" else None
    print(f"{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
