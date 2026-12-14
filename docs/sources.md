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

Run `python scripts/scrape_sources.py`. Output goes to `data/processed/`, which is listed in `.gitignore`. Saved URLs are skipped on a rerun, so delete a file to refresh it.

| File | Contents |
|---|---|
| `schemes.jsonl` | Facts from Groww scheme pages (whitelisted fields only) |
| `help_articles.jsonl` | Question and answer from Groww help articles: mutual funds, payments, my account, onboarding |
| `documents.jsonl` | Text of the curated official pages and PDFs |
| `failed_*.csv` | Pages that could not be read, with the reason |

Pages that only draw their content in a browser (for example the CAMS statement page) yield little text. Check text length before citing a document.

## Decision: Groww page content

Decided 2026-12-07: collect from all four source lists, including Groww pages.

Known constraint: Groww's [robots.txt](https://groww.in/robots.txt) allows crawling these pages, but its [Terms of Use](https://groww.in/pages/terms-and-conditions-groww) say users shall not copy, reproduce or "enter into a database" any part of the platform without authorisation. Keep the scraped content private, and get permission before any public deployment that serves it.

## Collection rules

- Public or official sources only. No third-party blogs or aggregators.
- Do not ingest return figures, rankings or peer comparisons. The assistant must not use them.
