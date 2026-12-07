"""Live backend (Week 2): real cluster evidence + real LLM reasoning. Diagnosis only.

execute / health check / postmortem are not built yet (Week 5), and the RCA-only policy
guarantees the graph never reaches them.
"""

import dataclasses
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from adapters.executor_client import Executor
from adapters.k8s import K8sReader
from adapters.mcp_k8s import McpK8sReader
from core.agents import multi_agent_deps
from core.collector import make_collect, make_collect_more
from core.db import SessionLocal
from core.evidence_store import EvidenceStore
from core.graph.deps import Deps
from core.knowledge import MemoryStore, make_retrieve
from core.llm import LLM, Usage
from core.llm_nodes import llm_deps
from core.notify import console_notify
from core.policy import FIX_POLICY, RCA_ONLY_POLICY
from core.postmortem import build_postmortem
from core.remediation import make_check_health, make_execute
from core.triage import load_playbooks, triage
from mcp_server.k8s.tools import K8sTools, make_kubectl


@dataclass
class LiveBackend:
    deps: Deps
    policy: dict[str, dict[str, Any]]
    usage: Callable[[str], Usage]
    k8s: K8sReader | None = None  # the same read-only reader the agent investigates with


def _not_built(what: str) -> Callable[..., Any]:
    def fn(*_: Any) -> Any:
        raise NotImplementedError(f"{what} is not built yet (Week 5); policy should block this")

    return fn


def build_live(
    k8s: K8sReader | None = None,
    llm: LLM | None = None,
    kube_context: str | None = None,
    mcp_url: str | None = None,
    mcp_token: "str | Callable[[], str | None] | None" = None,
    mcp_timeout: float = 30.0,
    executor: Executor | None = None,
    use_memory: bool = False,
    pipeline: str = "single",
) -> LiveBackend:
    if k8s is None and mcp_url:
        # Two-service mode: the cluster is read only through the MCP server (its own identity).
        k8s = McpK8sReader(mcp_url, mcp_token, mcp_timeout)
    if k8s is None:
        if not kube_context:
            raise RuntimeError(
                "BACKEND=live needs KUBE_CONTEXT (for example kind-kubeops). "
                "Refusing to use whatever kubectl's current context happens to be."
            )
        k8s = K8sTools(make_kubectl(kube_context))
    llm = llm or LLM.from_settings()
    playbooks = load_playbooks()
    base = Deps(
        triage=lambda s: triage(s["alert"], playbooks),
        collect=make_collect(k8s, playbooks, EvidenceStore(SessionLocal)),
        reason=_not_built("reason"),  # replaced by llm_deps below
        retrieve=make_retrieve(
            memory=MemoryStore(SessionLocal) if use_memory else None,
            playbook_runbooks={n: pb.runbook for n, pb in playbooks.items()},
        ),
        propose=_not_built("propose"),
        verify_claims=lambda s: [],
        notify=console_notify,
        execute=_not_built("execute"),
        check_health=_not_built("check_health"),
        write_postmortem=build_postmortem,
    )
    store = EvidenceStore(SessionLocal)

    def finish(deps: Deps, policy: dict[str, dict[str, Any]]) -> LiveBackend:
        if pipeline == "multi":
            deps = multi_agent_deps(llm, deps, make_collect_more(k8s, store))
        return LiveBackend(deps, policy, llm.usage, k8s)

    if executor is None:
        return finish(llm_deps(llm, base), RCA_ONLY_POLICY)
    record: dict[str, Any] = {}
    base = dataclasses.replace(
        base,
        execute=make_execute(k8s, executor, record),
        check_health=make_check_health(k8s, executor, record),
    )
    return finish(llm_deps(llm, base), FIX_POLICY)
