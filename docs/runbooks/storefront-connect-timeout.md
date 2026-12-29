# No connection to a storefront

**Alarm:** `publish-errors`, later `stage-latency-p95`

## What you see

Publish fails with `no TCP connection after ...s (connect timeout)`. Jobs also get slow, because every attempt waits for the timeout.

## Check

1. `scripts/network_check.sh <storefront URL>`: DNS is `ok`, TCP fails.
2. Test the same host from another network. If it answers there, the block is on our side.
3. Look for recent firewall or routing changes.

## Fix

Undo the network change, or wait for the storefront's host to return.

## Confirm

Retry the failed jobs: `POST /jobs/<id>/retry`. Then run `scripts/stage_health.sh` and wait until the stage is `ok`.

## Escalate

Escalate to the network owner when the host answers from elsewhere, otherwise to the storefront contact.
