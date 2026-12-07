"""Notifier: tells a human what the copilot found / wants to do. Console only for now.

Real channels (Telegram, Slack, webhook) implement the same (event, state) signature.
"""

import logging
from typing import Any

from core.grounding import action_hash

log = logging.getLogger("copilot.notify")


def _top_cause(state: dict[str, Any]) -> str:
    causes = state.get("causes") or []
    if not causes:
        return "unknown"
    c = causes[0]
    return f"{c.get('cause')} ({c.get('confidence', 0):.0%})"


def console_notify(event: str, state: dict[str, Any]) -> None:
    inc = state.get("incident_id")
    if event == "approval_requested":
        action = state["proposal"]["action"]
        log.info(
            "[%s] APPROVAL NEEDED: %s | proposed %s %s | approve with action_hash=%s",
            inc,
            _top_cause(state),
            action["id"],
            action.get("params"),
            action_hash(action),
        )
    else:
        log.info("[%s] %s | status=%s", inc, event, state.get("status"))
