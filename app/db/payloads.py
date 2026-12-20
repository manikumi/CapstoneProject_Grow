"""Hash of an action payload: the approval is tied to exactly this text."""
import hashlib


def payload_hash(payload: str) -> str:
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
