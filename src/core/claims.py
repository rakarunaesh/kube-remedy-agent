"""Claim check (code, zero tokens): a specific fact the model states must appear in the evidence it cites.

The model may write "the image tag is v2.1.9" or "exit code 137". We pull out the checkable facts (quoted
or backticked text, image references, exit codes, resource quantities, pod-like names) and look for each one
verbatim in the evidence the cause or proposal cites. A fact that appears nowhere is a fabrication.

Cause text problems cannot be fixed by re-running the proposal, so they cap the confidence (the report then
says it is inconclusive) instead of looping. Rationale problems go back to the model once.
"""

import re
from typing import Any

UNSUPPORTED_CONFIDENCE = 0.4  # below MIN_MODEL_CONFIDENCE in rca.py, so the report abstains

_QUOTED = re.compile(r"`([^`\n]{3,80})`|\"([^\"\n]{3,80})\"|'([^'\n]{3,80})'")
_IMAGE = re.compile(r"\b[a-z0-9][a-z0-9._-]*(?:/[a-z0-9._-]+)*:v?\d[\w.-]*", re.IGNORECASE)
_EXIT = re.compile(r"\bexit(?:\s*code)?\s*[:=]?\s*(\d{1,3})\b", re.IGNORECASE)
_QTY = re.compile(r"\b\d+(?:\.\d+)?(?:Mi|Gi|Ki|Ti|m)\b")
_PODISH = re.compile(r"\b[a-z][a-z0-9]*(?:-[a-z0-9]+)*-[a-z0-9]*\d[a-z0-9]*(?:-[a-z0-9]{4,})?\b")
_NORMALISE = re.compile(r"\s+")


def _norm(text: str) -> str:
    return _NORMALISE.sub(" ", text.lower())


def extract_claims(text: str) -> list[str]:
    """Checkable facts in `text`, deduplicated, in order of appearance."""
    found: list[str] = []
    for m in _QUOTED.finditer(text):
        found.append(next(g for g in m.groups() if g))
    found += [m.group(0) for m in _IMAGE.finditer(text)]
    found += [f"exit code {m.group(1)}" for m in _EXIT.finditer(text)]
    found += [m.group(0) for m in _QTY.finditer(text)]
    found += [m.group(0) for m in _PODISH.finditer(text)]
    return list(dict.fromkeys(c.strip() for c in found if c.strip()))


def _supported(claim: str, haystack: str) -> bool:
    c = _norm(claim)
    if c in haystack:
        return True
    m = re.fullmatch(r"exit code (\d+)", c)  # evidence may say "Exit Code: 137" or "exitCode": 137
    return bool(m and re.search(rf"exit\s*code\W{{0,4}}{m.group(1)}\b", haystack))


def _evidence_text(state: dict[str, Any], ids: set[str]) -> str:
    evidence = [e for e in state.get("evidence", []) if e["id"] in ids]
    labels = state.get("alert", {}).get("labels", {})
    return _norm(
        "\n".join(str(e.get("summary", "")) for e in evidence)
        + " "
        + " ".join(map(str, labels.values()))
    )


def check_claims(state: dict[str, Any]) -> tuple[list[str], list[str]]:
    """(cause_problems, rationale_problems). Both empty means every checkable fact was found."""
    causes = state.get("causes") or []
    proposal = state.get("proposal") or {}
    params = " ".join(str(v) for v in (proposal.get("action") or {}).get("params", {}).values())
    allowed = _norm(params)  # values the model proposes (a new limit) are not claims about the past
    cause_problems: list[str] = []
    if causes:
        top = causes[0]
        hay = _evidence_text(state, set(top.get("evidence_refs", [])))
        for claim in extract_claims(str(top.get("cause", ""))):
            if not _supported(claim, hay):
                cause_problems.append(f"cause states '{claim}', not found in its cited evidence")
    rationale_problems: list[str] = []
    cited = set(proposal.get("citations", [])) | set(
        (causes[0] if causes else {}).get("evidence_refs", [])
    )
    hay = _evidence_text(state, cited)
    for claim in extract_claims(str(proposal.get("rationale", ""))):
        if _norm(claim) in allowed:
            continue
        if not _supported(claim, hay):
            rationale_problems.append(
                f"rationale states '{claim}', not found in the cited evidence"
            )
    return cause_problems, rationale_problems
