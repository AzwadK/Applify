from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.auth import SESSION_COOKIE_NAME, get_or_create_settings_row, is_authenticated, is_initialized
from app.security import create_session_token, hash_password, verify_password

router = APIRouter()


def _set_session_cookie(response: RedirectResponse, request: Request) -> RedirectResponse:
    settings = request.app.state.settings
    token = create_session_token(settings.app_secret_key)
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        secure=settings.is_production,
        max_age=60 * 60 * 24 * 7,
    )
    return response


@router.get("/setup", response_class=HTMLResponse)
def setup_page(request: Request):
    with request.app.state.session_factory() as session:
        if is_initialized(session):
            target = "/jobs" if is_authenticated(request) else "/login"
            return RedirectResponse(url=target, status_code=303)
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="auth/setup.html",
        context={"error": None},
    )


@router.post("/setup", response_class=HTMLResponse)
def setup_submit(
    request: Request,
    password: str = Form(...),
    confirm_password: str = Form(...),
):
    with request.app.state.session_factory() as session:
        if is_initialized(session):
            return RedirectResponse(url="/login", status_code=303)
        if len(password.strip()) < 6:
            return request.app.state.templates.TemplateResponse(
                request=request,
                name="auth/setup.html",
                context={"error": "Password must be at least 6 characters."},
                status_code=400,
            )
        if password != confirm_password:
            return request.app.state.templates.TemplateResponse(
                request=request,
                name="auth/setup.html",
                context={"error": "Passwords do not match."},
                status_code=400,
            )
        row = get_or_create_settings_row(session)
        row.password_hash = hash_password(password)
        session.commit()

    resp = RedirectResponse(url="/jobs", status_code=303)
    return _set_session_cookie(resp, request)


def _safe_next_url(next_url: str | None) -> str:
    cleaned = (next_url or "").strip()
    if cleaned.startswith("/") and not cleaned.startswith("//") and "\\" not in cleaned:
        return cleaned
    return "/jobs"


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, next: str = ""):
    with request.app.state.session_factory() as session:
        if not is_initialized(session):
            return RedirectResponse(url="/setup", status_code=303)
    if is_authenticated(request):
        return RedirectResponse(url=_safe_next_url(next), status_code=303)
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="auth/login.html",
        context={"error": None, "next_url": _safe_next_url(next) if next else ""},
    )


@router.post("/login", response_class=HTMLResponse)
def login_submit(request: Request, password: str = Form(...), next: str = Form("")):
    with request.app.state.session_factory() as session:
        if not is_initialized(session):
            return RedirectResponse(url="/setup", status_code=303)
        row = get_or_create_settings_row(session)
        valid = bool(row.password_hash and verify_password(password, row.password_hash))

    if not valid:
        return request.app.state.templates.TemplateResponse(
            request=request,
            name="auth/login.html",
            context={"error": "Incorrect password.", "next_url": _safe_next_url(next) if next else ""},
            status_code=401,
        )
    resp = RedirectResponse(url=_safe_next_url(next), status_code=303)
    return _set_session_cookie(resp, request)


@router.post("/logout")
def logout():
    resp = RedirectResponse(url="/login", status_code=303)
    resp.delete_cookie(SESSION_COOKIE_NAME)
    return resp
