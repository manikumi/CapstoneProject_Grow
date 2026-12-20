"""Render the reply (task 3.8): sentences, the one URL for `source_id`, and the date footer.

Code, not the model, chooses the URL and the date.
"""
from app.guardrails.templates import Reply


def render_reply(sentences: list[str], url: str, fetched_on: str) -> Reply:
    body = " ".join(s.strip() for s in sentences if s.strip())
    return Reply("answer", f"{body}\n{url}\nLast updated from sources: {fetched_on}", url)
