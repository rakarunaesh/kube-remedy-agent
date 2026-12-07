---
title: "Admission webhook denied the request"
categories: [admission_denied]
---
## Symptoms
Deployment has desired replicas but no pods; ReplicaSet condition FailedCreate naming a webhook.
## Check
- `list_replicasets`: the denial message. `list_webhook_configurations`: failurePolicy, scope, backing Service.
## Usual causes
Policy violation (for example missing label, privileged, no limits) or a webhook whose Service is down with failurePolicy=Fail.
## Safe fix
Make the object comply with the policy, or restore the webhook backend. Never disable the webhook from the agent.
