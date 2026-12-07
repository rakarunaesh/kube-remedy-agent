---
title: "OOMKilled: container memory limit"
categories: [oom_killed]
---
## Symptoms
Restarts with exit code 137 and lastState reason OOMKilled; memory at or near the limit.
## Check
- `describe_pod`: lastState.terminated.reason, resources.limits.memory.
- `top_pod`: usage against the limit. Compare with requests.
- Node memory pressure is a different cause (see node_pressure).
## Usual causes
Limit lower than the working set; a leak that grows until the limit; a sudden load increase.
## Safe fix
Raise the memory limit (patch_resources) after a human confirms the real working set. A restart only buys time. Never remove the limit.
