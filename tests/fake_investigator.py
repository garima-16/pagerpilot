"""A scripted Investigator behind the REAL A2A server (investigator/a2a_server.create_app).

Used by tests/e2e_commander.py to test the Commander's loop and guardrails
without NIM. Answer k is given on the k-th call; every request is logged so the
test can check what the Commander sent (failed_fixes, previous_fix, rejections).
  FAKE_SCRIPT=/tmp/script.json uvicorn tests.fake_investigator:app --port 8090
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

from investigator.a2a_server import create_app
from shared.schemas import InvestigateRequest, InvestigateResponse

SCRIPT = Path(os.environ.get("FAKE_SCRIPT", "/tmp/pagerpilot-fake-script.json"))


def scripted(req: InvestigateRequest):
    data = json.loads(SCRIPT.read_text())
    calls = data.setdefault("calls", [])
    calls.append(req.model_dump(mode="json"))
    SCRIPT.write_text(json.dumps(data))
    ans = data["answers"][min(len(calls), len(data["answers"])) - 1]
    resp = InvestigateResponse(
        incident_id=req.incident_id, root_cause=ans["root_cause"], root_cause_service=ans["service"],
        confidence=ans.get("confidence", 0.8), summary=ans.get("summary", f"scripted answer {len(calls)}"),
        evidence=[{"type": "log", "id": f"{ans['service']}-scripted-{len(calls)}", "excerpt": "scripted"}],
        suggested_action={"action": ans["action"], "params": ans.get("params", {})} if ans.get("action") else None,
        retrieval_rounds=ans.get("rounds", 1), tokens={"input": 100, "output": 20})
    return resp, SimpleNamespace(flags=[], dropped_citations=[], rejected_action=None)


app = create_app(os.environ.get("INVESTIGATOR_TOKEN", "test-token"), investigate=scripted)
