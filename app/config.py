"""Settings read from environment variables (and a local .env file, if present)."""
import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    """Load KEY=VALUE lines into os.environ without overriding existing values."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip("'\""))


@dataclass(frozen=True)
class Settings:
    anthropic_api_key: str = ""
    mcp_server_url: str = ""
    mcp_auth_token: str = ""
    google_doc_id: str = ""
    email_recipients: list[str] = field(default_factory=list)
    investor_access_code: str = ""
    staff_password: str = ""
    session_secret: str = ""
    data_dir: Path = ROOT / "data"
    knowledge_db: Path = ROOT / "data" / "processed" / "knowledge.db"
    app_db: Path = ROOT / "data" / "app.db"


def _path(name: str, default: Path) -> Path:
    value = os.environ.get(name)
    if not value:
        return default
    p = Path(value)
    return p if p.is_absolute() else ROOT / p


def load_settings(dotenv: bool = True) -> Settings:
    if dotenv:
        _load_dotenv(ROOT / ".env")
    env = os.environ.get
    data_dir = _path("DATA_DIR", ROOT / "data")
    return Settings(
        anthropic_api_key=env("ANTHROPIC_API_KEY", ""),
        mcp_server_url=env("MCP_SERVER_URL", ""),
        mcp_auth_token=env("MCP_AUTH_TOKEN", ""),
        google_doc_id=env("GOOGLE_DOC_ID", ""),
        email_recipients=[e.strip() for e in env("EMAIL_RECIPIENTS", "").split(",") if e.strip()],
        investor_access_code=env("INVESTOR_ACCESS_CODE", ""),
        staff_password=env("STAFF_PASSWORD", ""),
        session_secret=env("SESSION_SECRET", ""),
        data_dir=data_dir,
        knowledge_db=_path("KNOWLEDGE_DB", data_dir / "processed" / "knowledge.db"),
        app_db=_path("APP_DB", data_dir / "app.db"),
    )
