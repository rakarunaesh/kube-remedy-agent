import asyncio
import json

import pytest

from mcp_server.docker.server import build_server
from mcp_server.docker.tools import DockerTools, make_docker

INSPECT = [
    {
        "Config": {"Image": "shop/cart:1", "Env": ["REDIS_ADDR=redis:6379", "DB_PASSWORD=hunter2"]},
        "State": {
            "Status": "exited",
            "Running": False,
            "Restarting": False,
            "ExitCode": 137,
            "OOMKilled": True,
            "Health": {"Status": "unhealthy", "Log": [{"Output": "curl: (7) refused"}]},
        },
        "RestartCount": 4,
        "HostConfig": {"Memory": 20971520, "RestartPolicy": {"Name": "always"}},
    }
]
PS = json.dumps({"Names": "cart", "Image": "shop/cart:1", "Status": "Exited (137) 1 minute ago"})
EVENTS = "\n".join(
    [
        json.dumps({"time": 1, "Action": "start", "Actor": {"Attributes": {}}}),
        json.dumps({"time": 2, "Action": "die", "Actor": {"Attributes": {"exitCode": "137"}}}),
    ]
)


class FakeDocker:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def __call__(self, args: list[str]) -> str:
        self.calls.append(args)
        verb = args[0]
        if verb == "inspect":
            return json.dumps(INSPECT)
        if verb == "ps":
            return PS
        if verb == "events":
            return EVENTS
        return "line1\nline2"


def test_inspect_is_compact_and_never_returns_env_values():
    out = DockerTools(FakeDocker()).inspect_container("cart")
    data = json.loads(out)
    assert data["oomKilled"] is True and data["exitCode"] == 137
    assert data["restartCount"] == 4 and data["health"] == "unhealthy"
    assert data["envNames"] == ["DB_PASSWORD", "REDIS_ADDR"]
    assert "hunter2" not in out


def test_list_filters_by_compose_project():
    d = FakeDocker()
    out = DockerTools(d).list_containers("shop")
    assert "cart" in out and "Exited (137)" in out
    assert "label=com.docker.compose.project=shop" in d.calls[0]


def test_events_summarise_exit_code():
    out = DockerTools(FakeDocker()).container_events("cart", "30m")
    assert "die exitCode=137" in out


def test_logs_tail_is_clamped():
    d = FakeDocker()
    DockerTools(d).container_logs("cart", tail=99999)
    assert "500" in d.calls[0]


@pytest.mark.parametrize("bad", ["cart; rm -rf /", "-v", "a b", "", "../x", "$(id)"])
def test_names_are_validated(bad):
    with pytest.raises(ValueError):
        DockerTools(FakeDocker()).inspect_container(bad)


def test_since_is_validated():
    with pytest.raises(ValueError):
        DockerTools(FakeDocker()).container_events("cart", "1h --all")


@pytest.mark.parametrize("verb", ["run", "exec", "rm", "kill", "restart", "compose", "cp"])
def test_write_verbs_are_refused(verb):
    with pytest.raises(ValueError):
        make_docker()([verb, "x"])


def test_server_registers_only_read_tools():
    tools = asyncio.run(build_server(DockerTools(FakeDocker())).list_tools())
    assert {t.name for t in tools} == {
        "list_containers",
        "inspect_container",
        "container_logs",
        "container_stats",
        "container_events",
    }
