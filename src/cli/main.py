"""`kubeops`: a thin command-line client for the KubeOps Agent API.

It only reads and reports. The agent changes nothing; a recommended fix is text for you to run.

Run:  PYTHONPATH=src uv run python -m cli <command> ...
Env:  KUBEOPS_URL (default http://localhost:8000), KUBEOPS_API_KEY (default: $API_KEY)
"""

import argparse
import json
import os
import sys
import textwrap
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from cli.reports import render_changes, render_handoff, render_scan, render_stats

TERMINAL = {"resolved", "escalated", "failed", "rca_only"}
SETTLED = TERMINAL


class Transport(Protocol):
    def __call__(
        self, method: str, path: str, body: dict[str, Any] | None = None
    ) -> tuple[int, Any]: ...


def http_transport(base_url: str, api_key: str) -> Transport:
    def call(method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, Any]:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(
            base_url.rstrip("/") + path,
            data=data,
            method=method,
            headers={
                "X-API-Key": api_key,
                "Content-Type": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status, json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read() or b"null")
            except ValueError:
                return e.code, {"detail": e.reason}
        except urllib.error.URLError as e:
            return 0, {
                "detail": (
                    f"cannot reach the agent at {base_url} ({e.reason}). "
                    "Is the port-forward running? "
                    "kubectl -n kubeops port-forward svc/kubeops-agent 8000:8000"
                )
            }

    return call


def _fail(code: int, payload: Any) -> int:
    detail = payload.get("detail") if isinstance(payload, dict) else payload
    print(f"error: {detail}" if code == 0 else f"error {code}: {detail}", file=sys.stderr)
    return 1


def _trim(text: Any, n: int = 160) -> str:
    one = " ".join(str(text or "").split())
    return one if len(one) <= n else one[: n - 1] + "…"


WIDTH = 100


def _wrap(text: Any, indent: str = "  ", first: str | None = None) -> list[str]:
    return textwrap.wrap(
        " ".join(str(text or "").split()),
        width=WIDTH,
        initial_indent=first if first is not None else indent,
        subsequent_indent=indent,
    ) or [first if first is not None else indent]


def _section(title: str) -> str:
    return f"\n{title} " + "-" * max(3, WIDTH - len(title) - 1)


def render_fix(rep: dict[str, Any]) -> list[str]:
    """The recommended fix. It is text for a human to run; the agent changes nothing."""
    rec = rep.get("recommendation") or {}
    fix = rep.get("fix") or {}
    out = [_section("RECOMMENDED FIX - not applied; you run it")]
    if not fix.get("commands"):
        out.append(f"  {rec.get('id') or 'none'}: no command to run")
        if rep.get("rationale"):
            out += _wrap(rep["rationale"], "    ")
        return out
    out.append("  Run:")
    out += [f"    {c}" for c in fix["commands"]]
    if rep.get("rationale"):
        out.append("  Why")
        out += _wrap(rep["rationale"], "    ")
    out.append(f"  Risk        {rec.get('risk', 'unknown')}")
    out.append(f"  Rollback    {rec.get('rollback') or 'none'}")
    if fix.get("verify"):
        out.append("  Then check:")
        out += [f"    {c}" for c in fix["verify"]]
    return out


# audit events worth showing in the actions summary (the rest is internal plumbing)
_ACTION_EVENTS = {"propose", "report_rca_only", "escalate"}


def _describe(e: dict[str, Any]) -> str:
    ev, d = e["event"], e.get("detail") or {}
    if ev == "propose":
        return f"recommended {d.get('action')} (attempt {d.get('attempt')})"
    if ev == "report_rca_only":
        return "report written; nothing was changed"
    if ev == "escalate":
        return f"escalated to a human: {d.get('reason')}"
    return ev


OUTCOMES = {
    "resolved": "RESOLVED: the alert cleared",
    "escalated": "ESCALATED: the agent could not finish; a human must investigate",
    "rca_only": "DIAGNOSED: run the recommended command yourself; nothing was changed",
    "failed": "FAILED: the run crashed; check the agent log",
    "running": "RUNNING",
}
INCONCLUSIVE = (
    "INCONCLUSIVE: no root cause could be named; nothing was changed (see the gaps above)"
)


def render_actions(inc: dict[str, Any], inconclusive: bool = False) -> list[str]:
    events = [e for e in inc.get("audit") or [] if e["event"] in _ACTION_EVENTS]
    if not events:
        return []
    out = [_section("ACTIONS (who did what)")]
    for e in events:
        who = str(e["actor"])
        out.append(f"  {str(e.get('ts', ''))[11:19]}  {who:<22} {_describe(e)}")
    outcome = (
        INCONCLUSIVE
        if inconclusive and inc["status"] == "rca_only"
        else OUTCOMES.get(inc["status"], inc["status"])
    )
    out.append(f"\n  Outcome: {outcome}")
    return out


def render_report(inc: dict[str, Any], rep: dict[str, Any]) -> str:
    causes = rep.get("causes") or []
    rca = rep.get("rca") or {}
    cited = set(rca.get("evidence_ids") or [])
    for c in causes[:1]:
        cited |= set(c.get("evidence_refs") or [])
    target = f"{inc.get('namespace')}/{inc.get('service')}"
    tokens = inc.get("tokens_total")
    usage = f"{tokens:,} tokens, ${inc.get('cost_usd') or 0:.4f}" if tokens else "no LLM usage"

    out = [
        "=" * WIDTH,
        f" INVESTIGATION REPORT  {inc['id']}",
        "=" * WIDTH,
        f"  Target    {target}",
        f"  Status    {inc['status']}",
        f"  Playbook  {inc.get('playbook') or '-'}",
        f"  Usage     {usage}",
    ]
    sm = rep.get("summary") or {}
    if sm:
        out.insert(5, f"  Severity  {sm.get('severity')}   Confidence {sm.get('confidence_pct')}%")
        if sm.get("signature"):
            out.insert(6, f"  Signature {sm['signature']}")

    if sm.get("impact"):
        out.append(_section("IMPACT"))
        out += _wrap(sm["impact"], "  ")
    ev_all = [
        e
        for e in rep.get("evidence") or []
        if e.get("source") not in ("log_signals", "pasted_log_signals")
    ]
    if ev_all and all(e.get("error") for e in ev_all):
        first = str(ev_all[0].get("summary", "")).replace("\n", " ")[:160]
        out.append(_section("COULD NOT READ THE CLUSTER"))
        out += _wrap(
            f"Every read-only tool failed, so there is no finding about the workload. First error: {first}",
            "  ",
        )
        out += _wrap(
            "Check the target (use <namespace>/<name>, e.g. boutique-app/redis-cart), the namespace allow-list and the agent's access.",
            "  ",
        )
    out.append(_section("ROOT CAUSE"))
    if not causes:
        out.append("  none (no ranked causes)")
    for i, c in enumerate(causes, 1):
        conf = c.get("confidence")
        label = f"{i}. {c.get('category')}"
        meta = f"confidence {rca.get('confidence', '') + ' ' if i == 1 and rca else ''}({conf})"
        out.append(f"  {label}   [{meta.strip()}]")
        out += _wrap(c.get("cause"), "     ")
        refs = ", ".join(c.get("evidence_refs") or []) or "none"
        out.append(f"     evidence: {refs}")
        if c.get("conflicts"):
            out.append(f"     conflicts: {_trim(c['conflicts'])}")
    if rca.get("gaps"):
        out.append("  gaps:")
        for g in rca["gaps"]:
            out += _wrap(g, "    ", "   - ")

    hints = [h for c in causes[:1] for h in c.get("check_next") or []]
    if hints:
        out.append(_section("CHECK NEXT (hints, not verified)"))
        for h in hints:
            out += _wrap(h, "    ", "  > ")

    steps = rca.get("verification_steps") or []
    if steps:
        out.append(_section("VERIFY AFTER FIXING"))
        for st in steps:
            out += _wrap(st, "    ", "  [ ] ")

    ev = rep.get("evidence") or []
    if ev:
        out.append(_section("EVIDENCE  (* = used in the diagnosis)"))
        for e in ev:
            mark = "*" if e["id"] in cited else " "
            out.append(
                f"  {mark} {e['id']:<5} {e.get('source')!s:<14} {_trim(e.get('summary'), 70)}"
            )

    out += render_fix(rep)
    if rep.get("escalation_reason"):
        out += _wrap(f"Escalation: {rep['escalation_reason']}")

    actions = render_actions(inc, rca.get("status") == "inconclusive")
    if actions:
        out += actions
    return "\n".join(out)


def cmd_incidents(api: Transport, args: argparse.Namespace) -> int:
    q = f"?status={args.status}" if args.status else ""
    code, rows = api("GET", "/incidents" + q)
    if code != 200:
        return _fail(code, rows)
    for r in rows:
        print(f"{r['id']}  {r['status']:<18} {r.get('namespace')}/{r.get('service')}")
    return 0


def _report(api: Transport, path: str, render: Callable[[dict[str, Any]], str]) -> int:
    code, rep = api("GET", path)
    if code != 200:
        return _fail(code, rep)
    print(render(rep))
    return 0


def cmd_scan(api: Transport, args: argparse.Namespace) -> int:
    return _report(api, f"/ops/scan?namespace={args.namespace}", render_scan)


def cmd_changes(api: Transport, args: argparse.Namespace) -> int:
    return _report(
        api, f"/ops/changes?namespace={args.namespace}&hours={args.hours}", render_changes
    )


def cmd_stats(api: Transport, args: argparse.Namespace) -> int:
    return _report(api, f"/ops/stats?days={args.days}", render_stats)


def cmd_handoff(api: Transport, args: argparse.Namespace) -> int:
    return _report(api, f"/ops/handoff?hours={args.hours}", render_handoff)


def cmd_show(api: Transport, args: argparse.Namespace) -> int:
    code, inc = api("GET", f"/incidents/{args.id}")
    if code != 200:
        return _fail(code, inc)
    code, rep = api("GET", f"/incidents/{args.id}/report")
    if code != 200:
        return _fail(code, rep)
    print(render_report(inc, rep))
    if args.audit:
        print("Audit:")
        for a in inc["audit"]:
            print(f"  {a['seq']:>2} {a['actor']:<10} {a['event']} {json.dumps(a['detail'])}")
    return 0


def cmd_investigate(
    api: Transport,
    args: argparse.Namespace,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    ns, _, name = args.target.partition("/")
    if not name:
        print("target must look like <namespace>/<name>", file=sys.stderr)
        return 1
    if ns.lower().split(".")[0] in KIND_WORDS:
        print(
            f"'{ns}' is a resource kind, not a namespace. Use <namespace>/<name>, "
            f"for example: kubeops investigate boutique-app/{name}"
            + (" --deployment" if "deploy" in ns.lower() else ""),
            file=sys.stderr,
        )
        return 1
    alertname = args.alertname or (
        "ServiceNoEndpoints"
        if args.service
        else "KubeDeploymentReplicasMismatch"
        if args.deployment
        else "ManualInvestigation"
    )
    body: dict[str, Any] = {"namespace": ns, "alertname": alertname}
    if args.logs:
        try:
            body["logs"] = (
                sys.stdin.read()
                if args.logs == "-"
                else Path(args.logs).read_text(errors="replace")
            )
        except OSError as e:
            print(f"cannot read logs: {e}", file=sys.stderr)
            return 1
    body["service" if args.service else "deployment" if args.deployment else "pod"] = name
    code, res = api("POST", "/incidents/investigate", body)
    if code != 202:
        return _fail(code, res)
    iid = res["incident"]
    print(f"{iid} {res['action']}; waiting for the investigation (Ctrl-C to stop waiting)...")
    deadline = time.monotonic() + args.timeout
    seen = 0
    while True:
        seen = _show_progress(api, iid, seen)
        code, inc = api("GET", f"/incidents/{iid}")
        if code != 200:
            return _fail(code, inc)
        if inc["status"] in SETTLED:
            break
        if time.monotonic() > deadline:
            print(f"still {inc['status']}; check later with: kubeops show {iid}")
            return 3
        sleep(1)
    _show_progress(api, iid, seen)
    code, rep = api("GET", f"/incidents/{iid}/report")
    if code != 200:
        return _fail(code, rep)
    print(render_report(inc, rep))
    return 0


KIND_WORDS = {
    "deployment",
    "deploy",
    "pod",
    "pods",
    "po",
    "service",
    "svc",
    "statefulset",
    "sts",
    "daemonset",
    "ds",
    "job",
    "cronjob",
    "node",
    "namespace",
    "ns",
}
STEP_LABEL = {
    "triage": "choosing the playbook",
    "collect": "collecting evidence (read-only tools)",
    "reason": "ranking root causes",
    "diagnose": "checking whether more evidence is needed",
    "retrieve": "looking up runbooks and past incidents",
    "propose": "writing the recommended fix",
    "ground_check": "checking the fix against the evidence",
    "verify_claims": "checking every fact against the evidence",
}


def _show_progress(api: Transport, iid: str, seen: int) -> int:
    """Print the steps and read-tool calls that happened since the last poll. Best effort."""
    code, res = api("GET", f"/incidents/{iid}/progress?after={seen}")
    if code != 200 or not isinstance(res, dict):
        return seen
    for e in res.get("events", []):
        seen = max(seen, e["n"] + 1)
        if e["kind"] == "tool":
            mark = "ok  " if e["ok"] else "FAIL"
            print(f"    tool {e['tool']:<22} {mark} {e['seconds']:>5}s  {e.get('target', '')}")
        elif e["kind"] == "step" and e["phase"] == "start":
            print(f"  > {STEP_LABEL.get(e['step'], e['step'])}")
    return seen


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="kubeops", description="KubeOps Agent command-line client")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("incidents", help="list incidents")
    s.add_argument("--status")
    s = sub.add_parser("scan", help="health sweep of a namespace: what is unhealthy or risky now")
    s.add_argument("namespace")
    s = sub.add_parser("changes", help="what changed recently in a namespace")
    s.add_argument("namespace")
    s.add_argument("--hours", type=int, default=24)
    s = sub.add_parser("stats", help="incident counts, time to resolve, recurring and noisy alerts")
    s.add_argument("--days", type=int, default=7)
    s = sub.add_parser(
        "handoff", help="on-call handoff: open incidents, what was tried, next steps"
    )
    s.add_argument("--hours", type=int, default=24)
    s = sub.add_parser("show", help="causes, evidence and the recommended fix of one incident")
    s.add_argument("id")
    s.add_argument("--audit", action="store_true", help="also print the audit trail")
    s = sub.add_parser("investigate", help="on-demand investigation of <namespace>/<pod|service>")
    s.add_argument("target")
    s.add_argument(
        "--logs",
        metavar="FILE",
        help="logs you pasted ('-' reads stdin); investigated together with, or without, the cluster",
    )
    s.add_argument(
        "--service",
        action="store_true",
        help="the target is a Service, not a pod (alertname defaults to ServiceNoEndpoints)",
    )
    s.add_argument(
        "--deployment",
        action="store_true",
        help="the target is a Deployment (use when it has no pods, e.g. scaled to 0)",
    )
    s.add_argument(
        "--alertname", default=None, help="picks the playbook (default: ManualInvestigation)"
    )
    s.add_argument("--timeout", type=int, default=180)
    return p


COMMANDS = {
    "incidents": cmd_incidents,
    "scan": cmd_scan,
    "changes": cmd_changes,
    "stats": cmd_stats,
    "handoff": cmd_handoff,
    "show": cmd_show,
    "investigate": cmd_investigate,
}


def main(argv: list[str] | None = None, api: Transport | None = None) -> int:
    args = build_parser().parse_args(argv)
    if api is None:
        api = http_transport(
            os.environ.get("KUBEOPS_URL", "http://localhost:8000"),
            os.environ.get("KUBEOPS_API_KEY") or os.environ.get("API_KEY", "change-me"),
        )
    return COMMANDS[args.cmd](api, args)
