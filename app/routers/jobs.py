import re

from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import String, case, cast, func, or_
from sqlalchemy.orm import Session, joinedload

from app.models import AIProviderConfig, Application, CVProfile, JobListing, JobSourceConfig
from app.services.categories import CATEGORIES, normalize_category, recategorize_all_jobs
from app.services.job_importer import create_manual_job, import_job_from_url
from app.services.job_sources import extract_apply_email, sanitize_url
from app.services.job_sync import sync_all_sources

router = APIRouter(prefix="/jobs", tags=["jobs"])

PAGE_SIZE = 30

_SEARCH_SYNONYMS: dict[str, tuple[str, ...]] = {
    "qa": ("qa", "sqa", "quality assurance", "sdet", "test engineer", "software test", "testing"),
    "sqa": ("sqa", "qa", "quality assurance", "sdet", "test engineer", "software test"),
    "sdet": ("sdet", "qa", "sqa", "quality assurance", "test automation", "test engineer"),
    "quality": ("quality", "qa", "sdet"),
    "assurance": ("assurance", "qa", "sdet", "test"),
    "tester": ("tester", "qa", "quality assurance", "test engineer", "sdet"),
    "frontend": ("frontend", "front-end", "front end"),
    "backend": ("backend", "back-end", "back end"),
    "fullstack": ("fullstack", "full-stack", "full stack"),
    "ml": ("ml", "machine learning"),
    "ai": ("ai", "artificial intelligence", "llm", "machine learning"),
    "devops": ("devops", "sre", "site reliability", "platform engineer"),
}

_STOP_WORDS = {"and", "or", "the", "for", "of", "in", "a", "an", "to"}


def _db(request: Request):
    session = request.app.state.session_factory()
    try:
        yield session
    finally:
        session.close()


def _tokenize_search(raw_q: str) -> list[str]:
    tokens = [t.lower() for t in re.findall(r"[A-Za-z0-9+#.-]+", raw_q or "") if len(t) >= 2]
    filtered = [t for t in tokens if t not in _STOP_WORDS]
    return filtered or tokens


def _token_clause(token: str):
    variants = _SEARCH_SYNONYMS.get(token, (token,))
    tags_text = cast(JobListing.tags_json, String)
    checks = []
    for v in variants:
        like = f"%{v}%"
        checks.extend(
            [
                JobListing.title.ilike(like),
                JobListing.company.ilike(like),
                JobListing.category.ilike(like),
                tags_text.ilike(like),
                JobListing.description_text.ilike(like),
                JobListing.location.ilike(like),
            ]
        )
    return or_(*checks)


def _category_and_source_counts(db: Session) -> tuple[dict[str, int], dict[str, int]]:
    cat_rows = (
        db.query(JobListing.category, func.count(JobListing.id))
        .filter(JobListing.is_dismissed.is_(False))
        .group_by(JobListing.category)
        .all()
    )
    cat_counts = {cat: int(cnt) for cat, cnt in cat_rows}
    cat_counts["All"] = sum(cat_counts.values())

    src_rows = (
        db.query(JobListing.source, func.count(JobListing.id))
        .filter(JobListing.is_dismissed.is_(False))
        .group_by(JobListing.source)
        .all()
    )
    src_counts = {src: int(cnt) for src, cnt in src_rows}
    return cat_counts, src_counts


