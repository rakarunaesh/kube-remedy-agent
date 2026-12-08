"""What changed recently in a namespace: rollouts, new workloads, scaling, and warnings, newest first.

Answers "what changed before it broke". Read-only. Visibility is limited to what the cluster records:
Deployment rollouts show as new ReplicaSet revisions, so StatefulSet and DaemonSet *updates* are not seen
(only their creation), and ConfigMap or Secret edits are not seen at all.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

from adapters.k8s import K8sReader
from core.sre.common import jdict, jlist, parse_events, parse_time, scan_error

CHANGE_REASONS = {
    "ScalingReplicaSet",
    "SuccessfulRescale",
}  # Normal events that mean "something changed"
LIMITS = [
    "StatefulSet and DaemonSet updates are not visible, only their creation",
    "ConfigMap, Secret and other object edits are not visible",
    "events are kept by the cluster for about an hour, so older scaling is missing",
]


def _rollouts(reader: K8sReader, ns: str, dep: str, since: datetime) -> list[dict[str, Any]]:
    sets = []
    for rs in jlist(reader.list_replicasets(ns, dep)):
        try:
            rev = int(rs.get("revision") or 0)
        except (TypeError, ValueError):
            rev = 0
        sets.append({**rs, "rev": rev, "time": parse_time(rs.get("created"))})
    sets.sort(key=lambda r: r["rev"])
    out = []
    for i, rs in enumerate(sets):
        if rs["time"] is None or rs["time"] < since:
            continue
        prev = sets[i - 1] if i else None
        images = rs.get("images") or []
        if prev is None:
            summary = f"Deployment created (revision {rs['rev']}, {', '.join(images)})"
        elif (prev.get("images") or []) != images:
            summary = (
                f"rollout to revision {rs['rev']}: image {', '.join(prev.get('images') or [])}"
                f" -> {', '.join(images)}"
            )
        else:
            summary = (
                f"new revision {rs['rev']} with the same image (pod template or config changed)"
            )
        out.append(
            {
                "time": rs["time"],
                "kind": "rollout",
                "resource": f"Deployment {dep}",
                "summary": summary,
            }
        )
    return out


def recent_changes(
    reader: K8sReader, namespace: str, hours: int = 24, now: datetime | None = None
) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    since = now - timedelta(hours=hours)
    changes: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    try:
        workloads = jdict(reader.list_workloads(namespace)).get("workloads", [])
    except Exception as e:
        raise scan_error(e) from e
    for w in workloads:
        if w["kind"] == "Deployment":
            try:
                changes += _rollouts(reader, namespace, w["name"], since)
            except Exception as e:  # noqa: BLE001
                skipped.append({"check": f"Deployment {w['name']}", "reason": str(e)[:120]})
        else:
            created = parse_time(w.get("created"))
            if created and created >= since:
                changes.append(
                    {
                        "time": created,
                        "kind": "new_workload",
                        "resource": f"{w['kind']} {w['name']}",
                        "summary": f"{w['kind']} created",
                    }
                )
    try:
        events = parse_events(reader.namespace_events(namespace, 200))
    except Exception as e:  # noqa: BLE001
        events = []
        skipped.append({"check": "events", "reason": str(e)[:120]})
    for ev in events:
        if not ev["time"] or ev["time"] < since:
            continue
        if ev["type"] == "Warning":
            changes.append(
                {
                    "time": ev["time"],
                    "kind": "warning",
                    "resource": ev["object"],
                    "summary": f"{ev['reason']}: {ev['message'][:160]}",
                }
            )
        elif ev["reason"] in CHANGE_REASONS:
            changes.append(
                {
                    "time": ev["time"],
                    "kind": "scale",
                    "resource": ev["object"],
                    "summary": ev["message"][:160],
                }
            )
    changes.sort(key=lambda c: c["time"], reverse=True)
    for c in changes:
        c["time"] = c["time"].isoformat()
    return {
        "namespace": namespace,
        "hours": hours,
        "changes": changes,
        "skipped": skipped,
        "limits": LIMITS,
    }
