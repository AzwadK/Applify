import re
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from app.models import CVProfile
from app.schemas.cv import (
    CVBasics,
    CVContent,
    CVLink,
    CertificationItem,
    EducationItem,
    ExperienceItem,
    ProjectItem,
    SkillGroup,
    cv_from_dict,
)
from app.services.ai_client import AIProviderError, get_active_ai_config
from app.services.categories import CATEGORIES
from app.services.cv_importer import extract_text_from_upload, parse_cv_text
from app.services.pdf_generator import render_cv_pdf

router = APIRouter(prefix="/cvs", tags=["cvs"])


def _db(request: Request):
    session = request.app.state.session_factory()
    try:
        yield session
    finally:
        session.close()


def _parse_links_text(raw: str) -> list[CVLink]:
    links: list[CVLink] = []
    for line in (raw or "").splitlines():
        line = line.strip()
        if not line:
            continue
        if "|" in line:
            label, url = [p.strip() for p in line.split("|", 1)]
            links.append(CVLink(label=label, url=url))
        else:
            links.append(CVLink(label="", url=line))
    return links


def _parse_skills_text(raw: str) -> list[SkillGroup]:
    groups: list[SkillGroup] = []
    for line in (raw or "").splitlines():
        line = line.strip()
        if not line:
            continue
        if ":" in line:
            cat, items_str = line.split(":", 1)
            items = [i.strip() for i in items_str.split(",") if i.strip()]
            groups.append(SkillGroup(category=cat.strip() or "Skills", items=items))
        else:
            items = [i.strip() for i in line.split(",") if i.strip()]
            if items:
                groups.append(SkillGroup(category="Skills", items=items))
    return groups


