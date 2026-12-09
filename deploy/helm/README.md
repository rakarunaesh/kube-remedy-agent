# kubeops Helm chart

Three workloads, three identities. One release per namespace (fixed resource names).

    kubectl create namespace kubeops
    kubectl -n kubeops create secret generic kubeops-agent-secrets \
      --from-literal=LLM_API_KEY=... --from-literal=DATABASE_URL=... --from-literal=API_KEY=...
    helm install kubeops deploy/helm/kubeops -n kubeops \
      --set image.agent.repository=<registry>/kubeops-agent \
      --set image.mcp.repository=<registry>/kubeops-mcp \
      --set 'lab.namespaces={boutique-lab}'

Images come from `Dockerfile.agent` and `Dockerfile.mcp` (there is no executor; nothing here writes to the cluster).
Postgres is not part of the chart: point `DATABASE_URL` at one (and add an egress
rule via `agent.egress.extra`).

## Key values

| value | meaning |
|-------|---------|
| `lab.namespaces` | namespaces MCP may read; one read-only Role/RoleBinding each |
| `secrets.existingSecret` | Secret with `LLM_API_KEY`, `DATABASE_URL`, `API_KEY` (optional `MCP_K8S_TOKEN`) |
| `policy` | gateway policy rendered to a ConfigMap (deny by default, `never_allow` wins) |
| `agent.ingressFrom` | extra NetworkPolicy peers allowed to reach the agent on 8000 |
| `agent.egress.llmPorts` / `.extra` | agent egress ports to the LLM API / extra egress rules |
| `networkPolicy.enabled` | default-deny ingress plus the allow rules below |

## What each identity can do

| identity | Kubernetes permissions |
|----------|------------------------|
| `kubeops-agent` | none. No RBAC, no mounted API token. Holds one projected token (audience `kubeops-mcp`, 1h) that only proves who it is to the MCP server |
| `kubeops-mcp` | `get`/`list` on pods, pod logs, events, services, PVCs, resourcequotas, deployments, replicasets, jobs, HPAs, PDBs, endpointslices, networkpolicies, ingresses, pod metrics in `lab.namespaces`; `get`/`list` storageclasses and nodes cluster-wide; `create` tokenreviews. No Secrets, no exec, no write |

## Network

Default-deny ingress in the release namespace. Only agent pods reach MCP (8080). The agent accepts traffic from its own namespace plus `agent.ingressFrom`. Egress is
restricted for the agent (DNS, MCP, TCP 443) and for MCP (DNS, kube-apiserver ports).
Known limit: agent egress to 443 is open to any destination because the LLM API has no stable IPs.

## Validate

    helm lint deploy/helm/kubeops
    helm template kubeops deploy/helm/kubeops -n kubeops
