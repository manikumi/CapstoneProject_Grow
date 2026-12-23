# Deployment plan: Vercel (frontend) and Railway (backend)

## 1. How the two hosts fit together

The frontend is not a separate application. The pages in `app/templates/` are rendered by FastAPI, and the chat page calls relative URLs (`/chat/access`, `/chat/messages`). There is nothing for Vercel to build.

So Vercel is the public address and passes every request to Railway:

```text
Browser ──HTTPS──> Vercel (rewrites) ──HTTPS──> Railway (FastAPI: pages + API)
                                                   ├── volume /data (knowledge.db, app.db, reviews)
                                                   ├── Ollama cloud and Groq APIs
                                                   └── MCP server (Google Docs, Gmail drafts)
```

This keeps one origin, so cookies, CSRF tokens and redirects work without CORS or code changes. Hosting the pages themselves on Vercel would mean rebuilding them as a static or JavaScript frontend with a JSON API, which is not part of this plan.

The frontend is therefore updated by a **Railway** deploy, not a Vercel deploy.

## 2. Before you start

| Check | Detail |
|---|---|
| Permission to publish content | [sources.md](sources.md) records that Groww's Terms of Use restrict copying, and that permission is needed before a public deployment that serves the content. The access code and staff password limit who sees it but do not replace permission. Decide this before step 5. |
| Code is on GitHub | Most of the application, including the templates, is not committed yet. Both hosts deploy from GitHub. |
| No secrets in the commit | `.env` is ignored. Keep the MCP server address out of committed files. |
| Tests pass | `pytest -m "not real_model"` (393 passed locally when this plan was written). |
| MCP server | Deployed with `MCP_AUTH_TOKEN` set, and rejects calls without it. |
| Accounts | Railway (Hobby plan or higher, for a 5 GB volume limit), Vercel, an Ollama API key with usage credits, a Groq API key. |

## 3. Deployment files

These are in the repository folder. Commit them with the application.

### `Dockerfile` (repository root)

It fixes the Python version and puts the embedding model in the image, so a restart does not download it again. A Dockerfile is used here rather than `railway.json`, because Railway has deprecated its config files.

```dockerfile
FROM python:3.12-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1 FASTEMBED_CACHE_PATH=/opt/models

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
RUN python -c "from app.indexing.embed import FastEmbedder; FastEmbedder()"

# One process only: rate limits are held in memory and the databases are SQLite.
CMD ["sh", "-c", "exec uvicorn app.main:create_default_app --factory --host 0.0.0.0 --port ${PORT:-8000}"]
```

### `.dockerignore` (repository root)

```text
.git
.venv
.env
data
tests
evals
stitch_mutual_fund_ops_console
**/__pycache__
.pytest_cache
```

### `deploy/vercel/vercel.json`

Replace `YOUR-APP.up.railway.app` with the domain from step 5.

```json
{
  "$schema": "https://openapi.vercel.sh/vercel.json",
  "rewrites": [
    { "source": "/", "destination": "https://YOUR-APP.up.railway.app/" },
    { "source": "/:path*", "destination": "https://YOUR-APP.up.railway.app/:path*" }
  ],
  "headers": [
    { "source": "/(.*)", "headers": [{ "key": "x-vercel-enable-rewrite-caching", "value": "0" }] }
  ]
}
```

The header stops Vercel caching proxied pages, which hold personal chat and staff data.

## 4. Environment variables (Railway)

Set these in the service's **Variables** tab. Vercel needs none.

