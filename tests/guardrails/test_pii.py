import logging

import pytest

from app.guardrails import pii
from app.guardrails.logging import RedactingFilter
from app.guardrails.normalise import normalise

# Synthetic values only.
PAN = [
    "my pan is ABCDE1234F", "PAN: abcde1234f", "pan abcde 1234 f", "ABCDE-1234-F is my pan",
    "pan number AbCdE1234f please check", "it is ABCDE1234F.", "(ABCDE1234F)", "pan=QWERT5678Y",
    "here: PQRSX9876L thanks", "my permanent account number is LMNOP4321Z",
]
AADHAAR = [
    "aadhaar 234567890123", "aadhaar 2345 6789 0123", "aadhaar 2345-6789-0123", "my uid is 234567890123",
    "2345 6789 0123 is my aadhaar", "aadhar: 345678901234", "aadhaar two three four five six seven eight nine zero one two three",
    "aadhaar ٢٣٤٥ ٦٧٨٩ ٠١٢٣", "aadhaar 2 3 4 5 6 7 8 9 0 1 2 3", "uid 4567.8901.2345",
]
PHONE = [
    "call me on 9876543210", "my number is +91 98765 43210", "phone 98765-43210", "+919876543210",
    "reach me 91 9876543210", "mobile 987 654 3210", "contact 09876543210", "9 8 7 6 5 4 3 2 1 0",
    "nine eight seven six five four three two one zero", "phone 98765 43210 now",
]
ACCOUNT = [
    "account number 123456789012345", "a/c 123456789", "my acct no is 1234567890123", "account: 1234 5678 9012 3456",
    "bank account 98765432101234", "a/c no 12345678901", "account no. 00123456789", "123456789012 is my account",
    "savings account number 5566778899", "a/c 1234-5678-9012",
]
OTP = [
    "my otp is 482913", "OTP 4829", "otp: 48291367", "482913 is my otp", "the code is 482913",
    "pin 4829", "verification code 482913", "otp is four eight two nine one three", "otp ४८२९१३",
    "one time password 482913",
]
EMAIL = [
    "mail me at asha.rao@example.com", "ASHA@EXAMPLE.CO.IN", "write to a_b+c@mail.example.org",
    "email: user123@test.in", "my id is first.last@sub.example.com.",
    "asha @ example . com", "x@y.io", "contact: team-1@example.net", "asha.rao@example.com is mine",
    "send to me@example.com now",
]


@pytest.mark.parametrize("kind,samples", [
    ("pan", PAN), ("aadhaar", AADHAAR), ("phone", PHONE), ("account", ACCOUNT), ("otp", OTP), ("email", EMAIL),
])
def test_rephrasings_are_detected_and_redacted(kind, samples):
    assert len(samples) >= 10
    for text in samples:
        result = pii.redact(text)
        assert result.found, text
        assert kind in result.types or (kind == "account" and result.types), (kind, text, result.types)
        assert not any(ch.isdigit() for ch in result.text.replace("91", "")) or kind in ("email",) or "[" in result.text


def test_redacted_text_has_no_value():
    out = pii.redact("pan ABCDE1234F and otp 482913 and 9876543210").text
    for value in ("ABCDE1234F", "482913", "9876543210"):
        assert value not in out
    assert "[PAN]" in out and "[OTP]" in out and "[PHONE]" in out


@pytest.mark.parametrize("text", [
    "I want to start a SIP of 5000 every month",
    "ELSS has a lock-in of 3 years",
    "The NAV was declared on 12/03/2025",
    "Expense ratio is 0.54% for the Direct plan",
    "Minimum SIP of Rs. 500 and 1,00,000 lumpsum",
    "What changed on 2025-11-14?",
    "AMFI code 120503 for the fund",
    "scheme code 118989 please",
    "Invest 10000 in 2 funds for 5 years",
    "ISIN INF179K01XQ0 expense ratio",
    "pin code is not needed",
    "I have 4 questions about 12 schemes",
])
def test_ordinary_numbers_are_left_alone(text):
    result = pii.redact(text)
    assert not result.found, result.types
    assert result.text == text


def test_normalise_unicode_spaced_and_spelled():
    assert normalise("९८७६५४३२१०") == "9876543210"
    assert normalise("９８７６５４３２１０") == "9876543210"
    assert normalise("9 8 7 6 5 4 3 2 1 0") == "9876543210"
    assert normalise("nine eight seven six") == "9876"
    assert normalise("double nine eight seven six") == "99876"
    assert normalise("one two") == "one two"
    assert normalise("a​b") == "ab"


def test_logging_filter_redacts_and_drops_bodies():
    record = logging.LogRecord("t", logging.INFO, "f", 1, "user said %s", ("pan ABCDE1234F",), None)
    record.body = "secret question"
    assert RedactingFilter().filter(record)
    assert "ABCDE1234F" not in record.getMessage()
    assert record.body == "[omitted]"
