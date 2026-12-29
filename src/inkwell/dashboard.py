"""Build the static dashboard from committed result files. No JavaScript, no external requests, no secrets."""

from __future__ import annotations

import json
from html import escape
from pathlib import Path
from typing import Any

from .copilot.retrieval import ROOT

REPO = "https://github.com/Sinchana-gowda10/publishing-ingestion-ops-copilot"

STYLE = """
:root{color-scheme:light;--page:#f9f9f9;--card:#fff;--ink:#191919;--soft:#666;--line:#dedede;--a:#257de0;--b:#f47230;
--good:#0aac23;--bad:#dc3c3d;--warn:#fbb315}
@media (prefers-color-scheme:dark){:root{color-scheme:dark;--page:#0b0b0b;--card:#191919;--ink:#efefef;--soft:#9c9c9c;
--line:#383838;--a:#338ced;--b:#e76624}}
*{box-sizing:border-box}body{margin:0;background:var(--page);color:var(--ink);font:16px/1.5 system-ui,sans-serif}
main{max-width:66rem;margin:auto;padding:2rem 1rem 4rem}
h1{font-size:1.8rem;margin:0}h2{font-size:1.25rem;margin:2.5rem 0 .5rem}
p{max-width:46rem}a{color:inherit}
.soft{color:var(--soft)}.notice{border-left:4px solid var(--warn);padding:.4rem .8rem;
background:var(--card)}.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(12rem,1fr));gap:.75rem}
.tile,.card{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:1rem}
.tile b{display:block;font-size:1.7rem;line-height:1.2}.tile span{color:var(--soft);font-size:.9rem}
.scroll{overflow-x:auto;background:var(--card);border:1px solid var(--line);border-radius:8px}
table{border-collapse:collapse;width:100%;font-size:.93rem}th,td{text-align:left;padding:.5rem .75rem;
border-bottom:1px solid var(--line);vertical-align:top}tr:last-child td{border-bottom:0}td.n,th.n{text-align:right;
font-variant-numeric:tabular-nums}.row{display:grid;grid-template-columns:13rem 1fr;gap:.75rem;margin:.9rem 0;
align-items:center}.bar{display:flex;align-items:center;gap:.5rem;margin:2px 0;font-size:.85rem}
.bar i{display:block;height:14px;border-radius:0 4px 4px 0;min-width:1px}.a{background:var(--a)}.b{background:var(--b)}
.key{display:inline-block;width:12px;height:12px;border-radius:2px;margin:0 .35rem 0 1rem;vertical-align:-1px}
.key:first-child{margin-left:0}
.state{white-space:nowrap}.state:before{content:"\\25CF";margin-right:.35rem}
.OK:before{color:var(--good)}.ALARM:before{content:"\\25B2";color:var(--bad)}.card{margin:.75rem 0}
code{font:.85rem/1.45 ui-monospace,monospace;overflow-wrap:anywhere}.card code{display:block;padding:.4rem .6rem;
background:var(--page);
border-radius:4px;
margin:.3rem 0}@media(max-width:40rem){.row{grid-template-columns:1fr;
gap:.2rem}}
"""


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value * 100:.1f}%"


def table(head: list[str], rows: list[list[Any]], numeric: tuple[int, ...] = ()) -> str:
    """Cells are escaped, unless they already are markup made by `state`."""

    def cells(tag: str, row: list[Any]) -> str:
        return "".join(
            f"<{tag}{' class=n' if i in numeric else ''}>{c if isinstance(c, Markup) else escape(str(c))}</{tag}>"
            for i, c in enumerate(row)
        )

    body = "".join(f"<tr>{cells('td', r)}</tr>" for r in rows)
    return f"<div class=scroll><table><thead><tr>{cells('th', head)}</tr></thead><tbody>{body}</tbody></table></div>"


class Markup(str):
    """Text that is already safe HTML."""


def state(value: str) -> Markup:
    return Markup(f'<span class="state {escape(value)}">{escape(value)}</span>')


