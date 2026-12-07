"""Deny-by-default tool policy: which identity may call which tool.

Identities are plain names (static token, ServiceAccount) or SPIFFE IDs (`spiffe://td/ns/x/sa/y`).
Rules, in order (first match decides):
  1. `never_allow` tools are refused for everyone, always.
  2. No identity, or an identity with no entry, is refused.
  3. A `critical_tools` tool needs an explicit grant in the identity's `allow_critical` list. Listing it under
     `allow` is not enough, so a broad read-only grant can never include a write or other dangerous tool.
  4. Any other tool needs to be in the identity's `allow` list.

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


@dataclass(frozen=True)
class Grants:
    allow: frozenset[str]
    allow_critical: frozenset[str]


class Policy:
    def __init__(
        self,
        identities: dict[str, set[str]],
        never_allow: set[str],
        critical_tools: set[str] | None = None,
        critical_grants: dict[str, set[str]] | None = None,
    ) -> None:
        crit = critical_grants or {}
        self._grants = {
            name: Grants(frozenset(tools), frozenset(crit.get(name, ())))
            for name, tools in identities.items()
        }
        for name, tools in crit.items():  # an identity may hold only critical grants
            self._grants.setdefault(name, Grants(frozenset(), frozenset(tools)))
        self._never = never_allow
        self._critical = critical_tools or set()

    @classmethod
    def load(cls, path: str | Path) -> "Policy":
        data = yaml.safe_load(Path(path).read_text()) or {}
        cfgs = data.get("identities") or {}
        ids = {name: set((cfg or {}).get("allow") or []) for name, cfg in cfgs.items()}
        crit = {name: set((cfg or {}).get("allow_critical") or []) for name, cfg in cfgs.items()}
        return cls(
            ids, set(data.get("never_allow") or []), set(data.get("critical_tools") or []), crit
        )

    def _find(self, identity: str) -> Grants | None:
        if identity in self._grants:
            return self._grants[identity]
        for pattern, grants in self._grants.items():
            if pattern.endswith("/*"):
                prefix = pattern[:-1]  # keep the trailing slash
                rest = identity[len(prefix) :]
                if identity.startswith(prefix) and rest and "/" not in rest:
                    return grants
        return None

    def is_critical(self, tool: str) -> bool:
        return tool in self._critical

    def decide(self, identity: str | None, tool: str) -> Decision:
        if tool in self._never:
            return Decision(False, "tool is never allowed")
        if identity is None:
            return Decision(False, "no identity")
        grants = self._find(identity)
        if grants is None:
            return Decision(False, "unknown identity")
        if tool in self._critical:
            if tool not in grants.allow_critical:
                return Decision(False, "critical tool: not granted to this identity")
            return Decision(True, "allowed (critical grant)")
        if tool not in grants.allow:
            return Decision(False, "tool not allowed for this identity")
        return Decision(True, "allowed")
