import pytest
from fastapi.testclient import TestClient

from cli.main import main
from core.config import settings


@pytest.fixture
def api(client: TestClient):
    def call(method, path, body=None):
        r = client.request(
            method,
            path,
            json=body,
            headers={"X-API-Key": settings.api_key, "X-Approver": "tester"},
        )
        return r.status_code, r.json()

    return call


def run(api, *argv):
    return main(list(argv), api=api)


def test_investigate_shows_causes_and_a_hash_then_approve_resolves(api, capsys):
    assert run(api, "investigate", "boutique-app/cart-abc", "--timeout", "5") == 0
    out = capsys.readouterr().out
    assert "awaiting_approval" in out and "ROOT CAUSE" in out
    h = out.split("action_hash: ")[1].split()[0]

    assert run(api, "approve", "inc-0001", "--hash", h) == 0
    assert run(api, "show", "inc-0001", "--audit") == 0
    out = capsys.readouterr().out
    assert "resolved" in out and "tester" in out  # approver identity reaches the audit trail


def test_wrong_hash_never_executes(api, capsys):
    run(api, "investigate", "boutique-app/cart-abc")
    run(api, "approve", "inc-0001", "--hash", "deadbeef")
    capsys.readouterr()
    run(api, "show", "inc-0001")
    assert "escalated" in capsys.readouterr().out


def test_double_approve_is_refused_by_the_server(api, capsys):
    run(api, "investigate", "boutique-app/cart-abc")
    out = capsys.readouterr().out
    h = out.split("action_hash: ")[1].split()[0]
    assert run(api, "approve", "inc-0001", "--hash", h) == 0
    assert run(api, "approve", "inc-0001", "--hash", h) == 1
    assert "409" in capsys.readouterr().err


def test_reject_with_guidance_replans(api, capsys):
    run(api, "investigate", "boutique-app/cart-abc")
    assert run(api, "reject", "inc-0001", "--guidance", "do not restart, check config") == 0
    assert "re-planning" in capsys.readouterr().out


def test_bad_target_and_unknown_incident(api, capsys):
    assert run(api, "investigate", "no-slash") == 1
    assert run(api, "show", "inc-9999") == 1
    assert run(api, "incidents") == 0


def test_investigate_rejects_malicious_names(client: TestClient):
    r = client.post(
        "/incidents/investigate",
        json={"namespace": "x; rm -rf /", "pod": "p"},
        headers={"X-API-Key": settings.api_key},
    )
    assert r.status_code == 422


def test_investigate_requires_api_key(client: TestClient):
    r = client.post("/incidents/investigate", json={"namespace": "a", "pod": "b"})
    assert r.status_code == 401


def test_stats_and_handoff_commands_print_reports_from_the_server(api, capsys):
    assert run(api, "stats", "--days", "3") == 0
    assert "Incidents over the last 3 days" in capsys.readouterr().out
    run(api, "investigate", "boutique-app/cart-abc", "--timeout", "5")
    capsys.readouterr()
    assert run(api, "handoff") == 0
    out = capsys.readouterr().out
    assert "On-call handoff" in out and "awaiting_approval" in out and "kubeops show inc-" in out


def test_scan_without_a_cluster_reader_fails_with_the_reason(api, capsys):
    assert run(api, "scan", "boutique-app") != 0
    seen = capsys.readouterr()
    assert "BACKEND=live" in seen.out + seen.err
