"""Pod tools: status, describe, events, logs, top, owner chain."""

import json

from mcp_server.k8s.common import KubectlError, ToolBase, valid_name, valid_selector

MAX_LOG_LINES = 500
MAX_PODS = 50
_HOPS = {"ReplicaSet": "rs", "Job": "job"}


class PodTools(ToolBase):
    def get_pod(self, namespace: str, pod: str) -> str:
        """Compact status of a pod: phase, container states (incl. last termination), resources."""
        ns, p = self._ns(namespace), valid_name(pod, "pod")
        data = json.loads(self._k(["get", "pod", p, "-n", ns, "-o", "json"]))
        spec, status = data.get("spec", {}), data.get("status", {})
        res = {c["name"]: c.get("resources", {}) for c in spec.get("containers", [])}
        out = {
            "phase": status.get("phase"),
            "node": spec.get("nodeName"),
            "conditions": {c["type"]: c["status"] for c in status.get("conditions", [])},
            "containers": [
                {
                    "name": cs["name"],
                    "image": cs.get("image"),
                    "ready": cs.get("ready"),
                    "restartCount": cs.get("restartCount"),
                    "state": cs.get("state"),
                    "lastState": cs.get("lastState"),
                    "resources": res.get(cs["name"], {}),
                }
                for cs in status.get("containerStatuses", [])
            ],
        }
        return json.dumps(out, indent=1, default=str)

    def describe_pod(self, namespace: str, pod: str) -> str:
        return self._k(["describe", "pod", valid_name(pod, "pod"), "-n", self._ns(namespace)])

    def pod_events(self, namespace: str, pod: str) -> str:
        ns, p = self._ns(namespace), valid_name(pod, "pod")
        raw = self._k(
            [
                "get",
                "events",
                "-n",
                ns,
                "--field-selector",
                f"involvedObject.name={p}",
                "-o",
                "json",
            ]
        )
        items = sorted(json.loads(raw).get("items", []), key=lambda e: e.get("lastTimestamp") or "")
        lines = [
            f"{e.get('lastTimestamp', '?')} {e.get('type', '')} {e.get('reason', '')} "
            f"x{e.get('count', 1)}: {e.get('message', '')}"
            for e in items
        ]
        return "\n".join(lines) or "no events"

    def pod_logs(
        self,
        namespace: str,
        pod: str,
        container: str | None = None,
        previous: bool = False,
        tail_lines: int = 200,
    ) -> str:
        """Bounded log tail. `previous=True` reads the last crashed container (crash loops)."""
        args = ["logs", valid_name(pod, "pod"), "-n", self._ns(namespace)]
        if not 1 <= int(tail_lines) <= MAX_LOG_LINES:
            raise ValueError(f"tail_lines must be between 1 and {MAX_LOG_LINES}")
        args += ["--tail", str(int(tail_lines))]
        if container:
            args += ["-c", valid_name(container, "container")]
        if previous:
            try:
                return self._k([*args, "--previous"])
            except KubectlError:
                # Some runtimes (e.g. kind/containerd) cannot serve the previous container's logs.
                # Fall back to the current ones and say so, so the model knows what it is reading.
                current = self._k(args)
                return f"[previous container logs unavailable; showing current logs]\n{current}"
        return self._k(args)

    def top_pod(self, namespace: str, pod: str) -> str:
        return self._k(
            ["top", "pod", valid_name(pod, "pod"), "-n", self._ns(namespace), "--containers"]
        )

    def owner_of(self, namespace: str, name: str, kind: str = "pod") -> str:
        """Follow a pod or Job up to its controller: Deployment, StatefulSet, DaemonSet or CronJob."""
        ns, n = self._ns(namespace), valid_name(name, "name")
        kind = (kind or "pod").lower()
        if kind not in ("pod", "job"):
            raise ValueError("kind must be 'pod' or 'job'")
        chain: list[tuple[str, str]] = []
        cur_kind, cur = kind, n
        for _ in range(3):
            meta = json.loads(self._k(["get", cur_kind, cur, "-n", ns, "-o", "json"]))["metadata"]
            owners = meta.get("ownerReferences", [])
            if not owners:
                break
            o = next((x for x in owners if x.get("controller")), owners[0])
            chain.append((o["kind"], o["name"]))
            nxt = _HOPS.get(o["kind"])
            if not nxt:
                break
            cur_kind, cur = nxt, valid_name(o["name"], o["kind"].lower())
        if not chain:
            return f"{kind} {n} has no owner (bare {kind})"
        top_kind, top_name = chain[-1]
        text = f"{kind} {n} is owned by {top_kind} {top_name}"
        if top_kind in _HOPS:  # chain ended on an intermediate object
            return f"{text} (no {'Deployment' if top_kind == 'ReplicaSet' else 'CronJob'})"
        if len(chain) > 1:
            text += " (via " + ", ".join(f"{k} {v}" for k, v in chain[:-1]) + ")"
        return text

    def list_pods(self, namespace: str, label_selector: str = "") -> str:
        """Pods with phase, readiness, restarts and labels. Compare labels with a Service selector."""
        ns = self._ns(namespace)
        args = ["get", "pods", "-n", ns]
        if label_selector:
            args += ["-l", valid_selector(label_selector)]
        items = self._json(args).get("items", [])
        rows = []
        for it in items[:MAX_PODS]:
            cs = it.get("status", {}).get("containerStatuses", [])
            rows.append(
                {
                    "name": it["metadata"]["name"],
                    "phase": it.get("status", {}).get("phase"),
                    "ready": f"{sum(1 for c in cs if c.get('ready'))}/{len(cs)}",
                    "restarts": sum(c.get("restartCount", 0) for c in cs),
                    "labels": it["metadata"].get("labels", {}),
                }
            )
        out: dict = {"count": len(items), "pods": rows}
        if len(items) > MAX_PODS:
            out["truncated"] = len(items) - MAX_PODS
        return json.dumps(out, indent=1)

    def namespace_events(self, namespace: str, limit: int = 50, uid: str = "") -> str:
        """Recent events in a namespace. Pass `uid` to keep only events about one object."""
        return "\n".join(self._event_lines(self._ns(namespace), limit, uid)) or "no events"
