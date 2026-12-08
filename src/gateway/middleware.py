"""Wrap tool functions: authorize against the policy, audit every call, return structured errors."""

import functools
import inspect
import json
import logging
import time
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
        rid = audit.new_rid()
        if policy is not None:
            d = policy.decide(identity, name)
            sink.write(audit.record(identity, name, bound, d.allowed, d.reason, rid))
            if not d.allowed:
                if policy.is_critical(name):
                    log.warning(
                        "DENIED critical tool %s for identity %s: %s", name, identity, d.reason
                    )
                return error("denied", d.reason)
        else:
            sink.write(audit.record(identity, name, bound, True, "no policy configured", rid))
        outcome = "exception"  # stays this if the tool raises something we do not handle below
        started = time.perf_counter()
        try:
            result = fn(*args, **kwargs)
            outcome = "ok"
            return result
        except (NamespaceNotAllowed, ImpersonationRefused) as e:
            outcome = "forbidden"
            return error("forbidden", str(e))
        except ValueError as e:
            outcome = "invalid_argument"
            return error("invalid_argument", str(e))
        except KubectlError as e:
            msg = str(e)
            if (
                "Forbidden" in msg or "forbidden" in msg
            ):  # Kubernetes RBAC said no to the caller's identity
                outcome = "forbidden"
            else:
                outcome = (
                    "not_found" if "NotFound" in msg or "not found" in msg else "kubectl_error"
                )
            return error(outcome, msg)
        finally:
            elapsed_ms = (time.perf_counter() - started) * 1000
            sink.write(audit.completion(identity, name, rid, elapsed_ms, outcome))

    return wrapped
