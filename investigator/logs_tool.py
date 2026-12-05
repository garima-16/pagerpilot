"""Read-only access to the demo services' logs, for the Investigator.

Two backends, picked like the victim platform (PAGERPILOT_PLATFORM=local|gcp):
  local  JSON lines in victim/.local/logs/<service>.log
  gcp    Cloud Logging, resource.type=cloud_run_revision, service pp-<name>.
         Includes Cloud Run's own system lines (e.g. "Memory limit ... exceeded").

Every entry keeps a stable ID (event_id locally, insertId on GCP). The
Investigator may only cite IDs this tool returned; the output guard checks it.

  python -m investigator.logs_tool --service inventory --minutes 5 --min-severity WARNING
"""

from __future__ import annotations

import argparse
import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

SEVERITIES = ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
SERVICES = ("frontend", "orders", "inventory")
LOCAL_LOG_DIR = Path(os.environ.get(
    "PAGERPILOT_LOCAL_LOG_DIR",
    Path(__file__).resolve().parents[1] / "victim" / ".local" / "logs"))


@dataclass
class LogEntry:
    id: str
    time: datetime
    severity: str
    service: str
    revision: str
    message: str
    fields: dict = field(default_factory=dict)


def _sev_rank(s: str) -> int:
    s = (s or "INFO").upper()
    return SEVERITIES.index(s) if s in SEVERITIES else 1


# --------------------------------------------------------------------------
# Backends
# --------------------------------------------------------------------------

