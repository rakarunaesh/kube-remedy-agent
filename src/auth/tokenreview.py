"""Authenticate callers with Kubernetes TokenReview on projected ServiceAccount tokens.

The caller pod mounts a short-lived token whose audience is this service (for example `kubeops-mcp`).
We ask the API server to validate it; the identity is the ServiceAccount name. A token minted for
another audience (or a normal automounted token) is refused, so a stolen token from another
service cannot be replayed here.

Needs RBAC `create` on `tokenreviews.authentication.k8s.io` for the server's own ServiceAccount.
"""

import json
import ssl
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

SA_DIR = Path("/var/run/secrets/kubernetes.io/serviceaccount")
PostFn = Callable[[dict[str, Any]], dict[str, Any]]


def in_cluster_post() -> PostFn:
    """POST a TokenReview to the in-cluster API server using this pod's own token."""
    ctx = ssl.create_default_context(cafile=str(SA_DIR / "ca.crt"))

    def post(body: dict[str, Any]) -> dict[str, Any]:
        token = (SA_DIR / "token").read_text().strip()
        req = urllib.request.Request(
            "https://kubernetes.default.svc/apis/authentication.k8s.io/v1/tokenreviews",
            data=json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5, context=ctx) as r:
            return json.loads(r.read())

    return post


class TokenReviewAuth:
    def __init__(
        self,
        audience: str,
        post: PostFn | None = None,
        allowed_namespaces: set[str] | None = None,
        cache_seconds: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._aud = audience
        self._post = post
        self._ns = allowed_namespaces
        self._ttl = cache_seconds
        self._clock = clock
        self._cache: dict[str, tuple[float, str | None]] = {}

    def authenticate(self, token: str | None) -> str | None:
        if not token:
            return None
        now = self._clock()
        hit = self._cache.get(token)
        if hit and now - hit[0] < self._ttl:
            return hit[1]
        identity = self._review(token)
        if len(self._cache) > 1024:
            self._cache.clear()
        self._cache[token] = (now, identity)
        return identity

    def _review(self, token: str) -> str | None:
        post = self._post or in_cluster_post()
        self._post = post
        body = {
            "apiVersion": "authentication.k8s.io/v1",
            "kind": "TokenReview",
            "spec": {"token": token, "audiences": [self._aud]},
        }
        try:
            status = post(body).get("status") or {}
        except Exception:  # noqa: BLE001 - fail closed
            return None
        if not status.get("authenticated"):
            return None
        if self._aud not in (status.get("audiences") or []):
            return None
        parts = ((status.get("user") or {}).get("username") or "").split(":")
        # system:serviceaccount:<namespace>:<name>
        if len(parts) != 4 or parts[:2] != ["system", "serviceaccount"]:
            return None
        namespace, name = parts[2], parts[3]
        if self._ns is not None and namespace not in self._ns:
            return None
        return name
