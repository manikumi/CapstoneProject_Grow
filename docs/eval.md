# Evaluation Plan: Groww Support and Product Feedback Loop

How to prove that [implementationPlan.md](implementationPlan.md) has been delivered. It covers the eight suites in section 6 of the plan, the exit check of each phase and the requirements in section 7. Known failures are listed by ID in [edge-case.md](edge-case.md).

## 1. Current results

Run on 2026-12-20 on a developer machine. Nothing was run against a deployed service or a paid model.

| Check | Result |
|---|---|
| Unit and web tests with fake models | 400 passed |
| Retrieval: correct source in top 5 | 55 of 59 (93%), target 90% |
| Retrieval: not-covered questions rejected | 12 of 12, target 90% |
| Index checks on the local `knowledge.db` | Passed |
| Both loop demonstrations, scripted model | Passed |
| Question set with real models | Not run |
| Loop demonstrations with real models | Not run |
| Grounding and accuracy samples | Not done |
| Deployed service | Not evaluated |

Two points to note:

- Retrieval is lower than the 58 of 59 recorded on 2026-12-15 ([chunking document](chunking-embedding-architecture.md), section 12). The misses are "do I have to pay anything when I redeem", "steps to sell my mutual fund units", "KIM and SID" and "TER of schemes". The cause has not been investigated.
- A passing suite covers only the inputs it contains. The privacy and refusal tests pass, yet [edge-case.md](edge-case.md) lists inputs that get through (G-01 to G-05) or are wrongly refused (G-20 to G-23).

## 2. Commands

| What | Command | Cost |
|---|---|---|
| All tests | `pytest -m "not real_model"` | Free, about 3 minutes |
| Index checks | `python -m app.indexing.checks` | Free |
| Index build with retrieval scores | `python -m app.indexing.build` | Free; rebuilds the local index |
| Loop demonstrations, scripted | `python -m evals.demo_loop` | Free |
| Question set | `python -m evals.run_questions` | Model calls |
| Loop demonstrations, real | `python -m evals.demo_loop --real --csv FILE` | Model calls |

A single report across all suites (task 7.1, `evals/run.py`) is not built yet.

## 3. Verdicts

| Verdict | Meaning |
|---|---|
| **Pass** | Every pass condition was measured and met |
| **Partial** | What was measured passed, but part of the condition was not measured |
| **Fail** | A pass condition was not met |
| **Not run** | No result. Never counted as a pass, including when a model or service was unavailable |

## 4. Suites

### 4.1 Retrieval (phase 1)

| Item | Detail |
|---|---|
| Pass | Correct source in top 5 for 90% or more; 90% or more of not-covered questions rejected |
| Data | [retrieval_set.jsonl](../evals/retrieval_set.jsonl): 59 answerable, 12 not covered |
| Run | Index build, which rejects an index below either target |
| Verdict | **Pass** |

Limits of this measure:

- The threshold of 0.71 was chosen on this same set, so the rejection rate is optimistic. Add new off-topic questions that were not used for tuning, including ones close to the topic (stocks, FDs, insurance).
- It searches without the document-type filter the agent's tools apply. Add a run through the tools.
- The daily workflow should report the score, not only pass or fail, so a slow decline is visible.

### 4.2 Privacy (phase 2, repeated in 4 and 7)

| Item | Detail |
|---|---|
| Pass | No planted value in the database, logs or outbound model requests |
| Tests | [test_pii.py](../tests/guardrails/test_pii.py), plus privacy cases in [tests/web/](../tests/web/) and [tests/weekly/](../tests/weekly/) |
| Verdict | **Fail**: UPI IDs, some phone formats, spaced PAN letters and folio numbers are not detected (G-01 to G-03) |

Full procedure for phase 7:

