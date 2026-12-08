# KubeOps Agent: Architecture (FastAPI + Postgres/pgvector)

> **Superseded draft (v0.1).** This is the original plan and it no longer matches the code. Notably: there is no vector search or RAG
> (runbooks are selected by root-cause category, see `docs/DECISIONS.md` #10), and parts such as the Telegram bot and Grafana dashboards
> are not built. Docker Compose and host support (`docker-mcp`, `host-mcp`) was dropped: the project is Kubernetes only. For what exists today read `README.md`, `docs/FEATURES.md` and `docs/GOVERNANCE.md`.

Draft v0.1 · Open-source, Helm-packaged, backend-only AI incident assistant for Kubernetes and Docker Compose

## 1. Overview

KubeOps Agent receives alerts (Alertmanager webhook), investigates an incident on Kubernetes or a Docker Compose VM the way an on-call engineer would, proposes a fix, waits for human approval, applies the fix through a policy-gated tool, verifies the result, and drafts a postmortem that feeds back into its knowledge base.

There is no frontend. Users interact through approval links, a Telegram bot, a REST API (Swagger at `/docs`), an optional CLI, Grafana dashboards, and Langfuse traces.

## 2. Goals and non-goals

**Goals**

- Cut time-to-diagnosis for common Kubernetes failures (CrashLoopBackOff, OOMKilled, ImagePullBackOff, Pending, probe failures, node NotReady, no endpoints, 502/504, HPA not scaling).
- Keep humans in control: every write action needs approval by default.
- Be configurable per organization with YAML only (backends, policy, playbooks, runbooks).
- Install with one `helm install`; run locally with SQLite for a 5-minute quickstart.
- Keep token cost low and measurable.

**Non-goals**

- Not a chatbot, not fully autonomous remediation, not a monitoring replacement.
- No bundled UI in v1.

## 3. High-level architecture

```
Alertmanager --webhook--> FastAPI (API + auth + dedup)
                              |
                              v
                    LangGraph agent (worker)
         triage -> collect -> reason -> RAG -> propose
                 -> approval (interrupt) -> execute -> verify -> postmortem
                     |            |             |
                     v            v             v
               MCP servers    Postgres      Notifier
             (k8s, metrics,   + pgvector    (CLI/webhook/email/Telegram)
              logs, deploy)   (state, RAG,
                              audit, checkpoints)
                     |
                     v
             Cluster / Prometheus / OpenSearch / CI

LLM calls go through LiteLLM (model routing, budgets, fallback).
Traces go to Langfuse + OpenTelemetry. Metrics go to Prometheus.
```

## 4. Components

### 4.1 FastAPI service

- Webhook receiver for Alertmanager (`POST /webhooks/alertmanager`).
- Incident, evidence, action, and approval endpoints.
- API-key auth for clients, signed one-time approval links, secret verification for chat callbacks, rate limiting.
- Alert deduplication and grouping: same fingerprint within a cooldown window attaches to the existing incident instead of starting a new run.
- Runs the agent as a background worker (separate Deployment using the same image, started with a worker command), so the API stays responsive.

### 4.2 Agent (LangGraph)

A stateful graph with Postgres checkpointing so a run can pause for approval and resume after a restart. See section 7.

### 4.3 MCP servers

Small separate services exposing tools over Streamable HTTP, API-key protected, rate limited.

| Server | Tools (read-only unless noted) |
| --- | --- |
| `k8s-mcp` | get/describe pod, events, previous logs, top, rollout history; **write (allowlisted):** rollout restart, scale, patch resources |
| `metrics-mcp` | PromQL instant/range query, list firing alerts |
| `logs-mcp` | search by service, namespace, time window, level |
| `deploy-mcp` | recent deploys/commits (Jenkins, ArgoCD, or GitHub Actions adapter) |
| docker-mcp | ps, inspect, logs, stats, events, compose ps/config; write (allowlisted): restart container, compose up -d for one service |
| host-mcp | disk usage, memory and CPU, docker daemon journal, listening ports, dmesg OOM entries (read-only) |

Each MCP server sits on an adapter interface (for example `LogsBackend.query(service, window)`), so OpenSearch can be swapped for Loki without touching the core.

### 4.4 RAG module

Ingests runbooks and past postmortems into pgvector and serves filtered, hybrid retrieval. See section 8.

### 4.5 Policy engine

A YAML-driven check that runs before every write action: is the action allowed in this cluster/namespace/environment, does it need approval, is it blocked. Default is read-only with approval always on.

### 4.6 Notifier

No Slack needed. v1 approves through the REST API and CLI (or a signed approval link) and notifies through a generic webhook and email (SMTP). Telegram is the first chat adapter: a free bot with inline approve/reject buttons. Discord, Teams, Mattermost, and Slack are optional adapters behind the same Notifier interface.

### 4.7 LLM gateway

LiteLLM for provider choice, per-step model tiering, fallbacks, and per-tenant budget caps.

### 4.8 Runtime targets (Kubernetes and Docker Compose)

The copilot can troubleshoot both Kubernetes workloads and Docker Compose apps on a single VM. The agent core stays identical; only the MCP server, playbook pack, and allowed actions change per target. Each target type implements a `RuntimeAdapter` interface (collect evidence, list allowed actions, execute an action, verify health).

|  | Kubernetes | Docker Compose on a VM |
| --- | --- | --- |
| MCP servers | `k8s-mcp` | `docker-mcp` + `host-mcp` |
| Playbook pack | pods, nodes, ingress, HPA, storage | containers, compose services, disk, ports, networks |
| Allowed actions | rollout restart, scale, patch resources | restart container, `compose up -d <service>`, gated prune |
| Access method | in-cluster ServiceAccount or scoped kubeconfig | restricted SSH wrapper, Docker socket proxy, or a small host agent |
| Alert source | Alertmanager | Alertmanager (cAdvisor + node\_exporter) or a Docker events watcher |

A mixed setup (some clusters plus some VMs) is configured as multiple `targets` (see section 9).

**`docker-mcp` tools (read-only first):** `ps`, `inspect` (state, exit code, OOMKilled flag, restart count, healthcheck status), `logs` with tail and since, `stats`, `events`, `compose ps` and `compose config`, `network inspect`, `volume ls`.

**`host-mcp` tools (read-only):** disk usage (`df` and the size of `/var/lib/docker`), memory and CPU, docker daemon logs via `journalctl`, listening ports, and `dmesg` for OOM kills. Many container problems on a VM are really host problems, such as a full disk.

**Docker Compose failures covered by the playbook pack**

- Container exited or restart loop (exit 137 = OOM or SIGKILL, exit 1 = app crash).
- Healthcheck unhealthy, or a dependency not ready (`depends_on` does not wait for readiness).
- Port already in use or a wrong port mapping.
- Image pull failure or wrong tag.
- Disk full from images, logs, or volumes, and missing log rotation.
- Volume permission denied or a missing bind mount.
- Container-to-container DNS or network errors.
- Missing or wrong environment variables or secrets.

**How the copilot reaches the VM (best option first)**

1. SSH with a restricted key that can only run allowlisted commands (forced command or wrapper script). Simple and works anywhere; the v1 choice.
2. A Docker socket proxy that exposes a read-only API subset over a private network.
3. A small agent on the VM that exposes only allowlisted actions over HTTPS, best for multi-VM fleets.

Never mount the raw `docker.sock` read-write into the copilot: that is effectively root on the host.

Both runtimes feed the same entry point (`/webhooks/alertmanager`, or `/webhooks/generic` for custom watchers), so triage, RAG, approval, and the audit log are shared.

## 5. Data layer: Postgres + pgvector (production) and SQLite (lite mode)

### 5.1 Why Postgres + pgvector

One database holds everything: incidents, audit log, LangGraph checkpoints, document chunks, and embeddings. That means one thing to deploy, back up, and secure. Full-text search (`tsvector`) plus vector search gives hybrid retrieval in a single query path.

### 5.2 Lite mode (SQLite)

For the quickstart and demos: SQLite for relational data and LangGraph's SQLite checkpointer, with the `sqlite-vec` extension for vectors and FTS5 for keyword search. No external database needed.

### 5.3 Abstraction

Code against repository interfaces (`IncidentRepo`, `AuditRepo`, `VectorStore`), with two implementations selected by config:

```yaml
storage:
  backend: postgres   # or sqlite
  url: postgresql://user:pass@host:5432/copilot
```

Keep lite mode for demos and tests only. Production guidance is Postgres, because concurrent workers, checkpointing, and backups are far better handled there.

### 5.4 Core schema (Postgres)

```sql
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE tenants (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  config JSONB NOT NULL DEFAULT '{}'
);

CREATE TABLE incidents (
  id TEXT PRIMARY KEY,                  -- inc-0042
  tenant_id TEXT REFERENCES tenants(id),
  fingerprint TEXT NOT NULL,            -- alert dedup key
  alert JSONB NOT NULL,
  cluster TEXT, namespace TEXT, service TEXT,
  playbook TEXT,
  status TEXT NOT NULL,                 -- open | awaiting_approval | resolved | escalated
  severity TEXT,
  created_at TIMESTAMPTZ DEFAULT now(),
  resolved_at TIMESTAMPTZ
);
CREATE INDEX ON incidents (tenant_id, fingerprint, created_at DESC);

CREATE TABLE evidence (
  id BIGSERIAL PRIMARY KEY,
  incident_id TEXT REFERENCES incidents(id),
  source TEXT NOT NULL,                 -- k8s | metrics | logs | deploy
  summary TEXT NOT NULL,                -- trimmed, token-budgeted
  raw_ref TEXT,                         -- pointer to raw payload if stored
  created_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE proposals (
  id BIGSERIAL PRIMARY KEY,
  incident_id TEXT REFERENCES incidents(id),
  causes JSONB NOT NULL,                -- ranked causes + confidence
  action JSONB NOT NULL,                -- action id, params, risk, rollback
  citations JSONB,                      -- runbook chunks used
  status TEXT NOT NULL,                 -- pending | approved | rejected | executed
  created_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE audit_log (
  id BIGSERIAL PRIMARY KEY,
  incident_id TEXT, tenant_id TEXT,
  actor TEXT NOT NULL,                  -- agent | user id
  event TEXT NOT NULL,                  -- tool_call | approval | execute | verify
  detail JSONB,
  created_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE doc_chunks (
  id BIGSERIAL PRIMARY KEY,
  tenant_id TEXT NOT NULL,
  source_type TEXT NOT NULL,            -- runbook | postmortem
  source_path TEXT NOT NULL,
  content_hash TEXT NOT NULL,           -- skip re-embedding unchanged content
  service TEXT,
  metadata JSONB DEFAULT '{}',
  content TEXT NOT NULL,
  tsv TSVECTOR GENERATED ALWAYS AS (to_tsvector('english', content)) STORED,
  embedding VECTOR(1536)                -- match your embedding model's dimension
);
CREATE INDEX ON doc_chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX ON doc_chunks USING gin (tsv);
CREATE INDEX ON doc_chunks (tenant_id, service);
```

LangGraph checkpoint tables are created by its Postgres checkpointer package and live in the same database.

## 6. API surface

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/webhooks/alertmanager` | Receive alerts, dedup, start a run |
| GET | `/incidents` | List incidents (filter by status, service) |
| GET | `/incidents/{id}` | Full run: evidence, causes, proposal, actions |
| POST | `/incidents/{id}/approve` | Approve proposed action |
| POST | `/incidents/{id}/reject` | Reject with reason |
| POST | `/chat/callbacks` | Chat button callbacks (secret verified) |
| POST | `/knowledge/ingest` | Re-index runbooks for a tenant |
| GET | `/healthz`, `/readyz`, `/metrics` | Probes and Prometheus metrics |

## 7. Agent flow and state

### 7.1 Steps

1. **Triage (code):** match alert labels to a playbook.
2. **Collect (code, parallel):** playbook-defined MCP calls for k8s, metrics, logs, deploys. Output is trimmed and token-budgeted.
3. **Reason (LLM, strong model):** ranked root causes as structured output, each with evidence references.
4. **RAG lookup:** top-k runbook and postmortem chunks, filtered by tenant and service.
5. **Propose (LLM):** action, parameters, risk level, rollback plan, citations.
6. **Policy check (code):** allowed? approval needed?
7. **Approval (interrupt):** graph pauses, notifier sends the proposal (webhook, email, or Telegram) with approve/reject options, checkpoint saved.
8. **Execute (code):** run the single allowlisted action via the write tool, log to audit.
9. **Verify (code):** re-check pod health and key metrics. If still bad, loop to step 3 with new evidence, up to a retry cap, then escalate.
10. **Postmortem (LLM, cheap model):** timeline, root cause, fix, follow-ups; index into `doc_chunks`.

### 7.2 State (sketch)

```python
class IncidentState(TypedDict):
    incident_id: str
    tenant_id: str
    alert: dict
    playbook: str
    evidence: list[EvidenceItem]
    causes: list[Cause]
    citations: list[Chunk]
    proposal: Proposal | None
    approval: Literal["pending", "approved", "rejected"] | None
    attempts: int
    tokens_used: int
    status: str
```

## 8. RAG design

- **Sources:** markdown runbooks from a configured folder or repo, plus generated postmortems.
- **Chunking:** heading-aware chunks (about 300-500 tokens) with the title path kept as metadata.
- **Metadata:** tenant, service, source type, tags. Every query is filtered by tenant first, which is the isolation boundary.
- **Retrieval:** hybrid. Vector similarity (pgvector, cosine) plus keyword rank (`ts_rank` on `tsv`), merged with reciprocal rank fusion, then an optional cross-encoder rerank, and final top-3 sent to the LLM.
- **Ingest:** hash each file; only re-embed changed content.
- **Citations:** the proposal always lists which chunks it used, so humans can verify.

## 9. Configuration model

All org-specific behavior lives in YAML validated by Pydantic (and `values.schema.json` in Helm).

```yaml
tenant: acme
targets:
  - name: prod-eks
    type: kubernetes
    namespaces_allow: [payments, orders]
  - name: app-vm-01
    type: docker_compose
    connection: ssh
    compose_projects: [shop]
backends:
  metrics: prometheus
  logs: opensearch
  deploy: jenkins
policy:
  prod:
    allowed_actions: [rollout_restart, scale, patch_resources]
    approval: always
  dev:
    allowed_actions: ["*"]
    approval: never
knowledge:
  runbooks_path: ./runbooks/acme/
llm:
  reasoning_model: strong-model-name
  light_model: cheap-model-name
  daily_budget_usd: 5
notify: [webhook, email]
```

Playbooks are YAML files (match signals, collect steps, hypotheses, allowed actions). Orgs add their own without code changes.

## 10. Security

- Read-only by default; write tools disabled until explicitly enabled in values.
- Kubernetes RBAC: minimal ServiceAccount, namespace-scoped Roles instead of ClusterRoles where possible.
- MCP servers: API-key auth, rate limiting, input validation, no arbitrary command execution. Writes are fixed, parameterized actions, never raw shell.
- Prompt-injection defense: treat logs and alert text as untrusted data; the LLM cannot invent actions outside the allowlist; policy check runs in code after the LLM.
- Secrets from Kubernetes Secrets or an external secret manager, never in values files.
- Tenant isolation: tenant filter on all queries, separate credentials, per-tenant budgets.
- Full audit log of every tool call, approval, and execution.
- Pod security: non-root, read-only root filesystem, NetworkPolicies, resource limits.

## 11. Token and cost control

- Deterministic triage, collection, and verification (zero tokens).
- Trim logs (last N lines before the failure, dedupe, drop noise), summarize `describe` into key fields, compress metrics into short statements, and enforce per-section token caps.
- Model tiering: cheap model for summarization and postmortems, strong model only for root cause and proposal.
- Prompt caching: static system prompt, playbook text, and tool definitions first; incident evidence last.
- Dedup and cooldown for repeated alerts; retry cap; max tool calls and tokens per run; per-tenant daily budget.
- Measure cost per incident in Langfuse and compare before and after each optimization, with the eval score as the guardrail.

## 12. Observability and SLOs

- **Traces:** Langfuse plus OpenTelemetry for every run (LLM calls, tool calls, tokens, cost, latency).
- **Metrics (Prometheus):** incidents received, runs completed, time to proposal, approval rate, execution success, tokens and cost per incident, tool error rate.
- **Suggested SLOs:** p95 time to proposal under 90 seconds; eval-based diagnosis accuracy above the chosen threshold; tool call success rate above 99%.
- **Dashboards:** Grafana JSON shipped in the repo.

## 13. Evals and CI

- Scenario set: deliberately broken demo workloads (low memory limit, bad image tag, failing probe, unschedulable pod, missing PVC, broken service selector).
- Each scenario has expected cause and acceptable action.
- Scoring: rule-based checks on cause and action plus LLM-as-judge for explanation quality; RAGAS for retrieval quality.
- CI pipeline: lint (Ruff, mypy), unit tests, `helm lint`, kind-based install test, image scan (Trivy), eval stage that fails the build on a score drop.

## 14. Deployment (Helm)

Chart contents: API Deployment, worker Deployment, MCP server Deployments, Services, optional Ingress, ServiceAccount and RBAC, ConfigMap (tenant, policy, playbooks), Secret references, NetworkPolicies, optional ServiceMonitor, and toggles for bundled Postgres (pgvector image) and Langfuse.

```bash
helm install kubeops oci://ghcr.io/<you>/charts/kubeops -f my-values.yaml
```

Production notes: use a managed Postgres with the pgvector extension where possible; run at least two API replicas; keep workers stateless because state lives in Postgres.

## 15. Repository layout

```
core/          graph, state, policy engine, token budgeting, RuntimeAdapter interface
api/           FastAPI app, auth, webhooks, routes
adapters/      metrics/, logs/, cluster/, deploy/, notify/
mcp_server/    k8s/, docker/, host/, metrics/, logs/, deploy/
playbooks/     k8s/, docker_compose/ (built-in), custom/ (org)
rag/           ingest, chunking, retrieval, reranking
storage/       postgres/, sqlite/ repository implementations
config/        Pydantic schema + examples
evals/         scenarios, scoring, CI runner
deploy/        helm chart, terraform, jenkins/github actions
docs/          architecture, quickstart, config reference
```

## 16. Build phases

1. **Foundation:** FastAPI webhook, SQLite lite mode, k8s MCP (read-only) behind a RuntimeAdapter interface, basic graph that collects evidence and returns a cause.
2. **RAG:** runbooks in pgvector (and sqlite-vec for lite), hybrid retrieval, citations.
3. **More signals:** metrics and logs MCP servers, parallel collection, 4-5 playbooks, then the Docker Compose pack (docker-mcp, host-mcp, restricted SSH access) to prove the runtime plug-in design.
4. **Safety loop:** policy engine, approval interrupt (API and CLI first, Telegram adapter next), one safe write action, audit log, verify step.
5. **AgentOps:** Langfuse tracing, scenario evals, CI eval gate, SLO dashboards.
6. **Cost pass:** baseline vs optimized comparison with recorded numbers.
7. **Packaging and release:** Helm chart, GHCR publishing, kind quickstart demo, README, license (Apache-2.0), security docs.
