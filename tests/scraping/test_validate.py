import json

from app.scraping import validate
from app.scraping.service import FILES


def write(directory, kind, records):
    directory.mkdir(parents=True, exist_ok=True)
    with open(directory / FILES[kind], "w", encoding="utf-8") as fh:
        for r in records:
            fh.write(json.dumps(r) + "\n")


def good(directory, schemes=20, help_=20, docs=20):
    write(directory, "schemes", [{"url": f"s{i}", "scheme_name": "n", "isin": "i"} for i in range(schemes)])
    write(directory, "help", [{"url": f"h{i}", "answer": "a"} for i in range(help_)])
    write(directory, "documents", [{"url": f"d{i}", "text": "t" * 500} for i in range(docs)])


def test_good_build_passes(tmp_path):
    good(tmp_path / "new")
    assert validate.problems(tmp_path / "new") == []


def test_big_drop_against_previous_build_fails(tmp_path):
    good(tmp_path / "old", schemes=100)
    good(tmp_path / "new", schemes=80)
    assert any("schemes" in p and "down from" in p for p in validate.problems(tmp_path / "new", tmp_path / "old"))


def test_small_drop_is_allowed(tmp_path):
    good(tmp_path / "old", schemes=100)
    good(tmp_path / "new", schemes=97)
    assert validate.problems(tmp_path / "new", tmp_path / "old") == []


def test_return_field_in_scheme_fails(tmp_path):
    good(tmp_path / "new")
    write(tmp_path / "new", "schemes", [{"url": "s", "scheme_name": "n", "isin": "i", "return_stats": []}])
    assert any("forbidden" in p for p in validate.problems(tmp_path / "new"))


def test_missing_file_fails(tmp_path):
    good(tmp_path / "new")
    (tmp_path / "new" / FILES["help"]).unlink()
    assert any("help: no records" in p for p in validate.problems(tmp_path / "new"))


def test_many_stale_records_fail(tmp_path):
    good(tmp_path / "new")
    write(tmp_path / "new", "help", [{"url": f"h{i}", "answer": "a", "last_error": "HTTP 500"} for i in range(20)])
    assert any("failed fetch" in p for p in validate.problems(tmp_path / "new"))