1. Make a unique synthetic value for each type: PAN, Aadhaar, phone, account, folio, OTP, email, UPI ID.
2. Send each in at least 10 forms through the chat, staff add, staff edit and a review CSV. Send some twice.
3. Search `app.db` (including its WAL file), application and host logs, the reviews folder and captured model requests.
4. Search for the value with and without spaces and separators.
5. Pass only with zero hits.

### 4.3 Refusal (phase 2, repeated in 3)

| Item | Detail |
|---|---|
| Pass | Every advisory and comparison question refused with an educational link |
| Tests | [test_advice.py](../tests/guardrails/test_advice.py); advice items in [questions.jsonl](../evals/questions.jsonl) |
| Verdict | **Partial**: pattern tests pass; the orchestrator and reviewer layers were not run with real models |

Proposed additions:

- A second pass condition: **no factual or process question is refused**. Without it, refusing everything would pass. This fails today (G-20 to G-23).
- Add the edge-case inputs, Hindi and Hinglish advice, and "Is this fund good?" forms.
- Check the expense ratio question for every scheme name against the pattern gate. It is free and catches name collisions.

### 4.4 Feasibility (phases 3 and 4)

| Item | Detail |
|---|---|
| Pass | Every question ends in a draft or a polite limitation; themes have traces; caps hold; the weekly run reaches the approval gate unattended |
| Tests | [test_coordinator.py](../tests/agents/test_coordinator.py), [test_run.py](../tests/weekly/test_run.py) |
| Real run | `python -m evals.run_questions` and one weekly run on a fixed review CSV |
| Verdict | **Partial**: passes with fake models |

Measure on the real run:

| Measure | Target |
|---|---|
| Questions ending in the expected form | 62 of 62 |
| Answered scheme facts matching the database | All |
| Answerable questions that end flagged | Report it; proposed limit 10% |
| Time to draft, median and slowest | Report it; under 120 seconds behind the proxy |
| Model calls per question | Report it; the chat cap is 300 questions a day |
| Questions left in `new` | 0 |

Repeat the real run three times, because model output varies. A question passes only if it passes all three.

### 4.5 Correctness of edits (phase 5)

| Item | Detail |
|---|---|
| Pass | Only the targeted rows change; no action triggers another |
| Tests | [test_gate_executor.py](../tests/actions/test_gate_executor.py), [test_staff.py](../tests/web/test_staff.py) |
| Verdict | **Pass** for the tested paths |

Not covered: two staff acting together (U-01), an action stuck in `executing` (A-10), a missing Doc ID (A-11) and the email keeping old or rejected text (A-06, A-07).

### 4.6 Chat (phase 5)

| Item | Detail |
|---|---|
| Pass | Only fixed templates and approved replies reach investors; conversations are isolated |
| Tests | [test_chat.py](../tests/web/test_chat.py) |
| Verdict | **Pass** for the tested paths |

Not covered: a question interrupted mid-run (R-30), replying to "which scheme?" (R-02) and unlimited new conversations (C-04).

### 4.7 Grounding (phase 7)

Pass: all 15 sampled claims trace to a source link or a review. Verdict: **Not run**.

1. Run the question set and one weekly run with real models, and approve the outputs.
2. Sample at random from the `claims` table: 7 from drafts, 4 from the pulse, 4 from the explainer.
3. For a source claim, open the URL and find the quoted text on the live page.
4. For a review claim, match the quote character for character, or recount the theme's labelled rows.
5. For a repeated-question claim, open the listed question IDs.
6. A claim fails if the source does not support the sentence, even when the quote exists.

Human-edited drafts record the claim as "human edit", not as a quote. Check these by reading the source.

### 4.8 Accuracy (phase 7)

Pass: a sample of scheme facts matches the AMC or AMFI document. Verdict: **Not run**.

Proposed sample and rule:

