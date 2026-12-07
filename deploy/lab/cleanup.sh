#!/usr/bin/env bash
# Usage: KUBE_CONTEXT=<ctx> ./cleanup.sh [boutique-lab]
# Deletes everything labelled kubeops.io/lab=true in boutique-lab. Refuses any other namespace.
set -euo pipefail

NAMESPACE="boutique-lab"
: "${KUBE_CONTEXT:?KUBE_CONTEXT must be set (the lab cluster context); refusing to run}"
if [ $# -gt 0 ] && [ "$1" != "$NAMESPACE" ]; then
  echo "refusing: only namespace $NAMESPACE is allowed (got '$1')" >&2
  exit 2
fi
K=(kubectl --context "$KUBE_CONTEXT")

echo "deleting kubeops.io/lab=true objects in $NAMESPACE (context $KUBE_CONTEXT)"
"${K[@]}" delete deployments,services,pods,persistentvolumeclaims,configmaps \
  -n "$NAMESPACE" -l kubeops.io/lab=true --ignore-not-found
