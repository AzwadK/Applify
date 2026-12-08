import pytest
from sqlalchemy.orm import sessionmaker

from app.db import create_db_engine, init_db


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