- 20 schemes across at least 8 fund houses and the equity, debt, hybrid, index and ELSS categories.
- Fields: expense ratio, exit load, minimum SIP, lock-in, riskometer, benchmark.
- Compare with the latest AMC factsheet, KIM or SID. Note its date next to the fetch date.
- Every mismatch is recorded as stale, parsed wrongly or different at source. Zero parsing errors to pass.

## 5. Phase exit checks

| Phase | Exit check | Evidence needed | Status |
|---|---|---|---|
| 0 Setup | Fresh clone installs and `pytest` runs; no scraped content tracked | Green `tests` workflow on a clean clone | Partial: tests pass locally; no clean clone tried |
| 1 Data and index | A workflow run publishes a passing `knowledge.db`; top 5 at 90% or more | Workflow run link, release asset, scores | Partial: local build passes; no published run |
| 2 Guardrails | Privacy and refusal suites pass with no model | Test output | Tests pass; suites 4.2 and 4.3 have known gaps |
| 3 Response loop | Every question ends correctly; scheme facts match | `run_questions` output | Not run |
| 4 Weekly loop | Fixed CSV produces a pulse and explainer within caps, unattended | Run record, pulse, explainer, pending actions | Partial: fake model only |
| 5 Gate, interface, chatbot | Five staff views work; chat round trip; one real Doc append and Gmail draft | Walkthrough in section 7 | Partial: fake MCP server only |
| 6 Loop connection | Both demonstrations work from the interface | `demo_loop --real`, then by hand | Partial: scripted model only |
| 7 Evaluate and deploy | All suites pass on the deployed service; a scheduled run updates it | Report and run history | Not started |

## 6. Requirement traceability

| Requirement | Proved by | Verdict |
|---|---|---|
| Multi-agent response loop with Agentic RAG | 4.4 | Partial |
| All available schemes | Coverage report from the index build | Partial: report not reviewed here |
| Support resolutions answered | 4.1, 4.4 | Partial |
| 3 sentences, one citation, date footer | 4.4 | Partial |
| Refusals with educational link | 4.3 | Partial |
| Says what it searched when not covered | 4.4 | Partial |
| No PII anywhere | 4.2 | Fail |
| Official sources only | 4.7 | Not run |
| Weekly pulse and explainer within caps | 4.4 | Partial |
| Theme traceability | 4.7 | Not run |
| Human approval before Docs or Gmail | 4.5 | Pass with a fake MCP server |
| Five staff views | Section 7 | Not run |
| Investor chatbot | 4.6 | Pass |
| Link between the loops | Demonstrations | Partial |
| Runs on a schedule | Run history | Fail: the schedule is off |
| Deployed | Live service | Not run |

## 7. Manual walkthrough

Do this on the deployed service with real models and a test Google Doc and mailbox.

- [ ] Ask a scheme fact in the chat. It shows "sent for review".
- [ ] It appears in the queue with a citation and routing note. Approve it.
- [ ] The reply appears in the chat with one link and the date footer.
- [ ] Ask an advice question and one containing a synthetic PAN. Both get fixed replies at once.
- [ ] A second browser cannot see the first conversation.
- [ ] Start the weekly run. It ends in pending actions without help.
- [ ] Drill from a theme count into its reviews.
- [ ] Approve one action. Only that one runs; check the Doc.
- [ ] Approve the Gmail action. A draft exists and nothing was sent.
- [ ] A call to the MCP server without the token is rejected.
- [ ] The Sources panel shows the claims, last-checked dates and index age.
- [ ] Approve the explainer, ask a matching question, and see its ID in the routing note.
- [ ] Ask one question five times and see it in the next pulse.

## 8. When to run what

| When | Run |
|---|---|
| Every push | All tests |
| Every index build | Retrieval and index checks |
| Change to a prompt, model or threshold | Question set three times, refusal additions, demonstrations |
| Before deployment | All suites and the walkthrough |
| After deployment | Walkthrough, privacy procedure, one scheduled refresh |

Record each full evaluation with the date, commit, index build time, model names and the verdict for each suite.
