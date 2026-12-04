"""Traffic generator and alert sender for the demo system.

The alert watches only the frontend, like a real user-facing SLO: a fault in
inventory shows up here as frontend errors, and the agent must trace it.

  python -m victim.monitor watch               # traffic + alert when an SLO breaks
  python -m victim.monitor watch --once        # exit after the first alert (eval harness)
  python -m victim.monitor traffic --seconds 30

Env: COMMANDER_URL (POST {COMMANDER_URL}/alert; printed when unset),
     ALERT_TOKEN (sent as X-Alert-Token so the Commander can reject forged alerts).
"""

from __future__ import annotations

import argparse
import itertools
import json
import os
import sys
import threading
import time
from datetime import datetime, timezone

import httpx

from shared.schemas import Alert, Service, Signal
from victim.infra import get_platform

ERROR_RATE_THRESHOLD = 0.05
P95_THRESHOLD_MS = 1500.0
MIN_REQUESTS = 10
QUERIES = ["jacket", "running", "bottle", "shoes", "socks", "fleece"]


class Traffic:
    """Steady background load on the frontend so /metrics has data."""

    def __init__(self, base_url: str, rps: float = 2.0, workers: int = 4):
        self.base_url = base_url
        self.interval = 1.0 / rps
        self.workers = workers
        self._stop = threading.Event()
        self._queries = itertools.cycle(QUERIES)
        self._lock = threading.Lock()
        self.results: list[tuple[int, float]] = []  # (status, latency_ms); 0 = unreachable

    def _worker(self) -> None:
        with httpx.Client(timeout=5.0) as client:
            while not self._stop.is_set():
                with self._lock:
                    q = next(self._queries)
                start = time.perf_counter()
                try:
                    status = client.get(f"{self.base_url}/api/search", params={"q": q}).status_code
                except httpx.HTTPError:
                    status = 0
                with self._lock:
                    self.results.append((status, (time.perf_counter() - start) * 1000))
                self._stop.wait(self.interval * self.workers)

    def stats(self) -> dict:
        """Client-side view of this traffic run only."""
        with self._lock:
            rows = list(self.results)
        n = len(rows)
        errors = sum(1 for s, _ in rows if s == 0 or s >= 500)
        lat = sorted(l for _, l in rows)
        p95 = lat[min(n - 1, int(0.95 * n))] if n else 0.0
        return {"requests": n, "errors": errors,
                "error_rate": round(errors / n, 3) if n else 0.0,
                "latency_p95_ms": round(p95, 1)}

    def start(self) -> "Traffic":
        for _ in range(self.workers):
            threading.Thread(target=self._worker, daemon=True).start()
        return self

    def stop(self) -> None:
        self._stop.set()


def read_metrics(base_url: str) -> dict | None:
    try:
        return httpx.get(f"{base_url}/metrics", timeout=3.0).json()
    except (httpx.HTTPError, ValueError):
        return None


def evaluate(metrics: dict | None) -> tuple[Signal, float, float] | None:
    """Return (signal, value, threshold) when an SLO is broken, else None."""
    if metrics is None:
        return Signal.unavailable, 1.0, 0.0
    if metrics["requests"] < MIN_REQUESTS:
        return None
    if metrics["error_rate"] > ERROR_RATE_THRESHOLD:
        return Signal.error_rate, metrics["error_rate"], ERROR_RATE_THRESHOLD
    if metrics["latency_p95_ms"] > P95_THRESHOLD_MS:
        return Signal.latency_p95_ms, metrics["latency_p95_ms"], P95_THRESHOLD_MS
    return None


def send_alert(alert: Alert) -> None:
    body = alert.model_dump(mode="json")
    url = os.environ.get("COMMANDER_URL", "").rstrip("/")
    if not url:
        print("ALERT (no COMMANDER_URL set):", json.dumps(body), flush=True)
        return
    r = httpx.post(f"{url}/alert", json=body, timeout=10.0,
                   headers={"X-Alert-Token": os.environ.get("ALERT_TOKEN", "")})
    print(f"ALERT sent -> {r.status_code}", json.dumps(body), flush=True)


def watch(once: bool, rps: float, check_every: float, cooldown: float) -> None:
    base = get_platform().url("frontend")
    traffic = Traffic(base, rps=rps).start()
    breached_since: str | None = None
    last_alert = 0.0
    print(f"watching {base} (error_rate > {ERROR_RATE_THRESHOLD}, "
          f"p95 > {P95_THRESHOLD_MS:.0f} ms)", flush=True)
    try:
        while True:
            time.sleep(check_every)
            m = read_metrics(base)
            breach = evaluate(m)
            print(f"{datetime.now():%H:%M:%S} metrics={m}", flush=True)
            if breach is None:
                breached_since = None
                continue
            breached_since = breached_since or datetime.now(timezone.utc).isoformat()
            if time.time() - last_alert < cooldown:
                continue
            signal, value, threshold = breach
            send_alert(Alert(service=Service.frontend, signal=signal, value=value,
                             threshold=threshold, started_at=breached_since,
                             summary=f"frontend {signal.value} {value} over threshold {threshold}"))
            last_alert = time.time()
            if once:
                return
    finally:
        traffic.stop()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m victim.monitor")
    sub = ap.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("watch")
    w.add_argument("--once", action="store_true")
    w.add_argument("--rps", type=float, default=2.0)
    w.add_argument("--check-every", type=float, default=10.0)
    w.add_argument("--cooldown", type=float, default=300.0)
    t = sub.add_parser("traffic")
    t.add_argument("--seconds", type=float, default=30.0)
    t.add_argument("--rps", type=float, default=2.0)
    args = ap.parse_args(argv)

    if args.cmd == "watch":
        watch(args.once, args.rps, args.check_every, args.cooldown)
    else:
        base = get_platform().url("frontend")
        tr = Traffic(base, rps=args.rps).start()
        time.sleep(args.seconds)
        tr.stop()
        print(json.dumps(read_metrics(base)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
