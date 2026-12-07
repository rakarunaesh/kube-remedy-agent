"""Read-only Docker tools. The only way to reach the host is `docker <read verb> ...`.

Safety: no shell, verbs allowlisted (no run/exec/rm/kill/compose), every name validated, env var
VALUES are never returned (names only). There is deliberately no write tool in this module; write
actions live behind policy + approval and a separate executor (Week 5).

Run the docker CLI against a docker-socket-proxy (read endpoints only) rather than the raw
/var/run/docker.sock, which is root-equivalent on the host.
"""

import json
import re
import subprocess
from collections.abc import Callable

READ_VERBS = {"ps", "inspect", "logs", "stats", "events"}
_NAME = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}$")
_SINCE = re.compile(r"^\d{1,4}[smh]$")
Docker = Callable[[list[str]], str]


class DockerError(RuntimeError):
    pass


def make_docker(context: str | None = None, timeout: int = 20) -> Docker:
    def run(args: list[str]) -> str:
        if not args or args[0] not in READ_VERBS:
            raise ValueError(f"docker verb {args[:1]} is not allowed (read-only)")
        cmd = ["docker", *(["--context", context] if context else []), *args]
        r = subprocess.run(
            cmd, check=False, capture_output=True, text=True, timeout=timeout, shell=False
        )
        if r.returncode != 0:
            raise DockerError(r.stderr.strip() or f"docker exited {r.returncode}")
        return r.stdout

    return run


def _name(value: str, what: str) -> str:
    if not isinstance(value, str) or not _NAME.match(value):
        raise ValueError(f"invalid {what}: {value!r}")
    return value


class DockerTools:
    def __init__(self, docker: Docker | None = None) -> None:
        self._d = docker or make_docker()

    def list_containers(self, project: str | None = None) -> str:
        """All containers (running or not), optionally for one compose project."""
        args = ["ps", "-a", "--format", "{{json .}}"]
        if project:
            args += ["--filter", f"label=com.docker.compose.project={_name(project, 'project')}"]
        rows = [json.loads(line) for line in self._d(args).splitlines() if line.strip()]
        lines = [f"{r.get('Names')}\t{r.get('Image')}\t{r.get('Status')}" for r in rows]
        return "\n".join(lines) or "no containers"

    def inspect_container(self, name: str) -> str:
        """Compact state: status, exit code, OOMKilled, restarts, health, limits, env var names."""
        data = json.loads(self._d(["inspect", _name(name, "container")]))[0]
        st, cfg, host = data.get("State", {}), data.get("Config", {}), data.get("HostConfig", {})
        health = st.get("Health") or {}
        out = {
            "image": cfg.get("Image"),
            "status": st.get("Status"),
            "running": st.get("Running"),
            "restarting": st.get("Restarting"),
            "exitCode": st.get("ExitCode"),
            "oomKilled": st.get("OOMKilled"),
            "error": st.get("Error"),
            "startedAt": st.get("StartedAt"),
            "finishedAt": st.get("FinishedAt"),
            "restartCount": data.get("RestartCount"),
            "restartPolicy": (host.get("RestartPolicy") or {}).get("Name"),
            "memoryLimitBytes": host.get("Memory"),
            "health": health.get("Status"),
            "healthLog": [h.get("Output", "")[:200] for h in (health.get("Log") or [])[-3:]],
            "envNames": sorted(e.split("=", 1)[0] for e in cfg.get("Env") or []),
        }
        return json.dumps(out, indent=1)

    def container_logs(self, name: str, tail: int = 200) -> str:
        n = max(1, min(int(tail), 500))
        return self._d(["logs", "--tail", str(n), _name(name, "container")])

    def container_stats(self, name: str) -> str:
        return self._d(["stats", "--no-stream", "--format", "{{json .}}", _name(name, "container")])

    def container_events(self, name: str, since: str = "1h") -> str:
        """Recent lifecycle events (start, die, oom, health_status) for one container."""
        if not _SINCE.match(since):
            raise ValueError(f"invalid since: {since!r} (use e.g. 30m, 1h)")
        raw = self._d(
            [
                "events",
                "--since",
                since,
                "--until",
                "0s",
                "--filter",
                f"container={_name(name, 'container')}",
                "--format",
                "{{json .}}",
            ]
        )
        lines = []
        for line in raw.splitlines():
            if not line.strip():
                continue
            e = json.loads(line)
            attrs = (e.get("Actor") or {}).get("Attributes") or {}
            extra = f" exitCode={attrs['exitCode']}" if "exitCode" in attrs else ""
            lines.append(f"{e.get('time')} {e.get('Action')}{extra}")
        return "\n".join(lines) or "no events"
