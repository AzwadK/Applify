import html

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app.auth import get_or_create_settings_row
from app.models import AIProviderConfig, JobSourceConfig
from app.security import decrypt_secret, encrypt_secret, hash_password, mask_secret, verify_password
from app.services.ai_client import (
    PROVIDER_PRESETS,
    AIConfig,
    AIProviderError,
    list_models,
    test_connection,
)
from app.services.email_sender import EmailSendError, send_application_email

router = APIRouter(prefix="/settings", tags=["settings"])


def _db(request: Request):
    session = request.app.state.session_factory()
    try:
        yield session
    finally:
        session.close()


def _provider_view_models(session: Session, secret_key: str) -> list[dict]:
    rows = session.query(AIProviderConfig).order_by(AIProviderConfig.is_default.desc(), AIProviderConfig.id.asc()).all()
    items = []
    for r in rows:
        raw_key = decrypt_secret(r.encrypted_api_key or "", secret_key)
        items.append(
            {
                "id": r.id,
                "name": r.name,
                "provider_type": r.provider_type,
                "provider_label": PROVIDER_PRESETS.get(r.provider_type, {}).get("label", r.provider_type),
                "base_url": r.base_url or PROVIDER_PRESETS.get(r.provider_type, {}).get("default_base_url", ""),
                "masked_key": mask_secret(raw_key) if raw_key else "",
                "has_key": bool(raw_key),
                "model_name": r.model_name,
                "is_default": r.is_default,
                "is_enabled": r.is_enabled,
            }
        )
    return items


def _source_view_models(session: Session, secret_key: str) -> list[dict]:
    rows = session.query(JobSourceConfig).order_by(JobSourceConfig.id.asc()).all()
    items = []
    for r in rows:
        raw_secret = decrypt_secret(r.encrypted_secret or "", secret_key)
        items.append(
            {
                "source_key": r.source_key,
                "display_name": r.display_name,
                "enabled": r.enabled,
                "config": r.config_json or {},
                "has_secret": bool(raw_secret),
                "masked_secret": mask_secret(raw_secret) if raw_secret else "",
                "last_synced_at": r.last_synced_at,
                "last_count": r.last_count,
                "last_error": r.last_error,
            }
        )
    return items


@router.get("", response_class=HTMLResponse)
def settings_page(request: Request, db: Session = Depends(_db)):
    secret_key = request.app.state.settings.app_secret_key
    user_settings = get_or_create_settings_row(db)
    smtp_pass = decrypt_secret(user_settings.smtp_encrypted_password or "", secret_key)
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="settings/index.html",
        context={
            "active_nav": "settings",
            "presets": PROVIDER_PRESETS,
            "providers": _provider_view_models(db, secret_key),
            "sources": _source_view_models(db, secret_key),
            "user_settings": user_settings,
            "smtp_masked_password": mask_secret(smtp_pass) if smtp_pass else "",
            "toast": None,
        },
    )


@router.post("/providers", response_class=HTMLResponse)
def create_provider(
    request: Request,
    name: str = Form(...),
    provider_type: str = Form(...),
    base_url: str = Form(""),
    api_key: str = Form(""),
    model_name: str = Form(...),
    is_default: str | None = Form(None),
    db: Session = Depends(_db),
):
    secret_key = request.app.state.settings.app_secret_key
    make_default = bool(is_default) or db.query(AIProviderConfig).count() == 0
    if make_default:
        db.query(AIProviderConfig).update({AIProviderConfig.is_default: False})
    preset = PROVIDER_PRESETS.get(provider_type, {})
    row = AIProviderConfig(
        name=name.strip(),
        provider_type=provider_type.strip(),
        base_url=base_url.strip() or preset.get("default_base_url", ""),
        encrypted_api_key=encrypt_secret(api_key.strip(), secret_key) if api_key.strip() else "",
        model_name=model_name.strip() or preset.get("default_model", ""),
        is_default=make_default,
        is_enabled=True,
    )
    db.add(row)
    db.commit()
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="settings/_provider_list.html",
        context={
            "providers": _provider_view_models(db, secret_key),
            "presets": PROVIDER_PRESETS,
            "toast": f"Added AI provider '{row.name}'.",
            "toast_kind": "success",
        },
    )