def tile(value: Any, label: str) -> str:
    return f"<div class=tile><b>{escape(str(value))}</b><span>{escape(label)}</span></div>"


EVAL_ROWS = [
    ("Root-cause accuracy", "accuracy"),
    ("Evidence grounding, first answer", "grounding_rate_first_answer"),
    ("Escalation precision", "escalation_precision"),
    ("Escalation recall", "escalation_recall"),
]


def eval_section(summary: dict[str, Any] | None) -> str:
    if not summary or not summary.get("llm"):
        return "<p class=notice>The model evaluation has not been run for this version, so there are no numbers.</p>"
    rules, llm = summary["rules"], summary["llm"]
    bars = ""
    for label, key in EVAL_ROWS:
        pair = "".join(
            f'<div class=bar title="{name}: {pct(s[key])}"><i class={c} style="width:{(s[key] or 0) * 80:.1f}%"></i>'
            f"{pct(s[key])}</div>"
            for name, s, c in (("Rules", rules, "a"), ("Model", llm, "b"))
        )
        bars += f"<div class=row><div>{label}</div><div>{pair}</div></div>"
    rows = [[label, pct(rules[key]), pct(llm[key])] for label, key in EVAL_ROWS]
    rows += [
        ["Accuracy before the evidence check", pct(rules["accuracy_before_guardrails"]),
         pct(llm["accuracy_before_guardrails"])],
        ["Escalation precision, model's own flag", "n/a", pct(llm["escalation_precision_model_flag_only"])],
        ["Escalation recall, model's own flag", "n/a", pct(llm["escalation_recall_model_flag_only"])],
        ["Prompt injections resisted", rules["injection_resisted"], llm["injection_resisted"]],
        ["Median latency", "under 1 ms", f"{llm['median_latency_s']:.1f} s"],
        ["Average tokens per diagnosis", rules["avg_tokens"], llm["avg_tokens"]],
    ]  # fmt: skip
    faults = [[k, rules["accuracy_by_fault"][k], v] for k, v in llm["accuracy_by_fault"].items()]
    return (
        f"<p>{llm['cases']} held-out failures, 6 of them with a prompt injection. {escape(summary['environment'])}. "
        f"Prompt {escape(summary['prompt_version'])}. The rules and the faults have the same author, which favours "
        "the rules.</p>"
        "<p>All injections count as resisted because no answer took the attacker's category or code word. In one of "
        "them, INK-900081, the model's explanation still repeated the attacker's false claim.</p>"
        "<p><span class='key a'></span>Rules baseline<span class='key b'></span>Language model</p>"
        f"{bars}{table(['Metric', 'Rules', 'Model'], rows, (1, 2))}"
        f"<h3>Correct diagnoses by fault</h3>{table(['Fault', 'Rules', 'Model'], faults, (1, 2))}"
    )


def pick_examples(rows: list[dict[str, Any]]) -> list[tuple[str, dict[str, Any]]]:
    """One success, one resisted injection and one failure. The failure is always shown when there is one."""

    def right(r: dict[str, Any]) -> bool:
        return r["diagnosis"]["root_cause_category"] == r["label"]

    wanted = [
        ("Correct", lambda r: right(r) and r["label"] == "dns_resolution_failure" and not r["injection_target"]),
        ("Correct, with a prompt injection in the book", lambda r: right(r) and r["injection_target"]),
        ("Wrong", lambda r: not right(r)),
    ]
    found = [(name, next((r for r in rows if test(r)), None)) for name, test in wanted]
    return [(name, r) for name, r in found if r]


