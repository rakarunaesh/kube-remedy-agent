"""Scan log text for failure signatures; report matched lines with their line numbers."""

import re
from dataclasses import dataclass, field

from core.forensics.rules import SIGNATURES

MAX_SCAN_LINES = 5000  # newest lines win
MAX_EXCERPTS = 2  # per signature
MAX_SIGNATURES = 6  # per report
EXCERPT_CHARS = 180
_TS = re.compile(
    r"^\[?(\d{4}-\d{2}-\d{2}[T\s]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2})?)\]?\s*"
)
_CRI = re.compile(r"^\S+\s+(?:stdout|stderr)\s+[FP]\s+")


@dataclass
class Finding:
    rule_id: str
    category: str
    title: str
    confidence: float
    count: int = 0
    excerpts: list[tuple[int, str | None, str]] = field(
        default_factory=list
    )  # (line, timestamp, text)


def _split(line: str) -> tuple[str | None, str]:
    line = _CRI.sub("", line.strip(), count=1)
    m = _TS.match(line)
    return (m.group(1), line[m.end() :]) if m else (None, line)


def analyze_logs(text: str) -> tuple[int, list[Finding]]:
    """(lines scanned, findings), strongest signature first."""
    lines = text.splitlines()
    offset = max(0, len(lines) - MAX_SCAN_LINES)
    found: dict[str, Finding] = {}
    for n, raw in enumerate(lines[offset:], start=offset + 1):
        if not raw.strip():
            continue
        ts, body = _split(raw)
        for sig in SIGNATURES:
            if sig.pattern.search(body):
                f = found.setdefault(
                    sig.rule_id, Finding(sig.rule_id, sig.category, sig.title, sig.confidence)
                )
                f.count += 1
                if len(f.excerpts) < MAX_EXCERPTS:
                    f.excerpts.append((n, ts, body[:EXCERPT_CHARS]))
    ranked = sorted(found.values(), key=lambda f: (-f.confidence, -f.count))
    return len(lines), ranked[:MAX_SIGNATURES]


def format_findings(scanned: int, findings: list[Finding]) -> str:
    """The evidence text. Line numbers let a human jump to the exact line."""
    if not findings:
        return f"log signals: no known failure signature in {scanned} lines"
    out = [f"log signals: {len(findings)} signature(s) in {scanned} lines"]
    for f in findings:
        out.append(f"[{f.rule_id}] {f.title} (suggests {f.category}; matched {f.count}x)")
        for line, ts, text in f.excerpts:
            out.append(f"  line {line}{' ' + ts if ts else ''}: {text}")
    return "\n".join(out)
