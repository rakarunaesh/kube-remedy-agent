"""Namespace health sweep: what is unhealthy or risky in a namespace right now, with no alert needed.

Read-only. It uses only tools the agent already has, and every check is isolated: if one read fails the
check is listed under `skipped` and the others still run. Only a namespace that cannot be read at all
(forbidden, invalid, cluster down) is an error.
"""

from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from adapters.k8s import K8sReader
from core.sre.common import (
    SEVERITY_ORDER,
    ScanError,
    classify_error,
    jdict,
    jlist,
    parse_events,
    parse_time,
    scan_error,
)

RESTART_WARN = 3
RESTART_HIGH = 10
CERT_WARN_DAYS = 14
CERT_HIGH_DAYS = 3
MAX_POD_DETAILS = 10
MAX_WARNINGS = 8


def finding(
    severity: str, check: str, resource: str, problem: str, detail: str = ""
) -> dict[str, str]:
    return {
        "severity": severity,
        "check": check,
        "resource": resource,
        "problem": problem,
        "detail": detail,
    }


def _pod_reason(reader: K8sReader, ns: str, name: str) -> str:
    """Why a pod is unhealthy, from its container states (best effort)."""
    try:
        for c in jdict(reader.get_pod(ns, name)).get("containers", []):
            waiting = (c.get("state") or {}).get("waiting") or {}
            if waiting.get("reason"):
                return str(waiting["reason"])
            term = (c.get("lastState") or {}).get("terminated") or {}
            if term.get("reason"):
                return f"last exit: {term['reason']}"
    except Exception:  # noqa: BLE001  best effort: a missing reason must not fail the sweep
        return ""
    return ""


def check_pods(reader: K8sReader, ns: str, now: datetime) -> list[dict[str, str]]:
    try:
        pods = jdict(reader.list_pods(ns)).get("pods", [])
    except Exception as e:
        raise scan_error(e) from e
    out: list[dict[str, str]] = []
    detailed = 0
    for p in pods:
        name, phase = p.get("name", "?"), p.get("phase")
        restarts = int(p.get("restarts") or 0)
        ready_a, _, ready_b = str(p.get("ready", "0/0")).partition("/")
        not_ready = ready_a != ready_b and phase != "Succeeded"
        broken = phase in ("Failed", "Unknown", "Pending") or not_ready
        if not (broken or restarts >= RESTART_WARN):
            continue
        reason = ""
        if detailed < MAX_POD_DETAILS:
            detailed += 1
            reason = _pod_reason(reader, ns, name)
        bits = [f"phase {phase}", f"ready {p.get('ready')}", f"{restarts} restarts"]
        sev = "high" if broken or restarts >= RESTART_HIGH else "medium"
        out.append(
            finding(
                sev,
                "pods",
                f"Pod {name}",
                reason or ("not ready" if broken else "restarting"),
                ", ".join(bits),
            )
        )
    return out


def check_events(reader: K8sReader, ns: str, now: datetime) -> list[dict[str, str]]:
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for e in parse_events(reader.namespace_events(ns, 100)):
        if e["type"] == "Warning":
            groups.setdefault((e["reason"], e["object"]), []).append(e)
    ranked = sorted(groups.items(), key=lambda kv: -len(kv[1]))[:MAX_WARNINGS]
    return [
        finding(
            "medium",
            "events",
            obj or "namespace",
            f"{reason} x{len(evs)}",
            evs[-1]["message"][:200],
        )
        for (reason, obj), evs in ranked
    ]


def check_quota(reader: K8sReader, ns: str, now: datetime) -> list[dict[str, str]]:
    out = []
    for q in jlist(reader.get_resourcequota(ns)):
        for res in q.get("at_limit", []):
            hard, used = q.get("hard", {}).get(res), q.get("used", {}).get(res)
            out.append(
                finding(
                    "high",
                    "quota",
                    f"ResourceQuota {q.get('name')}",
                    f"{res} at its limit",
                    f"used {used} of {hard}: new pods or objects will be refused",
                )
            )
    return out


def check_nodes(reader: K8sReader, ns: str, now: datetime) -> list[dict[str, str]]:
    out = []
    for n in jdict(reader.list_nodes()).get("nodes", []):
        name = f"Node {n.get('name')}"
        if n.get("ready") != "True":
            out.append(finding("high", "nodes", name, "not Ready", f"Ready={n.get('ready')}"))
        if n.get("pressure"):
            out.append(finding("medium", "nodes", name, "under pressure", ", ".join(n["pressure"])))
        if n.get("unschedulable"):
            out.append(finding("low", "nodes", name, "cordoned (unschedulable)"))
    return out


