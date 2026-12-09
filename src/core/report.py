"""Facts for the top of an incident report, all decided by code. The model never writes severity or impact."""

from typing import Any

SEVERITY: dict[str, str] = {
    "node_not_ready": "CRITICAL",
    "node_resource_pressure": "HIGH",
    "oom_killed": "HIGH",
    "crashloop_app_error": "HIGH",
    "dependency_down": "HIGH",
    "image_pull": "HIGH",
    "rollout_stuck": "HIGH",
    "statefulset_stuck": "HIGH",
    "service_selector_mismatch": "HIGH",
    "service_port_mismatch": "HIGH",
    "unschedulable": "MEDIUM",
    "quota_exceeded": "MEDIUM",
    "daemonset_incomplete": "MEDIUM",
    "cpu_throttling": "MEDIUM",
    "pdb_blocking": "LOW",
    "cronjob_not_running": "MEDIUM",
    "job_failed": "MEDIUM",
    "no_fault": "INFO",
}
IMPACT: dict[str, str] = {
    "oom_killed": "The container is killed and restarted; requests to it fail or stall until it is back.",
    "crashloop_app_error": "The workload keeps restarting and serves little or no traffic.",
    "image_pull": "New pods never start; the workload runs below its desired replica count.",
    "service_selector_mismatch": "The Service has no endpoints, so traffic to it fails.",
    "service_port_mismatch": "The Service forwards to a port nothing listens on, so connections are refused.",
    "dependency_down": "The workload fails whenever it needs the dependency.",
    "probe_failure": "Pods are not Ready and are removed from the Service, or restarted by the kubelet.",
    "unschedulable": "Pods stay Pending; capacity is not added.",
    "node_not_ready": "Every workload on the node is unavailable or being rescheduled.",
    "node_resource_pressure": "Pods on the node may be evicted.",
    "quota_exceeded": "New pods are refused until quota is freed or raised.",
    "rollout_stuck": "The new version is not serving; the old one may still carry traffic.",
    "cpu_throttling": "The workload is slow (latency) but not failing.",
    "no_fault": "No impact found: the workload looks healthy now.",
}
DEFAULT_IMPACT = "Not determined from the evidence."


def summary(state: dict[str, Any]) -> dict[str, Any]:
    causes = state.get("causes") or []
    top = causes[0] if causes else {}
    cat = top.get("category")
    labels = state.get("alert", {}).get("labels", {})
    sig = next(
        (
            part.strip("[]")
            for e in state.get("evidence", [])
            for part in str(e.get("summary", "")).split()
            if part.startswith("[") and part.endswith("]") and part[1:-1].isupper() and "_" in part
        ),
        None,
    )
    return {
        "severity": SEVERITY.get(
            cat or "", "MEDIUM" if cat not in (None, "unknown") else "UNKNOWN"
        ),
        "confidence_pct": round(100 * float(top.get("confidence", 0))) if top else 0,
        "impact": IMPACT.get(cat or "", DEFAULT_IMPACT),
        "signature": sig,
        "alert_severity": labels.get("severity"),
    }
