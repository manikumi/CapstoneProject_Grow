"""Output checks (task 2.6): the blocking code checks run before any model review.

Each function returns a list of problems; an empty list means the output passes.
"""
import re
import unicodedata
from typing import Callable

from app.guardrails import advice, pii

MAX_SENTENCES = 3
MAX_REPLY_WORDS = 90
MAX_BULLETS = 6
EXPLAINER_LINKS = 2
PULSE_WORDS = 250

URL = re.compile(r"(?i)\b(?:https?://|www\.)\S+")
NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
ABBREVIATIONS = ("rs", "mr", "mrs", "dr", "no", "approx", "etc", "vs", "e.g", "i.e", "inr", "sr")


def words(text: str) -> int:
    return len(re.findall(r"\S+", text))


def sentence_count(text: str) -> int:
    count = 0
    for part in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])", text.strip()):
        if part.strip():
            count += 1
    # a split after an abbreviation such as "Rs. 500" is not a sentence break
    for abbr in ABBREVIATIONS:
        count -= len(re.findall(rf"(?i)\b{re.escape(abbr)}\.\s+(?=[A-Z0-9])", text))
    return max(count, 1) if text.strip() else 0


def _numbers(text: str) -> set[str]:
    return {m.group(0).replace(",", "").rstrip(".") for m in NUMBER.finditer(text)}


# models often swap in typographic hyphens and quotes when copying a passage
PUNCTUATION = str.maketrans({**{c: "-" for c in "\u2010\u2011\u2012\u2013\u2014\u2212"},
                             "\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"'})


def _squash(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).translate(PUNCTUATION)
    return re.sub(r"\s+", " ", text).strip().lower()


def check_reply(
    sentences: list[str],
    source_id: str | None,
    evidence: list[dict],
    *,
    returned_ids: set[str],
    source_text: Callable[[str], str | None],
) -> list[str]:
    """Checks on a drafted reply: caps, one link, numbers and quotes."""
    problems: list[str] = []
    joined = " ".join(sentences)
    total = sum(sentence_count(s) for s in sentences)
    if not sentences or total == 0:
        problems.append("no sentences")
    if total > MAX_SENTENCES:
        problems.append(f"{total} sentences, limit {MAX_SENTENCES}")
    if words(joined) > MAX_REPLY_WORDS:
        problems.append(f"{words(joined)} words, limit {MAX_REPLY_WORDS}")
    if URL.search(joined):
        problems.append("link inside the sentences (the renderer adds the one link)")
    if pii.detect(joined):
        problems.append("personal data pattern in the sentences")
    kind = advice.classify(joined)
    if kind:
        problems.append(f"{kind} wording in the sentences")

    if not source_id:
        problems.append("no source_id")
    elif source_id not in returned_ids:
        problems.append("source_id was not returned by a tool in this run")

    if not evidence:
        problems.append("no evidence")
    quotes = " ".join(str(e.get("quote", "")) for e in evidence)
    text = source_text(source_id) if source_id else None
    # a number that is part of the scheme's name ("... Midcap 250 Index Fund") is not a claim
    name = re.search(r"(?m)^scheme_name: (.*)$", text or "")
    named = _numbers(name.group(1)) if name and source_id and source_id.startswith("scheme:") else set()
    missing = sorted(n for n in _numbers(joined) if n not in _numbers(quotes) | named)
    if missing:
        problems.append("numbers not in the evidence: " + ", ".join(missing))

    if source_id and text is None:
        problems.append("cited source has no text on file")
    elif text is not None:
        haystack = _squash(text)
        for item in evidence:
            quote = _squash(str(item.get("quote", "")))
            if not quote or quote not in haystack:
                problems.append(f"evidence quote not found in {source_id}: {quote[:40]!r}")
    return problems


def check_pulse(text: str) -> list[str]:
    problems = []
    if words(text) > PULSE_WORDS:
        problems.append(f"{words(text)} words, limit {PULSE_WORDS}")
    if pii.detect(text):
        problems.append("personal data pattern in the pulse")
    return problems


def check_explainer(bullets: list[str], links: list[str]) -> list[str]:
    problems = []
    if not bullets:
        problems.append("no bullets")
    if len(bullets) > MAX_BULLETS:
        problems.append(f"{len(bullets)} bullets, limit {MAX_BULLETS}")
    if len(set(links)) != EXPLAINER_LINKS:
        problems.append(f"{len(set(links))} distinct links, need {EXPLAINER_LINKS}")
    for bullet in bullets:
        if URL.search(bullet):
            problems.append("link inside a bullet")
        if pii.detect(bullet):
            problems.append("personal data pattern in a bullet")
        kind = advice.classify(bullet)
        if kind:
            problems.append(f"{kind} wording in a bullet")
    return problems
