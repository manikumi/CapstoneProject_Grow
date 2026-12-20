# Chunking and Embedding Architecture

Companion to [architecture.md](architecture.md). It describes how scraped text becomes a searchable index. This is a design; the code is not built yet. Sizes and thresholds are starting values to be tuned by the tests in section 10.

## 1. Where it runs

Chunking and embedding are steps in the daily GitHub Actions workflow (see [architecture.md](architecture.md), section 6.1). The workflow produces one file, `knowledge.db`, which the application only reads.

```mermaid
flowchart LR
    subgraph Actions["GitHub Actions: daily"]
        PREV[(Previous knowledge.db)] --> DIFF
        SCR[Scraping service] --> VAL[Validate] --> CHUNK[Chunk] --> DIFF{Hash changed?}
        DIFF -- yes --> EMB[Embed]
        DIFF -- no --> REUSE[Reuse stored vector]
        EMB --> BUILD[Build knowledge.db]
        REUSE --> BUILD
        BUILD --> TEST[Index checks]
        TEST --> PUB[Publish release asset]
    end

    subgraph App["Application"]
        PUB -.download.-> KDB[(knowledge.db)]
        Q[Redacted question] --> QEMB[Embed query] --> RET[Hybrid retrieval]
        KDB --> RET
        RET --> RAG[Agentic RAG agent]
    end
```

## 2. What gets chunked

| Input | Current size | Chunked and embedded? |
|---|---|---|
| `help_articles.jsonl` | 352 articles, median 77 words, longest 459 | Yes |
| `documents.jsonl` | 19 pages and PDFs, about 59,000 words | Yes, except those under 500 characters |
| `schemes.jsonl` | About 1,777 schemes when complete | **No.** Expense ratio, exit load and other facts are read from table columns by ISIN. |
| `amfi_schemes.csv` | 14,497 rows | **No.** Used for exact and fuzzy name matching. |
| Approved explainers | A few | Yes, by the application at approval time (section 8) |

Scheme numbers are not embedded because similarity search can return a similar fund's value. A wrong number with a citation is worse than no answer.

Expected total: roughly 700 chunks today.

## 3. Cleaning before chunking

1. Normalise Unicode, collapse repeated spaces, keep line breaks.
2. Remove page furniture: repeated PDF headers and footers, page numbers, menu and cookie text.
3. Redact PII with the same patterns as the application.
4. Remove passages that state returns or performance. Factsheets, KIMs and SIDs contain them, and the assistant must never quote them.
5. Remove exact duplicate texts, keeping the first source.

**Change needed in the scraper:** it currently flattens HTML to plain lines and loses headings. It must mark headings (and keep PDF page breaks) so the chunker can split by section.

## 4. Chunking

Chunks follow the structure of the content. Token counts use the embedding model's own tokenizer.

| Content type | Split by | Notes |
|---|---|---|
| Help article | The whole article | Question and answer stay together. Split by paragraph only if over the limit (about 3 articles). |
| FAQ document (for example S02) | One question and its answer | A long answer is split by paragraph, repeating the question in each part. |
| Guide or web page | Heading section | Small neighbouring sections under one heading are merged. |
| KIM and SID | Named section (exit load, minimum amount, benchmark and so on) | Tables stay whole. A long table is split by rows, repeating the header row. |

| Setting | Value |
|---|---|
| Target size | 300 tokens |
| Maximum, including the context line | 450 tokens (the model reads at most 512) |
| Overlap | 50 tokens, only when one section has to be cut |
| Minimum | 40 tokens; smaller pieces join their neighbour |

Splitting order when a section is too long: paragraph, then sentence, then token count. A sentence is never cut unless it alone exceeds the limit.

**Context line:** each chunk is embedded with its title and section in front, so a short passage keeps its meaning.

```text
KIM - HDFC Large Cap Fund > Load structure
Exit load: ...
```

The stored `text` stays exactly as in the source, so quotes and evidence can be checked against it.

## 5. Chunk record

| Field | Purpose |
|---|---|
| `chunk_id` | Stable ID: `source_id`, section path and position |
| `source_id` | Gives the one citation URL and the "last updated" date |
| `doc_type` | `help`, `faq`, `guide`, `kim`, `sid` |
| `heading` | Section path, used in the context line |
| `text` | Original passage |
| `topic` | Help topic, or empty |
| `scheme_isin` | Set for scheme-specific documents, otherwise empty |
| `page` | PDF page, otherwise empty |
| `content_hash` | Hash of context line plus text |
| `token_count` | Size check |
| `embedding` | 384 numbers (float32) |
| `fetched_on` | Date of the source fetch |

**Scheme filter:** a chunk with a `scheme_isin` is searched only when the question is about that scheme. Without this, one fund's SID could answer a question about another.

## 6. Embedding

| Setting | Choice |
|---|---|
| Model | `BAAI/bge-small-en-v1.5` |
| Library | `fastembed` (runs on CPU, no GPU or PyTorch) |
| Size | 384 dimensions, 512-token input limit |
| Normalisation | Unit length, so a dot product gives cosine similarity |
| Batch size | 64 |
| Query prefix | `Represent this sentence for searching relevant passages: ` (queries only, not chunks) |

