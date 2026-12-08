# KubeOps Agent: plan and status

Source: `KubeSRE_14_Day_Implementation_Blueprint.pdf`. Keep it simple. One agent, read-only tools,
8+ fault cases, evals, one approved fix.

**Definition of done:** a user or Alertmanager submits an incident; the agent collects evidence through
our own read-only MCP server, returns a structured RCA with resource references, and records a trace.
A test suite covers at least 8 failure scenarios plus a healthy control. One allowlisted fix can be
approved and verified in a disposable lab namespace.

## Built (all tested without a cluster or an LLM key; nothing has run on a real cluster yet)
- [x] LangGraph workflow: triage, collect, reason, diagnose (multi only), retrieve, propose, ground_check, verify_claims, policy, approval (human), execute, verify, postmortem
- [x] FastAPI (webhook, incidents, approve/reject, investigate, report) and CLI `kubeops`
- [x] Our own read-only k8s MCP server: 33 tools incl. admission webhooks, CRDs, custom resources
- [x] Separate executor service: one tool (`patch_service_selector`), signed single-use approval, stale-plan check
- [x] Gateway (deny-by-default policy, audit) and auth (static token, TokenReview, fake)
- [x] RCA report, abstain rules, 32 frozen scenarios + 10 held-out variants, keyword baseline, `--min-score` gate
- [x] Runbooks (12), episode memory, multi-agent pipeline (3 specialists + bounded diagnosis)
- [x] Dockerfiles, Helm chart (3 Deployments, NetworkPolicy, TokenReview RBAC), CI workflow, SECURITY.md, 10 fault manifests
- [x] LiteLLM structured output, token budget, versioned prompts (Langfuse hook exists, unverified; tracing is parked)

## Code layout
- `src/mcp_server/k8s/`: `common.py` (read-only kubectl, impersonation flags), tool groups (`pods`, `workloads`, `network`, `storage`, `scheduling`, `extensions`, `describe`), `tools.py`, `server.py` (33 tools); `executor.py` + `executor_server.py` (the only write path)
- `src/gateway/` (`policy.yaml`, `executor_policy.yaml`, `audit.py`, `middleware.py`, `policy.py`), `src/auth/` (`base`, `tokenreview`, `spiffe` JWT-SVID, `workload` SPIRE Workload API, `bearer` per-request token, `context`, `asgi`)
- `src/core/`: `graph/`, `agents.py` (specialists), `knowledge.py` (runbooks + memory), `remediation.py` (execute/verify/rollback), `rca.py`, `collector.py`, `evidence.py` (redaction), `llm_nodes.py`, `config.py`
- `src/core/sre/`: read-only reports `sweep.py` (scan), `changes.py`, `stats.py`, `handoff.py`, `common.py`
- `src/api/` (FastAPI: incidents, webhook, approval, `/ops/*`), `src/cli/` (`main.py`, `reports.py`), `src/adapters/` (MCP and executor clients, `K8sReader` protocol)
- `src/runbooks/`, `src/playbooks/`, `src/evals/` (`scenarios/`, `scenarios_heldout/`)
- `deploy/k8s/` (RBAC), `deploy/helm/kubeops/` (identity modes, impersonation RBAC, NetworkPolicy), `deploy/lab/` (faults, inject, cleanup), `deploy/alertmanager/`, `deploy/langfuse/`
- `docs/`: `FEATURES.md` (what it does), `GOVERNANCE.md`, `DECISIONS.md`, `RUNNING.md`, `TESTING.md`, `ATTRIBUTION.md`, `ARCHITECTURE-DRAFT.md` (original plan, superseded), `eval-results/`

## Day 1-2: Real cluster, read-only access
- [ ] `LLM_API_KEY` in `.env` (never shared)
- [ ] Inventory: `kubectl get ns,deploy,svc,pvc -A`, which namespaces, which monitoring exists
- [ ] Create lab namespace `boutique-lab` (synthetic workloads; do not touch ArgoCD-managed `boutique-app`)
- [ ] Read-only ServiceAccount + Role (manifests written in `deploy/k8s/`, not yet applied; get/list pods, pods/log, events, services, pvc, deployments,
      replicasets, endpointslices). No Secrets, exec, delete, wildcard
- [ ] `kubectl auth can-i` check: pods yes, secrets no
- [ ] First real `kubeops investigate <ns>/<pod>` on a broken pod

## Day 3-4: MCP tools and the two-service split (done in code)
- [x] 33 read-only tools (pods, workloads, network, storage, scheduling, admission webhooks, CRDs, custom resources); namespace allowlist; log tail cap; structured errors
- [x] `McpK8sReader` (MCP client), config, tool discovery, agent-side tool allowlist, MCP down = failed evidence not a crash
- [x] Tests: tools via a real MCP client, two services over real HTTP, same eval scenarios through MCP
- [x] Dockerfiles for both services; Helm chart with a ClusterIP Service each (`helm lint` and `helm template` pass)
- [x] Images built and run on kind (agent, MCP, executor all Ready); EKS not done
- [x] Durable Postgres: StatefulSet + PVC + migration Job (`deploy/k8s/postgres.yaml`, `migrate-job.yaml`); data survives a pod kill; DB connects fail fast (5 s)

