---
title: "NetworkPolicy blocking traffic"
categories: [network_policy_blocking]
---
## Symptoms
Connection timeouts between pods that are otherwise healthy.
## Check
- `list_networkpolicies`: default-deny and allow rules for the source and destination labels.
## Usual causes
Default-deny without an allow rule for this flow.
## Safe fix
Add the narrowest allow rule; never delete the default-deny.
