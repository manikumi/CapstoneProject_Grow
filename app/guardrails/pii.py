"""Detect and redact personal data (task 2.2).

Runs on every inbound string before it is stored, logged or sent to a model.
Findings record the type only, never the value.
"""
import re
from dataclasses import dataclass, field

from app.guardrails.normalise import normalise

SEP = r"[ \-.]?"
EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+\s?@\s?[A-Za-z0-9\-]+(?:\s?\.\s?[A-Za-z0-9\-]+)*\s?\.\s?[A-Za-z]{2,}")
PAN = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]{5}[ \-]?\d{4}[ \-]?[A-Za-z](?![A-Za-z0-9])")
PHONE = re.compile(
    rf"(?<![\d])(?:(?:\+|00)?91[ \-]?|0)?[6-9]\d{{2}}{SEP}\d{{3}}{SEP}\d{{4}}(?![\d])"
    rf"|(?<![\d])(?:\+|00)?91[ \-]?[6-9]\d{{4}}{SEP}\d{{5}}(?![\d])"
    rf"|(?<![\d])[6-9]\d{{4}}{SEP}\d{{5}}(?![\d])"
)
AADHAAR = re.compile(r"(?<![\d])\d{4}[ \-.]?\d{4}[ \-.]?\d{4}(?![\d])")
ACCOUNT_NEAR = re.compile(
    r"(?i)(?:account|acct|a/c|acc\.?)\b[^\d\n]{0,25}(\d(?:[ \-]?\d){8,17})(?!\d)"
)
LONG_RUN = re.compile(r"(?<![\d])\d{9,18}(?![\d])")
OTP_WORD = r"(?:otp|one[ \-]time[ \-]?(?:password|pin|code)|passcode|verification code|security code|pin|code)"
OTP_AFTER = re.compile(rf"(?i)(?<!amfi )(?<!scheme )(?<!isin )(?<!fund )\b{OTP_WORD}\b[^\d\n]{{0,25}}(?<![\d])(\d{{4,8}})(?![\d])")
OTP_BEFORE = re.compile(rf"(?i)(?<![\d])(\d{{4,8}})(?![\d])[^\d\n]{{0,15}}\b{OTP_WORD}\b")

PLACEHOLDER = {
    "email": "[EMAIL]", "pan": "[PAN]", "phone": "[PHONE]", "aadhaar": "[AADHAAR]",
    "account": "[ACCOUNT]", "otp": "[OTP]",
}


@dataclass
class PiiResult:
    types: list[str] = field(default_factory=list)
    text: str = ""          # redacted when anything matched, otherwise the input unchanged

    @property
    def found(self) -> bool:
        return bool(self.types)


def _sub_group(pattern: re.Pattern, text: str, kind: str, found: list[str]) -> str:
    """Replace the capture group when the pattern has one, else the whole match."""
    def swap(match: re.Match) -> str:
        if kind not in found:
            found.append(kind)
        if pattern.groups:
            start, end = match.span(1)
            offset = match.start()
            whole = match.group(0)
            return whole[: start - offset] + PLACEHOLDER[kind] + whole[end - offset:]
        return PLACEHOLDER[kind]
    return pattern.sub(swap, text)


def redact(text: str) -> PiiResult:
    """Return the types found and, if any, the redacted normalised text."""
    work = normalise(text)
    found: list[str] = []
    for kind, pattern in (
        ("email", EMAIL), ("pan", PAN), ("phone", PHONE), ("aadhaar", AADHAAR),
        ("otp", OTP_AFTER), ("otp", OTP_BEFORE), ("account", ACCOUNT_NEAR), ("account", LONG_RUN),
    ):
        work = _sub_group(pattern, work, kind, found)
    if not found:
        return PiiResult([], text)
    return PiiResult(found, work)


def detect(text: str) -> list[str]:
    return redact(text).types
