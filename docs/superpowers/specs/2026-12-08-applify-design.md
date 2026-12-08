# Applify — Design Specification

**Date:** 2026-12-08  
**Repository:** `https://github.com/AzwadK/Applify.git`  
**Status:** Ready for user approval (builder review completed)

---

## 1. Intent & Why

**Applify** is a personal, lightweight web application for fast, low-friction international job hunting.

Job seekers applying across multiple roles and international markets waste hours juggling multiple CV versions, manually tailoring bullets to each job description, exporting PDFs, writing short cover letters, and tracking where they applied. Applify compresses that workflow into a single clean HTMX interface: browse live international job listings aggregated from popular open feeds and optional aggregators, click **Tailor & Apply** on a role, let your connected AI (cloud API or local model) tailor your matching structured base CV with transparent diff review, export an ATS-ready PDF + cover letter + quick-copy screening answers, and launch the application (or send directly by email) while logging everything in your tracker.

---

## 2. Goals, Non-Goals, and Anti-Goals

### Goals
- **Structured Multi-CV Management:** Maintain multiple categorized base CVs (e.g., Software Engineering, AI & Data, Product) in clean structured fields, plus 1-click import from an existing PDF, DOCX, or pasted text.
- **Wide International Job Discovery:** Aggregate live listings across categories from multiple popular open job APIs/RSS feeds (RemoteOK, Remotive, Arbeitnow, Jobicy, Himalayas, The Muse, We Work Remotely), plus optional API-key support for broader aggregators (Adzuna multi-country, JSearch indexing LinkedIn/Indeed/Glassdoor) and a quick URL/text job importer.
- **1-Click Tailor & Launch (Option A):** Select a job → auto-match a base CV by category → AI tailors summary, bullets, and skill ordering strictly from existing experience → display a clear before/after diff, match score, missing keywords, cover letter, and quick-copy screening Q&A → generate a crisp ATS-friendly PDF → open the apply link (or send via configured SMTP if an apply email exists) and track status.
- **Pluggable AI + Local Models:** Connect cloud APIs (**Gemini**, **OpenAI**, **Anthropic**, **OpenRouter**) and **local models** (**Ollama**, **LM Studio**, or any custom OpenAI-compatible URL including a Cloudflare Tunnel for hosted use) from a Connections page, test connectivity, and switch models anytime.
- **Lightweight, Clean, Smooth UI:** Server-rendered HTML + **HTMX** with smooth drawers, inline swaps, live filtering, loading indicators, and dark/light theme support—no heavy SPA build chain.
- **Local-First + Free Cloud Deployment:** Runs effortlessly locally with SQLite, and deploys cleanly for free to **Render (Free Web Service) + Neon (Free PostgreSQL)** with single-owner authentication and encrypted secret storage.

### Non-Goals (v1)
- Scraping login-walled or anti-bot sites (LinkedIn, Indeed, Glassdoor) directly without an official/aggregator API.
- Solving CAPTCHAs or silently auto-submitting forms on external ATS portals (Workday, Greenhouse, Lever, LinkedIn Easy Apply). A future browser extension may build on Applify's tailored packets later, but v1 stops at 1-click Tailor & Launch + direct email send.
- Multi-user SaaS, team collaboration, billing, or public user registration.
- Raw LaTeX compilation (structured CVs + pure-Python ATS PDF templates replace LaTeX).

### Anti-Goals
- **AI Hallucination on CVs:** Silently rewriting a CV with invented employers, degrees, metrics, or skills that the user never had, or hiding what the AI changed.
- **Heavy Runtime Footprint:** Requiring headless Chromium, GTK/WeasyPrint native libraries (painful on Windows and too heavy for 512 MB free-tier containers), or a bloated JS SPA bundle.
- **Public Exposure of Personal Data:** Hosting CVs, job notes, or plaintext API keys on Render without authentication and encryption at rest.
- **Fragile All-or-Nothing Syncing:** Letting one slow or down job board block or crash the job feed refresh.

---

## 3. Constraints

