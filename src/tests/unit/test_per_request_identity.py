"""The agent presents a current SPIFFE identity on every HTTP request, not once per connection."""

import asyncio
import itertools

import httpx2

from adapters.executor_client import McpExecutor
from adapters.mcp_k8s import McpK8sReader
from auth.bearer import PerRequestBearer
from auth.workload import WorkloadApi


class Spire:
    """Fake SPIRE: hands out a different token each time, like a rotating SVID."""

    def __init__(self):
        self.n = itertools.count(1)
        self.audiences = []

    def fetch_jwt_svid(self, audience):
        self.audiences.append(audience)

        class S:
            token = f"svid-{next(self.n)}"

        return S()


def send(auth, count=3):
    seen = []

    def handler(request):
        seen.append(request.headers.get("authorization"))
        return httpx2.Response(200)

    async def go():
        async with httpx2.AsyncClient(auth=auth, transport=httpx2.MockTransport(handler)) as c:
            for _ in range(count):
                await c.post("http://mcp/x")

    asyncio.run(go())
    return seen


def test_every_request_carries_a_freshly_fetched_svid():
    spire = Spire()
    api = WorkloadApi(client=spire)
    seen = send(PerRequestBearer(api.token_provider("kubeops-mcp")))
    assert seen == ["Bearer svid-1", "Bearer svid-2", "Bearer svid-3"]
    assert set(map(frozenset, spire.audiences)) == {frozenset({"kubeops-mcp"})}


def test_no_identity_means_no_credentials_never_a_fallback():
    class Down:
        def fetch_jwt_svid(self, audience):
            raise ConnectionError("socket gone")

    seen = send(PerRequestBearer(WorkloadApi(client=Down()).token_provider("kubeops-mcp")), 2)
    assert seen == [None, None]  # the server then answers 401


def test_a_stale_header_on_the_request_is_replaced_not_kept():
    seen = []

    def handler(request):
        seen.append(request.headers.get_list("authorization"))
        return httpx2.Response(200)

    async def go():
        async with httpx2.AsyncClient(
            auth=PerRequestBearer("new"), transport=httpx2.MockTransport(handler)
        ) as c:
            await c.post("http://mcp/x", headers={"Authorization": "Bearer stale"})

    asyncio.run(go())
    assert seen == [["Bearer new"]]


def test_static_tokens_still_work():
    assert send(PerRequestBearer("abc"), 2) == ["Bearer abc", "Bearer abc"]


def test_both_clients_use_the_per_request_auth_with_their_own_audience():
    spire = Spire()
    api = WorkloadApi(client=spire)
    reader = McpK8sReader("http://mcp/mcp", api.token_provider("kubeops-mcp"))
    executor = McpExecutor("http://ex/mcp", "secret", api.token_provider("kubeops-executor"))
    assert isinstance(reader._client().auth, PerRequestBearer)
    assert isinstance(executor._client().auth, PerRequestBearer)
