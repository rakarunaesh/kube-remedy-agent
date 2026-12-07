"""The executor as its own MCP service (own ServiceAccount: patch on Services only).

    python -m mcp_server.k8s.executor_server

Env: EXECUTOR_APPROVAL_SECRET (required), MCP_ALLOWED_NAMESPACES, MCP_POLICY_FILE (default: the
bundled executor policy), MCP_AUTH / MCP_TOKENS / MCP_TOKENREVIEW_AUDIENCE, MCP_ALLOWED_HOSTS,
MCP_HOST, MCP_PORT (default 8081), KUBE_CONTEXT (dev only).
"""

import os
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer

from auth.base import Authenticator, authenticator_from_env
from gateway.audit import AuditSink, LogSink
from gateway.middleware import guard
from gateway.policy import Policy
from mcp_server.k8s.executor import ServiceExecutor, make_write_kubectl
from mcp_server.k8s.server import build_app

DEFAULT_POLICY = Path(__file__).parent.parent.parent / "gateway" / "executor_policy.yaml"


def build_executor_server(
    ex: ServiceExecutor, policy: Policy, sink: AuditSink | None = None
) -> MCPServer:
    mcp = MCPServer("k8s-executor")
    mcp.add_tool(guard(ex.patch_service_selector, policy, sink or LogSink()))
    return mcp


def build_executor_app(
    server: MCPServer, authenticator: Authenticator, allowed_hosts: list[str] | None = None
) -> Any:
    return build_app(server, authenticator, allowed_hosts)


def main() -> None:
    import uvicorn

    from gateway import audit

    audit.configure_logging()  # without this the audit records (INFO) are dropped
    authenticator = authenticator_from_env(os.environ)
    if authenticator is None:
        raise SystemExit("the executor refuses to start without MCP_AUTH or MCP_TOKENS")
    allowed = {n for n in os.environ.get("MCP_ALLOWED_NAMESPACES", "").split(",") if n}
    if not allowed:
        raise SystemExit("the executor refuses to start without MCP_ALLOWED_NAMESPACES")
    ex = ServiceExecutor(
        os.environ.get("EXECUTOR_APPROVAL_SECRET", ""),
        make_write_kubectl(os.environ.get("KUBE_CONTEXT")),
        allowed,
    )
    policy = Policy.load(os.environ.get("MCP_POLICY_FILE") or DEFAULT_POLICY)
    hosts = [h for h in os.environ.get("MCP_ALLOWED_HOSTS", "").split(",") if h]
    app = build_executor_app(build_executor_server(ex, policy), authenticator, hosts)
    uvicorn.run(
        app,
        host=os.environ.get("MCP_HOST", "127.0.0.1"),
        port=int(os.environ.get("MCP_PORT", "8081")),
    )


if __name__ == "__main__":
    main()
