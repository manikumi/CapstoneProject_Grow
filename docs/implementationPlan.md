# Implementation Plan: Groww Support and Product Feedback Loop

Build plan for the system defined in [problemStatement.md](problemStatement.md) (what), [architecture.md](architecture.md) (how) and [chunking-embedding-architecture.md](chunking-embedding-architecture.md) (indexing). Deployment commands are in [deployment-plan.md](deployment-plan.md). Where this plan and those documents differ, see [section 12](#12-gaps-this-plan-fills).

## 1. Where things stand

| Item | State |
|---|---|
| Source lists (4 CSVs) | Done |
| `scripts/build_source_index.py`, `scripts/scrape_sources.py` | Done; the scraper needs changes (phase 1) |
| Official documents | 19 fetched |
| Help articles | 352 of 415 fetched; 63 failed and not yet investigated |
| Scheme pages | 1,138 of 1,777 fetched; the run stopped before finishing |
| Application, indexing, workflow, tests | Written; the unit tests pass with fake models |
| Model providers | Ollama (orchestrator, RAG agent, weekly steps) and Groq (reviewer) both answer live |
| GitHub repository | [manikumi/CapstoneProject_Grow](https://github.com/manikumi/CapstoneProject_Grow): empty and **public** (stays public); this folder is not yet linked to it |
| MCP server for Gmail and Google Docs | Deployed version has no authentication or draft tool; both are written and tested locally, not yet deployed |
| Deployment (Railway backend, Vercel public address) | Deployment files, index reload route, workflow steps 7 and 8, backup command and README written; image not built, nothing deployed, so 7.11 is not done |

## 2. Needed from the project owner

| Input | Needed by | If missing |
|---|---|---|
| `OLLAMA_API_KEY` (with usage credits or a subscription) and `GROQ_API_KEY` | Phase 3 | No real answers or weekly pulse; tests still run |
| Choice for Actions minutes: paid, self-hosted runner, or less frequent scheme refresh | Phase 1 | Enable only manual runs |
| Deploy the updated MCP server: set `MCP_AUTH_TOKEN`, sign in to Google again, push | Now | Pause the service in Railway |
| Target Google Doc ID and email recipients | Phase 5 | Build against a fake MCP server |
| Railway account (Hobby or higher) and Vercel account | Phase 7 | Demonstrate locally only |
| Decision on Groww's permission to publish its content | Phase 7, before deploying | Demonstrate locally only |
| Staff password, session secret, workflow token and investor access code for the deployed service | Phase 7 | Do not deploy |
| Investor access code for the chatbot | Phase 5 | Use a temporary code |

## 3. Phase overview

```mermaid
flowchart LR
    P0[0 Setup] --> P1[1 Data and index]
    P0 --> P2[2 Guardrails]
    P1 --> P3[3 Response loop]
    P2 --> P3
    P3 --> P4[4 Weekly loop]
    P4 --> P5[5 Approval, MCP, interface, chatbot]
    P5 --> P6[6 Loop connection]
    P6 --> P7[7 Evaluate and deploy]
```

Phases 1 and 2 can run in parallel. A phase is finished only when its exit checks pass.

## 4. Working rules

- **Tests come with the code** in the same phase, using `pytest`.
- **No model call in unit tests.** Model clients and MCP are passed in, so tests use fakes. Real-model tests are marked and run on purpose.
- **Never commit** `data/processed/`, `*.db`, `.env` or review CSVs.
- **Synthetic PII only** in tests.
- **Every model output is validated** against its schema before use.

## 5. Phases

### Phase 0: Setup

| ID | Task | Files |
|---|---|---|
| 0.1 | `git init`, extend `.gitignore` (`*.db`, `.venv/`, `data/reviews/`), keep the GitHub repository **public**, then push (only code, docs and source lists; no scraped content, index files or secrets) | `.gitignore` |
| 0.2 | Create a Python 3.12 environment: `py -3.12 -m venv .venv` | |
| 0.3 | Pin dependencies: `fastapi`, `uvicorn`, `jinja2`, `pydantic`, `mcp`, `fastembed`, `numpy`, `rapidfuzz`, `pytest`, `httpx` | `requirements.txt` |
| 0.4 | Create the folder layout from architecture section 16 | `app/`, `evals/`, `tests/` |
| 0.5 | Settings from environment variables; sample file | `app/config.py`, `.env.example` |
| 0.6 | Run tests on every push | `.github/workflows/tests.yml` |

**Exit:** a fresh clone installs and `pytest` runs; no scraped content is tracked by Git.

### Phase 1: Data, index and scheduler

**1A. Finish and fix collection**

| ID | Task | Files |
|---|---|---|
| 1.1 | Finish the remaining scheme pages | `scripts/scrape_sources.py` |
| 1.2 | Investigate the 63 failed help pages; fix the parser or record why they have no answer | `app/scraping/parsers.py` |
| 1.3 | Move the scraper into a package, keeping the field whitelist, delay and stop-on-refusal | `app/scraping/service.py`, `parsers.py` |
| 1.4 | Mark headings and keep PDF page breaks | `app/scraping/parsers.py` |
| 1.5 | Keep the last good record and date when a page fails | `app/scraping/service.py` |
| 1.6 | Coverage checks against the previous build | `app/scraping/validate.py` |

**1B. Build `knowledge.db`**

| ID | Task | Files |
|---|---|---|
| 1.7 | Schema for sources, schemes, registry, aliases, chunks and FTS5 | `app/db/knowledge_schema.sql` |
| 1.8 | Load schemes: parse expense ratio and lock-in, join on ISIN, report unmatched | `app/db/loader.py` |
| 1.9 | Generate scheme aliases (short names, fund house variants) | `app/db/aliases.py` |
| 1.10 | Cleaning: page furniture, PII, performance passages, duplicates | `app/indexing/clean.py` |
| 1.11 | Chunkers for help, FAQ, guide, KIM and SID | `app/indexing/chunkers.py` |
| 1.12 | Embedding with hash-based reuse | `app/indexing/embed.py` |
| 1.13 | Build command and index checks | `app/indexing/build.py`, `checks.py` |
| 1.14 | Hybrid retrieval with scheme filter and rank fusion | `app/agents/retrieval.py` |
| 1.15 | Write about 50 retrieval questions; set the "not covered" threshold from results | `evals/retrieval_set.jsonl` |

**1C. Scheduler**

| ID | Task | Files |
|---|---|---|
| 1.16 | Workflow steps 1 to 6 (download the previous build, rebuild source lists, scrape, build, check, publish), keeping the last 7 release assets; job timeout 180 minutes | `.github/workflows/daily-refresh.yml` |
| 1.17 | One manual run; confirm Groww accepts requests from the runner | |
| 1.18 | Turn on the 9:15 AM IST schedule once the minutes choice is made | |

The calls to the application (workflow steps 7 and 8) are added in phase 7.

**Tests:** parser tests on saved sample pages; no return or rating field in any output; chunks within 450 tokens; unchanged input embeds nothing on a second build; a broken scrape publishes nothing.

**Exit:** a workflow run publishes a `knowledge.db` that passes its checks; the correct source is in the top 5 for at least 90% of the retrieval set.

### Phase 2: Guardrails

| ID | Task | Files |
|---|---|---|
| 2.1 | Input normalising: Unicode digits, spaced and spelled-out digits | `app/guardrails/normalise.py` |
| 2.2 | Detect and redact PAN, Aadhaar, phone, account number, OTP and email | `app/guardrails/pii.py` |
| 2.3 | Logging filter; never log request or response bodies | `app/guardrails/logging.py` |
| 2.4 | Advice, comparison and performance patterns | `app/guardrails/advice.py` |
| 2.5 | Fixed refusal, privacy and not-covered templates, each refusal with a SEBI or AMFI link | `app/guardrails/templates.py` |
| 2.6 | Output checks: sentence, word and bullet caps; one link; numbers in evidence; evidence quote present in the cited source | `app/guardrails/checks.py` |

**Tests**

- At least 10 rephrasings of each PII type; all detected.
- Ordinary numbers are left alone ("SIP of 5000", "ELSS lock-in of 3 years", a date).
- Advice paraphrases are caught.
- Look-alikes are **not** refused ("How do I download a statement for my tax returns?").

**Exit:** the privacy and refusal suites pass with no model.

### Phase 3: Response loop

| ID | Task | Files |
|---|---|---|
| 3.1 | `app.db` tables for conversations, questions, drafts and claims | `app/db/app_schema.sql` |
| 3.2 | Ollama and Groq clients chosen by role: effort per role, structured outputs, `stop_reason` handling, retries (architecture section 13) | `app/agents/llm.py` |
| 3.3 | Read-only tools: `resolve_scheme`, `get_scheme_facts`, `search_help`, `search_documents`, `find_explainer` (returns nothing until phase 6) | `app/agents/tools.py` |
| 3.4 | Orchestrator (on Ollama) with intent, mentions, fields, route and routing note; takes the last scheme discussed for follow-up questions | `app/agents/orchestrator.py` |
| 3.5 | RAG agent (on Ollama): tool loop, 5-call limit, timeout, structured draft; asks which scheme when ambiguous; cites the SEBI ELSS guide for the general lock-in rule | `app/agents/rag.py` |
| 3.6 | Reviewer: code checks, then a separate model check on Groq | `app/agents/reviewer.py` |
| 3.7 | Coordinator: gates, handoffs, one revision, saved state, draft states | `app/agents/coordinator.py` |
| 3.8 | Render reply: sentences, one URL from `source_id`, "Last updated from sources: <date>" | `app/agents/render.py` |
| 3.9 | Command-line entry to ask one question | `app/cli.py` |
| 3.10 | About 60 questions: each fact type, process help, ambiguous scheme, unknown scheme, advice, PII, off-topic | `evals/questions.jsonl` |

Build in this order: tools, then the RAG agent for scheme facts only, then reviewer, then orchestrator and coordinator, then help and document questions.

**Tests (fake model):** a PII question makes no model call; an unknown `source_id` is rejected; a second failure becomes `flagged`; agents cannot import `app.actions`.

**Exit:** every question in the set ends as a compliant draft, a refusal, a clarification or "not covered" naming what was searched; scheme facts match the database in every answered case.

### Phase 4: Weekly loop

| ID | Task | Files |
|---|---|---|
| 4.1 | Check Google Play terms; choose the collection method; confirm the app ID | `docs/sources.md` |
| 4.2 | Fetch reviews for a rolling window to CSV; also accept a supplied CSV | `app/weekly/reviews.py` |
| 4.3 | Drop names, redact PII, remove duplicates, load | `app/weekly/reviews.py` |
| 4.4 | Discover at most 5 themes; label reviews in batches; count and rank in code | `app/weekly/themes.py` |
| 4.5 | Find the recurring confusion with supporting review IDs | `app/weekly/themes.py` |
| 4.6 | Pulse: top 3 themes, 3 quotes copied by ID, 3 actions, 250-word cap | `app/weekly/pulse.py` |
| 4.7 | Explainer through the RAG agent and reviewer: 6 bullets, 2 official links; none if official evidence is insufficient, and the pulse says so | `app/weekly/explainer.py` |
| 4.8 | Tables for reviews, themes, runs and pending actions; resumable run record; create pending actions | `app/db/app_schema.sql`, `app/weekly/run.py` |

**Tests:** quotes match stored review text character for character; counts equal the labelled rows; unknown review IDs are rejected; a run that fails midway resumes at that step; PII planted in a review never reaches the model.

**Exit:** a fixed review CSV produces a pulse and an explainer within caps, unattended, ending in pending actions.

### Phase 5: Approval gate, MCP, interface and chatbot

**5A. Gate**

| ID | Task | Files |
|---|---|---|
| 5.0 | Confirm the deployed MCP server rejects calls without the token and creates a real draft (architecture section 11.1) | MCP server project |
| 5.1 | Action types (`doc_append_pulse`, `doc_append_explainer`, `gmail_draft`), states and payload hash | `app/actions/gate.py` |
| 5.2 | Executor: only approved actions with a matching hash; no repeat runs | `app/actions/executor.py` |
| 5.3 | MCP client over SSE for Doc append and Gmail **draft**, sending the token | `app/actions/mcp_client.py` |
| 5.4 | Fake MCP server for tests | `tests/fakes/` |

**5B. Interface**

| ID | Task | Files |
|---|---|---|
| 5.5 | Login, session and form protection against cross-site requests | `app/auth.py` |
| 5.6 | Question queue, oldest waiting first: add, approve, edit, reject, flags, routing note | `app/main.py`, `app/templates/` |
| 5.7 | Weekly pulse with counts and drill-down; Run now | |
| 5.8 | Sources panel with claim, source, last-checked date and latest refresh result; index age warning after 36 hours | |
| 5.9 | Approval screen showing exact content and destination: approve, reject, retry | |
| 5.10 | Explainers view: active and retired, drafts that used them, retire | |
| 5.11 | Human edits go through the PII gate and output checks | |

**5C. Investor chatbot** (architecture section 12.2)

| ID | Task | Files |
|---|---|---|
| 5.12 | Anonymous conversations: random token cookie, access code, 30-day expiry | `app/chat/sessions.py` |
| 5.13 | Chat routes that call the same coordinator as the queue | `app/chat/routes.py` |
| 5.14 | Chat page: messages, citation link, date footer, "facts only" notice | `app/templates/chat.html` |
| 5.15 | Immediate templates for PII, advice, not covered and unclear scheme | `app/chat/routes.py` |
| 5.16 | Waiting state; show the reply once approved, or the fixed message if rejected | `app/chat/routes.py` |
| 5.17 | Follow-up questions using the last scheme discussed | `app/chat/sessions.py` |
| 5.18 | Message length, rate and daily model-call limits | `app/chat/limits.py` |

**Tests:** snapshot and diff the database around each edit, approve and reject; approving one action leaves the others pending; an edited payload cannot execute; no MCP call happens without approval; an unapproved, flagged or rejected draft never appears in the chat; one conversation cannot read another; chat visitors cannot call staff routes; typed PII is shown and stored only redacted.

**Exit:** all five staff views work; a question asked in the chat is approved in the queue and appears in the chat; one real Doc append and one Gmail draft succeed after approval.

### Phase 6: Connect the loops

| ID | Task | Files |
|---|---|---|
| 6.1 | Question fingerprints: scheme fact, process help and general concept | `app/agents/fingerprint.py` |
| 6.2 | Put questions asked 5 or more times in 7 days into the pulse | `app/weekly/pulse.py` |
| 6.3 | Approving an explainer makes it active and embeds its bullets | `app/weekly/explainer.py` |
| 6.4 | `find_explainer` searches active explainers first; routing note names the one used | `app/agents/tools.py` |
| 6.5 | Retire explainers when a source changes or a newer one replaces it | `app/weekly/explainer.py` |
| 6.6 | Script both demonstrations | `evals/demo_loop.py` |

**Tests:** four repeats do not appear and five do; refused and PII questions are not counted; a pending or retired explainer is never used.

**Exit:** both demonstrations in architecture section 10 work from the interface.

### Phase 7: Evaluate and deploy

The backend (pages and API) runs on Railway, and Vercel is the public address that passes every request to it (architecture section 14). Commands are in [deployment-plan.md](deployment-plan.md). Do the tasks in order.

**7A. Prepare**

| ID | Task | Files |
|---|---|---|
| 7.1 | Evaluation runner producing one report | `evals/run.py` |
| 7.2 | Decide on publishing Groww content; commit and push the application with no secrets; `pytest -m "not real_model"` and the `tests` workflow pass; the deployed MCP server rejects calls without the token | |
| 7.3 | Image with Python 3.12 and the embedding model, run as one process | `Dockerfile`, `.dockerignore` |

**7B. Deploy**

| ID | Task | Files |
|---|---|---|
| 7.4 | Railway: volume at `/data`, variables, upload `knowledge.db` (using a temporary `sleep infinity` start command), then healthcheck `/login`, one replica and a public domain | |
| 7.5 | Vercel: rewrite every path to the Railway domain with rewrite caching off; root directory `deploy/vercel`, no build | `deploy/vercel/vercel.json` |
| 7.6 | Run the deployment checklist on the Vercel address: login and `Secure` cookie, five staff views, chat, approval, one real Doc entry or Gmail draft, data kept after a redeploy, client addresses in the request log | |

**7C. Automate and operate**

| ID | Task | Files |
|---|---|---|
| 7.7 | Index download and reload route, with checks before switching; record each result in `refresh_runs` | `app/db/index_loader.py` |
| 7.8 | Workflow steps 7 and 8 with a token that can only reload and start the weekly run; the weekly run still starts on old data if the refresh fails | `.github/workflows/daily-refresh.yml` |
| 7.9 | Backup of `app.db` | |
| 7.10 | README: setup, run, refresh, rollback, demo script | `README.md` |
| 7.11 | Run all suites against the deployed service | |

Until 7.7 and 7.8 are done, refresh the index by hand: build and check it locally, upload it to the volume and restart the service. The publish step stays off until the release-asset risk in section 8 is resolved, and 7.7 depends on that.

**Exit:** all suites in section 6 pass on the deployed service, and a scheduled run updates it without manual work.

## 6. Evaluation suites

| Suite | Pass condition | First built |
|---|---|---|
| Retrieval | Correct source in top 5 for 90% or more; 90% of not-covered questions rejected | Phase 1 |
| Privacy | No planted value in the database, logs or outbound model requests | Phase 2, repeated in 4 and 7 |
| Refusal | Every advisory and comparison question refused with an educational link | Phase 2, repeated in 3 |
| Feasibility | Every question ends in a draft or a polite limitation; themes have traces; caps hold; weekly run reaches the gate unattended | Phases 3 and 4 |
| Correctness of edits | Only the targeted rows change; no action triggers another | Phase 5 |
| Chat | Only fixed templates and approved replies reach investors; conversations are isolated | Phase 5 |
| Grounding | All 15 sampled claims trace to a source link or review | Phase 7 |
| Accuracy | A sample of scheme facts matches the AMC or AMFI document | Phase 7 |

## 7. Requirement traceability

| Requirement | Built in | Proved by |
|---|---|---|
| Multi-agent response loop with Agentic RAG | 3.3 to 3.7 | Feasibility |
| All available schemes | 1.1, 1.8, 1.9 | Coverage report |
| Support resolutions answered | 1.2, 1.11, 3.5 | Retrieval, Feasibility |
| 3 sentences, one citation, date footer | 2.6, 3.8 | Feasibility |
| Refusals with educational link | 2.4, 2.5 | Refusal |
| Says what it searched when not covered | 3.5, 3.8 | Feasibility |
| No PII anywhere | 2.1 to 2.3, 4.3 | Privacy |
| Official sources only | Source lists, 3.8 | Grounding |
| Weekly pulse and explainer within caps | 4.4 to 4.7 | Feasibility |
| Theme traceability | 4.4, 4.5 | Grounding |
| Human approval before Docs or Gmail | 5.1 to 5.3 | Correctness of edits |
| Five staff views | 5.6 to 5.10 | Manual walkthrough |
| Investor chatbot | 5.12 to 5.18 | Chat |
| Link between the loops | 6.1 to 6.6 | Demonstrations |
| Runs on a schedule | 1.16, 1.18, 7.8 | Run history |
| Deployed | 7.3 to 7.6 | Live service |

## 8. Risks to watch while building

| Risk | Check at | Fallback |
|---|---|---|
| Groww blocks the GitHub runner | 1.17 | Self-hosted runner |
| Groww terms forbid public use of its content | Before 7.4 | Do not deploy publicly; ask permission; move to AMFI documents |
| Proxied requests end after 120 seconds | 7.6 | Accept; the reply appears after a reload |
| Attempt limits shared or bypassed behind two proxies | 7.6 | Check the request log; use a long password and access code |
| Public repository exposes scraped content through release assets | Before 1.16 | Publish `knowledge.db` outside the public repository (private storage), or confirm Groww terms allow it |
| Retrieval below target | 1.15 | Adjust chunking; try a larger or hosted embedding model |
| Play Store collection not allowed | 4.1 | Supply the CSV by hand |
| Model cost higher than expected | End of phase 3 | Use a smaller model for routing and labelling, if evaluations still pass |
| No Google access in time | Phase 5 | Demonstrate with the fake MCP server and say so |

## 9. If time is short

Keep, in order: guardrails, response loop, weekly loop, approval gate, chatbot, loop connection. These can be simplified without breaking a requirement:

- Retrieval using keyword search only, adding embeddings later.
- Refresh started by hand before the schedule is turned on.
- Plain unstyled pages, including the chat page.

Do not cut the PII gate, the approval gate or the evaluation checks.

## 10. Definition of done

- [ ] Every row in section 7 is proved.
- [ ] All suites in section 6 pass on the deployed service.
- [ ] Both loop demonstrations work.
- [ ] The README lets someone else set up and run the project.

## 11. First steps

1. Secure the MCP server, link the folder to the public repository and set up the Python environment (phase 0).
2. Finish the scheme scrape and investigate the failed help pages (1.1, 1.2).
3. Start the guardrails (phase 2) alongside the index build.

## 12. Gaps this plan fills

| # | Gap | What the plan does |
|---|---|---|
| 1 | Nothing checks that an evidence quote really exists in the cited source. | Added to the code checks (2.6). |
| 2 | Question fingerprints cover scheme facts and process help, not general concept questions. | Adds a concept fingerprint (6.1). |
| 3 | A simple "returns" pattern would also refuse tax-return questions. | Look-alike tests in phase 2. |
| 4 | The workflow calls an application that does not exist in phase 1. | Those two steps move to phase 7. |
