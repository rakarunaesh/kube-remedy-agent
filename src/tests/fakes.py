"""Shared test doubles: a fake kubectl runner and a fake K8sReader. No cluster needed."""

import json

from mcp_server.k8s.common import KubectlError

SVC = {
    "spec": {
        "type": "ClusterIP",
        "clusterIP": "10.0.0.5",
        "selector": {"app": "web"},
        "ports": [{"name": "http", "port": 80, "targetPort": 8080}],
    }
}
SLICES = {
    "items": [
        {
            "endpoints": [
                {"conditions": {"ready": True}, "targetRef": {"kind": "Pod", "name": "web-1"}},
                {"conditions": {"ready": False}, "targetRef": {"kind": "Pod", "name": "web-2"}},
            ],
            "ports": [{"port": 8080}],
        }
    ]
}
NETPOL = {
    "items": [
        {
            "metadata": {"name": "deny-all"},
            "spec": {
                "podSelector": {"matchLabels": {"app": "web"}},
                "policyTypes": ["Ingress"],
                "ingress": [],
            },
        }
    ]
}
PVC = {
    "spec": {"storageClassName": "nope", "resources": {"requests": {"storage": "1Gi"}}},
    "status": {"phase": "Pending"},
}
PVC_EVENTS = {
    "items": [
        {
            "type": "Warning",
            "reason": "ProvisioningFailed",
            "message": 'storageclass "nope" not found',
            "lastTimestamp": "t1",
        }
    ]
}
SC = {
    "provisioner": "ebs.csi.aws.com",
    "volumeBindingMode": "WaitForFirstConsumer",
    "metadata": {"annotations": {"storageclass.kubernetes.io/is-default-class": "true"}},
}
RS = {
    "items": [
        {
            "metadata": {
                "name": "web-aaa",
                "ownerReferences": [{"kind": "Deployment", "name": "web"}],
                "annotations": {"deployment.kubernetes.io/revision": "2"},
            },
            "spec": {"replicas": 2, "template": {"spec": {"containers": [{"image": "web:2"}]}}},
            "status": {
                "readyReplicas": 0,
                "conditions": [
                    {
                        "type": "ReplicaFailure",
                        "reason": "FailedCreate",
                        "message": 'admission webhook "x" denied the request',
                    }
                ],
            },
        },
        {
            "metadata": {
                "name": "other-1",
                "ownerReferences": [{"kind": "Deployment", "name": "other"}],
            },
            "spec": {},
            "status": {},
        },
    ]
}
PODS = {
    "items": [
        {
            "metadata": {"name": "web-1", "labels": {"app": "web-v2"}},
            "status": {
                "phase": "Running",
                "containerStatuses": [{"ready": True, "restartCount": 0}],
            },
        }
    ]
}
NODE = {
    "spec": {"taints": [{"key": "k", "effect": "NoSchedule"}]},
    "status": {"conditions": [{"type": "Ready", "status": "False"}], "allocatable": {"cpu": "2"}},
}


WEBHOOKS = {
    "items": [
        {
            "metadata": {"name": "policy"},
            "webhooks": [
                {
                    "name": "deny.policy.example.com",
                    "failurePolicy": "Fail",
                    "clientConfig": {"service": {"namespace": "policy", "name": "hook"}},
                    "rules": [{"resources": ["pods"], "operations": ["CREATE"]}],
                }
            ],
        }
    ]
}
CRD = {
    "spec": {
        "group": "cert-manager.io",
        "names": {"kind": "Certificate"},
        "scope": "Namespaced",
        "versions": [{"name": "v1", "served": True, "storage": True}],
    },
    "status": {"conditions": [{"type": "Established", "status": "True"}]},
}
CRS = {
    "items": [
        {
            "metadata": {"name": "web-tls"},
            "status": {
                "conditions": [
                    {
                        "type": "Ready",
                        "status": "False",
                        "reason": "Pending",
                        "message": "issuer not found",
                    }
                ]
            },
        }
    ]
}


