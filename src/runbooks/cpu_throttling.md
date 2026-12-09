---
title: "CPU throttling"
categories: [cpu_throttling]
---
## Symptoms
High latency or slow responses with no restarts; container CPU near its limit.
## Check
- `top_pod` vs CPU limit; `describe_pod` limits.
## Usual causes
CPU limit too low for the workload's load.
## Safe fix
Raise the CPU limit or request after checking usage.
