# Bad config deploy

## Symptoms

Many jobs fail in one stage within minutes of a new config version. The error is often a TypeError or KeyError, or a check that used to pass now fails for most jobs.

## Cause

A config change has a wrong type, a missing key or a wrong value.

## Fix

An operator rolls back to the previous config version, then retries the failed jobs.
