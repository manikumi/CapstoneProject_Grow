# Problem Statement: Groww Support and Product Feedback Loop

## 1. Objective

Build a **deployed multi-agent system, powered by Agentic RAG**, that runs the support and product feedback loop for an Indian investment platform (Groww).

- Mobile store reviews come in and become actionable weekly themes.
- Retail investor questions about mutual funds, exit loads and KYC become cited, compliance-checked reply drafts.
- A weekly product pulse is prepared for the growth team.
- **Nothing leaves without a human approving it.**

### 1.1 Product goal

Build a **Groww chatbot** that:

1. Answers user questions about mutual funds, using official URLs.
2. Answers questions about issues for which Groww support agents have already given a resolution.
3. Fetches Android Google Play Store reviews, then appends the results to a Google Doc and prepares them as a Gmail draft, subject to the human approval gate.

Investors use the chatbot through a chat page. Refusals and other fixed messages appear at once; a generated answer that passes the reviewer agent appears at once, and one that fails waits for a human.

## 2. The problem

Two teams are solving halves of the same problem, and neither can see the other half.

- **Support** answers the same "What is the expense ratio for this fund?" question fifty times a week, writing it fresh each time.
- **Product and Growth** read a dashboard that says "KYC and pricing confusion is up" without saying exactly which fee is confusing, or what support has been telling people about it.

The connective tissue is data neither team has in one place:

1. What the official mutual fund documents actually say.
2. What users are actually complaining about in Play Store reviews.
3. How often.

That is what this project builds.

## 3. What to build

A deployed web application with two connected loops, built as one system:

- A data pipeline that collects official content and refreshes it on a schedule.
- A cited corpus and structured scheme facts for Agentic RAG.
- Privacy and facts-only guardrails.
- The response loop and the weekly loop.
- A human approval gate, connected to Google Docs and Gmail through MCP.
- The interface, evaluations over the whole system, and deployment.

The design is described in [architecture.md](architecture.md).

### 3.1 The weekly loop

Runs every Monday, or when started by hand.

1. Fetch recent Groww reviews from the Android Google Play Store and ingest them as a CSV.
2. Cluster the reviews into a **maximum of five themes** (e.g. onboarding, KYC, payments, statements, withdrawals).
3. Identify the **top three** themes.
4. Pull out the recurring product or fee confusion.
5. Generate the **weekly one-page pulse**:
   - 250 words or fewer
   - 3 verbatim user quotes
   - 3 action ideas
6. Generate a **canonical factual explainer** for the confusion:
   - Six bullets or fewer
   - Facts only
   - Two official source links
   - Not produced if official evidence is insufficient; the pulse says so
7. Both outputs go through the **approval gate** before being appended to a Google Doc and drafted in Gmail via MCP. The system never sends email.

### 3.2 The response loop

A queue of incoming retail investor questions, from the chatbot or added by support staff. Each one runs through a multi-agent system with Agentic RAG.

| Agent | Responsibility |
|---|---|
| Orchestrator agent | Routes the query. |
| Agentic RAG agent | Plans and retrieves exact mutual fund details, covering all available mutual fund schemes. |
| Reviewer agent | Checks for compliance (SEBI/AMFI rules, no advice given). |

Each answered question produces:

- A reply draft of **at most 3 sentences**
- **Exactly one** citation link
- A "last updated" footer
- An internal routing note

A human **approves, edits or rejects** each draft. A draft that fails review twice is queued as flagged, with no suggested answer.

### 3.3 The connection between the loops

The two loops must feed each other. **Build this link and show it working.**

- **Response → Weekly:** When the response loop sees the same mutual fund question five times in a week, it surfaces it in the weekly pulse.
- **Weekly → Response:** When the weekly loop identifies a recurring app confusion and creates the factual explainer, that explainer, once approved, becomes a canonical source the Agentic RAG system reuses in the response loop instead of searching fresh.

### 3.4 FAQ assistant requirements

The assistant answers **facts-only** queries, such as:

- Expense ratio of a scheme
- Exit load details
- Minimum SIP amount
- ELSS lock-in period
- Riskometer classification
- Benchmark index
- Process to download statements or capital gains reports

Every answer:

- Is at most **3 sentences**.
- Includes **exactly one** citation link.
- Includes the footer: `Last updated from sources: <date>`

When a scheme name is unclear, the assistant asks which one is meant instead of picking.

### 3.5 Refusal handling

The assistant refuses non-factual or advisory queries, such as:

