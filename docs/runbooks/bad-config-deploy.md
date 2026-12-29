# Bad config deploy

**Alarm:** `processing-errors`, or `intake-errors` when validation is hit

## What you see

Most jobs fail in one stage, starting minutes after a deploy. The error is often a `TypeError` or `KeyError`. It can also look like a normal check that suddenly rejects everything.

## Check

1. `scripts/stage_health.sh`: is one stage failing for nearly every job?
2. `scripts/log_triage.sh --job <id>`: the first line of an attempt gives the config version and its age.
3. Compare `config/v<new>.json` with the previous version in the bucket.

## Fix

Point `config/active.json` back to the previous version. Do not edit the broken version in place: the audit trail needs it.

## Confirm

Retry the failed jobs: `POST /jobs/<id>/retry`. Then run `scripts/stage_health.sh` and wait until the stage is `ok`.

## Escalate

Escalate to whoever deployed the config. If the rollback does not help within one retry, the config was not the cause: go back to the log.
