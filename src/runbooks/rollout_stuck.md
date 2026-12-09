---
title: "Rollout is stuck"
categories: [rollout_stuck]
---
## Symptoms
Deployment condition Progressing=False (ProgressDeadlineExceeded); new ReplicaSet has 0 ready.
## Check
- `list_replicasets`: compare old vs new ReplicaSet.
- `list_pods`/`describe_pod` of the new pods: image, probe, events.
## Usual causes
New revision has a bad image, a failing probe, or too little capacity.
## Safe fix
`kubectl rollout undo` returns to the previous revision; then fix the new revision.
