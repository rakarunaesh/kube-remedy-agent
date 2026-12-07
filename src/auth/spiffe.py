"""SPIFFE JWT-SVID authenticator: the bearer token is a JWT signed by the SPIFFE trust domain.

The identity returned is the SPIFFE ID (`spiffe://<trust-domain>/<path>`), which the gateway policy is keyed by.
Verification follows the JWT-SVID spec and fails closed: any problem returns None (so HTTP 401), never a guess.

  - signature checked against the trust bundle (JWKS, `kid` must match a key in it); only asymmetric
    algorithms are accepted, so `alg: none` and HMAC key-confusion tokens are refused
  - `aud` must contain our audience, `exp` is required and checked, `sub` must be a SPIFFE ID in our trust domain

Scope: this verifies SVIDs; it does not fetch them. A SPIRE agent (workload API, or the `spiffe-helper` sidecar
writing a token file) issues them. X.509-SVID / mutual TLS is not implemented here.
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import jwt

log = logging.getLogger("kubeops.auth.spiffe")

ALGORITHMS = ["RS256", "RS384", "RS512", "ES256", "ES384", "ES512", "PS256", "PS384", "PS512"]
SPIFFE_SCHEME = "spiffe://"
# SPIFFE spec: trust domain and each path segment use only letters, digits, '.', '-' and '_'.
_DOMAIN = re.compile(r"^[A-Za-z0-9._-]+$")
_SEGMENT = re.compile(r"^[A-Za-z0-9._-]+$")


def parse_spiffe_id(value: object) -> tuple[str, str] | None:
    """Return (trust_domain, path) for a well-formed SPIFFE ID, else None."""
    if not isinstance(value, str) or not value.startswith(SPIFFE_SCHEME):
        return None
    rest = value[len(SPIFFE_SCHEME) :]
    domain, sep, path = rest.partition("/")
    if not domain or not sep or not path or "?" in value or "#" in value or "//" in rest:
        return None  # a workload ID needs a non-empty path; no query, fragment or empty segment
    segments = path.split("/")
    if not _DOMAIN.match(domain) or any(
        not _SEGMENT.match(x) or x in (".", "..") for x in segments
    ):
        return None  # spaces, control characters, ';' and the like are never valid in an ID
    return domain.lower(), "/" + path


class SpiffeJwtAuth:
    def __init__(
        self,
        trust_domain: str,
        audience: str,
        bundle: dict[str, Any] | Callable[[], dict[str, Any]],
        leeway_seconds: int = 30,
    ) -> None:
        self.trust_domain = trust_domain.lower()
        self.audience = audience
        self._bundle = bundle
        self.leeway = leeway_seconds

    @classmethod
    def from_bundle_file(
        cls, trust_domain: str, audience: str, path: str, leeway_seconds: int = 30
    ) -> SpiffeJwtAuth:
        """Re-read the JWKS file when it changes, so a rotated trust bundle is picked up without a restart."""
        cache: dict[str, Any] = {"mtime": None, "jwks": {"keys": []}}

        def load() -> dict[str, Any]:
            try:
                m = Path(path).stat().st_mtime_ns
                if m != cache["mtime"]:
                    cache.update(mtime=m, jwks=json.loads(Path(path).read_text()))
            except (OSError, ValueError):
                log.error("could not read SPIFFE trust bundle %s", path)
                return {"keys": []}  # fail closed
            return cache["jwks"]

        return cls(trust_domain, audience, load, leeway_seconds)

    def _jwks(self) -> dict[str, Any]:
        return self._bundle() if callable(self._bundle) else self._bundle

    def _key_for(self, kid: str | None) -> Any | None:
        for k in self._jwks().get("keys", []):
            if kid and k.get("kid") == kid and k.get("use", "jwt-svid") == "jwt-svid":
                return jwt.PyJWK.from_dict(k).key
        return None

    def authenticate(self, token: str | None) -> str | None:
        if not token:
            return None
        try:
            header = jwt.get_unverified_header(token)
            if header.get("alg") not in ALGORITHMS:
                return None
            key = self._key_for(header.get("kid"))
            if key is None:
                return None
            claims = jwt.decode(
                token,
                key=key,
                algorithms=ALGORITHMS,
                audience=self.audience,
                leeway=self.leeway,
                options={"require": ["exp", "sub", "aud"]},
            )
        except (jwt.PyJWTError, ValueError, KeyError, TypeError):
            return None
        parsed = parse_spiffe_id(claims.get("sub"))
        if parsed is None or parsed[0] != self.trust_domain:
            return None
        if float(claims["exp"]) < time.time() - self.leeway:  # belt and braces on top of PyJWT
            return None
        return str(claims["sub"])