| Variable | Value |
|---|---|
| `OLLAMA_API_KEY` | Your Ollama key |
| `GROQ_API_KEY` | Your Groq key |
| `INVESTOR_ACCESS_CODE` | A long random code for the chat |
| `STAFF_PASSWORD` | A long random password |
| `SESSION_SECRET` | 32 or more random bytes. If unset, staff are logged out at every restart. |
| `WORKFLOW_TOKEN` | A random token, only for starting the weekly run from outside |
| `MCP_SERVER_URL` | The MCP server address |
| `MCP_AUTH_TOKEN` | The same token the MCP server has |
| `GOOGLE_DOC_ID` | Target Google Doc |
| `EMAIL_RECIPIENTS` | Comma-separated addresses for the Gmail draft |
| `DATA_DIR` | `/data` |
| `INDEX_SOURCE`, `INDEX_TOKEN` | Optional, for automatic refresh: see the [README](../README.md#refresh-the-index) |
| `FORWARDED_ALLOW_IPS` | `*` |

Leave `KNOWLEDGE_DB` and `APP_DB` unset; they follow `DATA_DIR`. `PORT` is set by Railway.

`FORWARDED_ALLOW_IPS=*` makes uvicorn trust the proxy headers, so it knows the request is HTTPS and marks cookies `Secure`. See section 8 for its effect on client addresses.

To generate a random value:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

## 5. Deploy the backend (Railway)

1. Commit the application and the files from section 3, push to `main`, and confirm the `tests` workflow is green.
2. In Railway, create a project from the GitHub repository. It builds from the `Dockerfile`.
3. Add a **volume** to the service with mount path `/data`.
4. Add the variables from section 4.
5. The app cannot start without `knowledge.db`, and the volume is empty. In **Settings**, set a temporary **custom start command** of `sleep infinity`, leave the healthcheck unset, and deploy.
6. Upload the index from your machine (PowerShell, with the Railway CLI installed). Check `railway volume files upload --help` first if the command is rejected.

   ```powershell
   railway login
   railway link
   railway volume files upload data/processed/knowledge.db /processed/knowledge.db
   ```

   The remote path is relative to the volume, so it appears to the app as `/data/processed/knowledge.db`.
7. Remove the custom start command, set **Healthcheck path** to `/health`, keep **replicas at 1**, and redeploy.
8. Under **Networking**, generate a public domain.
9. Open `https://<railway-domain>/login` and check that the styled login page loads.

`app.db` is created empty on first start. Local questions and approvals are not copied.

## 6. Deploy the frontend (Vercel)

1. Put the Railway domain into `deploy/vercel/vercel.json`, commit and push.
2. In Vercel, import the same repository with:
   - **Root Directory:** `deploy/vercel`
   - **Framework Preset:** Other
   - No build command and no environment variables
3. Deploy, then open `https://<vercel-domain>/chat`.

## 7. Verify

Run these on the **Vercel** address.

- [ ] `/` goes to the login page, and the address stays on the Vercel domain.
- [ ] Staff login works; the `staff_session` cookie is `HttpOnly` and `Secure`.
- [ ] Queue, Weekly pulse, Sources, Approvals and Explainers all load with styling.
- [ ] Sources shows the expected build date for the index.
- [ ] `/chat` accepts the access code, and a factual question is answered or shown as waiting.
- [ ] A question asking for investment advice is refused.
- [ ] A question added by staff can be approved, and the reply then appears in the chat it came from.
- [ ] Approving one action creates the Google Doc entry or Gmail draft. No email is sent.
- [ ] Redeploy on Railway; earlier questions are still there (the volume works).
- [ ] Railway's request log shows your own public IP, not the same proxy address for everyone (see section 8).

## 8. Known limits

| Limit | Effect | What to do |
|---|---|---|
| Vercel ends a proxied request after 120 seconds | A very slow chat reply shows an error. The server still finishes it, so it appears after a reload. | Accept for now. |
| Client address behind two proxies is untested | If every visitor has one address, the login and access-code attempt limits are shared by all. With `FORWARDED_ALLOW_IPS=*`, a forged `X-Forwarded-For` might also get round them. | Check the request log as in section 7. Use a long password and access code. |
| Volume service has brief downtime on redeploy | The site is unavailable for a short time. | Deploy when nobody is using it. |
| One instance only | No horizontal scaling. | Do not add replicas. |
| Railway address is also public | People can bypass Vercel. The same logins apply. | Accept for now. |

## 9. Operating it

### Refresh the index

The `daily-refresh` workflow can publish the index to a private repository and ask the app to reload it; the [README](../README.md#refresh-the-index) has the setup. It has not been run against a deployed app. To refresh by hand:

1. Build and check the index locally.
2. Upload `knowledge.db` as in step 6 of section 5, replacing the old file.
3. Restart the service in Railway.

Keep the previous `knowledge.db` so you can upload it again.

### Weekly pulse

The run needs a reviews CSV in `/data/reviews/`; the newest file is used. Upload it, then start the run from the Weekly pulse page.

```powershell
railway volume files upload path\to\reviews.csv /reviews/reviews.csv
```

A redeploy during a run stops it. The page then treats it as running for up to two hours. To continue it, run this inside the service with `railway ssh`:

```bash
python -m app.weekly.run --resume <run_id>
```

### Back up `app.db`

Inside the service (`railway ssh`), run `python -m app.db.backup`, then download the file it names:

```powershell
railway volume files download /backups/app-<time>Z.db backup-app.db
```

The backup holds user questions and reviews. Keep it out of the repository.

### Roll back

- **Code or pages:** redeploy the previous deployment in Railway.
- **Proxy settings:** promote the previous deployment in Vercel.
- **Take it offline:** remove the Railway public domain, or stop the service.

## 10. Cost

| Item | Cost |
|---|---|
| Railway Hobby | $5 a month, which includes $5 of usage. Beyond that: RAM $10 per GB-month, CPU $20 per vCPU-month, volume $0.15 per GB-month, egress $0.05 per GB. |
| Vercel Hobby | Free. Check that your use fits its terms. |
| Ollama and Groq | Per plan or use. The chat stops calling the model after 300 questions a day; staff and weekly runs are extra. |

Memory use has not been measured, so check Railway's metrics after a day.

## 11. Not yet tested

The `Dockerfile` has not been built (Docker is not installed on the development machine), and `vercel.json` and the Railway commands here have not been run. A local run with only `app/` copied, data in a separate folder and proxy headers trusted served the login, staff and chat pages with a `Secure` cookie. Prices and platform limits come from the Vercel and Railway documentation as read on 2026-12-20, so confirm them in the dashboards.