@router.post("/providers/{provider_id}", response_class=HTMLResponse)
def update_provider(
    request: Request,
    provider_id: int,
    name: str = Form(...),
    provider_type: str = Form(...),
    base_url: str = Form(""),
    api_key: str = Form(""),
    model_name: str = Form(...),
    is_default: str | None = Form(None),
    db: Session = Depends(_db),
):
    secret_key = request.app.state.settings.app_secret_key
    row = db.query(AIProviderConfig).filter_by(id=provider_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Provider not found")
    if is_default:
        db.query(AIProviderConfig).update({AIProviderConfig.is_default: False})
        row.is_default = True
    row.name = name.strip()
    row.provider_type = provider_type.strip()
    row.base_url = base_url.strip() or PROVIDER_PRESETS.get(provider_type, {}).get("default_base_url", "")
    row.model_name = model_name.strip()
    if api_key.strip():
        row.encrypted_api_key = encrypt_secret(api_key.strip(), secret_key)
    db.commit()
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="settings/_provider_list.html",
        context={
            "providers": _provider_view_models(db, secret_key),
            "presets": PROVIDER_PRESETS,
            "toast": f"Updated '{row.name}'.",
            "toast_kind": "success",
        },
    )


@router.post("/providers/{provider_id}/default", response_class=HTMLResponse)
def set_default_provider(request: Request, provider_id: int, db: Session = Depends(_db)):
    secret_key = request.app.state.settings.app_secret_key
    row = db.query(AIProviderConfig).filter_by(id=provider_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Provider not found")
    db.query(AIProviderConfig).update({AIProviderConfig.is_default: False})
    row.is_default = True
    db.commit()
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="settings/_provider_list.html",
        context={
            "providers": _provider_view_models(db, secret_key),
            "presets": PROVIDER_PRESETS,
            "toast": f"'{row.name}' is now your default AI.",
            "toast_kind": "success",
        },
    )


@router.delete("/providers/{provider_id}", response_class=HTMLResponse)
def delete_provider(request: Request, provider_id: int, db: Session = Depends(_db)):
    secret_key = request.app.state.settings.app_secret_key
    row = db.query(AIProviderConfig).filter_by(id=provider_id).first()
    if row:
        was_default = row.is_default
        db.delete(row)
        db.commit()
        if was_default:
            nxt = db.query(AIProviderConfig).first()
            if nxt:
                nxt.is_default = True
                db.commit()
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="settings/_provider_list.html",
        context={
            "providers": _provider_view_models(db, secret_key),
            "presets": PROVIDER_PRESETS,
            "toast": "Provider removed.",
            "toast_kind": "success",
        },
    )


@router.post("/providers/{provider_id}/test", response_class=HTMLResponse)
async def test_provider_endpoint(request: Request, provider_id: int, db: Session = Depends(_db)):
    secret_key = request.app.state.settings.app_secret_key
    row = db.query(AIProviderConfig).filter_by(id=provider_id).first()
    if not row:
        return HTMLResponse('<span class="badge badge-danger">Not found</span>', status_code=404)
    cfg = AIConfig(
        provider_type=row.provider_type,
        base_url=row.base_url,
        api_key=decrypt_secret(row.encrypted_api_key or "", secret_key),
        model_name=row.model_name,
    )
    ok, msg = await test_connection(cfg)
    cls = "badge-success" if ok else "badge-danger"
    safe = html.escape(msg, quote=True)
    return HTMLResponse(f'<span class="badge {cls}">{safe}</span>')


@router.post("/providers/{provider_id}/models", response_class=HTMLResponse)
async def fetch_provider_models(request: Request, provider_id: int, db: Session = Depends(_db)):
    secret_key = request.app.state.settings.app_secret_key
    row = db.query(AIProviderConfig).filter_by(id=provider_id).first()
    if not row:
        return HTMLResponse("", status_code=404)
    cfg = AIConfig(
        provider_type=row.provider_type,
        base_url=row.base_url,
        api_key=decrypt_secret(row.encrypted_api_key or "", secret_key),
        model_name=row.model_name,
    )
    try:
        models = await list_models(cfg)
        options = "".join(
            f'<option value="{html.escape(m, quote=True)}" {"selected" if m == row.model_name else ""}>{html.escape(m, quote=True)}</option>'
            for m in models[:60]
        )
        return HTMLResponse(
            f'<select class="input" name="model_name" style="margin-top:6px;">{options}</select>'
        )
    except AIProviderError as exc:
        safe = html.escape(str(exc), quote=True)
        return HTMLResponse(f'<span class="badge badge-danger">{safe}</span>')


