"""describe_resource: one tool that answers "what is wrong with this object?" for the common kinds.

For each kind it returns the same core (identity, owner references, status conditions with reasons and
messages, recent events) plus the few fields that explain that kind's failures. Events are read with the
object's UID, through the same helper namespace_events uses, so a describe never mixes in other objects'.
"""

import json
from typing import Any

from mcp_server.k8s.common import ToolBase, conditions_of, valid_name

GATEWAY_API = "gateway.networking.k8s.io"
EVENTS_SHOWN = 15

# kind -> (kubectl resource, namespaced)
KINDS: dict[str, tuple[str, bool]] = {
    "pod": ("pods", True),
    "deployment": ("deployments", True),
    "replicaset": ("replicasets", True),
    "pvc": ("persistentvolumeclaims", True),
    "node": ("nodes", False),
    "gateway": (f"gateways.{GATEWAY_API}", True),
    "httproute": (f"httproutes.{GATEWAY_API}", True),
}


def _ref(r: dict[str, Any]) -> dict[str, Any]:
    keys = ("group", "kind", "name", "namespace", "sectionName", "port")
    return {k: r[k] for k in keys if r.get(k) is not None}


def _pod(d: dict[str, Any]) -> dict[str, Any]:
    st, sp = d.get("status", {}), d.get("spec", {})
    containers = []
    for cs in st.get("containerStatuses", []) + st.get("initContainerStatuses", []):
        state = cs.get("state") or {}
        last = (cs.get("lastState") or {}).get("terminated") or {}
        reason = next(
            (
                {
                    "state": k,
                    "reason": v.get("reason"),
                    "message": (v.get("message") or "")[:300],
                    "exitCode": v.get("exitCode"),
                }
                for k, v in state.items()
                if v and (v.get("reason") or k == "terminated")
            ),
            {"state": next(iter(state), None)},
        )
        containers.append(
            {
                "name": cs.get("name"),
                "ready": cs.get("ready"),
                "restartCount": cs.get("restartCount"),
                **reason,
                "lastTerminated": {k: last.get(k) for k in ("reason", "exitCode", "finishedAt")}
                if last
                else None,
            }
        )
    return {
        "phase": st.get("phase"),
        "reason": st.get("reason"),
        "message": st.get("message"),
        "node": sp.get("nodeName"),
        "qosClass": st.get("qosClass"),
        "containers": containers,
    }


def _replicas(d: dict[str, Any]) -> dict[str, Any]:
    st = d.get("status", {})
    return {
        "desired": d.get("spec", {}).get("replicas"),
        "ready": st.get("readyReplicas", 0),
        "available": st.get("availableReplicas", 0),
        "updated": st.get("updatedReplicas"),
        "unavailable": st.get("unavailableReplicas"),
    }


def _pvc(d: dict[str, Any]) -> dict[str, Any]:
    sp = d.get("spec", {})
    return {
        "phase": d.get("status", {}).get("phase"),
        "storageClassName": sp.get("storageClassName"),
        "requested": sp.get("resources", {}).get("requests", {}).get("storage"),
        "volumeName": sp.get("volumeName"),
    }


def _node(d: dict[str, Any]) -> dict[str, Any]:
    sp, st = d.get("spec", {}), d.get("status", {})
    return {
        "unschedulable": bool(sp.get("unschedulable")),
        "taints": sp.get("taints", []),
        "allocatable": st.get("allocatable", {}),
        "kubelet": (st.get("nodeInfo") or {}).get("kubeletVersion"),
    }


def _gateway(d: dict[str, Any]) -> dict[str, Any]:
    sp, st = d.get("spec", {}), d.get("status", {})
    by_name = {ls.get("name"): ls for ls in st.get("listeners", [])}
    listeners = []
    for ls in sp.get("listeners", []):
        status = by_name.get(ls.get("name"), {})
        listeners.append(
            {
                "name": ls.get("name"),
                "port": ls.get("port"),
                "protocol": ls.get("protocol"),
                "hostname": ls.get("hostname"),
                "attachedRoutes": status.get("attachedRoutes"),
                "conditions": conditions_of({"status": status}),
            }
        )
    return {
        "gatewayClassName": sp.get("gatewayClassName"),
        "addresses": st.get("addresses", []),
        "listeners": listeners,
    }


def _httproute(d: dict[str, Any]) -> dict[str, Any]:
    sp, st = d.get("spec", {}), d.get("status", {})
    backends = [
        {**_ref(b), "weight": b.get("weight")}
        for rule in sp.get("rules", [])
        for b in rule.get("backendRefs", [])
    ]
    return {
        "hostnames": sp.get("hostnames", []),
        "parentRefs": [_ref(r) for r in sp.get("parentRefs", [])],
        "backendRefs": backends,
        # Accepted=False: the Gateway refused the route. ResolvedRefs=False: a backend is missing or
        # not allowed (no Service, or no ReferenceGrant for a cross-namespace one).
        "parents": [
            {
                "parentRef": _ref(p.get("parentRef", {})),
                "controller": p.get("controllerName"),
                "conditions": conditions_of({"status": p}),
            }
            for p in st.get("parents", [])
        ],
    }


EXTRA = {
    "pod": _pod,
    "deployment": _replicas,
    "replicaset": _replicas,
    "pvc": _pvc,
    "node": _node,
    "gateway": _gateway,
    "httproute": _httproute,
}


class DescribeTools(ToolBase):
    def describe_resource(self, kind: str, name: str, namespace: str = "") -> str:
        """Conditions, reasons, messages, owner references and recent events for one object.

        kind: pod, deployment, replicaset, pvc, node, gateway or httproute (case-insensitive).
        namespace is required for every kind except node.
        """
        k = (kind or "").lower()
        if k not in KINDS:
            raise ValueError(f"kind must be one of {sorted(KINDS)}")
        resource, namespaced = KINDS[k]
        n = valid_name(name, "name")
        args = ["get", resource, n]
        ns = ""
        if namespaced:
            if not namespace:
                raise ValueError(f"namespace is required for kind {k}")
            ns = self._ns(namespace)
            args += ["-n", ns]
        d = self._json(args)
        meta = d.get("metadata", {})
        out: dict[str, Any] = {
            "kind": k,
            "name": n,
            "namespace": ns or None,
            "uid": meta.get("uid"),
            "generation": meta.get("generation"),
            "observedGeneration": d.get("status", {}).get("observedGeneration"),
            "ownerReferences": [
                {"kind": o.get("kind"), "name": o.get("name"), "controller": o.get("controller")}
                for o in meta.get("ownerReferences", [])
            ],
            "conditions": conditions_of(d),
            **EXTRA[k](d),
            "events": self._object_events(k, n, ns, meta.get("uid") or ""),
        }
        return json.dumps(out, indent=1, default=str)

    def _object_events(self, kind: str, name: str, ns: str, uid: str) -> list[str] | str:
        if kind == "node":
            # Node events are recorded in the "default" namespace, often without the node's UID.
            if self._allowed is not None and "default" not in self._allowed:
                return "node events live in the default namespace, which this server does not read"
            return self._event_lines(
                "default",
                EVENTS_SHOWN,
                fields=f"involvedObject.kind=Node,involvedObject.name={name}",
            )
        return self._event_lines(ns, EVENTS_SHOWN, uid=uid)
