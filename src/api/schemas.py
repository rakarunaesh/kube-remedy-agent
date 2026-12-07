from typing import Any

from pydantic import BaseModel, Field, model_validator


class AlertItem(BaseModel):
    status: str  # firing | resolved
    labels: dict[str, str] = Field(default_factory=dict)
    annotations: dict[str, str] = Field(default_factory=dict)
    fingerprint: str | None = None
    startsAt: str | None = None
    endsAt: str | None = None


class AlertmanagerPayload(BaseModel):
    status: str
    receiver: str | None = None
    groupKey: str | None = None
    commonLabels: dict[str, str] = Field(default_factory=dict)
    alerts: list[AlertItem]

    def raw(self, alert: AlertItem) -> dict[str, Any]:
        return alert.model_dump()


class ApproveIn(BaseModel):
    action_hash: str  # must equal the hash shown in the approval request


class RejectIn(BaseModel):
    reason: str = ""
    guidance: str | None = None  # if set, the agent re-plans with this instead of escalating


_K8S_NAME = r"^[a-z0-9]([-a-z0-9.]{0,251}[a-z0-9])?$"


class InvestigateIn(BaseModel):
    """On-demand investigation of a pod or a Service: same workflow as an alert, by a person."""

    namespace: str = Field(pattern=_K8S_NAME)
    pod: str | None = Field(default=None, pattern=_K8S_NAME)
    service: str | None = Field(default=None, pattern=_K8S_NAME)
    alertname: str = Field(default="ManualInvestigation", pattern=r"^[A-Za-z0-9_]{1,64}$")

    @model_validator(mode="after")
    def _needs_a_target(self) -> "InvestigateIn":
        if not (self.pod or self.service):
            raise ValueError("give a pod or a service")
        return self
