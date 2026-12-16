# Backend EC2 night/weekend stop

Cost saving: `algo-backend` (t3.medium, `i-0f344752a1ca2811b`) is stopped
**00:10 IST Tue–Sat** (i.e. just after midnight on Mon–Fri nights) and started **08:15 IST Mon–Fri**.
A Friday-night stop therefore lasts until Monday 08:15. (Changed 16 Dec 2026 from 23:59: the
00:05 `TradingSchedule-StopAllEC2Night` and MCX_Gold_Trend's ~23:56 report need the backend, so it
goes down 5 minutes after the trading servers.)

Why it is safe: the instance has an Elastic IP (stable across stop/start),
the backend service, Docker, Nginx and the SSM agent are enabled at boot,
and the DB lives on the instance's EBS volume. The first schedule that
needs the backend is `TradingSchedule-StartAllEC2` at 08:30 IST, 15 minutes
after the start.

The start/stop is done directly by EventBridge Scheduler (not the
orchestrator Lambda, which needs the backend up to read the server list),
using a dedicated role limited to this one instance.

## Create (16 Dec 2026: done with the CLI user, no new role)

The CLI user cannot create roles, but may put policies on `TradingSchedulerRole`, so the backend
start/stop permission is added to that role as an extra inline policy and both targets use it:

```bash
aws iam put-role-policy --role-name TradingSchedulerRole \
  --policy-name BackendPower --policy-document file://iam_backend_power_policy.json
# then the two create-schedule commands below (step 2)
```

### Original plan (admin identity — separate role, not used)

```bash
# 1. role (trust policy is the same one the other schedules use)
aws iam create-role --role-name TradingBackendPowerSchedulerRole \
  --assume-role-policy-document file://iam_scheduler_role.json
aws iam put-role-policy --role-name TradingBackendPowerSchedulerRole \
  --policy-name BackendPower --policy-document file://iam_backend_power_policy.json

# 2. schedules
aws scheduler create-schedule --region ap-south-1 --name TradingSchedule-StopBackend \
  --schedule-expression "cron(10 0 ? * TUE-SAT *)" \
  --schedule-expression-timezone "Asia/Kolkata" \
  --flexible-time-window file://flex-off.json \
  --target file://target-stop-backend.json

aws scheduler create-schedule --region ap-south-1 --name TradingSchedule-StartBackend \
  --schedule-expression "cron(15 8 ? * MON-FRI *)" \
  --schedule-expression-timezone "Asia/Kolkata" \
  --flexible-time-window file://flex-off.json \
  --target file://target-start-backend.json
```

## Before enabling

- Gold (MCX) strategies run to ~23:30: make sure the 15:30 / 15:33 / 16:00
  stop schedules do not stop them (see `exclude_algos` in the orchestrator).
- Day-end reports / heartbeats for late strategies must finish before 23:59.

## Verify / roll back

```bash
aws scheduler list-schedules --region ap-south-1 --query 'Schedules[].[Name,State]' --output text
# roll back: delete both schedules; the backend then simply stays on
aws scheduler delete-schedule --region ap-south-1 --name TradingSchedule-StopBackend
aws scheduler delete-schedule --region ap-south-1 --name TradingSchedule-StartBackend
```

Note: the Elastic IP is billed (~$0.005/hr) while the instance is stopped.
