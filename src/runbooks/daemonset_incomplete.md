---
title: "DaemonSet incomplete"
categories: [daemonset_incomplete]
---
## Symptoms
desiredNumberScheduled > numberReady or nodes missing a pod.
## Check
- `get_daemonset`; `list_nodes` taints and conditions; pod events.
## Usual causes
Taints without tolerations, node selector, insufficient node resources, image pull on a node.
## Safe fix
Add the toleration or fix the node cause named in events.
