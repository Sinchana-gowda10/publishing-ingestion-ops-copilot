"""All 58 steps. Each automated step has a function; the manual runbook is rendered from this list.

A step function takes the run context, reads and writes `ctx.data` (JSON-safe values only) and
returns a one-line result for the audit log. Raising stops the run at a checkpoint."""

from __future__ import annotations

import calendar
import csv
import hashlib
import html
import io
import re
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from ..aws import Aws
from ..config import MARKETPLACES
from .inputs import REFUND_COLUMNS, SALES_COLUMNS, from_csv

CENT = Decimal("0.01")
MIN_PAYMENT = Decimal("10.00")
WITHHOLDING = Decimal("0.05")
SETTLEMENT_TOLERANCE = Decimal("0.005")  # share of net sales


def money(value: Any) -> Decimal:
    return Decimal(str(value)).quantize(CENT, ROUND_HALF_UP)


def band_rate(usd_price: Decimal) -> tuple[str, Decimal]:
    """Fictional royalty rules by list price band."""
    if usd_price < 3:
        return "low", Decimal("0.40")
    if usd_price <= 12:
        return "standard", Decimal("0.60")
    return "premium", Decimal("0.50")


@dataclass
class Ctx:
    aws: Aws
    period: str
    data: dict[str, Any]
    files: dict[str, str] = field(default_factory=dict)  # output name -> text, written by the engine

    def fetch(self, name: str) -> bytes:
        return self.aws.get_bytes(f"month-end/{self.period}/{name}")


class StepFailed(Exception):
    """A control check did not pass; a person must look before the run can go on."""


@dataclass(frozen=True)
class Step:
    number: int
    phase: str
    title: str
    manual: str  # what the person does by hand
    minutes: int  # estimate, not a measurement
    mode: str  # automated | approval | manual
    run: Callable[[Ctx], str] | None = None
    gate: str = ""


STEPS: list[Step] = []


def step(phase: str, title: str, manual: str, minutes: int, gate: str = "") -> Callable:
    def register(fn: Callable[[Ctx], str]) -> Callable[[Ctx], str]:
        mode = "approval" if gate else "automated"
        STEPS.append(Step(len(STEPS) + 1, phase, title, manual, minutes, mode, fn, gate))
        return fn

    return register


def manual_step(phase: str, title: str, manual: str, minutes: int) -> None:
    STEPS.append(Step(len(STEPS) + 1, phase, title, manual, minutes, "manual"))


# -- Prepare ----------------------------------------------------------------
@step("Prepare", "Confirm the period", "Open the month-end ticket and write down the period being closed.", 10)
def confirm_period(ctx: Ctx) -> str:
    if not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", ctx.period):
        raise StepFailed(f"period must look like 2026-11, got {ctx.period!r}")
    year, month = map(int, ctx.period.split("-"))
    ctx.data["days"] = calendar.monthrange(year, month)[1]
    return f"period {ctx.period}, {ctx.data['days']} days"


@step("Prepare", "Check the previous period is closed", "Look up last month in the ledger and check it is locked.", 10)
def previous_closed(ctx: Ctx) -> str:
    status = ctx.aws.get_json(f"month-end/{ctx.period}/previous_period.json")["status"]
    if status != "closed":
        raise StepFailed(f"previous period is {status}")
    return "previous period is closed"


@step("Prepare", "Start the exceptions list", "Make a new tab in the workbook for anything that looks wrong.", 5)
def start_exceptions(ctx: Ctx) -> str:
    ctx.data["exceptions"] = []
    return "exceptions list started"


@step("Prepare", "Copy opening balances", "Copy each author's unpaid balance from last month's workbook.", 45)
def opening_balances(ctx: Ctx) -> str:
    rows = from_csv(ctx.fetch("opening_balances.csv"))
    ctx.data["opening"] = {r["author"]: r["balance"] for r in rows}
    return f"{len(rows)} opening balances"


