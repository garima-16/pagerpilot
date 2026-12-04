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
         "slow_dependency:inventory", "crash_loop:inventory"]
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


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", action="append")
    ap.add_argument("--traffic", type=float, default=12.0)
    args = ap.parse_args(argv)
    inv = Investigator()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    with OUT.open("a") as f:
        for case in args.case or CASES:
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
