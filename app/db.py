from collections.abc import Generator
from pathlib import Path

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.models import Base, JobSourceConfig, UserSettings

DEFAULT_JOB_SOURCES: list[dict] = [
    {"source_key": "remoteok", "display_name": "RemoteOK", "enabled": True, "config_json": {"limit": 40}},
    {"source_key": "remotive", "display_name": "Remotive", "enabled": True, "config_json": {"limit": 40}},
    {"source_key": "arbeitnow", "display_name": "Arbeitnow (Europe & Intl)", "enabled": True, "config_json": {"max_pages": 2}},
    {"source_key": "jobicy", "display_name": "Jobicy", "enabled": True, "config_json": {"limit": 40}},
    {"source_key": "himalayas", "display_name": "Himalayas", "enabled": True, "config_json": {"limit": 40}},
    {"source_key": "themuse", "display_name": "The Muse", "enabled": True, "config_json": {"max_pages": 2}},
    {"source_key": "wwr", "display_name": "We Work Remotely (RSS)", "enabled": True, "config_json": {"limit": 40}},
    {
        "source_key": "adzuna",
        "display_name": "Adzuna (16+ Countries API)",
        "enabled": False,
        "config_json": {"app_id": "", "countries": "us,gb,de,ca", "query": "software engineer", "max_pages": 1},
    },
    {
        "source_key": "jsearch",
        "display_name": "JSearch / RapidAPI (LinkedIn, Indeed, Glassdoor)",
        "enabled": False,
        "config_json": {"query": "QA engineer in Bangladesh, Quality Assurance remote", "country": "bd", "max_pages": 1},
    },
    {
        "source_key": "serpapi",
        "display_name": "SerpApi — Google Jobs (LinkedIn BD & BDJobs)",
        "enabled": False,
        "config_json": {"query": "QA engineer, SQA engineer", "location": "Bangladesh", "gl": "bd"},
    },
]


def normalize_database_url(url: str) -> str:
    cleaned = url.strip()
    if cleaned.startswith("postgres://"):
        return "postgresql+psycopg://" + cleaned[len("postgres://") :]
    if cleaned.startswith("postgresql://") and "+psycopg" not in cleaned:
        return "postgresql+psycopg://" + cleaned[len("postgresql://") :]
    return cleaned


def create_db_engine(database_url: str) -> Engine:
    normalized = normalize_database_url(database_url)
    connect_args: dict = {}
    if normalized.startswith("sqlite:///"):
        raw_path = normalized[len("sqlite:///") :]
        if raw_path and raw_path != ":memory:":
            Path(raw_path).parent.mkdir(parents=True, exist_ok=True)
        connect_args["check_same_thread"] = False
    return create_engine(normalized, connect_args=connect_args, pool_pre_ping=True, future=True)


def seed_default_sources(session: Session) -> None:
    if session.query(UserSettings).filter_by(id=1).first() is None:
        session.add(UserSettings(id=1))
    existing = {row.source_key for row in session.query(JobSourceConfig.source_key).all()}
    for src in DEFAULT_JOB_SOURCES:
        if src["source_key"] not in existing:
            session.add(
                JobSourceConfig(
                    source_key=src["source_key"],
                    display_name=src["display_name"],
                    enabled=src["enabled"],
                    config_json=dict(src["config_json"]),
                )
            )
    session.commit()


def init_db(engine: Engine) -> None:
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    with SessionLocal() as session:
        seed_default_sources(session)


def make_session_dependency(session_factory: sessionmaker) -> Generator[Session, None, None]:
    db = session_factory()
    try:
        yield db
    finally:
        db.close()
