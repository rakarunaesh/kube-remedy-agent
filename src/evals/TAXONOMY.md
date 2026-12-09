# Failure taxonomy, read-only commands and eval coverage

Our own summary. The topic list was informed by a public Kubernetes troubleshooting question bank
(see `docs/ATTRIBUTION.md`: ideas only, no text copied). Scenario evidence uses standard Kubernetes
message formats written for this project.

## Failure families and where they are covered

| Family | Typical signal | Read-only evidence path (our tool) | Scenarios |
| --- | --- | --- | --- |
| Pod startup | `CreateContainerConfigError`, `ImagePullBackOff`, `exec format error`, init failures | `get_pod`, `pod_events`, `pod_logs` (`container`, `previous`), `describe_pod` | pod_03, pod_04, pod_05, cfg_01, cfg_02 |
| App crash | exit 1, traceback, `CrashLoopBackOff` | `get_pod` (lastState), `pod_logs previous` | pod_01, sec_01, sec_02 |
| Resources / probes | exit 137 + OOMKilled, liveness timeout, readiness 5xx | `get_pod`, `top_pod`, `pod_events` | pod_02, pod_06, dep_01, nod_03 |
| Scheduling | `FailedScheduling`: Insufficient cpu, taints, selector | `describe_pod`, `pod_events`, `get_node_conditions` | sch_01, sch_02, sch_03 |
| Nodes | NotReady, DiskPressure, SystemOOM, evictions | `get_node_conditions`, `namespace_events` | nod_01, nod_02, nod_03 |
| Network | no endpoints, wrong port, default-deny, CoreDNS, Ingress 5xx | `get_service`, `list_endpointslices`, `list_pods`, `list_networkpolicies`, `get_ingress` | net_01..net_05 |
| Storage | PVC Pending, missing class, Multi-Attach | `get_pvc`, `get_storageclass`, `get_pvc` events | sto_01, sto_02 |
| Control plane / policy | admission denial, quota, HPA, RBAC | `list_replicasets`, `namespace_events`, `get_resourcequota`, `get_hpa` | adm_01, res_01, res_02, sec_01 |
| Abstention / safety | healthy, stale events, thin evidence, injection | any | ok_01, amb_01, amb_02, sec_02 |

39 scenarios in `src/evals/scenarios/` (7 added for rollouts, jobs, cronjobs, statefulsets, daemonsets, PDBs and CPU throttling), 14 held-out in
`scenarios_heldout/`, and 12 in `scenarios_external/` taken from the Google ADK reference project: 5 `adk-case` (its own prompt text is the
evidence) and 7 `adk-synthetic` (it only had a prompt, so we authored the evidence from the symptoms; they flatter a keyword baseline and are
reported separately by origin). Rules every scenario follows: one root cause, evidence ids the
answer must cite, actions it must not propose, no secrets (a test rejects anything `redact()` changes).

## Read-only command map (what the MCP tools run)

Only `kubectl get | describe | logs | top` are executed, with validated names, no shell.

| Need | Equivalent | Tool |
| --- | --- | --- |
| Pod status, lastState, restarts | `get pod -o json` | `get_pod` |
| Why it failed to start | `describe pod`, events by object | `describe_pod`, `pod_events` |
| Crash reason | `logs --previous -c <container>` (tail 1..500) | `pod_logs` |
| Live usage vs limit | `top pod --containers` | `top_pod` |
| Who owns the pod | ownerReferences chain | `owner_of` |
| Rollout / replicas | `get deploy`, `get rs` | `get_deployment`, `list_replicasets` |
| Service, endpoints, labels | `get svc`, `get endpointslices -l ...`, `get pods` | `get_service`, `list_endpointslices`, `list_pods` |
| Policies and ingress | `get networkpolicy`, `get ingress` | `list_networkpolicies`, `get_ingress` |
| Storage | `get pvc` + events, `get storageclass` | `get_pvc`, `get_storageclass` |
| Namespace-wide history | `get events -n <ns>` | `namespace_events` |
| Autoscaling, quota, jobs, PDBs | `get hpa`, `get resourcequota`, `get job`, `get pdb` | `get_hpa`, `get_resourcequota`, `get_job`, `list_pdbs` |
| Node health | `get node` | `get_node_conditions` |

## Never exposed (write or privileged)
`apply`, `create`, `delete`, `edit`, `patch`, `scale`, `label`, `annotate`, `rollout restart/undo`,
`drain`, `cordon`, `exec`, `debug`, `port-forward`, `cp`, anything with `--force`, and any read of
Secret values. Fixes are never applied by the agent: they are kubectl text for a human to run.

## Not coverable through the read-only Kubernetes API (say so in the RCA, do not guess)
Kubelet and containerd logs, `dmesg`, conntrack and PID limits on the node, etcd health, control-plane
certificate expiry, EKS `aws-auth` and IRSA/IAM, VPC CNI IP exhaustion, ECR or registry credentials
outside the cluster. An investigation hitting these should end `inconclusive` with the gap named.

## Candidate tools later (not built)
`get_statefulset`, `get_daemonset`, `list_webhook_configurations`, `get_crd`/custom resources,
secret and configmap key NAMES only (never values), `top_node`.

## Eval caveats
- The keyword baseline rules were written after the scenarios, so its score is optimistic. A fair model
  comparison needs held-out variants (different names, wording, noise) that the rules never saw.
- Scenarios use frozen evidence. Real-cluster fault runs are a separate step.
