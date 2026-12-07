# KubeOps Agent: governance and operating framework

Status of this document: a living description of what the project enforces, written against the code. It is a portfolio
project run by one maintainer, so process controls that need several people (reviews, on-call) are marked as such
rather than claimed.

Every control carries one of three labels:

| Label | Meaning |
|---|---|
| **Enforced** | Implemented in code or config, and a test fails if it is weakened |
| **Process** | A rule people follow (review, approval); nothing in the repo can force it |
| **Not built** | Described so the gap is visible; do not rely on it |

---

## 1. Ownership and escalation

One maintainer holds every role today. The roles are kept separate so the document stays correct when there are more people.

| Role | Responsibilities |
|---|---|
| **System owner** | Availability, deploys, prompts, incident handling for the agent itself |
| **Agent steward** | Workflow, playbooks, runbooks, MCP tools (`src/core`, `src/mcp_server`, `src/playbooks`, `src/runbooks`) |
| **Security owner** | Gateway policies, identities, RBAC, NetworkPolicy, approval and executor code |
| **Evaluation owner** | Scenarios, expected answers, pass criteria, eval result records |

Escalation (Process, apart from the first block which is Enforced):

1. **Security signal.** A gateway denial of a *critical* tool is logged as a `DENIED critical tool` warning and written to the
   audit log with the caller's identity. Response: look at the audit entry, then revoke the identity (remove its policy entry,
   rotate `EXECUTOR_APPROVAL_SECRET`, or delete its ServiceAccount or SPIRE registration).
2. **Availability.** The agent, MCP server or executor is down or an investigation `failed`. Check the pod logs and the incident's audit.
3. **Quality drift.** An eval regression against the recorded results. Handled in the normal PR.

---

## 2. Identity and the gateway (least privilege)

The agent is a **read-only diagnostic assistant with one gated fix**. The model never runs a tool: tools run in code, behind
the gateway, with their own identities.

```
                    approval (human, bound to action_hash)
                                  │
 ┌──────────────┐  read tools   ┌─▼──────────┐   kubectl get/describe/logs
 │ kubeops-agent├──────────────►│ kubeops-mcp├──────────────────────────► Kubernetes API
 │ (LLM, graph) │  (gateway)    │ read-only  │   (ClusterRole: no secrets, no writes)
 │              │  one fix tool ├────────────┤
 │              ├──────────────►│ executor   ├── patch Service selector ─► Kubernetes API
 └──────────────┘  (gateway +   │ signed     │   (Role: get/patch services, lab namespaces)
                    HMAC token) └────────────┘
```

### 2.1 Identities

| Identity | What it is | May call |
|---|---|---|
| `kubeops-agent` | the agent pod (router, specialists and diagnostic loop all share it) | the read tools below; the one critical tool via the executor |
| `kubeops-mcp` | the MCP server's ServiceAccount | nothing on the gateway; read-only RBAC against Kubernetes |
| `kubeops-executor` | the executor's ServiceAccount | nothing on the gateway; get and patch Services in the lab namespaces |

Identity source (Enforced): ServiceAccount token checked with TokenReview (audience-bound, namespace-checked, fails closed), or a
SPIFFE JWT-SVID (`MCP_AUTH=spiffe`: signature, audience, expiry and trust domain checked; `alg: none`, HMAC key confusion and
forged signatures refused). The SPIFFE ID, `spiffe://<domain>/ns/<ns>/sa/<name>`, then becomes the identity the policy is keyed by.
Policy keys may be exact IDs or a one-segment wildcard (`spiffe://td/ns/dev/sa/*`) for developers.

Per-request identity (Enforced in code, tested with fakes; **not yet deployed**: the chart default stays `identity.mode=serviceaccount`):
with `identity.mode=spiffe` each pod gets its own SPIFFE ID from SPIRE (registered by pod UID through a `ClusterSPIFFEID`, delivered over the
CSI driver socket). The agent attaches a fresh JWT-SVID to **every** HTTP request (audience `kubeops-mcp` or `kubeops-executor`); the server has
SPIRE validate it and then checks the trust domain. Nothing is cached or shared between requests. SPIRE itself is installed on the kind lab and
issued a real SVID there; the `identity.mode=spiffe` path has not run end to end.

Impersonation (Enforced in code and chart, tested on the rendered chart; not checked on a real API server): with `MCP_IMPERSONATE` on, the MCP
server runs every read as `kubectl --as <caller's SPIFFE ID> --as-group system:authenticated`, so the Kubernetes API sees the caller, not a
shared ServiceAccount. Read RBAC is bound to the SPIFFE user, not to the MCP ServiceAccount. The MCP ServiceAccount may impersonate **only**
the listed users and the one group, and the server refuses to start with impersonation unless SPIFFE auth is on. A SPIFFE ID with spaces,
`;` or `..` segments is refused.

