# Post-incident review: a silent storefront was the slowest fault to detect

> Game day exercise on an emulated platform. Times are UTC, 29 December 2026, from `reports/game_day.json`.

## Summary

The UK storefront stopped answering connection attempts. The right alarm fired, but only after 5.0 seconds. The other
four faults of that game day took between 0.7 and 2.2 seconds.

| Time | Event |
|---|---|
| 07:35:42.425 | 20 healthy jobs done, no alarm. Fault injected |
| 07:35:47.438 | `publish-errors` fires. 3 of 4 jobs have failed |
| 07:35:47.592 | The rules diagnoser names `tcp_connection_timeout` |
| 07:35:47.607 | Fault removed |
| 07:35:48.181 | All 3 failed jobs published on retry |

## Impact

Three synthetic jobs were delayed. While the fault lasted, each affected job held its worker for more than a second.

## Cause

A refused connection fails at once, but a silent host uses up the full connect timeout: 0.4 seconds, three times per
job. Jobs run one after another in this exercise, so few of them finished and the error rate rose slowly. It took only
four jobs to fire the alarm. The delay came from the waiting, not from the alert rule.

## What went well

- The connect timeout is short. With a common default of several seconds, detection would have taken far longer.
- The log says "no TCP connection", so it cannot be confused with an HTTP 504 from the storefront.

## Actions

| Action | State |
|---|---|
| Keep the connect timeout at 0.4 s and describe the waiting in the runbook | Done in `docs/runbooks/storefront-connect-timeout.md` |
| Skip a storefront for a short time after repeated timeouts (circuit breaker) | Open, not built in this project |
| Probe each storefront on a schedule, so detection does not depend on job traffic | Open, not built in this project |
