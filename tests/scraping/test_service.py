import csv
import json
import urllib.error

import pytest

from app.scraping import service
from app.scraping.parsers import SCHEME_FIELDS


def scheme_body(name):
    data = {k: None for k in SCHEME_FIELDS}
    data.update(scheme_name=name, isin="INF" + name[:3].upper())
    nxt = {"props": {"pageProps": {"mfServerSideData": data}}}
    return (f'<script id="__NEXT_DATA__">{json.dumps(nxt)}</script>'.encode(), "text/html")


@pytest.fixture
def sources(tmp_path):
    src = tmp_path / "sources"
    src.mkdir()
    with open(src / "groww_scheme_urls.csv", "w", newline="") as fh:
        w = csv.writer(fh); w.writerow(["url"])
        for n in ("aaa", "bbb", "ccc"):
            w.writerow([f"https://x/{n}"])
    return src


def make_fetcher(bodies):
    def fetcher(url):
        value = bodies[url]
        if isinstance(value, Exception):
            raise value
        return value
    return fetcher


def run(sources, tmp_path, bodies, **kw):
    return service.run("schemes", out=tmp_path / "out", sources=sources, delay=0,
                       fetcher=make_fetcher(bodies), **kw)


def read(tmp_path):
    return service.load_records(tmp_path / "out" / "schemes.jsonl")


def test_saved_urls_are_skipped_on_rerun(sources, tmp_path):
    bodies = {f"https://x/{n}": scheme_body(n) for n in ("aaa", "bbb", "ccc")}
    run(sources, tmp_path, bodies, limit=2)
    assert len(read(tmp_path)) == 2
    calls = []
    inner = make_fetcher(bodies)
    service.run("schemes", out=tmp_path / "out", sources=sources, delay=0,
                fetcher=lambda u: (calls.append(u), inner(u))[1])
    assert calls == ["https://x/ccc"] and len(read(tmp_path)) == 3


def test_failed_refetch_keeps_last_good_record_and_date(sources, tmp_path):
    bodies = {f"https://x/{n}": scheme_body(n) for n in ("aaa", "bbb", "ccc")}
    run(sources, tmp_path, bodies)
    before = read(tmp_path)["https://x/aaa"]
    bodies["https://x/aaa"] = urllib.error.HTTPError("https://x/aaa", 500, "err", {}, None)
    failures = run(sources, tmp_path, bodies, refetch=True)
    after = read(tmp_path)["https://x/aaa"]
    assert failures == [("https://x/aaa", "HTTP 500")]
    assert after["scheme_name"] == before["scheme_name"]
    assert after["fetched_on"] == before["fetched_on"]
    assert after["last_error"] == "HTTP 500"


def test_new_page_that_fails_leaves_no_record(sources, tmp_path):
    bodies = {"https://x/aaa": (b"<html></html>", "text/html"),
              "https://x/bbb": scheme_body("bbb"), "https://x/ccc": scheme_body("ccc")}
    failures = run(sources, tmp_path, bodies)
    assert len(failures) == 1 and "https://x/aaa" not in read(tmp_path)


def test_stops_after_repeated_refusals_and_keeps_saved_work(sources, tmp_path, monkeypatch):
    monkeypatch.setattr(service, "MAX_REFUSALS", 2)
    deny = urllib.error.HTTPError("u", 403, "no", {}, None)
    bodies = {"https://x/aaa": scheme_body("aaa"), "https://x/bbb": deny, "https://x/ccc": deny}
    with pytest.raises(service.Refused):
        run(sources, tmp_path, bodies)
    assert list(read(tmp_path)) == ["https://x/aaa"]