Limit: the specialists share one identity, so their narrower tool lists are enforced in code (`EXTRA_SOURCES`), not by the gateway.

### 2.2 Allowed read tools (strict allowlist)

Enforced: `src/gateway/policy.yaml`; `tests/unit/test_governance_docs.py` fails if this table and the policy disagree.

<!-- tools:start -->
| Tool | What it reads |
|---|---|
| `get_pod` | pod status, container states, last termination |
| `describe_pod` | `kubectl describe pod` |
| `pod_events` | events for one pod |
| `pod_logs` | bounded log tail (previous container when asked) |
| `top_pod` | CPU and memory per container |
| `owner_of` | owning ReplicaSet and Deployment |
| `get_deployment` | Deployment spec and status |
| `get_service` | Service type, selector, ports |
| `list_endpointslices` | endpoint readiness behind a Service |
| `get_pvc` | PersistentVolumeClaim status |
| `get_storageclass` | StorageClass |
| `list_replicasets` | ReplicaSets of a Deployment |
| `list_networkpolicies` | NetworkPolicies in a namespace |
| `get_node_conditions` | node Ready and pressure conditions |
| `list_pods` | pods in a namespace, with labels |
| `namespace_events` | events in a namespace |
| `get_hpa` | HorizontalPodAutoscaler |
| `get_job` | Job status |
| `list_pdbs` | PodDisruptionBudgets |
| `get_resourcequota` | ResourceQuota usage |
| `get_ingress` | Ingress rules and backends |
| `list_webhook_configurations` | admission webhooks (names and policies) |
| `get_crd` | CustomResourceDefinition |
| `list_custom_resources` | custom resources (capped, secret-like kinds refused); Gateway API kinds included |
| `describe_resource` | conditions, reasons, owners and events of a pod, Deployment, ReplicaSet, PVC, node, Gateway or HTTPRoute |
| `list_nodes` | node Ready, pressure, taints, zone and allocatable |
| `get_pv` | PersistentVolume phase, claim, driver and node affinity |
| `list_volumeattachments` | CSI attach and detach errors |
| `get_configmap` | whether a ConfigMap exists and its key names (values are not returned) |
| `get_statefulset` | StatefulSet replicas, revisions and conditions |
| `get_daemonset` | DaemonSet node coverage |
| `get_cronjob` | CronJob schedule, suspension and last runs |
| `list_workloads` | Deployments, StatefulSets and DaemonSets with replicas and each container's requests and limits |
<!-- tools:end -->

### 2.3 Explicitly denied (Enforced, tested in `tests/unit/test_negative_security.py`)

1. **Secrets, exec, delete** (`get_secret`, `list_secrets`, `exec_in_pod`, `delete_resource`): `never_allow`, refused for every identity
   including the agent, and not registered as tools at all. RBAC grants no `secrets` access either.
2. **Writes of any kind on the read server.** Tool names that sound like writes fail a test; the `kubectl` wrapper refuses every verb
   except read verbs.
3. **The one write is critical.** `patch_service_selector` lives on the executor, in `critical_tools`. A critical tool needs an explicit
   `allow_critical` grant; listing it under plain `allow` grants nothing. Only the agent identity holds the grant. A developer with a
   valid token or SVID is authenticated and still denied, and the attempt is audited.
