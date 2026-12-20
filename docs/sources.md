# Data Sources

Collected and checked on 2026-12-07. Rebuild with `python scripts/build_source_index.py`.

## Stored files

| File | Contents | Rows |
|---|---|---|
| [official_sources.csv](../data/sources/official_sources.csv) | Curated official pages: SEBI, AMFI, registrars, Groww help, AMC documents | 24 |
| [amfi_schemes.csv](../data/sources/amfi_schemes.csv) | Every scheme, plan and option in AMFI's daily NAV file, without NAV values | 14,497 |
| [groww_scheme_urls.csv](../data/sources/groww_scheme_urls.csv) | Links to Groww mutual fund scheme pages, from Groww's public sitemap | 1,777 |
| [groww_help_urls.csv](../data/sources/groww_help_urls.csv) | Links to Groww help articles, from Groww's public sitemap | 955 |

Notes:

- These files hold **links and a scheme list**. Scraped contents are described under "Scraped content".
- `amfi_schemes.csv` includes matured and inactive schemes. About 8,900 rows had a NAV in the 30 days to 2026-12-07, covering about 2,200 scheme names across 55 fund houses. Filter on `last_nav_date`.
- An HTTP 200 in `official_sources.csv` means the link responded. It does not confirm what the page says.
- Of the 955 help articles, 186 are tagged mutual funds, 142 payments, 80 my account and 7 onboarding. The rest cover other products.

## Where scheme facts can come from

| Source | Covers | Status |
|---|---|---|
| AMFI Scheme Summary Document, e.g. [SSD_353.pdf](https://portal.amfiindia.com/spages/SSD_353.pdf) | Expense ratio, exit load, minimum SIP and investment amounts, riskometer, benchmark, category, fund manager | One sample opened and confirmed. An index of all documents is not yet found. |
| [AMFI total expense ratio page](https://www.amfiindia.com/ter-of-mf-schemes) | Current expense ratios | Link responds; download format not yet examined. |
| AMC factsheet, KIM and SID pages | Authoritative scheme documents | Only HDFC and SBI links collected so far, of 55 fund houses. |
| Groww scheme pages | Same facts, plus Groww-specific details | Collected, see below. |

## Scraped content

Run `python scripts/scrape_sources.py [documents help schemes] [--limit N] [--refetch]` (code in `app/scraping/`). Output goes to `data/processed/`, which is listed in `.gitignore`. Saved URLs are skipped on a rerun; `--refetch` fetches everything again. A page that fails keeps its last good record, its date and a `last_error` note. Check a build with `python -m app.scraping.validate [new_dir] [previous_dir]`. PDF text needs `pdftotext` (poppler).

| File | Contents |
|---|---|
| `schemes.jsonl` | Facts from Groww scheme pages (whitelisted fields only) |
| `help_articles.jsonl` | Question and answer from Groww help articles: mutual funds, payments, my account, onboarding. Lists are marked `- `. |
| `documents.jsonl` | Text of the curated official pages and PDFs. HTML headings are marked `#`; PDF pages are marked `[[page N]]`. |
| `failed_*.csv` | Pages that could not be read in the latest run, with the reason |

Result of the run on 2026-12-14:

| Kind | Saved | Not saved | Why |
|---|---|---|---|
| Schemes | 1,737 of 1,777 | 40 | HTTP 404: the URLs in the sitemap are fund-house pages (for example `ppfas-mutual-funds_1`), not scheme pages |
| Help articles | 370 of 415 | 45 | Groww serves an empty help shell: no answer in the page for any User-Agent. Answers for these are not available from the page source. |
| Documents | 19 of 19 | 0 | Two HDFC pages (S21, S22) returned 403 on this run, so they keep their 2026-12-07 text |

The earlier 63 failed help pages were 45 empty shells and 18 parser misses (answers held only in `answerText`, or an HTML answer that was blank); the 18 are now read.

Pages that only draw their content in a browser (for example the CAMS statement page, S13, 69 characters) yield little text. Check text length before citing a document.

## Decision: Groww page content

Decided 2026-12-07: collect from all four source lists, including Groww pages.

Known constraint: Groww's [robots.txt](https://groww.in/robots.txt) allows crawling these pages, but its [Terms of Use](https://groww.in/pages/terms-and-conditions-groww) say users shall not copy, reproduce or "enter into a database" any part of the platform without authorisation. Keep the scraped content private, and get permission before any public deployment that serves it.

## Collection rules

- Public or official sources only. No third-party blogs or aggregators.
- Do not ingest return figures, rankings or peer comparisons. The assistant must not use them.

## Reviews: Google Play

Checked 2026-12-15.

- **App ID:** `com.nextbillion.groww` is listed for the Groww Android app by several third-party app directories. Confirm it once against the Play Store page before the first real run.
- **Terms:** a search of the [Google Play Terms of Service](https://play.google.com/about/play-terms.html) did not settle whether automated collection of reviews is allowed. They say developers must not collect personal data of Play users, including account names. The official reviews API is for the app's own developer account, which this project does not have.
- **Method chosen:** the default is a **supplied CSV** (a Play Console export or a hand-made export). `app/weekly/reviews.py` also has an opt-in fetch (`python -m app.weekly.run --fetch`) that needs the `google-play-scraper` package, which is not in `requirements.txt`. Turn it on only once the terms question is settled.
- **Data kept:** review ID, date, star rating, app version and text. Reviewer names and avatars are never read, text is redacted before it is written or stored, and CSVs live in `data/reviews/` (not tracked by Git).
