"""Commander settings, read once from the environment.

On Cloud Run, secrets (NIM key, Investigator token, Telegram token, HMAC
secret, alert token, eval token) come from Secret Manager via --set-secrets.
Locally, investigator.llm.load_dotenv() reads the repo's .env (never committed).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


def _ints(name: str) -> set[int]:
    return {int(x) for x in _env(name).split(",") if x.strip()}


@dataclass(frozen=True)
class Settings:
    store_backend: str = field(default_factory=lambda: _env("STORE_BACKEND", "local"))      # firestore | local
    checkpointer: str = field(default_factory=lambda: _env("CHECKPOINTER", "memory"))       # firestore | memory
    planner: str = field(default_factory=lambda: _env("COMMANDER_PLANNER", "nim"))          # nim | heuristic
    gcp_project: str = field(default_factory=lambda: _env("GCP_PROJECT"))
    local_store_path: str = field(default_factory=lambda: _env("COMMANDER_STORE_PATH", "commander/.local/store.json"))

    # Investigator (A2A, JSON-RPC, bearer token). On Cloud Run with
    # --no-allow-unauthenticated, an ID token for INVESTIGATOR_URL goes in
    # X-Serverless-Authorization so Authorization stays free for the bearer token.
    investigator_url: str = field(default_factory=lambda: _env("INVESTIGATOR_URL", "http://127.0.0.1:8090/"))
    investigator_token: str = field(default_factory=lambda: _env("INVESTIGATOR_TOKEN"))
    investigator_cloud_run_auth: bool = field(default_factory=lambda: _env("INVESTIGATOR_CLOUD_RUN_AUTH", "false") == "true")
    max_rounds: int = field(default_factory=lambda: int(_env("MAX_ROUNDS", "3")))

    # Approvals
    telegram_bot_token: str = field(default_factory=lambda: _env("TELEGRAM_BOT_TOKEN"))
    telegram_webhook_secret: str = field(default_factory=lambda: _env("TELEGRAM_WEBHOOK_SECRET", "change-me"))
    approver_chat_ids: set[int] = field(default_factory=lambda: _ints("APPROVER_CHAT_IDS"))
    approval_hmac_secret: str = field(default_factory=lambda: _env("APPROVAL_HMAC_SECRET", "local-dev-secret"))
    approval_ttl_s: int = field(default_factory=lambda: int(_env("APPROVAL_TTL_S", "900")))

    # Inbound alerts (victim/monitor.py sends X-Alert-Token)
    alert_token: str = field(default_factory=lambda: _env("ALERT_TOKEN", "local-alert"))

    # Eval mode: an extra approver on the same code path (evals/harness.py --driver commander)
    eval_mode: bool = field(default_factory=lambda: _env("EVAL_MODE", "false").lower() == "true")
    eval_token: str = field(default_factory=lambda: _env("EVAL_TOKEN", "local-eval"))

    # Loop limits and guardrails
    max_attempts: int = field(default_factory=lambda: int(_env("MAX_ATTEMPTS", "3")))
    max_actions_per_incident: int = field(default_factory=lambda: int(_env("MAX_ACTIONS_PER_INCIDENT", "3")))
    max_actions_per_hour: int = field(default_factory=lambda: int(_env("MAX_ACTIONS_PER_HOUR", "10")))
    verify_window_s: float = field(default_factory=lambda: float(_env("VERIFY_WINDOW_S", "15")))


settings = Settings()
