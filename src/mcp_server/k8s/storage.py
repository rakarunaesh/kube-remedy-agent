"""Storage tools: get_pvc (with its events), get_storageclass."""

import json

from mcp_server.k8s.common import ToolBase, valid_name

MAX_ATTACHMENTS = 100


class StorageTools(ToolBase):
    def get_pvc(self, namespace: str, name: str) -> str:
        """Claim phase, class, requested size, bound volume, and recent events."""
        ns, n = self._ns(namespace), valid_name(name, "pvc")
        d = self._json(["get", "pvc", n, "-n", ns])
        ev = self._json(["get", "events", "-n", ns, "--field-selector", f"involvedObject.name={n}"])
        events = [
            f"{e.get('type', '')} {e.get('reason', '')}: {e.get('message', '')}"
            for e in sorted(ev.get("items", []), key=lambda e: e.get("lastTimestamp") or "")
        ]
        sp, st = d.get("spec", {}), d.get("status", {})
        return json.dumps(
            {
                "phase": st.get("phase"),
                "storageClassName": sp.get("storageClassName"),
                "requested": sp.get("resources", {}).get("requests", {}).get("storage"),
                "volumeName": sp.get("volumeName"),
                "accessModes": sp.get("accessModes"),
                "events": events,
            },
            indent=1,
        )

    def get_storageclass(self, name: str) -> str:
        """Provisioner and binding mode of a StorageClass (cluster-scoped read)."""
        n = valid_name(name, "storageclass")
        d = self._json(["get", "storageclass", n])
        ann = d.get("metadata", {}).get("annotations", {})
        return json.dumps(
            {
                "provisioner": d.get("provisioner"),
                "volumeBindingMode": d.get("volumeBindingMode"),
                "reclaimPolicy": d.get("reclaimPolicy"),
                "allowVolumeExpansion": d.get("allowVolumeExpansion"),
                "isDefault": ann.get("storageclass.kubernetes.io/is-default-class") == "true",
            },
            indent=1,
        )

    def get_pv(self, name: str) -> str:
        """A PersistentVolume: phase, bound claim, driver, and node affinity (zone mismatches show here)."""
        n = valid_name(name, "pv")
        d = self._json(["get", "pv", n])
        sp, st = d.get("spec", {}), d.get("status", {})
        csi = sp.get("csi") or {}
        required = (sp.get("nodeAffinity") or {}).get("required", {}).get("nodeSelectorTerms", [])
        claim = sp.get("claimRef") or {}
        return json.dumps(
            {
                "phase": st.get("phase"),
                "reason": st.get("reason"),
                "message": st.get("message"),
                "capacity": sp.get("capacity", {}).get("storage"),
                "accessModes": sp.get("accessModes"),
                "reclaimPolicy": sp.get("persistentVolumeReclaimPolicy"),
                "storageClassName": sp.get("storageClassName"),
                "claim": f"{claim.get('namespace')}/{claim.get('name')}" if claim else None,
                "driver": csi.get("driver"),
                "volumeHandle": csi.get("volumeHandle"),
                "nodeAffinity": required,
            },
            indent=1,
        )

    def list_volumeattachments(self, node: str = "") -> str:
        """CSI volume attachments (cluster-scoped). Attach and detach errors, such as a stuck EBS
        volume, are listed first. Pass `node` to see one node only."""
        if node:
            valid_name(node, "node")
        rows = []
        for it in self._json(["get", "volumeattachments"]).get("items", []):
            sp, st = it.get("spec", {}), it.get("status", {})
            if node and sp.get("nodeName") != node:
                continue
            rows.append(
                {
                    "name": it["metadata"]["name"],
                    "attacher": sp.get("attacher"),
                    "node": sp.get("nodeName"),
                    "pv": (sp.get("source") or {}).get("persistentVolumeName"),
                    "attached": st.get("attached"),
                    "attachError": (st.get("attachError") or {}).get("message"),
                    "detachError": (st.get("detachError") or {}).get("message"),
                }
            )
        rows.sort(key=lambda r: not (r["attachError"] or r["detachError"] or not r["attached"]))
        out: dict = {"count": len(rows), "attachments": rows[:MAX_ATTACHMENTS]}
        if len(rows) > MAX_ATTACHMENTS:
            out["truncated"] = len(rows) - MAX_ATTACHMENTS
        return json.dumps(out, indent=1)
