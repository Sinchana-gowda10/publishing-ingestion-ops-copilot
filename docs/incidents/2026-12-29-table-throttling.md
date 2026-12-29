# Post-incident review: throttling was caught by the wrong alarm

> Game day exercise on an emulated platform. Times are UTC, 29 December 2026, from `reports/game_day_run1.json`.

## Summary

The job table rejected writes during `validate_metadata` for about half of the jobs. An alarm fired after 2.7 seconds,
but it was the general `ingestion-success` alarm. The alarm meant for this case, `intake-errors`, stayed silent.
Nobody would have been pointed to the right runbook.

| Time | Event |
|---|---|
| 07:33:50.446 | 20 healthy jobs done, no alarm. Fault injected |
| 07:33:53.176 | `ingestion-success` fires. 6 of 9 jobs have failed |
| 07:33:53.306 | The rules diagnoser names `dynamodb_throttling` |
| 07:33:53.319 | Fault removed |
| 07:33:54.524 | All 6 failed jobs published on retry |

## Impact

Six synthetic jobs were delayed. None was lost.

## Cause

`intake-errors` added up the errors of `upload` and `validate_metadata` and divided by the runs of both. `upload` was
healthy, so it hid half of the error rate of `validate_metadata`.

## What went well

- The broader success alarm acted as a safety net.
- Every failed job could be retried without any clean-up.

## Actions

| Action | State |
|---|---|
| Alert on the worst stage instead of the average, for `intake-errors` and `processing-errors` | Done in `src/inkwell/slo.py` |
| Add a test that throttling fires `intake-errors` | Done in `tests/test_operations.py` |
| Repeat the game day | Done: `intake-errors` fired after 2.2 s (`reports/game_day.json`) |
