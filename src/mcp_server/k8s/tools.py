"""K8sTools: all read-only k8s tool groups behind one class.

Groups live in their own modules; add a group by adding a mixin here, registering its tools in
server.py and listing them in the gateway policy.
"""

from mcp_server.k8s.common import (
    READ_VERBS,
    ImpersonationRefused,
    Kubectl,
    KubectlError,
    NamespaceNotAllowed,
    make_kubectl,
)
from mcp_server.k8s.describe import DescribeTools
from mcp_server.k8s.extensions import ExtensionTools
from mcp_server.k8s.network import NetworkTools
from mcp_server.k8s.pods import PodTools
from mcp_server.k8s.scheduling import SchedulingTools
from mcp_server.k8s.storage import StorageTools
from mcp_server.k8s.workloads import WorkloadTools

__all__ = [
    "READ_VERBS",
    "ImpersonationRefused",
    "K8sTools",
    "Kubectl",
    "KubectlError",
    "NamespaceNotAllowed",
    "make_kubectl",
]


class K8sTools(
    PodTools,
    WorkloadTools,
    NetworkTools,
    StorageTools,
    SchedulingTools,
    ExtensionTools,
    DescribeTools,
):
    def __init__(
        self, kubectl: Kubectl | None = None, allowed_namespaces: set[str] | None = None
    ) -> None:
        self._k = kubectl or make_kubectl()
        self._allowed = frozenset(allowed_namespaces) if allowed_namespaces else None
