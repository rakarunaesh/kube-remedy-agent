---
title: "Init container failing"
categories: [init_container_failure]
---
## Symptoms
Pod shows Init:CrashLoopBackOff or Init:Error; main container never starts.
## Check
- `describe_pod`: init container state and exit code; `pod_logs` of the init container.
## Usual causes
Init command fails, dependency not reachable, wrong config.
## Safe fix
Fix the init step named in its logs.