def check_workloads(reader: K8sReader, ns: str, now: datetime) -> list[dict[str, str]]:
    out = []
    for w in jdict(reader.list_workloads(ns)).get("workloads", []):
        res = f"{w['kind']} {w['name']}"
        desired, ready = w.get("desired") or 0, w.get("ready") or 0
        if desired and ready < desired:
            out.append(
                finding(
                    "high" if ready == 0 else "medium",
                    "workloads",
                    res,
                    f"{ready}/{desired} replicas ready",
                )
            )
        if w["kind"] != "DaemonSet" and desired == 1:
            out.append(
                finding(
                    "low",
                    "workloads",
                    res,
                    "single replica",
                    "no redundancy: a restart or node drain is an outage",
                )
            )
        no_req = [c["name"] for c in w.get("containers", []) if not c.get("requests")]
        no_mem = [
            c["name"] for c in w.get("containers", []) if "memory" not in (c.get("limits") or {})
        ]
        if no_req:
            out.append(
                finding(
                    "medium",
                    "resources",
                    res,
                    "no resource requests",
                    f"containers {', '.join(no_req)}: the scheduler cannot place them well and QoS is BestEffort",
                )
            )
        if no_mem:
            out.append(
                finding(
                    "low",
                    "resources",
                    res,
                    "no memory limit",
                    f"containers {', '.join(no_mem)}: one leak can starve the node",
                )
            )
    return out


def check_pdbs(reader: K8sReader, ns: str, now: datetime) -> list[dict[str, str]]:
    return [
        finding(
            "medium",
            "pdbs",
            f"PodDisruptionBudget {p.get('name')}",
            "allows 0 disruptions",
            f"healthy {p.get('currentHealthy')}/{p.get('desiredHealthy')}: a node drain will block",
        )
        for p in jlist(reader.list_pdbs(ns))
        if p.get("disruptionsAllowed") == 0 and (p.get("currentHealthy") or 0) > 0
    ]


def check_certs(reader: K8sReader, ns: str, now: datetime) -> list[dict[str, str]]:
    out = []
    for c in jdict(reader.list_custom_resources("certificates.cert-manager.io", ns)).get(
        "items", []
    ):
        name = f"Certificate {c.get('name')}"
        ready = next((x for x in c.get("conditions", []) if x.get("type") == "Ready"), None)
        if ready and ready.get("status") != "True":
            out.append(
                finding("high", "certs", name, "not Ready", (ready.get("message") or "")[:200])
            )
        expires = parse_time(c.get("notAfter"))
        if expires:
            days = (expires - now).total_seconds() / 86400
            if days < CERT_WARN_DAYS:
                sev = "high" if days < CERT_HIGH_DAYS else "medium"
                when = "EXPIRED" if days < 0 else f"expires in {days:.0f} days"
                out.append(finding(sev, "certs", name, when, f"notAfter {c.get('notAfter')}"))
    return out


CHECKS: list[tuple[str, Callable[[K8sReader, str, datetime], list[dict[str, str]]]]] = [
    ("pods", check_pods),
    ("events", check_events),
    ("quota", check_quota),
    ("nodes", check_nodes),
    ("workloads", check_workloads),
    ("pdbs", check_pdbs),
    ("certs", check_certs),
]


def scan(reader: K8sReader, namespace: str, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    findings: list[dict[str, str]] = []
    checked: list[str] = []
    skipped: list[dict[str, str]] = []
    for name, fn in CHECKS:
        try:
            findings += fn(reader, namespace, now)
            checked.append(name)
        except ScanError:
            raise  # the namespace itself is unreadable: nothing else is worth reporting
        except Exception as e:  # noqa: BLE001
            reason = classify_error(e)
            skipped.append(
                {
                    "check": name,
                    "reason": "cert-manager is not installed"
                    if reason == "not_installed"
                    else f"{reason}: {str(e)[:120]}",
                }
            )
    findings.sort(
        key=lambda f: (SEVERITY_ORDER[f["severity"]], f["check"])
    )  # stable: keeps ranking inside a group
    counts = Counter(f["severity"] for f in findings)
    return {
        "namespace": namespace,
        "checked": checked,
        "skipped": skipped,
        "counts": {s: counts.get(s, 0) for s in SEVERITY_ORDER},
        "healthy": counts.get("high", 0) == 0 and counts.get("medium", 0) == 0,
        "findings": findings,
    }
