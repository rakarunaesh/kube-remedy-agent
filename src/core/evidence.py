"""Evidence handling: redact secrets, cap size, build the dicts the graph carries.

Order matters: redact FIRST (so a secret never reaches the DB, a prompt or a trace), then cap.
"""

import math
import re
from typing import Any

# --- redaction ----------------------------------------------------------------------------------
_PATTERNS: list[tuple[str, re.Pattern[str], str]] = [
    (
        "private_key",
        re.compile(
            r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.DOTALL
        ),
        "[REDACTED:private_key]",
    ),
    ("aws_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), "[REDACTED:aws_key]"),
    (
        "jwt",
        re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"),
        "[REDACTED:jwt]",
    ),
    (
        "bearer",
        re.compile(r"\b(Bearer)\s+[A-Za-z0-9._~+/=-]{12,}", re.IGNORECASE),
        r"\1 [REDACTED:token]",
    ),
    (
        "secret_kv",
        re.compile(
            r"(?i)\b([A-Za-z0-9_.-]*(?:password|passwd|secret|token|api[_-]?key|access[_-]?key)"
            r"[A-Za-z0-9_.-]*)([\"']?\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;}]+)"
        ),
        r"\1\2[REDACTED]",
    ),
    (
        # Provider tokens that carry no keyword next to them: OpenAI/Anthropic sk-..., GitHub, Slack.
        "provider_token",
        re.compile(
            r"\b(?:sk-(?:proj-|ant-)?[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{30,}"
            r"|github_pat_[A-Za-z0-9_]{20,}|xox[abprs]-[A-Za-z0-9-]{10,})"
        ),
        "[REDACTED:token]",
    ),
    (
        "cookie",
        re.compile(r"(?i)\b((?:set-)?cookie)(\s*:\s*)[^\r\n]+"),
        r"\1\2[REDACTED]",
    ),
    (
        "email",
        re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b"),
        "[REDACTED:email]",
    ),
]


def redact(text: str) -> tuple[str, int]:
    """Return (clean text, number of replacements). IPs are kept: they help debugging."""
    total = 0
    for _, pattern, repl in _PATTERNS:
        text, n = pattern.subn(repl, text)
        total += n
    return text, total


# --- size caps ----------------------------------------------------------------------------------
CHARS_PER_TOKEN = 4  # rough but conservative enough for budgeting

# kind -> (max tokens, which part to keep)
DEFAULT_CAPS: dict[str, tuple[int, str]] = {
    "logs": (800, "tail"),  # the end of the log is what crashed
    "describe": (700, "head_tail"),  # spec at the top, Events at the bottom
    "events": (400, "tail"),  # most recent first matters
    "pod": (300, "head"),
    "top": (100, "head"),
    "text": (300, "head"),
    "signals": (350, "head"),
}


def estimate_tokens(text: str) -> int:
    return math.ceil(len(text) / CHARS_PER_TOKEN)


def cap_text(text: str, max_tokens: int, keep: str = "tail") -> tuple[str, bool]:
    """Shrink to roughly max_tokens, cutting on line boundaries. Returns (text, truncated)."""
    if estimate_tokens(text) <= max_tokens:
        return text, False
    budget = max_tokens * CHARS_PER_TOKEN
    lines = text.splitlines()

    def take(seq: list[str], limit: int, from_end: bool) -> list[str]:
        out: list[str] = []
        used = 0
        for line in reversed(seq) if from_end else seq:
            if used + len(line) + 1 > limit and out:
                break
            out.append(line[:limit])
            used += len(line) + 1
        return out[::-1] if from_end else out

    if keep == "head":
        kept = take(lines, budget, False)
        dropped = len(lines) - len(kept)
        return "\n".join(kept) + f"\n[... {dropped} more lines truncated ...]", True
    if keep == "tail":
        kept = take(lines, budget, True)
        dropped = len(lines) - len(kept)
        return f"[... {dropped} earlier lines truncated ...]\n" + "\n".join(kept), True
    head = take(lines, budget // 2, False)
    tail = take(lines, budget // 2, True)
    dropped = max(len(lines) - len(head) - len(tail), 0)
    return "\n".join(head) + f"\n[... {dropped} lines truncated ...]\n" + "\n".join(tail), True


# --- evidence items -----------------------------------------------------------------------------
def build_evidence(
    ev_id: str,
    source: str,
    kind: str,
    raw: str,
    caps: dict[str, tuple[int, str]] | None = None,
    error: bool = False,
) -> tuple[dict[str, Any], str]:
    """Return (evidence dict for the graph, redacted-but-uncapped text for the replay store)."""
    clean, n_redacted = redact(raw)
    max_tokens, keep = (caps or DEFAULT_CAPS).get(kind, DEFAULT_CAPS["text"])
    summary, truncated = cap_text(clean, max_tokens, keep)
    item = {
        "id": ev_id,
        "source": source,
        "kind": kind,
        "summary": summary,
        "tokens_est": estimate_tokens(summary),
        "truncated": truncated,
        "redactions": n_redacted,
        "error": error,
    }
    return item, clean
