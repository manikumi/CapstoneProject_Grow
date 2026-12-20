import re

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.deps import Deps
from app.indexing import build
from app.agents.retrieval import KnowledgeIndex
from app.indexing.embed import FakeEmbedder
from app.main import create_app
from tests.agents.conftest import ELSS, HELPS, SCHEMES
from tests.fakes.mcp import FakeMcp
from tests.fakes.model import FakeModel
from tests.indexing.helpers import make_inputs

PASSWORD = "staff-pass"
CODE = "investor-code"
WORKFLOW = "w" * 40


@pytest.fixture
def index(tmp_path):
    processed, sources = make_inputs(tmp_path, schemes=SCHEMES, helps=HELPS, docs=[ELSS])
    embedder = FakeEmbedder()
    path = tmp_path / "knowledge.db"
    build.build(processed, sources, path, embedder)
    idx = KnowledgeIndex(path, embedder, threshold=0.3)
    yield idx
    idx.close()


class Env:
    """The app under test plus handles for scripting the model and the MCP fake."""

    def __init__(self, index, tmp_path, code=CODE):
        self.settings = Settings(staff_password=PASSWORD, session_secret="s" * 32, investor_access_code=code,
                                 workflow_token=WORKFLOW, google_doc_id="DOC1",
                                 email_recipients=["team@example.com"], data_dir=tmp_path,
                                 app_db=tmp_path / "app.db")
        self.model = FakeModel({})
        self.mcp = FakeMcp()
        self.started = []
        self.deps = Deps(self.settings, index, self.model, self.mcp, lambda: self.started.append(1))
        self.app = create_app(self.deps)

    def script(self, **roles):
        for role, items in roles.items():
            self.model.script.setdefault(role, []).extend(items)

    def client(self) -> TestClient:
        return TestClient(self.app, follow_redirects=False)

    def db(self):
        return self.deps.connect()

    def staff(self) -> tuple[TestClient, str]:
        c = self.client()
        r = c.post("/login", data={"password": PASSWORD})
        assert r.status_code == 303
        return c, csrf_of(c.get("/queue").text)

    def investor(self, code=CODE) -> TestClient:
        c = self.client()
        assert c.post("/chat/access", json={"code": code}).status_code == 200
        return c


def csrf_of(html: str) -> str:
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


@pytest.fixture
def env(index, tmp_path):
    return Env(index, tmp_path)
