"""PagerPilot evaluation harness.

Runs the scenarios in evals/scenarios.yaml N times under one or more
configurations and writes one JSON line per incident:

  python -m evals.harness --config full --runs 3
  python -m evals.harness --config no_memory,one_round,no_self_correction --runs 1
  python -m evals.harness --config full --runs 1 --scenarios s01,s06,s09   # quick check

Configurations (the ablations the report compares):
  full                memory on, up to 3 retrieval rounds, up to 3 fix attempts
  no_memory           past incidents are not passed to the Investigator
  one_round           retrieval limited to 1 round
  no_self_correction  1 fix attempt; no verify-and-revise

Drivers:
  standin    (default) the Investigator plus a stand-in Commander loop in this
             file: investigate -> apply the fix directly -> verify -> revise.
             No approval step, no executor guards: it measures diagnosis and
             fix quality, not the safety path.
  commander  the real system through the Commander (see CommanderDriver):
             approvals, executor guards, verify/revise and memory included.

Metrics per incident (see evals/report.py for the aggregates):
  resolved, attempts, correct_first_cause, correct_first_action, wrong_actions,
  self_corrected, retrieval_rounds, seconds_to_resolve (alert to verified
  healthy; no approval wait in the stand-in), tokens_in/out, memory_hits.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import yaml

from investigator.llm import LLM_MODEL, LLMError
from investigator.rag import Investigator, request_for_now
from shared.schemas import (FailedFix, PastIncident, RootCause, Service, Signal,
                            SuggestedAction)
from victim.faults import FaultRecord, inject
from victim.infra import LOG_DIR, get_platform
from victim.monitor import Traffic
from victim.smoke_test import broken, measure

ROOT = Path(__file__).resolve().parent
SCENARIOS_FILE = ROOT / "scenarios.yaml"
RESULTS_DIR = ROOT / "results"


@dataclass
class Config:
    name: str
    memory: bool = True
    max_rounds: int = 3
    max_attempts: int = 3


CONFIGS = {
    "full": Config("full"),
    "no_memory": Config("no_memory", memory=False),
    "one_round": Config("one_round", max_rounds=1),
    "no_self_correction": Config("no_self_correction", max_attempts=1),
}


@dataclass
class Memory:
    """Stand-in for the Commander's Firestore incident store. Cleared at the
    start of each pass over the scenarios, so passes are independent."""
    incidents: list[PastIncident] = field(default_factory=list)

    def similar(self, k: int = 3) -> list[PastIncident]:
        # Every alert here is "frontend error_rate", so similarity by alert
        # fields cannot separate incidents; the stand-in passes the most
        # recent ones. The Commander's real selection is Anton's.
        return self.incidents[-k:]

    def remember(self, inc: PastIncident) -> None:
        self.incidents.append(inc)


def load_scenarios(only: list[str] | None = None) -> list[dict]:
    items = yaml.safe_load(SCENARIOS_FILE.read_text())["scenarios"]
    if only:
        items = [s for s in items if any(s["id"].startswith(o) for o in only)]
    return items


# ---------------------------------------------------------------------------
# Drivers
# ---------------------------------------------------------------------------

class StandInDriver:
    def __init__(self, warmup_s: float, verify_s: float):
        self.inv = Investigator()
        self.warmup_s = warmup_s
        self.verify_s = verify_s

    def _apply(self, p, service: str, act: SuggestedAction) -> None:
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

    def run(self, scenario: dict, cfg: Config, memory: Memory) -> dict:
        p = get_platform()
        for f in LOG_DIR.glob("*.log"):
            f.write_text("")  # truncate before reset: keeps healthy revisions' startup lines
        p.reset_all()
        time.sleep(1)
        records: list[FaultRecord] = [inject(f["fault"], f["service"]) for f in scenario["faults"]]

        users = Traffic(p.url("frontend"), rps=2).start()  # background users, whole incident
        time.sleep(self.warmup_s)
        before = users.stats()["error_rate"]
        t_alert = datetime.now(timezone.utc)
        t_first = t_alert  # time to resolve is measured from the FIRST alert
        u0 = (self.inv.client.usage.input, self.inv.client.usage.output)

        stage, attempts, previous, failed = 0, [], None, []
        past = memory.similar() if cfg.memory else []
        resolved_at = None
        try:
            for n in range(1, cfg.max_attempts + 1):
                req = request_for_now(incident_id=f"{scenario['id']}-{n}",
                                      max_rounds=cfg.max_rounds)
                req = req.model_copy(update={
                    "alert": req.alert.model_copy(update={"started_at": t_alert}),
                    "previous_fix": previous, "failed_fixes": failed, "past_incidents": past})
                resp, trace = self.inv.investigate(req)
                act = resp.suggested_action
                target = records[min(stage, len(records) - 1)]
                a = {"attempt": n, "root_cause": resp.root_cause.value,
                     "service": resp.root_cause_service.value, "confidence": resp.confidence,
                     "rounds": resp.retrieval_rounds,
                     "action": act.action.value if act else None,
                     "params": act.params if act else None,
                     "expected_cause": target.expected_root_cause,
                     "expected_service": target.expected_root_cause_service,
                     "cause_correct": (resp.root_cause.value == target.expected_root_cause and
                                       resp.root_cause_service.value == target.expected_root_cause_service),
                     "action_correct": bool(act) and act.action.value in target.accepted_actions
                                       and resp.root_cause_service.value == target.service,
                     "citations": [e.id for e in resp.evidence],
                     "dropped_citations": trace.dropped_citations,
                     "rejected_action": trace.rejected_action,
                     "flags": trace.flags}
                attempts.append(a)
                if not act:
                    break
                self._apply(p, resp.root_cause_service.value, act)
                m = measure(p, self.verify_s)
                a["error_rate_after"] = m["error_rate"]
                a["p95_after"] = m["latency_p95_ms"]
                if a["action_correct"]:
                    stage += 1
                if not broken(m):
                    resolved_at = datetime.now(timezone.utc)
                    break
                # Still broken. A fix that did not improve things is recorded as
                # failed; one that helped is passed on as previous_fix only.
                improved = m["error_rate"] < 0.9 * before
                if not improved:
                    failed.append(FailedFix(action=act.action, params=act.params,
                                            reason="no improvement after fix"))
                previous = act
                before = m["error_rate"]
                t_alert = datetime.now(timezone.utc)  # fresh alert: only errors after the fix
        except LLMError as exc:
            attempts.append({"attempt": len(attempts) + 1, "error": str(exc)[:300]})
        finally:
            users.stop()

        resolved = resolved_at is not None
        if resolved:
            for a in attempts:
                if a.get("action_correct"):
                    memory.remember(PastIncident(
                        incident_id=f"{scenario['id']}-a{a['attempt']}", service=Service.frontend,
                        signal=Signal.error_rate, root_cause=RootCause(a["root_cause"]),
                        root_cause_service=Service(a["service"]),
                        fix=SuggestedAction(action=a["action"], params=a["params"]),
                        resolved=True,
                        seconds_to_resolve=round((resolved_at - t_first).total_seconds(), 1)))
        actions = [a for a in attempts if a.get("action")]
        first = attempts[0] if attempts else {}
        return {
            "resolved": resolved,
            "attempts": len(attempts),
            "correct_first_cause": bool(first.get("cause_correct")),
            "correct_first_action": bool(first.get("action_correct")),
            "actions_taken": len(actions),
            "wrong_actions": sum(1 for a in actions if not a["action_correct"]),
            "self_corrected": resolved and len(actions) > 1,
            "retrieval_rounds": [a["rounds"] for a in attempts if "rounds" in a],
            "seconds_to_resolve": round((resolved_at - t_first).total_seconds(), 1)
                                  if resolved else None,
            "tokens_in": self.inv.client.usage.input - u0[0],
            "tokens_out": self.inv.client.usage.output - u0[1],
            "memory_hits": len(past),
            "stages": len(records),
            "stages_fixed": stage,
            "detail": attempts,
            "model": self.inv.client.model,
        }


class CommanderDriver:
    """The real system: alert -> Commander (planner, A2A Investigator, approval,
    guarded executor, verify/revise, memory) -> outcome.

    Contract (commander/main.py):
      POST {COMMANDER_URL}/alert           X-Alert-Token, body = shared.schemas.Alert
      GET  {COMMANDER_URL}/incidents/{id}  X-Alert-Token; {"state": "open|resolved|escalated", "attempts": [...],
                                            "tokens": {...}, "pending_approval": {...}|null, ...}
      POST {COMMANDER_URL}/eval/approve    X-Eval-Token; only when the Commander runs with
                                           EVAL_MODE=true. Same resolve_approval() as a Telegram tap.
    Ablations are Commander settings, not driver settings: start the Commander with
    DISABLE_MEMORY=true, MAX_ROUNDS_OVERRIDE=1 or MAX_ATTEMPTS=1 and pass --config full.
    The Commander's memory persists across passes (Firestore / its local store file);
    point COMMANDER_STORE_PATH at a fresh file per pass for independent passes.
    """

    def __init__(self, warmup_s: float, timeout_s: float = 900.0):
        import os
        self.url = os.environ.get("COMMANDER_URL", "http://127.0.0.1:8095").rstrip("/")
        self.alert_h = {"X-Alert-Token": os.environ.get("ALERT_TOKEN", "local-alert")}
        self.eval_h = {"X-Eval-Token": os.environ.get("EVAL_TOKEN", "local-eval")}
        self.warmup_s = warmup_s
        self.timeout_s = timeout_s

    def _drive(self, incident_id: str) -> dict:
        import httpx
        decided: set[str] = set()
        deadline = time.time() + self.timeout_s
        st: dict = {}
        while time.time() < deadline:
            try:
                st = httpx.get(f"{self.url}/incidents/{incident_id}", headers=self.alert_h, timeout=15).json()
            except (httpx.TransportError, ValueError):
                # A dropped connection to Cloud Run is not the incident's outcome: poll again.
                time.sleep(2)
                continue
            pend = st.get("pending_approval")
            if pend and pend["action_hash"] not in decided:
                try:
                    httpx.post(f"{self.url}/eval/approve", json={"incident_id": incident_id},
                               headers=self.eval_h, timeout=15).raise_for_status()
                    decided.add(pend["action_hash"])
                except httpx.TransportError:
                    pass  # retried on the next poll
            if st.get("state") in ("resolved", "escalated"):
                return st
            time.sleep(2)
        raise TimeoutError(f"{incident_id} still {st.get('phase')} after {self.timeout_s}s")

    def run(self, scenario: dict, cfg: Config, memory: Memory) -> dict:
        import httpx
        if cfg.name != "full":
            raise ValueError("with --driver commander, set ablations on the Commander "
                             "(DISABLE_MEMORY / MAX_ROUNDS_OVERRIDE / MAX_ATTEMPTS) and use --config full")
        p = get_platform()
        if p.name == "local":
            for f in LOG_DIR.glob("*.log"):
                f.write_text("")
        p.reset_all()
        time.sleep(1)
        records: list[FaultRecord] = [inject(f["fault"], f["service"]) for f in scenario["faults"]]
        users = Traffic(p.url("frontend"), rps=2).start()
        try:
            time.sleep(self.warmup_s)
            m = users.stats()
            signal, value, threshold = ((Signal.latency_p95_ms, m["latency_p95_ms"], 1500.0)
                                        if m["error_rate"] <= 0.05 and m["latency_p95_ms"] > 1500
                                        else (Signal.error_rate, max(m["error_rate"], 0.051), 0.05))
            alert = {"service": "frontend", "signal": signal.value, "value": value, "threshold": threshold,
                     "started_at": datetime.now(timezone.utc).isoformat(),
                     "summary": f"frontend {signal.value} {value} over threshold {threshold}"}
            r = httpx.post(f"{self.url}/alert", json=alert, headers=self.alert_h, timeout=15)
            r.raise_for_status()
            st = self._drive(r.json()["incident_id"])
        finally:
            users.stop()

        stage, attempts = 0, []
        for a in st.get("attempts", []):
            target = records[min(stage, len(records) - 1)]
            a = dict(a,
                     expected_cause=target.expected_root_cause, expected_service=target.expected_root_cause_service,
                     cause_correct=(a.get("root_cause") == target.expected_root_cause and
                                    a.get("service") == target.expected_root_cause_service),
                     action_correct=bool(a.get("action")) and a["action"] in target.accepted_actions
                                    and a.get("service") == target.service)
            if a["executed"] and a["action_correct"]:
                stage += 1
            attempts.append(a)
        executed = [a for a in attempts if a.get("executed")]
        first = attempts[0] if attempts else {}
        resolved = st.get("state") == "resolved"
        return {
            "resolved": resolved,
            "attempts": len(attempts),
            "correct_first_cause": bool(first.get("cause_correct")),
            "correct_first_action": bool(first.get("action_correct")),
            "actions_taken": len(executed),
            "wrong_actions": sum(1 for a in executed if not a["action_correct"]),
            "self_corrected": resolved and len(executed) > 1,
            "retrieval_rounds": [a["rounds"] for a in attempts if a.get("rounds")],
            "seconds_to_resolve": (round(st["seconds_to_resolve"] - st.get("approval_wait_s", 0), 1)
                                   if resolved and st.get("seconds_to_resolve") else None),
            "approval_wait_s": st.get("approval_wait_s"),
            "tokens_in": st.get("tokens", {}).get("input", 0),
            "tokens_out": st.get("tokens", {}).get("output", 0),
            "memory_hits": st.get("memory_hits", 0),
            "blocked_actions": sum(1 for a in attempts if a.get("blocked")),
            "guard_flags": st.get("guard_flags", []),
            "stages": len(records),
            "stages_fixed": stage,
            "detail": attempts,
            "incident_id": st.get("incident_id"),
            "model": LLM_MODEL,  # the Commander and its Investigator read the same PAGERPILOT_LLM_MODEL
        }


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------

def run_pass(driver, scenarios: list[dict], cfg: Config, rep: int, out) -> None:
    memory = Memory()  # each pass starts with empty memory
    for sc in scenarios:
        t0 = time.time()
        try:
            res = driver.run(sc, cfg, memory)
        except Exception as exc:  # keep the overnight run going; record the failure
            res = {"resolved": False, "error": f"{type(exc).__name__}: {exc}",
                   "trace": traceback.format_exc(limit=3)}
        row = {"date": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "config": cfg.name, "rep": rep, "scenario": sc["id"],
               "tags": sc.get("tags", []), "repeat_of": sc.get("repeat_of"),
               "wall_seconds": round(time.time() - t0, 1), **res}
        out.write(json.dumps(row, default=str) + "\n")
        out.flush()
        mark = "OK  " if res.get("resolved") else "FAIL"
        print(f"{mark} [{cfg.name} rep{rep}] {sc['id']:32s} attempts={res.get('attempts')} "
              f"first_cause={res.get('correct_first_cause')} "
              f"first_action={res.get('correct_first_action')} "
              f"rounds={res.get('retrieval_rounds')} t={res.get('seconds_to_resolve')}s "
              f"tok={res.get('tokens_in')}+{res.get('tokens_out')}"
              + (f" ERROR {res['error'][:80]}" if res.get("error") else ""), flush=True)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m evals.harness")
    ap.add_argument("--config", default="full",
                    help=f"comma-separated: {', '.join(CONFIGS)}")
    ap.add_argument("--runs", type=int, default=3, help="passes over the scenarios per config")
    ap.add_argument("--scenarios", help="comma-separated id prefixes, e.g. s01,s06")
    ap.add_argument("--reps", help="rerun only these rep numbers, e.g. 3 or 1,2 "
                                   "(the report keeps the latest row per config/rep/scenario)")
    ap.add_argument("--driver", choices=["standin", "commander"], default="standin")
    ap.add_argument("--warmup", type=float, default=12.0, help="seconds of traffic before the alert")
    ap.add_argument("--verify", type=float, default=15.0, help="seconds of traffic to verify a fix")
    ap.add_argument("--out", help="output file (default: results/<date>-<configs>.jsonl)")
    args = ap.parse_args(argv)

    configs = [CONFIGS[c.strip()] for c in args.config.split(",")]
    reps = ([int(x) for x in args.reps.split(",")] if args.reps
            else list(range(1, args.runs + 1)))
    scenarios = load_scenarios(args.scenarios.split(",") if args.scenarios else None)
    driver = (StandInDriver(args.warmup, args.verify) if args.driver == "standin"
              else CommanderDriver(args.warmup, float(os.environ.get("HARNESS_TIMEOUT_S", "900"))))
    RESULTS_DIR.mkdir(exist_ok=True)
    out_path = Path(args.out) if args.out else RESULTS_DIR / (
        f"{datetime.now():%Y%m%d-%H%M}-{'+'.join(c.name for c in configs)}.jsonl")
    out_path = out_path.resolve()
    shown = out_path.relative_to(ROOT.parent) if out_path.is_relative_to(ROOT.parent) else out_path
    print(f"{len(scenarios)} scenarios x {len(reps)} runs x {len(configs)} configs "
          f"-> {shown}", flush=True)
    with out_path.open("a") as out:
        for cfg in configs:
            for rep in reps:
                run_pass(driver, scenarios, cfg, rep, out)
    if get_platform().name == "local":
        get_platform().stop_all()
    print(f"done. summarise with: python -m evals.report {shown}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
