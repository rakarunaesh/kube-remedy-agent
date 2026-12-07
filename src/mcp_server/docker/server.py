"""MCP server exposing the read-only Docker tools.

Run:  PYTHONPATH=src uv run python -m mcp_server.docker.server   (streamable HTTP)
"""

from mcp.server.mcpserver import MCPServer

from mcp_server.docker.tools import DockerTools


def build_server(tools: DockerTools | None = None) -> MCPServer:
    t = tools or DockerTools()
    mcp = MCPServer("docker-readonly")
    for fn in (
        t.list_containers,
        t.inspect_container,
        t.container_logs,
        t.container_stats,
        t.container_events,
    ):
        mcp.add_tool(fn)
    return mcp


if __name__ == "__main__":
    build_server().run("streamable-http")
