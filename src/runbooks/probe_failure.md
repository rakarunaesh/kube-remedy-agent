---
title: "Failing readiness or liveness probe"
categories: [probe_failure]
---
## Symptoms
Pod Running but not Ready (readiness), or restarts with probe failure events (liveness); Service has no endpoints.
## Check
- `describe_pod`: probe path, port, timing; events 'Readiness probe failed'.
- Compare the probe port with the container port.
## Usual causes
Wrong path or port, initialDelay too short for slow start, dependency not ready.
## Safe fix
Correct the probe in the manifest. Do not delete the probe to make the alert stop.
