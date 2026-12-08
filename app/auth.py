from urllib.parse import quote

from fastapi import Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session
from starlette.middleware.base import BaseHTTPMiddleware

from app.config import Settings
from app.models import UserSettings
from app.security import hash_password, verify_session_token

SESSION_COOKIE_NAME = "applify_session"
PUBLIC_PATHS = {"/health", "/login", "/setup", "/logout"}


def get_or_create_settings_row(session: Session) -> UserSettings:
    row = session.query(UserSettings).filter_by(id=1).first()
    if row is None:
        row = UserSettings(id=1)
        session.add(row)
        session.commit()
        session.refresh(row)
    return row


def is_initialized(session: Session) -> bool:
    row = session.query(UserSettings).filter_by(id=1).first()
    return bool(row and row.password_hash)


def ensure_owner_password_seeded(session: Session, settings: Settings) -> None:
    row = get_or_create_settings_row(session)
    if settings.applify_password:
        if not row.password_hash or settings.force_reset_password:
            row.password_hash = hash_password(settings.applify_password)
            session.commit()


def is_authenticated(request: Request) -> bool:
    settings: Settings = request.app.state.settings
    if settings.disable_auth:
        return True
    token = request.cookies.get(SESSION_COOKIE_NAME, "")
    return verify_session_token(token, settings.app_secret_key)


class AuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if path in PUBLIC_PATHS or path.startswith("/static/"):
            return await call_next(request)

        settings: Settings = request.app.state.settings
        if settings.disable_auth:
            return await call_next(request)

        with request.app.state.session_factory() as session:
            initialized = is_initialized(session)

        if not initialized:
            target = "/setup"
        elif is_authenticated(request):
            return await call_next(request)
        else:
            if path == "/jobs/capture":
                full_next = path + (f"?{request.url.query}" if request.url.query else "")
                target = f"/login?next={quote(full_next, safe='')}"
            else:
                target = "/login"

        if request.headers.get("HX-Request") == "true":
            return HTMLResponse(status_code=401, content="", headers={"HX-Redirect": target})
        return RedirectResponse(url=target, status_code=303)
