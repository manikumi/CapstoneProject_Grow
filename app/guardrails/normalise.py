"""Input normalising (task 2.1).

Detection runs on a normalised copy so rephrased input is still caught:
Unicode digits (Devanagari, Arabic-Indic, full-width ...) become 0-9, spelled-out
digits and spaced digits are joined into one number.
"""
import re
import unicodedata

DIGIT_WORDS = {
    "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
}
REPEATS = {"double": 2, "triple": 3}

_WORD = "|".join(DIGIT_WORDS)
_REPEAT = "|".join(REPEATS)
_ITEM = rf"(?:(?:{_REPEAT})[\s-]+)?(?:{_WORD})"
SPELLED = re.compile(rf"\b{_ITEM}(?:[\s,.-]+{_ITEM}){{3,}}\b", re.IGNORECASE)
SPACED = re.compile(r"(?<![\d.,])\d(?:[ \-.,]\d){3,}(?![\d])")
ZERO_WIDTH = dict.fromkeys(map(ord, "​‌‍⁠﻿­"))


def _digits(text: str) -> str:
    out = []
    for ch in text:
        out.append(str(unicodedata.decimal(ch)) if ch.isdigit() and unicodedata.decimal(ch, None) is not None else ch)
    return "".join(out)


def _spelled(match: re.Match) -> str:
    digits = []
    tokens = re.findall(rf"{_REPEAT}|{_WORD}", match.group(0), re.IGNORECASE)
    times = 1
    for token in tokens:
        low = token.lower()
        if low in REPEATS:
            times = REPEATS[low]
        else:
            digits.append(DIGIT_WORDS[low] * times)
            times = 1
    return "".join(digits)


def normalise(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).translate(ZERO_WIDTH)
    text = _digits(text)
    text = SPELLED.sub(_spelled, text)
    text = SPACED.sub(lambda m: re.sub(r"\D", "", m.group(0)), text)
    return text
