"""Telegram approval surface (human-in-the-loop).

Flow: the graph hits interrupt() in the approve node -> main.py calls
request_approval() -> the bot posts the action, evidence and guard flags with
Approve / Reject buttons -> Telegram calls our webhook -> main.py checks the
webhook secret, the approver allowlist and the action hash, mints a single-use
token, and resumes the graph with Command(resume=...).

Talks to the Bot API directly with httpx (no extra SDK).
"""
from __future__ import annotations

import html
import logging
from typing import Any

import httpx

from .config import settings

log = logging.getLogger("pagerpilot.approvals")
API = "https://api.telegram.org/bot{token}/{method}"


def _call(method: str, payload: dict[str, Any]) -> dict[str, Any] | None:
    if not settings.telegram_bot_token:
        log.info("telegram disabled (no token): %s %s", method, payload.get("text", "")[:200])
        return None
    r = httpx.post(API.format(token=settings.telegram_bot_token, method=method), json=payload, timeout=15)
    if r.status_code != 200:
        log.warning("telegram %s failed: %s", method, r.text[:300])
        return None
    return r.json()


def format_request(req: dict[str, Any]) -> str:
    a = req["action"]
    lines = [
        f"<b>PagerPilot: approval needed</b> ({html.escape(req['incident_id'])})",
        f"Attempt {req['attempt']} of {req['max_attempts']}",
        "",
        f"<b>Root cause:</b> {html.escape(req['root_cause'])} in {html.escape(req.get('root_cause_service', '?'))} "
        f"(confidence {req['confidence']:.2f})",
        f"<b>Action:</b> <code>{html.escape(a['action'])} {html.escape(str(a['params']))}</code>",
        f"<b>Target:</b> {html.escape(a['target_service'])}",
        "",
        "<b>Evidence:</b>",
    ]
    for ev in req.get("evidence", [])[:4]:
        lines.append(f"• [{ev['type']}] {html.escape(ev['id'])}: {html.escape(ev.get('excerpt', '')[:140])}")
    if req.get("disagreement"):
        lines += ["", "<b>Note:</b> the Investigator suggested a different action; it will NOT run."]
    if req.get("guard_flags"):
        lines += ["", f"<b>Guard flags:</b> {html.escape(', '.join(req['guard_flags'][:8]))}"]
    lines += ["", f"<i>action hash {req['action_hash']}</i>"]
    return "\n".join(lines)


def request_approval(req: dict[str, Any]) -> None:
    keyboard = {"inline_keyboard": [[
        {"text": "Approve", "callback_data": f"ap|{req['incident_id']}|{req['action_hash']}"},
        {"text": "Reject", "callback_data": f"rj|{req['incident_id']}|{req['action_hash']}"},
    ]]}
    for chat_id in settings.approver_chat_ids:
        _call("sendMessage", {"chat_id": chat_id, "text": format_request(req), "parse_mode": "HTML",
                              "reply_markup": keyboard})


def notify(text: str) -> None:
    for chat_id in settings.approver_chat_ids:
        _call("sendMessage", {"chat_id": chat_id, "text": text[:3500]})


def parse_callback(update: dict[str, Any]) -> dict[str, Any] | None:
    """Return {decision, incident_id, action_hash, chat_id, user_id, callback_id} or None."""
    cq = update.get("callback_query")
    if not cq or not isinstance(cq.get("data"), str):
        return None
    parts = cq["data"].split("|")
    if len(parts) != 3 or parts[0] not in {"ap", "rj"}:
        return None
    return {
        "decision": "approve" if parts[0] == "ap" else "reject",
        "incident_id": parts[1],
        "action_hash": parts[2],
        "chat_id": cq.get("message", {}).get("chat", {}).get("id"),
        "user_id": cq.get("from", {}).get("id"),
        "callback_id": cq.get("id"),
    }


def answer_callback(callback_id: str | None, text: str) -> None:
    if callback_id:
        _call("answerCallbackQuery", {"callback_query_id": callback_id, "text": text[:190]})
