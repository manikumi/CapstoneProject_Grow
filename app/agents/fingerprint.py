"""Question fingerprints (task 6.1, architecture 10.1): the same question asked again gets the same string.

    scheme_fact:<isin>:<field>[+<field>]     from the scheme looked up and the fields asked
    process:<help article id>                from a code-run search of the help articles
    concept:<words>                          from the question's own words

No model is involved here. Refused, personal-data and off-topic questions get none, so they are never counted.
A concept asked in quite different words gets a different fingerprint.
"""
import re

from app.agents.retrieval import KnowledgeIndex

FILLER = {
    "a", "an", "the", "is", "are", "am", "was", "be", "do", "does", "did", "can", "could", "would", "will", "i", "you",
    "my", "me", "we", "to", "of", "in", "on", "for", "and", "or", "it", "this", "that", "with", "at", "by", "from",
    "what", "whats", "s", "how", "why", "when", "which", "mean", "means", "meaning", "explain", "define",
    "definition", "tell", "about", "please", "kindly", "mutual", "fund", "funds",
}


def concept_key(question: str) -> str:
    words = {w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w
             for w in re.findall(r"[a-z0-9]+", question.lower()) if w not in FILLER}
    return " ".join(sorted(words))


def fingerprint(index: KnowledgeIndex, intent: str, question: str, *, isin: str | None = None,
                fields: list[str] | None = None) -> str | None:
    if intent == "scheme_fact":
        return f"scheme_fact:{isin}:{'+'.join(sorted(set(fields)))}" if isin and fields else None
    if intent == "process_help":
        found = index.search(question, doc_types=("help",))
        return f"process:{found.hits[0].source_id}" if found.covered and found.hits else None
    if intent == "concept":
        key = concept_key(question)
        return f"concept:{key}" if key else None
    return None
