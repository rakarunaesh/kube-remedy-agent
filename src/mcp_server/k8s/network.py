"""Network tools: get_service, list_endpointslices, list_networkpolicies."""

import json
from typing import Any

from mcp_server.k8s.common import ToolBase, valid_name, valid_selector


class NetworkTools(ToolBase):
    def get_service(self, namespace: str, name: str) -> str:
        """Service type, selector and ports. Compare the selector with pod labels."""
        ns, n = self._ns(namespace), valid_name(name, "service")
        d = self._json(["get", "service", n, "-n", ns])
        sp = d.get("spec", {})
        out = {
            "type": sp.get("type"),
            "clusterIP": sp.get("clusterIP"),
            "selector": sp.get("selector") or {},
            "ports": [
                {"name": p.get("name"), "port": p.get("port"), "targetPort": p.get("targetPort")}
                for p in sp.get("ports", [])
            ],
        }
        return json.dumps(out, indent=1)

    def list_endpointslices(
        self, namespace: str, service: str = "", label_selector: str = ""
    ) -> str:
        """Ready vs not-ready endpoints behind a Service. Empty means no matching ready pods.

        Give `service`, or a `label_selector` over the EndpointSlices themselves, or both (both must match).
        """
        ns = self._ns(namespace)
        if not service and not label_selector:
            raise ValueError("give a service or a label_selector")
        svc = valid_name(service, "service") if service else ""
        sel = ([f"kubernetes.io/service-name={svc}"] if svc else []) + (
            [valid_selector(label_selector)] if label_selector else []
        )
        d = self._json(["get", "endpointslices", "-n", ns, "-l", ",".join(sel)])
        slices: list[dict[str, Any]] = []
        for it in d.get("items", []):
            eps = it.get("endpoints") or []
            slices.append(
                {
                    "ready": sum(1 for e in eps if e.get("conditions", {}).get("ready")),
                    "not_ready": sum(1 for e in eps if not e.get("conditions", {}).get("ready")),
                    "pods": sorted(
                        e["targetRef"]["name"]
                        for e in eps
                        if e.get("targetRef", {}).get("kind") == "Pod"
                    ),
                    "ports": [p.get("port") for p in it.get("ports") or []],
                }
            )
        total_ready = sum(s["ready"] for s in slices)
        return json.dumps(
            {
                "service": svc or None,
                "selector": ",".join(sel),
                "ready_endpoints": total_ready,
                "slices": slices,
            },
            indent=1,
        )

    def list_networkpolicies(self, namespace: str) -> str:
        """Policies in the namespace: which pods they select and which directions they restrict."""
        ns = self._ns(namespace)
        d = self._json(["get", "networkpolicies", "-n", ns])
        out = [
            {
                "name": it["metadata"]["name"],
                "podSelector": it.get("spec", {}).get("podSelector", {}).get("matchLabels") or {},
                "policyTypes": it.get("spec", {}).get("policyTypes", []),
                "ingress_rules": len(it.get("spec", {}).get("ingress") or []),
                "egress_rules": len(it.get("spec", {}).get("egress") or []),
            }
            for it in d.get("items", [])
        ]
        return json.dumps(out or "no network policies", indent=1)

    def get_ingress(self, namespace: str, name: str) -> str:
        """Ingress class, hosts, paths with their backend Service:port, and the assigned address."""
        ns, n = self._ns(namespace), valid_name(name, "ingress")
        d = self._json(["get", "ingress", n, "-n", ns])
        rules = []
        for r in d.get("spec", {}).get("rules", []):
            for path in (r.get("http") or {}).get("paths", []):
                svc = (path.get("backend") or {}).get("service", {})
                rules.append(
                    {
                        "host": r.get("host"),
                        "path": path.get("path"),
                        "service": svc.get("name"),
                        "port": (svc.get("port") or {}).get("number")
                        or (svc.get("port") or {}).get("name"),
                    }
                )
        return json.dumps(
            {
                "class": d.get("spec", {}).get("ingressClassName"),
                "rules": rules,
                "address": d.get("status", {}).get("loadBalancer", {}).get("ingress", []),
            },
            indent=1,
        )
