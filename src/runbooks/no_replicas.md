---
title: "Deployment has no available replicas"
categories: [dependency_down,unschedulable,quota_exceeded]
---
## Symptoms
Deployment shows 0 available; ReplicaSet may not create pods.
## Check
- `get_deployment` conditions; `list_replicasets` desired vs ready; `namespace_events` for FailedCreate.
## Usual causes
Quota, admission webhook, bad image, unschedulable pods.
## Safe fix
Fix the blocking cause named in the events; do not scale blindly.
