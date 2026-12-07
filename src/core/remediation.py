"""Live execute / verify for the one approved fix: restore a Service selector.

The agent never patches anything itself: it re-reads live state, asks the executor service
(separate identity) to patch, then checks EndpointSlices, and rolls back if the Service did not
recover.
"""

import json
from typing import Any

from adapters.executor_client import Executor
from adapters.k8s import K8sReader

PATCH_ACTION = "patch_service_selector"


def parse_selector(raw: str) -> dict[str, str]:
    """`app=web,tier=fe` -> dict. Raises ValueError on anything else."""
    out: dict[str, str] = {}
    for part in (raw or "").split(","):
        k, sep, v = part.partition("=")
        if not sep or not k.strip() or not v.strip():
            raise ValueError(f"bad selector {raw!r}")
        out[k.strip()] = v.strip()
    return out


def _json(text: str) -> dict[str, Any]:
    try:
        v = json.loads(text)
        return v if isinstance(v, dict) else {}
    except json.JSONDecodeError:
        return {}


def rollout_status(dep: dict[str, Any]) -> tuple[bool, str]:
    """Is a Deployment's rollout finished? `dep` is the get_deployment tool output.

    Three things must hold, and the reason names the first that does not: the controller has observed the
    latest spec (observedGeneration reached generation), every replica is on the new template, and the
    desired number of replicas is available. Checking only `available` can pass on the old ReplicaSet.
    """
    gen, seen = dep.get("generation"), dep.get("observedGeneration")
    desired = dep.get("desired")
    if gen is None or seen is None or desired is None:
        return False, "deployment status is missing generation or replica fields"
    if seen < gen:
        return (
            False,
            f"controller has not observed the new spec (generation {gen}, observed {seen})",
        )
    if (dep.get("updated") or 0) < desired:
        return False, f"{dep.get('updated') or 0}/{desired} replicas are on the new template"
    if (dep.get("available") or 0) < desired:
        return False, f"{dep.get('available') or 0}/{desired} replicas available"
    return True, f"generation {gen} observed; {desired}/{desired} replicas updated and available"


def verify_deployment_rollout(reader: K8sReader, namespace: str, name: str) -> tuple[bool, str]:
    """One read of the Deployment, judged by rollout_status. For use after an approved Deployment change."""
    try:
        return rollout_status(_json(reader.get_deployment(namespace, name)))
    except Exception as e:  # noqa: BLE001
        return False, f"could not read deployment {namespace}/{name}: {type(e).__name__}"


def _ready_endpoints(reader: K8sReader, ns: str, svc: str) -> int | None:
    try:
        return int(_json(reader.list_endpointslices(ns, svc)).get("ready_endpoints", 0))
    except Exception:  # noqa: BLE001
        return None


def make_execute(reader: K8sReader, executor: Executor, record: dict[str, Any]):
    def execute(action: dict[str, Any]) -> dict[str, Any]:
        if action.get("id") != PATCH_ACTION:
            return {"ok": False, "detail": f"no executor for action {action.get('id')!r}"}
        p = action.get("params", {})
        ns, svc = p.get("namespace", ""), p.get("service", "")
        try:
            new = parse_selector(p.get("selector", ""))
            live = _json(reader.get_service(ns, svc)).get("selector") or {}
            # The new selector must match at least one existing pod: never patch to "nothing".
            sel = ",".join(f"{k}={v}" for k, v in new.items())
            if _json(reader.list_pods(ns, sel)).get("count", 0) < 1:
                return {"ok": False, "detail": f"no pod matches selector {sel}; refusing to patch"}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "detail": f"precheck failed: {type(e).__name__}: {e}"}
        # The exact failing resource and its state BEFORE the change, so the recheck can compare.
        failing = {
            "resource": f"Service {ns}/{svc}",
            "selector": live,
            "ready_endpoints": _ready_endpoints(reader, ns, svc),
        }
        out = executor.patch_service_selector(ns, svc, new, live)
        record.update(
            namespace=ns,
            service=svc,
            previous=out.get("previous_selector"),
            new=new,
            failing=failing,
        )
        return {"ok": bool(out.get("ok")), "detail": out.get("message") or out}

    return execute


def make_check_health(reader: K8sReader, executor: Executor, record: dict[str, Any]):
    def check_health(state: dict[str, Any]) -> dict[str, Any]:
        ns, svc = record.get("namespace"), record.get("service")
        if not ns or not svc:
            return {"healthy": False, "detail": "nothing was executed"}
        found = _ready_endpoints(reader, ns, svc)
        ready, err = (found or 0), (" (could not read endpoints)" if found is None else "")
        before = (record.get("failing") or {}).get("ready_endpoints")
        was = f"; before the change: {before}" if before is not None else ""
        if ready > 0:
            return {
                "healthy": True,
                "detail": f"Service {ns}/{svc}: {ready} ready endpoint(s){was}{err}",
            }
        rolled = False
        if record.get("previous") and record.get("new"):
            back = executor.patch_service_selector(ns, svc, record["previous"], record["new"])
            rolled = bool(back.get("ok"))
        return {
            "healthy": False,
            "rolled_back": rolled,
            "detail": f"no ready endpoints after patch{was}{err}; rollback {'done' if rolled else 'failed'}",
        }

    return check_health
