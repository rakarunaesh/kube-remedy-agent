"""Failure signatures. Each maps log/event text to one of OUR categories (core/llm_schemas.Category)."""

import re
from typing import NamedTuple


class Signature(NamedTuple):
    rule_id: str
    category: str
    title: str
    confidence: float
    pattern: re.Pattern[str]


def _s(rule_id: str, category: str, title: str, confidence: float, pattern: str) -> Signature:
    return Signature(rule_id, category, title, confidence, re.compile(pattern, re.IGNORECASE))


SIGNATURES: tuple[Signature, ...] = (
    _s(
        "K8S_OOM_001",
        "oom_killed",
        "Container OOMKilled (exit code 137)",
        0.98,
        r"OOMKilled|exit code 137|cgroup out of memory|Killed process \d+ .*total-vm:|Memory cgroup out of memory|fatal error: runtime: out of memory",
    ),
    _s(
        "JAVA_OOM_002",
        "oom_killed",
        "Java OutOfMemoryError",
        0.99,
        r"java\.lang\.OutOfMemoryError:\s*(?:Java heap space|Metaspace|GC overhead limit exceeded)",
    ),
    _s(
        "K8S_CRASHLOOP_001",
        "crashloop_app_error",
        "CrashLoopBackOff",
        0.95,
        r"CrashLoopBackOff|Back-off restarting failed container|restarting container.*due to exit code",
    ),
    _s(
        "APP_PANIC_002",
        "crashloop_app_error",
        "Fatal runtime panic / SIGSEGV",
        0.96,
        r"panic:\s*runtime error:|SIGSEGV|Segmentation fault|fatal error:\s*concurrent map|Unhandled Exception:|terminate called after throwing",
    ),
    _s(
        "K8S_IMAGE_PULL_001",
        "image_pull",
        "Image pull failure",
        0.98,
        r"ImagePullBackOff|ErrImagePull|Failed to pull image|manifest unknown|unauthorized: authentication required|rpc error: code = NotFound desc = failed to pull",
    ),
    _s(
        "K8S_ARCH_001",
        "image_arch_mismatch",
        "exec format error (wrong CPU architecture)",
        0.97,
        r"exec format error",
    ),
    _s(
        "K8S_DNS_001",
        "dns_failure",
        "DNS resolution failure",
        0.96,
        r"dial tcp:\s*lookup\s*[\w.\-]+:\s*no such host|EAI_AGAIN|Name or service not known|Server failure: NXDOMAIN|DNS resolution failed|server misbehaving",
    ),
    _s(
        "K8S_NET_CONN_002",
        "dependency_down",
        "Connection refused / timed out",
        0.92,
        r"connect:\s*connection refused|i/o timeout|context deadline exceeded|upstream connect error or disconnect/reset before headers|503 Service Unavailable",
    ),
    _s(
        "APP_DB_001",
        "dependency_down",
        "Database connection / pool failure",
        0.93,
        r"psycopg2\.OperationalError|Connection pool exhausted|Too many connections|MongoServerError|Deadlock found when trying to get lock|Redis connection timed out|could not connect to server:\s*Connection refused",
    ),
    _s(
        "K8S_PROBE_001",
        "probe_failure",
        "Liveness / readiness probe failure",
        0.95,
        r"(?:Liveness|Readiness|Startup)\s*probe failed",
    ),
    _s(
        "K8S_VOL_001",
        "pvc_provisioning_failed",
        "Volume mount / storage failure",
        0.94,
        r"MountVolume\.SetUp failed|Read-only file system|no space left on device|PVC.*is not bound|ProvisioningFailed",
    ),
    _s(
        "K8S_RBAC_001",
        "rbac_forbidden",
        "RBAC denied (403 Forbidden)",
        0.97,
        r"403 Forbidden|User \"system:serviceaccount:[^\"]+\" cannot [^ ]+ resource \"[^\"]+\"|is forbidden:\s*User",
    ),
    _s(
        "K8S_CONFIG_ENV_001",
        "missing_env_var",
        "Missing environment variable",
        0.91,
        r"KeyError:\s*'[A-Z0-9_]+'|environment variable [^\s]+ (?:is )?(?:not set|required|missing)",
    ),
    _s(
        "K8S_CONFIG_SECRET_001",
        "missing_secret_or_key",
        "Secret or key not found",
        0.92,
        r"Secret \"[^\"]+\" not found|couldn't find key|CreateContainerConfigError",
    ),
    _s(
        "K8S_CONFIG_MAP_001",
        "config_error",
        "ConfigMap missing or invalid configuration",
        0.9,
        r"ConfigMap \"[^\"]+\" not found|failed to load configuration|yaml:\s*unmarshal errors",
    ),
    _s(
        "K8S_CPU_001",
        "cpu_throttling",
        "CPU throttling",
        0.95,
        r"CPU throttling detected|container.*throttled|throttled_time|nr_throttled|cfs_quota exceeded|CPU quota exceeded|throttled periods:\s*[1-9]\d*|high CPU throttling",
    ),
    _s(
        "K8S_NODE_MEM_001",
        "node_resource_pressure",
        "Node memory/disk pressure and eviction",
        0.97,
        r"NodeHasMemoryPressure|eviction manager: evicting pod|The node was low on resource|Node condition (?:Memory|Disk)Pressure is True|NodeHasDiskPressure",
    ),
    _s(
        "K8S_NODE_NOTREADY_001",
        "node_not_ready",
        "Node NotReady",
        0.98,
        r"NodeNotReady|Node condition Ready is False|Kubelet stopped posting node status|PLEG is not healthy|container runtime is down",
    ),
    _s(
        "K8S_SCHED_001",
        "unschedulable",
        "Insufficient node resources",
        0.96,
        r"Insufficient (?:cpu|memory)|0/\d+ nodes are available",
    ),
    _s("K8S_QUOTA_001", "quota_exceeded", "Namespace quota exceeded", 0.96, r"exceeded quota"),
    _s(
        "K8S_SVC_ENDPOINTS_001",
        "service_selector_mismatch",
        "Service has no endpoints",
        0.9,
        r"Endpoints:\s*<none>|no endpoints available for service|Service has no endpoints|0 endpoints available|failed to find endpoints for service|no healthy endpoints",
    ),
    _s(
        "K8S_SVC_ROUTING_001",
        "service_port_mismatch",
        "Service routing / targetPort mismatch",
        0.9,
        r"targetPort mismatch|Service selector mismatch|upstream connect error.*502 Bad Gateway",
    ),
)
