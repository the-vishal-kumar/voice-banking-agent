"""FAQ retrieval over the policy documents: in-process BM25, no embeddings (ADR 0007)."""

import math
import re
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from voice_banking_agent.agent.speech import rupees_in_words

# Midway between the lowest positive top-1 score and the highest negative top-1 score on the labelled set.
FAQ_MIN_SCORE = 1.564
_K1, _B = 1.2, 0.75
_STOP = set(
    "a an and are as at be but by can do does for from had has have how i if in is it its me my no not of on or "
    "our so than that the their them then there these they this to up us was we were what when where which who "
    "will with would you your bank gyaan customer fictional demo".split()
)
_UNSURE = "i'm not sure about that one"
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_RUPEES = re.compile(r"₹\s?(\d+(?:[.,]\d+)*)(?:\s*(lakh|crore))?")


@dataclass(frozen=True)
class Result:
    hit: bool
    ids: tuple[str, ...]
    score: float
    prompt: str
    sources_text: str
    title: str


def _tokens(text: str) -> list[str]:
    out = []
    for raw in re.findall(r"[a-z0-9]+", text.lower()):
        if raw not in _STOP and (word := _stem(raw)) not in _STOP:
            out.append(word)
    return out


# Words a caller (or the model's query) uses for what the policies call something else. Added from real eval misses:
# "KYC renewal process" missed "KYC has to be updated", and "KYC expired" never meets "overdue".
_SAME = {"renew": "updat", "renewal": "updat", "expir": "overdu"}


def _stem(word: str) -> str:
    word = _stem_only(word)
    return _SAME.get(word, word)


def _stem_only(word: str) -> str:
    """A light suffix strip, so "update", "updated" and "updates" meet (the spec's trailing-s rule alone missed
    the KYC question on a real query: "KYC expired update" against "KYC has to be updated")."""
    for suffix in ("ing", "ed", "es", "e", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            return word[: -len(suffix)]
    return word


def _slug(heading: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", heading.lower()).strip("-")


def _title(h1: str, h2: str) -> str:
    head = h1.removeprefix("Gyaan Bank: ")
    return ": ".join(p[:1].upper() + p[1:] for p in (head, h2) if p)


def _load() -> list[tuple[str, str, str, list[str]]]:
    """Chunks as (id, text, title, tokens): one per list item, or per plain paragraph, under its heading."""
    chunks = []
    for path in sorted((Path(__file__).parents[1] / "seed" / "policies").glob("*.md")):
        h1 = h2 = ""
        count: dict[str, int] = {}
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("## "):
                h2 = line[3:].strip()
            elif line.startswith("# "):
                h1, h2 = line[2:].strip(), ""
            elif line and not line.startswith("Gyaan Bank is a fictional bank"):
                item = re.sub(r"^(?:-|\d+\.)\s+", "", line)
                slug = _slug(h2 or h1)
                n = count[slug] = count.get(slug, 0) + 1
                text = ": ".join(p for p in (h1, h2, item) if p)
                tokens = _tokens(f"{h1} {h2}") * 2 + _tokens(item)
                chunks.append((f"{path.stem}#{slug}-{n}", text, _title(h1, h2), tokens))
    return chunks


_CHUNKS = _load()
_AVG = sum(len(c[3]) for c in _CHUNKS) / len(_CHUNKS)
_DF = Counter(t for c in _CHUNKS for t in set(c[3]))


def _bm25(terms: set[str], tokens: list[str]) -> float:
    tf, n = Counter(tokens), len(_CHUNKS)
    score = 0.0
    for t in terms & tf.keys():
        idf = math.log(1 + (n - _DF[t] + 0.5) / (_DF[t] + 0.5))
        score += idf * tf[t] * (_K1 + 1) / (tf[t] + _K1 * (1 - _B + _B * len(tokens) / _AVG))
    return score


def search(query: str) -> Result:
    terms = set(_tokens(query[:120]))
    ranked = sorted(((_bm25(terms, c[3]), i) for i, c in enumerate(_CHUNKS)), reverse=True)
    top, i = ranked[0]
    if top <= 0:
        return Result(False, (), 0.0, "", "", "")
    matched = len(terms & set(_CHUNKS[i][3]))
    hit = top >= FAQ_MIN_SCORE and matched >= (1 if len(terms) <= 2 else 2) and matched / len(terms) >= 0.5
    if not hit:
        return Result(False, (_CHUNKS[i][0],), top, "", "", "")
    used = [_CHUNKS[i]] + [_CHUNKS[j] for s, j in ranked[1:2] if s >= 0.6 * top]
    sources = "\n".join(f"[{c[0]}] {c[1]}" for c in used)
    prompt = (
        f"SOURCES\n{sources}\n"
        "Answer only from SOURCES, in at most two short sentences, plain speech. Quote any amount exactly as "
        "written in SOURCES. If SOURCES do not answer the question, say only: I'm not sure about that one."
    )
    return Result(True, tuple(c[0] for c in used), top, prompt, "\n".join(c[1] for c in used), used[0][2])


def _numbers(text: str) -> set[str]:
    return {n.replace(",", "") for n in _NUMBER.findall(text)}


def grounded_answer(answer: str, sources_text: str) -> str | None:
    """Spec 4.4: None if ungrounded, empty or the bare unsure line; else the answer with rupee amounts in words."""
    bare = answer.strip().replace("’", "'").rstrip(".!").lower()
    if not bare or bare == _UNSURE or not _numbers(answer) <= _numbers(sources_text):
        return None

    def spoken(m: re.Match) -> str:
        if m[2]:
            return f"{m[1]} {m[2]} rupees"
        return rupees_in_words(Decimal(m[1].replace(",", "")))

    return _RUPEES.sub(spoken, answer)
