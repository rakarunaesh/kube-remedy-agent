"""TokenReview auth, signed approvals, the executor's refusals, and remediation with rollback."""

import json

import pytest

from auth.base import authenticator_from_env, file_token
from auth.tokenreview import TokenReviewAuth
from core.approval_token import NonceCache, sign, verify
from core.grounding import action_hash, check_grounding
from core.remediation import make_check_health, make_execute, parse_selector
from mcp_server.k8s.executor import ServiceExecutor, make_write_kubectl

pytestmark = pytest.mark.unit


# ---- TokenReview -----------------------------------------------------------------------------
def _review(
    authenticated=True, user="system:serviceaccount:kubeops:kubeops-agent", aud=("kubeops-mcp",)
):
    calls = []

    def post(body):
        calls.append(body)
        return {
            "status": {
                "authenticated": authenticated,
                "user": {"username": user},
                "audiences": list(aud),
            }
        }

    return post, calls


def test_tokenreview_returns_serviceaccount_name_and_asks_for_the_audience():
    post, calls = _review()
    auth = TokenReviewAuth("kubeops-mcp", post)
    assert auth.authenticate("tok") == "kubeops-agent"
    assert calls[0]["spec"]["audiences"] == ["kubeops-mcp"]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"authenticated": False},
        {"aud": ("other",)},  # token minted for another audience
        {"user": "kubernetes-admin"},  # not a ServiceAccount
        {"user": "system:serviceaccount:evil:kubeops-agent"},  # namespace not allowed
    ],
)
def test_tokenreview_refuses(kwargs):
    post, _ = _review(**kwargs)
    assert (
        TokenReviewAuth("kubeops-mcp", post, allowed_namespaces={"kubeops"}).authenticate("t")
        is None
    )


def test_tokenreview_fails_closed_and_caches():
    def boom(_):
        raise OSError("api down")

    assert TokenReviewAuth("a", boom).authenticate("t") is None
    assert TokenReviewAuth("a", _review()[0]).authenticate(None) is None
    post, calls = _review()
    now = [0.0]
    auth = TokenReviewAuth("kubeops-mcp", post, cache_seconds=30, clock=lambda: now[0])
    auth.authenticate("t")
    auth.authenticate("t")
    assert len(calls) == 1
    now[0] = 31
    auth.authenticate("t")
    assert len(calls) == 2


def test_authenticator_from_env(tmp_path):
    assert authenticator_from_env({}) is None
    assert (
        authenticator_from_env({"MCP_TOKENS": "a=kubeops-agent"}).authenticate("a")
        == "kubeops-agent"
    )
    assert isinstance(authenticator_from_env({"MCP_AUTH": "tokenreview"}), TokenReviewAuth)
    f = tmp_path / "t"
    f.write_text("abc\n")
    assert file_token(str(f))() == "abc"
    assert file_token(str(tmp_path / "missing"))() is None


# ---- signed approval -------------------------------------------------------------------------
def test_approval_token_binds_hash_expiry_and_secret():
    s = sign("k", "h1", "n1", now=1000)
    ok = lambda **o: verify(
        "k", o.get("h", "h1"), s["issued_at"], "n1", s["approval_token"], now=o.get("now", 1000)
    )
    assert ok() is None
    assert ok(h="h2") == "bad approval token"
    assert ok(now=1000 + 301) == "approval token expired"
    assert (
        verify("other", "h1", s["issued_at"], "n1", s["approval_token"], now=1000)
        == "bad approval token"
    )
    c = NonceCache()
    assert c.use("x") and not c.use("x")


# ---- executor --------------------------------------------------------------------------------
class FakeWriteKubectl:
    def __init__(self, selector):
        self.selector = selector
        self.patches = []

    def __call__(self, args):
        if args[0] == "get":
            return json.dumps({"spec": {"selector": self.selector}})
        self.patches.append(args)
        return "patched"


def _call(ex, params, secret="s3", nonce="n1", **over):
    token = sign(secret, action_hash(params), nonce)
    args = {**params, "expected_selector": params["expected_selector"], **token, **over}
    return json.loads(ex.patch_service_selector(**args))


P = {
    "namespace": "boutique-lab",
    "service": "web",
    "selector": {"app": "web"},
    "expected_selector": {"app": "wbe"},
}


