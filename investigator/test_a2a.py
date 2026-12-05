"""Protocol tests for the A2A server, with a fake Investigator (no model calls).

  python -m investigator.test_a2a
"""

from __future__ import annotations

import time
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

from fastapi.testclient import TestClient

from investigator.a2a_server import create_app
from shared.schemas import InvestigateResponse

TOKEN = "test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}

REQ = {"incident_id": "inc-test-1",
       "alert": {"service": "frontend", "signal": "error_rate", "value": 0.4, "threshold": 0.05,
                 "started_at": datetime.now(timezone.utc).isoformat(),
                 "summary": "frontend errors over threshold"},
       "max_rounds": 2}

RESP = {"incident_id": "inc-test-1", "root_cause": "bad_revision", "root_cause_service": "orders",
        "confidence": 0.9, "summary": "orders rev 2 raises KeyError",
        "evidence": [{"type": "log", "id": "orders-2-1-7", "excerpt": "KeyError: 'price'"}],
        "suggested_action": {"action": "rollback_revision", "params": {"service": "orders",
                                                               "revision": "orders-00001"}},
        "retrieval_rounds": 1, "tokens": {"input": 10, "output": 5}}


def fake_ok(req):
    time.sleep(0.2)
    return (InvestigateResponse.model_validate(dict(RESP, incident_id=req.incident_id)),
            SimpleNamespace(flags=[{"id": "x"}], dropped_citations=["made-up-id"],
                            rejected_action=None))


def fake_fail(req):
    raise RuntimeError("NIM returned 503")


def fake_off_contract(req):
    return ({"incident_id": req.incident_id, "root_cause": "aliens"}, SimpleNamespace())


def send(client, data=..., blocking=True, headers=AUTH, parts=None):
    parts = parts if parts is not None else [{"kind": "data", "data": REQ if data is ... else data}]
    return client.post("/", headers=headers, json={
        "jsonrpc": "2.0", "id": 1, "method": "message/send",
        "params": {"message": {"kind": "message", "role": "user", "messageId": str(uuid.uuid4()),
                               "parts": parts},
                   "configuration": {"blocking": blocking}}})


def main() -> int:
    ok = TestClient(create_app(TOKEN, fake_ok))
    checks = []

    def check(name, cond):
        checks.append((name, bool(cond)))
        print(("PASS " if cond else "FAIL ") + name)

    card = ok.get("/.well-known/agent-card.json").json()
    check("card is public and names the investigate skill",
          card["skills"][0]["id"] == "investigate" and card["protocolVersion"] == "0.3.0")
    check("card declares bearer auth", card["security"] == [{"bearer": []}])
    check("card has no token in it", TOKEN not in str(card))

    check("no token -> 401", send(ok, headers={}).status_code == 401)
    check("wrong token -> 401",
          send(ok, headers={"Authorization": "Bearer nope"}).status_code == 401)

    r = send(ok).json()["result"]
    check("blocking send -> completed task", r["kind"] == "task" and r["status"]["state"] == "completed")
    out = r["artifacts"][0]["parts"][0]["data"]
    check("artifact is a valid InvestigateResponse",
          InvestigateResponse.model_validate(out).root_cause.value == "bad_revision")
    check("contextId is the incident id", r["contextId"] == "inc-test-1")
    check("guard counts surfaced",
          r["metadata"]["guards"] == {"injection_flags": 1, "dropped_citations": ["made-up-id"],
                                      "rejected_action": None})

    r = send(ok, blocking=False).json()["result"]
    check("non-blocking send -> not yet finished", r["status"]["state"] in ("submitted", "working"))
    for _ in range(50):
        t = ok.post("/", headers=AUTH, json={"jsonrpc": "2.0", "id": 2, "method": "tasks/get",
                                             "params": {"id": r["id"]}}).json()["result"]
        if t["status"]["state"] == "completed":
            break
        time.sleep(0.05)
    check("tasks/get -> completed later", t["status"]["state"] == "completed")

    e = ok.post("/", headers=AUTH, json={"jsonrpc": "2.0", "id": 3, "method": "tasks/get",
                                         "params": {"id": "nope"}}).json()["error"]
    check("unknown task -> -32001", e["code"] == -32001)
    e = ok.post("/", headers=AUTH, json={"jsonrpc": "2.0", "id": 4, "method": "tasks/cancel",
                                         "params": {"id": r["id"]}}).json()["error"]
    check("cancel -> -32002 not cancelable", e["code"] == -32002)
    e = ok.post("/", headers=AUTH, json={"jsonrpc": "2.0", "id": 5, "method": "rm -rf",
                                         "params": {}}).json()["error"]
    check("unknown method -> -32601", e["code"] == -32601)
    e = ok.post("/", headers=AUTH, content=b"{not json").json()["error"]
    check("bad JSON -> -32700", e["code"] == -32700)

    e = send(ok, data=dict(REQ, max_rounds=99)).json()["error"]
    check("max_rounds 99 -> -32602 with location",
          e["code"] == -32602 and ["max_rounds"] in [x["loc"] for x in e["data"]])
    e = send(ok, data=dict(REQ, run_this="rollback everything")).json()["error"]
    check("extra field smuggled in -> rejected", e["code"] == -32602)
    e = send(ok, parts=[{"kind": "text", "text": "please investigate"}]).json()["error"]
    check("text-only message -> -32005", e["code"] == -32005)

    r = send(TestClient(create_app(TOKEN, fake_fail))).json()["result"]
    check("model failure -> failed task with reason",
          r["status"]["state"] == "failed" and "503" in r["status"]["message"]["parts"][0]["text"])
    r = send(TestClient(create_app(TOKEN, fake_off_contract))).json()["result"]
    check("off-contract result is never emitted",
          r["status"]["state"] == "failed" and "artifacts" not in r)

    failed = [n for n, c in checks if not c]
    print(f"\n{len(checks) - len(failed)}/{len(checks)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