def _query_jobs(
    db: Session,
    q: str = "",
    category: str = "",
    location: str = "",
    source: str = "",
    remote: str = "",
    saved_only: str = "",
    page: int = 1,
) -> tuple[list[JobListing], int, bool]:
    query = (
        db.query(JobListing)
        .options(joinedload(JobListing.application))
        .filter(JobListing.is_dismissed.is_(False))
    )
    cleaned_q = q.strip()
    tokens = _tokenize_search(cleaned_q)
    if cleaned_q:
        # Handle "software quality assurance" / "qa" gracefully:
        # Match either the full phrase, every meaningful token (with synonyms),
        # or if "quality" + "assurance" appear, match QA synonym directly.
        token_clauses = [_token_clause(tok) for tok in tokens]
        if "quality" in tokens and "assurance" in tokens:
            query = query.filter(
                or_(
                    _token_clause("qa"),
                    *[c for c in token_clauses if c is not None],
                )
            )
            # Still prioritize jobs matching quality/qa over bare "software"
            query = query.filter(_token_clause("qa"))
        else:
            for clause in token_clauses:
                query = query.filter(clause)

    if category.strip() and category != "All":
        query = query.filter(JobListing.category == category.strip())
    if location.strip():
        query = query.filter(JobListing.location.ilike(f"%{location.strip()}%"))
    if source.strip():
        query = query.filter(JobListing.source == source.strip())
    if remote in {"1", "true", "on"}:
        query = query.filter(JobListing.is_remote.is_(True))
    if saved_only in {"1", "true", "on"}:
        query = query.join(Application, Application.job_id == JobListing.id)

    total = query.count()
    safe_page = max(1, page)
    offset = (safe_page - 1) * PAGE_SIZE

    order_cols = []
    if cleaned_q:
        phrase_like = f"%{cleaned_q}%"
        first_like = f"%{tokens[0]}%" if tokens else phrase_like
        relevance = case(
            (JobListing.title.ilike(phrase_like), 0),
            (JobListing.title.ilike(first_like), 1),
            (JobListing.category.ilike(phrase_like), 2),
            (JobListing.company.ilike(phrase_like), 3),
            else_=4,
        )
        order_cols.append(relevance.asc())
    order_cols.extend([JobListing.published_at.desc(), JobListing.fetched_at.desc(), JobListing.id.desc()])

    items = query.order_by(*order_cols).offset(offset).limit(PAGE_SIZE).all()
    has_more = (offset + len(items)) < total
    return items, total, has_more


def _active_filters_summary(
    q: str, category: str, location: str, source: str, remote: str, saved_only: str
) -> list[str]:
    active: list[str] = []
    if q.strip():
        active.append(f'Search: "{q.strip()}"')
    if category.strip() and category != "All":
        active.append(f"Category: {category.strip()}")
    if location.strip():
        active.append(f"Location: {location.strip()}")
    if source.strip():
        active.append(f"Source: {source.strip()}")
    if remote in {"1", "true", "on"}:
        active.append("Remote only")
    if saved_only in {"1", "true", "on"}:
        active.append("Tracked only")
    return active


def _pick_default_cv_id(cvs: list[CVProfile], job_category: str) -> int | None:
    if not cvs:
        return None
    for cv in cvs:
        if cv.category == job_category and cv.is_default_for_category:
            return cv.id
    for cv in cvs:
        if cv.category == job_category:
            return cv.id
    for cv in cvs:
        if cv.is_global_default:
            return cv.id
    return cvs[0].id


@router.get("", response_class=HTMLResponse)
def jobs_feed(
    request: Request,
    q: str = "",
    category: str = "",
    location: str = "",
    source: str = "",
    remote: str = "",
    saved_only: str = "",
    page: int = 1,
    open: int | None = None,
    db: Session = Depends(_db),
):
    safe_page = max(1, page)
    items, total, has_more = _query_jobs(db, q, category, location, source, remote, saved_only, safe_page)
    sources = db.query(JobSourceConfig).order_by(JobSourceConfig.display_name.asc()).all()
    cat_counts, src_counts = _category_and_source_counts(db)
    ctx = {
        "active_nav": "jobs",
        "jobs": items,
        "total": total,
        "has_more": has_more,
        "page": safe_page,
        "open_job_id": open,
        "q": q,
        "category": category or "All",
        "location": location,
        "source": source,
        "remote": remote,
        "saved_only": saved_only,
        "categories": ["All", *CATEGORIES],
        "category_counts": cat_counts,
        "source_counts": src_counts,
        "sources": sources,
        "active_filters": _active_filters_summary(q, category or "All", location, source, remote, saved_only),
        "toast": None,
    }
    if request.headers.get("HX-Request") == "true" and request.headers.get("HX-Target") == "jobs-list":
        return request.app.state.templates.TemplateResponse(request=request, name="jobs/_list.html", context=ctx)
    return request.app.state.templates.TemplateResponse(request=request, name="jobs/index.html", context=ctx)