def _safe_filename(title: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", (title or "CV").strip()).strip("_")
    return f"{slug or 'CV'}.pdf"


async def _build_cv_from_form(request: Request) -> tuple[dict, CVContent]:
    form = await request.form()
    title = str(form.get("title", "")).strip() or "Untitled CV"
    category = str(form.get("category", "Software Engineering")).strip() or "Software Engineering"
    is_default_cat = bool(form.get("is_default_for_category"))
    is_global_default = bool(form.get("is_global_default"))

    basics = CVBasics(
        full_name=str(form.get("full_name", "")).strip(),
        headline=str(form.get("headline", "")).strip(),
        email=str(form.get("email", "")).strip(),
        phone=str(form.get("phone", "")).strip(),
        location=str(form.get("location", "")).strip(),
        links=_parse_links_text(str(form.get("links_text", ""))),
    )
    summary = str(form.get("summary", "")).strip()
    skills = _parse_skills_text(str(form.get("skills_text", "")))

    exp_companies = form.getlist("exp_company")
    exp_roles = form.getlist("exp_role")
    exp_locs = form.getlist("exp_location")
    exp_starts = form.getlist("exp_start")
    exp_ends = form.getlist("exp_end")
    exp_bullets_list = form.getlist("exp_bullets")
    exp_ids = form.getlist("exp_id")
    experience: list[ExperienceItem] = []
    for idx in range(max(len(exp_companies), len(exp_roles), 0)):
        comp = str(exp_companies[idx]).strip() if idx < len(exp_companies) else ""
        role = str(exp_roles[idx]).strip() if idx < len(exp_roles) else ""
        bullets_raw = str(exp_bullets_list[idx]) if idx < len(exp_bullets_list) else ""
        bullets = [b.strip().lstrip("•-* ").strip() for b in bullets_raw.splitlines() if b.strip()]
        if not (comp or role or bullets):
            continue
        eid = str(exp_ids[idx]).strip() if idx < len(exp_ids) and str(exp_ids[idx]).strip() else f"exp-{uuid4().hex[:8]}"
        end_val = str(exp_ends[idx]).strip() if idx < len(exp_ends) else ""
        experience.append(
            ExperienceItem(
                id=eid,
                company=comp,
                role=role,
                location=str(exp_locs[idx]).strip() if idx < len(exp_locs) else "",
                start_date=str(exp_starts[idx]).strip() if idx < len(exp_starts) else "",
                end_date=end_val,
                is_current=end_val.lower() in {"present", "current", "now"},
                bullets=bullets,
            )
        )

    proj_names = form.getlist("proj_name")
    proj_urls = form.getlist("proj_url")
    proj_techs = form.getlist("proj_tech")
    proj_bullets_list = form.getlist("proj_bullets")
    proj_ids = form.getlist("proj_id")
    projects: list[ProjectItem] = []
    for idx in range(len(proj_names)):
        name = str(proj_names[idx]).strip()
        bullets_raw = str(proj_bullets_list[idx]) if idx < len(proj_bullets_list) else ""
        bullets = [b.strip().lstrip("•-* ").strip() for b in bullets_raw.splitlines() if b.strip()]
        if not (name or bullets):
            continue
        pid = str(proj_ids[idx]).strip() if idx < len(proj_ids) and str(proj_ids[idx]).strip() else f"proj-{uuid4().hex[:8]}"
        tech_raw = str(proj_techs[idx]) if idx < len(proj_techs) else ""
        projects.append(
            ProjectItem(
                id=pid,
                name=name,
                url=str(proj_urls[idx]).strip() if idx < len(proj_urls) else "",
                tech_stack=[t.strip() for t in tech_raw.split(",") if t.strip()],
                bullets=bullets,
            )
        )

    edu_schools = form.getlist("edu_school")
    edu_degrees = form.getlist("edu_degree")
    edu_fields = form.getlist("edu_field")
    edu_starts = form.getlist("edu_start")
    edu_ends = form.getlist("edu_end")
    edu_details = form.getlist("edu_details")
    education: list[EducationItem] = []
    for idx in range(len(edu_schools)):
        school = str(edu_schools[idx]).strip()
        degree = str(edu_degrees[idx]).strip() if idx < len(edu_degrees) else ""
        if not (school or degree):
            continue
        education.append(
            EducationItem(
                school=school,
                degree=degree,
                field=str(edu_fields[idx]).strip() if idx < len(edu_fields) else "",
                start_date=str(edu_starts[idx]).strip() if idx < len(edu_starts) else "",
                end_date=str(edu_ends[idx]).strip() if idx < len(edu_ends) else "",
                details=str(edu_details[idx]).strip() if idx < len(edu_details) else "",
            )
        )

    cert_names = form.getlist("cert_name")
    cert_issuers = form.getlist("cert_issuer")
    cert_dates = form.getlist("cert_date")
    certifications: list[CertificationItem] = []
    for idx in range(len(cert_names)):
        cname = str(cert_names[idx]).strip()
        if not cname:
            continue
        certifications.append(
            CertificationItem(
                name=cname,
                issuer=str(cert_issuers[idx]).strip() if idx < len(cert_issuers) else "",
                date=str(cert_dates[idx]).strip() if idx < len(cert_dates) else "",
            )
        )

    meta = {
        "title": title,
        "category": category,
        "is_default_for_category": is_default_cat,
        "is_global_default": is_global_default,
    }
    return meta, CVContent(
        basics=basics,
        summary=summary,
        skills=skills,
        experience=experience,
        projects=projects,
        education=education,
        certifications=certifications,
    )


def _apply_defaults(db: Session, category: str, is_default_cat: bool, is_global_default: bool, exclude_id: int | None = None):
    if is_default_cat:
        q = db.query(CVProfile).filter(CVProfile.category == category)
        if exclude_id is not None:
            q = q.filter(CVProfile.id != exclude_id)
        q.update({CVProfile.is_default_for_category: False})
    if is_global_default:
        q = db.query(CVProfile)
        if exclude_id is not None:
            q = q.filter(CVProfile.id != exclude_id)
        q.update({CVProfile.is_global_default: False})


@router.get("", response_class=HTMLResponse)
def list_cvs(request: Request, db: Session = Depends(_db)):
    cvs = db.query(CVProfile).order_by(CVProfile.is_global_default.desc(), CVProfile.updated_at.desc()).all()
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="cvs/index.html",
        context={
            "active_nav": "cvs",
            "cvs": cvs,
            "categories": CATEGORIES,
        },
    )


@router.get("/new", response_class=HTMLResponse)
def new_cv_page(request: Request):
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="cvs/editor.html",
        context={
            "active_nav": "cvs",
            "cv_row": None,
            "cv": CVContent(),
            "categories": CATEGORIES,
            "action_url": "/cvs/new",
            "notice": None,
        },
    )


