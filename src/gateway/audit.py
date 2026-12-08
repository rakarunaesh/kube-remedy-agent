"""One audit record per tool call. Arguments are hashed, never stored (they can name resources)."""

import hashlib
import itertools
import json
import logging
import time
from typing import Any, Protocol

log = logging.getLogger("kubeops.gateway.audit")

# Request ids are a per-process counter behind a boot-time prefix: no random bytes per call, and still
# unique across restarts so log lines from different runs never collide.
_BOOT = format(int(time.time()), "x")
_seq = itertools.count(1)


def new_rid() -> str:
    return f"{_BOOT}-{next(_seq):x}"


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
    identity: str | None,
    tool: str,
    arguments: dict[str, Any],
    allowed: bool,
    reason: str,
    rid: str | None = None,
) -> dict[str, Any]:
    """The policy decision, written BEFORE the tool runs so a crash or a denial is still on record."""
    return {
        "ts": time.time(),
        "event": "decision",
        "rid": rid,
        "identity": identity,
        "tool": tool,
        "args_hash": args_hash(arguments),
        "decision": "allow" if allowed else "deny",
        "reason": reason,
    }


def completion(
    identity: str | None, tool: str, rid: str, duration_ms: float, outcome: str
) -> dict[str, Any]:
    """Written AFTER an allowed call ran. `outcome` is "ok", an error kind, or "exception".

    Link it to its decision record by `rid`.
    """
    return {
        "ts": time.time(),
        "event": "call_done",
        "rid": rid,
        "identity": identity,
        "tool": tool,
        "duration_ms": round(duration_ms, 2),
        "outcome": outcome,
    }


def _percentile(sorted_values: list[float], pct: float) -> float:
    """Nearest-rank percentile of an ascending list."""
    rank = max(1, -(-int(pct * len(sorted_values)) // 100))
    return sorted_values[min(rank, len(sorted_values)) - 1]


def latency_by_tool(records: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Per-tool call count, error count and latency (ms) from `call_done` records."""
    durations: dict[str, list[float]] = {}
    errors: dict[str, int] = {}
    for r in records:
        if r.get("event") != "call_done":
            continue
        tool = str(r["tool"])
        durations.setdefault(tool, []).append(float(r["duration_ms"]))
        if r.get("outcome") != "ok":
            errors[tool] = errors.get(tool, 0) + 1
    out: dict[str, dict[str, Any]] = {}
    for tool, values in durations.items():
        s = sorted(values)
        out[tool] = {
            "calls": len(s),
            "errors": errors.get(tool, 0),
            "mean_ms": round(sum(s) / len(s), 2),
            "p50_ms": _percentile(s, 50),
            "p95_ms": _percentile(s, 95),
            "max_ms": s[-1],
        }
    return dict(sorted(out.items(), key=lambda kv: -kv[1]["p95_ms"]))


def records_from_log(lines: Any) -> list[dict[str, Any]]:
    """Audit records out of log text (`INFO kubeops.gateway.audit {json}`); other lines are skipped."""
    marker = "kubeops.gateway.audit "
    out = []
    for line in lines:
        if marker in line:
            try:
                out.append(json.loads(line.split(marker, 1)[1]))
            except json.JSONDecodeError:
                continue
    return out


if __name__ == "__main__":  # python -m gateway.audit < server.log
    import sys

    print(json.dumps(latency_by_tool(records_from_log(sys.stdin)), indent=2))
