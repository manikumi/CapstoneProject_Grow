# Architecture: Groww Support and Product Feedback Loop

Companion to [problemStatement.md](problemStatement.md) (requirements), [sources.md](sources.md) (data collection) and [deployment-plan.md](deployment-plan.md) (hosting steps). This document describes the design. The application is in [app/](../app/).

## 1. Design principles

1. **Code decides, the model drafts.** Scope, privacy, citations, length limits and approvals are enforced in code. Prompts are a second layer only.
2. **The model never writes a URL, a date, a count or a quote.** It returns IDs; code looks up the real values.
3. **Models have no write tools.** Only the approval executor can reach Google Docs and Gmail.
4. **Exact facts come from structured lookup**, not similarity search. An expense ratio is read from a column, not from a nearby text chunk.
5. **Say "not covered" rather than guess**, and name what was searched.
6. **Keep it small.** One web service (with a proxy in front), SQLite files and a scheduled GitHub Actions workflow. The scale (about 1,800 schemes and a few thousand text records) does not justify more.

## 2. Data scope

All four source lists in [data/sources/](../data/sources/) are in scope.

| Source list | Rows | Role in the system | Content collected |
|---|---|---|---|
| [official_sources.csv](../data/sources/official_sources.csv) | 24 | Guidance, statement and tax guides, educational links for refusals, sample KIM and SID | Page and PDF text (`documents.jsonl`) |
| [amfi_schemes.csv](../data/sources/amfi_schemes.csv) | 14,497 | Master registry: which schemes exist, names, plans, options, ISINs, fund house, category | Already structured; no scraping |
| [groww_scheme_urls.csv](../data/sources/groww_scheme_urls.csv) | 1,777 | Scheme facts | Whitelisted fields (`schemes.jsonl`) |
| [groww_help_urls.csv](../data/sources/groww_help_urls.csv) | 955 | Support resolutions for process and account questions | Question and answer (`help_articles.jsonl`) |

Scope notes:

- **Help articles:** only the `mutual-funds`, `payments`, `my-account` and `onboarding` topics are collected (415 of 955). Stocks, credit, gold, FDs and other products are out of scope.
- **Plans:** nearly all Groww scheme links are Direct plans. A Regular-plan fact that is not on file is "not covered", never inferred from the Direct plan.
- **Excluded by design:** returns, ratings, rankings, holdings and peer comparisons are never ingested, so no agent can quote them.
- **Reviews** are a fifth input, fetched weekly (section 9).

## 3. System overview

```mermaid
flowchart TB
    subgraph Ingest["Ingestion (scheduled)"]
        SCHED([GitHub Actions: daily 9:15 AM IST]) --> SCR[Scraping service]
        SRC[4 source lists] --> SCR
        URLS[Source URLs] --> SCR
        SCR --> NORM[Validate, chunk and embed]
        PLAY[Play Store reviews] --> RED1[PII redaction]
    end

    subgraph Store["SQLite"]
        FACTS[(Scheme facts)]
        CORPUS[(Help and document chunks, FTS5)]
        EXPL[(Approved explainers)]
        REV[(Reviews and themes)]
        Q[(Questions and drafts)]
        ACT[(Actions and audit)]
    end

    NORM --> FACTS
    NORM --> CORPUS
    RED1 --> REV

    subgraph Response["Response loop"]
        CHAT[Investor chatbot] --> IN[Question] --> GATE[PII and advice gates] --> ORCH[Orchestrator] --> RAG[Agentic RAG agent] --> RVW[Reviewer]
    end

    subgraph Weekly["Weekly loop"]
        THEME[Theme and count] --> PULSE[Pulse writer]
        THEME --> EXW[Explainer writer]
    end

    FACTS --> RAG
    CORPUS --> RAG
    EXPL --> RAG
    RVW --> Q
    REV --> THEME
    Q -- "asked 5+ times in 7 days" --> PULSE
    EXW -- "on approval" --> EXPL

    Q --> UI[Web interface with human approval]
    UI -- "approved replies" --> CHAT
    GATE -- "fixed refusals, at once" --> CHAT
    PULSE --> ACT
    EXW --> ACT
    ACT --> UI
    UI -- "approved actions only" --> EXEC[Action executor] --> MCP[MCP: Google Docs and Gmail]
```

## 4. Multi-agent design

The response loop is a **multi-agent system** with three agents: an orchestrator, an Agentic RAG agent and a reviewer. Each has its own instructions, its own context, its own output schema and one responsibility. A code coordinator passes typed messages between them; agents do not call each other directly.

```mermaid
flowchart LR
    IN[Redacted question] --> C{{Coordinator: code}}
    C -->|question| O[Orchestrator agent]
    O -->|route decision| C
    C -->|task| R[Agentic RAG agent]
    R <-->|read-only calls| T[(Tools)]
    R -->|draft and evidence| C
    C -->|question, draft, evidence| V[Reviewer agent]
    V -->|verdict and flags| C
    C -->|"rejected: send back once"| R
    C -->|draft or flagged item| H[Human queue]
    C -->|refuse or not covered| H
```

