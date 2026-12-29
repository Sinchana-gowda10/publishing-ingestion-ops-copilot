# Job table throttling

## Symptoms

PutItem fails with ProvisionedThroughputExceededException after three attempts.

## Cause

Writes to the job table exceeded its capacity.

## Fix

Retry later with backoff. If it repeats, raise write capacity. A single WARN that recovered needs no action.