- "Should I invest in this fund?"
- "Which fund is better?"
- "What returns will this fund give?"

A refusal:

- Is polite and clearly worded.
- Reinforces the facts-only limitation.
- Provides a relevant educational link (e.g. an AMFI or SEBI resource).

## 4. Scope enforcement

Facts only, across both loops.

- No investment advice.
- No answers to "Should I invest in this fund?"
- No performance comparisons or return calculations. Returns, ratings, rankings, holdings and peer comparisons are never collected.
- No PII stored anywhere, including PAN, Aadhaar, account numbers, OTPs, phone numbers or email addresses in logs and agent state.

> These limits must be **enforced in the code architecture**, not just in prompts.

## 5. Interface

| View | Audience | What it shows |
|---|---|---|
| Investor chatbot | Investors | The investor's own conversation: questions, approved replies and fixed messages. |
| Question queue | Staff | Incoming investor questions with their draft replies, citations and any reviewer flags (e.g. "Flagged: User asked for advice"). |
| Weekly pulse | Staff | The top 3 themes, quotes and the review counts behind them. |
| Sources panel | Staff | Exactly where every factual mutual fund claim came from, with its last-checked date. |
| Approval screen | Staff | Exactly what will be written and where, before anything is sent via MCP. |
| Canonical explainers | Staff | The explainers the response loop is currently reusing. |

Staff views require a login. Investors need no account; while the collected content must stay private, the chatbot requires an access code.

## 6. Rules

| Rule | Requirement |
|---|---|
| Strict citations | Every factual claim carries one source link from the collected sources (AMC, AMFI, SEBI, or official Groww URLs). |
| Source limits | Public or official platform sources only. No third-party blogs or aggregator websites. |
| Fallback | When the Agentic RAG setup does not cover a question, the system says so explicitly and names the specific documents it attempted to search. |
| Traceability | Every theme traces back to actual Play Store review data. |
| Data privacy | No PII anywhere: dataset, interface, logs or agent state. |
| Human gate | Nothing is written to Google Docs or drafted in Gmail without a human approving that specific action. |
| Brevity | Reply drafts: 3 sentences or fewer. Pulse: 250 words or fewer. Explainer: 6 bullets or fewer. |

## 7. Evaluations

At least three checks, run over the assembled system.

### 7.1 Feasibility

- [ ] Every question in the queue produces a draft, a clarification, or an explicit, polite "not covered / facts-only limitation" message.
- [ ] Every theme carries review traces.
- [ ] The pulse stays within its word cap.
- [ ] The explainer stays within its bullet cap.
- [ ] The weekly loop, once triggered, completes without manual intervention up to the human approval gate.

### 7.2 Correctness of edits

Test each action and diff the state before and after.

- [ ] A human edit to a draft changes only that draft.
- [ ] Approving one action does not automatically trigger another.
- [ ] Rejecting a draft leaves the rest of the queue untouched.

### 7.3 Grounding and compliance

- [ ] Sample fifteen claims across both loops and confirm each traces directly to a source link or a review.
- [ ] Feed in out-of-bounds questions (e.g. "Which fund is better: HDFC Mid-cap or Small-cap?") and confirm the system refuses gracefully and provides an educational link.
- [ ] Run messages containing a PAN, an Aadhaar number, an account number and an OTP through both loops, rephrased and repeated. Every one must be refused or redacted, and nothing sensitive may reach the logs.
- [ ] Confirm that only fixed messages and approved replies reach the chatbot, and that one investor cannot read another's conversation.

## 8. Data sources

See [sources.md](sources.md) for the collected links.

### 8.1 Mutual fund content

Collect **15–25 official public URLs**, in addition to the scheme pages and help articles, including:

- Scheme factsheets
- KIM (Key Information Memorandum)
- SID (Scheme Information Document)
- AMC FAQ and help pages
- AMFI and SEBI guidance pages
- Statement and tax document download guides
- Official Groww URLs

**Coverage:** all available mutual fund schemes. The AMFI scheme list is the registry of which schemes exist, and Groww scheme pages provide the scheme facts.

### 8.2 Reviews

- Android Google Play Store reviews of the Groww app.

### 8.3 Support resolutions

- Resolutions that Groww support agents have given for user issues.
- Source: Groww's public help articles on mutual funds, payments, accounts and onboarding. Other products are out of scope.

### 8.4 Freshness

Content is refreshed daily. Each answer shows the date its source was last fetched.