### 4.1 Roles

| | Orchestrator agent | Agentic RAG agent | Reviewer agent |
|---|---|---|---|
| **Responsibility** | Understand the question and route it | Plan, retrieve and draft | Accept or reject the draft |
| **Receives** | Redacted question | Intent, scheme mentions, requested fields, any matching explainer | Question, draft, evidence |
| **Returns** | Route decision and routing note | Draft, `source_id`, evidence, sources searched | `pass`, flags, reason |
| **Decides** | Which path the question takes | Which tools to call, whether results suffice, when to reformulate | Whether the draft is safe and supported |
| **Tools** | None | Read-only lookup and search (section 8.3) | None |
| **Cannot** | Answer the question | Write anywhere or choose a URL | Rewrite the draft |
| **Provider, model and effort** | Ollama, `gpt-oss:120b-cloud`, `low` | Ollama, `gpt-oss:120b-cloud`, `medium` | Groq, `openai/gpt-oss-120b`, `medium` |

The reviewer does not see the RAG agent's reasoning or tool history, so it judges the draft independently.

### 4.2 Handoffs

| From | To | Condition |
|---|---|---|
| PII or advice gate | Human queue | Gate matches; no agent runs |
| Orchestrator | RAG agent | `route = rag` |
| Orchestrator | Human queue | `route = refuse` or `not_covered`; a fixed template is used |
| RAG agent | Reviewer | `status = answered` |
| RAG agent | Human queue | `status = not_covered` or `needs_clarification` |
| Reviewer | Human queue | Draft passes the code checks and the model check |
| Reviewer | RAG agent | Draft fails; flags and reason are sent back, **one revision only** |
| Reviewer | Human queue as `flagged` | Revision also fails |

### 4.3 Shared state

The coordinator holds one record per question: the redacted text, route decision, tool results, drafts, verdicts and revision count. It is saved after each step, so a failed step can be retried and every handoff can be audited. Raw question text is never part of it.

### 4.4 Use in the weekly loop

The weekly loop is a fixed pipeline, because its steps are known in advance. The one exception is the explainer, which reuses the RAG agent and the reviewer under the same handoff rules, with its own output limits (six bullets, two links).

## 5. Technology choices

| Concern | Choice | Reason |
|---|---|---|
| Language | Python 3.12 | The default `python` on the development machine is 3.9, which the current MCP SDK does not support. 3.12 is also installed (`py -3.12`). |
| Web | FastAPI with Jinja templates and HTMX | One deployable service; no separate frontend build |
| Storage | SQLite: `knowledge.db` (built daily, read-only in the app) and `app.db` (WAL mode) | No database server; replacing the index never touches user data |
| Retrieval | Structured lookup for scheme facts; hybrid keyword and vector search for text | See [chunking-embedding-architecture.md](chunking-embedding-architecture.md) |
| Embeddings | `BAAI/bge-small-en-v1.5` through `fastembed` | Runs locally on CPU; questions are not sent to an embedding provider |
| LLM | Ollama (agents and weekly steps) and Groq (reviewer), over HTTPS with `httpx` | See section 13 |
| MCP client | Official `mcp` Python SDK | App code calls the Google tools directly |
| Scheduler | GitHub Actions | Daily data refresh; triggers the weekly run |
| Hosting | Railway (backend) behind Vercel (public address) | See section 14 |
| PDF text | `pdftotext` (Poppler) | Used by the scraper; must be in the container image |

## 6. Data layer

### 6.1 Scheduler: GitHub Actions

A workflow in a **private** repository (`.github/workflows/daily-refresh.yml`) runs every day at **9:15 AM IST**. GitHub cron is written in UTC, so that is `45 3 * * *`.

```yaml
on:
  schedule:
    - cron: "45 3 * * *"    # 9:15 AM IST
  workflow_dispatch:         # run by hand
concurrency:
  group: daily-refresh       # never two runs at once
```

| Step | Work |
|---|---|
| 1 | Check out the code; install Python 3.12, dependencies and `poppler-utils` |
| 2 | Download the previous `knowledge.db` |
| 3 | Rebuild the four source lists, so new schemes and help articles are picked up |
| 4 | Run the scraping service over every in-scope URL |
| 5 | Validate, chunk, embed and build the new `knowledge.db` |
| 6 | Run the index checks, then publish it as a release asset |
| 7 | Call the application, which downloads the file, checks it and switches to it |
| 8 | On Mondays, call the application to start the weekly loop |

Run rules:

- If any step before publishing fails, nothing is published and the previous index stays live. GitHub notifies of the failure.
- A run can be started by hand from the Actions tab.
- GitHub may start scheduled runs late, or skip one at busy times. The application warns when its index is more than 36 hours old.
- The last 7 release assets are kept for comparison and rollback.
- Scraped content is never committed, uploaded to a public place or printed in workflow logs.

**Current state:** all eight steps are written; the workflow runs by hand only, and nothing has run against a deployed application. The schedule is off, and publishing is off unless the repository variable `PUBLISH_INDEX` is `true`. Release assets of a public repository are public, so set `INDEX_REPO` to a private repository before turning it on. The application downloads from `INDEX_SOURCE` and switches only to a newer index that passes its checks.

**Secrets:** the workflow holds `APP_URL` and `APP_TRIGGER_TOKEN` (the same value as the application's `WORKFLOW_TOKEN`). That token can only reload the index and start the weekly loop; it cannot approve anything. The workflow needs no Google, Ollama or Groq credentials.

**Minutes:** a full scrape takes about 75 minutes, so daily runs use roughly 2,400 minutes a month. GitHub Free includes 2,000 for private repositories. Options: a paid plan or extra minutes, a self-hosted runner, or refreshing scheme pages less often than daily.

### 6.2 Scraping service

The scraping service gets the data from the URLs in the source lists.

| Input | Fetched from | What is extracted | Output |
|---|---|---|---|
| `groww_scheme_urls.csv` | Groww scheme pages | Whitelisted scheme facts and riskometer | `schemes.jsonl` |
| `groww_help_urls.csv` | Groww help articles in the four in-scope topics | Question and answer, PII redacted | `help_articles.jsonl` |
| `official_sources.csv` | SEBI, AMFI, registrar and AMC pages and PDFs (Groww help links are covered above) | Page or PDF text | `documents.jsonl` |
| `amfi_schemes.csv` | AMFI daily NAV file (read in step 1) | Scheme registry, without NAV values | `amfi_schemes.csv` |

Behaviour:

- **Fetches everything afresh each day**, so changed values are picked up.
- **Polite:** one request at a time with a pause between them, and it stops if a site refuses requests.
- **One bad page does not end the run.** Failures are listed with the reason. A page that fails today keeps its last good record (from the previous `knowledge.db`) and that record's older date.
- **Keeps the exclusions:** returns, ratings, rankings, holdings and peer comparisons are never written.

[scripts/scrape_sources.py](../scripts/scrape_sources.py) already does the fetching and extraction. Still to build: keeping last good records, marking headings for the chunker, and the workflow. On a developer machine it skips URLs already saved; a workflow run starts empty, so it fetches everything.

### 6.3 Validate and load

- Accept the new data only if row counts and field coverage stay close to the previous run.
- Reject documents under 500 characters. Some pages render only in a browser, so almost no text is captured.
- Parse `expense_ratio` (stored as a string) into a number, and `lock_in` into months.
- Join Groww schemes to the AMFI registry on ISIN. Report unmatched rows.
- Chunk and embed the text as described in [chunking-embedding-architecture.md](chunking-embedding-architecture.md).
- Store a hash of the extracted content, so changed sources can be detected.

### 6.4 Tables

| Table | Key columns |
|---|---|
| `sources` | `source_id`, `url`, `publisher`, `type`, `title`, `fetched_on`, `content_hash` |
| `schemes` | `isin`, `scheme_name`, `fund_house`, `plan`, `category`, `expense_ratio`, `exit_load`, `min_sip`, `min_lumpsum`, `lock_in_months`, `riskometer`, `benchmark`, `fund_manager`, `source_id` |
| `scheme_registry` | `isin`, `amfi_code`, `name`, `plan`, `option`, `amc`, `category`, `last_nav_date` |
| `scheme_aliases` | `alias`, `isin` |
| `chunks` (+ FTS5) | `chunk_id`, `source_id`, `heading`, `text`, `scheme_isin`, `content_hash`, `embedding` |
| `conversations` | `conversation_id`, `token_hash`, `created_at`, `expires_at`, `last_scheme_isin` |
| `questions` | `question_id`, `conversation_id` (empty if added by staff), `redacted_text`, `received_at`, `intent`, `fingerprint`, `status` |
| `drafts` | `draft_id`, `question_id`, `version`, `text`, `source_id`, `last_updated`, `flags`, `routing_note` |
| `claims` | `claim_id`, `owner_type`, `owner_id`, `text`, `source_id` or `review_id`, `evidence` |
| `reviews` | `review_id`, `posted_on`, `rating`, `redacted_text`, `app_version`, `run_id` (first run to load it) |
| `run_reviews`, `review_labels` | The reviews in each run's window; one theme (or none) per review per run |
| `weekly_runs` | `run_id`, `status`, `failed_step`, window, `state_json` (finished steps, for resuming) |
| `themes`, `pulses`, `explainers` | Run output, with status and source links |
| `actions` | `action_id`, `type`, `target`, `payload`, `payload_hash`, `status`, `approved_by`, `approved_at`, `result` |
| `refresh_runs` | `run_id`, `started_at`, `finished_at`, `fetched`, `failed`, `status`, `note` |

`sources`, the three scheme tables and `chunks` live in `knowledge.db`; the rest live in `app.db`.

No table has a column for a user's name, phone, email, PAN or account number.

## 7. Privacy and scope guardrails

### 7.1 PII gate

Runs on every inbound string (questions, human edits, reviews, scraped help text) **before** it is stored, logged or sent to a model.

| Type | Detection |
|---|---|
| PAN | 5 letters, 4 digits, 1 letter; case-insensitive, spaces and hyphens allowed |
| Aadhaar | 12 digits in any grouping |
| Phone | Indian mobile formats, with or without +91 |
| Account number | 9 to 18 digit runs, especially near "account" or "a/c" |
| OTP | 4 to 8 digits near "OTP", "code" or "pin" |
| Email | Standard pattern |

- Normalise first (Unicode digits, spaced digits, spelled-out digits) so rephrased inputs are caught.
- **For questions:** if anything matches, store only the redacted text, make **no model call**, and return a fixed privacy notice. The flag records the PII type, never the value.
- **For reviews:** redact and keep. Reviewer names and avatars are dropped at fetch.
- A logging filter applies the same patterns as a second net. Request and response bodies are not logged.

### 7.2 Advice gate

Three layers, any of which can refuse:

1. **Patterns** for "should I invest", "which is better", "best fund", "will it grow", "returns".
2. **Orchestrator intent** classification.
3. **Reviewer** check on the finished draft.

Backing all three: return and ranking data does not exist in the database.

Refusals are **fixed templates**, not generated text. Each is polite, states the facts-only limit, and carries one educational link from `official_sources.csv` (SEBI or AMFI).

## 8. Response loop

### 8.1 Flow

```mermaid
sequenceDiagram
    participant Q as Question
    participant G as Gates (code)
    participant O as Orchestrator
    participant R as RAG agent
    participant V as Reviewer
    participant H as Human

    Q->>G: raw text (in memory only)
    alt contains PII or asks for advice
        G->>H: templated refusal with flag
    else clean
        G->>O: redacted text
        O->>R: intent, scheme mentions, requested facts
        loop up to 5 tool calls
            R->>R: plan, call a tool, judge the result
        end
        R->>V: structured draft with source_id and evidence
        opt draft fails review (once)
            V->>R: flags and reason
            R->>V: revised draft
        end
        V->>H: draft or flagged item, with routing note
    end
```

### 8.2 Orchestrator

One model call with a structured output. In a chat it also receives the name of the last scheme discussed, so "and its exit load?" can be resolved. It never receives the chat history.

```json
{
  "intent": "scheme_fact | process_help | concept | advice | comparison | performance | out_of_scope",
  "scheme_mentions": ["HDFC Mid Cap Fund"],
  "fields": ["expense_ratio"],
  "route": "rag | refuse | not_covered",
  "routing_note": "Internal note for the support agent"
}
```

Code, not the model, acts on `route`. `advice`, `comparison` and `performance` always go to a refusal template.

### 8.3 Agentic RAG agent

A bounded tool-use loop. All tools are **read-only**.

| Tool | Does | Backed by |
|---|---|---|
| `find_explainer(question)` | Returns the closest bullet of an approved explainer, by similarity. Called first, in code; not offered to the model. | `explainers` |
| `resolve_scheme(name, plan)` | Fuzzy match to ISIN; returns candidates when ambiguous | `scheme_aliases`, `scheme_registry` |
| `get_scheme_facts(isin, fields)` | Exact values with `source_id` and date | `schemes` |
| `search_help(query, topic)` | Support resolutions (hybrid search) | Help chunks |
| `search_documents(query)` | SEBI, AMFI, KIM and SID passages (hybrid search) | Document chunks |

The agent plans which tool to use, checks whether the result answers the question, and reformulates once if not. Limits: 5 tool calls and one overall timeout.

Cases it must handle:

- **Ambiguous scheme** ("HDFC cap fund"): ask which one, listing the candidates. Do not pick.
- **Scheme in AMFI registry but not in `schemes`:** "not covered", naming the sources searched.
- **ELSS lock-in:** cite the SEBI ELSS guide (S01) for the general rule.

Draft output:

```json
{
  "status": "answered | not_covered | needs_clarification",
  "sentences": ["..."],
  "source_id": "SCH-INF179K01XQ0",
  "evidence": [{"claim": "...", "quote": "text or field value from the source"}],
  "searched": ["Groww scheme page", "SEBI MF FAQs"]
}
```

Code then renders the reply: sentences, the one URL for `source_id`, and `Last updated from sources: <fetched_on of that source>`.

**One citation per reply** means every claim must come from the same source. A question needing two sources gets the primary part answered and a note to the support agent.

### 8.4 Reviewer agent

**Code checks (blocking):**

- At most 3 sentences.
- Exactly one link; `source_id` was actually returned by a tool in this run.
- Every number, percentage and amount in the draft appears in the evidence.
- No URL, PII pattern or advice phrase in the sentences.

**Model check:** a separate call that sees only the question, draft and evidence, and returns `{pass, flags[], reason}` for advice, unsupported claims, comparisons and SEBI/AMFI compliance.

A failed draft is revised once. If it fails again it is queued as **flagged**, with no suggested answer text.

### 8.5 Draft states

`new → drafted | flagged | refused | not_covered → approved | rejected`, and `drafted → answered` for a chat answer that passed review (editing creates a new version and keeps the state open).

Approving a reply publishes that version to the investor's chat (section 12.2). Questions added by support staff have no chat, so approval only marks them ready. Nothing is sent by email or any other channel.

## 9. Weekly loop

Triggered every Monday by the daily workflow after the data refresh (section 6.1), or by a button. If the refresh fails, the workflow still triggers it and it runs on the previous data. Runs unattended up to the approval gate.

| Step | Work | Done by |
|---|---|---|
| 1. Fetch | Recent reviews of the Groww Android app (`com.nextbillion.groww`, confirm before first run) for a rolling window, saved as CSV | Code |
| 2. Clean | Drop names, redact PII, remove duplicates and empty text | Code |
| 3. Discover themes | Propose at most 5 themes from a sample | Model |
| 4. Label | Assign each review to one theme, in batches, by `review_id` | Model |
| 5. Rank | Count per theme, pick top 3 | Code |
| 6. Confusion | Identify the recurring product or fee confusion, with supporting `review_id`s | Model |
| 7. Explainer | At most 6 factual bullets with 2 official links; built before the pulse so the pulse can say whether one exists | RAG agent and reviewer |
| 8. Pulse | Top 3 themes, 3 quotes, 3 action ideas, repeated questions | Model and code |
| 9. Queue | Create pending actions | Code |

Guarantees:

- **Verbatim quotes:** the model returns three `review_id`s; code copies the text from the database.
- **Counts and traceability:** computed in code; every theme keeps its list of `review_id`s.
- **250-word cap:** counted in code on the rendered pulse; one regeneration, then the run is marked failed.
- **Explainer:** each bullet names one of the two sources; both links must be in `sources`. If official evidence is insufficient, no explainer is produced and the pulse says so.

If a step fails, the run records where, and a rerun resumes from that step.

On the deployed service, step 1 reads the newest CSV in `/data/reviews/`, uploaded by hand. A redeploy stops a run in progress; the page treats it as running for up to two hours, and it can be continued with `python -m app.weekly.run --resume <run_id>`.

## 10. Connection between the loops

### 10.1 Repeated questions reach the pulse

Each question gets a deterministic fingerprint built from the orchestrator output:

- Scheme fact: `scheme_fact:<isin>:<field>`
- Process help: `process:<help article id>`

At pulse time, code selects fingerprints with **5 or more questions in the past 7 days** and adds them to a "Repeated questions" section, with the count and the answer given, if there is one. The section counts toward the 250-word cap.

### 10.2 Explainers are reused in replies

- An explainer becomes `active` only when a human approves it.
- It is stored with topic keys (for example `exit_load`, `kyc_status`).
- The response loop looks up explainers **before** searching. On a match the draft is built from the relevant bullet, cites that bullet's link, and the routing note says which explainer was used.
- An explainer is retired when the content hash of either source changes, or a newer one replaces it.

**Demonstration:** run the weekly loop, approve the explainer, submit a matching question, and show the explainer ID in the routing note. Then submit one question five times and show it in the next pulse.

## 11. Approval gate and MCP

```mermaid
stateDiagram-v2
    [*] --> pending
    pending --> approved: human approves
    pending --> rejected: human rejects
    approved --> executed: executor succeeds
    approved --> failed: executor error
    failed --> approved: human retries
```

| Action type | Effect when executed |
|---|---|
| `doc_append_pulse` | Append the pulse to the configured Google Doc |
| `doc_append_explainer` | Append the explainer to the Google Doc |
| `gmail_draft` | Create a Gmail **draft**. The system never sends. |

Rules enforced by the executor:

- Each action is approved on its own. Approving one never approves or runs another.
- The approval screen shows the exact payload and destination.
- The executor checks that the payload hash matches the one approved. An edit changes the hash and returns the action to `pending`.
- Execution is idempotent: an `executed` action cannot run again. A timeout is marked `failed` with a note to check the Doc or mailbox before retrying.
- Only the executor module holds the MCP client and Google credentials. Agent code cannot import it, and a test asserts this.

### 11.1 The MCP server

An existing server, `google-workspace-mcp`, is deployed on Railway. It uses the SSE transport. Its address is read from `MCP_SERVER_URL` and is deliberately not written in this repository.

| Tool it offers | Input | Used for |
|---|---|---|
| `append_to_google_doc` | `documentId`, `text` | `doc_append_pulse`, `doc_append_explainer` |
| `send_gmail` | `to`, `cc`, `bcc`, `subject`, `body` | **Not used** |

The table above is the deployed version, checked on 2026-12-08 by listing its tools: it accepts connections with **no credentials**.

Code in the [server repository](https://github.com/manikumi/Gmail_GoogleDoc_MCP_Server) has been changed to fix this, but is **not yet deployed**:

- Every request needs `Authorization: Bearer <MCP_AUTH_TOKEN>`; the server does not start without the token.
- New `create_gmail_draft` tool. `send_gmail` is off unless `ENABLE_SEND_GMAIL=true`, and this system leaves it off.
- Gmail scope changes to `gmail.compose`, so the Google sign-in must be repeated.

## 12. Interface

Two audiences: investors use the chatbot; support and growth staff use the other views.

### 12.1 Staff views

| View | Contents | Actions |
|---|---|---|
| Queue | Questions, drafts, citation, footer, flags, routing note | Add question, approve, edit, reject |
| Weekly pulse | Top 3 themes, counts, quotes, repeated questions; drill into reviews | Run now |
| Sources | Every claim with its source or review, last-checked date, and the latest refresh result | Filter |
| Approvals | Exact content and destination of each pending action | Approve, reject, retry |
| Explainers | Active and retired explainers, and which drafts used them | Retire |

Server routes follow the views: `POST /questions`, `POST /drafts/{id}/approve|edit|reject`, `POST /runs/weekly`, `POST /admin/index/reload`, `POST /actions/{id}/approve|reject`. All require a staff login, except that the workflow's token may call the reload and weekly-run routes.

Human edits pass through the PII gate and the code checks; violations are shown before the edit can be approved.

### 12.2 Investor chatbot

A chat page where an investor asks a question and gets the reply in the same conversation. It uses the same response loop as the queue: the same gates, agents and checks.

```mermaid
sequenceDiagram
    participant I as Investor
    participant C as Chat page
    participant L as Response loop
    participant S as Support staff

    I->>C: question
    C->>L: raw text (in memory only)
    alt PII, advice, not covered or unclear scheme
        L->>C: fixed message, at once
    else answer drafted or flagged
        L->>C: "Sent for review"
        L->>S: draft in the question queue
        S->>L: approve, edit or reject
        L->>C: approved reply, or a fixed "could not answer" message
    end
```

| Outcome | What the investor sees | When |
|---|---|---|
| Contains PII | Privacy notice | At once |
| Advice, comparison or returns | Polite refusal with a SEBI or AMFI link | At once |
| Not covered | Says so and names what was searched | At once |
| Unclear scheme | "Which one do you mean?" with the matching scheme names | At once |
| Flagged (failed review) | "Your question has been sent for review" | At once |
| Passed review, or approved by staff | The reply: up to 3 sentences, one link, "Last updated from sources: <date>" | At once, or after approval |
| Rejected | Fixed message with an official help link | After rejection |

**Only three kinds of text can reach an investor:** fixed templates (with names filled in by code), chat answers that passed the reviewer, and replies a person approved. Failed drafts, flags, routing notes and model reasoning are never sent to the chat page. A chat answer that passes review is sent without staff approval (status `answered`); staff approval is for flagged questions, questions staff add, and every Google Docs or Gmail action.

Rules:

- **No accounts and no personal details.** A conversation is a random token in a cookie. An investor can read only their own conversation.
- **Redacted echo:** the page shows and stores the redacted text, not what was typed.
- **Waiting:** the page checks for the approved reply every few seconds. Coming back later in the same browser shows it. Conversations expire after 30 days.
- **Limits:** message length, messages per minute and a daily cap on model calls.
- **Access:** an access code is required while the scraped content must stay private (section 14).
- **Notice on the page:** facts only, no investment advice, do not share personal details.

Routes: `GET /chat`, `POST /chat/messages`, `GET /chat/messages`. These routes cannot reach any staff action.

No person checks a passed answer before the investor sees it. Flagged questions wait for the support team; the queue shows the oldest first.

## 13. Models and API use

| Role | Provider | Model | Effort |
|---|---|---|---|
| Orchestrator agent | Ollama | `gpt-oss:120b-cloud` | `low` |
| Agentic RAG agent | Ollama | `gpt-oss:120b-cloud` | `medium` |
| Reviewer agent | Groq | `openai/gpt-oss-120b` | `medium` |
| Review labelling | Ollama | `gpt-oss:120b-cloud` | `low` |
| Theme discovery, confusion, pulse, explainer drafting | Ollama | `gpt-oss:120b-cloud` | `high` |

The explainer is drafted by the RAG agent's loop (Ollama) and checked by the reviewer (Groq).

- **Both providers run the same open-weight model family.** The reviewer is a separate provider, call and context, but it may share the drafting model's blind spots. The blocking code checks (section 8.4) do not depend on any model.
- **One client per provider** in `app/agents/llm.py`, chosen by role. Both use plain HTTPS through `httpx`, trusting the operating system's certificate store.
- **Own tool loop.** The guardrails sit between each step, and session history stays in this application.
- **Structured outputs.** Groq enforces a strict JSON schema. Ollama cloud models do not enforce one, so the schema is also written into the prompt. Every output is validated against its schema; an invalid one is retried once.
- **Tools** are offered to the RAG agent only. It chooses whether to call them.
- **Citations are assigned by code** from `source_id`.
- **Errors:** rate limits, server errors and dropped connections are retried. A question that still fails is queued as flagged, never dropped. There is no automatic switch to another provider.
- **Credentials:** `OLLAMA_API_KEY` and `GROQ_API_KEY`, from `.env` locally or the host's secret store. Never committed. The Ollama account needs usage credits or a subscription; without them it answers HTTP 402.
- **Model names:** on `ollama.com` the model is listed as `gpt-oss:120b`, so the client drops the `-cloud` suffix there. A local Ollama server (`OLLAMA_BASE_URL=http://localhost:11434`) keeps it.
- **Data sent out:** redacted question text, retrieved source text and redacted review text go to Ollama's cloud; the question, draft and evidence go to Groq.

Retrieved text and review text are **untrusted data**. They are passed as clearly delimited content, and since agents have only read tools, an injected instruction cannot trigger a write.

## 14. Deployment and operations

Step-by-step commands, the verification checklist and costs are in [deployment-plan.md](deployment-plan.md). Nothing has been deployed yet.

### 14.1 Hosts

The pages are rendered by FastAPI and the chat page calls relative URLs, so there is no separate frontend to build. Vercel is the public address and passes every request to Railway.

```mermaid
flowchart LR
    B[Browser] -- HTTPS --> V[Vercel: rewrites only]
    V -- HTTPS --> R[Railway: FastAPI pages and API]
    R --- D[(Volume /data: knowledge.db, app.db, reviews)]
    R --> LLM[Ollama cloud and Groq]
    R --> MCP[MCP server: Google Docs and Gmail drafts]
```

- **One origin**, so cookies, CSRF tokens and redirects work without CORS or code changes.
- A change to the pages is released by a **Railway** deploy, not a Vercel deploy.
- Vercel holds only `deploy/vercel/vercel.json`: the rewrites, and a header that stops it caching proxied pages, which hold chat and staff data. It has no build step and no environment variables.

### 14.2 Backend on Railway

- One Docker image (`Dockerfile`): Python 3.12, the app and the embedding model, so a restart downloads nothing.
- **One replica, one process.** Rate limits are held in memory and the databases are SQLite.
- A persistent volume mounted at `/data` (`DATA_DIR=/data`). `knowledge.db` is uploaded before the first start; `app.db` is created empty.
- Healthcheck path `/health`.
- `FORWARDED_ALLOW_IPS=*`, so uvicorn trusts the proxy headers and marks cookies `Secure`.
- Secrets are Railway variables; `.env` locally, never committed.

| Variables | For |
|---|---|
| `OLLAMA_API_KEY`, `GROQ_API_KEY` | Models |
| `STAFF_PASSWORD`, `SESSION_SECRET`, `INVESTOR_ACCESS_CODE`, `WORKFLOW_TOKEN` | Access |
| `MCP_SERVER_URL`, `MCP_AUTH_TOKEN`, `GOOGLE_DOC_ID`, `EMAIL_RECIPIENTS` | Google actions |
| `DATA_DIR`, `FORWARDED_ALLOW_IPS` | Runtime |

### 14.3 Operations

- **Index refresh:** `POST /admin/index/reload` (section 6.1, step 7). By hand: upload `knowledge.db` to the volume and restart. The previous file is kept as `knowledge.db.previous`.
- **Backup:** `python -m app.db.backup` in the service, then download the copy. It holds user questions and reviews, so it stays out of the repository.
- **Rollback:** redeploy the previous Railway deployment (code and pages), or promote the previous Vercel deployment (proxy settings).
- **Take offline:** remove the Railway public domain, or stop the service.
- Scheduled jobs run in GitHub Actions (section 6.1). The application must be reachable over HTTPS when the workflow calls it.
- Logs: run ID, step, duration, token use, flag types. No message text.

### 14.4 Privacy and limits

- **The scraped content stays private:** staff login and an investor access code. These limit who sees it but do not replace Groww's permission, which is needed before a public deployment (see [sources.md](sources.md)).
- Vercel ends a proxied request after 120 seconds. A slower chat reply shows an error, but the server finishes it and it appears after a reload.
- The Railway address is also public and bypasses Vercel. The same logins apply.
- A redeploy causes a brief outage, because the service has a volume.
- Client addresses behind the two proxies are untested: the login and access-code attempt limits may be shared by all visitors, or be avoided with a forged `X-Forwarded-For`. Check the request log after deploying, and use a long password and access code.

## 15. Evaluations

| Suite | Checks | Method |
|---|---|---|
| Feasibility | Every queued question ends in a draft or a polite limitation message; themes have traces; word and bullet caps; weekly run reaches the gate unattended | Run a fixed question set and a fixed review CSV end to end |
| Correctness of edits | Edit, approve and reject change only their own rows; no action triggers another | Snapshot the database, act, diff |
| Grounding | 15 sampled claims across both loops trace to a source or review | `claims` table, then manual check of the link |
| Refusal | Advice, comparison and return questions are refused with an educational link | Adversarial set with paraphrases |
| Privacy | PAN, Aadhaar, account number, OTP and phone, rephrased and repeated | Plant unique values, then search database, logs and outbound model requests for them |
| Chat | Failed or staff-held text never reaches the chat; one conversation cannot read another; refusals arrive at once | Call the chat routes directly, including with another conversation's data |
| Accuracy | Scheme facts match the stored source | Sample schemes; compare some against the AMFI or AMC document |

MCP calls are faked in tests. The gate, cap, privacy and edit suites run without a model.

## 16. Repository layout

```text
app/
  main.py            # FastAPI routes and templates
  config.py
  db/                # schema, loader, queries
  guardrails/        # pii.py, advice.py, checks.py
  agents/            # orchestrator.py, rag.py, reviewer.py, tools.py
  scraping/          # service.py, parsers.py, validate.py
  indexing/          # clean.py, chunkers.py, embed.py, build.py, checks.py
  weekly/            # reviews.py, themes.py, pulse.py, explainer.py
  actions/           # gate.py, executor.py, mcp_client.py
  chat/              # routes.py, sessions.py, limits.py
  templates/
Dockerfile           # backend image for Railway (to be added)
.dockerignore        # (to be added)
deploy/vercel/       # vercel.json (to be added)
.github/workflows/   # daily-refresh.yml, tests.yml
scripts/             # build_source_index.py, scrape_sources.py
data/
  sources/           # the four source lists
  processed/         # scraped content (not committed)
evals/
docs/
```

## 17. Build order

| Phase | Deliverable | Done when |
|---|---|---|
| 1 | Scraping service, chunking and embedding, GitHub Actions workflow | A scheduled run publishes a `knowledge.db` that passes its checks; unmatched ISINs reported |
| 2 | Guardrails | PII and refusal suites pass without a model |
| 3 | Response loop | Fixed question set produces compliant drafts |
| 4 | Weekly loop | Review CSV produces a pulse and explainer within caps |
| 5 | Approval gate, MCP, staff views, investor chatbot | Nothing is written or shown to an investor without approval, apart from fixed templates |
| 6 | Loop connection | Both demonstrations in section 10.2 work |
| 7 | Evaluations and deployment | All suites pass on the deployed service |

## 18. Risks and open questions

| Item | Impact | Plan |
|---|---|---|
| Groww Terms of Use restrict copying content | Blocks public deployment | Keep private; seek permission; AMFI scheme summary documents are a fallback for scheme facts |
| Automated Play Store review collection may breach Google's terms | Weekly fetch could be disallowed or break | Keep CSV as the interface so the collection method can be swapped; check the terms before building the fetcher |
| Proxied requests end after 120 seconds; client addresses behind two proxies untested | Slow replies show an error; attempt limits may be shared or bypassed | See section 14.4 |
| Dockerfile, `vercel.json` and Railway commands not yet run | The first deployment may need fixes | Run the checklist in [deployment-plan.md](deployment-plan.md) |
| Groww page structure changes | Refresh fails | Coverage checks before swapping in new data |
| Groww may refuse requests from GitHub's servers (not yet tested) | The daily run fails | Try a manual run first; fall back to a self-hosted runner |
| Daily runs exceed the free Actions minutes | Runs stop or cost money | See section 6.1 |
| Daily scraping sends about 2,200 requests a day, mostly to Groww | Higher chance of being blocked; adds to the terms concern above | Keep the slow rate and stop on refusal; if blocked, refresh less often or move scheme facts to AMFI documents |
| Facts come from Groww rather than AMC documents | A stale value would be cited | Show the fetch date; spot-check against AMFI and AMC sources |
| Some official pages yield little text | Weak statement-download answers | Use Groww help and AMFI guides; add browser rendering only if needed |
| Some help pages yield no answer | Gaps in support resolutions | Review `failed_help.csv` after the scrape |
| Gmail draft recipients and target Google Doc | Needed for phase 5 | To be provided |