@step("Prepare", "List the files to expect", "Write a checklist of every export that has to arrive.", 10)
def expected_files(ctx: Ctx) -> str:
    names = [f"{kind}_{m}.csv" for m in MARKETPLACES for kind in ("sales", "refunds")]
    ctx.data["expected"] = [*names, "fx.csv", "settlement.csv", "catalogue.csv", "prior_units.csv"]
    ctx.data["checksums"] = {}
    return f"{len(ctx.data['expected'])} files expected"


# -- Collect ----------------------------------------------------------------
def _load(ctx: Ctx, name: str) -> list[dict[str, str]]:
    raw = ctx.fetch(name)
    ctx.data["checksums"] = {**ctx.data["checksums"], name: hashlib.sha256(raw).hexdigest()}
    return from_csv(raw)


def _download_sales(market: str) -> Callable[[Ctx], str]:
    def run(ctx: Ctx) -> str:
        ctx.data[f"sales_{market}"] = _load(ctx, f"sales_{market}.csv")
        return f"{len(ctx.data[f'sales_{market}'])} sales rows"

    return run


for _m in MARKETPLACES:
    step("Collect", f"Download {_m} sales", f"Log in to the {_m} storefront console and export the sales CSV.", 25)(
        _download_sales(_m)
    )


@step("Collect", "Download refunds", "Export the refund CSV from each of the five storefront consoles.", 60)
def download_refunds(ctx: Ctx) -> str:
    for m in MARKETPLACES:
        ctx.data[f"refunds_{m}"] = _load(ctx, f"refunds_{m}.csv")
    return f"{sum(len(ctx.data[f'refunds_{m}']) for m in MARKETPLACES)} refund rows"


@step("Collect", "Download exchange rates", "Copy the month's average rates from the treasury page.", 15)
def download_fx(ctx: Ctx) -> str:
    ctx.data["fx"] = {r["currency"]: r for r in _load(ctx, "fx.csv")}
    return f"{len(ctx.data['fx'])} rates"


@step("Collect", "Download the bank settlement report", "Export what each storefront paid into the bank.", 20)
def download_settlement(ctx: Ctx) -> str:
    ctx.data["settlement"] = {r["marketplace"]: r["amount"] for r in _load(ctx, "settlement.csv")}
    return f"{len(ctx.data['settlement'])} settlements"


@step("Collect", "Download the title list", "Export titles, authors and contract terms from the catalogue.", 20)
def download_catalogue(ctx: Ctx) -> str:
    ctx.data["catalogue"] = {r["isbn"]: r for r in _load(ctx, "catalogue.csv")}
    ctx.data["prior_units"] = {r["isbn"]: int(r["units"]) for r in _load(ctx, "prior_units.csv")}
    return f"{len(ctx.data['catalogue'])} titles"


@step("Collect", "Record row counts and checksums", "Note each file's row count so later changes are noticed.", 45)
def record_checksums(ctx: Ctx) -> str:
    missing = set(ctx.data["expected"]) - set(ctx.data["checksums"])
    if missing:
        raise StepFailed(f"files not received: {sorted(missing)}")
    ctx.data["row_counts"] = {m: len(ctx.data[f"sales_{m}"]) for m in MARKETPLACES}
    return f"{len(ctx.data['checksums'])} checksums recorded"


# -- Validate ---------------------------------------------------------------
def _except(ctx: Ctx, kind: str, items: list[dict[str, Any]]) -> None:
    ctx.data["exceptions"] = ctx.data["exceptions"] + [{"kind": kind, **i} for i in items]


@step("Validate", "Check column headings", "Open every export and compare its headings with the template.", 40)
def check_columns(ctx: Ctx) -> str:
    for m in MARKETPLACES:
        for kind, cols in (("sales", SALES_COLUMNS), ("refunds", REFUND_COLUMNS)):
            rows = ctx.data[f"{kind}_{m}"]
            if rows and list(rows[0]) != cols:
                raise StepFailed(f"{kind}_{m}.csv has unexpected columns {list(rows[0])}")
    return "all headings match"


