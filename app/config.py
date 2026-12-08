import os
import secrets
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


def _resolve_secret_key(env_name: str) -> str:
    env_key = os.getenv("APP_SECRET_KEY", "").strip()
    if env_key:
        return env_key
    if env_name == "production":
        return secrets.token_urlsafe(48)
    data_dir = Path("data")
    data_dir.mkdir(parents=True, exist_ok=True)
    key_file = data_dir / ".secret_key"
    if key_file.exists():
        stored = key_file.read_text(encoding="utf-8").strip()
        if stored:
            return stored
    generated = secrets.token_urlsafe(48)
    key_file.write_text(generated, encoding="utf-8")
    return generated


@dataclass(frozen=True)
class Settings:
    database_url: str
    app_secret_key: str
    applify_password: str | None
    force_reset_password: bool
    env: str
    disable_auth: bool

    @property
    def is_production(self) -> bool:
        return self.env.lower() == "production"


def get_settings() -> Settings:
    env_name = os.getenv("APPLIFY_ENV", "development").strip() or "development"
    db_url = os.getenv("DATABASE_URL", "").strip() or "sqlite:///./data/applify.db"
    pwd = os.getenv("APPLIFY_PASSWORD", "").strip() or None
    force_reset = os.getenv("APPLIFY_FORCE_RESET_PASSWORD", "").strip().lower() in {"1", "true", "yes"}
    disable_auth = (
        env_name.lower() != "production"
        and os.getenv("APPLIFY_DISABLE_AUTH", "").strip().lower() in {"1", "true", "yes"}
    )
    return Settings(
        database_url=db_url,
        app_secret_key=_resolve_secret_key(env_name),
        applify_password=pwd,
        force_reset_password=force_reset,
        env=env_name,
        disable_auth=disable_auth,
    )
