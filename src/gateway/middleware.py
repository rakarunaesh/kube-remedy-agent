"""Wrap tool functions: authorize against the policy, audit every call, return structured errors."""

import functools
import inspect
import json
import logging
from collections.abc import Callable
from typing import Any

from auth.context import current_identity
from gateway import audit
from gateway.policy import Policy
from mcp_server.k8s.common import ImpersonationRefused, KubectlError, NamespaceNotAllowed

log = logging.getLogger("kubeops.gateway")


def error(kind: str, message: str) -> str:
    return json.dumps({"error": kind, "message": message})


def guard(fn: Callable[..., str], policy: Policy | None, sink: audit.AuditSink) -> Callable:
    """Policy check + audit + structured errors. `policy=None` skips only the policy check."""
    name = fn.__name__
    sig = inspect.signature(fn)

    @functools.wraps(fn)
    def wrapped(*args: Any, **kwargs: Any) -> str:
        identity = current_identity.get()
        bound = sig.bind_partial(*args, **kwargs).arguments
        if policy is not None:
            d = policy.decide(identity, name)
            sink.write(audit.record(identity, name, bound, d.allowed, d.reason))
            if not d.allowed:
                if policy.is_critical(name):
                    log.warning(
                        "DENIED critical tool %s for identity %s: %s", name, identity, d.reason
                    )
                return error("denied", d.reason)
        else:
            sink.write(audit.record(identity, name, bound, True, "no policy configured"))
        try:
            return fn(*args, **kwargs)
        except (NamespaceNotAllowed, ImpersonationRefused) as e:
            return error("forbidden", str(e))
        except ValueError as e:
            return error("invalid_argument", str(e))
        except KubectlError as e:
            msg = str(e)
            if (
                "Forbidden" in msg or "forbidden" in msg
            ):  # Kubernetes RBAC said no to the caller's identity
                kind = "forbidden"
            else:
                kind = "not_found" if "NotFound" in msg or "not found" in msg else "kubectl_error"
            return error(kind, msg)

    return wrapped