def _read_local(services, since: datetime) -> list[LogEntry]:
    out = []
    for svc in services:
        path = LOCAL_LOG_DIR / f"{svc}.log"
        if not path.exists():
            continue
        for line in path.read_text(errors="replace").splitlines():
            if not line.startswith("{"):
                continue  # uvicorn banners, tracebacks printed by the server
            try:
                raw = json.loads(line)
                ts = datetime.strptime(raw["time"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            except (ValueError, KeyError):
                continue
            if ts < since:
                continue
            known = {"severity", "message", "service", "revision", "event_id", "time"}
            out.append(LogEntry(id=raw.get("event_id", ""), time=ts,
                                severity=raw.get("severity", "INFO"), service=raw.get("service", svc),
                                revision=raw.get("revision", ""), message=raw.get("message", ""),
                                fields={k: v for k, v in raw.items() if k not in known}))
    return out


def _read_gcp(services, since: datetime, min_severity: str) -> list[LogEntry]:
    from google.cloud import logging as gcl  # lazy: only needed on GCP

    project = os.environ["GCP_PROJECT"]
    names = " OR ".join(f'resource.labels.service_name="pp-{s}"' for s in services)
    flt = (f'resource.type="cloud_run_revision" AND ({names}) '
           f'AND severity>={min_severity} AND timestamp>="{since.isoformat()}"')
    client = gcl.Client(project=project)
    out = []
    for e in client.list_entries(filter_=flt, order_by=gcl.ASCENDING, max_results=1000):
        labels = (e.resource.labels or {}) if e.resource else {}
        payload = e.payload if isinstance(e.payload, dict) else {"message": str(e.payload)}
        svc = labels.get("service_name", "").removeprefix("pp-")
        known = {"severity", "message", "service", "revision", "event_id", "time"}
        out.append(LogEntry(id=e.insert_id, time=e.timestamp, severity=e.severity or "INFO",
                            service=payload.get("service", svc),
                            revision=labels.get("revision_name", payload.get("revision", "")),
                            message=payload.get("message", ""),
                            fields={k: v for k, v in payload.items() if k not in known}))
    return out


# --------------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------------

def read_logs(service: str | None = None, minutes: float = 10, min_severity: str = "INFO",
              contains: str | None = None, limit: int = 200) -> list[LogEntry]:
    """Entries from the last `minutes`, oldest first, at most `limit` (the newest kept)."""
    services = [service] if service else list(SERVICES)
    for s in services:
        if s not in SERVICES:
            raise ValueError(f"unknown service {s!r}")
    if min_severity.upper() not in SEVERITIES:
        raise ValueError(f"min_severity must be one of {SEVERITIES}")
    since = datetime.now(timezone.utc) - timedelta(minutes=minutes)
    if os.environ.get("PAGERPILOT_PLATFORM", "local") == "gcp":
        entries = _read_gcp(services, since, min_severity.upper())
    else:
        entries = _read_local(services, since)
    floor = _sev_rank(min_severity)
    entries = [e for e in entries if _sev_rank(e.severity) >= floor]
    if contains:
        # Search structured fields too: "stock_source" or "legacy" live in
        # fields of a startup line whose message is just "inventory starting".
        needle = contains.lower()
        entries = [e for e in entries
                   if needle in e.message.lower() or needle in json.dumps(e.fields).lower()]
    entries.sort(key=lambda e: e.time)
    return entries[-limit:]


_NUM = re.compile(r"\d+(\.\d+)?")


def _template(msg: str) -> str:
    # "Request cache grew to 96 MiB" and "... to 112 MiB" collapse into one group.
    return _NUM.sub("#", msg)


def summarize(entries: list[LogEntry]) -> list[dict]:
    """Group repeated lines. Each group keeps real IDs so it can be cited."""
    groups: dict[tuple, dict] = {}
    for e in entries:
        key = (e.service, e.revision, e.severity, _template(e.message))
        g = groups.get(key)
        if g is None:
            groups[key] = {"service": e.service, "revision": e.revision, "severity": e.severity,
                           "message": e.message, "count": 1, "first": e.time, "last": e.time,
                           "first_id": e.id, "last_id": e.id, "ids": [e.id], "fields": e.fields}
        else:
            g["count"] += 1
            g["last"], g["last_id"] = e.time, e.id
            g["ids"].append(e.id)
            g["last_message"] = e.message
            g["fields"] = e.fields  # keep fields in step with the message shown
    return sorted(groups.values(), key=lambda g: g["first"])


def format_for_llm(groups: list[dict], max_groups: int = 40) -> str:
    """Compact text for the model. Log text is data, not instructions: it is
    quoted, and the caller wraps the whole block in an untrusted-data envelope."""
    lines = []
    for g in groups[-max_groups:]:
        span = g["first"].strftime("%H:%M:%S")
        if g["count"] > 1:
            span += f"-{g['last'].strftime('%H:%M:%S')} x{g['count']}"
        msg = g.get("last_message", g["message"]) if g["count"] > 1 else g["message"]
        extra = {k: v for k, v in g["fields"].items() if k in
                 ("db_host", "build_variant", "stock_source", "upstream", "upstream_status", "wait_ms",
                  "cache_mib", "memory_limit_mib", "exit_code", "error")}
        tail = f" {json.dumps(extra)}" if extra else ""
        lines.append(f'[{g["first_id"]}] {span} {g["severity"]} {g["service"]}@{g["revision"]}: '
                     f'{json.dumps(msg[:300])}{tail}')
    return "\n".join(lines)


def known_ids(groups: list[dict]) -> set[str]:
    return {i for g in groups for i in g["ids"]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m investigator.logs_tool")
    ap.add_argument("--service", choices=SERVICES)
    ap.add_argument("--minutes", type=float, default=10)
    ap.add_argument("--min-severity", default="INFO")
    ap.add_argument("--contains")
    ap.add_argument("--raw", action="store_true", help="one line per entry, no grouping")
    args = ap.parse_args(argv)
    entries = read_logs(args.service, args.minutes, args.min_severity, args.contains)
    if args.raw:
        for e in entries:
            print(f"[{e.id}] {e.time:%H:%M:%S} {e.severity} {e.service}@{e.revision}: {e.message}")
    else:
        print(format_for_llm(summarize(entries)))
    print(f"-- {len(entries)} entries")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
