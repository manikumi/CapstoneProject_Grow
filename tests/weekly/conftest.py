import csv
import re
from datetime import date

import pytest

from app.agents.retrieval import KnowledgeIndex
from app.agents.tools import Tools
from app.config import Settings
from app.db.app_db import open_app_db
from app.indexing import build
from app.indexing.embed import FakeEmbedder
from app.weekly import themes as T
from app.weekly.explainer import Bullet, ExplainerDraft
from app.weekly.pulse import PulseDraft
from tests.fakes.model import FakeModel
from tests.indexing.helpers import doc, make_inputs, scheme

TODAY = date(2026, 12, 14)
S01_TEXT = ("[[page 1]]\nExit load\nExit load is a fee charged when units are redeemed within a stated period "
            "after purchase. The exit load applies to the units redeemed and is shown in the scheme document. ") * 6
S02_TEXT = ("[[page 1]]\nRedemption timing\nThe redemption proceeds reach the investor within three working days "
            "of the redemption request for most schemes. The exit load is deducted from the redemption amount. ") * 6
DOCS = [doc("S01", "Exit load guide", S01_TEXT, fmt="pdf"), doc("S02", "Redemption FAQ", S02_TEXT, fmt="pdf")]

REVIEW_ROWS = [
    ("r1", "2026-12-12", 1, "KYC verification is stuck for a week and nobody replies"),
    ("r2", "2026-12-11", 2, "My KYC got rejected again, very slow process"),
    ("r3", "2026-12-10", 1, "KYC pending since many days, call me on 9876543210 please"),
    ("r4", "2026-12-10", 2, "UPI payment failed but money was debited from my bank"),
    ("r5", "2026-12-09", 1, "Payment for my SIP failed twice"),
    ("r6", "2026-12-09", 3, "Why was an exit load charged when I withdrew my money? Nobody explains it"),
    ("r7", "2026-12-08", 2, "Cannot download my statement for tax filing"),
    ("r8", "2026-12-08", 5, "Nice app"),
    ("r9", "2026-12-07", 1, "Exit load deducted on redemption, what is this charge"),
    ("r10", "2026-12-05", 2, "Payment page keeps loading, UPI payment fails"),
    ("r11", "2026-12-04", 1, "KYC KYC KYC still pending"),
    ("r12", "2026-12-03", 4, "Statement download works but is slow"),
    ("r13", "2026-10-01", 1, "Old review outside the window about KYC"),
]
PLANTED = "9876543210"


@pytest.fixture
def index(tmp_path):
    processed, sources = make_inputs(tmp_path, schemes=[scheme()], helps=[], docs=DOCS)
    embedder = FakeEmbedder()
    path = tmp_path / "knowledge.db"
    build.build(processed, sources, path, embedder)
    idx = KnowledgeIndex(path, embedder, threshold=0.3)
    yield idx
    idx.close()


@pytest.fixture
def db():
    d = open_app_db(":memory:")
    yield d
    d.close()


@pytest.fixture
def settings(tmp_path):
    return Settings(google_doc_id="DOC123", email_recipients=["team@example.com"], data_dir=tmp_path)


@pytest.fixture
def csv_path(tmp_path):
    path = tmp_path / "reviews.csv"
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["reviewId", "userName", "userImage", "content", "score", "at", "reviewCreatedVersion"])
        for rid, day, score, text in REVIEW_ROWS:
            w.writerow([rid, "Real Person Name", "http://avatar.example/x.png", text, score, day + " 10:00:00", "9.1"])
    return path


# ---- scripted model replies -------------------------------------------------
def _reviews_in(messages: str) -> list[tuple[str, str]]:
    return re.findall(r'<review id=\\"([^"\\]+)\\">(.*?)</review>', messages)


def label_by_keyword(messages: str):
    labels = []
    for rid, text in _reviews_in(messages):
        t = text.lower()
        theme = 0 if "kyc" in t else 1 if ("payment" in t or "upi" in t) else 2 if "statement" in t else -1
        labels.append(T.LabelItem(review_id=rid, theme=theme))
    return T.LabelBatch(labels=labels)


THEMES = T.ThemeSet(themes=[T.ThemeDef(name="KYC delays", description="KYC takes long"),
                            T.ThemeDef(name="Payment failures", description="UPI payments fail"),
                            T.ThemeDef(name="Statements", description="Statement download issues")])
CONFUSION = T.Confusion(topic="exit load on redemption", description="Users do not know why an exit load is deducted",
                        question="What is an exit load and when is it charged?", topic_keys=["exit_load"],
                        review_ids=["r6", "r9"])  # these two are in no top-3 theme: replaced in tests that need it


def confusion_from_top(messages: str):
    ids = [rid for rid, _ in _reviews_in(messages)][:2]
    return CONFUSION.model_copy(update={"review_ids": ids})


def pick_three(messages: str):
    ids = list(dict.fromkeys(rid for rid, _ in _reviews_in(messages)))[:3]
    return PulseDraft(theme_notes=["Verification waits are long", "Payments fail at checkout", "Statements are slow"],
                      quote_review_ids=ids, actions=["Show KYC status in the app", "Retry failed UPI payments",
                                                     "Explain exit load before redemption"])


EXPLAINER_TURN = [("search_documents", {"query": "exit load fee redeemed", "isin": ""}),
                  ("search_documents", {"query": "redemption proceeds timing exit load", "isin": ""})]
GOOD_EXPLAINER = ExplainerDraft(status="answered", title="Exit load", bullets=[
    Bullet(text="An exit load is a fee charged when units are redeemed within a stated period after purchase.",
           source_id="S01", quote="Exit load is a fee charged when units are redeemed within a stated period after purchase"),
    Bullet(text="Redemption proceeds reach the investor within three working days for most schemes.",
           source_id="S02", quote="The redemption proceeds reach the investor within three working days of the redemption request")])


def full_script(**over):
    from app.agents.models import Verdict
    script = {"themes": [THEMES], "labeller": [label_by_keyword] * 3, "confusion": [confusion_from_top],
              "explainer": [EXPLAINER_TURN, GOOD_EXPLAINER], "reviewer": [Verdict(passed=True)],
              "pulse": [pick_three]}
    script.update(over)
    return script
