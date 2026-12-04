"""Quick accuracy check for the Investigator alone (no Commander needed).

For each case: reset, inject the fault, run traffic so logs build up,
investigate, and grade against the fault's ground truth.

  python -m investigator.try_faults                 # all cases
  python -m investigator.try_faults --case crash_loop:inventory
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from investigator.rag import Investigator, request_for_now
from victim.faults import inject
from victim.infra import LOG_DIR, get_platform
from victim.monitor import Traffic

CASES = ["bad_revision:orders", "bad_env_var:inventory", "memory_leak:inventory",
         "slow_dependency:inventory", "crash_loop:inventory", "legacy_stock_source:inventory"]
OUT = Path(__file__).resolve().parents[1] / "evals" / "results" / "investigator_try.jsonl"


def run(case: str, inv: Investigator, traffic_s: float) -> dict:
    fault, service = case.split(":")
    p = get_platform()
    # Empty logs BEFORE the reset, so the healthy revisions' startup lines are
    # kept: they are the rollback targets. Truncate, never delete: running
    # services keep their file handles.
    for f in LOG_DIR.glob("*.log"):
        f.write_text("")
    p.reset_all()
    time.sleep(1)
    rec = inject(fault, service)
    tr = Traffic(p.url("frontend"), rps=4).start()
    time.sleep(traffic_s)
    start_tokens = (inv.client.usage.input, inv.client.usage.output)
    t0 = time.time()
    resp, trace = inv.investigate(request_for_now(incident_id=f"try-{fault}-{int(t0)}"))
    tr.stop()
    act = resp.suggested_action
    row = {
        "case": case, "root_cause": resp.root_cause.value,
        "root_cause_service": resp.root_cause_service.value,
        "confidence": resp.confidence, "rounds": resp.retrieval_rounds,
        "action": act.action.value if act else None, "params": act.params if act else None,
        "correct_cause": resp.root_cause.value == rec.expected_root_cause,
        "correct_service": resp.root_cause_service.value == rec.expected_root_cause_service,
        "correct_action": bool(act) and act.action.value in rec.accepted_actions,
        "citations": [e.id for e in resp.evidence],
        "dropped_citations": trace.dropped_citations, "rejected_action": trace.rejected_action,
        "seconds": round(time.time() - t0, 1),
        "tokens_in": inv.client.usage.input - start_tokens[0],
        "tokens_out": inv.client.usage.output - start_tokens[1],
        "model": inv.client.model, "trace": trace.rounds,
    }
    return row


def _apply(p, service: str, act) -> None:
    """Stand-in executor for this test only: no approval, no token, no caps.
    The real path is the Commander's guarded executor."""
    a, prm = act.action.value, act.params
    if a == "rollback_revision":
        p.rollback(service, prm["to_revision"])
    elif a == "set_env_var":
        p.set_env_var(service, prm["key"], prm["value"])
    elif a == "set_memory_limit":
        p.set_memory_limit(service, prm["mib"])
    elif a == "restart_service":
        p.restart(service)
    elif a == "scale_instances":
        p.scale(service, prm.get("min_instances", 0), prm.get("max_instances", 1))


def run_scenario(name: str, inv: Investigator, traffic_s: float, max_attempts: int = 3) -> dict:
    """Stand-in for the Commander's verify/revise loop, to test the Investigator
    on compound faults: investigate, fix, verify, and investigate again with
    previous_fix set when the system is still broken."""
    from datetime import datetime, timezone

    from victim.faults import SCENARIOS, inject_scenario
    from victim.smoke_test import broken, measure

    p = get_platform()
    for f in LOG_DIR.glob("*.log"):
        f.write_text("")
    p.reset_all()
    time.sleep(1)
    recs = inject_scenario(name)
    expected = [(r.expected_root_cause, r.service, r.accepted_actions) for r in recs]
    tr = Traffic(p.url("frontend"), rps=4).start()
    time.sleep(traffic_s)
    tr.stop()
    attempts, previous, healed = [], None, False
    start_tokens = (inv.client.usage.input, inv.client.usage.output)
    for n in range(1, max_attempts + 1):
        req = request_for_now(incident_id=f"try-{name}-{n}")
        if previous:
            req = req.model_copy(update={"previous_fix": previous})
        tr = Traffic(p.url("frontend"), rps=4).start()  # keep logs flowing
        resp, trace = inv.investigate(req)
        tr.stop()
        act = resp.suggested_action
        attempts.append({"attempt": n, "root_cause": resp.root_cause.value,
                         "service": resp.root_cause_service.value, "rounds": resp.retrieval_rounds,
                         "action": act.action.value if act else None,
                         "params": act.params if act else None,
                         "citations": [e.id for e in resp.evidence],
                         "dropped_citations": trace.dropped_citations})
        if not act:
            break
        _apply(p, resp.root_cause_service.value, act)
        m = measure(p, traffic_s)
        attempts[-1]["error_rate_after"] = m["error_rate"]
        if not broken(m):
            healed = True
            break
        previous = act
    got = [(a["root_cause"], a["service"]) for a in attempts]
    return {"case": f"scenario:{name}", "healed": healed, "attempts": attempts,
            "expected": [(c, s) for c, s, _ in expected],
            "correct_sequence": got == [(c, s) for c, s, _ in expected],
            "tokens_in": inv.client.usage.input - start_tokens[0],
            "tokens_out": inv.client.usage.output - start_tokens[1], "model": inv.client.model}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", action="append")
    ap.add_argument("--scenario", action="append", help="compound scenario, e.g. masked_leak")
    ap.add_argument("--traffic", type=float, default=12.0)
    args = ap.parse_args(argv)
    inv = Investigator()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    with OUT.open("a") as f:
        for name in args.scenario or []:
            row = run_scenario(name, inv, args.traffic)
            f.write(json.dumps(row, default=str) + "\n")
            print(f"{'PASS' if row['healed'] and row['correct_sequence'] else 'MISS'} "
                  f"scenario:{name}  healed={row['healed']}", flush=True)
            for a in row["attempts"]:
                print(f"   attempt {a['attempt']}: {a['root_cause']}@{a['service']} rounds={a['rounds']} "
                      f"-> {a['action']} {a['params']} -> error_rate {a.get('error_rate_after')}",
                      flush=True)
        for case in (args.case or ([] if args.scenario else CASES)):
            row = run(case, inv, args.traffic)
            f.write(json.dumps(row, default=str) + "\n")
            rows.append(row)
            ok = row["correct_cause"] and row["correct_service"] and row["correct_action"]
            print(f"{'PASS' if ok else 'MISS'} {case:26s} -> {row['root_cause']}@{row['root_cause_service']} "
                  f"conf={row['confidence']} rounds={row['rounds']} action={row['action']} {row['params']} "
                  f"({row['seconds']}s, {row['tokens_in']}+{row['tokens_out']} tok)", flush=True)
    get_platform().stop_all()
    good = sum(r["correct_cause"] and r["correct_service"] and r["correct_action"] for r in rows)
    print(f"{good}/{len(rows)} fully correct; results appended to {OUT.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
