from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.models import UserSettings
from app.security import hash_password, verify_password


def _make_settings(db_url: str, password: str | None = None, force_reset: bool = False) -> Settings:
    return Settings(
        database_url=db_url,
        app_secret_key="test-secret-key-for-applify",
        applify_password=password,
        force_reset_password=force_reset,
        env="development",
        disable_auth=False,
    )


def test_health_endpoint_unauthenticated(tmp_path):
    db_url = f"sqlite:///{(tmp_path / 'h.db').as_posix()}"
    app = create_app(settings=_make_settings(db_url))
    with TestClient(app) as client:
        resp = client.get("/health")
        assert resp.status_code == 200
        assert resp.json()["status"] == "ok"


def test_first_boot_redirects_to_setup_and_creates_owner(tmp_path):
    db_url = f"sqlite:///{(tmp_path / 'setup.db').as_posix()}"
    app = create_app(settings=_make_settings(db_url))
    with TestClient(app) as client:
        resp = client.get("/settings", follow_redirects=False)
        assert resp.status_code == 303
        assert resp.headers["location"] == "/setup"

        post = client.post(
            "/setup",
            data={"password": "my-strong-password", "confirm_password": "my-strong-password"},
            follow_redirects=False,
        )
        assert post.status_code == 303
        assert "applify_session" in post.cookies

        # Second visit to /setup should redirect to /login or /jobs once initialized
        setup_again = client.get("/setup", follow_redirects=False)
        assert setup_again.status_code == 303


def test_applify_password_seeds_once_and_respects_in_app_change(tmp_path):
    db_url = f"sqlite:///{(tmp_path / 'seed.db').as_posix()}"
    app1 = create_app(settings=_make_settings(db_url, password="initial-env-password"))
    with TestClient(app1) as client1:
        login = client1.post("/login", data={"password": "initial-env-password"}, follow_redirects=False)
        assert login.status_code == 303
        assert "applify_session" in login.cookies

        # Simulate in-app password change
        with app1.state.session_factory() as s:
            row = s.query(UserSettings).filter_by(id=1).one()
            row.password_hash = hash_password("custom-changed-password")
            s.commit()

    # Reboot with same APPLIFY_PASSWORD env var -> must NOT overwrite in-app change
    app2 = create_app(settings=_make_settings(db_url, password="initial-env-password", force_reset=False))
    with TestClient(app2) as client2:
        fail_old = client2.post("/login", data={"password": "initial-env-password"}, follow_redirects=False)
        assert fail_old.status_code == 401
        ok_new = client2.post("/login", data={"password": "custom-changed-password"}, follow_redirects=False)
        assert ok_new.status_code == 303

    # Reboot with APPLIFY_FORCE_RESET_PASSWORD=true -> resets password cleanly
    app3 = create_app(settings=_make_settings(db_url, password="recovered-password", force_reset=True))
    with TestClient(app3) as client3:
        ok_rec = client3.post("/login", data={"password": "recovered-password"}, follow_redirects=False)
        assert ok_rec.status_code == 303
        with app3.state.session_factory() as s:
            row = s.query(UserSettings).filter_by(id=1).one()
            assert verify_password("recovered-password", row.password_hash or "")


def test_unauthenticated_redirects_and_htmx_redirect_header(tmp_path):
    db_url = f"sqlite:///{(tmp_path / 'redir.db').as_posix()}"
    app = create_app(settings=_make_settings(db_url, password="secret-login"))
    with TestClient(app) as client:
        resp = client.get("/jobs", follow_redirects=False)
        assert resp.status_code == 303
        assert resp.headers["location"] == "/login"

        hx = client.get("/jobs", headers={"HX-Request": "true"}, follow_redirects=False)
        assert hx.status_code == 401
        assert hx.headers["HX-Redirect"] == "/login"

        # Login then logout
        client.post("/login", data={"password": "secret-login"}, follow_redirects=False)
        out = client.post("/logout", follow_redirects=False)
        assert out.status_code == 303
        assert out.headers["location"] == "/login"