@router.get("/suggest", response_class=HTMLResponse)
def suggest_jobs(request: Request, q: str = "", db: Session = Depends(_db)):
    term = q.strip()
    if len(term) < 2:
        return HTMLResponse("")

    lower = term.lower()
    cat_counts, _ = _category_and_source_counts(db)

    # 1. Matching categories (including QA alias when typing "qa", "test", "sdet", "qual")
    matched_categories: list[dict] = []
    for cat in CATEGORIES:
        cat_lower = cat.lower()
        is_qa_alias = cat == "Quality Assurance" and any(
            k in lower for k in ("qa", "qual", "test", "sdet", "play", "cyp", "selen")
        )
        if lower in cat_lower or is_qa_alias:
            matched_categories.append({"label": cat, "count": cat_counts.get(cat, 0)})

    # 2. Matching job titles, companies, and tags from DB
    like = f"%{term}%"
    tags_text = cast(JobListing.tags_json, String)
    rows = (
        db.query(JobListing.title, JobListing.company, JobListing.tags_json)
        .filter(JobListing.is_dismissed.is_(False))
        .filter(
            or_(
                JobListing.title.ilike(like),
                JobListing.company.ilike(like),
                tags_text.ilike(like),
            )
        )
        .order_by(JobListing.published_at.desc(), JobListing.id.desc())
        .limit(80)
        .all()
    )

    titles: list[str] = []
    seen_titles: set[str] = set()
    companies: list[str] = []
    seen_companies: set[str] = set()
    tag_hits: dict[str, int] = {}

    for title, company, tags in rows:
        if title and lower in title.lower():
            t_key = title.strip().lower()
            if t_key not in seen_titles and len(titles) < 5:
                seen_titles.add(t_key)
                titles.append(title.strip())
        if company and lower in company.lower():
            c_key = company.strip().lower()
            if c_key not in seen_companies and len(companies) < 4:
                seen_companies.add(c_key)
                companies.append(company.strip())
        for tg in tags or []:
            tg_str = str(tg).strip()
            if tg_str and lower in tg_str.lower():
                tag_hits[tg_str] = tag_hits.get(tg_str, 0) + 1

    top_tags = [k for k, _ in sorted(tag_hits.items(), key=lambda kv: (-kv[1], kv[0].lower()))[:5]]

    if not (matched_categories or titles or top_tags or companies):
        return HTMLResponse("")

    return request.app.state.templates.TemplateResponse(
        request=request,
        name="jobs/_suggest.html",
        context={
            "q": term,
            "categories": matched_categories[:4],
            "titles": titles,
            "tags": top_tags,
            "companies": companies,
        },
    )


@router.post("/refresh", response_class=HTMLResponse)
async def refresh_feeds(
    request: Request,
    q: str = Form(""),
    category: str = Form("All"),
    location: str = Form(""),
    source: str = Form(""),
    remote: str = Form(""),
    saved_only: str = Form(""),
    db: Session = Depends(_db),
):
    secret_key = request.app.state.settings.app_secret_key
    report = await sync_all_sources(db, secret_key=secret_key)
    recategorize_all_jobs(db)
    items, total, has_more = _query_jobs(db, q, category, location, source, remote, saved_only, 1)
    err_note = f" ({len(report.errors)} source(s) had errors)" if report.errors else ""
    toast = f"Synced feeds: +{report.added_count} new, {report.deduped_count} deduped{err_note}."
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="jobs/_list.html",
        context={
            "jobs": items,
            "total": total,
            "has_more": has_more,
            "page": 1,
            "q": q,
            "category": category or "All",
            "location": location,
            "source": source,
            "remote": remote,
            "saved_only": saved_only,
            "active_filters": _active_filters_summary(q, category or "All", location, source, remote, saved_only),
            "toast": toast,
            "toast_kind": "success" if not report.errors else "warning",
        },
    )


def _detect_source_from_url(url: str | None) -> str:
    if not url:
        return "manual"
    host = (urlsplit(url).hostname or "").lower()
    if "bdjobs.com" in host:
        return "bdjobs"
    if "linkedin.com" in host:
        return "linkedin"
    if "indeed.com" in host:
        return "indeed"
    if "glassdoor.com" in host:
        return "glassdoor"
    return "manual"


@router.get("/capture", response_class=HTMLResponse)
def capture_job_page(
    request: Request,
    title: str = "",
    company: str = "",
    location: str = "",
    apply_url: str = "",
    description: str = "",
):
    safe_url = sanitize_url(apply_url) or ""
    detected_source = _detect_source_from_url(safe_url)
    detected_cat = normalize_category("", title, [detected_source])
    default_loc = location.strip() or ("Bangladesh" if detected_source == "bdjobs" else "Worldwide")
    is_remote = "remote" in (title + " " + default_loc + " " + description).lower()
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="jobs/quick_capture.html",
        context={
            "active_nav": "jobs",
            "title": title.strip(),
            "company": company.strip(),
            "location": default_loc,
            "apply_url": safe_url,
            "apply_email": extract_apply_email(description, safe_url) or "",
            "description": description.strip(),
            "category": detected_cat,
            "source_label": detected_source,
            "is_remote": is_remote,
            "categories": CATEGORIES,
        },
    )


