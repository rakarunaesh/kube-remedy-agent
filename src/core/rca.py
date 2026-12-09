"""The structured RCA the agent returns. Built from graph state by code, so it can be checked.

Confidence is a category derived from checkable signals (independent sources, conflicts, collector
errors). The model's own 0-1 number is not used: it is not a calibrated probability.
"""

from typing import Any, Literal

from pydantic import BaseModel, Field

from core.commands import NO_ACTION

MIN_MODEL_CONFIDENCE = 0.4  # below this the answer is treated as a guess and the RCA abstains
ABSTAIN_CATEGORIES = {"unknown"}

VERIFY: dict[str, list[str]] = {
    "oom_killed": ["Restart count stops increasing", "Memory usage stays below the limit"],
    "missing_env_var": ["Container starts and stays Running", "Previous-log KeyError is gone"],
    "config_error": ["Pod becomes Ready after the config is corrected"],
    "image_pull": ["Pod pulls the image and reaches Running", "No ErrImagePull events"],
    "crashloop_app_error": ["Exit code is no longer non-zero", "Restart count stops increasing"],
    "probe_failure": ["Readiness probe succeeds; pod becomes Ready"],
    "unschedulable": ["Pod is scheduled to a node", "No FailedScheduling events"],
    "dependency_down": ["Dependency is reachable from the pod"],
    "service_selector_mismatch": ["EndpointSlice lists ready endpoints", "Service answers HTTP"],
    "service_port_mismatch": [
        "Service targetPort equals the container port",
        "Service answers HTTP",
    ],
    "pvc_provisioning_failed": ["PVC becomes Bound", "No ProvisioningFailed events"],
    "missing_config_volume": ["FailedMount events stop", "Pod leaves ContainerCreating"],
    "missing_secret_or_key": ["Pod leaves CreateContainerConfigError", "Secret and key exist"],
    "volume_attach_conflict": ["Volume attaches to the new pod", "No Multi-Attach error events"],
    "node_not_ready": ["Node reports Ready", "Pods on the node are Running again"],
    "node_resource_pressure": ["Node pressure condition clears", "Evictions stop"],
    "quota_exceeded": ["ReplicaSet creates pods", "Quota usage is below its hard limit"],
    "hpa_misconfigured": ["HPA shows current metrics, not unknown", "ScalingActive is True"],
    "dns_failure": ["Lookups from a pod succeed", "CoreDNS pods are Running"],
    "network_policy_blocking": [
        "Connection from the client pod succeeds",
        "Policy allows the flow",
    ],
    "rbac_forbidden": ["Request no longer returns Forbidden", "Role grants only the needed verb"],
    "init_container_failure": ["Init containers complete", "Pod reaches Running"],
    "image_arch_mismatch": ["Image runs on the node architecture", "No exec format error"],
    "rollout_stuck": ["Rollout completes (new ReplicaSet fully available)", "Progressing is True"],
    "job_failed": ["Job completes", "No new failed pods"],
    "cronjob_not_running": ["lastScheduleTime advances", "A new Job is created on schedule"],
    "statefulset_stuck": ["readyReplicas equals replicas", "The first failing pod becomes Ready"],
    "daemonset_incomplete": ["numberReady equals desiredNumberScheduled"],
    "pdb_blocking": ["disruptionsAllowed is above 0", "The drain or rollout proceeds"],
    "cpu_throttling": ["Throttling falls", "Latency returns to normal"],
    "admission_denied": ["ReplicaSet creates pods", "No FailedCreate admission message"],
}


class RcaReport(BaseModel):
    status: Literal["diagnosed", "inconclusive", "no_fault"]
    root_cause_code: str
    summary: str
    evidence_ids: list[str] = Field(default_factory=list)
    affected_resources: list[str] = Field(default_factory=list)
    confidence: Literal["low", "medium", "high"]
    recommended_action: str = NO_ACTION
    risk: str = "none"
    verification_steps: list[str] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)  # why it abstained / what was missing


def _resources(state: dict[str, Any]) -> list[str]:
    labels = state.get("alert", {}).get("labels", {})
    ns = labels.get("namespace")
    out = []
    for kind in ("pod", "deployment", "service", "persistentvolumeclaim"):
        if labels.get(kind) and ns:
            out.append(f"{kind}/{ns}/{labels[kind]}")
    return out


def build_rca(state: dict[str, Any]) -> RcaReport:
    evidence = {e["id"]: e for e in state.get("evidence") or []}
    causes = state.get("causes") or []
    proposal = state.get("proposal") or {}
    action = proposal.get("action") or {}
    resources = _resources(state)

    def abstain(why: str, code: str = "unknown") -> RcaReport:
        return RcaReport(
            status="inconclusive",
            root_cause_code=code,
            summary="Not enough evidence to name a root cause.",
            affected_resources=resources,
            confidence="low",
            gaps=[why]
            + [f"{e['id']} ({e['source']}) failed" for e in evidence.values() if e.get("error")],
        )

    if not causes:
        return abstain("no ranked causes")
    top = causes[0]
    cat = top.get("category", "unknown")
    refs = list(top.get("evidence_refs", []))

    if cat == "no_fault":
        return RcaReport(
            status="no_fault",
            root_cause_code="no_fault",
            summary=top.get("cause") or "Evidence shows the workload is healthy; no action needed.",
            evidence_ids=refs,
            affected_resources=resources,
            confidence="medium",
            verification_steps=["Alert resolves on its own", "Re-check pod readiness"],
        )
    if cat in ABSTAIN_CATEGORIES:
        return abstain("model could not tie the symptoms to a known cause", cat)
    unknown_refs = [r for r in refs if r not in evidence]
    if unknown_refs:
        return abstain(f"cites evidence that does not exist: {unknown_refs}", cat)
    if state.get("unsupported_claims"):
        return abstain(
            "the cause states facts no cited evidence contains: "
            + "; ".join(state["unsupported_claims"][:3]),
            cat,
        )
    if float(top.get("confidence", 0)) < MIN_MODEL_CONFIDENCE:
        return abstain("model confidence below threshold", cat)
    good = [r for r in refs if not evidence[r].get("error")]
    if not good:
        return abstain("every cited source failed", cat)

    sources = {evidence[r]["source"] for r in good}
    conflicts = top.get("conflicts") or []
    failed = [r for r in refs if evidence[r].get("error")]
    if len(sources) >= 2 and not conflicts and not failed:
        confidence: Literal["low", "medium", "high"] = "high"
    elif conflicts or failed:
        confidence = "low"
    else:
        confidence = "medium"

    return RcaReport(
        status="diagnosed",
        root_cause_code=cat,
        summary=top.get("cause", ""),
        evidence_ids=good,
        affected_resources=resources,
        confidence=confidence,
        recommended_action=action.get("id", NO_ACTION),
        risk=action.get("risk", "none"),
        verification_steps=VERIFY.get(cat, ["Alert resolves and the workload stays healthy"]),
        gaps=[f"{r} unreliable" for r in conflicts] + [f"{r} failed" for r in failed],
    )
