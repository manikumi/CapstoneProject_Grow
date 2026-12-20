import pytest

from app.agents.coordinator import Coordinator
from app.agents.retrieval import KnowledgeIndex
from app.db.app_db import open_app_db
from app.indexing import build
from app.indexing.embed import FakeEmbedder
from tests.indexing.helpers import doc, help_record, make_inputs, scheme

HELPS = [help_record("cancel-sip", "How can I cancel my SIP?",
                     "Open the SIP tab and tap cancel to stop the monthly SIP instalment.")]
ELSS = doc("S01", "ELSS investor guide",
           "[[page 1]]\nELSS lock-in\nELSS funds have a lock-in period of three years from each investment. " * 12,
           fmt="pdf")
SCHEMES = [
    scheme(),                                                       # Alpha Equity Fund, expense ratio 0.85
    scheme("INF000B00002", "Beta Debt Fund Direct Growth", fund_name="Beta Debt Fund", expense_ratio="0.40"),
    scheme("INF000C00003", "Gamma Midcap Fund Direct Growth", fund_name="Gamma Midcap Fund"),
    scheme("INF000D00004", "Gamma Midcap Opportunities Fund Direct Growth", fund_name="Gamma Midcap Opportunities Fund"),
    scheme("INF000E00005", "Delta ELSS Tax Saver Fund Direct Growth", fund_name="Delta ELSS Tax Saver Fund",
           lock_in={"years": 3, "months": 0, "days": 0}),
]


@pytest.fixture
def index(tmp_path):
    processed, sources = make_inputs(tmp_path, schemes=SCHEMES, helps=HELPS, docs=[ELSS])
    embedder = FakeEmbedder()
    path = tmp_path / "knowledge.db"
    build.build(processed, sources, path, embedder)
    idx = KnowledgeIndex(path, embedder, threshold=0.3)
    yield idx
    idx.close()


@pytest.fixture
def app_db():
    db = open_app_db(":memory:")
    yield db
    db.close()


@pytest.fixture
def make(index, app_db):
    def factory(script):
        from tests.fakes.model import FakeModel
        model = FakeModel(script)
        return Coordinator(index, app_db, model), model
    return factory
