import copy
import html
import re

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy.orm import Session, joinedload

from app.auth import get_or_create_settings_row
from app.models import AIProviderConfig, Application, CVProfile, JobListing, utcnow
from app.schemas.cv import CVContent, cv_from_dict
from app.services.ai_client import AIProviderError, get_active_ai_config
from app.services.email_sender import EmailSendError, send_application_email
from app.services.pdf_generator import render_cv_pdf
from app.services.tailor import tailor_cv_for_job

router = APIRouter(prefix="/applications", tags=["applications"])

STAGES: list[tuple[str, str]] = [
    ("saved", "Saved"),
    ("tailored", "Tailored"),
    ("applied", "Applied"),
    ("interview", "Interview"),
    ("offer", "Offer"),
    ("rejected", "Rejected"),
]


def _db(request: Request):
    session = request.app.state.session_factory()
    try:
        yield session
    finally:
        session.close()


def _effective_cv(app_row: Application) -> CVContent:
    if app_row.tailored_cv_json:
        return cv_from_dict(app_row.tailored_cv_json)
    if app_row.base_cv and app_row.base_cv.content_json:
        return cv_from_dict(app_row.base_cv.content_json)
    return CVContent()


def _pdf_filename(app_row: Application) -> str:
    cv = _effective_cv(app_row)
    person = re.sub(r"[^a-zA-Z0-9]+", "_", cv.basics.full_name or "CV").strip("_")
    comp = re.sub(r"[^a-zA-Z0-9]+", "_", (app_row.job.company if app_row.job else "") or "Role").strip("_")
    return f"{person}_{comp}_CV.pdf"


def _tracker_context(db: Session, view: str = "kanban", status_filter: str = "") -> dict:
    q = (
        db.query(Application)
        .options(joinedload(Application.job), joinedload(Application.base_cv))
        .order_by(Application.updated_at.desc(), Application.id.desc())
    )
    all_apps = q.all()
    if status_filter and status_filter in {k for k, _ in STAGES}:
        filtered = [a for a in all_apps if a.status == status_filter]
    else:
        filtered = all_apps

    by_stage: dict[str, list[Application]] = {k: [] for k, _ in STAGES}
    for a in filtered:
        by_stage.setdefault(a.status, []).append(a)

    metrics = {
        "total": len(all_apps),
        "applied": sum(1 for a in all_apps if a.status in {"applied", "interview", "offer", "rejected"}),
        "interviews": sum(1 for a in all_apps if a.status == "interview"),
        "offers": sum(1 for a in all_apps if a.status == "offer"),
    }
    return {
        "active_nav": "applications",
        "view": "table" if view == "table" else "kanban",
        "status_filter": status_filter,
        "stages": STAGES,
        "by_stage": by_stage,
        "applications": filtered,
        "metrics": metrics,
        "toast": None,
    }


@router.get("", response_class=HTMLResponse)
def tracker_page(
    request: Request,
    view: str = "kanban",
    status: str = "",
    db: Session = Depends(_db),
):
    ctx = _tracker_context(db, view=view, status_filter=status)
    if request.headers.get("HX-Request") == "true" and request.headers.get("HX-Target") == "tracker-view":
        tpl = "applications/_table.html" if ctx["view"] == "table" else "applications/_kanban.html"
        return request.app.state.templates.TemplateResponse(request=request, name=tpl, context=ctx)
    return request.app.state.templates.TemplateResponse(request=request, name="applications/index.html", context=ctx)


@router.post("/{app_id}/status", response_class=HTMLResponse)
def update_application_status(
    request: Request,
    app_id: int,
    status: str = Form(...),
    view: str = Form("kanban"),
    db: Session = Depends(_db),
):
    valid_keys = {k for k, _ in STAGES}
    if status not in valid_keys:
        raise HTTPException(status_code=400, detail="Invalid stage")
    app_row = db.query(Application).filter_by(id=app_id).first()
    if not app_row:
        raise HTTPException(status_code=404, detail="Application not found")
    app_row.status = status
    if status == "applied" and app_row.applied_at is None:
        app_row.applied_at = utcnow()
    db.commit()

    ctx = _tracker_context(db, view=view)
    ctx["toast"] = f"Moved to {status.title()}."
    ctx["oob_metrics"] = True
    tpl = "applications/_table.html" if ctx["view"] == "table" else "applications/_kanban.html"
    return request.app.state.templates.TemplateResponse(request=request, name=tpl, context=ctx)


