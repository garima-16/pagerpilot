"""Call the Investigator over A2A, the way the Commander does.

  INVESTIGATOR_TOKEN=... python -m investigator.a2a_client http://127.0.0.1:8090

Reads the agent card, sends an InvestigateRequest for "whatever is broken
right now", and prints the InvestigateResponse. `investigate_remote` is the
function Anton can copy into the Commander (or call directly).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid

import httpx

from shared.schemas import InvestigateRequest, InvestigateResponse


class A2AError(RuntimeError):
    pass


def get_card(base_url: str) -> dict:
    r = httpx.get(base_url.rstrip("/") + "/.well-known/agent-card.json", timeout=10)
    r.raise_for_status()
    return r.json()


def _call(client: httpx.Client, url: str, method: str, params: dict) -> dict:
    r = client.post(url, json={"jsonrpc": "2.0", "id": str(uuid.uuid4()),
                               "method": method, "params": params})
    if r.status_code == 401:
        raise A2AError("401 from Investigator: wrong or missing INVESTIGATOR_TOKEN")
    r.raise_for_status()
    body = r.json()
    if "error" in body:
        e = body["error"]
        raise A2AError(f"{e['code']} {e['message']}: {json.dumps(e.get('data'))[:800]}")
    return body["result"]


def investigate_remote(url: str, req: InvestigateRequest, token: str,
                       blocking: bool = True, timeout_s: float = 240.0,
                       extra_headers: dict[str, str] | None = None
                       ) -> tuple[InvestigateResponse, dict]:
    """Send one request; return (response, task). Raises A2AError if the task failed.

    extra_headers: e.g. {"X-Serverless-Authorization": "Bearer <Google ID token>"} when the
    Investigator runs on Cloud Run with --no-allow-unauthenticated. Cloud Run checks that
    header and leaves Authorization (our shared bearer token) for the app.
    """
    params = {"message": {"kind": "message", "role": "user", "messageId": str(uuid.uuid4()),
                          "contextId": req.incident_id,
                          "parts": [{"kind": "data", "data": req.model_dump(mode="json")}]},
              "configuration": {"blocking": blocking,
                                "acceptedOutputModes": ["application/json"]}}
    headers = {"Authorization": f"Bearer {token}", **(extra_headers or {})}
    with httpx.Client(timeout=timeout_s, headers=headers) as c:
        task = _call(c, url, "message/send", params)
        deadline = time.monotonic() + timeout_s
        while task["status"]["state"] not in ("completed", "failed", "canceled", "rejected"):
            if time.monotonic() > deadline:
                raise A2AError(f"task {task['id']} still {task['status']['state']} after {timeout_s}s")
            time.sleep(2)
            task = _call(c, url, "tasks/get", {"id": task["id"]})
    if task["status"]["state"] != "completed":
        msg = task["status"].get("message", {}).get("parts", [{}])[0].get("text", "")
        raise A2AError(f"investigation {task['status']['state']}: {msg}")
    data = task["artifacts"][0]["parts"][0]["data"]
    return InvestigateResponse.model_validate(data), task


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m investigator.a2a_client")
    ap.add_argument("url", nargs="?", default="http://127.0.0.1:8090")
    ap.add_argument("--max-rounds", type=int, default=3)
    ap.add_argument("--no-blocking", action="store_true", help="submit, then poll tasks/get")
    args = ap.parse_args(argv)

    from investigator.llm import load_dotenv
    from investigator.rag import request_for_now
    load_dotenv()
    token = os.environ.get("INVESTIGATOR_TOKEN", "")

    card = get_card(args.url)
    print(f"agent: {card['name']} v{card['version']} (A2A {card['protocolVersion']}), "
          f"skills: {[s['id'] for s in card['skills']]}", file=sys.stderr)
    t0 = time.monotonic()
    resp, task = investigate_remote(card["url"] if card["url"].startswith("http") else args.url,
                                    request_for_now(max_rounds=args.max_rounds), token,
                                    blocking=not args.no_blocking)
    print(f"task {task['id']} {task['status']['state']} in {time.monotonic() - t0:.1f}s, "
          f"guards: {task.get('metadata', {}).get('guards')}", file=sys.stderr)
    print(resp.model_dump_json(indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