Why a local model:

- No embedding cost and no extra API key.
- Investor questions are not sent to a second company.
- The same model runs in the workflow and in the application.

Limit: it is English only. Hindi or mixed-language questions may retrieve poorly. All 352 help articles are in Latin script.

The alternative is a hosted embedding API such as Voyage AI. Consider it only if the tests in section 10 show weak retrieval.

### Only changed chunks are embedded

1. The workflow downloads the previous `knowledge.db`.
2. A chunk whose `content_hash` already exists reuses its vector.
3. New or changed chunks are embedded.
4. Chunks that no longer appear in their source are dropped.
5. If a page failed to fetch today, its old chunks and old date are kept.

`knowledge.db` records the model name, model version and chunker version. If any of them changes, everything is rebuilt. The application refuses an index built with a different model from the one it uses for queries.

## 7. Storage

`knowledge.db` is one SQLite file:

| Table | Contents |
|---|---|
| `meta` | Build time, model, versions, counts |
| `sources` | URL, publisher, title, fetch date, hash |
| `schemes`, `scheme_registry`, `scheme_aliases` | Structured facts |
| `chunks` | The fields in section 5 |
| `chunks_fts` | FTS5 keyword index over heading and text |

No separate vector database. With a few thousand chunks or fewer, the application loads all vectors into memory and compares them directly with NumPy.

It is kept apart from the application's own `app.db` (questions, drafts, reviews, approvals), so replacing the index never touches user data.

## 8. Explainers

An explainer is approved inside the application, between index builds. The application embeds each bullet when it is approved and stores it in `app.db`. Explainers are searched first, before `knowledge.db`. Retiring one removes it from search at once.

## 9. Retrieval

```mermaid
flowchart LR
    Q[Redacted question] --> X{Explainer match?}
    X -- yes --> A[Use explainer]
    X -- no --> F[Filter by topic and scheme]
    F --> K[Keyword: top 20]
    F --> V[Vector: top 20]
    K --> M[Merge by rank]
    V --> M
    M --> T{Strong enough?}
    T -- yes --> TOP[Top 5 chunks to the RAG agent]
    T -- no --> N[Not covered]
```

- **Hybrid search:** keyword search catches exact terms (ELSS, CAS, KIM); vector search catches rephrasing ("money not credited" and "redemption delayed").
- **Merge:** reciprocal rank fusion, `score = Σ 1 / (60 + rank)`.
- **Cut-off:** if the best similarity is below a threshold, return "not covered" and name what was searched. The threshold is set from the test set, not guessed.
- The agent cites one chunk's `source_id`; code adds the URL and date.

## 10. Checks

**In the workflow, before publishing** (any failure keeps the previous index):

- No chunk over 450 tokens; none empty.
- Every chunk has a source with a URL and a date, and a vector of 384 numbers.
- Chunk and source counts stay within 20% of the previous build.
- No PII pattern in any chunk.
- The fixed retrieval questions still pass.

**Retrieval test set:** about 50 questions, each with the source that should answer it, including rephrasings and questions that should be "not covered".

| Measure | Starting target |
|---|---|
| Correct source in the top 5 | 90% or more |
| Not-covered questions rejected | 90% or more |

Run it for keyword only, vector only and hybrid, and keep whichever does best.

## 11. Code layout

```text
app/
  indexing/
    clean.py       # section 3
    chunkers.py    # section 4, one per content type
    embed.py       # section 6, shared with query time
    build.py       # builds knowledge.db
    checks.py      # section 10
  agents/
    retrieval.py   # section 9
evals/
  retrieval_set.jsonl
```

The workflow runs `python -m app.indexing.build` after the scrape.

## 12. Results of the first build (2026-12-15)

Built from the 2026-12-14 scrape: 2,124 sources, 758 chunks (largest 439 tokens), 1,737 schemes with 15,603 aliases. A second build with unchanged input embedded 0 chunks and took 12 seconds (the first took about 3 minutes).

Retrieval set ([evals/retrieval_set.jsonl](../evals/retrieval_set.jsonl)): 59 answerable questions (paraphrases of help articles, official documents, two scheme-specific KIM and SID questions, and short exact-term queries) and 12 off-topic questions.

| Method | Correct source in top 5 |
|---|---|
| Vector only | 58 of 59 |
| Hybrid, keyword weight 0.25 | 56 of 59 |
| Hybrid, equal weights | 55 of 59 |
| Keyword only | fewer than hybrid |

Vector only did best, so `KEYWORD_WEIGHT` is 0 in `app/agents/retrieval.py`; the keyword index is still built.

Not-covered threshold: best cosine similarity of 0.71. It rejects all 12 off-topic questions and covers 56 of 59 answerable ones. The three that fall below are very short queries (for example "exit load"). The off-topic set is small and its highest score (0.706) is close to the threshold, so re-check the threshold when the question set grows.
