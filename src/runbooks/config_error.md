---
title: "Missing or wrong configuration"
categories: [missing_env_var,config_error,missing_secret_or_key,missing_config_volume]
---
## Symptoms
CreateContainerConfigError, FailedMount, a log line naming an unset variable or a missing key.
## Check
- `describe_pod` and `pod_events`: which ConfigMap/Secret/key is missing.
- Secret contents are never read by this agent; check only that the object and key exist by name.
## Usual causes
ConfigMap or Secret not created, wrong name, key typo, wrong namespace.
## Safe fix
Create or correct the object, then let the pod restart. No automatic action exists for this; a human changes the manifest (GitOps: change it in Git).
