"""What the web application needs, passed in so tests can use fakes."""
import sqlite3
from dataclasses import dataclass
from typing import Callable

from app.actions.executor import McpLike
from app.agents.coordinator import Coordinator
from app.agents.llm import ModelClient
from app.agents.retrieval import KnowledgeIndex
from app.config import Settings
from app.db.app_db import connect_app_db


@dataclass
class Deps:
    settings: Settings
    index: KnowledgeIndex
    client: ModelClient
    mcp: McpLike | None = None                      # None: approvals are recorded but cannot run
    start_weekly: Callable[[], None] | None = None  # starts a weekly run in the background

    def connect(self) -> sqlite3.Connection:
        return connect_app_db(self.settings.app_db)

    def coordinator(self, db: sqlite3.Connection) -> Coordinator:
        return Coordinator(self.index, db, self.client)
