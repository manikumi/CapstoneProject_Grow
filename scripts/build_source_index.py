"""Build the source index in data/sources/.

Collects links only from Groww (public sitemaps), the scheme list from AMFI's
daily NAV file, and a live status check of the curated official URLs.
It does not copy Groww page content.
"""
import csv
import datetime as dt
import re
import urllib.error
import urllib.request
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "data" / "sources"
UA = "Mozilla/5.0 (compatible; mf-faq-source-index/1.0)"
TODAY = dt.date.today().isoformat()


def get(url, limit=None):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=60) as res:
        return res.status, res.read(limit) if limit else res.read()


def sitemap(name):
    _, body = get(f"https://groww.in/{name}")
    return re.findall(r"<loc>\s*(.*?)\s*</loc>", body.decode("utf-8"))


def write(name, header, rows):
    with open(OUT / name, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(header)
        writer.writerows(rows)
    print(f"{name}: {len(rows)} rows")


def groww_scheme_links():
    # Scheme pages end in a plan/option suffix or name a fund; "best-..." and
    # other listing pages are rankings, which are out of scope (facts only).
    rows = []
    for url in sitemap("mf-sitemap.xml"):
        match = re.fullmatch(r"https://groww\.in/mutual-funds/([^/]+)", url)
        if not match:
            continue
        slug = match.group(1)
        if slug in ("amc", "category") or re.match(r"(best|top)-", slug) or slug.endswith("-mutual-funds"):
            continue
        rows.append([slug, url, TODAY])
    write("groww_scheme_urls.csv", ["slug", "url", "collected_on"], rows)


def groww_help_links():
    rows = []
    for url in sitemap("support-sitemap.xml"):
        parts = url.split("/help/")
        if len(parts) == 2:
            rows.append([parts[1].split("/")[0], url, TODAY])
    write("groww_help_urls.csv", ["topic", "url", "collected_on"], rows)


def amfi_schemes():
    _, body = get("https://portal.amfiindia.com/spages/NAVAll.txt")
    category = amc = ""
    rows = []
    for line in body.decode("utf-8", errors="replace").splitlines()[1:]:
        line = line.strip()
        if not line:
            continue
        cells = line.split(";")
        if len(cells) >= 8:
            code, isin, reinvest, name, plan, option, _nav, date = cells[:8]
            rows.append([code, isin, reinvest, name, plan, option, amc, category, date])
        elif "Schemes" in line and "(" in line:
            category = line
        else:
            amc = line
    write(
        "amfi_schemes.csv",
        ["scheme_code", "isin_growth", "isin_reinvest", "scheme_name", "plan",
         "option", "amc", "category", "last_nav_date"],
        rows,
    )


def check_official():
    path = OUT / "official_sources.csv"
    with open(path, newline="", encoding="utf-8") as fh:
        sources = list(csv.DictReader(fh))
    for src in sources:
        try:
            status, _ = get(src["url"], limit=2048)
            src["http_status"] = str(status)
        except urllib.error.HTTPError as err:
            src["http_status"] = str(err.code)
        except Exception as err:  # network errors are recorded, not fatal
            src["http_status"] = type(err).__name__
        src["checked_on"] = TODAY
        print(src["id"], src["http_status"], src["url"])
    fields = ["id", "category", "publisher", "title", "url", "http_status", "checked_on"]
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(sources)


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    groww_scheme_links()
    groww_help_links()
    amfi_schemes()
    check_official()
