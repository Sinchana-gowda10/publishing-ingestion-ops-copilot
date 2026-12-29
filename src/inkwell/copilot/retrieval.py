"""BM25 over the knowledge-base articles."""

from __future__ import annotations

import math
import os
import re
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

ROOT = Path(os.environ.get("INKWELL_ROOT") or Path(__file__).resolve().parents[3])
CORPUS = ("kb/*.md",)
_STOP = set("a an and are at be by for from has have in is it its of on or that the this to was were when with".split())


@dataclass(frozen=True)
class Section:
    source: str
    heading: str
    text: str


def tokens(text: str) -> list[str]:
    parts = re.findall(r"[A-Za-z]+|\d+", re.sub(r"([a-z])([A-Z])", r"\1 \2", text))
    return [p.lower() for p in parts if p.lower() not in _STOP and len(p) > 1]


@lru_cache
def load_sections(root: Path = ROOT) -> tuple[Section, ...]:
    """Reviewed articles only. Generated drafts in kb/generated are not retrieved until a person moves them."""
    out = []
    for pattern in CORPUS:
        for path in sorted(root.glob(pattern)):
            title, _, body = path.read_text(encoding="utf-8").partition("\n")
            text = " ".join(re.sub(r"^## (.+)$", r"\1:", body, flags=re.M).split())
            out.append(Section(path.stem, title.lstrip("# ").strip(), text))
    return tuple(out)


def search(query: str, k: int = 3, sections: tuple[Section, ...] | None = None) -> list[Section]:
    sections = load_sections() if sections is None else sections
    docs = [Counter(tokens(f"{s.heading} {s.text}")) for s in sections]
    if not docs:
        return []
    avg = sum(sum(d.values()) for d in docs) / len(docs)
    df = Counter(t for d in docs for t in d)
    scored = []
    for section, doc in zip(sections, docs, strict=True):
        size, score = sum(doc.values()), 0.0
        for term in set(tokens(query)):
            if doc[term]:
                idf = math.log(1 + (len(docs) - df[term] + 0.5) / (df[term] + 0.5))
                score += idf * doc[term] * 2.2 / (doc[term] + 1.2 * (0.25 + 0.75 * size / avg))
        if score > 0:
            scored.append((score, section))
    scored.sort(key=lambda pair: -pair[0])
    return [s for _, s in scored[:k]]
