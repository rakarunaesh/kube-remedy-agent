---
title: "Pod Pending: FailedScheduling"
categories: [unschedulable]
---
## Symptoms
Pod Pending with FailedScheduling events.
## Check
- `pod_events`: the scheduler message (insufficient cpu/memory, node affinity/selector, untolerated taint, volume).
- `get_node_conditions`: allocatable, taints.
## Usual causes
Requests too large, nodeSelector with no matching node, taint without toleration, PVC unbound.
## Safe fix
Fix the selector/toleration/requests in the manifest or add capacity. Human decision.
