"""Logging filter (task 2.3): a second net behind the PII gate.

Redacts anything PII-shaped in log messages and blanks fields that carry
request or response bodies, so a body is never written to a log.
"""
import logging

from app.guardrails.pii import redact

BODY_FIELDS = ("body", "request_body", "response_body", "content", "question", "reply", "payload", "prompt")


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        record.msg, record.args = redact(message).text, None
        for name in BODY_FIELDS:
            if hasattr(record, name):
                setattr(record, name, "[omitted]")
        if record.exc_text:
            record.exc_text = redact(record.exc_text).text
        return True


def install(logger: logging.Logger | None = None) -> None:
    """Attach the filter to every handler of the logger (the root logger by default)."""
    logger = logger or logging.getLogger()
    for handler in logger.handlers:
        if not any(isinstance(f, RedactingFilter) for f in handler.filters):
            handler.addFilter(RedactingFilter())
