"""McpK8sReader: K8sReader implemented as an MCP client over streamable HTTP.

The collector calls the same methods as before; each one becomes a tool call on the MCP server
(which has its own read-only identity). It never raises on a down server in a way that crashes an
incident: the collector turns any exception into a failed-evidence item. Errors the server reports
as structured JSON ({"error": ...}) are raised as ToolCallError so they count as failed evidence.
"""

import asyncio
import concurrent.futures
import json
from collections.abc import Callable, Coroutine
from typing import Any

import httpx2
from mcp.client import Client
from mcp.client.streamable_http import streamable_http_client

from auth.bearer import PerRequestBearer

# The only tools this client will ever call. A new tool on the server is not used until listed here.
ALLOWED_TOOLS = frozenset(
    {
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
    }
)


class McpUnavailable(RuntimeError):
    pass


class ToolCallError(RuntimeError):
    def __init__(self, kind: str, message: str) -> None:
        super().__init__(f"{kind}: {message}")
        self.kind = kind


def _run(coro: Coroutine[Any, Any, Any]) -> Any:
    """Run a coroutine from sync code, even if this thread already has a running loop."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


class McpK8sReader:
    def __init__(
        self,
        url: str,
        token: "str | Callable[[], str | None] | None" = None,
        timeout: float = 30.0,
        http_client: httpx2.AsyncClient | None = None,
    ) -> None:
        self._url = url
        self._timeout = timeout
        self._token = token
        self._http_client = http_client  # tests inject an in-process ASGI client

    def _client(self) -> httpx2.AsyncClient:
        """HTTP client that asks for the credential again on every request."""
        return self._http_client or httpx2.AsyncClient(
            auth=PerRequestBearer(self._token), timeout=self._timeout
        )

    def _transport(self) -> Any:
        return streamable_http_client(self._url, http_client=self._client())

    async def _acall(self, tool: str, arguments: dict[str, Any]) -> str:
        if tool not in ALLOWED_TOOLS:
            raise ValueError(f"tool {tool!r} is not on the agent allowlist")
        try:
            async with asyncio.timeout(self._timeout):
                async with Client(self._transport()) as client:
                    result = await client.call_tool(tool, arguments)
        except TimeoutError as e:
            raise McpUnavailable(f"MCP call {tool} timed out after {self._timeout}s") from e
        except Exception as e:
            raise McpUnavailable(f"MCP call {tool} failed: {type(e).__name__}: {e}") from e
        text = "".join(c.text for c in result.content if hasattr(c, "text"))
        if result.is_error:
            raise ToolCallError("tool_error", text)
        if text.startswith('{"error"'):
            try:
                err = json.loads(text)
                raise ToolCallError(err.get("error", "error"), err.get("message", ""))
            except json.JSONDecodeError:
                pass
        return text

    def _call(self, tool: str, **arguments: Any) -> str:
        return _run(self._acall(tool, arguments))

    async def _adiscover(self) -> set[str]:
        async with Client(self._transport()) as client:
            return {t.name for t in (await client.list_tools()).tools}

    def missing_tools(self) -> set[str]:
        """Startup check: tools we need that the server does not offer. Extra server tools are ignored."""
        try:
            return set(ALLOWED_TOOLS) - _run(self._adiscover())
        except Exception as e:
            raise McpUnavailable(f"MCP discovery failed: {type(e).__name__}: {e}") from e

    # --- K8sReader -------------------------------------------------------------------------
    def get_pod(self, namespace: str, pod: str) -> str:
        return self._call("get_pod", namespace=namespace, pod=pod)

    def describe_pod(self, namespace: str, pod: str) -> str:
        return self._call("describe_pod", namespace=namespace, pod=pod)

    def pod_events(self, namespace: str, pod: str) -> str:
        return self._call("pod_events", namespace=namespace, pod=pod)

    def pod_logs(
        self,
        namespace: str,
        pod: str,
        container: str | None = None,
        previous: bool = False,
        tail_lines: int = 200,
    ) -> str:
        args: dict[str, Any] = {
            "namespace": namespace,
            "pod": pod,
            "previous": previous,
            "tail_lines": tail_lines,
        }
        if container:
            args["container"] = container
        return self._call("pod_logs", **args)

    def top_pod(self, namespace: str, pod: str) -> str:
        return self._call("top_pod", namespace=namespace, pod=pod)

    def owner_of(self, namespace: str, name: str, kind: str = "pod") -> str:
        return self._call("owner_of", namespace=namespace, name=name, kind=kind)

    def get_deployment(self, namespace: str, name: str) -> str:
        return self._call("get_deployment", namespace=namespace, name=name)

    def get_service(self, namespace: str, name: str) -> str:
        return self._call("get_service", namespace=namespace, name=name)

    def list_endpointslices(
        self, namespace: str, service: str = "", label_selector: str = ""
    ) -> str:
        return self._call(
            "list_endpointslices",
            namespace=namespace,
            service=service,
            label_selector=label_selector,
        )

    def list_networkpolicies(self, namespace: str) -> str:
        return self._call("list_networkpolicies", namespace=namespace)

    def get_pvc(self, namespace: str, name: str) -> str:
        return self._call("get_pvc", namespace=namespace, name=name)

    def get_storageclass(self, name: str) -> str:
        return self._call("get_storageclass", name=name)

    def list_replicasets(self, namespace: str, deployment: str) -> str:
        return self._call("list_replicasets", namespace=namespace, deployment=deployment)

    def get_node_conditions(self, node: str) -> str:
        return self._call("get_node_conditions", node=node)

    def list_pods(self, namespace: str, label_selector: str = "") -> str:
        return self._call("list_pods", namespace=namespace, label_selector=label_selector)

    def namespace_events(self, namespace: str, limit: int = 50, uid: str = "") -> str:
        return self._call("namespace_events", namespace=namespace, limit=limit, uid=uid)

    def get_hpa(self, namespace: str, name: str) -> str:
        return self._call("get_hpa", namespace=namespace, name=name)

    def get_job(self, namespace: str, name: str) -> str:
        return self._call("get_job", namespace=namespace, name=name)

    def list_pdbs(self, namespace: str) -> str:
        return self._call("list_pdbs", namespace=namespace)

    def get_resourcequota(self, namespace: str) -> str:
        return self._call("get_resourcequota", namespace=namespace)

    def list_webhook_configurations(self) -> str:
        return self._call("list_webhook_configurations")

    def get_crd(self, name: str) -> str:
        return self._call("get_crd", name=name)

    def list_custom_resources(self, resource: str, namespace: str = "") -> str:
        return self._call("list_custom_resources", resource=resource, namespace=namespace)

    def describe_resource(self, kind: str, name: str, namespace: str = "") -> str:
        return self._call("describe_resource", kind=kind, name=name, namespace=namespace)

    def list_nodes(self) -> str:
        return self._call("list_nodes")

    def get_pv(self, name: str) -> str:
        return self._call("get_pv", name=name)

    def list_volumeattachments(self, node: str = "") -> str:
        return self._call("list_volumeattachments", node=node)

    def get_configmap(self, namespace: str, name: str) -> str:
        return self._call("get_configmap", namespace=namespace, name=name)

    def get_statefulset(self, namespace: str, name: str) -> str:
        return self._call("get_statefulset", namespace=namespace, name=name)

    def get_daemonset(self, namespace: str, name: str) -> str:
        return self._call("get_daemonset", namespace=namespace, name=name)

    def list_workloads(self, namespace: str) -> str:
        return self._call("list_workloads", namespace=namespace)

    def get_cronjob(self, namespace: str, name: str) -> str:
        return self._call("get_cronjob", namespace=namespace, name=name)

    def get_ingress(self, namespace: str, name: str) -> str:
        return self._call("get_ingress", namespace=namespace, name=name)
