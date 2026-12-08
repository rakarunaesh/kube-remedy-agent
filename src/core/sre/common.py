"""Shared helpers for the read-only SRE reports: tolerant JSON parsing, event parsing, timestamps."""

import json
import re
from datetime import UTC, datetime
from typing import Any

SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}
# "<time> <Warning|Normal> <Reason> <Kind>/<name>: <message>"  (the namespace_events tool format)
_EVENT = re.compile(r"^(\S+) (Warning|Normal) (\S+) (\S*?): (.*)$")


class ScanError(RuntimeError):
    """The namespace could not be read at all (forbidden, invalid, or the cluster is unreachable)."""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind


def jparse(text: Any) -> Any:
    """JSON from a tool result, or None when it is plain text (for example 'no network policies')."""
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return None


def jdict(text: Any) -> dict[str, Any]:
    v = jparse(text)
    return v if isinstance(v, dict) else {}


def jlist(text: Any) -> list[Any]:
    v = jparse(text)
    return v if isinstance(v, list) else []


def parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        t = datetime.fromisoformat(value)
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def parse_events(text: str) -> list[dict[str, Any]]:
    """Events as dicts: time (datetime or None), type, reason, object, message."""
    out = []
    for line in (text or "").splitlines():
        m = _EVENT.match(line.strip())
        if m:
            ts, typ, reason, obj, msg = m.groups()
            out.append(
                {
                    "time": parse_time(ts),
                    "type": typ,
                    "reason": reason,
                    "object": obj,
                    "message": msg,
                }
            )
    return out


def classify_error(e: Exception) -> str:
    """forbidden | not_installed | unavailable, from the exception the reader raised."""
    from mcp_server.k8s.common import NamespaceNotAllowed

    kind = getattr(e, "kind", "")
    text = str(e)
    if isinstance(e, NamespaceNotAllowed) or kind == "forbidden":
        return "forbidden"
    if "doesn't have a resource type" in text or "no matches for kind" in text:
        return "not_installed"
    return kind or "unavailable"


def scan_error(e: Exception) -> "ScanError":
    """The ScanError for a failed namespace read: forbidden beats invalid, because the allowlist
    error is itself a ValueError."""
    kind = classify_error(e)
    if kind == "unavailable" and isinstance(e, ValueError):
        kind = "invalid"
    return ScanError(kind, str(e))
