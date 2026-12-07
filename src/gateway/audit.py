"""One audit record per tool call. Arguments are hashed, never stored (they can name resources)."""

import hashlib
import json
import logging
import time
from typing import Any, Protocol

log = logging.getLogger("kubeops.gateway.audit")


class AuditSink(Protocol):
    def write(self, record: dict[str, Any]) -> None: ...


def args_hash(arguments: dict[str, Any]) -> str:
    canon = json.dumps(arguments, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(canon.encode()).hexdigest()[:16]


def configure_logging() -> None:
    """Make `kubeops.*` log records (the audit trail) reach stderr at INFO.

    Python drops INFO records unless logging is configured, and uvicorn configures only its own loggers.
    Without this the audit sink is silent: every allowed call vanishes. Call once at server start.
    """
    root = logging.getLogger("kubeops")
    if not any(getattr(h, "_kubeops", False) for h in root.handlers):
        handler = logging.StreamHandler()
        handler._kubeops = True  # type: ignore[attr-defined]
        handler.setFormatter(logging.Formatter("%(levelname)s %(name)s %(message)s"))
        root.addHandler(handler)
    root.setLevel(logging.INFO)


class LogSink:
    def write(self, record: dict[str, Any]) -> None:
        log.info(json.dumps(record, sort_keys=True))


class MemorySink:
    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []

    def write(self, record: dict[str, Any]) -> None:
        self.records.append(record)


def record(
    identity: str | None, tool: str, arguments: dict[str, Any], allowed: bool, reason: str
) -> dict[str, Any]:
    return {
        "ts": time.time(),
        "identity": identity,
        "tool": tool,
        "args_hash": args_hash(arguments),
        "decision": "allow" if allowed else "deny",
        "reason": reason,
    }