@router.post("/sources/{source_key}", response_class=HTMLResponse)
def update_source(
    request: Request,
    source_key: str,
    enabled: str | None = Form(None),
    app_id: str = Form(""),
    api_secret: str = Form(""),
    countries: str = Form(""),
    country: str = Form(""),
    location: str = Form(""),
    query: str = Form(""),
    max_pages: int | None = Form(None),
    db: Session = Depends(_db),
):
    secret_key = request.app.state.settings.app_secret_key
    row = db.query(JobSourceConfig).filter_by(source_key=source_key).first()
    if not row:
        raise HTTPException(status_code=404, detail="Job source not found")
    row.enabled = bool(enabled)
    cfg = dict(row.config_json or {})
    if source_key == "adzuna":
        cfg["app_id"] = app_id.strip()
        cfg["countries"] = countries.strip() or "us,gb,de,ca"
        cfg["query"] = query.strip() or "software engineer"
        cfg["max_pages"] = max(1, min(3, max_pages or 1))
    elif source_key == "jsearch":
        cfg["query"] = query.strip() or "QA engineer in Bangladesh, Quality Assurance remote"
        cfg["country"] = country.strip().lower()[:5]
        cfg["max_pages"] = max(1, min(3, max_pages or 1))
    elif source_key == "serpapi":
        cfg["query"] = query.strip() or "QA engineer, SQA engineer"
        cfg["location"] = location.strip() or "Bangladesh"
        cfg["gl"] = (country.strip() or "bd").lower()[:5]
    elif source_key in {"arbeitnow", "themuse"} and max_pages is not None:
        cfg["max_pages"] = max(1, min(3, max_pages))
    row.config_json = cfg
    if api_secret.strip():
        row.encrypted_secret = encrypt_secret(api_secret.strip(), secret_key)
    db.commit()
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="settings/_sources_panel.html",
        context={
            "sources": _source_view_models(db, secret_key),
            "toast": f"Saved '{row.display_name}'.",
            "toast_kind": "success",
        },
    )


@router.post("/smtp", response_class=HTMLResponse)
def update_smtp(
    request: Request,
    smtp_host: str = Form(""),
    smtp_port: int = Form(587),
    smtp_use_tls: str | None = Form(None),
    smtp_username: str = Form(""),
    smtp_password: str = Form(""),
    smtp_from_email: str = Form(""),
    smtp_from_name: str = Form(""),
    db: Session = Depends(_db),
):
    secret_key = request.app.state.settings.app_secret_key
    row = get_or_create_settings_row(db)
    row.smtp_host = smtp_host.strip() or None
    row.smtp_port = int(smtp_port or 587)
    row.smtp_use_tls = bool(smtp_use_tls)
    row.smtp_username = smtp_username.strip() or None
    if smtp_password.strip():
        row.smtp_encrypted_password = encrypt_secret(smtp_password.strip(), secret_key)
    row.smtp_from_email = smtp_from_email.strip() or None
    row.smtp_from_name = smtp_from_name.strip() or None
    db.commit()
    return HTMLResponse('<div class="alert-success">SMTP settings saved (password encrypted).</div>')


@router.post("/smtp/test", response_class=HTMLResponse)
async def test_smtp(request: Request, db: Session = Depends(_db)):
    secret_key = request.app.state.settings.app_secret_key
    row = get_or_create_settings_row(db)
    if not row.smtp_from_email:
        return HTMLResponse('<div class="alert-error">Enter a From Email first.</div>')
    try:
        await send_application_email(
            row,
            secret_key,
            to_email=row.smtp_from_email,
            subject="Applify SMTP test",
            body="Your Applify SMTP connection is working!",
        )
        safe_email = html.escape(row.smtp_from_email, quote=True)
        return HTMLResponse(f'<div class="alert-success">Test email sent to {safe_email}.</div>')
    except EmailSendError as exc:
        safe = html.escape(str(exc), quote=True)
        return HTMLResponse(f'<div class="alert-error">{safe}</div>')


@router.post("/password", response_class=HTMLResponse)
def change_password(
    request: Request,
    current_password: str = Form(...),
    new_password: str = Form(...),
    confirm_password: str = Form(...),
    db: Session = Depends(_db),
):
    row = get_or_create_settings_row(db)
    if not row.password_hash or not verify_password(current_password, row.password_hash):
        return HTMLResponse('<div class="alert-error">Current password is incorrect.</div>', status_code=400)
    if len(new_password.strip()) < 6:
        return HTMLResponse('<div class="alert-error">New password must be at least 6 characters.</div>', status_code=400)
    if new_password != confirm_password:
        return HTMLResponse('<div class="alert-error">New passwords do not match.</div>', status_code=400)
    row.password_hash = hash_password(new_password)
    db.commit()
    return HTMLResponse('<div class="alert-success">Owner password updated.</div>')
