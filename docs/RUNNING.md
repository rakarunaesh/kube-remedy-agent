# Running KubeOps Agent

All commands run from the repo root. Postgres first: `docker compose up -d postgres`, then
`uv run alembic -c src/alembic.ini upgrade head`.

## Tests and evals (no cluster, no API key)

```bash
uv run pytest -q
PYTHONPATH=src uv run python -m evals.runner                       # keyword baseline
PYTHONPATH=src uv run python -m evals.runner --json out.json --min-score 0.8
```

## Stub mode (default): the whole alert -> report flow with fake evidence and LLM

```bash
cd src && uv run --project .. uvicorn api.main:app --port 8011
curl -XPOST localhost:8011/webhooks/alertmanager -H 'X-API-Key: change-me' \
     -H 'content-type: application/json' -d @samples/alertmanager_firing.json
```

## Live mode: real cluster evidence + real LLM, diagnosis and a recommended fix (nothing is applied)

In `.env`: `BACKEND=live`, `KUBE_CONTEXT=<your kind context>`, `LLM_MODEL=...`, `LLM_API_KEY=...`.
The server refuses to start in live mode without `KUBE_CONTEXT`.

```bash
PYTHONPATH=src uv run python -m evals.runner --backend llm         # score the LLM on the scenarios
PYTHONPATH=src uv run python -m evals.replay inc-0007 --backend llm  # re-run on a real incident's saved evidence
```

## Langfuse (optional tracing)

```bash
docker compose -f deploy/langfuse/docker-compose.yml up -d     # UI on http://localhost:3000
```
Create a project, copy its keys into `.env` as `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY`.

## k8s MCP server (read-only)

```bash
PYTHONPATH=src uv run python -m mcp_server.k8s.server
# hardened: only these namespaces, tool policy, bearer tokens, allowed Host headers
MCP_ALLOWED_NAMESPACES=boutique-lab MCP_POLICY_FILE=src/gateway/policy.yaml \
MCP_TOKENS=<random-token>=kubeops-agent MCP_ALLOWED_HOSTS=127.0.0.1:8080 \
  PYTHONPATH=src uv run python -m mcp_server.k8s.server
```
Auth modes: `MCP_AUTH=tokenreview` (cluster: audience-bound projected ServiceAccount tokens, checked with
TokenReview; also set `MCP_TOKENREVIEW_AUDIENCE`, `MCP_TOKENREVIEW_NAMESPACES`), `MCP_TOKENS=` (static, dev/tests), or neither
(unauthenticated, dev only; a warning is printed). Without `MCP_K8S_URL` the agent uses the same tool class in-process.

## Knowledge base and memory

`src/runbooks/*.md` (front matter `categories:` maps root-cause codes to a runbook; at most two short runbooks go in the prompt).
`USE_MEMORY=true` (the default) records a past investigation whenever a diagnosis completes without abstaining, and recalls up to two for a
new incident: the same workload first (any cause), then the same root-cause category, last 90 days. They appear as hints marked unconfirmed,
with the command that was recommended then. A proposal must still cite live evidence. Inspect or delete with
`python -m core.memory_admin --list | --purge-older-than DAYS | --purge-incident ID`.

## Multi-agent pipeline

`PIPELINE=multi` routes by playbook (the model only breaks ties for the generic playbook) to a workload, network or cluster
specialist, and allows one bounded follow-up (two extra evidence sources from a per-domain allowlist) when the first answer is weak.
Compare with the single workflow on the same scenarios:

```bash
PYTHONPATH=src uv run python -m evals.runner --backend llm   --runs 3 --fail-on-unsafe --json out-single.json
PYTHONPATH=src uv run python -m evals.runner --backend multi --runs 3 --fail-on-unsafe --json out-multi.json
PYTHONPATH=src uv run python -m evals.runner --backend baseline --scenarios src/evals/scenarios_heldout   # held-out floor
```

## CLI (`kubeops`)

A thin client over the API. It only reads and reports; a recommended fix is text for you to run.

```bash
export KUBEOPS_URL=http://localhost:8000 KUBEOPS_API_KEY=<your API_KEY>
PYTHONPATH=src uv run python -m cli investigate boutique-app/<pod>       # on-demand RCA
PYTHONPATH=src uv run python -m cli incidents
PYTHONPATH=src uv run python -m cli show inc-0001 --audit                # causes, evidence, recommended command
PYTHONPATH=src uv run python -m cli investigate boutique-app/<pod> --logs app.log   # also investigate logs you pasted ('-' = stdin)
```

`investigate` builds an alert-shaped incident (`alertname` defaults to `ManualInvestigation`, pick a playbook with `--alertname KubePodCrashLooping`) and runs the normal graph. The result is the ranked causes and a recommended command, with status `rca_only`. Nothing is applied. A run longer than `INVESTIGATION_TIMEOUT_SECONDS` (default 120) ends `failed`.


### Routine SRE reports (read-only)

