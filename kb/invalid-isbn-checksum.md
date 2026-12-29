# ISBN checksum failures

## Symptoms

Validation stops with 'failed checksum' and shows the last digit found and the digit computed.

## Cause

The ISBN was mistyped, or two digits were swapped.

## Fix

The author corrects the ISBN and resubmits. Retrying without a change fails again.
