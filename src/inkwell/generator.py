"""Synthetic submissions. Every title, author and ISBN is made up by a seeded RNG."""

from __future__ import annotations

import io
import random
import zipfile
from typing import Any
from xml.sax.saxutils import escape

from .config import MARKETPLACES
from .isbn import check_digit

_ADJ = [
    "Quiet",
    "Amber",
    "Hollow",
    "Winter",
    "Borrowed",
    "Crooked",
    "Paper",
    "Salt",
    "Distant",
    "Velvet",
    "Broken",
    "Lantern",
]
_NOUN = [
    "Harbour",
    "Orchard",
    "Clockmaker",
    "River",
    "Atlas",
    "Garden",
    "Letters",
    "Lighthouse",
    "Kitchen",
    "Mountain",
    "Archive",
]
_FIRST = [
    "Asha",
    "Tomas",
    "Mirela",
    "Kofi",
    "Linnea",
    "Ravi",
    "Noor",
    "Elin",
    "Marcus",
    "Yuki",
    "Paloma",
    "Idris",
    "Greta",
    "Hana",
]
_LAST = [
    "Verne-Holt",
    "Okafor",
    "Lindqvist",
    "Marsh",
    "Rao",
    "Bellweather",
    "Castellan",
    "Ito",
    "Drummond",
    "Farrow",
    "Szabo",
]
_CATS = ["Fiction", "Mystery", "History", "Cooking", "Poetry", "Travel", "Science", "Children", "Memoir"]
_WORDS = [
    "the",
    "harbour",
    "kept",
    "its",
    "lamps",
    "low",
    "while",
    "a",
    "letter",
    "crossed",
    "the",
    "table",
    "and",
    "nobody",
    "spoke",
    "of",
    "the",
    "winter",
    "that",
    "had",
    "carried",
    "the",
    "boats",
    "away",
    "although",
    "every",
    "window",
    "still",
    "faced",
    "the",
    "water",
    "and",
    "waited",
]


def make_epub(title: str, paragraphs: list[str]) -> bytes:
    """A minimal EPUB-like container (enough structure for the converter to check)."""
    buf = io.BytesIO()
    body = "".join(f"<p>{escape(p)}</p>" for p in paragraphs)
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr("META-INF/container.xml", '<container><rootfile full-path="content.opf"/></container>')
        z.writestr("content.opf", f"<package><title>{escape(title)}</title></package>")
        z.writestr("chapter1.xhtml", f"<html><body>{body}</body></html>")
    return buf.getvalue()


def make_isbn(rng: random.Random) -> str:
    first = "979" + "".join(str(rng.randrange(10)) for _ in range(9))
    return first + check_digit(first)


def make_prices(usd: float) -> dict[str, dict[str, Any]]:
    out = {}
    for market, (currency, rate) in MARKETPLACES.items():
        amount = usd * rate
        out[market] = {"amount": round(amount, 0 if currency == "JPY" else 2), "currency": currency}
    return out


def make_submission(rng: random.Random, number: int) -> dict[str, Any]:
    author = f"{rng.choice(_FIRST)} {rng.choice(_LAST)}"
    title = f"The {rng.choice(_ADJ)} {rng.choice(_NOUN)}"
    paras = [" ".join(rng.choices(_WORDS, k=rng.randint(30, 60))) for _ in range(rng.randint(3, 6))]
    return {
        "job_id": f"INK-{number:06d}",
        "metadata": {
            "title": title,
            "author": author,
            "author_email": f"{author.split()[0].lower()}{number}@authors.example",
            "isbn": make_isbn(rng),
            "language": rng.choice(["en", "de", "hi", "ja", "es"]),
            "categories": rng.sample(_CATS, k=2),
            "description": f"A {rng.choice(_ADJ).lower()} story set around one {rng.choice(_NOUN).lower()}.",
            "prices": make_prices(rng.randint(3, 18) + 0.99),
            "cover": {"width": rng.randint(1000, 2400), "height": rng.randint(1600, 3200)},
        },
        "manuscript": make_epub(title, paras),
    }


def make_submissions(count: int, seed: int = 7, start: int = 1) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    return [make_submission(rng, start + i) for i in range(count)]
