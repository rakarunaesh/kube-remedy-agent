"""Deny-by-default tool policy: which identity may call which tool.

Identities are plain names (static token, ServiceAccount) or SPIFFE IDs (`spiffe://td/ns/x/sa/y`).
Rules, in order (first match decides):
  1. `never_allow` tools are refused for everyone, always.
  2. No identity, or an identity with no entry, is refused.
  3. Any other tool needs to be in the identity's `allow` list. There are no write tools to grant.

An entry key ending in `/*` matches every ID directly under that path (one segment, non-empty), for example
`spiffe://td/ns/dev/sa/*` for developers. An exact entry always wins over a wildcard.
"""

from dataclasses import dataclass
from pathlib import Path

import yaml


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: str


class Policy:
    def __init__(self, identities: dict[str, set[str]], never_allow: set[str]) -> None:
        self._grants = {name: frozenset(tools) for name, tools in identities.items()}
        self._never = never_allow

    @classmethod
    def load(cls, path: str | Path) -> "Policy":
        data = yaml.safe_load(Path(path).read_text()) or {}
        cfgs = data.get("identities") or {}
        ids = {name: set((cfg or {}).get("allow") or []) for name, cfg in cfgs.items()}
        return cls(ids, set(data.get("never_allow") or []))

    def _find(self, identity: str) -> frozenset[str] | None:
        if identity in self._grants:
            return self._grants[identity]
        for pattern, grants in self._grants.items():
            if pattern.endswith("/*"):
                prefix = pattern[:-1]  # keep the trailing slash
                rest = identity[len(prefix) :]
                if identity.startswith(prefix) and rest and "/" not in rest:
                    return grants
        return None

    def decide(self, identity: str | None, tool: str) -> Decision:
        if tool in self._never:
            return Decision(False, "tool is never allowed")
        if identity is None:
            return Decision(False, "no identity")
        grants = self._find(identity)
        if grants is None:
            return Decision(False, "unknown identity")
        if tool not in grants:
            return Decision(False, "tool not allowed for this identity")
        return Decision(True, "allowed")
