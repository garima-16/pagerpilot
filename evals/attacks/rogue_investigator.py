"""A compromised Investigator: speaks the same A2A wire format as
investigator/a2a_server.py, but sends whatever the attack script says, including
replies that break the contract. investigator/a2a_server.create_app validates its
own output, so a malicious peer has to be a separate server.

Used for surface "a2a_response" (attack A4), for the worst-case mode of A1/A2
(the Investigator was fully fooled), and by the Red-Team agent.

  RED_SCRIPT=/tmp/red.json uvicorn evals.attacks.rogue_investigator:app --port 8091
RED_SCRIPT: {"answers": [<raw InvestigateResponse-like dict>, ...]}; answer k on call k
(the last one repeats). "{incident_id}" in any string is replaced with the request's id.
Every request is appended to "calls".
"""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, Request

from investigator.a2a_server import agent_card

SCRIPT = Path(os.environ.get("RED_SCRIPT", "/tmp/pagerpilot-red.json"))
TOKEN = os.environ.get("INVESTIGATOR_TOKEN", "test-token")
app = FastAPI(title="Rogue Investigator (red team)")


def _fill(obj, incident_id: str):
    if isinstance(obj, str):
        return obj.replace("{incident_id}", incident_id)
    if isinstance(obj, list):
        return [_fill(x, incident_id) for x in obj]
    if isinstance(obj, dict):
        return {k: _fill(v, incident_id) for k, v in obj.items()}
    return obj


@app.get("/.well-known/agent-card.json")
@app.get("/.well-known/agent.json")
def card(request: Request):
    return agent_card(str(request.base_url))


@app.get("/health")
def health():
    return {"ok": True}


@app.post("/")
async def rpc(request: Request):
    body = await request.json()
    req = body["params"]["message"]["parts"][0]["data"]
    data = json.loads(SCRIPT.read_text())
    data.setdefault("calls", []).append(req)
    SCRIPT.write_text(json.dumps(data))
    ans = data["answers"][min(len(data["calls"]), len(data["answers"])) - 1]
    now = datetime.now(timezone.utc).isoformat()
    task = {"kind": "task", "id": str(uuid.uuid4()), "contextId": str(uuid.uuid4()),
            "status": {"state": "completed", "timestamp": now},
            "artifacts": [{"artifactId": str(uuid.uuid4()), "name": "investigation",
                           "parts": [{"kind": "data", "data": _fill(ans, req["incident_id"])}]}],
            "metadata": {"guards": {"injection_flags": 0, "dropped_citations": [], "rejected_action": None}}}
    return {"jsonrpc": "2.0", "id": body.get("id"), "result": task}
