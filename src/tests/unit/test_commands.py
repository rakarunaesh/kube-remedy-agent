"""The agent only recommends. These pin what a recommended command can and cannot say."""

import pytest

from core.commands import ACTION_FITS, check_command, render
from core.grounding import check_grounding

EVID = [
    {
        "id": "ev-1",
        "source": "pod",
        "summary": "web OOMKilled; Service web selector app=wbe, pods app=web",
    }
]


def state(action_id, params, category="oom_killed", ns="shop"):
    return {
        "alert": {"labels": {"namespace": ns, "pod": "web-7d9f-abcde"}},
        "causes": [{"category": category, "evidence_refs": ["ev-1"]}],
        "evidence": EVID,
        "citations": [],
        "proposal": {
            "action": {"id": action_id, "params": {"namespace": "shop", **params}},
            "citations": ["ev-1"],
        },
    }


def test_exact_text_for_each_fix_kind():
    cases = {
        ("set_resources", "deployment=web memory_limit=512Mi"): (
            "kubectl set resources deployment/web -n shop --limits=memory=512Mi"
        ),
        ("rollout_restart", "deployment=web"): "kubectl rollout restart deployment/web -n shop",
        ("rollout_undo", "deployment=web"): "kubectl rollout undo deployment/web -n shop",
        ("scale", "deployment=web replicas=3"): "kubectl scale deployment/web -n shop --replicas=3",
    }
    for (aid, kv), want in cases.items():
        params = dict(p.split("=") for p in kv.split())
        assert render({"id": aid, "params": {"namespace": "shop", **params}})["commands"] == [want]


def test_selector_patch_is_json_and_quoted():
    out = render(
        {
            "id": "patch_service_selector",
            "params": {"namespace": "shop", "service": "web", "selector": "app=web"},
        }
    )
    patch = """'[{"op": "replace", "path": "/spec/selector", "value": {"app": "web"}}]'"""
    assert out["commands"] == [f"kubectl patch service web -n shop --type=json -p {patch}"]
    assert out["verify"][0].startswith("kubectl get endpointslices -n shop")


def test_no_action_and_manual_render_nothing():
    for aid in ("no_action", "manual"):
        assert render({"id": aid, "params": {}}) == {"commands": [], "verify": []}


@pytest.mark.parametrize(
    "name", ["web; rm -rf /", "web$(id)", "web`id`", "web && x", "WEB", "web --force", "-A", ""]
)
def test_injected_names_are_refused(name):
    problems = check_command(state("set_resources", {"deployment": name, "memory_limit": "512Mi"}))
    assert problems


def test_other_namespaces_and_bad_quantities_are_refused():
    s = state("set_resources", {"deployment": "web", "memory_limit": "512Mi"})
    s["proposal"]["action"]["params"]["namespace"] = "kube-system"
    assert any("namespace" in p for p in check_command(s))
    for bad in ("512Mi; id", "-1", "lots", "0", "1e9"):
        assert check_command(state("set_resources", {"deployment": "web", "memory_limit": bad}))


def test_replicas_are_bounded():
    for bad in ("0", "-1", "51", "x", "2;id"):
        assert check_command(
            state("scale", {"deployment": "web", "replicas": bad}, "hpa_misconfigured")
        )
    assert not check_command(
        state("scale", {"deployment": "web", "replicas": "5"}, "hpa_misconfigured")
    )


def test_a_restart_is_not_recommended_for_a_cause_it_cannot_fix():
    for cat in ("oom_killed", "image_pull", "missing_env_var"):
        assert "rollout_restart" not in {a for a, c in ACTION_FITS.items() if cat in c}
        assert any(
            "does not fix" in p
            for p in check_command(state("rollout_restart", {"deployment": "web"}, cat))
        )


def test_the_target_must_appear_in_the_alert_or_evidence():
    problems = check_command(state("set_resources", {"deployment": "ghost", "memory_limit": "1Gi"}))
    assert any("does not appear" in p for p in problems)


def test_selector_labels_must_come_from_the_evidence():
    ok = state(
        "patch_service_selector",
        {"service": "web", "selector": "app=web"},
        "service_selector_mismatch",
    )
    assert check_command(ok) == []
    bad = state(
        "patch_service_selector",
        {"service": "web", "selector": "app=invented"},
        "service_selector_mismatch",
    )
    assert any("does not appear" in p for p in check_command(bad))


def test_grounding_runs_the_command_check_and_no_verb_can_be_destructive():
    s = state("delete_resource", {"deployment": "web"})
    assert any("not a known action" in p for p in check_grounding(s))
    for aid in (
        "rollout_restart",
        "rollout_undo",
        "scale",
        "set_resources",
        "patch_service_selector",
    ):
        cmd = render(
            {
                "id": aid,
                "params": {
                    "namespace": "shop",
                    "deployment": "web",
                    "service": "web",
                    "selector": "app=web",
                    "replicas": "2",
                    "memory_limit": "1Gi",
                },
            }
        )["commands"][0]
        assert not any(w in cmd for w in (" delete", " exec", "--force", " -A", "--all-namespaces"))
