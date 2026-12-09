# Security

## Threat model (plain language)

KubeOps Agent investigates incidents in a Kubernetes cluster and recommends fixes. It never applies them. The design assumes
the LLM can be wrong, manipulated, or malicious, and limits what that can cost.

- **The LLM never runs tools.** It produces text and structured proposals. A deterministic runner
  calls tools; the model cannot name a tool, command, or credential to execute.
- **Read-only by construction.** Investigation goes through our own MCP server whose Kubernetes
  identity can only `get`/`list` a fixed set of resources in configured lab namespaces. It has no
  access to Secrets, no exec, and no write verbs. This is enforced by RBAC, not by prompt.
- **Gateway is deny-by-default.** Each caller identity has an explicit tool allow-list; anything
  not listed is refused, and `never_allow` tools (such as `get_secret`) are refused for everyone.
- **No write path at all.** No identity holds a write verb (a test checks every RBAC rule we ship), and
  no code path runs a mutating kubectl verb. A recommended fix is text rendered by code from validated fields;
  a human reads it and runs it. Callers are verified with audience-scoped projected ServiceAccount
  tokens (TokenReview) or per-pod SPIFFE IDs.
- **Redaction.** Evidence is scrubbed of secrets and credential-shaped strings before it reaches
  the model, logs, or stored memory.
- **Prompt injection stance.** Cluster data (logs, events, annotations) is untrusted and can contain
  instructions aimed at the model. We do not rely on the model ignoring them: injected text cannot
  widen RBAC or add tools, and a recommended command can only be one of five fix kinds in our own namespace.
  Worst case is a wrong diagnosis or a bad recommendation that a human reads before running.
- **Isolation.** Faults are injected only in a disposable lab namespace. Pods run non-root with a
  read-only root filesystem, no capabilities, and NetworkPolicies limit who may talk to MCP.

## Known limits

- The agent API uses one shared API key, so the audit trail does not identify individual users.
- Agent egress to the LLM API is open on TCP 443 to any destination (no stable IPs). A compromised
  agent could exfiltrate data it can see (redacted evidence) to arbitrary HTTPS hosts.
- The LLM API key is a Kubernetes Secret, readable by anyone with Secret access in the release namespace.
- Evidence sent to the LLM provider leaves your cluster; redaction is best-effort pattern matching.
- Not designed for production clusters or multi-tenant use without further review.

## Reporting a vulnerability

Email `<security contact>` with details and reproduction steps. Please do not open public issues for
vulnerabilities. We aim to acknowledge within 5 business days.

## Supported versions

Only the latest release on `main` receives security fixes (pre-1.0).
