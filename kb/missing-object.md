# Stored file is missing

## Symptoms

A stage stops with NoSuchKey on GetObject.

## Cause

A manuscript or converted file was deleted or never written.

## Fix

An operator finds out what removed the object, restores it or runs the job again from upload, then retries.