@step("Validate", "Check dates fall inside the period", "Sort each export by date and look at both ends.", 45)
def check_dates(ctx: Ctx) -> str:
    for m in MARKETPLACES:
        for kind in ("sales", "refunds"):
            bad = [r for r in ctx.data[f"{kind}_{m}"] if not r["date"].startswith(ctx.period)]
            if bad:
                raise StepFailed(f"{kind}_{m}: {len(bad)} rows outside {ctx.period}")
    return "all rows inside the period"


@step("Validate", "Remove duplicate rows", "Highlight repeated order numbers and delete the copies.", 120)
def remove_duplicates(ctx: Ctx) -> str:
    removed = 0
    for m in MARKETPLACES:
        rows = ctx.data[f"sales_{m}"]
        unique = list({r["order_id"]: r for r in rows}.values())
        removed += len(rows) - len(unique)
        ctx.data[f"sales_{m}"] = unique
    ctx.data["duplicates_removed"] = removed
    return f"{removed} duplicate rows removed"


@step("Validate", "Look for days without sales", "Filter by day for each marketplace and look for gaps.", 60)
def check_gaps(ctx: Ctx) -> str:
    gaps = []
    for m in MARKETPLACES:
        seen = {r["date"] for r in ctx.data[f"sales_{m}"]}
        days = (f"{ctx.period}-{d:02d}" for d in range(1, ctx.data["days"] + 1))
        gaps += [{"marketplace": m, "detail": f"no sales on {d}"} for d in days if d not in seen]
    _except(ctx, "missing_day", gaps)
    return f"{len(gaps)} days without sales"


@step("Validate", "Set aside unknown ISBNs", "Look up every ISBN; move unknown ones to the exceptions tab.", 120)
def unknown_isbns(ctx: Ctx) -> str:
    known, moved = ctx.data["catalogue"], []
    for m in MARKETPLACES:
        rows = ctx.data[f"sales_{m}"]
        moved += [
            {"marketplace": m, "detail": f"{r['order_id']} isbn {r['isbn']}"} for r in rows if r["isbn"] not in known
        ]
        ctx.data[f"sales_{m}"] = [r for r in rows if r["isbn"] in known]
    _except(ctx, "unknown_isbn", moved)
    return f"{len(moved)} rows set aside"


@step("Validate", "Check quantities and prices", "Look for zero or negative quantities and prices.", 45)
def check_values(ctx: Ctx) -> str:
    moved = []
    for m in MARKETPLACES:
        good = []
        for r in ctx.data[f"sales_{m}"]:
            if int(r["quantity"]) > 0 and Decimal(r["unit_price"]) > 0:
                good.append(r)
            else:
                moved.append({"marketplace": m, "detail": f"{r['order_id']} quantity {r['quantity']}"})
        ctx.data[f"sales_{m}"] = good
    _except(ctx, "bad_value", moved)
    return f"{len(moved)} rows set aside"


@step("Validate", "Check currencies", "Check that each export uses the marketplace's own currency.", 30)
def check_currencies(ctx: Ctx) -> str:
    for m, (currency, _) in MARKETPLACES.items():
        if {r["currency"] for r in ctx.data[f"sales_{m}"]} != {currency}:
            raise StepFailed(f"sales_{m}: expected only {currency}")
    return "currencies match"


@step(
    "Validate",
    "Decide on the exceptions",
    "Go through the exceptions tab and decide what to leave out.",
    90,
    gate="data_exceptions",
)
def review_exceptions(ctx: Ctx) -> str:
    return f"{len(ctx.data['exceptions'])} exceptions left out of the calculation"