@router.post("/{app_id}/notes", response_class=HTMLResponse)
def update_application_notes(app_id: int, notes: str = Form(""), db: Session = Depends(_db)):
    app_row = db.query(Application).filter_by(id=app_id).first()
    if not app_row:
        raise HTTPException(status_code=404, detail="Application not found")
    app_row.notes = notes.strip()
    db.commit()
    return HTMLResponse('<span class="badge badge-success">Saved</span>')


@router.delete("/{app_id}", response_class=HTMLResponse)
def delete_application(request: Request, app_id: int, view: str = "kanban", db: Session = Depends(_db)):
    app_row = db.query(Application).filter_by(id=app_id).first()
    if app_row:
        db.delete(app_row)
        db.commit()
    ctx = _tracker_context(db, view=view)
    ctx["toast"] = "Application removed."
    ctx["oob_metrics"] = True
    tpl = "applications/_table.html" if ctx["view"] == "table" else "applications/_kanban.html"
    return request.app.state.templates.TemplateResponse(request=request, name=tpl, context=ctx)


@router.post("/tailor")
async def tailor_and_apply(
    request: Request,
    job_id: int = Form(...),
    base_cv_id: int = Form(...),
    provider_id: str = Form(""),
    db: Session = Depends(_db),
):
    job = db.query(JobListing).filter_by(id=job_id).first()
    cv_row = db.query(CVProfile).filter_by(id=base_cv_id).first()
    if not job or not cv_row:
        raise HTTPException(status_code=404, detail="Job or Base CV not found")

    pid = int(provider_id) if provider_id.strip().isdigit() else None
    try:
        provider_row, ai_cfg = get_active_ai_config(db, request.app.state.settings.app_secret_key, provider_id=pid)
        result = await tailor_cv_for_job(cv_from_dict(cv_row.content_json), job, ai_cfg)
    except AIProviderError as exc:
        safe_err = html.escape(str(exc), quote=True)
        return HTMLResponse(
            f'<div class="alert-error" style="margin:24px;"><strong>AI Tailoring Error:</strong> {safe_err} '
            f'<br><a href="/settings" style="text-decoration:underline;">Check AI Connections</a> or '
            f'<a href="/jobs" style="text-decoration:underline;">Return to Jobs</a></div>',
            status_code=502,
        )

    existing = db.query(Application).filter_by(job_id=job.id).first()
    if existing is None:
        existing = Application(job_id=job.id, status="tailored")
        db.add(existing)

    existing.base_cv_id = cv_row.id
    existing.ai_provider_name = provider_row.name
    existing.ai_model_name = provider_row.model_name
    if existing.status in {"saved", "tailored"}:
        existing.status = "tailored"
    existing.match_score = result.match_score
    existing.missing_keywords_json = result.missing_keywords
    existing.tailored_cv_json = result.tailored_cv.model_dump()
    existing.diff_items_json = [d.model_dump() for d in result.diff_items]
    existing.cover_letter_text = result.cover_letter
    existing.screening_qa_json = [q.model_dump() for q in result.screening_qa]
    db.commit()
    db.refresh(existing)
    return RedirectResponse(url=f"/applications/{existing.id}", status_code=303)


@router.post("/apply-base")
def apply_with_base_cv(
    job_id: int = Form(...),
    base_cv_id: int = Form(...),
    db: Session = Depends(_db),
):
    job = db.query(JobListing).filter_by(id=job_id).first()
    cv_row = db.query(CVProfile).filter_by(id=base_cv_id).first()
    if not job or not cv_row:
        raise HTTPException(status_code=404, detail="Job or Base CV not found")

    existing = db.query(Application).filter_by(job_id=job.id).first()
    if existing is None:
        existing = Application(job_id=job.id, status="saved")
        db.add(existing)

    existing.base_cv_id = cv_row.id
    existing.tailored_cv_json = copy.deepcopy(cv_row.content_json or {})
    existing.diff_items_json = []
    existing.ai_provider_name = None
    existing.ai_model_name = None
    existing.match_score = None
    existing.missing_keywords_json = None
    existing.cover_letter_text = None
    existing.screening_qa_json = None
    db.commit()
    db.refresh(existing)
    return RedirectResponse(url=f"/applications/{existing.id}", status_code=303)


