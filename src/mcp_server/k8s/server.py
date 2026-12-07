"""MCP server exposing the read-only k8s tools behind the gateway.

Run (dev, no auth):  PYTHONPATH=src uv run python -m mcp_server.k8s.server
Env: MCP_ALLOWED_NAMESPACES=a,b   MCP_POLICY_FILE=src/gateway/policy.yaml
     MCP_TOKENS=token1=kubeops-agent,token2=...   (when set, bearer auth is required)
     MCP_IMPERSONATE=1   (with MCP_AUTH=spiffe) call the API server AS the caller's SPIFFE ID
     MCP_ALLOWED_HOSTS=kubeops-mcp.kubeops.svc:8080,...   MCP_HOST / MCP_PORT
"""

import os
from typing import Any

from mcp.server.mcpserver import MCPServer

from auth.asgi import AuthMiddleware
from auth.base import Authenticator, authenticator_from_env
from gateway import audit
from gateway.audit import AuditSink, LogSink
from gateway.middleware import guard
from gateway.policy import Policy
from mcp_server.k8s.tools import K8sTools, make_kubectl

TOOL_NAMES = (
    "get_pod",
    "describe_pod",
    "pod_events",
    "pod_logs",
    "top_pod",
    "owner_of",
    "get_deployment",
    "get_service",
    "list_endpointslices",
    "list_networkpolicies",
    "get_pvc",
    "get_storageclass",
    "list_replicasets",
    "get_node_conditions",
    "list_pods",
    "namespace_events",
    "get_hpa",
    "get_job",
    "list_pdbs",
    "get_resourcequota",
    "get_ingress",
    "list_webhook_configurations",
    "get_crd",
    "list_custom_resources",
    "describe_resource",
    "list_nodes",
    "get_pv",
    "list_volumeattachments",
    "get_configmap",
    "get_statefulset",
    "get_daemonset",
    "get_cronjob",
    "list_workloads",
)


def build_server(
    tools: K8sTools | None = None,
    policy: Policy | None = None,
    sink: AuditSink | None = None,
) -> MCPServer:
    t = tools or K8sTools()
    sink = sink or LogSink()
    mcp = MCPServer("k8s-readonly")
    for name in TOOL_NAMES:
        mcp.add_tool(guard(getattr(t, name), policy, sink))
    return mcp


def _app(server: MCPServer, allowed_hosts: list[str] | None) -> Any:
    if not allowed_hosts:
        return server.streamable_http_app()
    from mcp.server.transport_security import TransportSecuritySettings

    return server.streamable_http_app(
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True, allowed_hosts=allowed_hosts
        )
    )


def build_app(
    server: MCPServer, authenticator: Authenticator, allowed_hosts: list[str] | None = None
) -> Any:
    """The streamable-HTTP ASGI app with bearer authentication in front of it.

    In a cluster, allowed_hosts must include the Service DNS name with port, for example
    `kubeops-mcp.kubeops.svc:8080` (the server rejects unknown Host headers).
    """
    return AuthMiddleware(_app(server, allowed_hosts), authenticator)


def main() -> None:
    import uvicorn

    audit.configure_logging()  # without this the audit records (INFO) are dropped
    allowed = {n for n in os.environ.get("MCP_ALLOWED_NAMESPACES", "").split(",") if n}
    policy_file = os.environ.get("MCP_POLICY_FILE")
    policy = Policy.load(policy_file) if policy_file else None
    authenticator = authenticator_from_env(os.environ)
    impersonate = os.environ.get("MCP_IMPERSONATE", "") == "1"
    if impersonate and os.environ.get("MCP_AUTH") != "spiffe":
        raise RuntimeError(
            "MCP_IMPERSONATE=1 needs MCP_AUTH=spiffe (it forwards the verified SPIFFE ID)"
        )
    server = build_server(
        K8sTools(make_kubectl(impersonate=impersonate), allowed_namespaces=allowed or None), policy
    )
    if authenticator:
        hosts = [h for h in os.environ.get("MCP_ALLOWED_HOSTS", "").split(",") if h]
        app: Any = build_app(server, authenticator, hosts)
    else:
        print(
            "WARNING: MCP_AUTH/MCP_TOKENS not set; the server accepts unauthenticated calls (dev only)"
        )
        app = server.streamable_http_app()
    uvicorn.run(
        app,
        host=os.environ.get("MCP_HOST", "127.0.0.1"),
        port=int(os.environ.get("MCP_PORT", "8080")),
    )


if __name__ == "__main__":
    main()
