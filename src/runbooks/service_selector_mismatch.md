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
Set the Service selector to the labels the intended pods carry (patch_service_selector, with approval). Verify EndpointSlices become ready; roll back otherwise.
