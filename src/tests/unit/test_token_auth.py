"""TokenReview auth and token files."""

import pytest

from auth.base import authenticator_from_env, file_token
from auth.tokenreview import TokenReviewAuth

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
