-- app.db: conversations, questions, drafts and claims (phase 3). Later phases add tables.
-- No column holds a name, phone, email, PAN or account number; question text is stored redacted.

CREATE TABLE IF NOT EXISTS conversations (
    conversation_id   TEXT PRIMARY KEY,
    token_hash        TEXT NOT NULL,
    created_at        TEXT NOT NULL,
    expires_at        TEXT NOT NULL,
    last_scheme_isin  TEXT
);

CREATE TABLE IF NOT EXISTS questions (
    question_id      TEXT PRIMARY KEY,
    conversation_id  TEXT,                 -- empty when added by staff
    redacted_text    TEXT NOT NULL,
    received_at      TEXT NOT NULL,
    intent           TEXT,
    fingerprint      TEXT,                 -- filled in phase 6
    status           TEXT NOT NULL,        -- new | drafted | flagged | refused | not_covered | answered | approved | rejected
    state_json       TEXT NOT NULL DEFAULT '{}'   -- the coordinator's shared record, saved after each step
);

CREATE TABLE IF NOT EXISTS drafts (
    draft_id      TEXT PRIMARY KEY,
    question_id   TEXT NOT NULL REFERENCES questions(question_id),
    version       INTEGER NOT NULL,
    kind          TEXT NOT NULL,           -- answer | refusal | privacy | not_covered | clarify | flagged
    text          TEXT NOT NULL,           -- the rendered reply; empty for flagged
    source_id     TEXT,
    last_updated  TEXT,                    -- fetched_on of the cited source
    flags         TEXT NOT NULL DEFAULT '[]',
    routing_note  TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL,
    UNIQUE (question_id, version)
);

CREATE TABLE IF NOT EXISTS claims (
    claim_id    TEXT PRIMARY KEY,
    owner_type  TEXT NOT NULL,             -- draft | pulse | explainer
    owner_id    TEXT NOT NULL,
    text        TEXT NOT NULL,
    source_id   TEXT,
    review_id   TEXT,
    evidence    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS claims_owner ON claims(owner_type, owner_id);
CREATE INDEX IF NOT EXISTS drafts_question ON drafts(question_id);

-- Weekly loop (phase 4). Review text is stored redacted; names and avatars are never loaded.
CREATE TABLE IF NOT EXISTS reviews (
    review_id      TEXT PRIMARY KEY,
    posted_on      TEXT NOT NULL,          -- ISO date
    rating         INTEGER,                -- the reviewer's star rating of the app
    redacted_text  TEXT NOT NULL,
    app_version    TEXT,
    run_id         TEXT                    -- the run that first loaded it
);

CREATE TABLE IF NOT EXISTS weekly_runs (
    run_id        TEXT PRIMARY KEY,
    started_at    TEXT NOT NULL,
    finished_at   TEXT,
    status        TEXT NOT NULL,           -- running | failed | completed
    failed_step   TEXT,
    window_start  TEXT,
    window_end    TEXT,
    note          TEXT NOT NULL DEFAULT '',
    state_json    TEXT NOT NULL DEFAULT '{}'    -- finished steps and their small outputs; a rerun resumes from here
);

CREATE TABLE IF NOT EXISTS run_reviews (   -- the reviews in one run's window
    run_id     TEXT NOT NULL REFERENCES weekly_runs(run_id),
    review_id  TEXT NOT NULL REFERENCES reviews(review_id),
    PRIMARY KEY (run_id, review_id)
);

CREATE TABLE IF NOT EXISTS themes (
    theme_id      TEXT PRIMARY KEY,
    run_id        TEXT NOT NULL REFERENCES weekly_runs(run_id),
    position      INTEGER NOT NULL,        -- index in the discovered list
    name          TEXT NOT NULL,
    description   TEXT NOT NULL,
    review_count  INTEGER NOT NULL DEFAULT 0,
    rank          INTEGER                  -- 1 to 3 for the top themes, else NULL
);

CREATE TABLE IF NOT EXISTS review_labels ( -- one theme per review per run; theme_id NULL means "no theme"
    run_id     TEXT NOT NULL REFERENCES weekly_runs(run_id),
    review_id  TEXT NOT NULL REFERENCES reviews(review_id),
    theme_id   TEXT REFERENCES themes(theme_id),
    PRIMARY KEY (run_id, review_id)
);

CREATE TABLE IF NOT EXISTS pulses (
    pulse_id    TEXT PRIMARY KEY,
    run_id      TEXT NOT NULL REFERENCES weekly_runs(run_id),
    text        TEXT NOT NULL,
    word_count  INTEGER NOT NULL,
    status      TEXT NOT NULL DEFAULT 'pending',   -- pending | approved | rejected
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS explainers (
    explainer_id  TEXT PRIMARY KEY,
    run_id        TEXT NOT NULL REFERENCES weekly_runs(run_id),
    topic         TEXT NOT NULL,
    topic_keys    TEXT NOT NULL,           -- JSON list, for example ["exit_load"]
    bullets       TEXT NOT NULL,           -- JSON list of {text, source_id}
    links         TEXT NOT NULL,           -- JSON list of the two official URLs
    source_hashes TEXT NOT NULL,           -- JSON {source_id: content_hash} when written, for retiring later
    status        TEXT NOT NULL DEFAULT 'pending',   -- pending | active | retired
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS actions (
    action_id     TEXT PRIMARY KEY,
    run_id        TEXT REFERENCES weekly_runs(run_id),
    type          TEXT NOT NULL,           -- doc_append_pulse | doc_append_explainer | gmail_draft
    target        TEXT NOT NULL,
    payload       TEXT NOT NULL,
    payload_hash  TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'pending',
    approved_by   TEXT,
    approved_hash TEXT,                    -- payload_hash at approval; the executor needs it to match
    approved_at   TEXT,
    result        TEXT,
    created_at    TEXT NOT NULL,
    UNIQUE (run_id, type)
);

-- Phase 7: each attempt to reload knowledge.db.
CREATE TABLE IF NOT EXISTS refresh_runs (
    run_id       TEXT PRIMARY KEY,
    started_at   TEXT NOT NULL,
    finished_at  TEXT,
    fetched      INTEGER,
    failed       INTEGER,
    status       TEXT NOT NULL,            -- running | reloaded | unchanged | rejected | failed
    note         TEXT NOT NULL DEFAULT ''
);

-- Phase 6: the bullets of approved explainers, embedded at approval time so replies can reuse them.
CREATE TABLE IF NOT EXISTS explainer_bullets (
    explainer_id  TEXT NOT NULL REFERENCES explainers(explainer_id),
    position      INTEGER NOT NULL,
    text          TEXT NOT NULL,
    source_id     TEXT NOT NULL,
    quotes        TEXT NOT NULL,           -- JSON list of quotes copied from that source
    embedding     BLOB NOT NULL,
    model_name    TEXT NOT NULL,
    PRIMARY KEY (explainer_id, position)
);
