---
title: "Node NotReady or under pressure"
categories: [node_not_ready,node_resource_pressure]
---
## Symptoms
Several pods on one node failing or evicted; node conditions NotReady, DiskPressure or MemoryPressure.
## Check
- `get_node_conditions` before looking at individual pods.
## Usual causes
Kubelet down, disk full, node memory exhausted.
## Safe fix
Cordon/drain and repair or replace the node: infrastructure action, not available to this agent.
