# Runbooks

These five cover the faults practised on the game day. They are the ones an operator has to act on or wait out.

| Alarm | Start with |
|---|---|
| `processing-errors` | [Bad config deploy](bad-config-deploy.md) |
| `intake-errors` | [Job table throttling](table-throttling.md), then [Bad config deploy](bad-config-deploy.md) |
| `publish-errors` | Run `scripts/network_check.sh <storefront URL>`. DNS fails: [name does not resolve](storefront-dns.md). TCP fails: [no connection](storefront-connect-timeout.md). TLS fails: [certificate rejected](storefront-certificate.md). HTTP fails: wait for the storefront, then retry |
| `stage-latency-p95` | [No connection to a storefront](storefront-connect-timeout.md) |
| `ingestion-success` | `scripts/stage_health.sh` shows which stage is failing |

First steps for any alarm:

1. `scripts/stage_health.sh` shows which stage fails.
2. `scripts/log_triage.sh --job <id>` shows what a failed job says.
3. `copilot diagnose <id>` suggests a cause and quotes its evidence. Check the quotes before you act.

Faults in the author's own files or details need no runbook: `copilot reply <id>` drafts the message to the author.
