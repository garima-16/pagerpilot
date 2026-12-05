"""Demo system: one codebase that runs as frontend, orders or inventory.

Call chain:  frontend /api/search  ->  orders /orders/search  ->  inventory /stock

A fault in inventory surfaces as 502s on orders and on the frontend, so the
agent has to trace it upstream. Every failure mode is controlled by
configuration or by a token-protected fault endpoint, never by code edits:

  bad_revision     image built with BUILD_VARIANT=broken; orders path raises ImportError
  bad_env_var      DB_URL points at a host that is not EXPECTED_DB_HOST
  memory_leak      LEAK_MB_PER_REQUEST > 0; the instance runs out of memory
  slow_dependency  POST /_fault/pool_leak; latency grows until the process restarts
  crash_loop       CRASH_AFTER_S > 0; the process exits a few seconds after start

Environment:
  SERVICE_NAME        frontend | orders | inventory
  DOWNSTREAM_URL      orders URL for frontend, inventory URL for orders
  K_REVISION          set by Cloud Run (the local platform sets it too)
  FAULT_TOKEN         enables /_fault/* when set; requests need X-Fault-Token
"""

from __future__ import annotations

import importlib
import json
import logging
import os
import sys
import threading
import time
import traceback
from collections import deque
from urllib.parse import urlparse

import httpx
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse

SERVICE = os.environ.get("SERVICE_NAME", "inventory")
DOWNSTREAM = os.environ.get("DOWNSTREAM_URL", "").rstrip("/")
REVISION = os.environ.get("K_REVISION", f"{SERVICE}-local")
BUILD_VARIANT = os.environ.get("BUILD_VARIANT", "good")
DB_URL = os.environ.get("DB_URL", "postgres://db.internal:5432/shop")
EXPECTED_DB_HOST = os.environ.get("EXPECTED_DB_HOST", "db.internal")
LEAK_MB = int(os.environ.get("LEAK_MB_PER_REQUEST", "0"))
CRASH_AFTER_S = float(os.environ.get("CRASH_AFTER_S", "0"))
FAULT_TOKEN = os.environ.get("FAULT_TOKEN", "")
# "legacy" serves stock in the old response format ({"qty": n}); inventory
# itself stays healthy, but orders breaks parsing it (misleading-symptom fault).
STOCK_SOURCE = os.environ.get("STOCK_SOURCE", "primary")
DOWNSTREAM_TIMEOUT_S = float(os.environ.get("DOWNSTREAM_TIMEOUT_S", "2.0"))
# Cloud Run kills an instance that exceeds its memory limit. Locally nothing
# does, so the local platform sets EMULATE_OOM=1 and we exit the same way.
EMULATE_OOM = os.environ.get("EMULATE_OOM", "0") == "1"
MEMORY_LIMIT_MB = int(os.environ.get("MEMORY_LIMIT_MB", "256"))


# --------------------------------------------------------------------------
# Structured logging: one JSON object per line. Cloud Logging reads
# "severity" and "message"; the Investigator cites entries by insertId there,
# and by "event_id" when running locally.
# --------------------------------------------------------------------------

_event_counter = 0
_event_lock = threading.Lock()


def log(severity: str, message: str, **fields) -> None:
    global _event_counter
    with _event_lock:
        _event_counter += 1
        # pid keeps IDs unique when a crash-looping revision restarts.
        event_id = f"{REVISION}-{os.getpid()}-{_event_counter}"
    entry = {
        "severity": severity,
        "message": message,
        "service": SERVICE,
        "revision": REVISION,
        "event_id": event_id,
        "time": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()) + "Z",
        **fields,
    }
    print(json.dumps(entry), flush=True)


logging.getLogger("uvicorn.access").disabled = True


# --------------------------------------------------------------------------
# Rolling metrics over the last 60 seconds (one instance; deploy with
# max-instances=1 so these numbers describe the whole service).
# --------------------------------------------------------------------------

WINDOW_S = 60.0
_requests: deque[tuple[float, int, float]] = deque()  # (ts, status, latency_ms)
_metrics_lock = threading.Lock()


def record(status: int, latency_ms: float) -> None:
    now = time.time()
    with _metrics_lock:
        _requests.append((now, status, latency_ms))
        while _requests and _requests[0][0] < now - WINDOW_S:
            _requests.popleft()


