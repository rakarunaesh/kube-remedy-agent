---
title: "Service selector does not match pods"
categories: [service_selector_mismatch]
---
## Symptoms
Service exists, endpoints empty, pods Running and Ready.
## Check
- `get_service`: selector. `list_pods`: pod labels. Compare key by key (typos, version suffixes).
## Usual causes
Typo in the selector or in the pod template labels after a rename.
## Safe fix
Set the Service selector to the labels the intended pods carry (`patch_service_selector`, a command a person runs). Verify EndpointSlices become ready; undo with the previous selector otherwise.
