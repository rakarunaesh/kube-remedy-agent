"""Recommended fixes: the model picks a fix kind and fills typed fields; CODE writes the kubectl text.

Nothing here executes anything. The agent only recommends; a human reads the command and runs it.
Because the command is rendered from validated fields, the model cannot make it say `delete`, `exec`,
`--force`, another namespace, or smuggle in shell syntax.
"""

import json
import re
import shlex
from typing import Any

from mcp_server.k8s.common import valid_name

NO_ACTION = "no_action"  # diagnosed, nothing safe to recommend
MANUAL = "manual"  # a human change we cannot render safely (fix the image tag, add an env var)
FIX_KINDS = {
    "patch_service_selector",
    "rollout_restart",
    "rollout_undo",
    "scale",
    "set_resources",
}
KNOWN_ACTIONS = FIX_KINDS | {MANUAL}  # NO_ACTION is separate, as before

# A fix is only recommended for causes it can help. A rollout restart does not fix a low memory limit,
# a bad image tag or a missing key: the new pod fails the same way.
ACTION_FITS: dict[str, set[str]] = {
    "patch_service_selector": {"service_selector_mismatch"},
    "rollout_restart": {
        "dependency_down",
        "probe_failure",
        "config_error",
        "missing_secret_or_key",
    },
    "rollout_undo": {
        "crashloop_app_error",
        "image_pull",
        "config_error",
        "missing_env_var",
        "probe_failure",
        "image_arch_mismatch",
    },
    "scale": {"hpa_misconfigured"},
    "set_resources": {"oom_killed", "hpa_misconfigured", "unschedulable", "quota_exceeded"},
}

_QTY = re.compile(r"^[1-9][0-9]*(\.[0-9]+)?(m|Ki|Mi|Gi|Ti)?$")
_LABEL = re.compile(r"^[A-Za-z0-9]([-A-Za-z0-9_.]{0,61}[A-Za-z0-9])?$")
MAX_REPLICAS = 50
RESOURCE_KEYS = ("memory_limit", "memory_request", "cpu_limit", "cpu_request")


def parse_selector(raw: str) -> dict[str, str]:
    """`app=web,tier=fe` -> dict. Raises ValueError on anything else."""
    out: dict[str, str] = {}
    for part in (raw or "").split(","):
        k, sep, v = part.partition("=")
        if not sep or not k.strip() or not v.strip():
            raise ValueError(f"bad selector {raw!r}")
        out[k.strip()] = v.strip()
    return out


def _target_name(action: dict[str, Any]) -> str:
    p = action.get("params", {})
    return (
        p.get("service", "")
        if action.get("id") == "patch_service_selector"
        else p.get("deployment", "")
    )


def _mentioned(name: str, state: dict[str, Any]) -> bool:
    """The resource must appear in the alert labels or the collected evidence."""
    labels = " ".join(str(v) for v in state.get("alert", {}).get("labels", {}).values())
    text = labels + "\n" + "\n".join(str(e.get("summary", "")) for e in state.get("evidence", []))
    return bool(name) and name in text


def check_command(state: dict[str, Any]) -> list[str]:
    """Problems with the recommended fix; empty means it can be rendered and shown. Zero tokens."""
    action = (state.get("proposal") or {}).get("action") or {}
    aid = action.get("id")
    if aid not in FIX_KINDS:  # no_action / manual need no command; unknown ids are grounding's job
        return []
    p = action.get("params", {})
    problems: list[str] = []
    top = ((state.get("causes") or [{}])[0]).get("category")
    if top and top not in ACTION_FITS[aid]:
        problems.append(
            f"'{aid}' does not fix a '{top}' cause; recommend a different fix or use 'manual'"
        )
    ns = state.get("alert", {}).get("labels", {}).get("namespace")
    if ns and p.get("namespace") != ns:
        problems.append(f"action namespace {p.get('namespace')!r} != alert namespace {ns!r}")
    try:
        valid_name(p.get("namespace", ""), "namespace")
        name = _target_name(action)
        valid_name(name, "service" if aid == "patch_service_selector" else "deployment")
    except ValueError as e:
        return [*problems, f"invalid parameter: {e}"]
    if not _mentioned(name, state):
        problems.append(f"{name!r} does not appear in the alert or any evidence")
    problems += _check_params(aid, p, state)
    return problems