# -- Reconcile --------------------------------------------------------------
def _total_sales(market: str) -> Callable[[Ctx], str]:
    def run(ctx: Ctx) -> str:
        totals: dict[str, dict[str, Any]] = {}
        for r in ctx.data[f"sales_{market}"]:
            t = totals.setdefault(r["isbn"], {"units": 0, "gross": Decimal(0)})
            t["units"] += int(r["quantity"])
            t["gross"] += Decimal(r["unit_price"]) * int(r["quantity"])
        ctx.data[f"net_{market}"] = totals
        return f"{len(totals)} titles, gross {sum(t['gross'] for t in totals.values())}"

    return run


for _m in MARKETPLACES:
    step("Reconcile", f"Total {_m} sales by title", f"Build a pivot table of {_m} units and value per title.", 60)(
        _total_sales(_m)
    )


@step("Reconcile", "Apply refunds", "Subtract each refund from the matching title, one marketplace at a time.", 150)
def apply_refunds(ctx: Ctx) -> str:
    count = 0
    for m in MARKETPLACES:
        net = {i: {**t, "refund_units": 0, "net": Decimal(t["gross"])} for i, t in ctx.data[f"net_{m}"].items()}
        for r in ctx.data[f"refunds_{m}"]:
            t = net[r["isbn"]]
            t["refund_units"] += int(r["quantity"])
            t["net"] -= Decimal(r["unit_price"]) * int(r["quantity"])
            count += 1
        ctx.data[f"net_{m}"] = net
    return f"{count} refunds applied"


@step("Reconcile", "Flag refunds larger than sales", "Look for titles whose net value went below zero.", 45)
def negative_net(ctx: Ctx) -> str:
    bad = [
        {"marketplace": m, "detail": f"isbn {i} net {t['net']}"}
        for m in MARKETPLACES
        for i, t in ctx.data[f"net_{m}"].items()
        if Decimal(t["net"]) < 0
    ]
    _except(ctx, "negative_net", bad)
    return f"{len(bad)} titles below zero"


@step("Reconcile", "Compare with bank settlement", "Compare each marketplace's net sales with the bank payment.", 150)
def compare_settlement(ctx: Ctx) -> str:
    out = {}
    for m in MARKETPLACES:
        net = sum((Decimal(t["net"]) for t in ctx.data[f"net_{m}"].values()), Decimal(0))
        paid = Decimal(ctx.data["settlement"][m])
        out[m] = {
            "net_sales": net,
            "settled": paid,
            "difference": paid - net,
            "within_tolerance": abs(paid - net) <= net * SETTLEMENT_TOLERANCE,
        }
    ctx.data["reconciliation"] = out
    return f"{sum(not r['within_tolerance'] for r in out.values())} marketplaces outside tolerance"


@step(
    "Reconcile",
    "Accept settlement differences",
    "Investigate each difference and get sign-off to continue.",
    120,
    gate="settlement_differences",
)
def accept_differences(ctx: Ctx) -> str:
    out = [m for m, r in ctx.data["reconciliation"].items() if not r["within_tolerance"]]
    return f"accepted differences: {', '.join(out) or 'none'}"


# -- Currency ---------------------------------------------------------------
@step("Currency", "Compare rates with last month", "Check no rate moved more than 5% since last month.", 30)
def check_fx(ctx: Ctx) -> str:
    moved = [
        c
        for c, r in ctx.data["fx"].items()
        if abs(Decimal(r["units_per_usd"]) / Decimal(r["previous"]) - 1) > Decimal("0.05")
    ]
    if moved:
        raise StepFailed(f"rates moved more than 5%: {moved}")
    return "no rate moved more than 5%"


@step("Currency", "Approve exchange rates", "Send the rates to finance and wait for approval.", 20, gate="fx_rates")
def approve_fx(ctx: Ctx) -> str:
    return "rates approved"


