---
title: "StatefulSet not ready"
categories: [statefulset_stuck]
---
## Symptoms
StatefulSet readyReplicas < replicas; pod-N waits for pod-(N-1).
## Check
- `get_statefulset`; the first not-Ready pod: events, probe, PVC.
## Usual causes
Ordered startup blocked by one failing pod, PVC pending, probe failing.
## Safe fix
Fix the first failing pod; do not delete PVCs.