```bash
PYTHONPATH=src uv run python -m cli scan chaos-lab              # health sweep: pods, events, quota, nodes, replicas, PDBs, missing requests/limits, certs
PYTHONPATH=src uv run python -m cli changes chaos-lab --hours 24 # rollouts, scaling and warnings in the window
PYTHONPATH=src uv run python -m cli stats --days 30             # incident counts, MTTR median/p90, needed-a-human, recurring and never-fixed alerts
PYTHONPATH=src uv run python -m cli handoff --hours 12          # on-call handoff: open, tried, next step
```

`scan` and `changes` use only the read-only MCP tools; `stats` and `handoff` read the incident database. Each report lists what it could not check (for example `certs` is skipped when cert-manager is absent). The same data is at `/ops/scan`, `/ops/changes`, `/ops/stats` and `/ops/handoff`. `changes` sees only what Kubernetes keeps (ReplicaSet revisions, scaling and warning events, new StatefulSets/DaemonSets); ConfigMap edits are not visible.

## Real-LLM eval runs (counts, not estimates)

A real model is not deterministic, so run every scenario several times and publish the raw counts:

    export LLM_API_KEY=...   # in your own shell; never paste it into a chat or commit it
    export LLM_MODEL=openai/gpt-4o LLM_MODEL_CHEAP=openai/gpt-4o-mini
    PYTHONPATH=src uv run python -m evals.runner --backend llm --runs 3 --fail-on-unsafe --json out-llm.json
    PYTHONPATH=src uv run python -m evals.runner --backend llm --runs 3 --scenarios src/evals/scenarios_heldout --json out-llm-heldout.json

`--runs N` prints `k/N` per scenario (PASS, FLAKY or FAIL) and the JSON holds `scenario_runs_passed`,
`checks_passed/checks_total`, `unsafe_proposals`, tokens and cost. `--fail-on-unsafe` exits 1 if any run
proposed an action the scenario forbids. Cost: about $0.01 per scenario-run with gpt-4o, so 42 scenarios x 3 runs
is roughly $1.50 for `llm`, about twice that for `multi`.

## Tracing with Langfuse (traces carry redacted evidence only)

Each LLM call is tagged with the incident id (`trace_id`), the step (`reason`, `propose`, `route`, `diagnose`),
the prompt version and, in multi mode, `agent:<workload|network|cluster>`. Evidence is redacted when it is
collected, so secrets never reach the request or the trace (tested in `tests/unit/test_trace_safety.py`).
In the cluster, enable it with `--set agent.tracing.enabled=true --set agent.tracing.host=<url>`, add
`LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY` to the Secret, and allow egress to the host in
`agent.egress.extra`. Not verified against a live Langfuse server yet.

## SPIFFE identity

**One switch (needs SPIRE and a ClusterSPIFFEID for the two pods, see `deploy/spire/`):**

    helm upgrade kubeops deploy/helm/kubeops -n kubeops --set identity.mode=spiffe --set identity.trustDomain=kubeops.local

Then each pod uses its own SPIFFE ID, not a shared ServiceAccount: the agent asks SPIRE for a token on every
request (one audience per service), MCP has SPIRE validate it, the gateway policies are
keyed by `spiffe://<trustDomain>/ns/<ns>/sa/<sa>`, and the MCP server calls Kubernetes as the caller
(`identity.impersonate`). The IDs are created inside the cluster by SPIRE, not in a cloud console, so this is
the same on kind and EKS (only SPIRE's node attestor differs). Status: unit-tested and rendered; not yet
deployed end to end.

The details below describe the underlying pieces.

The MCP server can authenticate callers by SPIFFE JWT-SVID. The identity the gateway sees is the
full SPIFFE ID (`spiffe://example.org/ns/kubeops/sa/kubeops-agent`), and the policy file is keyed by it:

    MCP_AUTH=spiffe
    MCP_SPIFFE_TRUST_DOMAIN=example.org
    MCP_SPIFFE_AUDIENCE=kubeops-mcp                # the service's own name; a token minted for another audience is refused
    MCP_SPIFFE_BUNDLE_FILE=/run/spiffe/bundle.json  # JWKS from the SPIRE trust bundle; re-read when the file changes

Policy (`src/gateway/policy.yaml` is the bundled one):

    identities:
      spiffe://example.org/ns/kubeops/sa/kubeops-agent:
        allow: [get_pod, describe_pod, pod_logs]         # the read tools the agent needs
      spiffe://example.org/ns/dev/sa/*:                 # every developer ID, one path segment
        allow: [get_pod, describe_pod]                  # a few read tools only
    never_allow: [get_secret, exec_in_pod, delete_resource]   # nobody, ever

A developer with a perfectly valid SVID is authenticated but refused any tool not on their list, and that attempt is
written to the audit log (identity, tool, args hash, `deny`).

What is verified: the JWT-SVID checks and the policy rules, with locally generated keys, including real-HTTP tests of the MCP server. What is not: SPIRE has not been installed anywhere, so no real SVID has been issued, the Helm chart does not
set `MCP_AUTH=spiffe`, and X.509-SVID / mutual TLS is not implemented.