@step("Currency", "Convert to USD", "Convert every title total to USD in the workbook.", 100)
def convert_usd(ctx: Ctx) -> str:
    rows = []
    for m, (currency, _) in MARKETPLACES.items():
        rate = Decimal(ctx.data["fx"][currency]["units_per_usd"])
        for isbn, t in ctx.data[f"net_{m}"].items():
            units = t["units"] - t["refund_units"]
            rows.append(
                {"marketplace": m, "isbn": isbn, "units": units, "local": t["net"], "usd": Decimal(t["net"]) / rate}
            )
    ctx.data["usd_rows"] = rows
    return f"{len(rows)} title totals converted"


@step("Currency", "Cross-check the conversion", "Convert the marketplace totals separately and compare.", 45)
def crosscheck_fx(ctx: Ctx) -> str:
    for m, (currency, _) in MARKETPLACES.items():
        rate = Decimal(ctx.data["fx"][currency]["units_per_usd"])
        by_total = Decimal(ctx.data["reconciliation"][m]["net_sales"]) / rate
        by_title = sum(Decimal(r["usd"]) for r in ctx.data["usd_rows"] if r["marketplace"] == m)
        if abs(by_total - by_title) > CENT:
            raise StepFailed(f"{m}: conversion differs by {by_total - by_title}")
    return "both methods agree to the cent"


# -- Royalties --------------------------------------------------------------
@step("Royalties", "Assign price bands", "Look up each title's list price and write its band.", 150)
def assign_bands(ctx: Ctx) -> str:
    ctx.data["bands"] = {i: band_rate(Decimal(c["usd_price"]))[0] for i, c in ctx.data["catalogue"].items()}
    return f"{len(ctx.data['bands'])} titles banded"


@step("Royalties", "Look up contract rates", "Search the contracts folder for titles with a special rate.", 90)
def contract_rates(ctx: Ctx) -> str:
    rates, special = {}, 0
    for isbn, c in ctx.data["catalogue"].items():
        special += bool(c["special_rate"])
        rates[isbn] = c["special_rate"] or band_rate(Decimal(c["usd_price"]))[1]
    ctx.data["rates"] = rates
    return f"{special} titles with a special rate"


@step("Royalties", "Calculate royalty per title", "Multiply net USD sales by the rate for each title.", 150)
def title_royalties(ctx: Ctx) -> str:
    totals: dict[str, Decimal] = defaultdict(Decimal)
    for r in ctx.data["usd_rows"]:
        totals[r["isbn"]] += Decimal(r["usd"])
    ctx.data["title_royalty"] = {i: money(t * Decimal(ctx.data["rates"][i])) for i, t in totals.items()}
    return f"royalties {sum(Decimal(v) for v in ctx.data['title_royalty'].values())} USD"


@step("Royalties", "Split between co-authors", "Work out each co-author's share by hand.", 120)
def split_royalties(ctx: Ctx) -> str:
    earned: dict[str, Decimal] = defaultdict(Decimal)
    for isbn, amount in ctx.data["title_royalty"].items():
        c = ctx.data["catalogue"][isbn]
        second = money(Decimal(amount) * Decimal(c["co_author_share"]))
        earned[c["author"]] += Decimal(amount) - second
        if c["co_author"]:
            earned[c["co_author"]] += second
    ctx.data["earned"] = dict(earned)
    if sum(earned.values()) != sum(Decimal(v) for v in ctx.data["title_royalty"].values()):
        raise StepFailed("co-author split does not add up")
    return f"{len(earned)} authors earned royalties"


@step("Royalties", "Add corrections", "Add corrections agreed since last month.", 60)
def add_corrections(ctx: Ctx) -> str:
    rows = from_csv(ctx.fetch("corrections.csv"))
    ctx.data["corrections"] = {r["author"]: r["amount"] for r in rows}
    return f"{len(rows)} corrections"


