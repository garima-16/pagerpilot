"""Where the demo services run: locally (subprocesses) or on Cloud Run.

Both platforms expose the same operations, named after the Commander's five
allowlisted actions, so the fault injector and the guarded executor can share
them:

    deploy_revision   (used by faults; Cloud Run creates a new revision per change)
    rollback          -> Action.rollback_revision
    set_env_var       -> Action.set_env_var
    set_memory_limit  -> Action.set_memory_limit
    restart           -> Action.restart_service
    scale             -> Action.scale_instances

The local platform keeps Cloud Run's model: every config change is a new
numbered revision, and rollback serves an earlier one. That lets the whole
loop run on a laptop with no GCP project.

Pick one with PAGERPILOT_PLATFORM=local|gcp (default local).
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

import httpx

SERVICES = ("frontend", "orders", "inventory")
DOWNSTREAM_OF = {"frontend": "orders", "orders": "inventory", "inventory": None}
GOOD_DB_URL = "postgres://db.internal:5432/shop"
DEFAULT_MEMORY_MIB = 256

VICTIM_DIR = Path(__file__).resolve().parent


def _fault_token() -> str:
    return os.environ.get("FAULT_TOKEN", "local-fault-token")


def base_env(service: str) -> dict[str, str]:
    """Healthy configuration for a service (DOWNSTREAM_URL is added per platform)."""
    return {
        "SERVICE_NAME": service,
        "DB_URL": GOOD_DB_URL,
        "EXPECTED_DB_HOST": "db.internal",
        "FAULT_TOKEN": _fault_token(),
        "BUILD_VARIANT": "good",
        "STOCK_SOURCE": "primary",
        # Outer layers wait longer than inner ones, so a slow inventory shows up
        # as an orders timeout in the logs before the frontend gives up.
        "DOWNSTREAM_TIMEOUT_S": "5.0" if service == "frontend" else "2.0",
    }


# ==========================================================================
# Local platform
# ==========================================================================

LOCAL_DIR = VICTIM_DIR / ".local"
STATE_FILE = LOCAL_DIR / "state.json"
LOG_DIR = LOCAL_DIR / "logs"
PORTS = {"frontend": 8081, "orders": 8082, "inventory": 8083}


@dataclass
class LocalRevision:
    name: str
    env: dict[str, str]
    memory_mib: int = DEFAULT_MEMORY_MIB


@dataclass
class LocalService:
    port: int
    revisions: list[LocalRevision] = field(default_factory=list)
    serving: str = ""
    pid: int | None = None
    min_instances: int = 0
    max_instances: int = 1


class LocalPlatform:
    name = "local"

    # ---- state ------------------------------------------------------------
    def _load(self) -> dict[str, LocalService]:
        if not STATE_FILE.exists():
            return {}
        raw = json.loads(STATE_FILE.read_text())
        out = {}
        for svc, s in raw.items():
            revs = [LocalRevision(**r) for r in s.pop("revisions")]
            out[svc] = LocalService(revisions=revs, **s)
        return out

    def _save(self, state: dict[str, LocalService]) -> None:
        LOCAL_DIR.mkdir(exist_ok=True)
        raw = {}
        for svc, s in state.items():
            raw[svc] = {**s.__dict__, "revisions": [r.__dict__ for r in s.revisions]}
        STATE_FILE.write_text(json.dumps(raw, indent=2))

    def url(self, service: str) -> str:
        return f"http://127.0.0.1:{PORTS[service]}"

    def log_file(self, service: str) -> Path:
        return LOG_DIR / f"{service}.log"

    # ---- processes ----------------------------------------------------------
    def _stop(self, s: LocalService) -> None:
        if s.pid:
            try:
                os.killpg(s.pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                pass
            s.pid = None

    def _start(self, service: str, s: LocalService) -> None:
        rev = next(r for r in s.revisions if r.name == s.serving)
        env = {**os.environ, **rev.env,
               "K_REVISION": rev.name,
               "EMULATE_OOM": "1",
               "MEMORY_LIMIT_MB": str(rev.memory_mib),
               "PYTHONUNBUFFERED": "1"}
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        logf = open(self.log_file(service), "a")
        # Cloud Run restarts a crashed instance; this loop does the same locally,
        # so crash_loop and OOM look like repeated restarts, not a dead service.
        uvicorn_cmd = (f'"{sys.executable}" -m uvicorn app:app --host 127.0.0.1 '
                       f"--port {s.port} --no-access-log --log-level warning")
        proc = subprocess.Popen(
            ["/bin/sh", "-c", f"while true; do {uvicorn_cmd}; sleep 1; done"],
            cwd=VICTIM_DIR, env=env, stdout=logf, stderr=subprocess.STDOUT,
            start_new_session=True)
        s.pid = proc.pid
        self._wait_ready(service)

    def _wait_ready(self, service: str, timeout: float = 10.0) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                if httpx.get(f"{self.url(service)}/health", timeout=0.5).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.2)
        # Not fatal: a crash-looping revision may never become ready.

    def _new_revision(self, service: str, s: LocalService, env: dict[str, str],
                      memory_mib: int) -> str:
        name = f"pp-{service}-{len(s.revisions) + 1:05d}"
        s.revisions.append(LocalRevision(name=name, env=env, memory_mib=memory_mib))
        s.serving = name
        self._stop(s)
        self._start(service, s)
        return name

    def _serving(self, s: LocalService) -> LocalRevision:
        return next(r for r in s.revisions if r.name == s.serving)

    # ---- operations ---------------------------------------------------------
    def reset_all(self) -> None:
        state = self._load()
        for s in state.values():
            self._stop(s)
        state = {}
        for svc in reversed(SERVICES):  # inventory first, frontend last
            env = base_env(svc)
            down = DOWNSTREAM_OF[svc]
            if down:
                env["DOWNSTREAM_URL"] = self.url(down)
            s = LocalService(port=PORTS[svc])
            state[svc] = s
            self._new_revision(svc, s, env, DEFAULT_MEMORY_MIB)
        self._save(state)

    def stop_all(self) -> None:
        state = self._load()
        for s in state.values():
            self._stop(s)
        self._save(state)

    def describe(self, service: str) -> dict:
        s = self._load()[service]
        rev = self._serving(s)
        return {"service": service, "serving_revision": rev.name,
                "revisions": [r.name for r in s.revisions], "env": rev.env,
                "memory_mib": rev.memory_mib, "max_instances": s.max_instances,
                "url": self.url(service)}

    def deploy_revision(self, service: str, env_updates: dict[str, str]) -> str:
        state = self._load()
        s = state[service]
        cur = self._serving(s)
        name = self._new_revision(service, s, {**cur.env, **env_updates}, cur.memory_mib)
        self._save(state)
        return name

    def rollback(self, service: str, to_revision: str) -> str:
        state = self._load()
        s = state[service]
        if to_revision not in [r.name for r in s.revisions]:
            raise ValueError(f"unknown revision {to_revision!r} for {service}")
        s.serving = to_revision
        self._stop(s)
        self._start(service, s)
        self._save(state)
        return to_revision

    def set_env_var(self, service: str, key: str, value: str) -> str:
        return self.deploy_revision(service, {key: value})

    def set_memory_limit(self, service: str, mib: int) -> str:
        state = self._load()
        s = state[service]
        cur = self._serving(s)
        name = self._new_revision(service, s, dict(cur.env), mib)
        self._save(state)
        return name

    def restart(self, service: str) -> str:
        # Cloud Run has no plain restart; a new revision with the same config is the equivalent.
        state = self._load()
        s = state[service]
        cur = self._serving(s)
        name = self._new_revision(service, s, dict(cur.env), cur.memory_mib)
        self._save(state)
        return name

    def scale(self, service: str, min_instances: int, max_instances: int) -> None:
        # Locally there is always one process; recorded so the executor path is exercised.
        state = self._load()
        state[service].min_instances = min_instances
        state[service].max_instances = max_instances
        self._save(state)


# ==========================================================================
# Cloud Run platform
# ==========================================================================

class GcpPlatform:
    """Thin wrapper over gcloud. Needs GCP_PROJECT, GCP_REGION and VICTIM_IMAGE
    (e.g. us-central1-docker.pkg.dev/PROJECT/pagerpilot/victim, no tag)."""

    name = "gcp"

    def __init__(self) -> None:
        self.project = os.environ["GCP_PROJECT"]
        self.region = os.environ.get("GCP_REGION", "us-central1")
        self.image = os.environ["VICTIM_IMAGE"]

    def _svc(self, service: str) -> str:
        return f"pp-{service}"

    def _gcloud(self, *args: str, capture: bool = False) -> str:
        cmd = ["gcloud", *args, "--project", self.project, "--region", self.region, "--quiet"]
        # Always capture, so a failure carries gcloud's own reason (e.g. PERMISSION_DENIED)
        # in the exception instead of only in the container log.
        out = subprocess.run(cmd, text=True, capture_output=True)
        if out.returncode != 0:
            raise subprocess.CalledProcessError(out.returncode, cmd, out.stdout, out.stderr)
        return out.stdout if capture else ""

    def url(self, service: str) -> str:
        return self._gcloud("run", "services", "describe", self._svc(service),
                            "--format", "value(status.url)", capture=True).strip()

    def describe(self, service: str) -> dict:
        raw = json.loads(self._gcloud("run", "services", "describe", self._svc(service),
                                      "--format", "json", capture=True))
        revs = json.loads(self._gcloud("run", "revisions", "list", "--service",
                                       self._svc(service), "--format", "json", capture=True))
        container = raw["spec"]["template"]["spec"]["containers"][0]
        traffic = raw.get("status", {}).get("traffic", [])
        serving = next((t["revisionName"] for t in traffic if t.get("percent") == 100), None)
        return {"service": service, "serving_revision": serving,
                "revisions": [r["metadata"]["name"] for r in revs],
                "env": {e["name"]: e.get("value", "") for e in container.get("env", [])},
                "memory": container.get("resources", {}).get("limits", {}).get("memory"),
                "url": raw.get("status", {}).get("url")}

    def _deploy(self, service: str, tag: str, env: dict[str, str]) -> None:
        env_arg = ",".join(f"{k}={v}" for k, v in env.items())
        self._gcloud("run", "deploy", self._svc(service), "--image", f"{self.image}:{tag}",
                     "--set-env-vars", env_arg, "--memory", f"{DEFAULT_MEMORY_MIB}Mi",
                     "--min-instances", "0", "--max-instances", "1",
                     "--allow-unauthenticated", "--service-account",
                     os.environ.get("VICTIM_SA", f"victim-sa@{self.project}.iam.gserviceaccount.com"))
        self._gcloud("run", "services", "update-traffic", self._svc(service), "--to-latest")

    def reset_all(self) -> None:
        for svc in reversed(SERVICES):
            env = base_env(svc)
            down = DOWNSTREAM_OF[svc]
            if down:
                env["DOWNSTREAM_URL"] = self.url(down)
            self._deploy(svc, "good", env)

    def deploy_revision(self, service: str, env_updates: dict[str, str]) -> str:
        # BUILD_VARIANT is baked into the image, so changing it means a new image tag.
        image_tag = env_updates.get("BUILD_VARIANT")
        if image_tag:
            cur = self.describe(service)["env"]
            env = {**cur, **env_updates}
            self._gcloud("run", "deploy", self._svc(service), "--image",
                         f"{self.image}:{image_tag}", "--set-env-vars",
                         ",".join(f"{k}={v}" for k, v in env.items()))
        else:
            env_arg = ",".join(f"{k}={v}" for k, v in env_updates.items())
            self._gcloud("run", "services", "update", self._svc(service),
                         "--update-env-vars", env_arg)
        self._gcloud("run", "services", "update-traffic", self._svc(service), "--to-latest")
        return self.describe(service)["serving_revision"]

    def rollback(self, service: str, to_revision: str) -> str:
        self._gcloud("run", "services", "update-traffic", self._svc(service),
                     "--to-revisions", f"{to_revision}=100")
        return to_revision

    def set_env_var(self, service: str, key: str, value: str) -> str:
        return self.deploy_revision(service, {key: value})

    def set_memory_limit(self, service: str, mib: int) -> str:
        self._gcloud("run", "services", "update", self._svc(service), "--memory", f"{mib}Mi")
        self._gcloud("run", "services", "update-traffic", self._svc(service), "--to-latest")
        return self.describe(service)["serving_revision"]

    def restart(self, service: str) -> str:
        return self.deploy_revision(service, {"RESTART_NONCE": str(int(time.time()))})

    def stop_all(self) -> None:
        raise NotImplementedError("Cloud Run services scale to zero on their own")

    def scale(self, service: str, min_instances: int, max_instances: int) -> None:
        self._gcloud("run", "services", "update", self._svc(service),
                     "--min-instances", str(min_instances),
                     "--max-instances", str(max_instances))


def get_platform():
    kind = os.environ.get("PAGERPILOT_PLATFORM", "local")
    return GcpPlatform() if kind == "gcp" else LocalPlatform()
