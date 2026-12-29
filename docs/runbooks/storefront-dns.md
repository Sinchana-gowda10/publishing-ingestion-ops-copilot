# Storefront name does not resolve

**Alarm:** `publish-errors`

## What you see

Publish fails with `getaddrinfo failed` (Windows) or `Name or service not known` (Linux) for one storefront.

## Check

1. `scripts/network_check.sh <storefront URL>`: it stops at `FAIL DNS`.
2. Check the hostname in the endpoint settings for a typing mistake.
3. Resolve the name from another network, to tell a local resolver problem from a missing record.

## Fix

Correct the endpoint setting, or ask the storefront to restore its DNS record. Do not hard-code an IP address: certificate checks would fail.

## Confirm

Retry the failed jobs: `POST /jobs/<id>/retry`. Then run `scripts/stage_health.sh` and wait until the stage is `ok`.

## Escalate

Escalate at once to the storefront contact. Retrying does not help while the name is gone.
