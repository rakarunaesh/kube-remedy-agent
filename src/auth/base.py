"""Authenticators turn a bearer token into an identity name (or None). Backends are swappable."""

import hmac
import os
from collections.abc import Callable
from typing import Protocol


class Authenticator(Protocol):
    def authenticate(self, token: str | None) -> str | None: ...


class StaticTokenAuth:
    """Shared secrets mapped to identities, compared in constant time.

    First backend (Govern step 1). TokenReview on projected ServiceAccount tokens and SPIFFE
    (Day 16-17) implement the same protocol, so nothing downstream changes.
    """

    def __init__(self, tokens: dict[str, str]) -> None:
        self._tokens = dict(tokens)

    @classmethod
    def from_env_string(cls, raw: str) -> "StaticTokenAuth":
        """`tokenA=kubeops-agent,tokenB=kubeops-executor`"""
        pairs = [p.split("=", 1) for p in raw.split(",") if "=" in p]
        return cls({t.strip(): who.strip() for t, who in pairs})

    def authenticate(self, token: str | None) -> str | None:
        if not token:
            return None
        found = None
        for known, identity in self._tokens.items():  # no early exit: constant-ish time
            if hmac.compare_digest(known.encode(), token.encode()):
                found = identity
        return found


class FakeAuth:
    """Local dev and evals: every caller is the same identity."""

    def __init__(self, identity: str = "kubeops-agent") -> None:
        self._identity = identity

    def authenticate(self, token: str | None) -> str | None:
        return self._identity


def authenticator_from_env(env: "dict[str, str] | os._Environ[str]") -> Authenticator | None:
    """MCP_AUTH=tokenreview (cluster) | spiffe (SPIRE socket, or a bundle file) | static (MCP_TOKENS) | unset (None = dev, unauthenticated)."""
    mode = env.get("MCP_AUTH") or ("static" if env.get("MCP_TOKENS") else "")
    if mode == "spiffe":
        missing = [k for k in ("MCP_SPIFFE_TRUST_DOMAIN", "MCP_SPIFFE_AUDIENCE") if not env.get(k)]
        if missing:
            raise RuntimeError(f"MCP_AUTH=spiffe needs {', '.join(missing)}")
        if not env.get("MCP_SPIFFE_BUNDLE_FILE"):
            # Default: ask the local SPIRE agent (Workload API socket) to validate each token.
            from auth.workload import SpiffeWorkloadAuth, WorkloadApi

            return SpiffeWorkloadAuth(
                env["MCP_SPIFFE_TRUST_DOMAIN"],
                env["MCP_SPIFFE_AUDIENCE"],
                WorkloadApi(env.get("SPIFFE_ENDPOINT_SOCKET") or None),
            )
        from auth.spiffe import SpiffeJwtAuth

        return SpiffeJwtAuth.from_bundle_file(
            env["MCP_SPIFFE_TRUST_DOMAIN"],
            env["MCP_SPIFFE_AUDIENCE"],
            env["MCP_SPIFFE_BUNDLE_FILE"],
        )
    if mode == "tokenreview":
        from auth.tokenreview import TokenReviewAuth

        ns = {n for n in env.get("MCP_TOKENREVIEW_NAMESPACES", "").split(",") if n}
        return TokenReviewAuth(
            env.get("MCP_TOKENREVIEW_AUDIENCE", "kubeops-mcp"), allowed_namespaces=ns or None
        )
    if mode == "static":
        return StaticTokenAuth.from_env_string(env.get("MCP_TOKENS", ""))
    return None


def file_token(path: str) -> "Callable[[], str | None]":
    """Read a (rotating) projected token from disk on every call."""
    from pathlib import Path

    def read() -> str | None:
        try:
            return Path(path).read_text().strip() or None
        except OSError:
            return None

    return read
