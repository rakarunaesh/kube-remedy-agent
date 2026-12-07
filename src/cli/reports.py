"""Plain-text rendering of the read-only SRE reports (scan, changes, stats, handoff)."""

from typing import Any

MARK = {"high": "HIGH  ", "medium": "MEDIUM", "low": "low   "}


def render_scan(rep: dict[str, Any]) -> str:
    c = rep["counts"]
    lines = [
        f"Health sweep of namespace {rep['namespace']}",
        f"  {c['high']} high, {c['medium']} medium, {c['low']} low"
        + ("   -> healthy" if rep["healthy"] else "   -> needs attention"),
    ]
    for f in rep["findings"]:
        lines.append(f"  [{MARK[f['severity']]}] {f['resource']}: {f['problem']}")
        if f["detail"]:
            lines.append(f"           {f['detail']}")
    if rep["skipped"]:
        lines.append("  Not checked:")
        lines += [f"    {s['check']}: {s['reason']}" for s in rep["skipped"]]
    lines.append(f"  Checks run: {', '.join(rep['checked'])}")
    return "\n".join(lines)


def render_changes(rep: dict[str, Any]) -> str:
    lines = [f"Changes in {rep['namespace']} over the last {rep['hours']}h (newest first)"]
    if not rep["changes"]:
        lines.append("  nothing recorded")
    for c in rep["changes"]:
        lines.append(f"  {c['time'][:19]}  {c['kind']:<12} {c['resource']}: {c['summary']}")
    lines += [f"  Not checked: {s['check']}: {s['reason']}" for s in rep["skipped"]]
    lines.append("  Limits: " + "; ".join(rep["limits"]))
    return "\n".join(lines)


def render_stats(s: dict[str, Any]) -> str:
    t = s["time_to_resolve_minutes"]
    ttr = (
        f"median {t['median']} min, p90 {t['p90']} min over {t['n']} resolved"
        if t["n"]
        else "no resolved incidents"
    )
    lines = [
        f"Incidents over the last {s['days']} days: {s['total']}",
        "  by status: " + (", ".join(f"{k} {v}" for k, v in s["by_status"].items()) or "none"),
        f"  time to resolve: {ttr}",
        f"  needed a human: {s['needed_a_human']} ({s['needed_a_human_pct']}%)",
        f"  model cost: ${s['cost_usd']}",
    ]
    if s["by_alert"]:
        lines.append("  top alerts: " + ", ".join(f"{k} x{v}" for k, v in s["by_alert"].items()))
    if s["recurring"]:
        lines.append("  recurring (same alert, same place):")
        lines += [
            f"    {r['alert']} on {r['where']} x{r['count']} (last {r['last_seen'][:16]})"
            for r in s["recurring"]
        ]
    if s["never_fixed_alerts"]:
        lines.append("  fired 3+ times and never ended in a verified fix (tune, route or remove?):")
        lines += [f"    {r['alert']} x{r['count']}" for r in s["never_fixed_alerts"]]
    return "\n".join(lines)


def render_handoff(h: dict[str, Any]) -> str:
    lines = [f"On-call handoff (resolved window: last {h['window_hours']}h)"]
    if not h["open"]:
        lines.append("  No unfinished incidents.")
    for i in h["open"]:
        lines.append(
            f"\n  {i['id']}  {i['status']}  {i['alert']} on {i['where']}  (open {i['age_minutes']} min)"
        )
        for t in i["tried"]:
            lines.append(f"    tried: {t}")
        if i["waiting_for"]:
            lines.append(f"    waiting for: {i['waiting_for']}")
        lines.append(f"    next: {i['next_step']}")
    done = h["resolved_in_window"]
    lines.append(f"\n  Resolved in the window: {len(done)}")
    lines += [f"    {r['id']}  {r['alert']} on {r['where']}" for r in done]
    return "\n".join(lines)
