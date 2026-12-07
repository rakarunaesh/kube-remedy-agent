"""SPIFFE through the SPIRE Workload API: token fetch for the agent, validation for the servers."""

import pytest

from auth.base import authenticator_from_env
from auth.workload import SpiffeWorkloadAuth, WorkloadApi

TD = "kubeops.local"
AGENT = f"spiffe://{TD}/ns/kubeops/sa/kubeops-agent"


class Svid:
    def __init__(self, token="", spiffe_id=AGENT):
        self.token, self.spiffe_id = token, spiffe_id


class FakeSpire:
    """Stands in for spiffe.WorkloadApiClient."""

    def __init__(self, valid=None, fail=False):
        self.valid = valid or {}  # token -> (audience, spiffe id)
        self.fail, self.fetched = fail, []

    def fetch_jwt_svid(self, audience):
        if self.fail:
            raise RuntimeError("socket unavailable")
        self.fetched.append(audience)
        return Svid(token=f"jwt-for-{min(audience)}")

    def validate_jwt_svid(self, token, audience):
        aud, sid = self.valid.get(token, (None, None))
        if aud != audience:
            raise ValueError("invalid token")
        return Svid(token, sid)


def auth(spire, aud="kubeops-executor"):
    return SpiffeWorkloadAuth(TD, aud, WorkloadApi(client=spire))


def test_the_agent_gets_a_token_per_audience():
    spire = FakeSpire()
    api = WorkloadApi(client=spire)
    assert api.token_provider("kubeops-mcp")() == "jwt-for-kubeops-mcp"
    assert api.token_provider("kubeops-executor")() == "jwt-for-kubeops-executor"
    assert spire.fetched == [{"kubeops-mcp"}, {"kubeops-executor"}]


def test_no_socket_means_no_token_not_a_crash():
    assert WorkloadApi(client=FakeSpire(fail=True)).token_provider("x")() is None


def test_a_token_spire_accepts_gives_the_spiffe_id_as_identity():
    spire = FakeSpire({"t1": ("kubeops-executor", AGENT)})
    assert auth(spire).authenticate("t1") == AGENT


@pytest.mark.parametrize("token", [None, "", "unknown", "t-wrong-aud"])
def test_tokens_spire_refuses_are_refused(token):
    spire = FakeSpire({"t-wrong-aud": ("kubeops-mcp", AGENT)})  # minted for another service
    assert auth(spire).authenticate(token) is None


def test_a_valid_token_from_another_trust_domain_is_refused():
    other = "spiffe://evil.org/ns/kubeops/sa/kubeops-agent"
    spire = FakeSpire({"t": ("kubeops-executor", other)})
    assert auth(spire).authenticate("t") is None


def test_spire_being_down_fails_closed():
    class Down(FakeSpire):
        def validate_jwt_svid(self, token, audience):
            raise ConnectionError("agent socket gone")

    assert auth(Down()).authenticate("anything") is None


def test_env_defaults_to_the_workload_api_and_a_bundle_file_still_works(tmp_path):
    base = {"MCP_AUTH": "spiffe", "MCP_SPIFFE_TRUST_DOMAIN": TD, "MCP_SPIFFE_AUDIENCE": "a"}
    assert isinstance(authenticator_from_env(base), SpiffeWorkloadAuth)
    f = tmp_path / "b.json"
    f.write_text('{"keys": []}')
    from auth.spiffe import SpiffeJwtAuth

    assert isinstance(
        authenticator_from_env({**base, "MCP_SPIFFE_BUNDLE_FILE": str(f)}), SpiffeJwtAuth
    )
    with pytest.raises(RuntimeError, match="MCP_SPIFFE_AUDIENCE"):
        authenticator_from_env({"MCP_AUTH": "spiffe", "MCP_SPIFFE_TRUST_DOMAIN": TD})


def test_the_identity_feeds_the_gateway_policy_so_only_the_agent_id_gets_the_fix_tool():
    from gateway.policy import Policy

    pol = Policy(
        identities={},
        never_allow=set(),
        critical_tools={"patch_service_selector"},
        critical_grants={AGENT: {"patch_service_selector"}},
    )
    spire = FakeSpire(
        {
            "agent": ("kubeops-executor", AGENT),
            "mcp": ("kubeops-executor", f"spiffe://{TD}/ns/kubeops/sa/kubeops-mcp"),
        }
    )
    a = auth(spire)
    assert pol.decide(a.authenticate("agent"), "patch_service_selector").allowed
    assert not pol.decide(a.authenticate("mcp"), "patch_service_selector").allowed
