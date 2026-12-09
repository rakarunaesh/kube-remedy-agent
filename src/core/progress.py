"""Live progress of a running investigation: which step and which read tool is running now.

Kept in memory and only for the person watching (`kubeops investigate`). The permanent record is the audit log.
"""

import threading
import time
from typing import Any

MAX_INCIDENTS = 50
_LOCK = threading.Lock()
_LOG: dict[str, list[dict[str, Any]]] = {}

# collector name -> the read tool behind it (what the gateway sees)
TOOL = {
    "owner": "owner_of",
    "pod": "get_pod",
    "describe": "describe_pod",
    "events": "pod_events",
    "previous_logs": "pod_logs",
    "log_signals": "pod_logs",
    "top": "top_pod",
    "deployment": "get_deployment",
    "replicasets": "list_replicasets",
    "service": "get_service",
    "endpoints": "list_endpointslices",
    "networkpolicies": "list_networkpolicies",
    "pvc": "get_pvc",
    "pods": "list_pods",
    "namespace_events": "namespace_events",
    "hpa": "get_hpa",
    "job": "get_job",
    "pdbs": "list_pdbs",
    "quota": "get_resourcequota",
    "statefulset": "get_statefulset",
    "daemonset": "get_daemonset",
    "cronjob": "get_cronjob",
    "ingress": "get_ingress",
    "workloads": "list_workloads",
    "node": "get_node_conditions",
    "nodes": "list_nodes",
    "volumeattachments": "list_volumeattachments",
    "webhooks": "list_webhook_configurations",
}


def emit(incident_id: str | None, kind: str, **detail: Any) -> None:
    if not incident_id:
        return
    with _LOCK:
        log = _LOG.setdefault(incident_id, [])
        log.append({"n": len(log), "ts": time.time(), "kind": kind, **detail})
        while len(_LOG) > MAX_INCIDENTS:
            _LOG.pop(next(iter(_LOG)))


def since(incident_id: str, after: int = 0) -> list[dict[str, Any]]:
    with _LOCK:
        return list(_LOG.get(incident_id, [])[after:])
