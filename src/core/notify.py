"""Notifier: tells a human what the copilot found. Console only for now.

Real channels (Telegram, Slack, webhook) implement the same (event, state) signature.
"""

import logging
from typing import Any

log = logging.getLogger("copilot.notify")


def _top_cause(state: dict[str, Any]) -> str:
    causes = state.get("causes") or []
    if not causes:
        return "unknown"
    c = causes[0]
    return f"{c.get('cause')} ({c.get('confidence', 0):.0%})"


def console_notify(event: str, state: dict[str, Any]) -> None:
    inc = state.get("incident_id")
    if event == "rca_only":
        cmds = (state.get("fix") or {}).get("commands") or []
        log.info(
            "[%s] DIAGNOSED: %s | recommended (not run): %s",
            inc,
            _top_cause(state),
            cmds[0] if cmds else "no command; see the report",
        )
    else:
        log.info("[%s] %s | status=%s", inc, event, state.get("status"))
