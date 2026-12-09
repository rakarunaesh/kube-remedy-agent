"""Collect evidence for an incident: run the playbook's collectors in parallel, never crash.

Each source result is redacted, stored raw (for replay), capped, and turned into an evidence item.
A failing source becomes an evidence item that says so (the agent must cope with missing data).
"""

import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

from adapters.k8s import K8sReader
from core import progress
from core.evidence import DEFAULT_CAPS, build_evidence
from core.evidence_store import EvidenceStore, RawEvidence
from core.forensics import analyze_logs, format_findings
from core.triage import GENERIC, Playbook


@dataclass(frozen=True)
class Target:
    namespace: str = ""
    pod: str = ""
    deployment: str = ""
    service: str = ""
    pvc: str = ""
    hpa: str = ""
    job: str = ""
    node: str = ""
    statefulset: str = ""
    daemonset: str = ""
    cronjob: str = ""
    ingress: str = ""


def _log_signals(k: K8sReader, t: Target) -> str:
    """Signature scan of the crashed container's logs (previous first, then current)."""
    text = ""
    for previous in (True, False):
        try:
            text = k.pod_logs(t.namespace, t.pod, previous=previous)
        except Exception:  # noqa: BLE001  no previous container is normal
            text = ""
        if text.strip():
            break
    scanned, findings = analyze_logs(text)
    return format_findings(scanned, findings)


# collector name -> (evidence kind, function(k8s, target) -> text)
COLLECTORS: dict[str, tuple[str, Callable[[K8sReader, Target], str]]] = {
    "owner": ("text", lambda k, t: k.owner_of(t.namespace, t.pod)),
    "pod": ("pod", lambda k, t: k.get_pod(t.namespace, t.pod)),
    "describe": ("describe", lambda k, t: k.describe_pod(t.namespace, t.pod)),
    "events": ("events", lambda k, t: k.pod_events(t.namespace, t.pod)),
    "previous_logs": ("logs", lambda k, t: k.pod_logs(t.namespace, t.pod, previous=True)),
    "log_signals": ("signals", lambda k, t: _log_signals(k, t)),
    "top": ("top", lambda k, t: k.top_pod(t.namespace, t.pod)),
    "deployment": ("describe", lambda k, t: k.get_deployment(t.namespace, t.deployment)),
    "replicasets": ("describe", lambda k, t: k.list_replicasets(t.namespace, t.deployment)),
    "service": ("pod", lambda k, t: k.get_service(t.namespace, t.service)),
    "endpoints": ("text", lambda k, t: k.list_endpointslices(t.namespace, t.service)),
    "networkpolicies": ("text", lambda k, t: k.list_networkpolicies(t.namespace)),
    "pvc": ("describe", lambda k, t: k.get_pvc(t.namespace, t.pvc)),
    "pods": ("text", lambda k, t: k.list_pods(t.namespace)),
    "namespace_events": ("events", lambda k, t: k.namespace_events(t.namespace)),
    "hpa": ("describe", lambda k, t: k.get_hpa(t.namespace, t.hpa)),
    "job": ("describe", lambda k, t: k.get_job(t.namespace, t.job)),
    "pdbs": ("text", lambda k, t: k.list_pdbs(t.namespace)),
    "quota": ("describe", lambda k, t: k.get_resourcequota(t.namespace)),
    "statefulset": ("describe", lambda k, t: k.get_statefulset(t.namespace, t.statefulset)),
    "daemonset": ("describe", lambda k, t: k.get_daemonset(t.namespace, t.daemonset)),
    "cronjob": ("describe", lambda k, t: k.get_cronjob(t.namespace, t.cronjob)),
    "ingress": ("describe", lambda k, t: k.get_ingress(t.namespace, t.ingress)),
    "workloads": ("text", lambda k, t: k.list_workloads(t.namespace)),
    "node": ("describe", lambda k, t: k.get_node_conditions(t.node)),
    "nodes": ("text", lambda k, t: k.list_nodes()),
    "volumeattachments": ("text", lambda k, t: k.list_volumeattachments(t.node)),
    "webhooks": ("text", lambda k, t: k.list_webhook_configurations()),
}
# collector -> the alert-derived target field it needs (besides namespace)
REQUIRES = {
    "owner": "pod",
    "pod": "pod",
    "describe": "pod",
    "events": "pod",
    "previous_logs": "pod",
    "log_signals": "pod",
    "top": "pod",
    "deployment": "deployment",
    "replicasets": "deployment",
    "service": "service",
    "endpoints": "service",
    "networkpolicies": "namespace",
    "pvc": "pvc",
    "pods": "namespace",
    "namespace_events": "namespace",
    "hpa": "hpa",
    "job": "job",
    "pdbs": "namespace",
    "quota": "namespace",
    "statefulset": "statefulset",
    "daemonset": "daemonset",
    "cronjob": "cronjob",
    "ingress": "ingress",
    "workloads": "namespace",
    "node": "node",
    "nodes": "cluster",
    "volumeattachments": "cluster",
    "webhooks": "cluster",
}
CLUSTER_SCOPED = {"node", "nodes", "volumeattachments", "webhooks"}  # no namespace needed


