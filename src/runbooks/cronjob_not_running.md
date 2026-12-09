---
title: "CronJob not running"
categories: [cronjob_not_running]
---
## Symptoms
CronJob has no recent runs; `lastScheduleTime` is old.
## Check
- `get_cronjob`: suspend, schedule, concurrencyPolicy, startingDeadlineSeconds, lastScheduleTime.
## Usual causes
Suspended, invalid schedule, a stuck earlier Job with concurrencyPolicy Forbid, missed start deadline.
## Safe fix
Unsuspend or fix the schedule; clear the stuck Job.
