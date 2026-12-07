"""`kubeops`: a thin command-line client for the KubeOps Agent API.

It holds no approval logic. Every check (hash match, 409 on double approve, 410 on expiry, audit)
runs on the server, so this client cannot bypass any of them.

Run:  PYTHONPATH=src uv run python -m cli <command> ...
Env:  KUBEOPS_URL (default http://localhost:8000), KUBEOPS_API_KEY (default: $API_KEY)
"""

import argparse
import getpass
import json
import os
import sys
import textwrap
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any, Protocol

from cli.reports import render_changes, render_handoff, render_scan, render_stats

TERMINAL = {"resolved", "escalated", "failed", "rca_only"}
SETTLED = TERMINAL | {"awaiting_approval"}


class Transport(Protocol):
    def __call__(
        self, method: str, path: str, body: dict[str, Any] | None = None
    ) -> tuple[int, Any]: ...


def http_transport(base_url: str, api_key: str, approver: str) -> Transport:
    def call(method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, Any]:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(
            base_url.rstrip("/") + path,
            data=data,
            method=method,
            headers={
                "X-API-Key": api_key,
                "X-Approver": approver,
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


def _service_selector(rep: dict[str, Any]) -> dict[str, str] | None:
    """The Service's current selector, read from the collected `service` evidence."""
    for e in rep.get("evidence") or []:
        if e.get("source") == "service":
            try:
                sel = json.loads(e.get("summary") or "").get("selector")
            except (ValueError, AttributeError):
                return None
            return sel if isinstance(sel, dict) else None
    return None


def _labels(selector: str | dict[str, str]) -> list[str]:
    if isinstance(selector, dict):
        return [f"{k}={v}" for k, v in selector.items()]
    return [p for p in str(selector).split(",") if p]


def render_approval(inc: dict[str, Any], rep: dict[str, Any], pending: dict[str, Any]) -> list[str]:
    prop = pending["proposal"]
    act = prop["action"]
    params = act.get("params") or {}
    out = [_section("PROPOSED ACTION - needs your approval"), "  What will change"]
    if act.get("id") == "patch_service_selector":
        out.append(f"    Service   {params.get('namespace')}/{params.get('service')}")
        current = _service_selector(rep)
        old = _labels(current) if current is not None else ["(not captured)"]
        new = _labels(params.get("selector", ""))
        out.append(f"    selector  now:  {', '.join(old) or '(empty)'}")
        out.append(f"              new:  {', '.join(new)}")
        out.append("    effect    changes which pods receive the Service's traffic; nothing is")
        out.append("              restarted, deleted or scaled")
        if any(x.startswith("pod-template-hash") for x in new):
            out.append(
                "    WARNING   pod-template-hash changes on every rollout of the Deployment;"
            )
            out.append("              this selector will stop matching at the next rollout")
    else:
        out.append(f"    {act.get('id')} {json.dumps(params)}")
    if prop.get("rationale"):
        out.append("  Why")
        out += _wrap(prop["rationale"], "    ")
    out += [
        f"  Backed by   {', '.join(prop.get('citations') or []) or 'none'}",
        f"  Risk        {act.get('risk', 'unknown')}",
        f"  Rollback    {act.get('rollback') or 'none'}",
        "  Safeguards  approval is bound to this exact action and expires; the executor",
        "              re-checks the live Service first and refuses if it changed",
        f"  Expires     {inc.get('approval_deadline')}",
        "",
        f"  Approve:  kubeops approve {inc['id']} --hash {pending['action_hash']}",
        f'  Reject:   kubeops reject {inc["id"]} --guidance "<what to do instead>"',
        f"  action_hash: {pending['action_hash']}",
    ]
    return out


# audit events worth showing in the actions summary (the rest is internal plumbing)
_ACTION_EVENTS = {
    "propose",
    "policy_check",
    "approval_requested",
    "approval",
    "guidance",
    "execute",
    "verify",
    "escalate",
    "postmortem",
}


def _describe(e: dict[str, Any]) -> str:
    ev, d = e["event"], e.get("detail") or {}
    if ev == "propose":
        return f"proposed {d.get('action')} (attempt {d.get('attempt')})"
    if ev == "policy_check":
        return f"policy: {d.get('decision')} ({d.get('reason')})"
    if ev == "approval_requested":
        return "waiting for a human decision"
    if ev == "approval":
        if d.get("approved"):
            return "APPROVED"
        return f"NOT approved ({d.get('reason') or 'rejected'})"
    if ev == "guidance":
        return f"rejected with guidance: {d.get('text')}"
    if ev == "execute":
        return f"executed {d.get('action')}: {'ok' if d.get('ok') else 'FAILED'}"
    if ev == "verify":
        base = "verified: healthy" if d.get("healthy") else "verified: NOT healthy"
        return f"{base} ({d.get('detail')})" if d.get("detail") else base
    if ev == "escalate":
        return f"escalated to a human: {d.get('reason')}"
    if ev == "postmortem":
        return "postmortem written"
    return ev


OUTCOMES = {
    "resolved": "RESOLVED: the fix was approved, applied and verified healthy",
    "escalated": "ESCALATED: nothing more will happen automatically; a human must act",
    "rca_only": "NO ACTION: diagnosis only, nothing was changed",
    "awaiting_approval": "PENDING: nothing has been changed yet",
    "failed": "FAILED: the run crashed; check the agent log",
    "running": "RUNNING",
}


def render_actions(inc: dict[str, Any]) -> list[str]:
    events = [e for e in inc.get("audit") or [] if e["event"] in _ACTION_EVENTS]
    if not events:
        return []
    out = [_section("ACTIONS (who did what)")]
    for e in events:
        who = str(e["actor"])
        out.append(f"  {str(e.get('ts', ''))[11:19]}  {who:<22} {_describe(e)}")
    out.append(f"\n  Outcome: {OUTCOMES.get(inc['status'], inc['status'])}")
    return out


def _wait_settled(api: Transport, iid: str, timeout: float = 90.0) -> dict[str, Any] | None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        code, inc = api("GET", f"/incidents/{iid}")
        if code == 200 and inc["status"] != "running":
            return inc
        time.sleep(1)
    return None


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

    out.append(_section("POLICY"))
    if rep.get("policy"):
        out.append(f"  {rep['policy'].get('decision')}: {rep['policy'].get('reason')}")
    else:
        out.append("  none")
    if rep.get("escalation_reason"):
        out += _wrap(f"Escalation: {rep['escalation_reason']}")

    pending = inc.get("pending_approval")
    if pending and inc.get("status") == "awaiting_approval":
        out += render_approval(inc, rep, pending)
    actions = render_actions(inc)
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


def cmd_approve(api: Transport, args: argparse.Namespace) -> int:
    code, res = api("POST", f"/incidents/{args.id}/approve", {"action_hash": args.hash})
    if code == 410:
        print("approval window expired; the incident was escalated and nothing was executed")
        return 2
    if code != 202:
        return _fail(code, res)
    print(f"approved {args.id}; running the fix and checking the result...")
    return _print_outcome(api, args.id)


def _print_outcome(api: Transport, iid: str) -> int:
    inc = _wait_settled(api, iid)
    if inc is None:
        print(f"still running; check later with: kubeops show {iid}")
        return 0
    print("\n".join(render_actions(inc)).lstrip("\n"))
    if inc["status"] == "awaiting_approval":  # a re-plan produced a new proposal
        code, rep = api("GET", f"/incidents/{iid}/report")
        if code == 200 and inc.get("pending_approval"):
            print("\n".join(render_approval(inc, rep, inc["pending_approval"])))
    return 0


def cmd_reject(api: Transport, args: argparse.Namespace) -> int:
    body = {"reason": args.reason or "", "guidance": args.guidance}
    code, res = api("POST", f"/incidents/{args.id}/reject", body)
    if code != 202:
        return _fail(code, res)
    print(f"rejected {args.id}" + ("; re-planning with your guidance" if args.guidance else ""))
    return _print_outcome(api, args.id)


def cmd_investigate(
    api: Transport,
    args: argparse.Namespace,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    ns, _, name = args.target.partition("/")
    if not name:
        print("target must look like <namespace>/<name>", file=sys.stderr)
        return 1
    alertname = args.alertname or ("ServiceNoEndpoints" if args.service else "ManualInvestigation")
    body = {"namespace": ns, "alertname": alertname}
    body["service" if args.service else "pod"] = name
    code, res = api("POST", "/incidents/investigate", body)
    if code != 202:
        return _fail(code, res)
    iid = res["incident"]
    print(f"{iid} {res['action']}; waiting for the investigation (Ctrl-C to stop waiting)...")
    deadline = time.monotonic() + args.timeout
    while True:
        code, inc = api("GET", f"/incidents/{iid}")
        if code != 200:
            return _fail(code, inc)
        if inc["status"] in SETTLED:
            break
        if time.monotonic() > deadline:
            print(f"still {inc['status']}; check later with: kubeops show {iid}")
            return 3
        sleep(2)
    code, rep = api("GET", f"/incidents/{iid}/report")
    if code != 200:
        return _fail(code, rep)
    print(render_report(inc, rep))
    return 0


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
    s = sub.add_parser("show", help="causes, evidence, proposal and action_hash of one incident")
    s.add_argument("id")
    s.add_argument("--audit", action="store_true", help="also print the audit trail")
    s = sub.add_parser("approve", help="approve the proposal; --hash must match what show printed")
    s.add_argument("id")
    s.add_argument("--hash", required=True)
    s = sub.add_parser("reject", help="reject, or give guidance so the agent re-plans")
    s.add_argument("id")
    s.add_argument("--reason", default="")
    s.add_argument("--guidance")
    s = sub.add_parser("investigate", help="on-demand investigation of <namespace>/<pod|service>")
    s.add_argument("target")
    s.add_argument(
        "--service",
        action="store_true",
        help="the target is a Service, not a pod (alertname defaults to ServiceNoEndpoints)",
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
    "approve": cmd_approve,
    "reject": cmd_reject,
    "investigate": cmd_investigate,
}


def main(argv: list[str] | None = None, api: Transport | None = None) -> int:
    args = build_parser().parse_args(argv)
    if api is None:
        api = http_transport(
            os.environ.get("KUBEOPS_URL", "http://localhost:8000"),
            os.environ.get("KUBEOPS_API_KEY") or os.environ.get("API_KEY", "change-me"),
            os.environ.get("KUBEOPS_APPROVER") or getpass.getuser(),
        )
    return COMMANDS[args.cmd](api, args)