- **Runtime & Environment:** Python 3.12+ (3.14 verified locally) managed with `uv`. Must install and run cleanly on Windows 11 and Linux Docker containers without native C/GTK build dependencies.
- **Free Hosting Limits:** Render Free Web Service (~512 MB RAM, ephemeral local disk, ~20–30s cold start after 15 min idle) + Neon Free PostgreSQL. Keep memory footprint lean (single `uvicorn` worker, pure-Python PDF generation via `reportlab`, no headless browser).
- **Database Portability:** Single SQLAlchemy 2.x data layer supporting `sqlite:///./data/applify.db` locally by default and `postgresql+psycopg://...` (or `postgresql://...`) when `DATABASE_URL` is set in production.
- **Local Model Reachability:** Local models (`http://localhost:11434/v1` for Ollama, `http://localhost:1234/v1` for LM Studio) work directly when running Applify locally. When deployed on Render, a cloud server cannot reach `localhost`; users connect a local model from the hosted instance by supplying a tunnel URL (e.g., Cloudflare Tunnel) in the custom OpenAI-compatible endpoint field.
- **AI Tailoring Integrity:** Prompts and structured schemas must strictly constrain AI to rephrase, prioritize, and emphasize facts already present in the base CV—never fabricate roles, dates, credentials, or skills. Every modification must surface in a structured diff for quick human review before downloading/sending.

---

## 4. Approaches Considered