@router.get("/{app_id}", response_class=HTMLResponse)
def application_detail(request: Request, app_id: int, db: Session = Depends(_db)):
    app_row = (
        db.query(Application)
        .options(joinedload(Application.job), joinedload(Application.base_cv))
        .filter_by(id=app_id)
        .first()
    )
    if not app_row:
        raise HTTPException(status_code=404, detail="Application not found")
    cvs = db.query(CVProfile).order_by(CVProfile.is_global_default.desc()).all()
    providers = db.query(AIProviderConfig).filter_by(is_enabled=True).all()
    user_settings = get_or_create_settings_row(db)
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="applications/detail.html",
        context={
            "active_nav": "applications",
            "app_row": app_row,
            "cv": _effective_cv(app_row),
            "cvs": cvs,
            "providers": providers,
            "stages": STAGES,
            "smtp_ready": bool(user_settings.smtp_host and user_settings.smtp_from_email),
        },
    )


@router.post("/{app_id}/edit-tailored", response_class=HTMLResponse)
def edit_tailored_content(
    request: Request,
    app_id: int,
    summary: str = Form(""),
    cover_letter_text: str = Form(""),
    pdf_template: str = Form("classic_ats"),
    notes: str = Form(""),
    db: Session = Depends(_db),
):
    app_row = db.query(Application).options(joinedload(Application.base_cv)).filter_by(id=app_id).first()
    if not app_row:
        raise HTTPException(status_code=404, detail="Application not found")
    cv_data = copy.deepcopy(app_row.tailored_cv_json or (app_row.base_cv.content_json if app_row.base_cv else {}))
    cv_data["summary"] = summary.strip()
    app_row.tailored_cv_json = cv_data
    app_row.cover_letter_text = cover_letter_text
    app_row.pdf_template = pdf_template if pdf_template in {"classic_ats", "modern_clean"} else "classic_ats"
    app_row.notes = notes
    db.commit()
    preview_html = request.app.state.templates.get_template("cvs/_preview.html").render(
        cv=_effective_cv(app_row),
        template=app_row.pdf_template,
    )
    return HTMLResponse(
        '<div id="toast-container" hx-swap-oob="beforeend"><div class="toast toast-success">Saved edits to tailored packet.</div></div>'
        f'<div id="app-cv-preview" hx-swap-oob="innerHTML">{preview_html}</div>'
        '<span class="badge badge-success">Saved</span>'
    )


@router.post("/{app_id}/revert/{diff_id}", response_class=HTMLResponse)
def revert_diff_item(request: Request, app_id: int, diff_id: str, db: Session = Depends(_db)):
    app_row = db.query(Application).options(joinedload(Application.base_cv)).filter_by(id=app_id).first()
    if not app_row:
        raise HTTPException(status_code=404, detail="Application not found")
    diffs = list(app_row.diff_items_json or [])
    target = next((d for d in diffs if d.get("id") == diff_id), None)
    if target is None:
        raise HTTPException(status_code=404, detail="Diff item not found")

    cv_data = copy.deepcopy(app_row.tailored_cv_json or {})
    sec = target.get("section")
    before_text = str(target.get("before") or "")
    if sec == "summary":
        cv_data["summary"] = before_text
    elif sec == "experience":
        tid = target.get("target_id")
        bidx = target.get("bullet_index")
        for exp in cv_data.get("experience", []):
            if exp.get("id") == tid and bidx is not None and 0 <= bidx < len(exp.get("bullets", [])):
                exp["bullets"][bidx] = before_text
    elif sec == "skills":
        if app_row.base_cv and app_row.base_cv.content_json:
            cv_data["skills"] = copy.deepcopy(app_row.base_cv.content_json.get("skills", []))
    elif sec == "project":
        tid = target.get("target_id")
        bidx = target.get("bullet_index")
        for proj in cv_data.get("projects", []):
            if proj.get("id") == tid and bidx is not None and 0 <= bidx < len(proj.get("bullets", [])):
                proj["bullets"][bidx] = before_text

    app_row.tailored_cv_json = cv_data
    app_row.diff_items_json = [d for d in diffs if d.get("id") != diff_id]
    db.commit()
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="applications/_diff.html",
        context={
            "app_row": app_row,
            "cv": _effective_cv(app_row),
            "oob_preview": True,
            "oob_summary": sec == "summary",
            "toast": "Reverted change back to base CV.",
        },
    )


