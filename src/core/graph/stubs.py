"""Deterministic stand-ins for the MCP/LLM calls. Replaced by real adapters in Week 2-4."""

from dataclasses import dataclass, field
from typing import Any

from core.graph.deps import Deps


@dataclass
class StubBackend:
    action_id: str = "rollout_restart"
    hallucinate_first: bool = False  # first proposal cites a non-existent evidence id
    hallucinate_always: bool = False
    healthy_after_executions: int = 1  # healthy once execute has run this many times
    executions: list[dict] = field(default_factory=list)
    notifications: list[str] = field(default_factory=list)
    propose_calls: int = 0
    feedback_seen: list[list[str]] = field(default_factory=list)

    def deps(self) -> Deps:
        return Deps(
            triage=lambda s: "crashloop_oom",
            collect=self._collect,
            reason=lambda s: [
                {
                    "cause": "OOMKilled: memory limit too low",
                    "category": "oom_killed",
                    "confidence": 0.9,
                    "evidence_refs": ["ev-1", "ev-2"],
                }
            ],
            retrieve=lambda s: [{"id": "rb-1", "text": "Runbook: OOMKilled"}],
            propose=self._propose,
            verify_claims=lambda s: [],
            notify=lambda event, s: self.notifications.append(event),
            execute=self._execute,
            check_health=self._health,
            write_postmortem=lambda s: f"Postmortem for {s.get('incident_id')}",
        )

    def _collect(self, s: dict[str, Any]) -> list[dict]:
        ev = [
            {"id": "ev-1", "source": "k8s", "summary": "exit code 137, OOMKilled=true"},
            {"id": "ev-2", "source": "metrics", "summary": "memory at 100% of limit"},
        ]
        if s.get("attempts", 0) > 0:
            ev.append({"id": "ev-3", "source": "k8s", "summary": "still restarting after fix"})
        return ev

    def _propose(self, s: dict[str, Any], feedback: list[str]) -> dict:
        self.propose_calls += 1
        self.feedback_seen.append(list(feedback))
        labels = s["alert"].get("labels", {})
        bad = self.hallucinate_always or (self.hallucinate_first and self.propose_calls == 1)
        return {
            "action": {
                "id": self.action_id,
                "params": {"namespace": labels.get("namespace"), "deployment": labels.get("pod")},
                "risk": "low",
                "rollback": "kubectl rollout undo",
            },
            "citations": ["ev-1", "ev-99" if bad else "rb-1"],
        }

    def _execute(self, action: dict) -> dict:
        self.executions.append(action)
        return {"ok": True, "detail": f"ran {action['id']}"}

    def _health(self, s: dict[str, Any]) -> dict:
        ok = len(self.executions) >= self.healthy_after_executions
        return {"healthy": ok, "detail": "ready" if ok else "still crash looping"}
