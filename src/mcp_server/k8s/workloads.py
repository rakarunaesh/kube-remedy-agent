"""Workload tools: Deployments, StatefulSets, DaemonSets, CronJobs and ConfigMaps (keys only)."""

import json

from mcp_server.k8s.common import ToolBase, conditions_of, valid_name

MAX_WORKLOADS = 100
_CONTROLLERS = (
    ("Deployment", "deployments"),
    ("StatefulSet", "statefulsets"),
    ("DaemonSet", "daemonsets"),
)


class WorkloadTools(ToolBase):
    def list_workloads(self, namespace: str) -> str:
        """Deployments, StatefulSets and DaemonSets with replicas, selector and each container's
        requests and limits. For health sweeps: single replicas, unready replicas, missing limits."""
        ns = self._ns(namespace)
        rows: list[dict] = []
        for kind, resource in _CONTROLLERS:
            for it in self._json(["get", resource, "-n", ns]).get("items", []):
                sp, st = it.get("spec", {}), it.get("status", {})
                daemon = kind == "DaemonSet"
                rows.append(
                    {
                        "kind": kind,
                        "name": it["metadata"]["name"],
                        "desired": st.get("desiredNumberScheduled")
                        if daemon
                        else sp.get("replicas"),
                        "ready": (st.get("numberReady") if daemon else st.get("readyReplicas"))
                        or 0,
                        "selector": (sp.get("selector") or {}).get("matchLabels") or {},
                        "created": it["metadata"].get("creationTimestamp"),
                        "containers": [
                            {
                                "name": c.get("name"),
                                "image": c.get("image"),
                                "requests": (c.get("resources") or {}).get("requests") or {},
                                "limits": (c.get("resources") or {}).get("limits") or {},
                            }
                            for c in sp.get("template", {}).get("spec", {}).get("containers", [])
                        ],
                    }
                )
        out: dict = {"count": len(rows), "workloads": rows[:MAX_WORKLOADS]}
        if len(rows) > MAX_WORKLOADS:
            out["truncated"] = len(rows) - MAX_WORKLOADS
        return json.dumps(out, indent=1)

    def get_deployment(self, namespace: str, name: str) -> str:
        ns, n = self._ns(namespace), valid_name(name, "deployment")
        data = json.loads(self._k(["get", "deployment", n, "-n", ns, "-o", "json"]))
        st, sp = data.get("status", {}), data.get("spec", {})
        out = {
            "generation": data.get("metadata", {}).get("generation"),
            "observedGeneration": st.get("observedGeneration"),
            "desired": sp.get("replicas"),
            "available": st.get("availableReplicas", 0),
            "ready": st.get("readyReplicas", 0),
            "updated": st.get("updatedReplicas", 0),
            "conditions": [
                {
                    "type": c["type"],
                    "status": c["status"],
                    "reason": c.get("reason"),
                    "message": c.get("message"),
                }
                for c in st.get("conditions", [])
            ],
            "images": [
                c["image"] for c in sp.get("template", {}).get("spec", {}).get("containers", [])
            ],
        }
        return json.dumps(out, indent=1)

    def get_hpa(self, namespace: str, name: str) -> str:
        """HorizontalPodAutoscaler: targets, current metrics, replica bounds, and why it cannot scale."""
        ns, n = self._ns(namespace), valid_name(name, "hpa")
        d = self._json(["get", "hpa", n, "-n", ns])
        sp, st = d.get("spec", {}), d.get("status", {})
        return json.dumps(
            {
                "min": sp.get("minReplicas"),
                "max": sp.get("maxReplicas"),
                "current": st.get("currentReplicas"),
                "desired": st.get("desiredReplicas"),
                "metrics": sp.get("metrics", []),
                "currentMetrics": st.get("currentMetrics"),
                "conditions": [
                    {
                        "type": c["type"],
                        "status": c["status"],
                        "reason": c.get("reason"),
                        "message": c.get("message"),
                    }
                    for c in st.get("conditions", [])
                ],
            },
            indent=1,
        )

    def get_job(self, namespace: str, name: str) -> str:
        """Job counters, backoff limit and failure conditions (pods may already be gone)."""
        ns, n = self._ns(namespace), valid_name(name, "job")
        d = self._json(["get", "job", n, "-n", ns])
        sp, st = d.get("spec", {}), d.get("status", {})
        return json.dumps(
            {
                "completions": sp.get("completions"),
                "backoffLimit": sp.get("backoffLimit"),
                "active": st.get("active", 0),
                "succeeded": st.get("succeeded", 0),
                "failed": st.get("failed", 0),
                "conditions": [
                    {
                        "type": c["type"],
                        "status": c["status"],
                        "reason": c.get("reason"),
                        "message": c.get("message"),
                    }
                    for c in st.get("conditions", [])
                ],
            },
            indent=1,
        )

    def list_pdbs(self, namespace: str) -> str:
        """PodDisruptionBudgets and how many disruptions they currently allow."""
        ns = self._ns(namespace)
        items = self._json(["get", "pdb", "-n", ns]).get("items", [])
        out = [
            {
                "name": it["metadata"]["name"],
                "minAvailable": it.get("spec", {}).get("minAvailable"),
                "maxUnavailable": it.get("spec", {}).get("maxUnavailable"),
                "selector": it.get("spec", {}).get("selector", {}).get("matchLabels", {}),
                "disruptionsAllowed": it.get("status", {}).get("disruptionsAllowed"),
                "currentHealthy": it.get("status", {}).get("currentHealthy"),
                "desiredHealthy": it.get("status", {}).get("desiredHealthy"),
            }
            for it in items
        ]
        return json.dumps(out or "no pod disruption budgets", indent=1)

    def get_statefulset(self, namespace: str, name: str) -> str:
        """StatefulSet replicas, revisions, update strategy and conditions."""
        ns, n = self._ns(namespace), valid_name(name, "statefulset")
        d = self._json(["get", "statefulset", n, "-n", ns])
        sp, st = d.get("spec", {}), d.get("status", {})
        return json.dumps(
            {
                "generation": d.get("metadata", {}).get("generation"),
                "observedGeneration": st.get("observedGeneration"),
                "desired": sp.get("replicas"),
                "ready": st.get("readyReplicas", 0),
                "current": st.get("currentReplicas", 0),
                "updated": st.get("updatedReplicas", 0),
                "currentRevision": st.get("currentRevision"),
                "updateRevision": st.get("updateRevision"),
                "updateStrategy": (sp.get("updateStrategy") or {}).get("type"),
                "podManagementPolicy": sp.get("podManagementPolicy"),
                "volumeClaimTemplates": [
                    v.get("metadata", {}).get("name") for v in sp.get("volumeClaimTemplates", [])
                ],
                "conditions": conditions_of(d),
                "images": [
                    c["image"] for c in sp.get("template", {}).get("spec", {}).get("containers", [])
                ],
            },
            indent=1,
        )

    def get_daemonset(self, namespace: str, name: str) -> str:
        """DaemonSet node coverage: desired, ready, misscheduled, plus its node selector."""
        ns, n = self._ns(namespace), valid_name(name, "daemonset")
        d = self._json(["get", "daemonset", n, "-n", ns])
        sp, st = d.get("spec", {}), d.get("status", {})
        pod = sp.get("template", {}).get("spec", {})
        return json.dumps(
            {
                "generation": d.get("metadata", {}).get("generation"),
                "observedGeneration": st.get("observedGeneration"),
                "desired": st.get("desiredNumberScheduled"),
                "current": st.get("currentNumberScheduled"),
                "ready": st.get("numberReady", 0),
                "available": st.get("numberAvailable", 0),
                "updated": st.get("updatedNumberScheduled", 0),
                "misscheduled": st.get("numberMisscheduled", 0),
                "unavailable": st.get("numberUnavailable", 0),
                "nodeSelector": pod.get("nodeSelector") or {},
                "tolerations": pod.get("tolerations") or [],
                "conditions": conditions_of(d),
                "images": [c["image"] for c in pod.get("containers", [])],
            },
            indent=1,
        )

    def get_cronjob(self, namespace: str, name: str) -> str:
        """CronJob schedule, suspension, last run times and the Jobs currently active."""
        ns, n = self._ns(namespace), valid_name(name, "cronjob")
        d = self._json(["get", "cronjob", n, "-n", ns])
        sp, st = d.get("spec", {}), d.get("status", {})
        return json.dumps(
            {
                "schedule": sp.get("schedule"),
                "timeZone": sp.get("timeZone"),
                "suspend": bool(sp.get("suspend")),
                "concurrencyPolicy": sp.get("concurrencyPolicy"),
                "startingDeadlineSeconds": sp.get("startingDeadlineSeconds"),
                "lastScheduleTime": st.get("lastScheduleTime"),
                "lastSuccessfulTime": st.get("lastSuccessfulTime"),
                "active": [a.get("name") for a in st.get("active", [])],
            },
            indent=1,
        )

    def get_configmap(self, namespace: str, name: str) -> str:
        """Whether a ConfigMap exists and which keys it has. Values are NOT returned: configuration
        often holds credentials, and the question being asked is 'is the key there?'."""
        ns, n = self._ns(namespace), valid_name(name, "configmap")
        d = self._json(["get", "configmap", n, "-n", ns])
        data, binary = d.get("data") or {}, d.get("binaryData") or {}
        return json.dumps(
            {
                "name": n,
                "immutable": bool(d.get("immutable")),
                "keys": {k: len(v) for k, v in sorted(data.items())},
                "binaryKeys": sorted(binary),
                "note": "values are not returned; sizes are in characters",
            },
            indent=1,
        )