@router.get("/{app_id}/preview", response_class=HTMLResponse)
def preview_application_cv(request: Request, app_id: int, template: str | None = None, db: Session = Depends(_db)):
    app_row = db.query(Application).options(joinedload(Application.base_cv)).filter_by(id=app_id).first()
    if not app_row:
        raise HTTPException(status_code=404, detail="Application not found")
    tpl = template or app_row.pdf_template or "classic_ats"
    if template in {"classic_ats", "modern_clean"}:
        app_row.pdf_template = template
        db.commit()
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="cvs/_preview.html",
        context={"cv": _effective_cv(app_row), "template": tpl},
    )


@router.get("/{app_id}/pdf")
def download_application_pdf(app_id: int, template: str | None = None, db: Session = Depends(_db)):
    app_row = (
        db.query(Application)
        .options(joinedload(Application.job), joinedload(Application.base_cv))
        .filter_by(id=app_id)
        .first()
    )
    if not app_row:
        raise HTTPException(status_code=404, detail="Application not found")
    tpl = template or app_row.pdf_template or "classic_ats"
    pdf_bytes = render_cv_pdf(_effective_cv(app_row), template=tpl)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{_pdf_filename(app_row)}"'},
    )


@router.post("/{app_id}/mark-applied", response_class=HTMLResponse)
def mark_applied(app_id: int, db: Session = Depends(_db)):
    app_row = db.query(Application).filter_by(id=app_id).first()
    if not app_row:
        raise HTTPException(status_code=404, detail="Application not found")
    app_row.status = "applied"
    if app_row.applied_at is None:
        app_row.applied_at = utcnow()
    db.commit()
    return HTMLResponse(
        '<span class="badge badge-success">Applied ✓</span>'
        '<div id="toast-container" hx-swap-oob="beforeend"><div class="toast toast-success">Marked as Applied!</div></div>'
    )


@router.get("/{app_id}/email-modal", response_class=HTMLResponse)
def email_modal(request: Request, app_id: int, db: Session = Depends(_db)):
    app_row = (
        db.query(Application)
        .options(joinedload(Application.job), joinedload(Application.base_cv))
        .filter_by(id=app_id)
        .first()
    )
    if not app_row:
        raise HTTPException(status_code=404, detail="Application not found")
    user_settings = get_or_create_settings_row(db)
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="applications/_email_modal.html",
        context={
            "app_row": app_row,
            "smtp_ready": bool(user_settings.smtp_host and user_settings.smtp_from_email),
            "default_subject": f"Application: {app_row.job.title} — {_effective_cv(app_row).basics.full_name}",
            "pdf_name": _pdf_filename(app_row),
        },
    )


@router.post("/{app_id}/send-email", response_class=HTMLResponse)
async def send_email_application(
    request: Request,
    app_id: int,
    to_email: str = Form(...),
    subject: str = Form(...),
    body: str = Form(...),
    db: Session = Depends(_db),
):
    app_row = (
        db.query(Application)
        .options(joinedload(Application.job), joinedload(Application.base_cv))
        .filter_by(id=app_id)
        .first()
    )
    if not app_row:
        raise HTTPException(status_code=404, detail="Application not found")
    user_settings = get_or_create_settings_row(db)
    pdf_bytes = render_cv_pdf(_effective_cv(app_row), template=app_row.pdf_template or "classic_ats")
    try:
        await send_application_email(
            settings_row=user_settings,
            secret_key=request.app.state.settings.app_secret_key,
            to_email=to_email,
            subject=subject,
            body=body,
            pdf_bytes=pdf_bytes,
            pdf_filename=_pdf_filename(app_row),
        )
    except EmailSendError as exc:
        safe = html.escape(str(exc), quote=True)
        return HTMLResponse(f'<div class="alert-error">{safe}</div>', status_code=400)

    app_row.status = "applied"
    if app_row.applied_at is None:
        app_row.applied_at = utcnow()
    db.commit()
    return HTMLResponse(
        '<div class="alert-success">Application email sent with tailored PDF attached! Status updated to Applied.</div>'
    )
