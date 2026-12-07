"""Policy engine: runs in code AFTER the LLM. Default is deny."""

from typing import Any, Literal

KNOWN_ACTIONS = {
    "rollout_restart",
    "scale",
    "patch_resources",
    "patch_service_selector",
}  # things we can execute
NO_ACTION = "no_action"  # the agent diagnosed but nothing we are allowed to do will help

DEFAULT_POLICY: dict[str, dict[str, Any]] = {
    "prod": {"allowed_actions": ["rollout_restart"], "approval": "always"},
    "dev": {"allowed_actions": ["*"], "approval": "never"},
}

# Until the write path is built and evaluated (Week 5) the live copilot diagnoses only.
RCA_ONLY_POLICY: dict[str, dict[str, Any]] = {
    env: {"allowed_actions": [], "approval": "always"} for env in ("prod", "staging", "dev")
}

# One approved fix, lab only: restore a Service selector, always after human approval.
FIX_POLICY: dict[str, dict[str, Any]] = {
    env: {"allowed_actions": ["patch_service_selector"], "approval": "always"}
    for env in ("prod", "staging", "dev")
}

Decision = Literal["block", "approve", "auto"]


def evaluate(policy: dict[str, dict[str, Any]], env: str, action_id: str) -> dict[str, str]:
    """Return {"decision": block|approve|auto, "reason": ...}.

    block   -> do not act; report the diagnosis only
    approve -> a human must approve before execution
    auto    -> may execute without approval (dev/test only)
    """
    if action_id == NO_ACTION:
        return {"decision": "block", "reason": "no action proposed (RCA only)"}
    if action_id not in KNOWN_ACTIONS:
        return {"decision": "block", "reason": f"unknown action '{action_id}'"}
    env_policy = policy.get(env)
    if env_policy is None:
        return {"decision": "block", "reason": f"no policy for environment '{env}'"}
    allowed = env_policy.get("allowed_actions", [])
    if "*" not in allowed and action_id not in allowed:
        return {"decision": "block", "reason": f"'{action_id}' not allowed in {env}"}
    if env_policy.get("approval", "always") == "never":
        return {"decision": "auto", "reason": f"auto-approved in {env}"}
    return {"decision": "approve", "reason": f"approval required in {env}"}
