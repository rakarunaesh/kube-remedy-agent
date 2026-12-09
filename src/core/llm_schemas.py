"""What the model must return. Anything that does not validate is retried, then rejected."""

from typing import Literal

from pydantic import BaseModel, Field

Category = Literal[
    "oom_killed",
    "missing_env_var",
    "config_error",
    "image_pull",
    "crashloop_app_error",
    "probe_failure",
    "unschedulable",
    "dependency_down",
    "service_selector_mismatch",
    "service_port_mismatch",
    "pvc_provisioning_failed",
    "missing_config_volume",
    "admission_denied",
    "no_fault",
    "missing_secret_or_key",
    "volume_attach_conflict",
    "node_not_ready",
    "node_resource_pressure",
    "quota_exceeded",
    "hpa_misconfigured",
    "dns_failure",
    "network_policy_blocking",
    "rbac_forbidden",
    "init_container_failure",
    "image_arch_mismatch",
    "rollout_stuck",
    "job_failed",
    "cronjob_not_running",
    "statefulset_stuck",
    "daemonset_incomplete",
    "pdb_blocking",
    "cpu_throttling",
    "unknown",
]


class Cause(BaseModel):
    cause: str = Field(description="One sentence root cause")
    category: Category
    confidence: float = Field(ge=0, le=1)
    evidence_refs: list[str] = Field(min_length=1, description="Evidence ids supporting this")
    conflicts: list[str] = Field(
        default_factory=list, description="Evidence ids that look unreliable"
    )
    check_next: list[str] = Field(
        default_factory=list,
        max_length=3,
        description=(
            "Up to 3 places a human should look next, as 'Kind/name: what to check'. "
            "Only resources, files or fields named in the evidence."
        ),
    )


class CauseList(BaseModel):
    causes: list[Cause] = Field(min_length=1, max_length=3)


class Action(BaseModel):
    """A RECOMMENDED fix. Nothing is executed: code renders the kubectl text from these fields."""

    id: Literal[
        "patch_service_selector",
        "rollout_restart",
        "rollout_undo",
        "scale",
        "set_resources",
        "manual",
        "no_action",
    ]
    params: dict[str, str] = Field(default_factory=dict)
    risk: Literal["none", "low", "medium", "high"] = "low"
    rollback: str = ""


class Proposal(BaseModel):
    action: Action
    citations: list[str] = Field(min_length=1)
    rationale: str = ""