def test_executor_patches_once_with_json_patch_on_a_service():
    k = FakeWriteKubectl({"app": "wbe"})
    ex = ServiceExecutor("s3", k, {"boutique-lab"})
    assert _call(ex, P)["ok"] is True
    assert k.patches[0][:3] == ["patch", "service", "web"] and "--type=json" in k.patches[0]
    assert _call(ex, P)["message"] == "approval already used"  # replay refused


def test_executor_refuses_bad_signature_stale_state_and_other_namespace():
    k = FakeWriteKubectl({"app": "wbe"})
    ex = ServiceExecutor("s3", k, {"boutique-lab"})
    assert _call(ex, P, secret="wrong")["error"] == "unauthorized"
    tampered = {**P, "selector": {"app": "evil"}}
    token = sign("s3", action_hash(P), "n2")  # signed for P, sent with different params
    out = json.loads(ex.patch_service_selector(**{**tampered, **token}))
    assert out["error"] == "unauthorized"
    k.selector = {"app": "changed-since"}
    assert _call(ex, P, nonce="n3")["error"] == "stale"
    assert k.patches == []
    with pytest.raises(ValueError):
        _call(
            ex, {**P, "namespace": "boutique-app"}, nonce="n4"
        )  # NamespaceNotAllowed is a ValueError
    with pytest.raises(ValueError):
        _call(ex, {**P, "selector": {}}, nonce="n5")


def test_executor_requires_a_secret_and_kubectl_only_spells_service_get_and_patch():
    with pytest.raises(ValueError):
        ServiceExecutor("", FakeWriteKubectl({}))
    run = make_write_kubectl()
    for bad in (
        ["delete", "service", "x"],
        ["patch", "deployment", "x", "--type=json"],
        ["patch", "service", "x"],
        [],
    ):
        with pytest.raises(ValueError):
            run(bad)


# ---- remediation -----------------------------------------------------------------------------
class Reader:
    def __init__(self, pods=1, ready=1):
        self.pods, self.ready = pods, ready

    def get_service(self, ns, n):
        return json.dumps({"selector": {"app": "wbe"}})

    def list_pods(self, ns, sel=""):
        return json.dumps({"count": self.pods, "pods": []})

    def list_endpointslices(self, ns, svc):
        return json.dumps({"ready_endpoints": self.ready})


class Exec:
    def __init__(self, ok=True):
        self.calls, self.ok = [], ok

    def patch_service_selector(self, ns, svc, sel, expected):
        self.calls.append((sel, expected))
        return {
            "ok": self.ok,
            "previous_selector": expected,
            "message": "" if self.ok else "denied",
        }


ACTION = {
    "id": "patch_service_selector",
    "params": {"namespace": "boutique-lab", "service": "web", "selector": "app=web"},
}


def test_execute_then_healthy():
    rec, ex = {}, Exec()
    assert make_execute(Reader(), ex, rec)(ACTION)["ok"] is True
    assert ex.calls == [({"app": "web"}, {"app": "wbe"})]
    assert make_check_health(Reader(), ex, rec)({})["healthy"] is True


def test_execute_refuses_a_selector_that_matches_no_pod_and_other_actions():
    ex = Exec()
    assert make_execute(Reader(pods=0), ex, {})(ACTION)["ok"] is False and ex.calls == []
    assert make_execute(Reader(), ex, {})({"id": "scale", "params": {}})["ok"] is False


def test_unhealthy_after_patch_rolls_back():
    rec, ex = {}, Exec()
    make_execute(Reader(), ex, rec)(ACTION)
    v = make_check_health(Reader(ready=0), ex, rec)({})
    assert v["healthy"] is False and v["rolled_back"] is True
    assert ex.calls[-1] == ({"app": "wbe"}, {"app": "web"})  # previous restored


def test_parse_selector_and_grounding_of_labels():
    assert parse_selector("a=b, c=d") == {"a": "b", "c": "d"}
    for bad in ("", "a", "a=", "=b"):
        with pytest.raises(ValueError):
            parse_selector(bad)
    state = {
        "evidence": [
            {"id": "e1", "source": "k8s", "summary": "pod labels app=web; selector app=wbe"}
        ],
        "causes": [{"cause": "x", "evidence_refs": ["e1"]}],
        "proposal": {"action": ACTION, "citations": ["e1"]},
        "alert": {"labels": {"namespace": "boutique-lab"}},
    }
    assert check_grounding(state) == []
    state["proposal"] = {
        "action": {**ACTION, "params": {**ACTION["params"], "selector": "app=invented"}},
        "citations": ["e1"],
    }
    assert any("does not appear" in p for p in check_grounding(state))
