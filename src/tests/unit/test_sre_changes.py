"""What changed recently: rollouts from ReplicaSet revisions, new workloads, scaling and warnings."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from core.sre.changes import recent_changes
from core.sre.common import ScanError

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


def ts(hours_ago):
    return (NOW - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


class Reader:
    def __init__(self, workloads, replicasets=None, events="no events", fail_rs=False):
        self.w, self.rs, self.events, self.fail_rs = workloads, replicasets or {}, events, fail_rs

    def list_workloads(self, ns):
        if isinstance(self.w, Exception):
            raise self.w
        return json.dumps({"workloads": self.w})

    def list_replicasets(self, ns, dep):
        if self.fail_rs:
            raise RuntimeError("rs boom")
        return json.dumps(self.rs.get(dep, []))

    def namespace_events(self, ns, limit=50, uid=""):
        return self.events


def rs(rev, image, hours_ago):
    return {"name": f"web-{rev}", "revision": str(rev), "created": ts(hours_ago), "images": [image]}


DEP = {"kind": "Deployment", "name": "web", "created": ts(100)}


def test_a_new_image_shows_as_a_rollout_with_old_and_new_image():
    r = Reader([DEP], {"web": [rs(1, "web:1", 100), rs(2, "web:2", 2)]})
    out = recent_changes(r, "shop", 24, NOW)
    assert [c["kind"] for c in out["changes"]] == ["rollout"]
    assert "revision 2: image web:1 -> web:2" in out["changes"][0]["summary"]


def test_same_image_new_revision_is_called_a_template_or_config_change():
    r = Reader([DEP], {"web": [rs(1, "web:1", 100), rs(2, "web:1", 1)]})
    assert "same image" in recent_changes(r, "shop", 24, NOW)["changes"][0]["summary"]


def test_old_revisions_outside_the_window_are_not_listed():
    r = Reader([DEP], {"web": [rs(1, "web:1", 100), rs(2, "web:2", 50)]})
    assert recent_changes(r, "shop", 24, NOW)["changes"] == []


def test_a_brand_new_deployment_and_new_statefulset_are_listed():
    r = Reader(
        [
            {"kind": "Deployment", "name": "web", "created": ts(1)},
            {"kind": "StatefulSet", "name": "db", "created": ts(2)},
        ],
        {"web": [rs(1, "web:1", 1)]},
    )
    kinds = {c["resource"]: c["summary"] for c in recent_changes(r, "shop", 24, NOW)["changes"]}
    assert "created" in kinds["Deployment web"] and kinds["StatefulSet db"] == "StatefulSet created"


def test_scaling_and_warning_events_in_the_window_only():
    ev = "\n".join(
        [
            f"{ts(1)} Normal ScalingReplicaSet Deployment/web: Scaled up replica set web-2 to 3",
            f"{ts(1)} Normal Pulled Pod/web-2: image present",
            f"{ts(2)} Warning BackOff Pod/web-2: Back-off restarting failed container",
            f"{ts(40)} Warning BackOff Pod/old: too old to matter",
            "? Warning Odd Pod/x: no timestamp",
        ]
    )
    out = recent_changes(Reader([], events=ev), "shop", 24, NOW)
    assert [(c["kind"], c["resource"]) for c in out["changes"]] == [
        ("scale", "Deployment/web"),
        ("warning", "Pod/web-2"),
    ]


def test_changes_are_newest_first_with_iso_times():
    r = Reader([DEP], {"web": [rs(1, "web:1", 100), rs(2, "web:2", 5), rs(3, "web:3", 1)]})
    times = [c["time"] for c in recent_changes(r, "shop", 24, NOW)["changes"]]
    assert times == sorted(times, reverse=True) and times[0].endswith("+00:00")


def test_one_deployment_failing_is_reported_and_does_not_hide_the_rest():
    out = recent_changes(Reader([DEP], fail_rs=True), "shop", 24, NOW)
    assert out["changes"] == [] and out["skipped"][0]["check"] == "Deployment web"


def test_an_unreadable_namespace_is_an_error():
    with pytest.raises(ScanError):
        recent_changes(Reader(ValueError("invalid namespace")), "Bad NS", 24, NOW)


def test_the_limits_of_what_can_be_seen_are_always_stated():
    out = recent_changes(Reader([]), "shop", 24, NOW)
    assert any("ConfigMap" in x for x in out["limits"]) and any(
        "StatefulSet" in x for x in out["limits"]
    )
