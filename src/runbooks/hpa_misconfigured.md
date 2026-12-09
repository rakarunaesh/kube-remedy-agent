---
title: "HPA cannot compute metrics"
categories: [hpa_misconfigured]
---
## Symptoms
HPA shows `<unknown>` metrics or sits at maxReplicas.
## Check
- `get_hpa` conditions (ScalingActive, AbleToScale); target's resource requests.
## Usual causes
Target has no CPU requests, metrics-server missing, max too low.
## Safe fix
Set requests on the target or fix metrics; raise max if load is real.