@step("Royalties", "Add opening balances", "Add each author's unpaid balance from last month.", 45)
def gross_due(ctx: Ctx) -> str:
    people = sorted({*ctx.data["earned"], *ctx.data["opening"], *ctx.data["corrections"]})
    ctx.data["accounts"] = {
        p: {k: ctx.data[k].get(p, "0") for k in ("opening", "earned", "corrections")} for p in people
    }
    return f"{len(people)} author accounts"


@step("Royalties", "Calculate withholding tax", "Apply the withholding rate to this month's earnings.", 90)
def withholding(ctx: Ctx) -> str:
    ctx.data["accounts"] = {
        p: {**a, "tax": money(max(Decimal(a["earned"]), Decimal(0)) * WITHHOLDING)}
        for p, a in ctx.data["accounts"].items()
    }
    return f"tax {sum(Decimal(a['tax']) for a in ctx.data['accounts'].values())} USD"


@step("Royalties", "Apply the payment threshold", "Carry forward anyone owed less than the minimum.", 60)
def threshold(ctx: Ctx) -> str:
    accounts, carried = {}, 0
    for p, a in ctx.data["accounts"].items():
        due = Decimal(a["opening"]) + Decimal(a["earned"]) + Decimal(a["corrections"]) - Decimal(a["tax"])
        pay = due if due >= MIN_PAYMENT else Decimal(0)
        carried += pay == 0
        accounts[p] = {**a, "payment": pay, "carried": due - pay}
    ctx.data["accounts"] = accounts
    return f"{carried} authors carried forward"


@step("Royalties", "Recalculate a sample", "Pick 25 titles and work out the royalty again from the raw rows.", 90)
def recalc_sample(ctx: Ctx) -> str:
    sample = sorted(ctx.data["title_royalty"])[:25]
    for isbn in sample:
        usd = Decimal(0)
        for m, (currency, _) in MARKETPLACES.items():
            rate = Decimal(ctx.data["fx"][currency]["units_per_usd"])
            for sign, kind in ((1, "sales"), (-1, "refunds")):
                usd += sign * sum(
                    Decimal(r["unit_price"]) * int(r["quantity"]) / rate
                    for r in ctx.data[f"{kind}_{m}"]
                    if r["isbn"] == isbn
                )
        if abs(money(usd * Decimal(ctx.data["rates"][isbn])) - Decimal(ctx.data["title_royalty"][isbn])) > CENT:
            raise StepFailed(f"royalty for {isbn} does not match the raw rows")
    return f"{len(sample)} titles recalculated from raw rows"


# -- Anomalies --------------------------------------------------------------
@step("Anomalies", "Flag unusual sales", "Compare each title with last month and mark big jumps.", 120)
def flag_spikes(ctx: Ctx) -> str:
    units: dict[str, int] = defaultdict(int)
    for r in ctx.data["usd_rows"]:
        units[r["isbn"]] += r["units"]
    ctx.data["anomalies"] = [
        {"kind": "sales_jump", "isbn": i, "detail": f"{u} units, last month {ctx.data['prior_units'].get(i, 0)}"}
        for i, u in sorted(units.items())
        if u >= 20 and u > 3 * ctx.data["prior_units"].get(i, 0)
    ]
    return f"{len(ctx.data['anomalies'])} titles flagged"


@step("Anomalies", "Flag unusual refund rates", "Work out refund rates and mark any title above 15%.", 60)
def flag_refunds(ctx: Ctx) -> str:
    sold: dict[str, int] = defaultdict(int)
    back: dict[str, int] = defaultdict(int)
    for m in MARKETPLACES:
        for i, t in ctx.data[f"net_{m}"].items():
            sold[i] += t["units"]
            back[i] += t["refund_units"]
    flagged = [
        {"kind": "refund_rate", "isbn": i, "detail": f"{back[i]} of {sold[i]} units refunded"}
        for i in sorted(sold)
        if back[i] / sold[i] > 0.15
    ]
    ctx.data["anomalies"] = ctx.data["anomalies"] + flagged
    return f"{len(flagged)} titles flagged"


