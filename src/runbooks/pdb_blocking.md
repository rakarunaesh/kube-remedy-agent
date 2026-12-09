---
title: "PodDisruptionBudget blocks disruption"
categories: [pdb_blocking]
---
## Symptoms
`disruptionsAllowed` is 0; drain or rollout waits.
## Check
- `list_pdbs`: minAvailable/maxUnavailable vs current healthy; pods behind it.
## Usual causes
minAvailable equals replicas, or pods already unhealthy so no budget remains.
## Safe fix
Relax the PDB or restore the unhealthy pods; do not delete the PDB to push a drain.
