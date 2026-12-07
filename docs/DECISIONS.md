# Design decisions and trade-offs

Each entry: what we chose, what it costs, what the evidence is, and when to revisit. "Measured" means a number in
`docs/eval-results/` or a test; anything else is judgment and says so.

## 1. A fixed workflow, not a free agent loop
- **Chose:** a LangGraph graph with fixed steps (triage, collect, reason, propose, ground check, policy, approval, execute, verify, postmortem).
  The model fills in steps; it does not pick tools or order.
- **Cost:** it cannot improvise a new investigation path. A new kind of fault needs a playbook.
- **Why:** every step is auditable and bounded (token budget, retries, approval TTL), and a model can never call a tool, so prompt injection
  in a log cannot make it act. Tested with an injection scenario (`sec_02`, 3/3 runs).
- **Revisit when:** playbooks stop covering the faults you see and the generic playbook's accuracy drops.

## 2. Our own read-only MCP server
- **Chose:** a small MCP server with 33 read tools, namespace allowlist and a `kubectl` wrapper that refuses non-read verbs.
- **Cost:** we maintain the tools. A third-party server or an agent with `kubectl` would cover more, faster.
- **Why:** the allowlist is the security boundary, so we want to read all of it. Third-party servers expose write tools you then have to disable.
- **Revisit when:** a maintained read-only server covers the same ground with a policy hook.

## 3. The write path is a separate service with its own identity
- **Chose:** one executor with one tool (`patch_service_selector`), its own ServiceAccount, reachable only from the agent pod.
- **Cost:** a third deployment, and another signed hop on every fix.
- **Why:** the agent pod holds the LLM key and talks to the model. If it is compromised it still has no Kubernetes write access: it would need
  the executor, a fresh signed approval and the gateway grant.
- **Revisit when:** more fix tools are added; each must go through the same critical-tool grant.

## 4. Approval is bound to the exact action and signed
- **Chose:** `action_hash` over the action and parameters, a 30-minute TTL, then an HMAC token (hash, time, one-time nonce) the executor verifies.
- **Cost:** you copy a hash; an expired approval means starting again (a real friction we hit).
- **Why:** it blocks approving a different action than the one you read, replaying an old approval, and a tampered parameter after approval.
- **Limit:** the approver's name is an unverified header. The hash proves *what* was approved, not *who* approved it.

## 5. Identity: ServiceAccount + TokenReview now, SPIFFE as an option
| | TokenReview (default) | SPIFFE JWT-SVID (optional) |
|---|---|---|
| Extra components | none | SPIRE server, node agent, CSI driver or helper sidecar |
| Portability | tied to one cluster's API | the same `spiffe://` ID is meaningful across clusters in a trust domain (federation for several) |
| Verification | calls the cluster's TokenReview API | local signature check against a JWKS bundle; no cluster call |
| Runs on | any cluster | any cluster that can run SPIRE (kind, EKS, AKS, GKE) |
| Status here | verified on kind | verifier and policy tested offline; on kind, real SPIRE issued a JWT-SVID for the agent and our verifier accepted it (wrong audience refused). The chart switch `identity.mode=spiffe` (own SVID per request, SPIRE-validated, MCP impersonation) renders and is unit-tested; it has not been deployed yet |
- **Why both:** TokenReview costs nothing and works today; SPIFFE removes the dependency on the cluster API and is what you would use across clusters.
- **Cost of SPIFFE:** one more system to run and secure per cluster (or federation), and attestor settings that differ per cluster.
- **Impersonation (spiffe mode):** the MCP server calls the API server as the caller's SPIFFE ID (`--as`), so Kubernetes audits and authorizes the caller, not the server. The server's ServiceAccount may impersonate only listed IDs and has no read access itself. Cost: read permissions are now bound to a `User` named by the SPIFFE ID, and a caller who is not listed gets `forbidden`. It also gets `--as-group system:authenticated`, or API discovery fails for the impersonated user.
- **Revisit when:** the agent and MCP run in different clusters, or you want identities that are not tied to a ServiceAccount.

## 6. One identity per service, not per specialist agent
- **Chose:** the router and the three specialists share the agent's identity; their narrower tool lists are enforced in code.
- **Cost:** the gateway cannot tell a "network specialist" call from a "workload specialist" call.
- **Why:** an identity is a workload (a pod). Giving one process several identities is no boundary, since it can present whichever it likes. Real
  per-agent enforcement means separate deployments, which is a large redesign for a small gain here.
- **Revisit when:** specialists need genuinely different power (for example one may read a sensitive namespace).

## 7. Single agent is the default; multi-agent is an experiment
- **Measured (main set, 3 runs, before the prompt change):** single 66/96 and multi 66/96 scenario-runs, multi used about 7% more tokens.
- **Cost of multi:** more prompts to maintain and a routing step that can be wrong.
- **Decision rule:** keep multi only if it gains at least 5 points on the held-out set at under about 1.5x tokens. It has not shown that.
- **Not measured:** multi after the prompt change, and multi on the held-out set.

