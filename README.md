# Applify

Lightweight, HTMX-powered job application manager and AI CV tailor.

Browse international jobs aggregated from 7+ popular open boards (plus optional Adzuna & JSearch APIs), manage structured base CVs by category, tailor your CV in 1 click using cloud AI APIs (**Google Gemini**, **OpenAI**, **Anthropic**, **OpenRouter**) or **local models** (**Ollama**, **LM Studio**, or any OpenAI-compatible URL), review every change in a clear diff, export crisp ATS-ready PDFs, and track every application in a Kanban or Table view.

## Features

- **International Jobs Feed:** Aggregates RemoteOK, Remotive, Arbeitnow (Europe & Intl), Jobicy, Himalayas, The Muse, and We Work Remotely RSS out of the box—plus optional free-tier **Adzuna** (16+ countries) and **JSearch** (LinkedIn / Indeed / Glassdoor) keys and a Quick URL / JD Importer.
- **Structured Multi-CV Manager:** Maintain categorized base CVs with 1-click PDF/DOCX/text import, live HTML preview, and pure-Python ATS PDF export (`Classic ATS` & `Modern Clean`, full Latin-Extended Unicode support).
- **1-Click Tailor & Apply:** Auto-matches your best base CV by job category, tailors summary/bullets/skills strictly from your real experience (zero fabricated employers/dates), highlights honest missing JD keywords, generates a cover letter + quick-copy screening Q&A, downloads a tailored PDF, and either opens the external apply link or sends directly via optional SMTP email.
- **Pluggable Cloud & Local AI:** Works with **Google Gemini API** (free tier via Google AI Studio), **OpenAI**, **Anthropic**, **OpenRouter**, **Ollama**, **LM Studio**, and custom OpenAI-compatible endpoints.
- **Private & Lightweight:** Single-owner password login, Fernet-encrypted API keys at rest, zero SPA build step, SQLite locally and free **Render + Neon PostgreSQL** in the cloud.

---

## Quick Start (Local)

Requires Python 3.12+ and [`uv`](https://docs.astral.sh/uv/).

```bash
uv sync
uv run uvicorn app.main:app --reload
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000):

1. Create your owner password on the first-run setup screen.
2. Go to **Connections & Settings** and add an AI provider:
   - **Free Google Gemini API:** Get a key at [Google AI Studio](https://aistudio.google.com/apikey), pick **Google Gemini API**, paste your key, model `gemini-2.5-flash`.
   - **Local Ollama:** Pick **Ollama (Local)**, base URL `http://localhost:11434/v1`, leave API key blank, click **Fetch Models**.
   - **Local LM Studio:** Pick **LM Studio (Local)**, base URL `http://localhost:1234/v1`.
3. Create or import your first structured CV in **CV Manager**.
4. Open **Jobs Feed** and click **Refresh Feeds** to pull live international roles.

---

## Free Cloud Deployment (Render + Neon PostgreSQL)

Applify is pre-configured with `Dockerfile` and `render.yaml` for zero-cost hosting (no credit card required on Neon & Render Free):

1. **Create a free database on [Neon](https://neon.tech):**
   - Sign in with GitHub → Create Project → copy the PostgreSQL connection string (`postgresql://...`).
2. **Deploy on [Render](https://render.com):**
   - Sign in with GitHub → **New + → Blueprint** → select `AzwadK/Applify`.
   - Render reads `render.yaml` automatically (`free` plan, `/health` check, auto-generated `APP_SECRET_KEY`).
   - Paste your Neon connection string into `DATABASE_URL` (and optionally set `APPLIFY_PASSWORD`, or leave it blank to set your password on first visit at `/setup`).
   - Click **Apply** and wait ~2 minutes for the Docker build to go live.

> **Using local Ollama / LM Studio from your hosted Render site:**  
> Cloud servers can't directly reach `localhost` on your PC. Run a free tunnel locally (e.g., `cloudflared tunnel --url http://localhost:11434`) and paste `https://<your-tunnel>.trycloudflare.com/v1` under **Custom OpenAI-Compatible** in Applify's Settings.

---

## Running Tests

```bash
uv sync --dev
uv run pytest -v
```
