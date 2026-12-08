from app.models import AIProviderConfig, JobSourceConfig, UserSettings
from app.security import decrypt_secret, verify_password


def test_settings_provider_crud_masks_and_preserves_secret_on_blank_edit(authed_client, test_app):
    resp = authed_client.post(
        "/settings/providers",
        data={
            "name": "My Gemini",
            "provider_type": "gemini",
            "base_url": "",
            "api_key": "AIza-super-secret-9999",
            "model_name": "gemini-2.5-flash",
            "is_default": "on",
        },
    )
    assert resp.status_code == 200
    assert "AIza-super-secret-9999" not in resp.text
    assert "9999" in resp.text

    with test_app.state.session_factory() as s:
        p = s.query(AIProviderConfig).filter_by(name="My Gemini").one()
        pid = p.id
        assert decrypt_secret(p.encrypted_api_key or "", test_app.state.settings.app_secret_key) == "AIza-super-secret-9999"

    # Update model while leaving api_key blank -> must preserve encrypted key
    edit = authed_client.post(
        f"/settings/providers/{pid}",
        data={
            "name": "My Gemini Pro",
            "provider_type": "gemini",
            "base_url": "",
            "api_key": "",
            "model_name": "gemini-2.5-pro",
            "is_default": "on",
        },
    )
    assert edit.status_code == 200
    assert "AIza-super-secret-9999" not in edit.text
    with test_app.state.session_factory() as s:
        p = s.query(AIProviderConfig).filter_by(id=pid).one()
        assert p.model_name == "gemini-2.5-pro"
        assert decrypt_secret(p.encrypted_api_key or "", test_app.state.settings.app_secret_key) == "AIza-super-secret-9999"


def test_settings_smtp_and_sources_preserve_secret_on_blank_edit(authed_client, test_app):
    # Save SMTP with password, then save again with blank password
    r1 = authed_client.post(
        "/settings/smtp",
        data={
            "smtp_host": "smtp.gmail.com",
            "smtp_port": "587",
            "smtp_use_tls": "on",
            "smtp_username": "me@example.com",
            "smtp_password": "app-password-5678",
            "smtp_from_email": "me@example.com",
            "smtp_from_name": "Azwad",
        },
    )
    assert r1.status_code == 200
    assert "app-password-5678" not in r1.text

    r2 = authed_client.post(
        "/settings/smtp",
        data={
            "smtp_host": "smtp.gmail.com",
            "smtp_port": "587",
            "smtp_use_tls": "on",
            "smtp_username": "me@example.com",
            "smtp_password": "",
            "smtp_from_email": "me@example.com",
            "smtp_from_name": "Azwad K",
        },
    )
    assert r2.status_code == 200
    with test_app.state.session_factory() as s:
        u = s.query(UserSettings).filter_by(id=1).one()
        assert u.smtp_from_name == "Azwad K"
        assert decrypt_secret(u.smtp_encrypted_password or "", test_app.state.settings.app_secret_key) == "app-password-5678"

    # Update Adzuna source with key, then update query with blank secret
    s1 = authed_client.post(
        "/settings/sources/adzuna",
        data={
            "enabled": "on",
            "app_id": "adz-123",
            "api_secret": "adz-secret-7777",
            "countries": "us,de,gb",
            "query": "python backend",
            "max_pages": "2",
        },
    )
    assert s1.status_code == 200
    assert "adz-secret-7777" not in s1.text

    s2 = authed_client.post(
        "/settings/sources/adzuna",
        data={
            "enabled": "on",
            "app_id": "adz-123",
            "api_secret": "",
            "countries": "us,de",
            "query": "fastapi",
            "max_pages": "1",
        },
    )
    assert s2.status_code == 200
    with test_app.state.session_factory() as s:
        src = s.query(JobSourceConfig).filter_by(source_key="adzuna").one()
        assert src.config_json["query"] == "fastapi"
        assert decrypt_secret(src.encrypted_secret or "", test_app.state.settings.app_secret_key) == "adz-secret-7777"


def test_settings_change_owner_password(authed_client, test_app):
    resp = authed_client.post(
        "/settings/password",
        data={
            "current_password": "test-password-123",
            "new_password": "brand-new-password-456",
            "confirm_password": "brand-new-password-456",
        },
    )
    assert resp.status_code == 200
    with test_app.state.session_factory() as s:
        u = s.query(UserSettings).filter_by(id=1).one()
        assert verify_password("brand-new-password-456", u.password_hash or "")
