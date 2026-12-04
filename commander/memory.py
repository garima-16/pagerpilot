"""Durable Commander state: incident memory, approval tokens, rate counters.

  FirestoreStore  - system of record on Cloud Run (survives restarts and redeploys)
  LocalJsonStore  - a JSON file for laptop runs and tests (survives process restarts)

Past incidents are stored as shared.schemas.PastIncident so they can be passed
straight to the Investigator (InvestigateRequest.past_incidents).
Paused approvals live in the LangGraph checkpointer (make_checkpointer).
"""
from __future__ import annotations

import json
import os
import threading
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from shared.schemas import PastIncident

from .config import settings


class Store(ABC):
    # ---- incident records (full record; PastIncident is derived from it) ----
    @abstractmethod
    def save_incident(self, record: dict[str, Any]) -> None: ...

    @abstractmethod
    def get_incident(self, incident_id: str) -> dict[str, Any] | None: ...

    @abstractmethod
    def resolved_incidents(self, service: str, signal: str, limit: int = 3) -> list[dict[str, Any]]: ...

    @abstractmethod
    def active_incident(self, max_age_s: float = 1800) -> dict[str, Any] | None: ...

    # ---- approval tokens (single use) ----
    @abstractmethod
    def put_token(self, token_id: str, data: dict[str, Any]) -> None: ...

    @abstractmethod
    def consume_token(self, token_id: str) -> dict[str, Any] | None:
        """Atomically mark used and return it; None if missing or already used."""

    # ---- action log for rate caps ----
    @abstractmethod
    def record_action(self, incident_id: str, action: dict[str, Any]) -> None: ...

    @abstractmethod
    def count_actions(self, *, incident_id: str | None = None, since_ts: float | None = None) -> int: ...

    def similar_incidents(self, service: str, signal: str, limit: int = 3) -> list[PastIncident]:
        """Long-term memory read: resolved incidents with the same alert, newest first."""
        out = []
        for rec in self.resolved_incidents(service, signal, limit):
            for p in rec.get("past_incidents_out", []):
                try:
                    out.append(PastIncident.model_validate(p))
                except ValueError:
                    continue
        return out[:limit]


class LocalJsonStore(Store):
    def __init__(self, path: str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        if not self.path.exists():
            self._write({"incidents": {}, "tokens": {}, "actions": []})

    def _read(self) -> dict[str, Any]:
        return json.loads(self.path.read_text())

    def _write(self, data: dict[str, Any]) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, default=str))
        os.replace(tmp, self.path)

    def save_incident(self, record):
        with self._lock:
            d = self._read()
            d["incidents"][record["incident_id"]] = record
            self._write(d)

    def get_incident(self, incident_id):
        return self._read()["incidents"].get(incident_id)

    def resolved_incidents(self, service, signal, limit=3):
        hits = [r for r in self._read()["incidents"].values()
                if r.get("service") == service and r.get("signal") == signal and r.get("state") == "resolved"]
        return sorted(hits, key=lambda r: r.get("finished_at", 0), reverse=True)[:limit]

    def active_incident(self, max_age_s=1800):
        now = time.time()
        return next((r for r in self._read()["incidents"].values()
                     if r.get("state") == "open" and now - r.get("started_at", 0) < max_age_s), None)

    def put_token(self, token_id, data):
        with self._lock:
            d = self._read()
            d["tokens"][token_id] = {**data, "used": False}
            self._write(d)

    def consume_token(self, token_id):
        with self._lock:
            d = self._read()
            tok = d["tokens"].get(token_id)
            if not tok or tok["used"]:
                return None
            tok["used"] = True
            self._write(d)
            return tok

    def record_action(self, incident_id, action):
        with self._lock:
            d = self._read()
            d["actions"].append({"incident_id": incident_id, "ts": time.time(), **action})
            self._write(d)

    def count_actions(self, *, incident_id=None, since_ts=None):
        return sum(1 for a in self._read()["actions"]
                   if (incident_id is None or a["incident_id"] == incident_id)
                   and (since_ts is None or a["ts"] >= since_ts))


class FirestoreStore(Store):
    """Collections: incidents, approval_tokens, actions. Needs two composite indexes
    on incidents: (service, signal, state, finished_at desc) and (state, started_at)."""

    def __init__(self, project: str):
        from google.cloud import firestore

        self._fs = firestore
        self.db = firestore.Client(project=project)
        self.incidents = self.db.collection("incidents")
        self.tokens = self.db.collection("approval_tokens")
        self.actions = self.db.collection("actions")

    def save_incident(self, record):
        self.incidents.document(record["incident_id"]).set(record)

    def get_incident(self, incident_id):
        snap = self.incidents.document(incident_id).get()
        return snap.to_dict() if snap.exists else None

    def resolved_incidents(self, service, signal, limit=3):
        q = (self.incidents.where("service", "==", service).where("signal", "==", signal)
             .where("state", "==", "resolved")
             .order_by("finished_at", direction=self._fs.Query.DESCENDING).limit(limit))
        return [d.to_dict() for d in q.stream()]

    def active_incident(self, max_age_s=1800):
        q = (self.incidents.where("state", "==", "open")
             .where("started_at", ">=", time.time() - max_age_s).limit(1))
        return next((d.to_dict() for d in q.stream()), None)

    def put_token(self, token_id, data):
        self.tokens.document(token_id).set({**data, "used": False})

    def consume_token(self, token_id):
        ref = self.tokens.document(token_id)

        @self._fs.transactional
        def _consume(tx):
            snap = ref.get(transaction=tx)
            if not snap.exists or snap.get("used"):
                return None
            tx.update(ref, {"used": True})
            return snap.to_dict()

        return _consume(self.db.transaction())

    def record_action(self, incident_id, action):
        self.actions.add({"incident_id": incident_id, "ts": time.time(), **action})

    def count_actions(self, *, incident_id=None, since_ts=None):
        q = self.actions
        if incident_id is not None:
            q = q.where("incident_id", "==", incident_id)
        if since_ts is not None:
            q = q.where("ts", ">=", since_ts)
        return sum(1 for _ in q.stream())


_store: Store | None = None


def get_store() -> Store:
    global _store
    if _store is None:
        _store = (FirestoreStore(settings.gcp_project) if settings.store_backend == "firestore"
                  else LocalJsonStore(settings.local_store_path))
    return _store


def make_checkpointer():
    """firestore: langgraph-checkpoint-firestore (MIT). memory: local dev only."""
    if settings.checkpointer == "firestore":
        from langgraph_checkpoint_firestore import FirestoreSaver

        return FirestoreSaver(project_id=settings.gcp_project, checkpoints_collection="lg_checkpoints")
    from langgraph.checkpoint.memory import InMemorySaver

    return InMemorySaver()
