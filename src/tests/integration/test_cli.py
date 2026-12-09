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
            headers={"X-API-Key": settings.api_key},
        )
        return r.status_code, r.json()

    return call


def run(api, *argv):
    return main(list(argv), api=api)


def test_investigate_shows_causes_and_a_fix_to_run_by_hand(api, capsys):
    assert run(api, "investigate", "boutique-app/cart-abc", "--timeout", "5") == 0
    out = capsys.readouterr().out
    assert "rca_only" in out and "ROOT CAUSE" in out
    assert "RECOMMENDED FIX - not applied; you run it" in out
    assert "kubectl set resources deployment/cart-abc -n boutique-app" in out
    assert (
        "> collecting evidence (read-only tools)" in out and "> ranking root causes" in out
    )  # live steps
    assert run(api, "show", "inc-0001", "--audit") == 0
    assert "report_rca_only" in capsys.readouterr().out


def test_there_is_no_approve_or_reject_command(api):
    for verb in ("approve", "reject"):
        with pytest.raises(SystemExit):
            run(api, verb, "inc-0001")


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
    assert "On-call handoff" in out and "rca_only" in out and "kubeops show inc-" in out


def test_scan_without_a_cluster_reader_fails_with_the_reason(api, capsys):
    assert run(api, "scan", "boutique-app") != 0
    seen = capsys.readouterr()
    assert "BACKEND=live" in seen.out + seen.err


def test_pasted_logs_are_sent_with_the_investigation_request(api, tmp_path):
    f = tmp_path / "app.log"
    f.write_text("2026-12-09T10:00:00Z ERROR dial tcp: lookup db.shop.svc: no such host\n")
    sent = []

    def spy(method, path, body=None):
        sent.append((method, path, body))
        return api(method, path, body)

    assert run(spy, "investigate", "boutique-app/cart-abc", "--logs", str(f), "--timeout", "5") == 0
    post = next(b for m, p, b in sent if m == "POST")
    assert "no such host" in post["logs"]


def test_a_missing_logs_file_is_refused_before_anything_starts(api, capsys):
    assert run(api, "investigate", "boutique-app/cart-abc", "--logs", "/no/such/file") == 1
    assert "cannot read logs" in capsys.readouterr().err


def test_a_kubectl_style_target_gets_a_hint_not_a_wasted_run(api, capsys):
    assert run(api, "investigate", "deployment.apps/redis-cart") == 1
    err = capsys.readouterr().err
    assert "resource kind, not a namespace" in err and "boutique-app/redis-cart" in err
    assert run(api, "investigate", "pod/web-1") == 1


def test_a_deployment_with_no_pods_can_be_investigated(api, capsys):
    assert run(api, "investigate", "boutique-app/redis-cart", "--deployment", "--timeout", "5") == 0
    assert "redis-cart" in capsys.readouterr().out
    code, inc = api("GET", "/incidents/inc-0001")
    assert code == 200 and inc["status"] == "rca_only"