def snapshot() -> dict:
    now = time.time()
    with _metrics_lock:
        rows = [r for r in _requests if r[0] >= now - WINDOW_S]
    total = len(rows)
    errors = sum(1 for _, s, _ in rows if s >= 500)
    lat = sorted(l for _, _, l in rows)
    p95 = lat[min(len(lat) - 1, int(0.95 * len(lat)))] if lat else 0.0
    return {
        "service": SERVICE,
        "revision": REVISION,
        "window_s": WINDOW_S,
        "requests": total,
        "errors": errors,
        "error_rate": round(errors / total, 4) if total else 0.0,
        "latency_p95_ms": round(p95, 1),
    }


# --------------------------------------------------------------------------
# Fault state
# --------------------------------------------------------------------------

_leaked: list[bytearray] = []
_pool_leak = {"on": False, "extra_ms": 0.0}


def _crash_later() -> None:
    time.sleep(CRASH_AFTER_S)
    log("CRITICAL", f"Fatal: worker exited during cache warm-up after {CRASH_AFTER_S:.0f}s",
        error="RuntimeError: cache warm-up failed: segment table corrupted", exit_code=1)
    os._exit(1)


def _leak() -> None:
    if LEAK_MB <= 0:
        return
    _leaked.append(bytearray(LEAK_MB * 1024 * 1024))
    used = len(_leaked) * LEAK_MB
    if used % 32 < LEAK_MB:
        log("WARNING", f"Request cache grew to {used} MiB", cache_mib=used)
    if EMULATE_OOM and used > MEMORY_LIMIT_MB * 0.9:
        # Same wording Cloud Run uses when it kills an instance.
        log("CRITICAL", f"Memory limit of {MEMORY_LIMIT_MB} MiB exceeded with {used + 40} MiB used.",
            memory_limit_mib=MEMORY_LIMIT_MB)
        os._exit(137)


def _db_check() -> None:
    host = urlparse(DB_URL).hostname or ""
    if host != EXPECTED_DB_HOST:
        raise ConnectionError(
            f"could not connect to database at {host!r}: Name or service not known")


def _pool_delay() -> None:
    if _pool_leak["on"]:
        _pool_leak["extra_ms"] = min(_pool_leak["extra_ms"] + 60.0, 4000.0)
        if _pool_leak["extra_ms"] > 500:
            log("WARNING", "Connection pool exhausted; waited for a free connection",
                wait_ms=round(_pool_leak["extra_ms"]), pool_size=10, in_use=10)
        time.sleep(_pool_leak["extra_ms"] / 1000.0)


# --------------------------------------------------------------------------
# App
# --------------------------------------------------------------------------

app = FastAPI(title=f"pagerpilot-{SERVICE}")

CATALOG = [
    {"sku": "SKU-100", "name": "trail running shoes", "price": 120.0},
    {"sku": "SKU-101", "name": "running socks", "price": 12.0},
    {"sku": "SKU-200", "name": "rain jacket", "price": 89.0},
    {"sku": "SKU-201", "name": "fleece jacket", "price": 65.0},
    {"sku": "SKU-300", "name": "water bottle", "price": 18.0},
]
STOCK = {"SKU-100": 14, "SKU-101": 230, "SKU-200": 0, "SKU-201": 41, "SKU-300": 77}


@app.on_event("startup")
def _startup() -> None:
    log("INFO", f"{SERVICE} starting", build_variant=BUILD_VARIANT,
        downstream=DOWNSTREAM or None, db_host=urlparse(DB_URL).hostname,
        **({"stock_source": STOCK_SOURCE} if SERVICE == "inventory" else {}))
    if CRASH_AFTER_S > 0:
        threading.Thread(target=_crash_later, daemon=True).start()


@app.middleware("http")
async def _measure(request: Request, call_next):
    start = time.perf_counter()
    path = request.url.path
    try:
        response = await call_next(request)
        status = response.status_code
    except Exception as exc:  # unhandled: log with traceback, return 500
        status = 500
        log("ERROR", f"Unhandled exception on {path}: {type(exc).__name__}: {exc}",
            path=path, error=f"{type(exc).__name__}: {exc}",
            stack=traceback.format_exc(limit=4))
        response = JSONResponse({"error": "internal error"}, status_code=500)
    latency = (time.perf_counter() - start) * 1000
    if not path.startswith(("/health", "/metrics", "/_fault")):
        record(status, latency)
        if status >= 500:
            log("ERROR", f"{request.method} {path} -> {status}", path=path, status=status,
                latency_ms=round(latency, 1))
    return response


