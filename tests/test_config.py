from app.config import load_settings


def test_defaults_without_env(monkeypatch):
    for k in ("EMAIL_RECIPIENTS", "DATA_DIR", "KNOWLEDGE_DB", "APP_DB"):
        monkeypatch.delenv(k, raising=False)
    s = load_settings(dotenv=False)
    assert s.email_recipients == []
    assert s.knowledge_db.name == "knowledge.db"
    assert s.app_db.suffix == ".db"


def test_recipients_split(monkeypatch):
    monkeypatch.setenv("EMAIL_RECIPIENTS", "a@example.com, b@example.com")
    assert load_settings(dotenv=False).email_recipients == ["a@example.com", "b@example.com"]
