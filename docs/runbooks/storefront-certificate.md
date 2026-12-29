# Storefront certificate rejected

**Alarm:** `publish-errors`

## What you see

Publish fails with `CERTIFICATE_VERIFY_FAILED`. The rest of the message says why: expired, self-signed or a name mismatch.

## Check

1. `scripts/network_check.sh <storefront URL>`: DNS and TCP are `ok`, TLS fails.
2. Check that our own clock is right: a wrong clock makes good certificates look expired.

## Fix

The storefront has to install a valid certificate. **Never turn off verification**, not even for a short time: the job sends prices and unpublished titles.

## Confirm

Retry the failed jobs: `POST /jobs/<id>/retry`. Then run `scripts/stage_health.sh` and wait until the stage is `ok`.

## Escalate

Escalate at once to the storefront contact. A self-signed certificate on a public storefront can also mean that traffic is being intercepted, so tell security too.