def _check_params(aid: str, p: dict[str, str], state: dict[str, Any]) -> list[str]:
    out: list[str] = []
    if aid == "patch_service_selector":
        try:
            labels = parse_selector(p.get("selector", ""))
        except ValueError:
            return [f"selector {p.get('selector')!r} is not key=value[,key=value]"]
        text = "\n".join(str(e.get("summary", "")) for e in state.get("evidence", []))
        for k, v in labels.items():
            if not _LABEL.match(k.split("/")[-1]) or not _LABEL.match(v):
                out.append(f"selector label {k}={v} is not a valid label")
            elif k not in text or v not in text:
                out.append(f"selector label {k}={v} does not appear in any evidence")
    elif aid == "scale":
        try:
            n = int(p.get("replicas", ""))
        except ValueError:
            return ["scale needs an integer `replicas`"]
        if not 1 <= n <= MAX_REPLICAS:
            out.append(f"replicas must be between 1 and {MAX_REPLICAS}")
    elif aid == "set_resources":
        given = [k for k in RESOURCE_KEYS if p.get(k)]
        if not given:
            out.append("set_resources needs one of " + ", ".join(RESOURCE_KEYS))
        for k in given:
            if not _QTY.match(p[k]):
                out.append(f"{k} {p[k]!r} is not a valid quantity (for example 512Mi or 500m)")
        if p.get("container"):
            try:
                valid_name(p["container"], "container")
            except ValueError as e:
                out.append(str(e))
    return out


def render(action: dict[str, Any]) -> dict[str, list[str]]:
    """kubectl text for a checked action: {commands, verify}. Empty for no_action/manual."""
    aid, p = action.get("id"), action.get("params", {})
    if aid not in FIX_KINDS:
        return {"commands": [], "verify": []}
    ns = shlex.quote(p["namespace"])
    if aid == "patch_service_selector":
        svc = shlex.quote(p["service"])
        patch = json.dumps(
            [{"op": "replace", "path": "/spec/selector", "value": parse_selector(p["selector"])}]
        )
        return {
            "commands": [
                f"kubectl patch service {svc} -n {ns} --type=json -p {shlex.quote(patch)}"
            ],
            "verify": [f"kubectl get endpointslices -n {ns} -l kubernetes.io/service-name={svc}"],
        }
    dep = shlex.quote(p["deployment"])
    status = f"kubectl rollout status deployment/{dep} -n {ns} --timeout=120s"
    if aid == "rollout_restart":
        cmd = f"kubectl rollout restart deployment/{dep} -n {ns}"
    elif aid == "rollout_undo":
        cmd = f"kubectl rollout undo deployment/{dep} -n {ns}"
    elif aid == "scale":
        cmd = f"kubectl scale deployment/{dep} -n {ns} --replicas={int(p['replicas'])}"
    else:  # set_resources
        limits = [f"{k.split('_')[0]}={p[k]}" for k in ("memory_limit", "cpu_limit") if p.get(k)]
        requests = [
            f"{k.split('_')[0]}={p[k]}" for k in ("memory_request", "cpu_request") if p.get(k)
        ]
        cmd = f"kubectl set resources deployment/{dep} -n {ns}"
        if p.get("container"):
            cmd += f" -c {shlex.quote(p['container'])}"
        if limits:
            cmd += " --limits=" + ",".join(limits)
        if requests:
            cmd += " --requests=" + ",".join(requests)
    verify = [status]
    if aid == "set_resources":
        # the number is a starting point: only a measurement of real use can size it
        verify.append(
            f"kubectl top pod -n {ns}   # size the limit from real use; the value above is a starting point"
        )
    return {"commands": [cmd], "verify": verify}
