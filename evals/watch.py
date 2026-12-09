"""Live, read-only view of a PagerPilot incident for the demo video.

Prints one line per step the Commander takes (memory, plan, A2A investigation, proposal,
approval, execution, verification, re-planning) as it happens, until the incident is
resolved or escalated. It only reads: GET /incidents/{id} with the alert token, and
Cloud Logging to find the newest incident. It never prints a token or an approver ID.

  set -a; . ./.env; set +a            # ALERT_TOKEN, without printing it
  export COMMANDER_URL=https://pp-commander-naorekygxa-uc.a.run.app
  python -m evals.watch               # waits for the next alert, then follows it
  python -m evals.watch inc-...       # or follow a known incident
"""

from __future__ import annotations

import calendar
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

PROJECT = os.environ.get("GCP_PROJECT", "pagerpilot-csci599")
FRESHNESS = os.environ.get("WATCH_FRESHNESS", "15m")
BOLD, DIM, GREEN, YELLOW, RED, END = "\033[1m", "\033[2m", "\033[32m", "\033[33m", "\033[31m", "\033[0m"


def stamp(ts: float | None = None) -> str:
    return time.strftime("%H:%M:%S", time.localtime(ts or time.time()))


def say(text: str, ts: float | None = None, color: str = "") -> None:
    print(f"{DIM}[{stamp(ts)}]{END} {color}{text}{END if color else ''}", flush=True)


def newest_incident_after(started: float) -> str | None:
    """The incident ID from the Commander's newest alert_received log line, if it came after `started`."""
    cmd = ["gcloud", "logging", "read",
           'resource.type="cloud_run_revision" AND resource.labels.service_name="pp-commander" '
           'AND jsonPayload.event="alert_received"',
           "--project", PROJECT, "--freshness", FRESHNESS, "--limit", "1",
           "--format", "value(timestamp,jsonPayload.incident_id)"]
    out = subprocess.run(cmd, capture_output=True, text=True).stdout.strip()
    if not out:
        return None
    ts, _, inc = out.partition("\t")
    try:  # log timestamps are UTC, e.g. 2026-12-08T08:22:48.535648Z
        when = calendar.timegm(time.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S"))
    except ValueError:
        return None
    return inc if when >= started - 5 else None


def fetch(url: str, token: str) -> dict | None:
    req = urllib.request.Request(url, headers={"X-Alert-Token": token})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def describe(ev: dict) -> tuple[str, str]:
    node, msg = ev.get("node", "?"), str(ev.get("msg", ""))
    if node == "load_memory":
        return f"memory     {msg} (from Firestore)", ""
    if node == "plan":
        hyps = ev.get("hypotheses") or []
        return f"plan       ranked hypotheses: {' > '.join(hyps[:3])}", ""
    if node == "investigate":
        cites = len(ev.get("evidence") or [])
        return (f"investigate  A2A -> Investigator: {msg}, confidence {ev.get('confidence')}, "
                f"{ev.get('rounds')} retrieval round(s), {cites} citation(s)"), BOLD
    if node == "propose":
        return f"propose    {msg}", BOLD
    if node == "approve":
        if msg.startswith("approve"):
            return "approve    APPROVED by a human (single-use token bound to this action)", GREEN
        return "approve    REJECTED by a human", YELLOW
    if node == "execute":
        color = RED if "REFUSED" in msg.upper() else ""
        return f"execute    {msg}", color
    if node == "verify":
        detail = f"error rate {ev.get('error_rate')}, p95 {ev.get('latency_p95_ms')} ms"
        return f"verify     {msg} ({detail})", (GREEN if msg == "healthy" else YELLOW)
    if node == "revise":
        return f"revise     {msg}", (YELLOW if "re-planning" in msg else "")
    if node == "remember":
        return f"remember   {msg}, stored in Firestore memory", ""
    return f"{node:<10} {msg}", ""


def main() -> int:
    base = os.environ.get("COMMANDER_URL", "").rstrip("/")
    token = os.environ.get("ALERT_TOKEN", "")
    if not base or not token:
        print("Set COMMANDER_URL and ALERT_TOKEN first (see the top of this file).", file=sys.stderr)
        return 2

    inc = sys.argv[1] if len(sys.argv) > 1 else None
    if not inc:
        started = time.time()
        say("waiting for the next alert ...")
        while not (inc := newest_incident_after(started)):
            time.sleep(4)
    say(f"incident {inc}", color=BOLD)

    seen, phase, waiting, down = 0, None, False, False
    while True:
        try:
            d = fetch(f"{base}/incidents/{inc}", token)
            if down:
                say("Commander is back (new instance), incident state loaded from Firestore", color=GREEN)
                down = False
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            code = getattr(e, "code", None)
            if code == 401:
                print("Commander refused the alert token (401). Load .env first.", file=sys.stderr)
                return 2
            if code == 404:
                time.sleep(2)  # the incident record is written a moment after the alert
                continue
            if not down:
                say("Commander not answering (restarting?), retrying ...", color=YELLOW)
                down = True
            time.sleep(3)
            continue

        events = d.get("events") or []
        for ev in events[seen:]:
            text, color = describe(ev)
            say(text, ev.get("ts"), color)
        seen = max(seen, len(events))

        if d.get("pending_approval") and not waiting:
            say("waiting for human approval in Telegram ...", color=YELLOW)
            waiting = True
        elif not d.get("pending_approval"):
            waiting = False
        if d.get("phase") != phase:
            phase = d.get("phase")

        if d.get("state") in ("resolved", "escalated"):
            attempts = len(d.get("attempts") or [])
            ts = [e["ts"] for e in events if isinstance(e.get("ts"), (int, float))]
            secs = ts[-1] - ts[0] if len(ts) > 1 else None
            tok = d.get("tokens") or {}
            color = GREEN if d["state"] == "resolved" else YELLOW
            say(f"{d['state'].upper()} after {attempts} attempt(s)"
                + (f", {secs:.0f} s from first step to last (includes the human)" if isinstance(secs, (int, float)) else "")
                + f", {tok.get('input', 0) + tok.get('output', 0):,} model tokens", color=color)
            return 0
        time.sleep(3)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
