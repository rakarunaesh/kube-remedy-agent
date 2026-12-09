from core.collector import Target, run_source
from core.forensics import analyze_logs, format_findings

OOM_LOGS = """2026-12-09T10:00:01.123Z stdout F starting worker
2026-12-09T10:00:05.000Z stderr F loading 4096 items into cache
Killed process 4123 (python) total-vm:2048000kB
java.lang.OutOfMemoryError: Java heap space
"""


def test_matched_lines_carry_their_line_numbers_and_timestamps():
    scanned, found = analyze_logs(OOM_LOGS)
    assert scanned == 4
    cats = {f.category for f in found}
    assert cats == {"oom_killed"}
    lines = {n for f in found for n, _ts, _t in f.excerpts}
    assert lines == {3, 4}
    text = format_findings(scanned, found)
    assert "[JAVA_OOM_002]" in text and "line 4" in text and "suggests oom_killed" in text


def test_each_signature_maps_to_one_of_our_categories():
    import typing

    from core.forensics.rules import SIGNATURES
    from core.llm_schemas import Category

    allowed = set(typing.get_args(Category))
    assert {s.category for s in SIGNATURES} <= allowed
    assert len({s.rule_id for s in SIGNATURES}) == len(SIGNATURES)


def test_known_failures_are_recognised():
    cases = {
        "dial tcp: lookup db.shop.svc: no such host": "dns_failure",
        "Failed to pull image: manifest unknown": "image_pull",
        "KeyError: 'DB_HOST'": "missing_env_var",
        "panic: runtime error: invalid memory address": "crashloop_app_error",
        "exec format error": "image_arch_mismatch",
        "connect: connection refused": "dependency_down",
        "Readiness probe failed: HTTP probe failed with statuscode: 503": "probe_failure",
    }
    for line, want in cases.items():
        _n, found = analyze_logs(line)
        assert want in {f.category for f in found}, line


def test_a_clean_log_reports_no_signature_and_a_flood_is_bounded():
    assert "no known failure signature" in format_findings(*analyze_logs("all good\nready"))
    _n, found = analyze_logs("\n".join(["OOMKilled"] * 5000))
    assert found[0].count == 5000 and len(found[0].excerpts) == 2


def test_log_signals_collector_reads_previous_logs_then_falls_back():
    class K:
        def pod_logs(self, ns, pod, previous=False, **_):
            if previous:
                raise RuntimeError("previous terminated container not found")
            return "ERROR connect: connection refused"

    name, kind, text, failed = run_source(K(), Target(namespace="shop", pod="web-1"), "log_signals")
    assert (name, kind, failed) == ("log_signals", "signals", False)
    assert "dependency_down" in text and "line 1" in text
