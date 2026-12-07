"""Scheduling tools: list_replicasets (shows admission/quota failures), get_node_conditions."""

import json
import re

from mcp_server.k8s.common import ToolBase, valid_name

_UNITS = {
    "m": 0.001,
    "Ki": 1024,
    "Mi": 1024**2,
    "Gi": 1024**3,
    "Ti": 1024**4,
    "k": 1e3,
    "M": 1e6,
    "G": 1e9,
    "T": 1e12,
}


def _qty(value: object) -> float | None:
    m = re.fullmatch(r"([0-9.]+)([A-Za-z]*)", str(value))
    if not m or (m.group(2) and m.group(2) not in _UNITS):
        return None
    return float(m.group(1)) * (_UNITS[m.group(2)] if m.group(2) else 1)


MAX_NODES = 100


class SchedulingTools(ToolBase):
    def list_nodes(self) -> str:
        """All nodes: Ready, pressure conditions, taints, zone and allocatable. For scheduling failures."""
        items = self._json(["get", "nodes"]).get("items", [])
        rows = []
        for it in items[:MAX_NODES]:
            meta, sp, st = it.get("metadata", {}), it.get("spec", {}), it.get("status", {})
            labels = meta.get("labels", {})
            conds = {c["type"]: c["status"] for c in st.get("conditions", [])}
            rows.append(
                {
                    "name": meta.get("name"),
                    "ready": conds.get("Ready"),
                    "pressure": sorted(t for t, v in conds.items() if t != "Ready" and v == "True"),
                    "unschedulable": bool(sp.get("unschedulable")),
                    "taints": [
                        f"{t.get('key')}={t.get('value', '')}:{t.get('effect')}"
                        for t in sp.get("taints", [])
                    ],
                    "roles": sorted(
                        k.removeprefix("node-role.kubernetes.io/")
                        for k in labels
                        if k.startswith("node-role.kubernetes.io/")
                    ),
                    "zone": labels.get("topology.kubernetes.io/zone"),
                    "instanceType": labels.get("node.kubernetes.io/instance-type"),
                    "kubelet": (st.get("nodeInfo") or {}).get("kubeletVersion"),
                    "allocatable": {
                        k: v
                        for k, v in (st.get("allocatable") or {}).items()
                        if k in ("cpu", "memory", "pods")
                    },
                }
            )
        out: dict = {"count": len(items), "nodes": rows}
        if len(items) > MAX_NODES:
            out["truncated"] = len(items) - MAX_NODES
        return json.dumps(out, indent=1)

    def list_replicasets(self, namespace: str, deployment: str) -> str:
        """ReplicaSets of a Deployment with their failure conditions (e.g. admission denials)."""
        ns, dep = self._ns(namespace), valid_name(deployment, "deployment")
        d = self._json(["get", "rs", "-n", ns])
        out = []
        for it in d.get("items", []):
            owners = it["metadata"].get("ownerReferences", [])
            if not any(o["kind"] == "Deployment" and o["name"] == dep for o in owners):
                continue
            sp, st = it.get("spec", {}), it.get("status", {})
            out.append(
                {
                    "name": it["metadata"]["name"],
                    "revision": it["metadata"]
                    .get("annotations", {})
                    .get("deployment.kubernetes.io/revision"),
                    "created": it["metadata"].get("creationTimestamp"),
                    "desired": sp.get("replicas"),
                    "ready": st.get("readyReplicas", 0),
                    "conditions": [
                        {"type": c["type"], "reason": c.get("reason"), "message": c.get("message")}
                        for c in st.get("conditions", [])
                    ],
                    "images": [
                        c["image"]
                        for c in sp.get("template", {}).get("spec", {}).get("containers", [])
                    ],
                }
            )
        return json.dumps(out or f"no ReplicaSets for deployment {dep}", indent=1)

    def get_node_conditions(self, node: str) -> str:
        """Node conditions, taints and allocatable resources (cluster-scoped read)."""
        n = valid_name(node, "node")
        d = self._json(["get", "node", n])
        st, sp = d.get("status", {}), d.get("spec", {})
        return json.dumps(
            {
                "unschedulable": bool(sp.get("unschedulable")),
                "taints": sp.get("taints", []),
                "conditions": {c["type"]: c["status"] for c in st.get("conditions", [])},
                "allocatable": st.get("allocatable", {}),
            },
            indent=1,
        )

    def get_resourcequota(self, namespace: str) -> str:
        """ResourceQuotas: hard limit, current use, and which resources are at or over the limit."""
        ns = self._ns(namespace)
        items = self._json(["get", "resourcequota", "-n", ns]).get("items", [])
        out = []
        for it in items:
            hard = it.get("status", {}).get("hard", {})
            used = it.get("status", {}).get("used", {})
            at_limit = [
                k
                for k, h in hard.items()
                if (_qty(used.get(k, "0")) or 0) >= (_qty(h) or float("inf"))
            ]
            out.append(
                {"name": it["metadata"]["name"], "hard": hard, "used": used, "at_limit": at_limit}
            )
        return json.dumps(out or "no resource quotas", indent=1)
