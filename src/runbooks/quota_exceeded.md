---
title: "ResourceQuota exceeded"
categories: [quota_exceeded]
---
## Symptoms
ReplicaSet FailedCreate 'exceeded quota'; pods missing.
## Check
- `get_resourcequota`: used vs hard.
## Usual causes
Quota too small or leaked objects consuming it.
## Safe fix
Free usage or raise the quota; human decision.