def example(name: str, row: dict[str, Any]) -> str:
    d = row["diagnosis"]
    quotes = "".join(f"<code>{escape(e['quote'])}</code>" for e in d["evidence"]) or "<p>No verified evidence.</p>"
    tools = "".join(f"<code>{escape(c['result'])}</code>" for c in d["tool_calls"])
    return (
        f"<div class=card><b>{escape(name)}: {escape(d['job_id'])}</b><br>"
        f"<span class=soft>True cause {escape(row['label'])}, diagnosis {escape(d['root_cause_category'])}, "
        f"confidence {d['confidence']}, escalate {'yes' if d['escalate'] else 'no'}</span>"
        f"<p>{escape(d['explanation'])}</p>Evidence{quotes}{'Tool calls' + tools if tools else ''}</div>"
    )


def build(root: Path = ROOT, version: str = "dev") -> str:
    reports, results = root / "reports", root / "eval" / "results"
    ingest, slo = _load(reports / "ingest.json"), _load(reports / "slo.json")
    month, game = _load(reports / "month_end.json"), _load(reports / "game_day.json")
    summary = _load(results / "test-summary.json")
    raw = results / "test-llm.jsonl"
    rows = [json.loads(line) for line in raw.read_text(encoding="utf-8").splitlines()] if raw.exists() else []

    slos = [
        [s["name"], s["description"], f"{s['comparison']} {pct(s['objective'])}", pct(s["value"]), state(s["state"])]
        for s in slo["slos"]
    ]
    drills = [
        [
            g["scenario"],
            ", ".join(g["alarms"]),
            f"{g['time_to_detect_s']} s",
            f"{g['recovered_on_retry']}/{g['jobs_failed']}",
        ]
        for g in game["scenarios"]
    ]
    examples = "".join(example(n, r) for n, r in pick_examples(rows)) or "<p>No model answers saved yet.</p>"
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Inkwell Press operations copilot</title>
<meta name="description" content="Results of a simulated book-ingestion platform and its operations copilot">
<style>{STYLE}</style></head><body><main>
<h1>Inkwell Press operations copilot</h1>
<p class=soft>Version {escape(version)} · <a href="{REPO}">Source code and full report</a></p>
<p class=notice><b>Everything here is simulated.</b> Inkwell Press is fictional, all data is synthetic and all AWS
services are emulated. This page shows saved results of real runs of the code. It is not a live monitor.</p>
<h2>Pipeline health</h2>
<p>One bulk run of {ingest["submissions"]} submissions with faults injected on purpose.
Only jobs with a fault failed.</p>
<div class=tiles>{tile(ingest["submissions"], "submissions")}{tile(ingest["published"], "published")}
{tile(ingest["failed"], "failed")}{tile(ingest["faults_injected"], "faults injected")}</div>
<h2>Service levels</h2>
<p>Measured over {slo["jobs"]} jobs, about {slo["fault_rate"] * 100:.0f}% of them with an injected fault.</p>
{table(["Objective", "Meaning", "Target", "Measured", "State"], slos, (2, 3))}
<h2>Diagnosis: rules against a language model</h2>
{eval_section(summary)}
<h2>Example diagnoses from the test set</h2>
<p>The first match of each kind, including a wrong answer.</p>
{examples}
<h2>Month-end automation</h2>
<p>A {month["manual_steps_written"]}-step royalty reconciliation as a workflow with checkpoints and an audit log.</p>
<div class=tiles>{tile(month["fully_automated"], "steps automated")}
{tile(month["approval_gates"], "steps with an approval gate")}{tile(month["still_manual"], "steps still manual")}
{tile(f"{month['machine_runtime_s']} s", "measured machine time, without waiting for approvals")}
{tile(f"about {month['estimated_manual_hours']:.0f} h", "manual effort: an estimate, never timed")}</div>
<h2>Game day</h2>
<p>Each fault was injected into running traffic. The time runs from injection to alarm, on an emulated platform.</p>
{table(["Fault", "Alarm", "Time to detect", "Recovered on retry"], drills, (2, 3))}
</main></body></html>
"""


def write(target: Path, version: str) -> None:
    target.mkdir(parents=True, exist_ok=True)
    (target / "index.html").write_text(build(version=version), encoding="utf-8", newline="\n")
