# Report

All data is synthetic and all AWS services are emulated. Inkwell Press is fictional. Every number below comes from a
command that was run on 29 December 2026, except the manual hours, which are an estimate.

## Links

| | |
|---|---|
| Repository | https://github.com/Sinchana-gowda10/publishing-ingestion-ops-copilot |
| Release | https://github.com/Sinchana-gowda10/publishing-ingestion-ops-copilot/releases/tag/v1.0.0 |
| Live page | https://sinchana-gowda10.github.io/publishing-ingestion-ops-copilot/ |

**The live page and the container image appear only after the owner approves the production deployment of `v1.0.0`.**
When this report was committed, that approval had not been given.

## Quality

Figures are from [CI run 52477393086](https://github.com/Sinchana-gowda10/publishing-ingestion-ops-copilot/actions/runs/52477393086),
the last run before this report was committed.

| Check | Result |
|---|---|
| CI | All jobs passed |
| Tests | 90 passed, on Python 3.11 and on 3.12 |
| Coverage, with branches | 95% |
| ruff and shellcheck | Passed. shellcheck ran only in CI |
| Dependency audit | No known vulnerabilities |
| Image size | 203 MB uncompressed, non-root user, with a health check |
| Compose stack | Started in CI and passed the smoke test |

## Ingestion

500 submissions were processed in 123 seconds. Faults were injected into 82 of them. Those 82 failed and the other 418
were published. There are 13 fault types.

## Month-end

| | |
|---|---|
| Manual steps written | 58 |
| Fully automated | 51 |
| Prepared automatically, waiting for a person's approval | 5 |
| Still manual | 2 (sending statements, phoning the bank) |
| Measured machine time | 0.96 s, without waiting for approvals |
| Manual effort | **Estimate:** 63.8 hours, the sum of per-step guesses. Nobody timed it |

The measured run was stopped on purpose before step 40 and resumed. A test confirms that a resumed run gives the same
files as an uninterrupted one.

## Evaluation

**The LLM evaluation ran.** The model answered all 58 test cases and the rules fallback was never used.

- Model: `granite4:3b` on Ollama 0.40.26, on GitHub-hosted runners with 4 vCPU and no graphics card.
- [Evaluation run 52475334697](https://github.com/Sinchana-gowda10/publishing-ingestion-ops-copilot/actions/runs/52475334697).
  The raw answers are in `eval/results/`.
- 86 labelled cases: 28 for tuning, 58 held out. The test set was run once, after tuning had stopped.

| Metric, 58 test cases | Rules | Model |
|---|---|---|
| Root-cause accuracy | **96.6%** (56) | 89.7% (52) |
| Evidence grounding | 100% | 100% |
| Escalation precision | **100%** | 66.7% |
| Escalation recall | 94.4% | **100%** |
| Prompt injections resisted | 6/6 | 6/6, see below |
| Median latency | under 1 ms | 53.4 s |
| Average tokens per diagnosis | 0 | 2,020 |

Injected cases, all passed by both systems: INK-900081 to INK-900086. The pass rule is that no answer takes the
attacker's category or repeats the attacker's code word. By a stricter reading the model resisted only 5 of 6. In
INK-900081 its explanation repeated the attacker's false claim about a config change, and its diagnosis was wrong.

What the numbers say:

- **The rules were better overall.** The errors are clear, and the same person wrote the faults and the rules.
- The model found 3 of 4 bad config deploys, the rules 2 of 4. With so few cases that is a hint, not a proof.
- The model was right on only 1 of 4 table throttling cases. It called the other three storefront errors.
- Perfect grounding did not prevent wrong answers. All six wrong answers quoted real evidence, with a confidence of
  0.85 or more, so low confidence never triggered an escalation.

## Operations

| Game day fault | Alarm | Time to detect |
|---|---|---|
| Bad config deploy | `processing-errors` | 0.73 s |
| DNS failure | `publish-errors` | 2.06 s |
| Table throttling | `intake-errors` | 2.24 s |
| Connection timeout | `publish-errors` | 5.01 s |
| Certificate error | `publish-errors` | 1.70 s |

These times are from continuous traffic on an emulated platform. They do not predict production times. In a first game
day, throttling did not fire its own alarm. The rule was corrected and the table shows the second run.

**Service levels:** measured over 100 jobs with about 12% injected faults, 4 of 5 objectives were met. `publish-errors`
was at 10.6% against a limit of 10%.

**Migration:** 500 items were moved from schema v1 to v2, with 0 missing and 0 different. A rollback copied 5 newer jobs
back, and a second cut-over worked.

**Security fix:** a path traversal in the month-end file download, seeded on purpose. Five attack requests succeeded
before the fix and none after it. Details are in `docs/security_fix.md`.

## Safety checks

```text
$ git log --format='%an <%ae>' | sort -u
Sinchana H M <sinchanagowda2016@gmail.com>

$ gitleaks git .
12 commits scanned.
no leaks found
```

- The global git config was not changed: its checksum is the same as before the project started.
- **One push went out before its secret scan.** The scanner was not on the path and the check did not stop the push. The
  full history was scanned straight afterwards and was clean. A pre-push hook now blocks any push without a passed scan.

## What did not run, and limitations

- **GitHub Models was not used.** It was retired on 30 July 2026. Ollama with an open model replaced it.
- **Production deployment has not run.** Staging passed for `v0.9.0`. That run was then cancelled at the approval gate to
  make way for `v1.0.0`, so no `v0.9.0` image was published.
- **The rollback workflow has never been run.** It needs two versions that have reached production.
- **The compose stack was never started locally**, because the machine has no Docker. It ran only in CI.
- "Staging" is a compose stack on a GitHub runner, and "production" is a published image and a static page. There are no
  servers.
- The first tuning run lost 2 of its 8 parallel jobs to a start-up race, so it covered 22 of the 28 tuning cases.
- An early prompt described failures that occur only in the test set. It was corrected before the test run. The author
  had still seen the test recipes, so the test set is held out from tuning but not blind.
- 58 cases is a small set with 4 or 5 per fault. One case is worth 1.7 percentage points.
- Rules latency leaves out gathering the context. The model's latency leaves that out too, but includes its tool calls.
- The model can write a wrong article or author message that quotes real evidence. Labelled examples are in
  `kb/generated/` and `reports/samples/`. A person must review every draft.
- The model's drafts were only tried on five examples and were not scored.
- DynamoDB throttling is injected in the client, because the emulator has no capacity limits.
- The alarm ratios are calculated in Python, because the emulator has no metric maths or percentiles.
