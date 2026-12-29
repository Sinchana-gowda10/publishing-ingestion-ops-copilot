# Missing min_cover key in quality_check stage

> Draft from synthetic incident INK-900026 (llm). An operator must review it before it joins `kb/`.

## Symptoms

- quality_check stage raised a KeyError for the missing key 'min_cover'
- job failed with status FAILED
- attempts=1

## Root cause

The cover image size was below the minimum required, causing the KeyError in the quality_check stage.

## Fix

- Upload a cover image that meets the minimum size requirements

## Prevention

- Verify cover image size before submitting the job
- Add validation to ensure cover image meets minimum size requirements

## Evidence

    ERROR [quality_check] KeyError: 'min_cover'
    job_id=INK-900026 status=FAILED failed_stage=quality_check attempts=1 config_version=v43
