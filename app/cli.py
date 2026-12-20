"""Ask one question from the command line (task 3.9):  python -m app.cli "What is the exit load of ...?"

Uses the real model and the built knowledge.db. The question is redacted before it is stored or sent anywhere.
"""
import argparse
import sys

from app.config import load_settings


def build_coordinator(settings=None):
    from app.agents.coordinator import Coordinator
    from app.agents.llm import build_client
    from app.agents.retrieval import KnowledgeIndex
    from app.db.app_db import open_app_db
    from app.indexing.embed import FastEmbedder

    settings = settings or load_settings()
    index = KnowledgeIndex(settings.knowledge_db, FastEmbedder())
    return Coordinator(index, open_app_db(settings.app_db), build_client(settings))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ask one question.")
    parser.add_argument("question")
    parser.add_argument("--last-scheme", help="name of the scheme discussed before, for a follow-up")
    args = parser.parse_args(argv)
    outcome = build_coordinator().handle(args.question, last_scheme=args.last_scheme)
    print(f"[{outcome.status} / {outcome.kind}] flags={outcome.flags}")
    print(outcome.text or "(flagged: no suggested answer, a person should reply)")
    if outcome.routing_note:
        print(f"note: {outcome.routing_note}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