@step(
    "Anomalies", "Review anomalies", "Look into each flag and decide whether to hold a payment.", 90, gate="anomalies"
)
def review_anomalies(ctx: Ctx) -> str:
    return f"{len(ctx.data['anomalies'])} anomalies reviewed"


# -- Pay and report ---------------------------------------------------------
def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def csv_text(rows: list[dict[str, Any]]) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, list(rows[0]) if rows else ["empty"], lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue()


ACCOUNT_FIELDS = ("opening", "earned", "corrections", "tax", "payment", "carried")


@step("Pay and report", "Produce author statements", "Fill in the statement template for each author.", 300)
def statements(ctx: Ctx) -> str:
    for p, a in ctx.data["accounts"].items():
        rows = [{"line": k, "usd": money(a[k])} for k in ACCOUNT_FIELDS]
        ctx.files[f"statements/{slug(p)}.csv"] = csv_text(rows)
    ctx.data["statement_count"] = len(ctx.data["accounts"])
    return f"{len(ctx.data['accounts'])} statements"


@step("Pay and report", "Check statements", "Check each statement adds up and matches the royalty table.", 120)
def check_statements(ctx: Ctx) -> str:
    for p, a in ctx.data["accounts"].items():
        v = {k: money(a[k]) for k in ACCOUNT_FIELDS}
        if v["opening"] + v["earned"] + v["corrections"] - v["tax"] != v["payment"] + v["carried"]:
            raise StepFailed(f"statement for {p} does not add up")
    return "every statement adds up"


@step("Pay and report", "Prepare the payment file", "Copy payable amounts into the bank's upload template.", 60)
def payment_file(ctx: Ctx) -> str:
    rows = [
        {"reference": f"{ctx.period}-{slug(p)}", "author": p, "usd": money(a["payment"])}
        for p, a in ctx.data["accounts"].items()
        if Decimal(a["payment"]) > 0
    ]
    ctx.data["payments"] = rows
    ctx.files["payments.csv"] = csv_text(rows)
    return f"{len(rows)} payments, {sum(r['usd'] for r in rows)} USD"


@step(
    "Pay and report",
    "Approve the payment file",
    "Print the payment file and get it signed by finance.",
    30,
    gate="payment_file",
)
def approve_payments(ctx: Ctx) -> str:
    return f"{len(ctx.data['payments'])} payments approved"


@step("Pay and report", "Post ledger entries", "Type the journal lines into the ledger.", 60)
def post_ledger(ctx: Ctx) -> str:
    a = ctx.data["accounts"].values()
    total = {k: sum((Decimal(x[k]) for x in a), Decimal(0)) for k in ACCOUNT_FIELDS}
    ctx.data["ledger"] = [
        {"account": "author balances, opening", "debit": total["opening"], "credit": 0},
        {"account": "royalty expense", "debit": total["earned"], "credit": 0},
        {"account": "royalty corrections", "debit": total["corrections"], "credit": 0},
        {"account": "withholding tax payable", "debit": 0, "credit": total["tax"]},
        {"account": "royalties payable", "debit": 0, "credit": total["payment"]},
        {"account": "author balances, closing", "debit": 0, "credit": total["carried"]},
    ]
    return f"{len(ctx.data['ledger'])} ledger lines"


@step("Pay and report", "Check the ledger balances", "Add up debits and credits and compare.", 30)
def check_ledger(ctx: Ctx) -> str:
    debit = sum(Decimal(r["debit"]) for r in ctx.data["ledger"])
    credit = sum(Decimal(r["credit"]) for r in ctx.data["ledger"])
    if money(debit) != money(credit):
        raise StepFailed(f"ledger out of balance: debit {debit}, credit {credit}")
    return f"debits and credits both {money(debit)} USD"


