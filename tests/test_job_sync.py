import httpx
import respx

from app.models import Application, JobListing, JobSourceConfig
from app.security import encrypt_secret
from app.services.job_importer import create_manual_job, import_job_from_url
from app.services.job_sources import build_canonical_key, extract_apply_email, sanitize_description
from app.services.job_sync import sync_all_sources


def test_sanitize_description_strips_scripts_and_event_handlers():
    dirty = (
        '<p>Great Python role!</p><script>alert(1)</script>'
        '<style>body{display:none}</style>'
        '<img src="x" onerror="evil()"><ul><li>FastAPI</li><li>HTMX</li></ul>'
    )
    clean = sanitize_description(dirty)
    assert "<script" not in clean.lower()
    assert "alert(1)" not in clean
    assert "onerror" not in clean.lower()
    assert "display:none" not in clean
    assert "Great Python role!" in clean
    assert "FastAPI" in clean and "HTMX" in clean


def test_extract_apply_email_and_canonical_key():
    assert extract_apply_email("Send CV to jobs@acme-tech.io today!", None) == "jobs@acme-tech.io"
    assert extract_apply_email("No email", "mailto:hiring@startup.dev?subject=Hi") == "hiring@startup.dev"
    assert build_canonical_key("Acme, Inc.", "Senior Python Engineer!") == "acme-inc|senior-python-engineer"
    assert build_canonical_key("", "Only Title") is None


@respx.mock
async def test_sync_isolates_failing_source_and_deduplicates_across_sources(db_session):
    respx.get("https://remoteok.com/api").mock(return_value=httpx.Response(500, text="Server down"))
    respx.get("https://remotive.com/api/remote-jobs").mock(
        return_value=httpx.Response(
            200,
            json={
                "jobs": [
                    {
                        "id": 1001,
                        "title": "Senior Python Engineer",
                        "company_name": "Nordic Cloud",
                        "candidate_required_location": "Worldwide",
                        "category": "Software Development",
                        "tags": ["python", "fastapi"],
                        "salary": "$120k - $150k",
                        "description": "<p>Build APIs. Email careers@nordic.io</p><script>evil()</script>",
                        "url": "https://remotive.com/jobs/1001",
                        "publication_date": "2026-12-01T10:00:00",
                    }
                ]
            },
        )
    )
    respx.get("https://www.arbeitnow.com/api/job-board-api").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {
                        "slug": "nordic-cloud-senior-python",
                        "title": "Senior Python Engineer",
                        "company_name": "Nordic Cloud",
                        "location": "Berlin, Germany",
                        "remote": True,
                        "tags": ["Python"],
                        "description": "<p>Same role listed on Arbeitnow</p>",
                        "url": "https://arbeitnow.com/jobs/nordic",
                        "created_at": 1764580000,
                    },
                    {
                        "slug": "ml-berlin",
                        "title": "Machine Learning Engineer",
                        "company_name": "VisionAI GmbH",
                        "location": "Munich, Germany",
                        "remote": False,
                        "tags": ["PyTorch", "ML"],
                        "description": "<p>Work on computer vision.</p>",
                        "url": "https://arbeitnow.com/jobs/ml-berlin",
                        "created_at": 1764580100,
                    },
                ]
            },
        )
    )

    report = await sync_all_sources(
        db_session,
        secret_key="test-secret",
        source_keys=["remoteok", "remotive", "arbeitnow"],
    )
    assert "remoteok" in report.errors
    assert report.added_count == 2
    assert report.deduped_count == 1

    # Verify DB state & sanitization & cross-source dedup
    jobs = db_session.query(JobListing).all()
    assert len(jobs) == 2
    nordic = db_session.query(JobListing).filter_by(company="Nordic Cloud").one()
    assert "<script" not in nordic.description_text
    assert nordic.apply_email == "careers@nordic.io"
    assert len(nordic.alternate_sources_json) == 1
    assert nordic.alternate_sources_json[0]["source"] == "arbeitnow"

    # Attach an Application and re-run sync -> must preserve Application and not duplicate
    app_row = Application(job_id=nordic.id, status="saved", notes="Keep me")
    db_session.add(app_row)
    db_session.commit()

    report2 = await sync_all_sources(
        db_session,
        secret_key="test-secret",
        source_keys=["remotive", "arbeitnow"],
    )
    assert db_session.query(JobListing).count() == 2
    assert db_session.query(Application).filter_by(job_id=nordic.id).one().notes == "Keep me"


@respx.mock
async def test_adzuna_and_jsearch_respect_configured_page_cap(db_session):
    adz = db_session.query(JobSourceConfig).filter_by(source_key="adzuna").one()
    adz.enabled = True
    adz.config_json = {"app_id": "id1", "countries": "de", "query": "python", "max_pages": 1}
    adz.encrypted_secret = encrypt_secret("adz-key", "test-secret")

    js = db_session.query(JobSourceConfig).filter_by(source_key="jsearch").one()
    js.enabled = True
    js.config_json = {"query": "fastapi remote", "max_pages": 1}
    js.encrypted_secret = encrypt_secret("rapid-key", "test-secret")
    db_session.commit()

    adz_route = respx.get("https://api.adzuna.com/v1/api/jobs/de/search/1").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {
                        "id": "a1",
                        "title": "Python Dev Berlin",
                        "company": {"display_name": "EuroTech"},
                        "location": {"display_name": "Berlin, Germany"},
                        "description": "Great job in Berlin",
                        "redirect_url": "https://adzuna.de/a1",
                    }
                ]
            },
        )
    )
    js_route = respx.get("https://jsearch.p.rapidapi.com/search").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {
                        "job_id": "j1",
                        "job_title": "FastAPI Engineer",
                        "employer_name": "GlobalSoft",
                        "job_city": "Toronto",
                        "job_country": "CA",
                        "job_is_remote": True,
                        "job_description": "Remote FastAPI role",
                        "job_apply_link": "https://linkedin.com/jobs/view/j1",
                    }
                ]
            },
        )
    )

    report = await sync_all_sources(db_session, "test-secret", source_keys=["adzuna", "jsearch"])
    assert adz_route.call_count == 1
    assert js_route.call_count == 1
    assert report.added_count == 2


@respx.mock
async def test_import_job_from_url_and_manual_create(db_session):
    respx.get("https://example.com/careers/backend").mock(
        return_value=httpx.Response(
            200,
            text="<html><head><title>Staff Backend Engineer — Acme</title></head><body><h1>Staff Backend Engineer</h1><p>Apply to talent@acme.com</p></body></html>",
        )
    )
    imported = await import_job_from_url("https://example.com/careers/backend")
    assert "Staff Backend Engineer" in imported.title
    assert imported.apply_email == "talent@acme.com"

    row = create_manual_job(
        db_session,
        title="Backend Dev",
        company="ManualCo",
        description="<script>x()</script>Build Python APIs",
        apply_url="https://manual.co/apply",
    )
    assert row.source == "manual"
    assert "<script" not in row.description_text
