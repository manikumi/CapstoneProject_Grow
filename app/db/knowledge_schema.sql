-- knowledge.db: built by the daily workflow, read-only in the application.

CREATE TABLE meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE sources (
    source_id    TEXT PRIMARY KEY,   -- S01 (official), help:<path>, scheme:<isin>
    url          TEXT NOT NULL,
    publisher    TEXT NOT NULL,
    type         TEXT NOT NULL,      -- official | help | scheme_page
    title        TEXT NOT NULL,
    fetched_on   TEXT NOT NULL,      -- date of the last good fetch
    content_hash TEXT NOT NULL
);

CREATE TABLE scheme_registry (        -- AMFI list: one row per scheme, plan and option
    amfi_code      TEXT PRIMARY KEY,
    isin           TEXT,              -- growth / payout ISIN
    isin_reinvest  TEXT,
    name           TEXT NOT NULL,
    plan           TEXT,
    option         TEXT,
    amc            TEXT,
    category       TEXT,
    last_nav_date  TEXT               -- ISO date
);
CREATE INDEX registry_isin ON scheme_registry(isin);
CREATE INDEX registry_isin2 ON scheme_registry(isin_reinvest);

CREATE TABLE schemes (                -- facts from Groww scheme pages
    isin             TEXT PRIMARY KEY,
    scheme_name      TEXT NOT NULL,
    fund_name        TEXT,
    fund_house       TEXT,
    plan             TEXT,
    category         TEXT,
    sub_category     TEXT,
    expense_ratio    REAL,            -- percent; NULL when not published
    exit_load        TEXT,
    min_sip          REAL,
    min_lumpsum      REAL,
    min_additional   REAL,
    lock_in_months   INTEGER,         -- NULL when not stated
    riskometer       TEXT,
    benchmark        TEXT,
    fund_manager     TEXT,
    launch_date      TEXT,
    aum_crore        REAL,
    stamp_duty       TEXT,
    registrar        TEXT,
    sid_url          TEXT,
    closed           INTEGER,
    available        INTEGER,
    amfi_code        TEXT,            -- NULL when the ISIN is not in the registry
    source_id        TEXT NOT NULL REFERENCES sources(source_id)
);

CREATE TABLE scheme_aliases (         -- normalised names that point to an ISIN
    alias TEXT NOT NULL,
    isin  TEXT NOT NULL,
    PRIMARY KEY (alias, isin)
);
CREATE INDEX aliases_isin ON scheme_aliases(isin);

CREATE TABLE chunks (
    chunk_id      TEXT PRIMARY KEY,
    source_id     TEXT NOT NULL REFERENCES sources(source_id),
    doc_type      TEXT NOT NULL,      -- help | faq | guide | kim | sid
    heading       TEXT NOT NULL,
    text          TEXT NOT NULL,      -- exactly as in the source
    topic         TEXT NOT NULL DEFAULT '',
    scheme_isin   TEXT NOT NULL DEFAULT '',
    page          INTEGER,
    content_hash  TEXT NOT NULL,      -- of context line + text
    token_count   INTEGER NOT NULL,
    embedding     BLOB NOT NULL,      -- 384 float32, unit length
    fetched_on    TEXT NOT NULL
);
CREATE INDEX chunks_source ON chunks(source_id);
CREATE INDEX chunks_hash ON chunks(content_hash);

CREATE VIRTUAL TABLE chunks_fts USING fts5(
    heading, text, content='chunks', content_rowid='rowid'
);
