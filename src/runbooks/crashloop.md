---
title: "CrashLoopBackOff: application exits"
categories: [crashloop_app_error]
---
## Symptoms
CrashLoopBackOff, restartCount rising, exit code 1 or another non-137 code.
## Check
- `pod_logs` with previous=true: the last error before exit.
- `describe_pod`: exit code, env, command/args.
## Usual causes
Application error, bad flags, unreachable dependency at startup, missing config (see config_error).
## Safe fix
Fix the code or config the log names. A rollout restart does not fix a deterministic crash.
