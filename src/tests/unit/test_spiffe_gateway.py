import json
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec, rsa

from auth.base import authenticator_from_env
from auth.spiffe import SpiffeJwtAuth, parse_spiffe_id
from gateway import audit
from gateway.middleware import guard
from gateway.policy import Policy

TD = "example.org"
AUD = "kubeops-executor"
AGENT = f"spiffe://{TD}/ns/kubeops/sa/kubeops-agent"
DEV = f"spiffe://{TD}/ns/dev/sa/alice"


def make_key(kid="k1", kind="rsa"):
    if kind == "ec":
        key = ec.generate_private_key(ec.SECP256R1())
    else:
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(
        jwt.algorithms.get_default_algorithms()["ES256" if kind == "ec" else "RS256"].to_jwk(
            key.public_key()
        )
    )
    jwk.update(kid=kid, use="jwt-svid")
    return key, jwk


KEY, JWK = make_key()


def svid(sub=AGENT, aud=AUD, exp=None, key=KEY, kid="k1", alg="RS256", **extra):
    claims = {
        "sub": sub,
        "aud": aud,
        "exp": int(exp if exp is not None else time.time() + 300),
        **extra,
    }
    return jwt.encode(claims, key, algorithm=alg, headers={"kid": kid})


def auth(bundle=None):
    return SpiffeJwtAuth(TD, AUD, bundle or {"keys": [JWK]})


# ---- SPIFFE ID parsing ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        "kubeops-agent",
        "http://example.org/x",
        "spiffe://example.org",
        "spiffe://example.org/",
        "spiffe:///ns/x",
        "spiffe://example.org/a//b",
        "spiffe://example.org/a?x=1",
        "spiffe://example.org/a#f",
        "spiffe://example.org/a b",
        "spiffe://example.org/a;b",
        "spiffe://example.org/a\nb",
        "spiffe://example.org/../x",
        "spiffe://exa mple.org/x",
    ],
)
def test_malformed_spiffe_ids_are_rejected(value):
    assert parse_spiffe_id(value) is None


def test_a_well_formed_id_parses_and_lowercases_the_trust_domain():
    assert parse_spiffe_id("spiffe://Example.ORG/ns/a/sa/b") == ("example.org", "/ns/a/sa/b")


# ---- JWT-SVID verification -----------------------------------------------------------------------
def test_a_valid_svid_gives_the_spiffe_id_as_identity():
    assert auth().authenticate(svid()) == AGENT


def test_ec_keys_work_too():
    k, jwk = make_key("e1", "ec")
    token = svid(key=k, kid="e1", alg="ES256")
    assert auth({"keys": [jwk]}).authenticate(token) == AGENT


@pytest.mark.parametrize(
    "token",
    [
        svid(aud="someone-else"),  # wrong audience: a token minted for another service
        svid(exp=time.time() - 600),  # expired
        svid(sub="spiffe://evil.org/ns/kubeops/sa/kubeops-agent"),  # other trust domain
        svid(sub="kubeops-agent"),  # not a SPIFFE ID
        svid(kid="unknown"),  # kid not in the bundle
        svid(key=make_key("k1")[0]),  # right kid, signed by a different key (forgery)
        jwt.encode(  # alg "none": an unsigned token
            {"sub": AGENT, "aud": AUD, "exp": int(time.time()) + 300},
            None,  # type: ignore[arg-type]
            algorithm="none",
        ),
        "not-a-jwt",
        "",
    ],
)
def test_bad_tokens_are_refused(token):
    assert auth().authenticate(token) is None


def test_a_token_without_exp_is_refused():
    t = jwt.encode({"sub": AGENT, "aud": AUD}, KEY, algorithm="RS256", headers={"kid": "k1"})
    assert auth().authenticate(t) is None


def test_hmac_key_confusion_is_refused():
    # Classic attack: sign with HS256 using the PUBLIC key as the HMAC secret. The token is built by hand
    # because the JWT library itself refuses to create it.
    import base64
    import hashlib
    import hmac

    from cryptography.hazmat.primitives import serialization

    def b64(raw: bytes) -> bytes:
        return base64.urlsafe_b64encode(raw).rstrip(b"=")

    public_pem = KEY.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    head = b64(json.dumps({"alg": "HS256", "typ": "JWT", "kid": "k1"}).encode())
    body = b64(json.dumps({"sub": AGENT, "aud": AUD, "exp": int(time.time()) + 300}).encode())
    sig = b64(hmac.new(public_pem, head + b"." + body, hashlib.sha256).digest())
    assert auth().authenticate((head + b"." + body + b"." + sig).decode()) is None


def test_a_none_token_is_refused():
    assert auth().authenticate(None) is None


def test_bundle_rotation_is_picked_up_from_the_file(tmp_path):
    f = tmp_path / "bundle.json"
    f.write_text(json.dumps({"keys": [JWK]}))
    a = SpiffeJwtAuth.from_bundle_file(TD, AUD, str(f))
    assert a.authenticate(svid()) == AGENT
    k2, jwk2 = make_key("k2")
    new = svid(key=k2, kid="k2")
    assert a.authenticate(new) is None  # not trusted yet
    f.write_text(json.dumps({"keys": [JWK, jwk2]}))
    time.sleep(0.01)
    assert a.authenticate(new) == AGENT  # rotated bundle trusted without a restart