| Approach | Summary | Trade-offs | Decision |
|---|---|---|---|
| **1. Python + FastAPI + Jinja2 + HTMX + SQLAlchemy** | Single lightweight async server with HTMX HTML partials, pure-Python PDF/DOCX import (`pypdf`, `python-docx`), pure-Python ATS PDF generation (`reportlab`), SQLite locally / Neon Postgres in prod. | Uses ~50–80 MB RAM (well within Render's 512 MB free tier) instead of Go's ~15 MB; strongest Windows-friendly ecosystem for PDF/DOCX parsing, ATS PDF rendering, and async AI/job APIs. | **Selected** (User confirmed) |
| **2. Go + `html/template` + HTMX + SQLite** | Single small binary with minimal memory usage and goroutine concurrency. | Weak ecosystem for reliably parsing arbitrary user-uploaded PDF/DOCX CVs and generating cleanly wrapped multi-page ATS PDFs without external binaries. | Rejected |
| **3. Node.js (TS) + Hono + HTMX + SQLite** | Ergonomic JSX server partials and native TypeScript. | Clean ATS PDF layout requires either verbose low-level `pdfkit` positioning or headless Chromium (too heavy for lightweight goal & 512 MB free tier). | Rejected |

---

## 5. Product & Technical Design

> **Notation:** Items marked **[User-decided]** reflect explicit user choices; items marked **[Designer call]** are sensible defaults proposed for user confirmation.

### 5.1 Core Modules & Information Architecture

Applify is organized into five clean sections accessible from a slim responsive sidebar (HTMX boosted navigation + partial swaps):

1. **Jobs Feed (`/jobs`)**
   - Unified feed of deduplicated international job listings sorted by freshness.
   - **Pure local-DB filtering [Designer call]:** Live HTMX filters (keyword search, unified category chips: `All`, `Software Engineering`, `AI & Data`, `Product`, `Design`, `DevOps & Cloud`, `Marketing & Growth`, `Sales & Ops`, `Other`, remote-only toggle, location/country filter, source filter, saved-only filter) always query the local database so filtering is instant and never silently burns free-tier API quotas while typing.
   - **Refresh Feeds** button triggers concurrent async fetch across all enabled job sources, updates source health timestamps, and swaps in newly discovered jobs with a status toast. Open feeds fetch their latest listings; search-driven quota-limited sources (**Adzuna**, **JSearch**, **The Muse**) use explicit saved keywords/regions configured per source in Settings with strict per-refresh page caps (default 1–2 pages) to stay well within free monthly limits. **[Designer call]**
   - **+ Quick Import** modal: paste any job URL (server attempts polite HTML fetch & metadata/text extraction with graceful fallback) OR paste a raw job title/company/description directly so jobs from LinkedIn/Indeed/company sites enter the exact same 1-click Tailor workflow.
   - Clicking any job card opens a smooth right-side **Job Detail & Tailor Drawer** showing full formatted description, tags, source link, current application status pill (if any), matched base CV selector, AI model selector, the primary **Tailor & Apply** CTA, and a secondary **Apply with Base CV (No AI)** CTA.

2. **1-Click Tailor & Apply Workspace (`/applications/{id}` and Drawer View)**
   - **Unified Job ↔ Application relationship [Designer call]:** Each `JobListing` has at most one `Application` (`UNIQUE(job_id)`). Bookmarking/saving a job in `/jobs` creates a `Saved` application row (single source of truth between `/jobs` and the Kanban `Saved` column). Clicking **Tailor & Apply** on a job that already has an application updates that application's tailored packet with the newly chosen base CV / AI model while preserving existing notes and status history (never spawning duplicate Kanban cards for the same job).
   - **No-AI Base CV path [Designer call]:** Users can also click **Apply with Base CV** (or open a `Saved` job without running AI) to snapshot the selected base CV as-is, download its ATS PDF, send an application email, and track status (`Applied`, `Interview`, etc.) even when no AI provider is configured or a provider is temporarily offline.
   - When running AI tailoring: auto-selects the default base CV matching the job's category (fallback to global default CV; user can override via dropdown), runs AI tailoring with an HTMX loading state, and updates the `Application` record (moving `saved` → `tailored`), displaying:
     - **Match Score (0–100)** and **Missing / Suggested Keywords** (keywords present in JD that are absent from the base CV—highlighted as honest gaps rather than hallucinated into the CV).
     - **Structured Diff Review:** Section-by-section list of what the AI changed (`Summary`, `Skills`, specific `Experience` / `Project` bullets) with original vs. tailored text and a 1-line rationale. Each tailored field is inline-editable and can be reverted to the original with one click.
     - **Tailored Cover Letter & Quick-Copy Screening Q&A:** Short, punchy cover letter + 3–4 likely application questions (e.g., "Why this role?", "Relevant project summary", "Availability / work style") with one-click Copy buttons.
     - **Live ATS Preview + PDF Export:** Instant HTML preview of the tailored CV (`Classic ATS` or `Modern Clean` template) + **Download Tailored PDF** (`GET /applications/{id}/pdf`) rendered cleanly with selectable text and crisp typography.
     - **Launch Apply Action:**
       - If the job has an `apply_url`: **Open & Mark Applied** opens the external portal in a new tab and simultaneously updates the application status to `Applied` (setting `applied_at`) via HTMX.
       - If the job has an `apply_email` (e.g. `jobs@company.com`) and SMTP is configured: offers **Send Application Email** panel (pre-filled To, Subject, Cover Letter body, and attached Tailored PDF) requiring one explicit user confirmation click before sending.

3. **CV Manager (`/cvs`)**
   - Manage multiple structured **Base CVs** tagged by category, with a "Default for Category" toggle. **[User-decided: structured]**
   - **Structured CV Schema (`content_json`):**
     - `basics`: `full_name`, `headline`, `email`, `phone`, `location`, `links[]` (`label`, `url`)
     - `summary`: string
     - `skills[]`: grouped `{ category, items[] }` (e.g., `Languages: Python, Go, SQL`)
     - `experience[]`: `{ id, company, role, location, start_date, end_date, is_current, bullets[] }`
     - `projects[]`: `{ id, name, url, tech_stack[], bullets[] }`
     - `education[]`: `{ id, school, degree, field, start_date, end_date, details }`
     - `certifications[]`: `{ id, name, issuer, date }`
   - **1-Click CV Import:** Upload `.pdf` (parsed with `pypdf`), `.docx` (parsed with `python-docx`), or paste plain text → connected AI extracts into the structured schema → user reviews/edits in the structured editor and saves. (If no AI provider is configured yet, falls back to basic text-into-draft import with a clear prompt to connect an AI provider.)
   - **Editor UX:** Clean section accordions/cards with HTMX add/remove/move-up/move-down controls, autosave or crisp Save button with toast feedback, Duplicate CV, and Download Base PDF.

4. **Applications Tracker (`/applications`)**
   - Toggle between **Kanban Board** and **Compact Table** views via HTMX. **[Designer call]**
   - Pipeline stages: `Saved`, `Tailored`, `Applied`, `Interview`, `Offer`, `Rejected`.
   - Inline status dropdown/stage move buttons (instant HTMX update), application date, source badge, base CV used, match score, editable notes, and 1-click access back to the tailored PDF & cover letter.
   - Top summary strip: Total Tracked, Applied (this week / total), Interviews, Offers.

5. **Settings & Connections (`/settings`)**
   - **AI Providers:** Add, edit, delete, set default, and test multiple providers:
     - `gemini` — Google Gemini API (`generativelanguage.googleapis.com/v1beta`, free tier supported)
     - `openai` — OpenAI API (`https://api.openai.com/v1`)
     - `anthropic` — Anthropic Messages API (`https://api.anthropic.com/v1`)
     - `openrouter` — OpenRouter (`https://openrouter.ai/api/v1`)
     - `ollama` — Local Ollama (default `http://localhost:11434/v1`, no API key required)
     - `lmstudio` — Local LM Studio (default `http://localhost:1234/v1`, no API key required)
     - `custom_openai` — Any OpenAI-compatible URL (Groq, Together, vLLM, or Cloudflare Tunnel to home Ollama/LM Studio)
     - Includes **Test Connection** and **Load Available Models** buttons via HTMX so users don't have to guess model IDs.
   - **Job Sources:** Enable/disable each open feed, configure optional API keys for **Adzuna** (App ID + App Key + target countries, e.g., `us,gb,de,ca,au`) and **JSearch** (RapidAPI key + default query/region), view last sync time & status/error per source.
   - **Email Sending (Optional SMTP):** Host, port, TLS toggle, username, encrypted password, sender display name & email, plus a **Send Test Email** button.
   - **Account Security:** Change owner password.

### 5.2 Job Sources & Category Normalization **[Designer call]**

Open, keyless international sources enabled out of the box (each fetched concurrently with 10s timeout and graceful failure isolation):
1. **RemoteOK** (`https://remoteok.com/api`) — Global remote tech, product, design, marketing.
2. **Remotive** (`https://remotive.com/api/remote-jobs`) — Global remote roles across clean categories.
3. **Arbeitnow** (`https://www.arbeitnow.com/api/job-board-api`) — Strong Europe / Germany / international & visa-sponsoring listings.
4. **Jobicy** (`https://jobicy.com/api/v2/remote-jobs`) — International remote roles with category/geo tags.
5. **Himalayas** (`https://himalayas.app/jobs/api`) — Clean international remote listings with company metadata.
6. **The Muse** (`https://www.themuse.com/api/public/jobs`) — Broad international & US roles across engineering, product, design, business.
7. **We Work Remotely** (public RSS feeds) — High-signal remote engineering, design, product, and ops roles.

Optional API-key aggregators (disabled until key entered in Settings):
8. **Adzuna** — Free-tier API covering 16+ countries (US, UK, Germany, Canada, Australia, Netherlands, Singapore, etc.).
9. **JSearch (RapidAPI)** — Free-tier API aggregating LinkedIn, Indeed, Glassdoor, and ZipRecruiter.

All source-specific categories/tags normalize into a clean unified taxonomy (`Software Engineering`, `AI & Data`, `Product`, `Design`, `DevOps & Cloud`, `Marketing & Growth`, `Sales & Ops`, `Other`), while preserving original source tags for search.

**Deduplication strategy [Designer call]:**
- **Per-source idempotency:** Unique constraint on `(source, external_id)` prevents duplicates when re-syncing a source.
- **Cross-source deduplication:** Each listing also computes a normalized `canonical_key` (`slug(company) + "|" + slug(title)` when both are non-empty). During ingestion, if an active listing with the same `canonical_key` already exists from another source (fetched within the last 30 days), the importer skips creating a duplicate card, appends the alternate source URL to `alternate_sources_json`, and preserves any existing `Application` / saved state.

### 5.3 Data Model Overview

Six core SQLAlchemy 2.x tables (portable across SQLite and PostgreSQL):
- `user_settings` — singleton config row (`password_hash`, `default_template`, `theme`, encrypted SMTP fields, `updated_at`).
- `ai_provider_configs` — provider configs (`id`, `name`, `provider_type`, `base_url`, `encrypted_api_key`, `model_name`, `is_default`, `is_enabled`, `created_at`).
- `cv_profiles` — structured base CVs (`id`, `title`, `category`, `is_default_for_category`, `is_global_default`, `content_json`, `created_at`, `updated_at`).
- `job_source_configs` — source settings & health (`id`, `source_key`, `display_name`, `enabled`, `config_json` holding per-source search queries/regions/page limits, `encrypted_secret`, `last_synced_at`, `last_count`, `last_error`).
- `job_listings` — aggregated & manually imported jobs (`id`, `source`, `external_id`, `canonical_key`, `alternate_sources_json`, `title`, `company`, `location`, `is_remote`, `category`, `tags_json`, `salary_text`, `description_text`, `apply_url`, `apply_email`, `published_at`, `fetched_at`, `is_dismissed`). Unique index on `(source, external_id)` and index on `canonical_key`. (Saved state lives solely in `applications`—no redundant `is_saved` flag.)
- `applications` — tailored packets & tracker entries (`id`, `job_id` with `UNIQUE` constraint, `base_cv_id` nullable for bare `Saved` entries, `ai_provider_name` nullable, `ai_model_name` nullable, `status`, `match_score` nullable, `missing_keywords_json` nullable, `tailored_cv_json` nullable—falls back to base CV snapshot when untailored, `diff_items_json` nullable, `cover_letter_text` nullable, `screening_qa_json` nullable, `pdf_template`, `notes`, `applied_at`, `created_at`, `updated_at`).

### 5.4 Security & Authentication **[User-decided: hosted privately; Designer call: single-owner session auth]**

- **Single-Owner Authentication:**
  - Password hashed with `hashlib.scrypt` + random per-hash salt.
  - **Seed-once precedence [Designer call]:** On first boot, if `user_settings.password_hash` is empty and `APPLIFY_PASSWORD` env var is set, seed the password hash once; otherwise redirect first visit to `/setup` to create the owner password. Subsequent in-app password changes in Settings always persist across Render cold starts. If the user ever locks themselves out, setting `APPLIFY_FORCE_RESET_PASSWORD=true` alongside `APPLIFY_PASSWORD` for one deploy resets the stored hash cleanly.
  - Signed `HttpOnly`, `SameSite=Lax` (and `Secure` when `HTTPS` / production) session cookies via `itsdangerous.URLSafeTimedSerializer`.
  - Unauthenticated routes strictly limited to `/health`, `/login`, `/setup` (only when uninitialized), and `/static/*`.
- **Encryption at Rest:**
  - All API keys (AI providers, Adzuna, JSearch) and SMTP passwords are encrypted using `cryptography.fernet.Fernet` keyed from `APP_SECRET_KEY` (derived via SHA-256 -> URL-safe base64 key).
  - Secret values are never rendered back in full to HTML templates (masked display only; blank input on edit preserves existing secret).
- **Safe HTML Rendering:**
  - Job descriptions fetched from external boards are sanitized/stripped to clean safe HTML or plain formatted text before rendering to prevent XSS from untrusted job listings.

### 5.5 PDF Generation & ATS Quality **[Designer call]**

- Pure-Python PDF generation via **`reportlab`** (no GTK, no Chromium, fast <150ms render, crisp selectable text, tiny memory footprint).
- **Typography & script coverage [Designer call]:** Bundle a lightweight Unicode TTF font family (e.g., DejaVu Sans / Inter Latin-Extended, ~300 KB–1 MB) so English and European accented names/cities (e.g., `München`, `Zürich`, `São Paulo`) render cleanly without falling back to Latin-1. Right-to-left (Arabic/Hebrew) and CJK PDF shaping are out of scope for v1 to keep container footprint and layout logic lean.
- Two clean, ATS-friendly templates:
  1. **Classic ATS** — Single-column traditional hierarchy (name/contact header, bold uppercase section rules, crisp dates right-aligned, tight bullet spacing). Optimized for maximal ATS parser accuracy.
  2. **Modern Clean** — Subtle accent rule/header typography, clean single-column flow with refined visual hierarchy, still 100% ATS-parseable (no multi-column tables or text boxes that break ATS parsers).
- HTML preview in the browser mirrors the same clean single-column structure so what the user reviews matches the downloaded PDF.

### 5.6 UI & Interaction Polish

- **HTMX 2.x** (vendored locally in `static/js/htmx.min.js` so the app works offline and loads instantly) + tiny vanilla JS helper (~100 lines) for clipboard copy, toast auto-dismiss, theme toggle, and drawer keyboard (`Esc`) close.
- Handcrafted modular CSS (`static/css/app.css`) with CSS custom properties for crisp Light & Dark themes, clean typography, subtle elevation, smooth slide-over drawer transitions, and responsive mobile layout.
- Clear visual loading indicators (`hx-indicator`) for all network/AI operations (feed refresh, AI tailoring, CV import, connection test).

### 5.7 Deployment Architecture (Render Free + Neon Free Postgres) **[User-decided]**

- **`Dockerfile`:** Lightweight `python:3.12-slim` image with `uv`, installs locked dependencies, runs Alembic/schema init on startup, serves FastAPI via `uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}` (single worker).
- **`render.yaml`:** Blueprint defining the free Render Web Service connected to `https://github.com/AzwadK/Applify.git`, health check `/health`, auto-generated `APP_SECRET_KEY`, and placeholders for `DATABASE_URL` (Neon free Postgres connection string) and optional `APPLIFY_PASSWORD`.
- **Local Development:** `uv run uvicorn app.main:app --reload` starts immediately with zero external services required (creates `./data/applify.db` and local dev secret automatically).

---

## 6. What's Left to the Builder

The implementing engineer has full discretion over:
- Exact repository package layout under `app/` (`routers/`, `services/`, `templates/`, `static/`, `models/`).
- Exact AI prompt engineering, JSON schema validation/repair retries for smaller local models, and token-efficiency tuning.
- Database migration setup (Alembic vs. idempotent startup migrations) as long as both SQLite and PostgreSQL work identically.
- Exact pagination/batch size on the job feed and caching/rate-limit safeguards during feed sync.
- Unit and integration test suite structure (`pytest` with mocked HTTP/AI responses and SQLite in-memory tests).