## 8. Offer the model only the actions the system can run
- **Chose:** the propose prompt lists `patch_service_selector` and `no_action` only. Restart, scale and resource changes go in the rationale.
- **Measured:** main set 19/32 to 28/32 always-passed, forbidden proposals 16 to 0; held-out 7/10 to 8/10.
- **Cost / honesty:** the main set was used to tune this, so the held-out result (small gain) is the one to quote. It also means the agent
  never proposes the fix a human would often apply (raise a memory limit); that is in the rationale instead.

## 9. JSON mode with our own validation, not provider strict schemas
- **Chose:** ask for JSON, validate with pydantic, retry once with the error.
- **Why:** OpenAI's strict structured output rejected our `Proposal` schema (a free-form `params` dict), and strict modes differ per provider.
- **Cost:** one extra call when the model returns malformed JSON; the schema is enforced after the fact, not by the provider.

## 10. Postgres only: no Redis, no vector database
- **Chose:** Postgres for the LangGraph checkpointer, incidents, audit, evidence and episodes.
- **Why:** one durable store covers pause and resume across a restart, dedupe and memory. State is small and single-writer.
- **Cost:** the executor's replay protection (a nonce cache) lives in process memory, so it is per replica.
- **Revisit when:** more than one executor replica (move the nonce cache to a shared store), or episode recall needs similarity search (pgvector).
- **Found the hard way:** a Postgres with no volume lost all data on a restart. It is now a StatefulSet with a PVC (survival tested); on EKS use RDS.

## 11. Memory is verified episodes, recalled by category
- **Chose:** store only incidents resolved with a verified fix, as a category and one sentence; recall as a labelled hint; a proposal must still
  cite live evidence.
- **Cost:** it will not find a similar-but-differently-labelled past incident, and it adds little until there are many incidents.
- **Why not embeddings:** keyword and category matching is predictable and cheap; embeddings can surface a confident wrong match. Revisit if
  recall misses real repeats.

## 12. No sandbox, because the model never executes anything
- **Chose:** no code execution environment. Isolation is read-only RBAC, a separate executor identity, NetworkPolicy, non-root containers.
- **Cost:** the agent cannot run analysis scripts or try fixes in a scratch environment.
- **Revisit when:** a feature needs the model to run code. Then add a sandbox before adding the feature.

## 13. Frozen-evidence evals, not live-cluster evals
- **Chose:** scenarios with recorded evidence and expected answers, run three times; raw counts published.
- **Why:** deterministic input, cheap (about $0.20 for 30 runs), runnable in CI for the keyword baseline.
- **Cost:** it does not test collecting evidence from a real cluster or end-to-end latency. Five live cases were run by hand, not scored.
- **Overfit risk:** a held-out set (10 variants) exists because the main set was used for tuning.

## 14. Deny-by-default YAML policy, not a policy engine
- **Chose:** a small YAML policy with `never_allow`, per-identity allow lists, and a critical-tool grant.
- **Why:** easy to read and to test exhaustively (see `test_negative_security.py`).
- **Cost:** no conditions on arguments (for example "only this namespace"); that is enforced in the tools instead.
- **Revisit when:** rules need to depend on arguments or time, which is the point to move to OPA or Cedar.

## 15. NetworkPolicy depends on the CNI (learned on the lab)
- **Chose:** default-deny ingress plus an agent egress allowlist.
- **Found:** Calico enforced it, which silently blocked the agent from its own database and made startup hang. The database now has an explicit allow rule,
  connections fail within 5 seconds with an error, and the lab values file documents the extra egress.
- **Cost:** a CNI that does not enforce policy gives no network isolation at all, and nothing in the chart can tell you that.

## 16. Redact at collection, before anything else sees it
- **Chose:** redact secrets from evidence as it is collected, so the model, traces and episodes only ever see the redacted text.
- **Cost:** redaction is pattern based; an unusual secret format can slip through. The raw evidence kept for replay is also redacted.
- **Tested:** a secret in a log never reaches the model request (`test_trace_safety.py`).

## 17. Routine SRE reports reuse the read tools, with no new write path
- **Chose:** `scan`, `changes`, `stats` and `handoff` are built from the existing read-only MCP tools and the incident tables, exposed as `/ops/*` and CLI commands.
- **Why:** they inherit the gateway, the namespace allowlist and the audit, so adding them widened no access except one read tool (`list_workloads`).
- **Cost:** `changes` sees only what Kubernetes keeps (ReplicaSet revisions, scaling and warning events); ConfigMap edits and StatefulSet updates are invisible, and it says so.
- **Tested:** fakes and one run on the kind lab; `stats` and `handoff` are not yet run on real incident data.

## 18. Per-pod SPIFFE identity with impersonation (built, not deployed)
- **Chose:** a fresh JWT-SVID per request, validated by SPIRE, and the MCP server impersonates the caller's SPIFFE ID to the Kubernetes API.
- **Why:** the API server and its audit log then see the real caller, and read RBAC is granted per identity instead of to one shared ServiceAccount.
- **Cost:** SPIRE to operate, a CSI socket in each pod, and an impersonation permission that must stay limited to listed users and one group.
- **Status:** `identity.mode=spiffe` is opt-in; the default stays ServiceAccount plus TokenReview. See also decision 5.
