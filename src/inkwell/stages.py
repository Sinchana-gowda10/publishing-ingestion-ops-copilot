"""The five pipeline stages, each a Lambda-style `handler(event, ctx)`."""

from __future__ import annotations

import io
import time
import zipfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import httpx

from .aws import Aws
from .config import BUCKET, MARKETPLACES
from .isbn import check_digit
from .storefront import Storefront


class StageError(Exception):
    """A stage rejected the job for a reason it understands."""


class ValidationError(StageError):
    pass


class ManuscriptError(StageError):
    pass


class QualityError(StageError):
    pass


class StorefrontError(StageError):
    pass


@dataclass
class JobLog:
    """Per-job log lines, persisted to logs/<job>.log so tools can read them later."""

    job_id: str
    lines: list[str] = field(default_factory=list)

    def write(self, level: str, stage: str, message: str) -> None:
        ts = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
        clean = " ".join(str(message).split())
        self.lines.append(f"{ts} {level:<5} [{stage}] {clean}")


@dataclass
class Context:
    aws: Aws
    storefront: Storefront
    http: httpx.Client
    config: dict[str, Any]
    log: JobLog
    endpoints: dict[str, str]  # marketplace -> base url


Event = dict[str, Any]


def upload(event: Event, ctx: Context) -> Event:
    job = event["job_id"]
    meta = ctx.aws.get_json(f"submissions/{job}/metadata.json")
    head = ctx.aws.s3.head_object(Bucket=BUCKET, Key=f"submissions/{job}/manuscript.epub")
    title = str(meta.get("title", ""))[:200]
    ctx.log.write("INFO", "upload", f"received title='{title}' manuscript_bytes={head['ContentLength']}")
    return {**event, "bytes": head["ContentLength"]}


def _check_prices(prices: dict[str, Any], max_dev: float) -> None:
    usd = prices.get("US", {}).get("amount")
    for market, (currency, rate) in MARKETPLACES.items():
        price = prices.get(market)
        if not price:
            raise ValidationError(f"price list has no entry for marketplace {market}")
        if price["currency"] != currency:
            raise ValidationError(
                f"price list inconsistent: {market} is listed in {price['currency']}, expected {currency}"
            )
        expected = usd * rate
        if abs(price["amount"] - expected) / expected > max_dev:
            raise ValidationError(
                f"price list inconsistent: {market} price {price['amount']} {currency} is far from the "
                f"US list price equivalent {expected:.2f} {currency}"
            )


def validate_metadata(event: Event, ctx: Context) -> Event:
    cfg = ctx.config["validate_metadata"]
    max_dev = cfg["max_price_deviation"]
    meta = ctx.aws.get_json(f"submissions/{event['job_id']}/metadata.json")
    missing = [f for f in cfg["required"] if not meta.get(f) or not str(meta[f]).strip()]
    if missing:
        raise ValidationError(f"required field(s) empty or absent: {', '.join(missing)}")
    isbn = meta["isbn"].replace("-", "")
    if len(isbn) != 13 or not isbn.isdigit():
        raise ValidationError(f"ISBN '{meta['isbn']}' is not 13 digits")
    if check_digit(isbn[:12]) != isbn[12]:
        raise ValidationError(
            f"ISBN {isbn} failed checksum: last digit is {isbn[12]}, computed {check_digit(isbn[:12])}"
        )
    _check_prices(meta["prices"], max_dev)
    ctx.log.write("INFO", "validate_metadata", "metadata accepted")
    return event


def convert(event: Event, ctx: Context) -> Event:
    job, cfg = event["job_id"], ctx.config["convert"]
    raw = ctx.aws.get_bytes(f"submissions/{job}/manuscript.epub")
    if len(raw) / 1024 > cfg["max_manuscript_kb"]:
        raise ManuscriptError(f"manuscript is {len(raw) // 1024} KB, limit {cfg['max_manuscript_kb']} KB")
    if raw[:4] == b"%PDF":
        raise ManuscriptError("unsupported manuscript format: file starts with %PDF, expected an EPUB container")
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            if z.read("mimetype") != b"application/epub+zip":
                raise ManuscriptError("container mimetype is not application/epub+zip")
            text = z.read("chapter1.xhtml").decode()
    except (zipfile.BadZipFile, KeyError) as exc:
        raise ManuscriptError(f"cannot open manuscript container: {exc}") from exc
    words = len(text.replace("<p>", " ").replace("</p>", " ").split())
    formats = [f"{f}.bin" for f in cfg["output_formats"]]
    ctx.aws.put_json(f"converted/{job}.json", {"words": words, "formats": formats})
    ctx.log.write("INFO", "convert", f"converted words={words} formats={len(formats)}")
    return {**event, "words": words}


def quality_check(event: Event, ctx: Context) -> Event:
    job, cfg = event["job_id"], ctx.config["quality_check"]
    meta = ctx.aws.get_json(f"submissions/{job}/metadata.json")
    min_w, min_h = cfg["min_cover"]
    converted = ctx.aws.get_json(f"converted/{job}.json")
    cover = meta["cover"]
    if cover["width"] < min_w or cover["height"] < min_h:
        raise QualityError(f"cover is {cover['width']}x{cover['height']} px, minimum is {min_w}x{min_h} px")
    if converted["words"] < cfg["min_words"]:
        raise QualityError(f"manuscript has {converted['words']} words, minimum is {cfg['min_words']}")
    ctx.log.write("INFO", "quality_check", "cover and text passed")
    return event


def _put_listing(ctx: Context, job: str, market: str, listing: dict[str, Any]) -> None:
    cfg = ctx.config["publish"]
    base, attempts = ctx.endpoints[market], cfg["attempts"]
    timeout = httpx.Timeout(cfg["read_timeout_s"], connect=cfg["connect_timeout_s"])
    for attempt in range(1, attempts + 1):
        try:
            res = ctx.http.put(f"{base}/listings/{job}/{market}", json=listing, timeout=timeout)
            if res.status_code < 300:
                return
            extra = f" Retry-After={res.headers['Retry-After']}" if "Retry-After" in res.headers else ""
            problem = f"HTTP {res.status_code}{extra} body={res.text[:120]}"
        except httpx.ConnectTimeout:
            problem = f"no TCP connection after {cfg['connect_timeout_s']}s (connect timeout)"
        except httpx.HTTPError as exc:
            problem = f"{type(exc).__name__}: {exc}"
        if attempt < attempts:
            ctx.log.write("WARN", "publish", f"storefront {market} {base} {problem}; retry {attempt}/{attempts}")
            time.sleep(0.01 * 2**attempt)
    raise StorefrontError(f"storefront {market} {base} gave up after {attempts} attempts: {problem}")


def publish(event: Event, ctx: Context) -> Event:
    job = event["job_id"]
    ctx.aws.get_json(f"converted/{job}.json")
    meta = ctx.aws.get_json(f"submissions/{job}/metadata.json")
    for market in MARKETPLACES:
        listing = {"title": meta["title"], "isbn": meta["isbn"], "price": meta["prices"][market]}
        _put_listing(ctx, job, market, listing)
    ctx.log.write("INFO", "publish", f"listed on {len(MARKETPLACES)} storefronts")
    return event


HANDLERS = {
    "upload": upload,
    "validate_metadata": validate_metadata,
    "convert": convert,
    "quality_check": quality_check,
    "publish": publish,
}
