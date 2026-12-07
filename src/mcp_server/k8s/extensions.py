"""Extension tools: admission webhooks, CRDs and custom resources (operators). Read-only.

Why: an org with operators and admission controllers fails in ways pods do not show (a webhook
denies creation, a CRD is not established, a custom resource reports Ready=False). These tools expose
those states; they never read Secret-typed resources.
"""

import json
import re
from typing import Any

from mcp_server.k8s.common import ToolBase, valid_name

MAX_ITEMS = 50
_RESOURCE = re.compile(r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?(\.[a-z0-9]([-a-z0-9]*[a-z0-9])?)*$")
# Cluster-scoped custom resources that may be listed without a namespace (nothing else may).
_CLUSTER_SCOPED = {"gatewayclasses.gateway.networking.k8s.io"}
_DENIED_RESOURCES = {"secret", "secrets", "serviceaccounts/token", "tokenreviews", "tokenrequests"}


def _conditions(obj: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "type": c.get("type"),
            "status": c.get("status"),
            "reason": c.get("reason"),
            "message": (c.get("message") or "")[:300],
        }
        for c in (obj.get("status") or {}).get("conditions") or []
    ]


class ExtensionTools(ToolBase):
    def list_webhook_configurations(self) -> str:
        """Validating and mutating admission webhooks: failurePolicy, scope, rules, backing Service.

        A webhook with failurePolicy=Fail whose Service is down blocks every matching create/update.
        """
        out: list[dict[str, Any]] = []
        for kind in ("validatingwebhookconfigurations", "mutatingwebhookconfigurations"):
            for it in self._json(["get", kind]).get("items", []):
                for w in it.get("webhooks", []):
                    svc = (w.get("clientConfig") or {}).get("service") or {}
                    out.append(
                        {
                            "kind": kind.removesuffix("webhookconfigurations"),
                            "configuration": it["metadata"]["name"],
                            "webhook": w.get("name"),
                            "failurePolicy": w.get("failurePolicy"),
                            "timeoutSeconds": w.get("timeoutSeconds"),
                            "namespaceSelector": w.get("namespaceSelector") or {},
                            "service": f"{svc.get('namespace')}/{svc.get('name')}" if svc else None,
                            "rules": [
                                {"resources": r.get("resources"), "operations": r.get("operations")}
                                for r in w.get("rules", [])
                            ],
                        }
                    )
        return json.dumps(out[:MAX_ITEMS] or "no admission webhooks", indent=1)

    def get_crd(self, name: str) -> str:
        """A CustomResourceDefinition: group, scope, served versions and whether it is Established."""
        n = valid_name(name, "crd")
        d = self._json(["get", "crd", n])
        sp = d.get("spec", {})
        return json.dumps(
            {
                "group": sp.get("group"),
                "kind": (sp.get("names") or {}).get("kind"),
                "scope": sp.get("scope"),
                "versions": [
                    {"name": v.get("name"), "served": v.get("served"), "storage": v.get("storage")}
                    for v in sp.get("versions", [])
                ],
                "conditions": _conditions(d),
            },
            indent=1,
        )

    def list_custom_resources(self, resource: str, namespace: str = "") -> str:
        """Instances of a custom resource (for example `certificates.cert-manager.io`) with conditions.

        Look for Ready=False and the condition message: operators report their failures there.
        Gateway API: `httproutes.gateway.networking.k8s.io`, `gateways.gateway.networking.k8s.io` and
        `referencegrants.gateway.networking.k8s.io` take a namespace; `gatewayclasses.gateway.networking.k8s.io`
        is cluster-scoped and takes none.
        """
        if not _RESOURCE.match(resource) or resource.split(".")[0] in _DENIED_RESOURCES:
            raise ValueError(f"resource {resource!r} is not allowed")
        if resource in _CLUSTER_SCOPED:
            args = ["get", resource]
        else:
            if not namespace:
                raise ValueError("namespace is required for this resource")
            args = ["get", resource, "-n", self._ns(namespace)]
        items = self._json(args).get("items", [])
        rows = []
        for it in items[:MAX_ITEMS]:
            row: dict[str, Any] = {"name": it["metadata"]["name"], "conditions": _conditions(it)}
            status = it.get("status") or {}
            for key in ("notAfter", "renewalTime"):  # cert-manager: when the certificate expires
                if status.get(key):
                    row[key] = status[key]
            if resource.startswith("referencegrants."):  # no status: the spec is the content
                row["from"] = it.get("spec", {}).get("from", [])
                row["to"] = it.get("spec", {}).get("to", [])
            rows.append(row)
        return json.dumps({"count": len(items), "items": rows}, indent=1)
