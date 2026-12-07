#!/usr/bin/env bash
# Usage: KUBE_CONTEXT=<ctx> ./inject.sh <fault-id>|all     (fault-id e.g. pod-01, net-02, ok-01)
# Applies lab fault manifests to the boutique-lab namespace ONLY.
set -euo pipefail

NAMESPACE="boutique-lab"
: "${KUBE_CONTEXT:?KUBE_CONTEXT must be set (the lab cluster context); refusing to run}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
K=(kubectl --context "$KUBE_CONTEXT")

[ $# -eq 1 ] || { echo "usage: inject.sh <fault-id>|all" >&2; exit 2; }
target="$1"

"${K[@]}" get namespace "$NAMESPACE" >/dev/null 2>&1 || \
  { echo "namespace $NAMESPACE not found in context $KUBE_CONTEXT; apply deploy/k8s/lab-namespace.yaml first" >&2; exit 1; }

shopt -s nullglob
if [ "$target" = "all" ]; then
  files=("$HERE"/faults/*.yaml)
else
  [[ "$target" =~ ^[a-z]+-[0-9]+$ ]] || { echo "invalid fault id: $target" >&2; exit 2; }
  files=("$HERE"/faults/"$target"-*.yaml)
fi
[ ${#files[@]} -gt 0 ] || { echo "no manifest for fault: $target" >&2; exit 1; }

for f in "${files[@]}"; do
  echo "injecting $(basename "$f") into $NAMESPACE (context $KUBE_CONTEXT)"
  "${K[@]}" apply -n "$NAMESPACE" -f "$f"
done