def target_from_state(state: dict[str, Any]) -> Target:
    labels = state.get("alert", {}).get("labels", {})
    return Target(
        namespace=labels.get("namespace", ""),
        pod=labels.get("pod", ""),
        deployment=labels.get("deployment", ""),
        service=labels.get("service", ""),
        pvc=labels.get("persistentvolumeclaim") or labels.get("pvc", ""),
        hpa=labels.get("horizontalpodautoscaler") or labels.get("hpa", ""),
        job=labels.get("job_name") or labels.get("job", ""),
        node=labels.get("node", ""),
        statefulset=labels.get("statefulset", ""),
        daemonset=labels.get("daemonset", ""),
        cronjob=labels.get("cronjob", ""),
        ingress=labels.get("ingress", ""),
    )


def run_source(
    k8s: K8sReader, target: Target, name: str, incident_id: str | None = None
) -> tuple[str, str, str, bool]:
    t0 = time.perf_counter()
    res = _run_source(k8s, target, name)
    progress.emit(
        incident_id,
        "tool",
        tool=progress.TOOL.get(name, name),
        source=name,
        ok=not res[3],
        seconds=round(time.perf_counter() - t0, 2),
        target=target.pod or target.service or target.deployment or target.namespace,
    )
    return res


def _run_source(k8s: K8sReader, target: Target, name: str) -> tuple[str, str, str, bool]:
    kind, fn = COLLECTORS[name]
    needs = REQUIRES[name]
    lacks_namespace = name not in CLUSTER_SCOPED and not target.namespace
    lacks_field = needs != "cluster" and not getattr(target, needs)
    if lacks_namespace or lacks_field:
        return name, kind, f"alert has no {needs}/namespace label; cannot run {name}", True
    try:
        return name, kind, fn(k8s, target), False
    except Exception as e:  # noqa: BLE001  a broken source must not kill the incident
        return name, kind, f"collector '{name}' failed: {type(e).__name__}: {e}", True


def _to_evidence(
    results: list[tuple[str, str, str, bool]], start: int, caps: dict[str, tuple[int, str]] | None
) -> tuple[list[dict], list[RawEvidence]]:
    evidence: list[dict] = []
    raw: list[RawEvidence] = []
    for i, (name, kind, text, failed) in enumerate(results, start=start):
        ev, clean = build_evidence(f"ev-{i}", name, kind, text, caps or DEFAULT_CAPS, failed)
        evidence.append(ev)
        raw.append(RawEvidence(ev["id"], name, kind, clean, failed))
    return evidence, raw


def make_collect(
    k8s: K8sReader,
    playbooks: dict[str, Playbook],
    store: EvidenceStore | None = None,
    caps: dict[str, tuple[int, str]] | None = None,
    max_workers: int = 5,
) -> Callable[[dict[str, Any]], list[dict]]:
    def collect(state: dict[str, Any]) -> list[dict]:
        target = target_from_state(state)
        pb = playbooks.get(state.get("playbook") or GENERIC) or playbooks[GENERIC]
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            results = list(
                pool.map(lambda n: run_source(k8s, target, n, state.get("incident_id")), pb.collect)
            )
        pasted = state.get("alert", {}).get("pasted_logs")
        if (
            isinstance(pasted, str) and pasted.strip()
        ):  # logs a person pasted: usable with no cluster
            scanned, findings = analyze_logs(pasted)
            results += [
                ("pasted_logs", "logs", pasted, False),
                ("pasted_log_signals", "signals", format_findings(scanned, findings), False),
            ]
        evidence, raw = _to_evidence(results, 1, caps)  # playbook order -> stable ids
        if store is not None and state.get("incident_id"):
            store.save(state["incident_id"], state.get("attempts", 0), raw)
        return evidence

    return collect


def make_collect_more(
    k8s: K8sReader,
    store: EvidenceStore | None = None,
    caps: dict[str, tuple[int, str]] | None = None,
) -> Callable[[dict[str, Any], list[str]], list[dict]]:
    """Follow-up collection for the diagnostic loop: only known collectors, new evidence ids."""

    def more(state: dict[str, Any], sources: list[str]) -> list[dict]:
        have = {e["source"] for e in state.get("evidence", [])}
        names = [n for n in dict.fromkeys(sources) if n in COLLECTORS and n not in have]
        if not names:
            return []
        target = target_from_state(state)
        results = [run_source(k8s, target, n, state.get("incident_id")) for n in names]
        start = len(state.get("evidence", [])) + 1
        evidence, raw = _to_evidence(results, start, caps)
        if store is not None and state.get("incident_id"):
            store.append(state["incident_id"], state.get("attempts", 0), raw)
        return evidence

    return more
