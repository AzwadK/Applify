import pytest
from sqlalchemy.exc import IntegrityError

from app.db import normalize_database_url
from app.models import Application, JobListing, JobSourceConfig
from app.security import (
    create_session_token,
    decrypt_secret,
    encrypt_secret,
    hash_password,
    mask_secret,
    verify_password,
    verify_session_token,
)
from app.services.categories import CATEGORIES, normalize_category


def test_password_hash_and_verify():
    hashed = hash_password("s3cr3t-pass!")
    assert hashed != "s3cr3t-pass!"
    assert verify_password("s3cr3t-pass!", hashed) is True
    assert verify_password("wrong-pass", hashed) is False


def test_fernet_secret_roundtrip_and_mask():
    enc = encrypt_secret("AIzaSy-test-key-1234", "app-secret")
    assert "AIzaSy" not in enc
    assert decrypt_secret(enc, "app-secret") == "AIzaSy-test-key-1234"
    masked = mask_secret("AIzaSy-test-key-1234")
    assert masked.endswith("1234")
    assert "AIzaSy" not in masked


def test_session_token_roundtrip():
    token = create_session_token("session-secret")
    assert verify_session_token(token, "session-secret") is True
    assert verify_session_token(token, "other-secret") is False


def test_normalize_database_url_postgres_scheme():
    assert normalize_database_url("postgres://u:p@host/db") == "postgresql+psycopg://u:p@host/db"
    assert normalize_database_url("postgresql://u:p@host/db") == "postgresql+psycopg://u:p@host/db"
    assert normalize_database_url("sqlite:///./data/applify.db") == "sqlite:///./data/applify.db"


def test_categories_normalization():
    assert "Software Engineering" in CATEGORIES
    assert "AI & Data" in CATEGORIES
    assert normalize_category("Machine Learning", "Senior ML Engineer", ["python", "pytorch"]) == "AI & Data"
    assert normalize_category("Backend", "Python Developer", ["fastapi"]) == "Software Engineering"
    assert normalize_category("UI/UX", "Product Designer", ["figma"]) == "Design"
    assert normalize_category("Unknown", "Office Coordinator", []) == "Other"


def test_models_constraints_and_default_source_seeding(db_session):
    sources = db_session.query(JobSourceConfig).all()
    keys = {s.source_key for s in sources}
    assert {
        "remoteok",
        "remotive",
        "arbeitnow",
        "jobicy",
        "himalayas",
        "themuse",
        "wwr",
        "adzuna",
        "jsearch",
    } <= keys
    assert db_session.query(JobSourceConfig).filter_by(source_key="adzuna").one().enabled is False
    assert db_session.query(JobSourceConfig).filter_by(source_key="jsearch").one().enabled is False
    assert db_session.query(JobSourceConfig).filter_by(source_key="remoteok").one().enabled is True

    # UNIQUE(source, external_id)
    j1 = JobListing(source="remoteok", external_id="101", title="Backend Dev", company="Acme")
    db_session.add(j1)
    db_session.commit()

    db_session.add(JobListing(source="remoteok", external_id="101", title="Dup", company="Acme"))
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # UNIQUE(job_id) on applications
    app1 = Application(job_id=j1.id, status="saved")
    db_session.add(app1)
    db_session.commit()

    db_session.add(Application(job_id=j1.id, status="tailored"))
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()
