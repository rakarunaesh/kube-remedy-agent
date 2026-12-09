"""Shared by the k8s tool groups: the read-only kubectl runner and name validation.

Safety: no shell, verbs allowlisted, every name validated. There is deliberately no write verb here;
nothing in this project writes to the cluster: the agent recommends and a human runs the command.
"""

import re
import subprocess
from collections.abc import Callable

READ_VERBS = {"get", "describe", "logs", "top"}
_NAME = re.compile(r"^[a-z0-9]([-a-z0-9.]{0,251}[a-z0-9])?$")
_SELECTOR = re.compile(
    r"^[A-Za-z0-9_.\-/]+=[A-Za-z0-9_.\-]*(,[A-Za-z0-9_.\-/]+=[A-Za-z0-9_.\-]*)*$"
)
_UID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
MAX_EVENTS = 200
Kubectl = Callable[[list[str]], str]


class KubectlError(RuntimeError):
    pass


class ImpersonationRefused(PermissionError):
    pass


def impersonation_flags(identity: str | None) -> list[str]:
    """kubectl flags that make the API server treat the call as the verified SPIFFE caller.

    Fails closed: with no verified SPIFFE ID there is nothing to impersonate, and the call must NOT run
    as the server's own ServiceAccount. `system:authenticated` is added so discovery and the normal
    authenticated-user rules apply to the impersonated user as they would to a real one.
    """
    from auth.spiffe import parse_spiffe_id

    if not identity or parse_spiffe_id(identity) is None:
        raise ImpersonationRefused(
            "no verified SPIFFE identity to impersonate; refusing to act as the server"
        )
    return ["--as", identity, "--as-group", "system:authenticated"]


def make_kubectl(
    context: str | None = None, timeout: int = 20, impersonate: bool = False
) -> Kubectl:
    """`impersonate=True`: every call is made as the caller's SPIFFE ID (from the request's identity)."""

    def run(args: list[str]) -> str:
        if not args or args[0] not in READ_VERBS:
            raise ValueError(f"kubectl verb {args[:1]} is not allowed (read-only)")
        as_flags = []
        if impersonate:
            from auth.context import current_identity

            as_flags = impersonation_flags(current_identity.get())
        cmd = ["kubectl", *(["--context", context] if context else []), *as_flags, *args]
        r = subprocess.run(
            cmd, check=False, capture_output=True, text=True, timeout=timeout, shell=False
        )
        if r.returncode != 0:
            raise KubectlError(r.stderr.strip() or f"kubectl exited {r.returncode}")
        return r.stdout

    return run


def valid_name(value: str, what: str) -> str:
    if not isinstance(value, str) or not _NAME.match(value):
        raise ValueError(f"invalid {what}: {value!r}")
    return value


def valid_selector(value: str) -> str:
    if not isinstance(value, str) or not _SELECTOR.match(value):
        raise ValueError("label_selector must look like key=value[,key=value]")
    return value


def valid_uid(value: str) -> str:
    if not isinstance(value, str) or not _UID.match(value):
        raise ValueError(f"invalid uid: {value!r}")
    return value


def conditions_of(obj: dict, limit_message: int = 300) -> list[dict]:
    """status.conditions as {type,status,reason,message}; every kind reports failures this way."""
    return [
        {
            "type": c.get("type"),
            "status": c.get("status"),
            "reason": c.get("reason"),
            "message": (c.get("message") or "")[:limit_message],
        }
        for c in (obj.get("status") or {}).get("conditions") or []
    ]


class NamespaceNotAllowed(ValueError):
    pass


class ToolBase:
    """Shared plumbing for tool groups: the kubectl runner and the namespace allowlist."""

    _k: Kubectl
    _allowed: frozenset[str] | None = None

    def _ns(self, namespace: str) -> str:
        ns = valid_name(namespace, "namespace")
        if self._allowed is not None and ns not in self._allowed:
            raise NamespaceNotAllowed(f"namespace {ns!r} is not allowed for this server")
        return ns

    def _json(self, args: list[str]) -> dict:
        import json

        return json.loads(self._k([*args, "-o", "json"]))

    def _event_lines(self, ns: str, limit: int, uid: str = "", fields: str = "") -> list[str]:
        """Recent events, oldest first. `uid` keeps only events about that object (involvedObject.uid)."""
        if not 1 <= int(limit) <= MAX_EVENTS:
            raise ValueError(f"limit must be between 1 and {MAX_EVENTS}")
        args = ["get", "events", "-n", ns]
        selectors = [f"involvedObject.uid={valid_uid(uid)}"] if uid else []
        if fields:
            selectors.append(fields)
        if selectors:
            args += ["--field-selector", ",".join(selectors)]
        items = sorted(
            self._json(args).get("items", []),
            key=lambda e: e.get("lastTimestamp") or e.get("eventTime") or "",
        )[-int(limit) :]
        return [
            f"{e.get('lastTimestamp') or e.get('eventTime') or '?'} {e.get('type', '')} "
            f"{e.get('reason', '')} {e.get('involvedObject', {}).get('kind', '')}/"
            f"{e.get('involvedObject', {}).get('name', '')}: {e.get('message', '')}"
            for e in items
        ]