def test_a_missing_or_corrupt_bundle_fails_closed(tmp_path):
    a = SpiffeJwtAuth.from_bundle_file(TD, AUD, str(tmp_path / "nope.json"))
    assert a.authenticate(svid()) is None
    (tmp_path / "bad.json").write_text("{not json")
    assert (
        SpiffeJwtAuth.from_bundle_file(TD, AUD, str(tmp_path / "bad.json")).authenticate(svid())
        is None
    )


def test_env_wiring_needs_all_settings(tmp_path):
    with pytest.raises(RuntimeError, match="MCP_SPIFFE_TRUST_DOMAIN"):
        authenticator_from_env({"MCP_AUTH": "spiffe"})
    f = tmp_path / "b.json"
    f.write_text(json.dumps({"keys": [JWK]}))
    a = authenticator_from_env(
        {
            "MCP_AUTH": "spiffe",
            "MCP_SPIFFE_TRUST_DOMAIN": TD,
            "MCP_SPIFFE_AUDIENCE": AUD,
            "MCP_SPIFFE_BUNDLE_FILE": str(f),
        }
    )
    assert a.authenticate(svid()) == AGENT


# ---- gateway policy keyed by SPIFFE ID, critical tools ---------------------------------------------
POLICY = Policy(
    identities={AGENT: {"get_pod"}, f"spiffe://{TD}/ns/dev/sa/*": {"get_pod"}},
    never_allow={"get_secret"},
    critical_tools={"patch_service_selector", "pod_logs"},
    critical_grants={AGENT: {"patch_service_selector"}},
)


def test_only_the_named_id_gets_the_critical_tool():
    assert POLICY.decide(AGENT, "patch_service_selector").allowed
    d = POLICY.decide(DEV, "patch_service_selector")
    assert not d.allowed and "critical" in d.reason


def test_listing_a_critical_tool_under_plain_allow_grants_nothing():
    p = Policy({AGENT: {"patch_service_selector", "get_pod"}}, set(), {"patch_service_selector"})
    assert not p.decide(AGENT, "patch_service_selector").allowed
    assert p.decide(AGENT, "get_pod").allowed


def test_never_allow_beats_a_critical_grant():
    p = Policy(
        {AGENT: set()},
        {"patch_service_selector"},
        {"patch_service_selector"},
        {AGENT: {"patch_service_selector"}},
    )
    assert p.decide(AGENT, "patch_service_selector").reason == "tool is never allowed"


def test_secret_reading_is_denied_to_everyone_including_the_agent():
    for who in (AGENT, DEV, None):
        assert not POLICY.decide(who, "get_secret").allowed


def test_wildcard_matches_one_segment_only_and_exact_wins():
    assert POLICY.decide(DEV, "get_pod").allowed  # developers may read
    assert not POLICY.decide(f"spiffe://{TD}/ns/dev/sa/a/b", "get_pod").allowed  # deeper path
    assert not POLICY.decide(f"spiffe://{TD}/ns/dev/sa/", "get_pod").allowed  # empty segment
    assert not POLICY.decide(
        f"spiffe://{TD}/ns/prod/sa/alice", "get_pod"
    ).allowed  # other namespace
    assert not POLICY.decide("spiffe://evil.org/ns/dev/sa/alice", "get_pod").allowed  # other domain
    assert not POLICY.decide(
        f"spiffe://{TD}/ns/dev/sa/alice", "list_pods"
    ).allowed  # not in their list


def test_unknown_and_missing_identities_are_refused():
    assert POLICY.decide("somebody", "get_pod").reason == "unknown identity"
    assert POLICY.decide(None, "get_pod").reason == "no identity"


def test_the_bundled_executor_policy_grants_the_fix_tool_to_the_agent_only():
    from pathlib import Path

    p = Policy.load(Path(__file__).parents[2] / "gateway" / "executor_policy.yaml")
    assert p.decide("kubeops-agent", "patch_service_selector").allowed
    assert not p.decide("kubeops-mcp", "patch_service_selector").allowed
    assert not p.decide(DEV, "patch_service_selector").allowed


def test_a_denied_critical_call_is_audited_and_never_runs(caplog):
    from auth.context import current_identity

    ran = []

    def patch_service_selector(namespace: str) -> str:
        ran.append(namespace)
        return "patched"

    sink = audit.MemorySink()
    fn = guard(patch_service_selector, POLICY, sink)
    reset = current_identity.set(DEV)
    try:
        with caplog.at_level("WARNING", logger="kubeops.gateway"):
            out = json.loads(fn("lab"))
    finally:
        current_identity.reset(reset)
    assert out["error"] == "denied" and ran == []
    rec = sink.records[-1]
    assert (
        rec["identity"] == DEV
        and rec["tool"] == "patch_service_selector"
        and rec["decision"] == "deny"
    )
    assert any("DENIED critical tool" in r.message and DEV in r.message for r in caplog.records)
