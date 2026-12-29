# Job table throttling

**Alarm:** `intake-errors`, `processing-errors` or `publish-errors`, depending on the stage

## What you see

Any stage fails with `ProvisionedThroughputExceededException` after three attempts. A single WARN that recovered needs no action.

## Check

1. `scripts/log_triage.sh --job <id>`: is it the last ERROR, or only a WARN?
2. Is a bulk load, backfill or month-end run writing to the table right now?

## Fix

Pause the bulk writer, or raise the table's write capacity. Jobs are safe to retry: each stage can run twice.

## Confirm

Retry the failed jobs: `POST /jobs/<id>/retry`. Then run `scripts/stage_health.sh` and wait until the stage is `ok`.

## Escalate

Escalate to the table owner if throttling returns after the bulk writer has stopped.
