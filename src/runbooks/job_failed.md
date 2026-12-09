---
title: "Job failed"
categories: [job_failed]
---
## Symptoms
Job has Failed condition (BackoffLimitExceeded) or deadline exceeded.
## Check
- `get_job`: conditions, backoffLimit, failed count.
- Logs of a failed pod; events.
## Usual causes
Application error, bad command, missing config, too-low backoffLimit/deadline.
## Safe fix
Fix the cause, then recreate the Job from its manifest.