@router.post("/new")
async def create_cv(request: Request, db: Session = Depends(_db)):
    meta, content = await _build_cv_from_form(request)
    is_first = db.query(CVProfile).count() == 0
    is_global = meta["is_global_default"] or is_first
    is_cat_def = meta["is_default_for_category"] or is_first
    _apply_defaults(db, meta["category"], is_cat_def, is_global)
    row = CVProfile(
        title=meta["title"],
        category=meta["category"],
        is_default_for_category=is_cat_def,
        is_global_default=is_global,
        content_json=content.model_dump(),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return RedirectResponse(url=f"/cvs/{row.id}/edit", status_code=303)


@router.post("/import", response_class=HTMLResponse)
async def import_cv(
    request: Request,
    title: str = Form("Imported CV"),
    category: str = Form("Software Engineering"),
    pasted_text: str = Form(""),
    cv_file: UploadFile | None = File(None),
    db: Session = Depends(_db),
):
    raw_text = pasted_text.strip()
    if cv_file and cv_file.filename:
        data = await cv_file.read()
        if data:
            raw_text = extract_text_from_upload(cv_file.filename, data)

    ai_config = None
    notice = "Imported! Review and refine the structured fields below."
    try:
        _, ai_config = get_active_ai_config(db, request.app.state.settings.app_secret_key)
    except AIProviderError:
        notice = "Imported with basic parser (connect an AI provider in Settings for automatic full structured parsing)."

    parsed = await parse_cv_text(raw_text, ai_config=ai_config)
    is_first = db.query(CVProfile).count() == 0
    row = CVProfile(
        title=title.strip() or "Imported CV",
        category=category.strip() or "Software Engineering",
        is_default_for_category=is_first,
        is_global_default=is_first,
        content_json=parsed.model_dump(),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="cvs/editor.html",
        context={
            "active_nav": "cvs",
            "cv_row": row,
            "cv": parsed,
            "categories": CATEGORIES,
            "action_url": f"/cvs/{row.id}/edit",
            "notice": notice,
        },
    )


@router.get("/{cv_id}/edit", response_class=HTMLResponse)
def edit_cv_page(request: Request, cv_id: int, db: Session = Depends(_db)):
    row = db.query(CVProfile).filter_by(id=cv_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="CV not found")
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="cvs/editor.html",
        context={
            "active_nav": "cvs",
            "cv_row": row,
            "cv": cv_from_dict(row.content_json),
            "categories": CATEGORIES,
            "action_url": f"/cvs/{row.id}/edit",
            "notice": None,
        },
    )


@router.post("/{cv_id}/edit", response_class=HTMLResponse)
async def update_cv(request: Request, cv_id: int, db: Session = Depends(_db)):
    row = db.query(CVProfile).filter_by(id=cv_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="CV not found")
    meta, content = await _build_cv_from_form(request)
    _apply_defaults(db, meta["category"], meta["is_default_for_category"], meta["is_global_default"], exclude_id=cv_id)
    row.title = meta["title"]
    row.category = meta["category"]
    row.is_default_for_category = meta["is_default_for_category"]
    row.is_global_default = meta["is_global_default"]
    row.content_json = content.model_dump()
    db.commit()
    db.refresh(row)
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="cvs/editor.html",
        context={
            "active_nav": "cvs",
            "cv_row": row,
            "cv": content,
            "categories": CATEGORIES,
            "action_url": f"/cvs/{row.id}/edit",
            "notice": "CV saved successfully.",
        },
    )


@router.post("/{cv_id}/duplicate")
def duplicate_cv(cv_id: int, db: Session = Depends(_db)):
    row = db.query(CVProfile).filter_by(id=cv_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="CV not found")
    copy_row = CVProfile(
        title=f"{row.title[:150]} (Copy)"[:160],
        category=row.category,
        is_default_for_category=False,
        is_global_default=False,
        content_json=dict(row.content_json or {}),
    )
    db.add(copy_row)
    db.commit()
    return RedirectResponse(url="/cvs", status_code=303)


@router.delete("/{cv_id}", response_class=HTMLResponse)
def delete_cv(cv_id: int, db: Session = Depends(_db)):
    row = db.query(CVProfile).filter_by(id=cv_id).first()
    if row:
        db.delete(row)
        db.commit()
    return HTMLResponse("", headers={"HX-Redirect": "/cvs"})


@router.get("/{cv_id}/preview", response_class=HTMLResponse)
def preview_cv(request: Request, cv_id: int, template: str = "classic_ats", db: Session = Depends(_db)):
    row = db.query(CVProfile).filter_by(id=cv_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="CV not found")
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="cvs/_preview.html",
        context={"cv": cv_from_dict(row.content_json), "template": template},
    )


@router.get("/{cv_id}/pdf")
def download_cv_pdf(cv_id: int, template: str = "classic_ats", db: Session = Depends(_db)):
    row = db.query(CVProfile).filter_by(id=cv_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="CV not found")
    pdf_bytes = render_cv_pdf(cv_from_dict(row.content_json), template=template)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{_safe_filename(row.title)}"'},
    )