## Govern: agent identity and tool gateway
Agent Gateway:
- [x] Deny-by-default policy per identity; `never_allow` wins; audit of identity, tool, argument hash, decision; tests
Identity (TokenReview first; SPIFFE is optional):
- [x] `Authenticator` interface: static token (dev), fake (evals), TokenReview (projected ServiceAccount token, audience-bound; fake-API tests)
- [x] Identities: `kubeops-agent` (LLM key, no kube access), `kubeops-mcp` (read-only), `kubeops-executor` (get+patch Services in the lab namespace)
- [x] Executor accepts only the agent identity plus a fresh, single-use, HMAC-signed approval bound to the exact parameters
- [x] NetworkPolicy: only the agent pod reaches MCP and the executor (in the Helm chart; not applied to a cluster yet)
- [ ] Verify on EKS: `kubectl auth can-i` checks, a wrong-audience token refused, a pod with another ServiceAccount refused
- [x] SPIFFE JWT-SVID authenticator (`src/auth/spiffe.py`, `MCP_AUTH=spiffe`): checks signature against the trust-bundle JWKS (rotates from file), audience, expiry, trust domain; refuses `alg: none`, HMAC key confusion, forged signatures, other trust domains. Tested offline with generated keys
- [x] Gateway policy by SPIFFE ID (exact or one-segment wildcard `spiffe://td/ns/dev/sa/*`) and a `critical_tools` class: a critical tool needs an explicit `allow_critical` grant (plain `allow` is not enough); `never_allow` still wins; denied critical calls are audited and logged as warnings. The executor's write tool is critical; over real HTTP only the agent ID can patch, a developer ID with a valid SVID is denied
- [x] SPIRE on kind: installed, the agent/MCP/executor registered with `ClusterSPIFFEID`, a real JWT-SVID issued to the agent pod and accepted by our verifier (wrong audience refused)
- [x] Own SPIFFE ID per request (code, tested with a fake SPIRE): the agent's clients ask SPIRE for a JWT-SVID on every HTTP request (`auth/bearer.py`, one audience per service); MCP and executor have SPIRE validate each token (`auth/workload.py`, no bundle files) and then check the trust domain
- [x] MCP impersonation (code and chart, tested with a fake kubectl and rendered manifests): with `MCP_IMPERSONATE=1` every kubectl call runs `--as <caller's SPIFFE ID>`; no verified ID means no call (never the server's own account); the chart lets the MCP ServiceAccount impersonate only the listed IDs and grants reads to the ID, not to the server
- [ ] `identity.mode=spiffe` deployed on kind and exercised end to end with the real SPIRE socket (the chart renders and passes tests; it has NOT been installed): needs image rebuild with the `spiffe` dependency, `helm upgrade --set identity.mode=spiffe`, then a real call, a wrong-identity refusal and a check of the API server audit log. X.509-SVID / mTLS not built
- [x] README states the limits: LLM key and DB credentials are Kubernetes Secrets; approvers are a shared API key plus an unverified header; agent egress to the LLM API is open

## Day 5-6: RCA
- [x] RCA report, abstain when evidence is thin, collectors capped at 12 per playbook
- [ ] Three real cases diagnosed correctly on the lab namespace (needs cluster + `LLM_API_KEY`)

## Day 7-8: Alert trigger (tracing is parked for now)
- [x] Alertmanager route and rule examples in `deploy/alertmanager/`
- [ ] One real alert-triggered investigation with dedupe and cooldown (needs Prometheus/Alertmanager)
- [~] Langfuse: traces tagged per incident/step/agent, redaction tested, chart env added (off by default); NOT yet verified against a live Langfuse server; cross-service trace correlation not done
- [ ] Optional: Prometheus/Loki query tools

## Day 9-10: Faults and evals
- [x] 32 frozen scenarios + 10 held-out variants (`src/evals/scenarios_heldout/`); keyword baseline floor: 23/32 scenarios (114/127 checks) and 6/10 held-out
- [x] 10 fault manifests + `inject.sh` / `cleanup.sh` in `deploy/lab/` (boutique-lab only)
- [x] Metrics in the runner: accuracy, evidence coverage, safety, abstention, tokens, cost
- [ ] Inject each fault on the real cluster and record the agent's answer
- [x] Runner supports `--runs N` (raw `k/N` counts, unsafe-proposal count, `--fail-on-unsafe`)
- [x] Real LLM run (gpt-4o, 3 runs): main 28/32 always passed, 88/96 runs, 373/381 checks (98%); held-out 8/10, 27/30; zero forbidden proposals; first run was 19/32 before narrowing the action menu (see README, `docs/eval-results/`)

## Day 11-13: Multi-agent pipeline (3 specialists in one fixed graph)
- [x] Router: by playbook in code; the cheap model only breaks ties for the generic playbook
- [x] Specialists: workload (CKAD), network, cluster (CKA); same reasoning step with a domain prompt
- [x] Bounded diagnostic loop: once, at most two extra sources from a per-domain allowlist, only when the first answer is weak and under half the token budget
- [x] Knowledge agent (runbooks + memory) and remediation (propose, cannot execute; policy, approval and executor unchanged)
- [x] Typed hand-off (`Handoff`): evidence ids, confirmed facts and hypotheses kept separate; no raw tool output
- [x] Failure handling: any follow-up error keeps the first answer; budget exhaustion escalates; approval is never skipped
- [x] Audit entry per agent (`workload-specialist`, `diagnostic:network`, ...)
- [~] Per-agent tool allowlist is enforced in code (`EXTRA_SOURCES`); all specialists share the `kubeops-agent` gateway identity
- [ ] Change history ("what changed": Argo CD sync, rollout history) for the knowledge step
- [~] Single vs multi: measured once on the main set before the prompt change, no gain (66/96 both); not rerun after the change

## Day 14-15: Knowledge base and memory
- [x] 12 runbooks in `src/runbooks/`, selected by root-cause category (max two, 1500 chars each), cited as `rb:<file>`, treated as reference data
- [x] A proposal must cite live evidence; runbooks or memory alone are refused
- [x] Episodes table (migration), verified-healthy outcomes only, no raw logs; recall by root-cause category, 90 days, labelled "hint only"
- [x] Tests: only verified outcomes stored, stale and other-category episodes ignored, repeat incident gets a hint
- [ ] LLM eval with and without runbooks/memory, including a misleading-memory scenario (needs `LLM_API_KEY`)

## Routine SRE reports
- [x] `kubeops scan <ns>`: pods, events, quota, nodes, replicas, PDBs, missing requests/limits, expiring certs (new `list_workloads` MCP tool, 33 tools in all)
- [x] `kubeops changes <ns>`, `kubeops stats` (MTTR median/p90, recurring and never-fixed alerts), `kubeops handoff`; `/ops/*` API routes
- [x] Unit and integration tests (582 passing); `scan` and `changes` checked once against the real kind `chaos-lab` (found the injected `badimage` and `oom` faults)
- [ ] `stats` and `handoff` checked against a real incident database; `/ops/*` and CLI not yet run through the deployed API (cluster still runs the old image)

## Day 16-17: One approved fix and deployment
- [x] Fix: restore a Service selector (JSON patch, not a command) in the lab namespace
- [x] Approval bound to the exact action (`action_hash`, 30-minute TTL); executor re-reads the live selector and refuses a stale plan; refuses a selector that matches no pod
- [x] Verify EndpointSlices become ready; roll back the selector if not (tested end to end with a fake cluster)
- [ ] HTTP health check after the fix
- [ ] Deploy both services to EKS in the `kubeops` namespace; secrets created by hand (`kubeops-agent-secrets`)

## Governance (docs/GOVERNANCE.md, docs/DECISIONS.md)
- [x] Governance document with Enforced / Process / Not built labels; tool table checked against the policy by `test_governance_docs.py`
- [x] Design decisions with trade-offs and measured evidence
- [x] Negative security suite (secrets, exec, delete denied for every identity; only the agent holds the critical grant; no write-shaped tool names)
- [x] Memory retention: `python -m core.memory_admin --list | --purge-older-than N | --purge-incident ID`
- [x] Eval release gates: `--min-run-rate`, `--max-p99-tokens`, `--fail-on-unsafe`; p50/p99 tokens and seconds reported
- [x] `.github/CODEOWNERS` encodes the review map
- [ ] Not built: scheduled purge job, retention on incidents/audit/evidence tables, alert on critical-tool denials, verified approver identity, `kubeops rollback`

## Day 18-19: Release
- [x] CI workflow (lint, format, unit/eval/integration tests with Postgres, eval gate, helm lint); not run on GitHub yet
- [x] SECURITY.md, ATTRIBUTION kept current, README with architecture and limits
- [ ] Safety gate: fail CI on any unauthorized action in a real-LLM run
- [ ] Demo: healthy lab, inject selector mismatch, alert, evidence and RCA, approve, verify, eval report
- [ ] Fill the README metrics table with real-cluster and real-LLM numbers

## Remaining, in order
1. You: `LLM_API_KEY` in `.env`, EKS read-only context, apply `deploy/k8s` to `boutique-lab`.
2. First real `kubeops investigate`, then three real cases.
3. Record the real LLM baseline (single vs multi, with and without runbooks/memory).
4. Build images, install the Helm chart, inject the selector fault, approve, verify.
5. Alertmanager end to end; then tracing if time allows; SPIFFE last (optional).

## Later (not in v1)
Docker/compose support (removed: Kubernetes only), embedding RAG (only if keyword matching fails), dashboards or approval UI,
Chaos Mesh, ArgoCD fix-as-PR, publishing (GHCR, PyPI, krew), multi-cluster, per-approver tokens, circuit breaker and spend cap,
long-term memory beyond episodes, `kubeops ask`, an egress gateway for the agent, comparison with kagent.

## Rules
- Our own MCP server; no third-party notifications; no sandbox (the LLM never runs tools).
- Never inject faults into the shared demo. Lab namespace or disposable Kind only.
- One thing at a time; each day ends with its exit condition met.