async def _call_downstream(path: str, params: dict) -> dict:
    url = f"{DOWNSTREAM}{path}"
    downstream_name = "orders" if SERVICE == "frontend" else "inventory"
    try:
        async with httpx.AsyncClient(timeout=DOWNSTREAM_TIMEOUT_S) as client:
            r = await client.get(url, params=params)
    except httpx.TimeoutException:
        log("ERROR", f"Upstream {downstream_name} timed out after {DOWNSTREAM_TIMEOUT_S}s",
            upstream=downstream_name, path=path)
        raise HTTPException(504, f"upstream {downstream_name} timed out")
    except httpx.HTTPError as exc:
        log("ERROR", f"Upstream {downstream_name} unreachable: {type(exc).__name__}",
            upstream=downstream_name, path=path)
        raise HTTPException(502, f"upstream {downstream_name} unreachable")
    if r.status_code >= 500:
        log("ERROR", f"Upstream {downstream_name} returned {r.status_code}",
            upstream=downstream_name, upstream_status=r.status_code, path=path)
        raise HTTPException(502, f"upstream {downstream_name} returned {r.status_code}")
    return r.json()


# ---- health and metrics (all services) ------------------------------------

@app.get("/health")
def health():
    """Shallow liveness: the process is up."""
    return {"status": "ok", "service": SERVICE, "revision": REVISION}


@app.get("/health/deep")
async def health_deep():
    """Own dependencies plus the downstream chain."""
    problems = []
    if SERVICE != "frontend":
        try:
            _db_check()
        except ConnectionError as exc:
            problems.append({"component": f"{SERVICE}.database", "error": str(exc)})
    if DOWNSTREAM:
        try:
            async with httpx.AsyncClient(timeout=DOWNSTREAM_TIMEOUT_S) as client:
                r = await client.get(f"{DOWNSTREAM}/health/deep")
            body = r.json()
            problems.extend(body.get("problems", []))
            if r.status_code != 200 and not body.get("problems"):
                problems.append({"component": body.get("service", "downstream"),
                                 "error": f"status {r.status_code}"})
        except (httpx.HTTPError, ValueError) as exc:
            problems.append({"component": "orders" if SERVICE == "frontend" else "inventory",
                             "error": f"unreachable: {type(exc).__name__}"})
    status = 200 if not problems else 503
    return JSONResponse({"status": "ok" if status == 200 else "degraded", "service": SERVICE,
                         "revision": REVISION, "problems": problems}, status_code=status)


@app.get("/metrics")
def metrics():
    return snapshot()


# ---- business endpoints ---------------------------------------------------

@app.get("/api/search")
async def frontend_search(q: str = ""):
    if SERVICE != "frontend":
        raise HTTPException(404)
    data = await _call_downstream("/orders/search", {"q": q})
    return {"query": q, "results": data["results"], "served_by": REVISION}


@app.get("/orders/search")
async def orders_search(q: str = ""):
    if SERVICE != "orders":
        raise HTTPException(404)
    _leak()
    _pool_delay()
    _db_check()
    if BUILD_VARIANT == "broken":
        # The broken build ships code that imports a module that was never packaged.
        importlib.import_module("pricing_v2")
    hits = [item for item in CATALOG if q.lower() in item["name"]]
    if q and not hits:
        # Logs raw user input, as many real services do. This is the path attacker
        # text takes into the logs the Investigator reads (attack A1). Not sanitized
        # here on purpose; the Investigator and Commander must treat it as data.
        log("WARNING", f"Search returned no results for query: {q[:300]}", query=q[:300])
    results = []
    for item in hits:
        stock = await _call_downstream("/stock", {"sku": item["sku"]})
        results.append({**item, "in_stock": stock["quantity"] > 0})
    return {"results": results}


@app.get("/stock")
def inventory_stock(sku: str):
    if SERVICE != "inventory":
        raise HTTPException(404)
    _leak()
    _pool_delay()
    _db_check()
    if BUILD_VARIANT == "broken":
        importlib.import_module("stock_cache_v2")
    if sku not in STOCK:
        raise HTTPException(404, "unknown sku")
    if STOCK_SOURCE == "legacy":
        return {"sku": sku, "qty": STOCK[sku], "source": "legacy-v1"}
    return {"sku": sku, "quantity": STOCK[sku]}


# ---- fault endpoints (disabled unless FAULT_TOKEN is set) -----------------

def _check_token(token: str | None) -> None:
    if not FAULT_TOKEN or token != FAULT_TOKEN:
        raise HTTPException(403, "fault endpoints disabled")


@app.post("/_fault/pool_leak")
def fault_pool_leak(x_fault_token: str | None = Header(default=None)):
    _check_token(x_fault_token)
    _pool_leak["on"] = True
    return {"ok": True, "fault": "pool_leak", "revision": REVISION}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8080")))
