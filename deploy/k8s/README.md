# Cluster manifests (Day 1-2)

Apply in order, against the lab cluster only:

    kubectl apply -f deploy/k8s/lab-namespace.yaml -f deploy/k8s/kubeops-namespace.yaml
    kubectl apply -f deploy/k8s/mcp-rbac.yaml

Verify the identity is read-only (needs impersonation rights):

    kubectl auth can-i get pods    -n boutique-lab --as=system:serviceaccount:kubeops:kubeops-mcp   # yes
    kubectl auth can-i get secrets -n boutique-lab --as=system:serviceaccount:kubeops:kubeops-mcp   # no
    kubectl auth can-i delete pods -n boutique-lab --as=system:serviceaccount:kubeops:kubeops-mcp   # no

The executor identity (get + patch on Services in the lab namespace only) is separate and optional:

    kubectl apply -f deploy/k8s/executor-rbac.yaml
    kubectl auth can-i patch services -n boutique-lab --as=system:serviceaccount:kubeops:kubeops-executor   # yes
    kubectl auth can-i patch deployments -n boutique-lab --as=system:serviceaccount:kubeops:kubeops-executor # no
    kubectl auth can-i get pods -n boutique-lab --as=system:serviceaccount:kubeops:kubeops-executor          # no

## Postgres (kind or any cluster with a default StorageClass)

The agent needs a PostgreSQL database; the chart does not include one. On EKS use RDS or Aurora and put its URL
in `kubeops-agent-secrets` (`DATABASE_URL`, with `?sslmode=require`), then skip this section.

For a lab cluster, run Postgres as a StatefulSet with a volume, so a restart does not wipe incidents:

    kubectl -n kubeops create secret generic postgres-credentials \
      --from-literal=POSTGRES_USER=copilot --from-literal=POSTGRES_PASSWORD=<password> \
      --from-literal=POSTGRES_DB=copilot
    kubectl apply -f deploy/k8s/postgres.yaml
    kubectl -n kubeops rollout status statefulset/postgres

`DATABASE_URL` in `kubeops-agent-secrets` must match, for example
`postgresql+psycopg://copilot:<password>@postgres.kubeops.svc:5432/copilot`.

Run the migration as a Job (no port-forward needed; uses the agent image and the same Secret):

    kubectl -n kubeops delete job kubeops-migrate --ignore-not-found
    kubectl apply -f deploy/k8s/migrate-job.yaml
    kubectl -n kubeops wait --for=condition=complete job/kubeops-migrate --timeout=120s

Rerun the Job after every image upgrade that adds a migration.

Notes:
- The data lives on the PVC `data-postgres-0` (1Gi). It survives pod and container restarts. It is lost if you
  delete the PVC (`kubectl delete pvc data-postgres-0`) or the cluster.
- The agent's NetworkPolicy must allow Postgres: install the chart with `-f deploy/helm/kubeops/values-kind.yaml`.
  A blocked database now fails within about 5 seconds with a connection error in the agent log; before this it
  hung silently at startup.
- Backups are not set up. For anything you want to keep, use `pg_dump` or a managed database.