class Fake:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def __call__(self, args: list[str]) -> str:
        self.calls.append(args)
        a = " ".join(args)
        if "notfound" in a.lower():
            raise KubectlError('Error from server (NotFound): "x" not found')
        if "events" in args:
            return json.dumps(PVC_EVENTS)
        for key, data in (
            ("webhookconfigurations", WEBHOOKS),
            ("get crd", CRD),
            ("certificates.cert-manager.io", CRS),
            ("get pods", PODS),
            ("service ", SVC),
            ("endpointslices", SLICES),
            ("networkpolicies", NETPOL),
            ("pvc", PVC),
            ("storageclass", SC),
            ("get rs", RS),
            ("node", NODE),
        ):
            if key in a + " ":
                return json.dumps(data)
        raise AssertionError(f"unexpected kubectl call: {a}")


class FakeK8s:
    def __init__(self, fail: set[str] | frozenset[str] = frozenset()):
        self.fail = set(fail)

    def _go(self, name, text):
        if name in self.fail:
            raise RuntimeError(f"{name} boom")
        return text

    def get_pod(self, ns, pod):
        return self._go("pod", '{"phase": "Running"}')

    def describe_pod(self, ns, pod):
        return self._go("describe", "Env:\n  DB_PASSWORD=hunter2\nName: x")

    def pod_events(self, ns, pod):
        return self._go("events", "Warning OOMKilling")

    def pod_logs(self, ns, pod, container=None, previous=False, tail_lines=200):
        return self._go("logs", "\n".join(f"log {i}" for i in range(5000)))

    def top_pod(self, ns, pod):
        return self._go("top", "100m 20Mi")

    def owner_of(self, ns, name, kind="pod"):
        return self._go("owner", f"{kind} {name} is owned by Deployment checkout")

    def get_deployment(self, ns, name):
        return self._go("deployment", '{"available": 0}')

    def list_replicasets(self, ns, deployment):
        return self._go("replicasets", '[{"name": "checkout-aaa", "ready": 0}]')

    def get_service(self, ns, name):
        return self._go("service", '{"selector": {"app": "web"}}')

    def list_endpointslices(self, ns, service="", label_selector=""):
        return self._go("endpoints", '{"ready_endpoints": 0}')

    def list_networkpolicies(self, ns):
        return self._go("networkpolicies", "no network policies")

    def get_pvc(self, ns, name):
        return self._go("pvc", '{"phase": "Pending"}')

    def list_pods(self, ns, label_selector=""):
        return self._go(
            "pods", '{"count": 1, "pods": [{"name": "web-1", "labels": {"app": "web-v2"}}]}'
        )

    def namespace_events(self, ns, limit=50, uid=""):
        return self._go("namespace_events", "Warning FailedCreate ReplicaSet/web: denied")

    def get_hpa(self, ns, name):
        return self._go("hpa", '{"max": 5}')

    def get_job(self, ns, name):
        return self._go("job", '{"failed": 4}')

    def list_pdbs(self, ns):
        return self._go("pdbs", "no pod disruption budgets")

    def get_resourcequota(self, ns):
        return self._go("quota", '[{"at_limit": ["pods"]}]')

    def list_webhook_configurations(self):
        return self._go("webhooks", '[{"webhook": "policy.example.com", "failurePolicy": "Fail"}]')

    def get_crd(self, name):
        return self._go("crd", '{"conditions": [{"type": "Established", "status": "True"}]}')

    def describe_resource(self, kind, name, ns=""):
        return self._go("describe_resource", '{"conditions": []}')

    def list_nodes(self):
        return self._go("nodes", '{"count": 1, "nodes": []}')

    def get_pv(self, name):
        return self._go("pv", '{"phase": "Bound"}')

    def list_volumeattachments(self, node=""):
        return self._go("volumeattachments", '{"count": 0, "attachments": []}')

    def get_configmap(self, ns, name):
        return self._go("configmap", '{"keys": {}}')

    def get_statefulset(self, ns, name):
        return self._go("statefulset", '{"desired": 1}')

    def get_daemonset(self, ns, name):
        return self._go("daemonset", '{"desired": 1}')

    def list_workloads(self, ns):
        return self._go("workloads", '{"count": 0, "workloads": []}')

    def get_cronjob(self, ns, name):
        return self._go("cronjob", '{"suspend": false}')

    def list_custom_resources(self, resource, ns=""):
        return self._go("cr", '{"count": 0, "items": []}')