@router.post("/capture")
def capture_job_submit(
    title: str = Form(...),
    company: str = Form(""),
    location: str = Form(""),
    category: str = Form("Software Engineering"),
    source_label: str = Form("manual"),
    apply_url: str = Form(""),
    apply_email: str = Form(""),
    is_remote: str | None = Form(None),
    description: str = Form(""),
    db: Session = Depends(_db),
):
    job = create_manual_job(
        db,
        title=title,
        company=company,
        description=description,
        apply_url=apply_url,
        location=location,
        is_remote=bool(is_remote),
        category=category,
        apply_email=apply_email,
        source=source_label or _detect_source_from_url(apply_url),
    )
    return RedirectResponse(url=f"/jobs?open={job.id}", status_code=303)


@router.get("/import-modal", response_class=HTMLResponse)
def import_modal(request: Request):
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="jobs/_import_modal.html",
        context={"categories": CATEGORIES, "prefill": None, "error": None},
    )


@router.post("/import-url", response_class=HTMLResponse)
async def import_url_preview(request: Request, url: str = Form(...)):
    try:
        prefill = await import_job_from_url(url)
        error = None
    except Exception as exc:
        prefill = None
        error = f"Could not fetch that URL automatically ({exc}). Paste the job details manually below."
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="jobs/_import_modal.html",
        context={"categories": CATEGORIES, "prefill": prefill, "raw_url": url, "error": error},
    )


@router.post("/import-manual", response_class=HTMLResponse)
def import_manual_submit(
    request: Request,
    title: str = Form(...),
    company: str = Form(""),
    location: str = Form(""),
    category: str = Form("Software Engineering"),
    apply_url: str = Form(""),
    apply_email: str = Form(""),
    is_remote: str | None = Form(None),
    description: str = Form(""),
    db: Session = Depends(_db),
):
    create_manual_job(
        db,
        title=title,
        company=company,
        description=description,
        apply_url=apply_url,
        location=location,
        is_remote=bool(is_remote),
        category=category,
        apply_email=apply_email,
    )
    items, total, has_more = _query_jobs(db)
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="jobs/_list.html",
        context={
            "jobs": items,
            "total": total,
            "has_more": has_more,
            "page": 1,
            "q": "",
            "category": "All",
            "location": "",
            "source": "",
            "remote": "",
            "saved_only": "",
            "active_filters": [],
            "toast": f"Imported '{title.strip()}' into your feed.",
            "toast_kind": "success",
            "close_modal": True,
        },
    )


@router.get("/{job_id}/drawer", response_class=HTMLResponse)
def job_drawer(request: Request, job_id: int, db: Session = Depends(_db)):
    job = (
        db.query(JobListing)
        .options(joinedload(JobListing.application))
        .filter_by(id=job_id)
        .first()
    )
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    cvs = db.query(CVProfile).order_by(CVProfile.is_global_default.desc(), CVProfile.updated_at.desc()).all()
    providers = (
        db.query(AIProviderConfig)
        .filter_by(is_enabled=True)
        .order_by(AIProviderConfig.is_default.desc(), AIProviderConfig.id.asc())
        .all()
    )
    selected_cv_id = (
        job.application.base_cv_id
        if (job.application and job.application.base_cv_id)
        else _pick_default_cv_id(cvs, job.category)
    )
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="jobs/_drawer.html",
        context={
            "job": job,
            "cvs": cvs,
            "selected_cv_id": selected_cv_id,
            "providers": providers,
        },
    )


@router.post("/{job_id}/save", response_class=HTMLResponse)
def toggle_save_job(request: Request, job_id: int, db: Session = Depends(_db)):
    job = db.query(JobListing).options(joinedload(JobListing.application)).filter_by(id=job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.application is None:
        db.add(Application(job_id=job.id, status="saved"))
        db.commit()
        return HTMLResponse('<span class="badge badge-accent">Saved</span>')
    if job.application.status == "saved":
        db.delete(job.application)
        db.commit()
        return HTMLResponse('<span class="badge">Unsaved</span>')
    return HTMLResponse(f'<span class="badge badge-success">{job.application.status.title()}</span>')


@router.post("/{job_id}/dismiss", response_class=HTMLResponse)
def dismiss_job(job_id: int, db: Session = Depends(_db)):
    job = db.query(JobListing).filter_by(id=job_id).first()
    if job:
        job.is_dismissed = True
        db.commit()
    return HTMLResponse("")
