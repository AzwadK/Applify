import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.config import Settings
from app.db import create_db_engine, init_db
from app.main import create_app


@pytest.fixture()
def db_session(tmp_path):
    db_file = tmp_path / "test_applify.db"
    engine = create_db_engine(f"sqlite:///{db_file.as_posix()}")
    init_db(engine)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def test_app(tmp_path):
    db_url = f"sqlite:///{(tmp_path / 'app_test.db').as_posix()}"
    settings = Settings(
        database_url=db_url,
        app_secret_key="test-secret-key-for-applify",
        applify_password="test-password-123",
        force_reset_password=False,
        env="development",
        disable_auth=False,
    )
    return create_app(settings=settings)


@pytest.fixture()
def authed_client(test_app):
    with TestClient(test_app) as client:
        resp = client.post("/login", data={"password": "test-password-123"}, follow_redirects=False)
        assert resp.status_code == 303
        yield client
