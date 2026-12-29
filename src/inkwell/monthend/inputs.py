"""Synthetic month-end inputs, written to the emulated bucket. Includes deliberate data problems."""

from __future__ import annotations

import calendar
import csv
import io
import random
from decimal import Decimal
from typing import Any

from ..aws import Aws
from ..config import BUCKET, MARKETPLACES
from ..generator import _FIRST, _LAST, make_isbn

SALES_COLUMNS = ["order_id", "date", "isbn", "quantity", "unit_price", "currency"]
REFUND_COLUMNS = ["refund_id", "date", "isbn", "quantity", "unit_price", "currency"]


def to_csv(rows: list[dict[str, Any]], columns: list[str]) -> bytes:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, columns, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue().encode()


def from_csv(raw: bytes) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(raw.decode())))


def _put(aws: Aws, key: str, raw: bytes) -> None:
    aws.s3.put_object(Bucket=BUCKET, Key=key, Body=raw)


def seed_inputs(aws: Aws, period: str, titles: int = 120, seed: int = 11) -> None:
    """Write every file the workflow needs. The same period and seed give identical bytes."""
    rng = random.Random(f"{period}-{seed}")  # noqa: S311
    year, month = map(int, period.split("-"))
    days = calendar.monthrange(year, month)[1]
    authors = [f"{f} {n}" for f in _FIRST for n in _LAST][: titles // 2]
    catalogue = []
    for i in range(titles):
        catalogue.append(
            {
                "isbn": make_isbn(rng),
                "title": f"Synthetic Title {i + 1:03d}",
                "author": authors[i % len(authors)],
                "co_author": authors[(i * 7 + 3) % len(authors)] if i % 10 == 0 else "",
                "co_author_share": "0.40" if i % 10 == 0 else "0",
                "special_rate": "0.65" if i % 25 == 0 else "",
                "usd_price": str(Decimal(rng.randint(1, 16)) + Decimal("0.99")),
            }
        )
    _put(aws, f"month-end/{period}/catalogue.csv", to_csv(catalogue, list(catalogue[0])))

    fx_rows, settlement, prior_units = [], [], dict.fromkeys((c["isbn"] for c in catalogue), 0)
    for market, (currency, rate) in MARKETPLACES.items():
        fx = Decimal(str(rate)) * Decimal(str(round(rng.uniform(0.985, 1.015), 4)))
        fx = Decimal(1) if currency == "USD" else fx.quantize(Decimal("0.0001"))
        fx_rows.append({"currency": currency, "units_per_usd": str(fx), "previous": str(rate)})
        places = Decimal("1") if currency == "JPY" else Decimal("0.01")
        sales, refunds = [], []
        for n in range(1000):
            book = rng.choice(catalogue)
            price = (Decimal(book["usd_price"]) * Decimal(str(rate))).quantize(places)
            qty = rng.randint(1, 4)
            row = {
                "order_id": f"{market}-{n:05d}",
                "date": f"{period}-{rng.randint(1, days):02d}",
                "isbn": book["isbn"],
                "quantity": qty,
                "unit_price": str(price),
                "currency": currency,
            }
            sales.append(row)
            prior_units[book["isbn"]] += qty
            if rng.random() < 0.03:
                refunds.append({"refund_id": f"R-{row['order_id']}", **{k: row[k] for k in SALES_COLUMNS[1:]}})
        gross = sum(Decimal(r["unit_price"]) * int(r["quantity"]) for r in sales)
        back = sum(Decimal(r["unit_price"]) * int(r["quantity"]) for r in refunds)
        # Deliberate problems: duplicates, unknown ISBN, a bad quantity and one short settlement.
        sales += rng.sample(sales, 4)
        sales.append({**sales[0], "order_id": f"{market}-X1", "isbn": "9790000000001"})
        sales.append({**sales[1], "order_id": f"{market}-X2", "quantity": 0})
        paid = gross - back - (Decimal(250) * places * 100 if market == "DE" else 0)
        settlement.append({"marketplace": market, "currency": currency, "amount": str(paid)})
        _put(aws, f"month-end/{period}/sales_{market}.csv", to_csv(sales, SALES_COLUMNS))
        _put(aws, f"month-end/{period}/refunds_{market}.csv", to_csv(refunds, REFUND_COLUMNS))
    _put(aws, f"month-end/{period}/fx.csv", to_csv(fx_rows, ["currency", "units_per_usd", "previous"]))
    _put(aws, f"month-end/{period}/settlement.csv", to_csv(settlement, ["marketplace", "currency", "amount"]))
    spikes = set(rng.sample(sorted(prior_units), 3))  # these sold far less last month
    prior = [{"isbn": i, "units": max(1, u // (6 if i in spikes else 1))} for i, u in prior_units.items()]
    _put(aws, f"month-end/{period}/prior_units.csv", to_csv(prior, ["isbn", "units"]))
    opening = [{"author": a, "balance": str(Decimal(rng.randint(0, 900)) / 100)} for a in authors]
    _put(aws, f"month-end/{period}/opening_balances.csv", to_csv(opening, ["author", "balance"]))
    fixes = [{"author": a, "amount": str(Decimal(rng.randint(-500, 900)) / 100)} for a in rng.sample(authors, 3)]
    _put(aws, f"month-end/{period}/corrections.csv", to_csv(fixes, ["author", "amount"]))
    aws.put_json(f"month-end/{period}/previous_period.json", {"status": "closed"})


def has_inputs(aws: Aws, period: str) -> bool:
    listed = aws.s3.list_objects_v2(Bucket=BUCKET, Prefix=f"month-end/{period}/", MaxKeys=1)
    return listed.get("KeyCount", 0) > 0
