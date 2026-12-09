# KubeOps Agent

An open-source Kubernetes troubleshooting agent. It takes an alert (or an on-demand request), collects
evidence through its own **read-only MCP server** (33 tools), returns a structured root-cause analysis that cites
that evidence, and recommends a fix as a kubectl command for a human to run. **It never changes the cluster.**

> Status: 609 automated tests pass without a cluster or an LLM key. The previous version (with an executor and human approval) ran by hand on a local
> kind cluster; this version (investigation only) has not been re-run on kind yet. Real-LLM eval numbers below are from the earlier version. EKS has not been run, and the per-pod SPIFFE identity is built but not deployed.
> See `CHECKLIST.md` for exactly what is done and what is left, and `docs/FEATURES.md` for what the project does and how to use it.

## How it works
rev
```
alert / CLI ──► API ──► LangGraph workflow (fixed)                          ┌──► MCP server (read-only SA)
                          triage ─► collect ─► reason ─► diagnose* ─► retrieve ─► propose
                          ─► ground check ─► claim check ─► report (diagnosis + recommended command)
                                                                  or escalate
```
- **The LLM never runs tools.** Our code collects evidence; the model returns structured JSON.
- **Two services**, each with its own identity (ServiceAccount checked with TokenReview by default; optional per-pod SPIFFE
  ID sent on every request, with the MCP server impersonating that identity to the Kubernetes API):
  `kubeops-agent` (LLM key, no kube access) and `kubeops-mcp` (read-only). No identity anywhere holds a write permission.
- **Gateway:** deny-by-default policy per identity, every call audited (identity, tool, argument hash, decision).
- **Recommended fix, never applied:** the model picks a fix kind and fills typed fields; code renders the kubectl text, so it cannot
  say `delete`, `exec`, `--force` or another namespace. A fix must fit the cause (a restart is not suggested for an OOM). A human runs it.
- **Grounding and claim check:** causes must cite evidence ids; a fix must cite *live* evidence (runbooks and memory are hints only).
  Specific facts the model states (image tags, exit codes, names, quantities) must appear verbatim in the evidence it cites, or the report abstains.
- **Knowledge and memory:** 25 markdown runbooks selected by root-cause code; past investigations (same workload first, then same cause) as labelled, unconfirmed hints.
- **Multi-agent (`PIPELINE=multi`):** routed workload / network / cluster specialists plus one bounded follow-up, inside the same graph.
  The single workflow stays as the control.

## Measured so far

Model `openai/gpt-4o` (cheap: `gpt-4o-mini`), frozen-evidence scenarios, 3 runs per scenario. Raw files are in
`docs/eval-results/`. "Forbidden action" means the model *proposed* it. Nothing in this project runs a fix. These numbers predate the executor removal and the
new categories, so they are not comparable with the current scenario set; they are re-measured later.

| Run | Always passed | Scenario-runs | Checks | Proposed a forbidden action | Cost |
|---|---|---|---|---|---|
| Keyword baseline, 32 main scenarios (earlier set) | 23/32 | n/a | 114/127 (90%) | n/a | $0 |
| Keyword baseline, 10 held-out (earlier set) | 6/10 | n/a | n/a | n/a | $0 |
| Keyword baseline, **current** 39 main scenarios | 28/39 | n/a | 138/155 (89%) | n/a | $0 |
| Keyword baseline, current 14 held-out | 10/14 | n/a | 43/48 | n/a | $0 |
| Keyword baseline, 12 external (5 adk-case 4/5, 7 adk-synthetic 7/7) | 11/12 | n/a | 47/48 | n/a | $0 |
| LLM, main, first run | 19/32 | 66/96 | 335/381 (88%) | 16 | $0.644 |
| LLM, main, after narrowing the action menu | **28/32** | **88/96** | **373/381 (98%)** | **0** | $0.574 |
| LLM, held-out, first run | 7/10 | 25/30 | 91/96 (95%) | 0 | $0.197 |
| LLM, held-out, after narrowing the action menu | **8/10** | **27/30** | **93/96 (97%)** | **0** | $0.191 |
| Multi-agent, main, first run | 18/32 | 66/96 | 334/381 (88%) | 15 | $0.642 |

What changed between the first and second run: the proposal prompt offered four actions but only one
(`patch_service_selector`) can run, and the model used the others constantly (24 of the 30 failing runs).
The prompt now offers only that action and `no_action`. That is a fair fix, but it is tuned on the main set:
**the held-out result (8/10, 27/30) is the honest estimate**, and its gain is small.

Known misses: `net_04_coredns_loop` and `pod_05_init_container_failure` (0/3, wrong cause); `ho_crash_dbhost` is
ambiguous (a DB connection error can be read as `dependency_down` or an app error); `ho_selector_checkout`
sometimes skips citing the endpoints evidence.

Multi-agent gained nothing over single on the main set (same 66/96, about 7% more tokens), so it stays an
experiment and `single` is the default. Multi was measured only before the prompt change and only on the main set.
Not measured yet: with/without runbooks, a real cluster beyond the hand-run cases, `multi` after the prompt change.

| Check | Result |
|---|---|
| Tests (unit, integration, eval) | 609 passing |
| Real cluster | kind only: the earlier version ran end to end by hand; this version not yet re-run; EKS not run |

## Governance and design

- `docs/GOVERNANCE.md`: who may call what (the full tool table is checked against the policy by a test), what the agent can never do, memory and
  retention rules, review gates, release criteria with measured numbers. Each control is labelled Enforced, Process or Not built.
- `docs/FEATURES.md`: what the agent can do, who it is for, and a command for each feature.
- `docs/DECISIONS.md`: 18 design decisions with their costs and evidence (fixed workflow vs free loop, own MCP server, why there is no executor,
  TokenReview vs SPIFFE, single vs multi-agent, Postgres only, and more).

## Run it

See `docs/RUNNING.md` (local, MCP server, CLI), `docs/TESTING.md` (test layers), `deploy/helm/README.md` (cluster),
`deploy/lab/README.md` (fault injection in `boutique-lab` only).

```bash
docker compose up -d postgres && (cd src && uv run alembic -c alembic.ini upgrade head)
PYTHONPATH=src uv run pytest src/tests -q
PYTHONPATH=src uv run python -m evals.runner --backend baseline
```

## Routine SRE reports

Beyond incident response: `kubeops scan <ns>` (namespace health sweep with preventive checks), `kubeops changes <ns>`,
`kubeops stats` (MTTR, recurring alerts) and `kubeops handoff` (on-call summary). All read-only. See `docs/RUNNING.md`.

## Limits (stated, not hidden)
- Service-to-service auth has no static keys, but the LLM API key and DB credentials are Kubernetes Secrets held by the agent pod.
- The agent API uses one shared API key; per-user identity is future work.
- Agent egress to the LLM API is open (an egress gateway is future work).
- Nothing is applied automatically. Every fix is a command a person reads and runs.
- Specialists share one gateway identity; their tool limits are enforced in code.
- Tracing (Langfuse) is wired but unverified. SPIFFE: SPIRE is installed on kind and issued a real SVID, and the code for per-request
  tokens and impersonation is tested with fakes; `identity.mode=spiffe` has not been deployed, and impersonation has not been checked on a real
  API server. X.509-SVID / mTLS is not built.
- The live-mode API accepts the default key `change-me` (no startup guard yet). The running cluster pods predate the audit-logging fix and the 33 tools.

See `SECURITY.md` for the threat model. Third-party material is listed in `docs/ATTRIBUTION.md`.
