"""The ONLY write path: restore a Service selector. Separate service, separate identity.

Rules: one verb on one resource kind (JSON patch of /spec/selector on a Service); the namespace
allowlist applies; the live selector must still equal what the agent saw (stale plan refused);
the call must carry a fresh, single-use, signed approval bound to the exact parameters.
"""

import json
import subprocess
from collections.abc import Callable

from core.approval_token import NonceCache, verify
from core.grounding import action_hash
from mcp_server.k8s.common import KubectlError, ToolBase, valid_name

Kubectl = Callable[[list[str]], str]
_LABEL = __import__("re").compile(r"^[A-Za-z0-9]([-A-Za-z0-9_.]{0,61}[A-Za-z0-9])?$")


def make_write_kubectl(context: str | None = None, timeout: int = 20) -> Kubectl:
    """kubectl restricted to `get service` and `patch service` — nothing else can be spelled."""

    def run(args: list[str]) -> str:
        ok_get = args[:2] == ["get", "service"]
        ok_patch = args[:2] == ["patch", "service"] and "--type=json" in args
        if not (ok_get or ok_patch):
            raise ValueError(f"executor may only get/patch services, not {args[:2]}")
        cmd = ["kubectl", *(["--context", context] if context else []), *args]
        r = subprocess.run(
            cmd, check=False, capture_output=True, text=True, timeout=timeout, shell=False
        )
        if r.returncode != 0:
            raise KubectlError(r.stderr.strip() or f"kubectl exited {r.returncode}")
        return r.stdout

    return run


class ServiceExecutor(ToolBase):
    def __init__(
        self,
        secret: str,
        kubectl: Kubectl | None = None,
        allowed_namespaces: set[str] | None = None,
        nonces: NonceCache | None = None,
    ) -> None:
        if not secret:
            raise ValueError("an approval secret is required")
        self._secret = secret
        self._k = kubectl or make_write_kubectl()
        self._allowed = frozenset(allowed_namespaces) if allowed_namespaces else None
        self._nonces = nonces or NonceCache()

    def patch_service_selector(
        self,
        namespace: str,
        service: str,
        selector: dict[str, str],
        expected_selector: dict[str, str],
        issued_at: str,
        nonce: str,
        approval_token: str,
    ) -> str:
        """Replace a Service's selector after human approval. Refuses stale, replayed or unsigned calls."""
        ns, svc = self._ns(namespace), valid_name(service, "service")
        for label_map in (selector, expected_selector):
            for k, v in label_map.items():
                if not _LABEL.match(k.split("/")[-1]) or not _LABEL.match(v):
                    raise ValueError(f"invalid label {k!r}={v!r}")
        if not selector:
            raise ValueError("selector must not be empty")
        params = {
            "namespace": ns,
            "service": svc,
            "selector": selector,
            "expected_selector": expected_selector,
        }
        why = verify(self._secret, action_hash(params), issued_at, nonce, approval_token)
        if why:
            return json.dumps({"ok": False, "error": "unauthorized", "message": why})
        if not self._nonces.use(nonce):
            return json.dumps(
                {"ok": False, "error": "unauthorized", "message": "approval already used"}
            )
        live = (self._json(["get", "service", svc, "-n", ns]).get("spec") or {}).get(
            "selector"
        ) or {}
        if live != expected_selector:
            return json.dumps(
                {
                    "ok": False,
                    "error": "stale",
                    "message": f"live selector {live} != expected {expected_selector}",
                }
            )
        patch = json.dumps([{"op": "replace", "path": "/spec/selector", "value": selector}])
        self._k(["patch", "service", svc, "-n", ns, "--type=json", "-p", patch])
        return json.dumps({"ok": True, "previous_selector": live, "selector": selector})