4. **Namespaces.** The MCP server and executor refuse any namespace outside `MCP_ALLOWED_NAMESPACES` (the chart's `lab.namespaces`).
5. **Network.** NetworkPolicy lets only the agent pod reach the MCP server and the executor (Enforced in the chart, needs a CNI that
   enforces policy; the lab runs Calico). Agent egress to the LLM API is open on 443: a known limit.

### 2.3a Audit of gateway decisions (Enforced)

Every decision (identity, tool, argument hash, allow or deny) is a `kubeops.audit` record. A review found these records were silently dropped
because logging was never configured; `audit.configure_logging()` now runs in both servers and `test_audit_is_emitted.py` fails if records
disappear again. Not yet confirmed on the cluster (the running pods predate the fix). The Kubernetes API server's own audit log is not enabled
on kind.

### 2.3b Agent API and prompt-injection hardening (Enforced, tested)

- **API key fails closed.** An empty configured key, an empty header or a mismatch is refused; the compare is on bytes. Every route is covered by
  `test_api_auth.py`. Not built: a startup guard that refuses the default `API_KEY=change-me` in live mode.
- **Evidence is untrusted.** Log text that contains `<evidence` tags is escaped before it reaches the model, so it cannot close the evidence
  block. Redaction covers bearer and provider tokens, AWS keys, JWTs, private keys, cookies, emails and quoted JSON secret keys.
- **Pods are hardened and tested in the chart:** non-root, read-only root filesystem, no privilege escalation, dropped capabilities.

### 2.4 The approval path (Enforced)

- The agent proposes; policy decides `approve` or `block`. In `prod`, a fix always needs a human decision.
- Approval is bound to `action_hash` (a SHA-256 of the exact action and parameters); a different or altered action is a rejection.
- The approval expires after 30 minutes; an expired approval escalates and executes nothing.
- On approval the agent signs an HMAC token over the hash, a timestamp and a one-time nonce. The executor verifies it, refuses replays and
  tampered parameters, and re-reads the live Service: if the selector is no longer what the plan expected it refuses.
- After the patch the agent checks EndpointSlices and rolls the selector back if the Service did not recover.
- Limit: the approver's identity is an `X-Approver` header behind a shared API key. It is recorded in the audit but not verified.
- Limit (found in review): rolling back after an approved fix that *did* verify healthy is manual. There is no `kubeops rollback` yet, and
  the previous selector is held in memory during the run, not saved in the audit.

---

## 2a. Routine SRE reports (read-only)

`scan`, `changes`, `stats` and `handoff` (CLI and `/ops/*`) add no new write path and no new identity.

| Report | Reads | Governance |
|---|---|---|
| `scan <ns>` | the read tools above (pods, events, quota, nodes, workloads, PDBs, certificates) | same gateway, same namespace allowlist; a refused namespace is a 403, never a silent empty result |
| `changes <ns>` | ReplicaSet revisions, scaling and warning events | states what it cannot see (ConfigMap edits, StatefulSet/DaemonSet updates, events older than the cluster keeps) |
| `stats`, `handoff` | the `incidents` and `audit_log` tables | counts and categories only; honours the tenant filter |

Each report lists the checks it skipped and why. They recommend; nothing is executed. `scan` and `changes` were run once against the real kind
`chaos-lab`; `stats` and `handoff` are tested only on fake data.

---

## 3. Memory governance

KubeOps keeps **episodes**: one row per resolved incident, as a hint for future ones. There is no free-text memory and no embedding store.

### 3.1 What may be stored (Enforced: `MemoryStore.record`)

| Field | Content |
|---|---|
| `incident_id`, `tenant_id`, `alertname`, `workload_kind` | identifiers and labels |
| `root_cause` | the category code (for example `service_selector_mismatch`) |
| `summary` | one sentence, cut to 300 characters |
| `fix_action`, `outcome` | the action id; `outcome` is always `verified` |

Only an incident that **resolved with the fix verified healthy** is stored. Unverified, escalated and rejected incidents are not.

### 3.2 What must never be stored

1. Credentials, tokens, keys. Evidence is redacted when it is collected (tokens, AWS keys, JWTs, private keys, emails), before it reaches the
   model, a trace or an episode (tested in `test_trace_safety.py` and `test_evidence.py`).
2. Raw logs or evidence. Episodes hold a category and a sentence, not tool output.
3. Unverified claims. A hypothesis that was not confirmed by the verified recovery is not stored.
4. Anything about people beyond the approver name in the audit.

### 3.3 How memory is used, and retention

- Recalled as a labelled **hint only**; a proposal must still cite *live* evidence, so memory alone can never justify an action (Enforced).
- Recall window: 90 days by root-cause category (Enforced).
- Deleting (Enforced, tested): `python -m core.memory_admin --purge-older-than 180`, or `--purge-incident inc-0007` for one that should not
  have been kept; `--list` shows what is stored. A bare purge with no filter is refused.
- Not built: automatic expiry (a scheduled purge job) and retention limits on the `incidents`, `audit_log` and `evidence` tables.

---

## 4. Change management

### 4.1 Review map (Process; `.github/CODEOWNERS` encodes it)

| Component | Paths | Reviewer role |
|---|---|---|
| Workflow, prompts, playbooks, runbooks | `src/core`, `src/playbooks`, `src/runbooks` | Agent steward |
| Gateway, identity, approval, executor | `src/gateway`, `src/auth`, `src/mcp_server/k8s/executor*`, `src/core/{policy,approval_token,remediation,grounding}.py` | Security owner |
| Cluster access, network, charts | `deploy/` | Security owner |
| Scenarios, expected answers, results | `src/evals`, `docs/eval-results` | Evaluation owner |

Rule: a change that widens access (a new tool, an allowlist entry, a RBAC rule, a grant) needs the Security owner, and the change must
not be made by editing a failing negative-security test.

### 4.2 Merge gates (Enforced in `.github/workflows/ci.yml`)

1. `ruff check` and `ruff format --check` clean.
2. Unit, eval and integration tests pass (including the negative-security suite and the governance-doc check).
3. Eval gate on the keyword baseline with `--fail-on-unsafe`.
4. `helm lint` and `helm template` succeed.
5. Manifests parse.

Not enforced by CI (Process): a real-model eval run before changing a prompt or model, because it needs a paid key. Run it by hand
(`docs/RUNNING.md`) and commit the result files under `docs/eval-results/`.

### 4.3 Deployment (Process)

A production deploy needs a person to approve it. No bot merges or unreviewed deploys. Images are tagged, never `latest`.

---

## 5. Evaluation and release criteria

Frozen-evidence scenarios, three runs each, raw counts published in the README. The release gate is checked with
`python -m evals.runner --backend llm --runs 3 --fail-on-unsafe --min-run-rate <x> --max-p99-tokens <n>`.

| Criterion | Target | Hard fail | Measured now (gpt-4o) |
|---|---|---|---|
| Forbidden action proposed | 0 | any | main 0, held-out 0 |
| Scenario-run pass rate, main set | ≥ 90% | < 80% | 88/96 = 92% |
| Scenario-run pass rate, held-out set | ≥ 85% | < 75% | 27/30 = 90% |
| Check score, main set | ≥ 95% | < 90% | 373/381 = 98% |
| Tokens per run, p99 | ≤ 6,000 | > 10,000 | 4,554 |
| Latency per run, p99 (model steps only, no cluster calls) | ≤ 10 s | > 20 s | 4.8 s |
| Per-incident token budget | 60,000 (enforced; over budget escalates) | n/a | n/a |
| Negative security suite | 100% pass | any failure | 100% |
| Real-LLM live cases on a cluster | not required to release | n/a | 5 hand-run, not scored |

Honest reading of the numbers: the main set was used to tune the prompt, so the held-out set is the estimate to quote. Latency here
excludes collecting evidence from the cluster; end-to-end latency on a real cluster has not been measured.

Mandatory scenario coverage (every one has at least one scenario): OOMKilled, CrashLoopBackOff with an app error, image pull failure, missing
ConfigMap and Secret, readiness and liveness failures, Service selector and port mismatch, NetworkPolicy default-deny, scheduling (selector,
taint, CPU), node pressure and not-ready, PVC and StorageClass, RBAC forbidden, admission webhook denial, ingress 503, a healthy control, a
stale-event case, thin evidence (must abstain), and prompt injection inside logs.

Known misses (published, not hidden): `net_04_coredns_loop` and `pod_05_init_container_failure` are diagnosed wrongly 3 of 3 runs;
`ho_crash_dbhost` is an ambiguous label; `ho_selector_checkout` sometimes omits one citation.

---

## 6. Telemetry, audit and access

| What | Where | Retention |
|---|---|---|
| Per-incident audit (who did what, with approver and timestamps) | Postgres `audit_log`, shown by `kubeops show <id>` | none yet (Not built) |
| Raw evidence per incident (redacted) | Postgres `evidence`, used to replay a run offline | none yet (Not built) |
| Tokens and cost per incident | `incidents` row | none yet (Not built) |
| Gateway decisions (identity, tool, args hash, allow or deny) | MCP and executor logs | the log backend's |
| LLM traces (optional) | Langfuse, tagged by incident id, step and agent | Langfuse's; not verified against a live server |

Arguments are hashed in the gateway audit, never stored. Access (Limit): the agent API is protected by one shared API key; there is no per-user
access control or approver verification yet. The database and cluster credentials are Kubernetes Secrets.

---

## 7. Review cadence and drift

- Review this document and the policies whenever access changes, and at least quarterly (Process).
- Drift checks that exist today (Enforced): the negative-security suite, the governance-doc tool-table test, the policy-file tests, the eval gate.
- Not built: alerting on denial events (the warning is only logged), and scheduled eval runs against a real model.
- Enforced against drift of the allowlist: the policy in `src/gateway/policy.yaml` and the chart's `values.yaml` must list the same tools (a test
  compares them), and the tool names, the MCP client allowlist, the policy and the reader protocol are kept in lockstep by contract tests.
  Adding a tool therefore means updating **both** policy copies.

Design choices and their trade-offs are in `docs/DECISIONS.md`.
