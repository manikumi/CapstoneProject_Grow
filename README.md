# Groww support and product feedback loop

Answers investor questions from official and help-centre sources, and turns app reviews into a weekly pulse. Facts only, no investment advice.

- What and why: [problem statement](docs/problemStatement.md), [architecture](docs/architecture.md)
- Deployment: [deployment plan](docs/deployment-plan.md)
- Results: [evals report](docs/evals-report.md) (golden dataset, adversarial tests, scores)
- Sources: [source manifest](source-manifest/README.md) (every URL in the index)

## Setup

Python 3.12. Building the index also needs `pdftotext` (poppler).

```powershell
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env      # then fill it in
```

To run the application you need at least `OLLAMA_API_KEY` and `GROQ_API_KEY`. There is no login: the chat and the staff console open directly. Without `MCP_SERVER_URL`, nothing can be written to Google.

### Build the index

A fresh clone has no scraped content. A full scrape takes about 75 minutes.

```powershell
python scripts/build_source_index.py
python -m app.scraping.service documents help schemes
python -m app.indexing.build
```

The content is Groww's and others'. Keep `data/processed/` private; see [sources](docs/sources.md) before publishing anything that serves it.

## Run

```powershell
uvicorn app.main:create_default_app --factory
```

Staff pages are at <http://127.0.0.1:8000>, the investor chat at <http://127.0.0.1:8000/chat>.

```powershell
python -m app.cli "What is the lock-in period of an ELSS fund?"
python -m app.weekly.run --csv path\to\reviews.csv
```

## Test

```powershell
pytest -m "not real_model"       # no model calls
python -m evals.run_questions    # question set on the real model and index; costs model calls
```

## Refresh the index

### Automatically

The `daily-refresh` workflow scrapes, builds, checks and publishes the index, then asks the application to reload it. It runs by hand only: the schedule in [daily-refresh.yml](.github/workflows/daily-refresh.yml) is commented out until the choice about Actions minutes is made.

1. Create a **private** repository for the index, with at least one commit (a README is enough).
2. In this repository set the variables `INDEX_REPO` (`owner/name` of that repository) and `PUBLISH_INDEX` = `true`.
3. Add the secrets `INDEX_REPO_TOKEN` (fine-grained token, that repository only, Contents read and write), `APP_URL` (the Railway `https://` address; Vercel cuts requests off at 120 seconds) and `APP_TRIGGER_TOKEN`.
4. On Railway set `INDEX_SOURCE=github:owner/name`, `INDEX_TOKEN` (a second token, Contents read only) and `WORKFLOW_TOKEN` (the same value as `APP_TRIGGER_TOKEN`).
5. Run the workflow from the Actions tab. Tick **weekly** to start the weekly run too.

The application switches only to a newer index that passes its checks. Otherwise it keeps the current one, and the Sources page shows why. Scheduled runs start the weekly run on Mondays, even if the refresh failed. The weekly run needs a reviews CSV in `/data/reviews/`.

If source or chunk counts really have changed by more than 20%, the reload is rejected; refresh by hand.

### By hand

Build locally, then:

```powershell
railway volume files upload data/processed/knowledge.db /processed/knowledge.db
```

Restart the service.

## Back up

Inside the service (`railway ssh`):

```bash
python -m app.db.backup          # writes /data/backups/app-<time>Z.db and keeps the last 7
```

That copy is on the same volume, so download it as well:

```powershell
railway volume files download /backups/app-<time>Z.db backup-app.db
```

Backups hold user questions and reviews. Keep them out of the repository.

To restore, stop the application, upload the backup as `/app.db`, and start it.

## Roll back

| What | How |
|---|---|
| Code or pages | Redeploy the previous deployment in Railway |
| Proxy settings | Promote the previous deployment in Vercel |
| Index | Upload `knowledge.db.previous` (kept beside the live file on each reload), or an older release's file, as `/processed/knowledge.db` and restart. Turn `PUBLISH_INDEX` off until the cause is fixed. |
| Take it offline | Remove the Railway public domain, or stop the service |

## Demo script

The two links between the weekly loop and the reply loop, free and offline:

```powershell
python -m evals.demo_loop
```

With the real model: `python -m evals.demo_loop --real --csv path\to\reviews.csv`.

In the browser:

1. **Weekly pulse** → Run now. Open a theme to see its reviews.
2. **Explainers** → approve the new explainer.
3. **Queue** → add the question the pulse reports as a recurring confusion. The routing note names the explainer.
4. Ask it five times in all, run the weekly loop again: the pulse lists it as repeated.
5. **Chat** → ask a factual question and see the answer at once. Ask for investment advice and see it refused.
6. **Approvals** → approve one action. It creates a Google Doc entry or a Gmail draft; no email is sent.
