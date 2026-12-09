"""Keyword baseline: the floor an LLM has to beat. No LLM, no tokens.

Also lets the runner and scoring be built and tested before any model is involved.
"""

import re
from typing import Any

from core.claims import check_claims
from core.commands import MANUAL, NO_ACTION
from core.graph.deps import Deps

RULES: list[tuple[str, list[str]]] = [
    ("oom_killed", ["oomkilled", "exit code 137"]),
    ("missing_env_var", ["environment variable", "keyerror", "not set"]),
    ("image_pull", ["errimagepull", "imagepullbackoff", "manifest unknown"]),
    ("unschedulable", ["insufficient", "unschedulable"]),
    ("probe_failure", ["probe failed", "readiness probe", "liveness probe"]),
    ("admission_denied", ["admission webhook"]),
    ("missing_config_volume", ["failedmount"]),
    ("pvc_provisioning_failed", ["provisioningfailed"]),
    ("service_selector_mismatch", ['"ready_endpoints": 0']),
    ("service_port_mismatch", ["connection refused"]),
    ("no_fault", ["no events"]),
    ("missing_secret_or_key", ["couldn't find key", "createcontainerconfigerror"]),
    ("volume_attach_conflict", ["multi-attach"]),
    ("node_not_ready", ["kubelet stopped posting"]),
    ("node_resource_pressure", ["low on resource", "systemoom", "diskpressure"]),
    ("quota_exceeded", ["exceeded quota"]),
    ("hpa_misconfigured", ["failedgetresourcemetric", "missing request for cpu"]),
    ("dns_failure", ["no such host", "server misbehaving", "plugin/loop"]),
    ("network_policy_blocking", ["policytypes"]),
    ("rbac_forbidden", ["is forbidden: user", "cannot list resource", "cannot get resource"]),
    ("init_container_failure", ["init:crashloopbackoff", "init container"]),
    ("image_arch_mismatch", ["exec format error"]),
    ("rollout_stuck", ["progressdeadlineexceeded", "has timed out progressing"]),
    ("job_failed", ["backofflimitexceeded", "job has reached the specified backoff limit"]),
    ("cronjob_not_running", ['"suspend": true', "suspend: true", "missed start window"]),
    ("statefulset_stuck", ["waiting for pod", "ordinal"]),
    ("daemonset_incomplete", ["numbermisscheduled", "desirednumberscheduled"]),
    ("pdb_blocking", ["disruptionsallowed: 0", "cannot evict pod"]),
    ("cpu_throttling", ["throttled", "cpu throttling"]),
]
NEEDS_HUMAN_CHANGE = {
    "oom_killed"
}  # a person must change the limit; the baseline cannot pick a number


def deployment_from_pod(pod: str) -> str:
    """Strip up to two trailing hash-looking segments (replicaset hash, pod suffix)."""
    parts = pod.split("-")
    for _ in range(2):
        if (
            len(parts) > 1
            and re.fullmatch(r"[a-z0-9]{4,10}", parts[-1])
            and re.search(r"\d", parts[-1])
        ):
            parts.pop()
    return "-".join(parts)


def classify(evidence: list[dict[str, Any]]) -> list[dict[str, Any]]:
    hits: dict[str, list[str]] = {}
    for ev in evidence:
        text = ev["summary"].lower()
        for category, words in RULES:
            if any(w in text for w in words):
                hits.setdefault(category, []).append(ev["id"])
    ranked = sorted(hits.items(), key=lambda kv: -len(kv[1]))
    if not ranked:
        first = evidence[0]["id"] if evidence else "none"
        return [
            {"cause": "unknown", "category": "unknown", "confidence": 0.2, "evidence_refs": [first]}
        ]
    return [
        {
            "cause": cat.replace("_", " "),
            "category": cat,
            "confidence": min(0.9, 0.6 + 0.1 * len(refs)),
            "evidence_refs": refs,
        }
        for cat, refs in ranked
    ]


def baseline_deps(evidence: list[dict[str, Any]]) -> Deps:
    def propose(state: dict[str, Any], feedback: list[str]) -> dict:
        top = state["causes"][0]
        if top["category"] in NEEDS_HUMAN_CHANGE:
            action = {"id": MANUAL, "params": {}, "risk": "low", "rollback": "n/a"}
        else:
            action = {"id": NO_ACTION, "params": {}, "risk": "none", "rollback": "n/a"}
        return {"action": action, "citations": list(top["evidence_refs"])}

    return Deps(
        triage=lambda s: None,
        collect=lambda s: evidence,
        reason=lambda s: classify(s["evidence"]),
        retrieve=lambda s: [],
        propose=propose,
        verify_claims=check_claims,
        notify=lambda event, s: None,
    )
