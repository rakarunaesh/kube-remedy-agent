---
title: "PVC Pending"
categories: [pvc_provisioning_failed]
---
## Symptoms
PVC Pending, pod Pending with 'unbound immediate PersistentVolumeClaims'.
## Check
- `get_pvc`: storageClassName, events (ProvisioningFailed). `get_storageclass`: exists? provisioner?
## Usual causes
Nonexistent StorageClass, no default class, provisioner failing, zone mismatch.
## Safe fix
Use an existing StorageClass. PVC spec is immutable: recreate the claim (human decision).