@step("Pay and report", "Build the reconciliation report", "Write the summary and paste in the tables.", 120)
def final_report(ctx: Ctx) -> str:
    rows = [{"marketplace": m, **r} for m, r in ctx.data["reconciliation"].items()]
    ctx.files["reconciliation.csv"] = csv_text(rows)

    def table(items: list[dict[str, Any]]) -> str:
        if not items:
            return "<p>None.</p>"
        head = "".join(f"<th>{html.escape(k)}</th>" for k in items[0])
        body = "".join("<tr>" + "".join(f"<td>{html.escape(str(v))}</td>" for v in r.values()) + "</tr>" for r in items)
        return f"<table><tr>{head}</tr>{body}</table>"

    ctx.files["reconciliation.html"] = (
        "<!doctype html><html lang='en'><meta charset='utf-8'>"
        f"<title>Month-end {ctx.period}</title>"
        "<style>body{font:15px system-ui;margin:2rem;max-width:60rem}table{border-collapse:collapse}"
        "td,th{border:1px solid #bbb;padding:.3rem .6rem;text-align:left}</style>"
        f"<h1>Royalty reconciliation {ctx.period}</h1><p>Synthetic data for the fictional Inkwell Press.</p>"
        f"<h2>Sales against bank settlement</h2>{table(rows)}"
        f"<h2>Ledger (USD)</h2>{table(ctx.data['ledger'])}"
        f"<h2>Exceptions left out</h2>{table(ctx.data['exceptions'])}"
        f"<h2>Anomalies</h2>{table(ctx.data['anomalies'])}</html>"
    )
    return "reconciliation.csv and reconciliation.html"


@step("Pay and report", "Close the period", "Lock the month in the ledger and archive the workbook.", 30)
def close_period(ctx: Ctx) -> str:
    ctx.data["closed"] = True
    return "period closed"


manual_step(
    "Pay and report",
    "Send statements to authors",
    "Email each author their statement. Not automated: the project has no mail system.",
    60,
)
manual_step(
    "Pay and report",
    "Confirm the payment batch with the bank",
    "Phone the bank and confirm it received the batch. Stays with a person.",
    20,
)


def summary() -> dict[str, Any]:
    count = {m: sum(s.mode == m for s in STEPS) for m in ("automated", "approval", "manual")}
    return {
        "manual_steps_written": len(STEPS),
        "fully_automated": count["automated"],
        "approval_gates": count["approval"],
        "still_manual": count["manual"],
        "estimated_manual_hours": round(sum(s.minutes for s in STEPS) / 60, 1),
        "estimate_note": "Sum of per-step estimates written for this project. Not a measurement.",
    }


def render_manual() -> str:
    s = summary()
    out = [
        "# Month-end royalty reconciliation: manual runbook",
        "",
        "How the month-end close would be done by hand at the fictional Inkwell Press. This is the process that",
        "`copilot month-end run` replaces.",
        "",
        f"> **Times are estimates.** They add up to about {s['estimated_manual_hours']} hours. They were written for",
        "> this project and nobody timed them.",
        "",
        f"{s['manual_steps_written']} steps: {s['fully_automated']} are now automated, {s['approval_gates']} are "
        f"prepared automatically and wait for a person's approval, and {s['still_manual']} stay manual.",
        "",
        "This file is generated by `copilot month-end runbook`. Edit `src/inkwell/monthend/steps.py` instead.",
    ]
    phase, head = "", "| # | Step | What the person does | Estimate (min) | Now |"
    for st in STEPS:
        if st.phase != phase:
            phase = st.phase
            out += [
                "",
                f"## {phase}",
                "",
                head,
                "|---|---|---|---|---|",
            ]
        now = {"automated": "Automated", "approval": f"Approval gate `{st.gate}`", "manual": "Manual"}[st.mode]
        out.append(f"| {st.number} | {st.title} | {st.manual} | {st.minutes} | {now} |")
    return "\n".join(out) + "\n"
