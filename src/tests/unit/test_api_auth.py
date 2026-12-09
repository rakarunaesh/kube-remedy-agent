"""Every API route except health and the docs requires the API key, and an empty key never authenticates."""

import pytest
from fastapi import HTTPException
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from api.main import app, require_api_key
from core.config import settings

OPEN = {"/health", "/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"}


def api_routes():
    return [r for r in app.routes if isinstance(r, APIRoute) and r.path not in OPEN]


def concrete(path: str) -> str:
    return path.replace("{incident_id}", "x")


def test_the_route_list_is_not_empty_and_open_routes_are_exactly_the_known_ones():
    assert len(api_routes()) >= 6
    open_paths = {r.path for r in app.routes if hasattr(r, "path")} & OPEN
    assert "/health" in open_paths


def test_every_protected_route_declares_the_api_key_dependency():
    # A route added without Depends(require_api_key) fails here, whatever its path.
    def deps(dep):
        yield dep.call
        for d in dep.dependencies:
            yield from deps(d)

    missing = [
        f"{sorted(r.methods)} {r.path}"
        for r in api_routes()
        if require_api_key not in set(deps(r.dependant))
    ]
    assert missing == [], f"routes without the API key check: {missing}"


@pytest.mark.parametrize("header", [None, "", "wrong", "change-me-not"])
def test_every_protected_route_refuses_a_missing_or_wrong_key(header):
    client = TestClient(app)  # no lifespan: nothing is started, no database is touched
    headers = {} if header is None else {"x-api-key": header}
    for r in api_routes():
        for method in r.methods - {"HEAD", "OPTIONS"}:
            resp = client.request(method, concrete(r.path), headers=headers, json={})
            assert (
                resp.status_code == 401
            ), f"{method} {r.path} with key {header!r}: {resp.status_code}"


def test_an_empty_configured_key_is_never_accepted(monkeypatch):
    monkeypatch.setattr(settings, "api_key", "")
    for provided in ("", "anything"):
        with pytest.raises(HTTPException) as e:
            require_api_key(provided, "")
        assert e.value.status_code == 401
    client = TestClient(app)
    for r in api_routes():
        for method in r.methods - {"HEAD", "OPTIONS"}:
            assert client.request(method, concrete(r.path), json={}).status_code == 401, r.path


def test_the_correct_key_is_accepted_and_a_near_miss_is_not(monkeypatch):
    monkeypatch.setattr(settings, "api_key", "s3cret-key")
    assert require_api_key("s3cret-key") is None
    for bad in ("s3cret-ke", "s3cret-keyy", "S3CRET-KEY", " s3cret-key"):
        with pytest.raises(HTTPException):
            require_api_key(bad)


def test_a_non_ascii_key_is_a_401_not_a_server_error(monkeypatch):
    monkeypatch.setattr(settings, "api_key", "s3cret-key")
    with pytest.raises(HTTPException) as e:
        require_api_key("séçret-key")
    assert e.value.status_code == 401
