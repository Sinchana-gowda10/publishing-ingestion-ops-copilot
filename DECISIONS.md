# Decisions

One line each: what was chosen, and why.

| # | Decision | Reason |
|---|---|---|
| 1 | Run the LLM on Ollama, not GitHub Models | GitHub Models was fully retired on 30 July 2026, so its inference API is gone. |
| 2 | Model: `granite4:3b` | About 3B parameters, Apache 2.0 licence, supports tool calling, no hidden "thinking" tokens to slow a CPU run. |
| 3 | Reach the model through an OpenAI-compatible API, with URL and model name from environment variables | Any compatible server can be swapped in without a code change, and no key is needed. |
| 4 | moto in-process by default, moto server when `AWS_ENDPOINT_URL` is set | One code path works on a laptop without Docker and in compose. |
| 5 | Refuse real AWS: dummy credentials are hard-wired | The project must never touch a real account by accident. |
| 6 | Network faults are real (unresolvable `.invalid` name, silent TEST-NET address, bad certificates, real HTTP statuses) | The copilot should read genuine error text, not text invented to match a rule. |
| 7 | DynamoDB throttling is injected at botocore's before-call hook | moto has no capacity model; the application still sees the genuine exception type. |
| 8 | Emit `SlowInvocations` next to latency | The emulator has no percentile statistics; "slow share at or below 5%" is the same statement as "p95 within threshold". |
| 9 | Fault labels are stored outside job records, logs and metrics | Otherwise the evaluation would leak its own answers. |
| 10 | The manual runbook is rendered from the same list that drives the automation | The "steps automated" count cannot drift from the code; a test checks the committed file. |
| 11 | Five approval gates pause the run; two steps stay manual | Money and judgement calls need a named person, and the project has no mail system or bank. |
| 12 | Step result, workspace and audit line commit in one transaction | A crash can never leave a step half recorded, so resume is safe. |
| 13 | Changed inputs after a run has started are refused | Silently recalculating a period that may already be paid is worse than stopping. |
| 14 | shellcheck runs in CI only | The local machine's policy blocks `shellcheck.exe`. |
| 15 | A `Modelfile` fixes the context size at 6144 tokens | The OpenAI-compatible API cannot set it, and the default could cut the prompt silently. |
| 16 | Recovered WARN lines are dropped from the context | On the dev set they pulled in the wrong article and misled the model. |
| 17 | Key facts are repeated at the end of the context, author text goes first | A small model weighs the end most, and untrusted text should have the least influence. |
| 18 | The escalation policy is enforced in code; the model can only add an escalation | Who must act is a business rule. The model's own flag is still scored separately. |
| 19 | Rejected answers become "unknown" plus escalation, not a rules answer | It keeps the model's score separate from the baseline's. |
| 20 | Tools only reach hosts, files and records that belong to the job | Tool arguments come from a model that has read untrusted text. |
| 21 | The LLM evaluation runs in 8 parallel shards on GitHub-hosted runners, by manual trigger | About a minute per diagnosis on a CPU would take over an hour in one process. |
| 22 | Prompt and article wording may only draw on dev-set failures | An early draft described test-only failure variants; it was removed before any test run. |
| 23 | bad_config_deploy is only offered to the model after a config change in the last hour | A config that has run for days cannot explain a new failure, and the model blamed it on the dev set. |
| 24 | Response bodies are cut from log lines before the model sees them | JSON inside a log line made the model misquote it. The status code carries the meaning. |
| 25 | Alert rules use the worst stage, not an average | In the first game day an average hid table throttling. |
| 26 | Tuning stopped at 22 of 24 on the dev set, then the test set was run once | More tuning on 28 cases would fit the examples, not the problem. |
| 27 | Wrong samples are kept and labelled | They show what the evidence check cannot catch. |
| 28 | The approval gate is left for the repository owner | A gate that the build itself approves is not a gate. |
