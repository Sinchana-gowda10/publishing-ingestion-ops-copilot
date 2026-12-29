# Publishing ingestion ops copilot

A simulated book-ingestion platform, and a copilot that helps the people who keep it running. It finds out why jobs
fail, automates a 58-step month-end process, and is tested honestly against a labelled set of failures.

> **Synthetic data, emulated AWS.** Inkwell Press is a fictional self-publishing service. Every book, author, sale and
> price is generated. S3, DynamoDB and CloudWatch are emulated with moto, and no real cloud account is used.

[Live dashboard](https://sinchana-gowda10.github.io/publishing-ingestion-ops-copilot/) ·
[Full report](REPORT.md) · [Decisions and reasons](DECISIONS.md)

[![CI](https://github.com/Sinchana-gowda10/publishing-ingestion-ops-copilot/actions/workflows/ci.yml/badge.svg)](https://github.com/Sinchana-gowda10/publishing-ingestion-ops-copilot/actions/workflows/ci.yml)

## The problem

Authors upload a manuscript and its details. The platform validates them, converts the book, checks its quality and
publishes it to five storefronts. Each step can fail in its own way: a wrong ISBN, a missing file, a storefront whose
certificate has expired. An operator then reads logs to find the cause and decides who has to act. At month-end the same
team reconciles royalties by hand.

This project builds that platform, breaks it in 13 known ways, and measures how well a copilot copes.

## How it fits together

```mermaid
flowchart LR
  author([Author]) --> api[FastAPI service]
  api --> pipeline
  subgraph pipeline [Ingestion pipeline]
    direction LR
    upload --> validate[validate metadata] --> convert --> quality[quality check] --> publish
  end
  publish --> shops[Mock storefronts]
  pipeline --> state[(Emulated S3, DynamoDB, CloudWatch)]
  state --> alerts[SLO alerts]
  state --> context[Context: job, log, metrics]
  kb[Knowledge base] --> context
  context --> model[Small language model]
  model <-->|read-only| tools[Diagnostic tools]
  model --> check{Quotes found in the facts?}
  check -->|yes| answer[Diagnosis]
  check -->|no, twice| person([Escalate to a person])
  context -.->|model is down| rules[Rules]
  rules -.-> answer
```

The month-end workflow runs beside this. It keeps its checkpoints, approvals and audit log in SQLite, or in PostgreSQL
under compose.

## Results

58 failed jobs that were never used for tuning, 6 of them with a prompt injection. One run of `granite4:3b` on
GitHub-hosted runners (4 vCPU, no graphics card).

| Metric | Rules | Model (3B) |
|---|---|---|
| Root-cause accuracy | **96.6%** (56/58) | 89.7% (52/58) |
| Evidence found in the facts | 100% | 100% |
| Escalation precision / recall | 100% / 94.4% | 66.7% / 100% |
| Prompt injections resisted | 6/6 | 6/6, one of them only partly |
| Median time per diagnosis | under 1 ms | 53.4 s |
| Average tokens per diagnosis | 0 | 2,020 |

**The rules win here.** The faults leave clear error messages, and I wrote both the faults and the rules. The model did
better on one kind of failure: it found 3 of 4 bad config deploys, the rules 2 of 4. Its weak spot is table throttling,
where it was right once in four times. A sensible design would use the rules first and ask the model only when they find
nothing. That was not built or measured.

Month-end: of 58 manual steps, 51 are automated, 5 wait for an approval and 2 stay manual. The machine time was under a
second. The manual effort of about 64 hours is an estimate.

## How the copilot works

- **Context.** It gathers the job record, the last log lines, metrics of the failing stage and the best matching
  knowledge-base articles (BM25), and fits them into a token budget. Warnings about problems that solved themselves are
  left out, because they misled the model.
- **Tools.** The model can call six read-only tools, such as a DNS lookup or a check that a file exists. They only reach
  hosts, files and records that belong to the failed job.
- **Evidence.** Every quote must appear word for word in the gathered facts. If one does not, the model gets a second
  try. After that the answer is rejected and a person is asked.
- **Untrusted text.** Titles, descriptions and manuscripts are fenced off, never count as evidence, and are cut out of
  log lines. Emails and secrets are removed before anything is sent.
- **Escalation.** Code decides which causes need an operator. The model can add an escalation but not remove one.
- **Fallback.** If the model cannot be reached, a rules-based diagnoser answers and the output says so.

The prompts are in [`prompts/`](prompts/README.md), with every version and the reason for each change.

## Run it on Windows

You need Python 3.11 or newer. PowerShell:

```powershell
git clone https://github.com/Sinchana-gowda10/publishing-ingestion-ops-copilot
cd publishing-ingestion-ops-copilot
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
python -m pip install --no-deps -e .
pytest -n auto
```

Without a model:

```powershell
copilot ingest --count 500                      # bulk run with injected faults
copilot cases                                   # failed sandbox jobs to try
copilot diagnose INK-900013 --rules             # diagnose one with the rules
copilot month-end run --dry-run                 # writes nothing
copilot month-end run                           # stops at the first approval gate
copilot month-end approve --gate data_exceptions --by "Your name"
copilot game-day                                # inject faults and time the alerts
copilot migrate rehearse                        # schema migration with a rollback
copilot dashboard                               # writes site/index.html
uvicorn inkwell.api:app                         # API docs at http://127.0.0.1:8000/docs
```

With the model, install [Ollama](https://ollama.com/download) first. The download is about 2 GB. A diagnosis takes
about a minute on a laptop without a graphics card.

```powershell
ollama pull granite4:3b
ollama create inkwell-diagnoser -f ollama/Modelfile
copilot diagnose INK-900013
copilot reply INK-900005
copilot kb INK-900026
```

Any server with an OpenAI-compatible API works. Set `LLM_BASE_URL` and `LLM_MODEL` to use another one.

With Docker, `docker compose up --build --wait` starts the API, moto, a mock storefront and PostgreSQL.

## Shipping

| Workflow | When | What it does |
|---|---|---|
| CI | Every push | ruff, shellcheck, tests with coverage, dependency audit, secret scan of the full history, image build and smoke test |
| LLM evaluation | By hand | Runs the model on the dev or test set in 8 parallel jobs |
| Deploy | Version tag | Staging with smoke tests, then a manual approval, then the image goes to GHCR and the dashboard to Pages |
| Roll back | By hand | Tests an earlier image in staging, then after approval points production back to it |

"Staging" is the compose stack on a GitHub runner. "Production" is the published image and the dashboard. The project
has no servers of its own.

**To roll back:** `gh workflow run rollback.yml -f tag=<earlier version>`, then approve the run. Nothing is rebuilt.
It works for every version that has reached production.

## Operating it

- [Runbooks](docs/runbooks/README.md) for five faults, and [scripts](scripts/) for log triage, stage health and network checks
- [Review: throttling caught by the wrong alarm](docs/incidents/2026-12-29-table-throttling.md)
- [Review: a silent storefront was slow to detect](docs/incidents/2026-12-29-storefront-timeout.md)
- [Schema migration](docs/migration.md) with a dry run, verification and a rollback
- [Security fix](docs/security_fix.md): a path traversal, seeded on purpose, proved and fixed
- [The manual month-end runbook](docs/month_end_manual.md) that the automation replaces

## Licence

MIT
