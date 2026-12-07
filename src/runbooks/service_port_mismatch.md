---
title: "Service targetPort does not match the container"
categories: [service_port_mismatch]
---
## Symptoms
Endpoints exist but connections are refused or time out.
## Check
- `get_service`: targetPort. `get_pod`: containerPort and probe port.
## Usual causes
targetPort typo or a port renamed in the Deployment.
## Safe fix
Correct targetPort in the Service manifest. Only selector fixes are automated here; a port change goes through a human.
