---
title: "RBAC forbidden"
categories: [rbac_forbidden]
---
## Symptoms
Logs or events show `is forbidden: User ... cannot <verb> resource`.
## Check
- The exact verb, resource and subject in the error; the Role and RoleBinding.
## Usual causes
Missing Role/RoleBinding, wrong ServiceAccount.
## Safe fix
Grant only the single verb and resource named in the error.
