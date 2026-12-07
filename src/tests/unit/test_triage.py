import pytest

from core.collector import COLLECTORS
from core.triage import GENERIC, load_playbooks, triage

BOOKS = load_playbooks()


@pytest.mark.parametrize(
    ("alertname", "playbook"),
    [
        ("ContainerOOMKilled", "oom"),
        ("ImagePullFailing", "image_pull"),
        ("CrashLoopFast", "crashloop"),
        ("KubePodCrashLooping", "crashloop"),
        ("ContainerConfigError", "config_error"),
        ("PodNotReadyFast", "probe_failure"),
        ("KubePodNotReady", "probe_failure"),
        ("PodUnschedulable", "unschedulable"),
        ("DeploymentNoAvailableReplicas", "no_replicas"),
    ],
)
def test_starter_alerts_map_to_playbooks(alertname, playbook):
    assert triage({"labels": {"alertname": alertname}}, BOOKS) == playbook


def test_unknown_alert_falls_back_to_generic():
    assert triage({"labels": {"alertname": "SomethingNew"}}, BOOKS) == GENERIC
    assert triage({}, BOOKS) == GENERIC


def test_every_playbook_only_uses_real_collectors():
    for pb in BOOKS.values():
        assert set(pb.collect) <= set(COLLECTORS), pb.name


def test_duplicate_alertname_across_playbooks_is_rejected(tmp_path):
    for name in ("a", "b", "generic"):
        names = "[X]" if name != "generic" else "[]"
        (tmp_path / f"{name}.yaml").write_text(
            f"name: {name}\nmatch: {{alertnames: {names}}}\ncollect: [pod]\n"
        )
    with pytest.raises(ValueError, match="both"):
        load_playbooks(tmp_path)


def test_generic_playbook_is_required(tmp_path):
    (tmp_path / "a.yaml").write_text("name: a\nmatch: {alertnames: [X]}\ncollect: [pod]\n")
    with pytest.raises(ValueError, match="generic"):
        load_playbooks(tmp_path)
