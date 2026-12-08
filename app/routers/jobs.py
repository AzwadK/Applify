from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import or_
from sqlalchemy.orm import Session, joinedload

from app.models import AIProviderConfig, Application, CVProfile, JobListing, JobSourceConfig
from app.services.categories import CATEGORIES
from app.services.job_importer import create_manual_job, import_job_from_url
from app.services.job_sync import sync_all_sources

router = APIRouter(prefix="/jobs", tags=["jobs"])

PAGE_SIZE = 30


def _db(request: Request):
    session = request.app.state.session_factory()
    try:
        yield session
    finally:
        session.close()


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
    if q.strip():
        like = f"%{q.strip()}%"
        query = query.filter(
            or_(
                JobListing.title.ilike(like),
                JobListing.company.ilike(like),
                JobListing.description_text.ilike(like),
                JobListing.location.ilike(like),
            )
        )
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
    offset = max(0, (page - 1) * PAGE_SIZE)
    items = (
        query.order_by(JobListing.published_at.desc(), JobListing.fetched_at.desc(), JobListing.id.desc())
        .offset(offset)
        .limit(PAGE_SIZE)
        .all()
    )
    has_more = (offset + len(items)) < total
    return items, total, has_more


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
    db: Session = Depends(_db),
):
    items, total, has_more = _query_jobs(db, q, category, location, source, remote, saved_only, page)
    sources = db.query(JobSourceConfig).order_by(JobSourceConfig.display_name.asc()).all()
    ctx = {
        "active_nav": "jobs",
        "jobs": items,
        "total": total,
        "has_more": has_more,
        "page": page,
        "q": q,
        "category": category or "All",
        "location": location,
        "source": source,
        "remote": remote,
        "saved_only": saved_only,
        "categories": ["All", *CATEGORIES],
        "sources": sources,
        "toast": None,
    }
    if request.headers.get("HX-Request") == "true" and request.headers.get("HX-Target") == "jobs-list":
        return request.app.state.templates.TemplateResponse(request=request, name="jobs/_list.html", context=ctx)
    return request.app.state.templates.TemplateResponse(request=request, name="jobs/index.html", context=ctx)


@router.post("/refresh", response_class=HTMLResponse)
async def refresh_feeds(request: Request, db: Session = Depends(_db)):
    secret_key = request.app.state.settings.app_secret_key
    report = await sync_all_sources(db, secret_key=secret_key)
    items, total, has_more = _query_jobs(db)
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
            "q": "",
            "category": "All",
            "location": "",
            "source": "",
            "remote": "",
            "saved_only": "",
            "toast": toast,
            "toast_kind": "success" if not report.errors else "warning",
        },
    )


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
