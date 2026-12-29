# Job schema migration v1 to v2

v1 packed several facts into strings: `state="FAILED:publish"`, `err="StorefrontError|HTTP 503"`, and numbers stored as
text. v2 has a field for each fact, a `schema_version`, and an index on `status`, so failed jobs can be queried without
reading the whole table.

| Step | Command | Safe because |
|---|---|---|
| 1. Dry run | `copilot migrate backfill --dry-run` | Only counts |
| 2. Backfill | `copilot migrate backfill` | Never overwrites a v2 item, so it can be repeated |
| 3. Verify | `copilot migrate verify` | Compares counts, then converts every v2 item back and compares it with v1 |
| 4. Cut over | `copilot migrate cut-over` | Refused unless verification passes. Changes one pointer |
| 5. Roll back, if needed | `copilot migrate roll-back` | Copies jobs written after the cut-over back to v1, then moves the pointer |

These commands need `AWS_ENDPOINT_URL` to point at a moto server. `copilot migrate rehearse` runs everything in a sandbox,
including a rollback and a second cut-over.

## Rehearsal result

From `reports/migration.json`, 500 synthetic v1 items:

| Check | Result |
|---|---|
| Dry run | 500 to write, 0 written |
| Backfill | 500 written, 0 unreadable |
| Second backfill | 0 written, 500 skipped |
| Verification | 500 and 500 items, 0 missing, 0 different |
| Rollback after 5 new jobs | 5 copied back, 505 visible in v1 |
| Verification after the rollback | 505 and 505 items, 0 different |

**Limit:** pause ingestion between the last backfill and the cut-over. A job that changes in v1 in that gap makes the
verification fail, which blocks the cut-over but does not repair the item.
