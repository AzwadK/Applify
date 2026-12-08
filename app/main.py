from collections.abc import Generator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from app.auth import AuthMiddleware, ensure_owner_password_seeded
from app.config import Settings, get_settings
from app.db import create_db_engine, init_db
from app.routers import applications as applications_router
from app.routers import auth as auth_router
from app.routers import cvs as cvs_router
from app.routers import jobs as jobs_router
from app.routers import settings as settings_router
from app.services.categories import recategorize_all_jobs

BASE_DIR = Path(__file__).resolve().parent


def get_db(request: Request) -> Generator[Session, None, None]:
    session = request.app.state.session_factory()
    try:
        yield session
    finally:
        session.close()


def create_app(database_url: str | None = None, settings: Settings | None = None) -> FastAPI:
    cfg = settings or get_settings()
    db_url = database_url or cfg.database_url
    engine = create_db_engine(db_url)
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        init_db(engine)
        with session_factory() as session:
            ensure_owner_password_seeded(session, cfg)
            recategorize_all_jobs(session)
        yield
        engine.dispose()

    app = FastAPI(title="Applify", lifespan=lifespan)
    app.state.settings = cfg
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.templates = templates

    app.add_middleware(AuthMiddleware)
    app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")

    @app.get("/health")
    def health():
        with session_factory() as session:
            session.execute(text("SELECT 1"))
        return JSONResponse({"status": "ok", "app": "applify"})

    @app.get("/")
    def root():
        return RedirectResponse(url="/jobs", status_code=303)

    app.include_router(auth_router.router)
    app.include_router(settings_router.router)
    app.include_router(cvs_router.router)
    app.include_router(jobs_router.router)
    app.include_router(applications_router.router)
    return app


app = create_app()
