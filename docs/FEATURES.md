# KubeOps Agent: features and how to use them

What the project does, who it is for, and the command that shows each feature. Each line says how far it has been verified.
Verification labels: **tested** (automated tests, no cluster), **kind** (run by hand on a local kind cluster), **not run** (built, never run live).

## What it is for

A DevOps or on-call engineer gets an alert (or asks about a pod) and wants a fast, evidence-backed first answer. The agent collects read-only
evidence from Kubernetes, ranks root causes with citations, and recommends a fix as a kubectl command that a person reads and runs. It also produces routine reports so the same tool covers day-to-day SRE checks. It never runs shell commands chosen by a
model, never reads Secrets, and never deletes anything.

## 1. Incident investigation

| Feature | Use | Status |
|---|---|---|
| Alert intake (Alertmanager webhook) | `POST /webhooks/alertmanager`; sample rules in `deploy/alertmanager/` | tested, kind |
| On-demand RCA | `kubeops investigate <namespace>/<pod> [--alertname KubePodCrashLooping]` | tested, kind |
| Ranked root causes citing evidence ids | `kubeops show <incident> --audit` | tested, kind |
| Fixed workflow, model never calls tools | triage, collect, reason, retrieve, propose, grounding and claim checks, report | tested |
| Runbooks and past-investigation memory as labelled hints | 25 runbooks; a repeat on the same workload (else the same cause) shows what was found and recommended before, marked unconfirmed | tested | tested |
| Multi-agent mode (workload, network, cluster specialists) | `PIPELINE=multi`; experiment, `single` is the default | tested |

Diagnosis tools (33, read-only): pods, logs, events, Deployments, StatefulSets, DaemonSets, CronJobs, Services, EndpointSlices, PVC/PV/StorageClass,
nodes, quotas, HPAs, PDBs, Ingress, webhooks, CRDs and custom resources (including Gateway API), ConfigMap key names, and `describe_resource`.
Full list: `docs/GOVERNANCE.md` section 2.2.

## 2. Recommended fix (never applied)

| Feature | Use | Status |
|---|---|---|
| Fix as a kubectl command | `kubeops show <incident>`: the command, a rollback and a check step, marked "not applied; you run it" | tested |
| Five fix kinds | `patch_service_selector`, `rollout_restart`, `rollout_undo`, `scale`, `set_resources`; otherwise `manual` or `no_action` | tested |
| Command written by code | the model fills typed fields; code renders the text, so no `delete`, `exec`, `--force` or other namespace | tested |
| Fix must fit the cause | a restart is never suggested for an OOM, bad image or missing config | tested |
| Facts must appear in the evidence | image tags, exit codes, names and quantities the model states are checked verbatim; otherwise the report abstains | tested |
| Log signatures | pure-code matching of 22 failure signatures with line numbers, added as evidence | tested |
| Pasted logs | `kubeops investigate <ns>/<pod> --logs file.log` (or `-` for stdin), works with no cluster | tested |
| Severity, confidence and impact in the report | decided by code (`core/report.py`), shown at the top of `kubeops show` and in `/report` `summary` | tested |
| Time limit | `INVESTIGATION_TIMEOUT_SECONDS` (default 120): the run ends `failed` with a reason | tested |

Nothing in this project changes the cluster.

## 3. Routine SRE reports (read-only)

| Feature | Use | Status |
|---|---|---|
| Namespace health sweep | `kubeops scan <ns>`: crash loops, bad images, events, quota, nodes, replica and PDB risk, missing requests and limits, expiring certificates | tested; kind (`chaos-lab`) |
| What changed recently | `kubeops changes <ns> --hours 24`: rollouts, scaling, warnings | tested; kind (`chaos-lab`) |
| Incident statistics and MTTR | `kubeops stats --days 30`: median and p90 time to resolve, needed-a-human rate, recurring and never-fixed alerts | tested |
| On-call handoff | `kubeops handoff --hours 12`: open incidents, what was tried, next step | tested |

The same data is at `/ops/scan`, `/ops/changes`, `/ops/stats` and `/ops/handoff`. Each report names the checks it skipped (for example certificates
when cert-manager is absent).

## 4. Safety and governance

| Feature | Detail | Status |
|---|---|---|
| Deny-by-default tool gateway | policy per identity; `never_allow` beats everything; critical tools need an explicit grant | tested, kind |
| Audit of every call | identity, tool, argument hash, decision (logging fix tested; not yet confirmed on the cluster) | tested |
| Service identity | ServiceAccount tokens checked with TokenReview | tested, kind |
| Per-pod SPIFFE identity, fresh token per request | `helm upgrade --set identity.mode=spiffe`; SPIRE verified issuing on kind | tested; **not run** end to end |
| Impersonation to the Kubernetes API | MCP reads as the caller's SPIFFE ID, not a shared ServiceAccount | tested on the rendered chart; **not run** on a real API server |
| Namespace allowlist, network policy, hardened pods | `lab.namespaces` in the chart; NetworkPolicy needs an enforcing CNI | tested, kind |
| Secrets never read; evidence redacted before the model, traces and memory | tokens, keys, JWTs, cookies, emails | tested |
| Prompt-injection handling | log text is treated as data and cannot close the evidence block; a claim check and grounding check gate every fix | tested |
| API key fails closed | empty or wrong key refused on every route | tested |
| Memory controls | only verified fixes stored; `python -m core.memory_admin --list/--purge-older-than/--purge-incident` | tested |

Details, limits and owners: `docs/GOVERNANCE.md`. Design trade-offs: `docs/DECISIONS.md`. Threat model: `SECURITY.md`.

## 5. Evaluation

| Feature | Use | Status |
|---|---|---|
| 32 main and 10 held-out frozen-evidence scenarios | `python -m evals.runner --backend baseline` (no key) | tested |
| Real-LLM runs with raw counts | `--backend llm --runs 3`; results in `docs/eval-results/` | measured (see README) |
| Release gates | `--fail-on-unsafe`, `--min-run-rate`, `--max-p99-tokens` | tested |
| Fault lab on kind | `deploy/lab/inject.sh`, ten fault manifests, `cleanup.sh` | kind |

## 6. Deployment

| Option | Use | Status |
|---|---|---|
| Local stub mode | `docs/RUNNING.md` (fake evidence and model, whole flow) | tested |
| Live mode, local | real cluster evidence and real model, diagnosis only | kind |
| Helm chart | `deploy/helm/README.md`; agent and read-only MCP with separate RBAC | kind |
| EKS | same chart; only the SPIRE node attestor differs | **not run** |
| Tracing | Langfuse (`deploy/langfuse/`), redacted evidence only | wired, unverified |

## Not built (so nobody relies on it)

Per-approver identity (approver is an unverified header), a startup guard for the default API key, X.509/mTLS between pods, `kubeops rollback`
for an already-verified fix, retention limits on incident tables, an egress gateway for the LLM API, alerting on gateway denials.
