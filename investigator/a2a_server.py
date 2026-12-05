"""The Investigator as an A2A agent (JSON-RPC transport, protocol 0.3).

  INVESTIGATOR_TOKEN=... python -m investigator.a2a_server --port 8090

Endpoints
  GET  /.well-known/agent-card.json   agent card (public, no secrets)
  GET  /health                        liveness
  POST /                              JSON-RPC 2.0: message/send, tasks/get, tasks/cancel

How the Commander calls it
  message/send with one data part holding an InvestigateRequest (shared/schemas.py):

    {"jsonrpc": "2.0", "id": 1, "method": "message/send",
     "params": {"message": {"kind": "message", "role": "user", "messageId": "...",
                            "parts": [{"kind": "data", "data": {<InvestigateRequest>}}]},
                "configuration": {"blocking": true}}}

  The result is a Task. When it is completed, artifacts[0].parts[0].data is the
  InvestigateResponse. A failed investigation is a Task in state "failed"
  with the reason in status.message; a malformed request is a JSON-RPC error
  (-32602) listing the schema problems, and no task is created.
  With "blocking": false the Task comes back "working" at once; poll tasks/get.

Security
  Every JSON-RPC call needs "Authorization: Bearer <INVESTIGATOR_TOKEN>".
  The server will not start without a token unless --insecure-local is given.
  On Cloud Run, also deploy with --no-allow-unauthenticated so only the
  Commander's service account can reach it (defence in depth).
  The request is validated against the strict shared schema (extra fields
  rejected) before any model call. Everything the Investigator reads is still
  treated as untrusted inside investigator/rag.py.
"""

from __future__ import annotations

import argparse
import hmac
import os
import threading
import uuid
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any, Callable

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from shared.schemas import InvestigateRequest, InvestigateResponse

PROTOCOL_VERSION = "0.3.0"
AGENT_VERSION = "0.1.0"
MAX_TASKS = 500          # finished tasks kept for tasks/get
MAX_CONCURRENT = 2       # investigations running at once

# JSON-RPC / A2A error codes
PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL = (
    -32700, -32600, -32601, -32602, -32603)
TASK_NOT_FOUND, TASK_NOT_CANCELABLE, CONTENT_TYPE_NOT_SUPPORTED = -32001, -32002, -32005

