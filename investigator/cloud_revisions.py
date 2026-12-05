"""Revisions of the pp-* services, read from the Cloud Run Admin API (v2).

On Cloud Run an old revision may have started hours ago, so its startup log
line is outside the log window and rag.revisions_seen() would not list it.
The rollback guard only accepts revisions it has seen, so a correct rollback
would be dropped. This module fills that gap from the source of truth.

Needs roles/run.viewer for the Investigator's service account. Read-only.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from urllib.parse import urlparse

import httpx

SERVICES = ("frontend", "orders", "inventory")


def _token() -> str:
    import google.auth
    import google.auth.transport.requests

    creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    creds.refresh(google.auth.transport.requests.Request())
    return creds.token


def _revision(item: dict) -> dict:
    c = (item.get("containers") or [{}])[0]
    env = {e.get("name"): e.get("value", "") for e in c.get("env", [])}
    image = c.get("image", "")
    created = item.get("createTime", "")
    try:
        when = datetime.fromisoformat(created.replace("Z", "+00:00")).astimezone(timezone.utc)
    except ValueError:
        when = None
    return {"revision": item["name"].rsplit("/", 1)[-1],
            "created": when,
            "db_host": urlparse(env.get("DB_URL", "")).hostname,
            "build_variant": env.get("BUILD_VARIANT") or image.rsplit(":", 1)[-1],
            "stock_source": env.get("STOCK_SOURCE")}


def list_revisions(limit_per_service: int = 10) -> dict[str, list[dict]]:
    """{service: [revision, ...]} oldest first, newest `limit_per_service` only."""
    project = os.environ["GCP_PROJECT"]
    region = os.environ.get("GCP_REGION", "us-central1")
    headers = {"Authorization": f"Bearer {_token()}"}
    out: dict[str, list[dict]] = {}
    with httpx.Client(timeout=15, headers=headers) as c:
        for svc in SERVICES:
            url = (f"https://run.googleapis.com/v2/projects/{project}/locations/{region}"
                   f"/services/pp-{svc}/revisions")
            r = c.get(url, params={"pageSize": 50})
            if r.status_code == 404:
                continue
            r.raise_for_status()
            revs = [_revision(i) for i in r.json().get("revisions", [])]
            revs.sort(key=lambda x: x["created"] or datetime.min.replace(tzinfo=timezone.utc))
            out[svc] = revs[-limit_per_service:]
    return out
