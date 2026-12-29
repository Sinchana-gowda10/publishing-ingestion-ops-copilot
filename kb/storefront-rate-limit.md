# Storefront rate limit

## Symptoms

Publish stops with HTTP 429 and a Retry-After value.

## Cause

Too many requests were sent to one storefront.

## Fix

Wait for the Retry-After time, lower the publishing rate, then retry.