TERMINAL = {"completed", "failed", "canceled", "rejected"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def agent_card(url: str) -> dict:
    return {
        "protocolVersion": PROTOCOL_VERSION,
        "name": "PagerPilot Investigator",
        "description": ("Diagnoses a production incident: reads the services' logs and "
                        "searches runbooks and postmortems over several rounds, then returns "
                        "a root cause with cited evidence and one suggested fix. "
                        "It never changes anything itself."),
        "url": url,
        "preferredTransport": "JSONRPC",
        "version": AGENT_VERSION,
        "capabilities": {"streaming": False, "pushNotifications": False,
                         "stateTransitionHistory": False},
        "defaultInputModes": ["application/json"],
        "defaultOutputModes": ["application/json"],
        "securitySchemes": {"bearer": {"type": "http", "scheme": "bearer",
                                       "description": "Shared token held by the Commander"}},
        "security": [{"bearer": []}],
        "skills": [{
            "id": "investigate",
            "name": "Investigate incident",
            "description": ("Input: one data part, an InvestigateRequest (alert, hypotheses, "
                            "ruled-out causes, previous fix, failed fixes, human rejections, "
                            "past incidents, max_rounds). Output: an InvestigateResponse "
                            "artifact (root cause, service, confidence, cited evidence, "
                            "suggested action, retrieval rounds, tokens)."),
            "tags": ["incident-response", "rag", "diagnosis"],
            "examples": ["frontend error rate 40% over threshold since 21:46 UTC"],
            "inputModes": ["application/json"],
            "outputModes": ["application/json"],
        }],
    }


class TaskStore:
    """In-memory tasks, oldest dropped past MAX_TASKS. One instance per process;
    the Commander keeps the durable incident record in Firestore."""

    def __init__(self):
        self._tasks: OrderedDict[str, dict] = OrderedDict()
        self._lock = threading.Lock()

    def put(self, task: dict) -> None:
        with self._lock:
            self._tasks[task["id"]] = task
            self._tasks.move_to_end(task["id"])
            while len(self._tasks) > MAX_TASKS:
                self._tasks.popitem(last=False)

    def get(self, task_id: str) -> dict | None:
        with self._lock:
            t = self._tasks.get(task_id)
            return None if t is None else dict(t)


def _error(id_, code: int, message: str, data: Any = None) -> JSONResponse:
    err = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return JSONResponse({"jsonrpc": "2.0", "id": id_, "error": err})


def _result(id_, result: dict) -> JSONResponse:
    return JSONResponse({"jsonrpc": "2.0", "id": id_, "result": result})


def _agent_message(text: str, task_id: str, context_id: str) -> dict:
    return {"kind": "message", "role": "agent", "messageId": str(uuid.uuid4()),
            "taskId": task_id, "contextId": context_id,
            "parts": [{"kind": "text", "text": text}]}


def _default_investigate(req: InvestigateRequest):
    # Imported here so tests and the agent card don't need the index or a key.
    from investigator.rag import Investigator
    return Investigator(index=_shared_index()).investigate(req)


_INDEX = None
_INDEX_LOCK = threading.Lock()


def _shared_index():
    global _INDEX
    with _INDEX_LOCK:
        if _INDEX is None:
            from investigator.build_index import Index
            _INDEX = Index.load()
        return _INDEX


def create_app(token: str | None,
               investigate: Callable[[InvestigateRequest], tuple] = _default_investigate,
               public_url: str | None = None) -> FastAPI:
    app = FastAPI(title="PagerPilot Investigator (A2A)", docs_url=None, redoc_url=None)
    store = TaskStore()
    pool = ThreadPoolExecutor(max_workers=MAX_CONCURRENT, thread_name_prefix="investigate")

    def run(task: dict, req: InvestigateRequest) -> dict:
        task = dict(task, status={"state": "working", "timestamp": _now()})
        store.put(task)
        try:
            resp, trace = investigate(req)
            resp = InvestigateResponse.model_validate(resp)  # never emit an off-contract result
            task = dict(task,
                        status={"state": "completed", "timestamp": _now()},
                        artifacts=[{"artifactId": str(uuid.uuid4()), "name": "investigation",
                                    "parts": [{"kind": "data",
                                               "data": resp.model_dump(mode="json")}]}],
                        metadata={"guards": {
                            "injection_flags": len(getattr(trace, "flags", []) or []),
                            "dropped_citations": list(getattr(trace, "dropped_citations", []) or []),
                            "rejected_action": getattr(trace, "rejected_action", None)}})
        except Exception as e:  # the model or a tool failed: report it, don't crash
            task = dict(task, status={
                "state": "failed", "timestamp": _now(),
                "message": _agent_message(f"{type(e).__name__}: {str(e)[:500]}",
                                          task["id"], task["contextId"])})
        store.put(task)
        return task

    @app.get("/.well-known/agent-card.json")
    @app.get("/.well-known/agent.json")  # older clients
    def card(request: Request):
        url = public_url or str(request.base_url).rstrip("/") + "/"
        return agent_card(url)

    @app.get("/health")
    def health():
        return {"ok": True}

    @app.post("/")
    async def rpc(request: Request):
        if token is not None:
            auth = request.headers.get("authorization", "")
            given = auth[7:] if auth.lower().startswith("bearer ") else ""
            if not hmac.compare_digest(given.encode(), token.encode()):
                return JSONResponse({"error": "unauthorized"}, status_code=401,
                                    headers={"WWW-Authenticate": "Bearer"})
        try:
            body = await request.json()
        except Exception:
            return _error(None, PARSE_ERROR, "Invalid JSON")
        if not isinstance(body, dict) or body.get("jsonrpc") != "2.0" or "method" not in body:
            return _error(body.get("id") if isinstance(body, dict) else None,
                          INVALID_REQUEST, "Not a JSON-RPC 2.0 request")
        id_, method, params = body.get("id"), body["method"], body.get("params") or {}
        if not isinstance(params, dict):
            return _error(id_, INVALID_PARAMS, "params must be an object")

        if method == "message/send":
            msg = params.get("message")
            if not isinstance(msg, dict) or not isinstance(msg.get("parts"), list):
                return _error(id_, INVALID_PARAMS, "params.message.parts is required")
            data = [p.get("data") for p in msg["parts"]
                    if isinstance(p, dict) and p.get("kind") == "data"]
            if len(data) != 1:
                return _error(id_, CONTENT_TYPE_NOT_SUPPORTED,
                              "Send exactly one data part holding an InvestigateRequest")
            try:
                req = InvestigateRequest.model_validate(data[0])
            except ValidationError as e:
                return _error(id_, INVALID_PARAMS, "InvestigateRequest failed validation",
                              [{"loc": list(x["loc"]), "msg": x["msg"]} for x in e.errors()])
            task = {"kind": "task", "id": str(uuid.uuid4()),
                    "contextId": msg.get("contextId") or req.incident_id,
                    "status": {"state": "submitted", "timestamp": _now()},
                    "metadata": {}}
            store.put(task)
            fut = pool.submit(run, task, req)
            if (params.get("configuration") or {}).get("blocking", True):
                import asyncio
                return _result(id_, await asyncio.wrap_future(fut))
            return _result(id_, store.get(task["id"]))

        if method == "tasks/get":
            t = store.get(str(params.get("id", "")))
            return _result(id_, t) if t else _error(id_, TASK_NOT_FOUND, "Task not found")

        if method == "tasks/cancel":
            t = store.get(str(params.get("id", "")))
            if not t:
                return _error(id_, TASK_NOT_FOUND, "Task not found")
            # A running investigation is a few model calls; it is cheaper to let it
            # finish than to leave a half-written result. Say so honestly.
            return _error(id_, TASK_NOT_CANCELABLE, "Investigations cannot be canceled")

        return _error(id_, METHOD_NOT_FOUND, f"Method not supported: {method}")

    return app


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m investigator.a2a_server")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", 8090)))
    ap.add_argument("--insecure-local", action="store_true",
                    help="allow running without INVESTIGATOR_TOKEN (local testing only)")
    args = ap.parse_args(argv)

    from investigator.llm import load_dotenv
    load_dotenv()
    token = os.environ.get("INVESTIGATOR_TOKEN") or None
    if token is None and not args.insecure_local:
        raise SystemExit("INVESTIGATOR_TOKEN is not set. Set it (and give the Commander the "
                         "same value) or pass --insecure-local for a local test.")
    from investigator.build_index import INDEX_FILE, build
    if not INDEX_FILE.exists():  # container start: embed the corpus once
        print("building the search index from investigator/corpus ...", flush=True)
        build(with_embeddings=True)
    _shared_index()  # load once at startup, not on the first incident

    import uvicorn
    uvicorn.run(create_app(token, public_url=os.environ.get("PUBLIC_URL")),
                host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
