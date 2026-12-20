import csv
from datetime import date

from app.weekly import reviews as R
from tests.weekly.conftest import PLANTED, TODAY


def row(text, rid="x1", day="2026-12-10", **extra):
    return {"reviewId": rid, "content": text, "score": "4", "at": day, "userName": "Some Name", **extra}


def test_names_and_avatars_are_never_kept():
    out = R.clean_rows([row("The app is fine to use", userImage="http://a/x.png")])
    assert [f for f in out[0].__dataclass_fields__] == ["review_id", "posted_on", "rating", "text", "app_version"]
    assert "Some Name" not in repr(out)


def test_pii_is_redacted_before_anything_else():
    out = R.clean_rows([row(f"call me on {PLANTED} about my KYC, PAN ABCDE1234F")])
    assert PLANTED not in out[0].text and "ABCDE1234F" not in out[0].text and "[PHONE]" in out[0].text


def test_empty_duplicate_and_undated_reviews_are_dropped():
    out = R.clean_rows([row("Great app for investing", "a"), row("great   APP for investing", "b"),
                        row("", "c"), row("  ", "d"), row("ok", "e"), row("Nice long review text", "f", day="bad"),
                        row("9876543210", "g")])
    assert [r.review_id for r in out] == ["a"]


def test_review_without_an_id_gets_a_stable_hash_id():
    a = R.clean_rows([row("Great app for investing", rid="")])
    b = R.clean_rows([row("Great app for investing", rid="")])
    assert a[0].review_id == b[0].review_id and a[0].review_id.startswith("r")


def test_window_keeps_recent_reviews_only():
    reviews = R.clean_rows([row("Recent review about the app", "a", "2026-12-10"),
                            row("Old review about the app", "b", "2026-10-01"),
                            row("Future dated review of app", "c", "2027-01-01")])
    assert [r.review_id for r in R.in_window(reviews, TODAY, 14)] == ["a"]


def test_fetch_writes_a_redacted_csv_and_nothing_raw(tmp_path):
    fetched = [{"review_id": "a", "posted_on": "2026-12-10", "rating": 1,
                "text": f"My number is {PLANTED}, KYC is stuck", "app_version": "9"}]
    path = tmp_path / "out" / "reviews.csv"
    assert R.fetch_to_csv(lambda: fetched, path, TODAY) == 1
    content = path.read_text(encoding="utf-8")
    assert PLANTED not in content and "[PHONE]" in content
    assert next(csv.reader(open(path)))[:] == R.CSV_FIELDS


def test_a_supplied_play_console_style_csv_is_read(csv_path):
    out = R.clean_rows(R.read_csv(csv_path))
    assert len(out) == 13 and out[0].app_version == "9.1" and out[0].rating == 1


def test_load_is_idempotent(db):
    db.execute("INSERT INTO weekly_runs (run_id, started_at, status) VALUES ('run1','t','running')")
    reviews = R.clean_rows([row("Great app for investing", "a")])
    R.load_reviews(db, "run1", reviews)
    R.load_reviews(db, "run1", reviews)
    assert db.execute("SELECT COUNT(*) FROM reviews").fetchone() == (1,)
    assert R.run_reviews(db, "run1")[0].review_id == "a"
