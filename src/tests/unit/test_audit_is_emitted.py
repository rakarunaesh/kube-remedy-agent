"""The audit trail must actually reach the log. It was silently dropped before logging was configured."""

import json
import logging
import subprocess
import sys
from pathlib import Path

from gateway import audit

SRC = str(Path(__file__).parents[2])


def test_a_fresh_process_drops_the_record_until_logging_is_configured_then_emits_it():
    code = (
        "import sys\n"
        "from gateway import audit\n"
        "audit.LogSink().write(audit.record('a','get_pod',{},True,'ok'))\n"  # before: dropped
        "audit.configure_logging()\n"
        "audit.LogSink().write(audit.record('kubeops-agent','get_pod',{},True,'ok'))\n"
    )
    r = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        env={"PYTHONPATH": SRC, "PATH": ""},
        check=True,
    )
    lines = [x for x in r.stderr.splitlines() if "kubeops.gateway.audit" in x]
    assert len(lines) == 1, r.stderr  # only the record written AFTER configuring
    rec = json.loads(lines[0].split("kubeops.gateway.audit ", 1)[1])
    assert (
        rec["identity"] == "kubeops-agent"
        and rec["tool"] == "get_pod"
        and rec["decision"] == "allow"
    )


def test_configure_logging_is_idempotent_and_leaves_the_root_logger_alone():
    root_before = list(logging.getLogger().handlers)
    audit.configure_logging()
    audit.configure_logging()
    mine = [h for h in logging.getLogger("kubeops").handlers if getattr(h, "_kubeops", False)]
    assert len(mine) == 1 and logging.getLogger().handlers == root_before
    assert logging.getLogger("kubeops.gateway.audit").isEnabledFor(logging.INFO)


def test_both_server_entry_points_configure_logging():
    for f in ("server.py", "executor_server.py"):
        text = (Path(SRC) / "mcp_server" / "k8s" / f).read_text()
        assert "audit.configure_logging()" in text, f
