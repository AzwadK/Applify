import httpx
import respx

from app.models import JobListing, JobSourceConfig
from app.security import decrypt_secret, encrypt_secret
from app.services.job_sync import sync_all_sources


@respx.mock
async def test_jsearch_supports_country_bd_and_multiple_queries(db_session):
    js = db_session.query(JobSourceConfig).filter_by(source_key="jsearch").one()
    js.enabled = True
    js.config_json = {
        "query": "QA engineer in Bangladesh, Quality Assurance remote",
        "country": "bd",
        "max_pages": 1,
    }
    js.encrypted_secret = encrypt_secret("rapid-key-bd", "test-secret")
    db_session.commit()

    route = respx.get("https://jsearch.p.rapidapi.com/search").mock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "job_id": "li-bd-1",
                            "job_title": "Senior QA Automation Engineer",
                            "employer_name": "DhakaTech",
                            "job_city": "Dhaka",
                            "job_country": "BD",
                            "job_is_remote": False,
                            "job_publisher": "LinkedIn",
                            "job_description": "Playwright and Cypress automation in Dhaka.",
                            "job_apply_link": "https://www.linkedin.com/jobs/view/12345",
                        }
                    ]
                },
            ),
            httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "job_id": "bdj-1",
                            "job_title": "Software Quality Assurance Engineer",
                            "employer_name": "BanglaSoft",
                            "job_city": "Dhaka",
                            "job_country": "BD",
                            "job_is_remote": True,
                            "job_publisher": "Bdjobs.com",
                            "job_description": "Manual and API testing.",
                            "job_apply_link": "https://jobs.bdjobs.com/jobdetails.asp?id=999",
                        }
                    ]
                },
            ),
        ]
    )

    report = await sync_all_sources(db_session, "test-secret", source_keys=["jsearch"])
    assert route.call_count == 2
    assert route.calls[0].request.url.params.get("country") == "bd"
    assert report.added_count == 2
    jobs = db_session.query(JobListing).all()
    assert all(j.category == "Quality Assurance" for j in jobs)


@respx.mock
async def test_serpapi_google_jobs_pulls_linkedin_bd_and_bdjobs(db_session):
    sp = db_session.query(JobSourceConfig).filter_by(source_key="serpapi").one()
    sp.enabled = True
    sp.config_json = {"query": "QA engineer", "location": "Bangladesh", "gl": "bd"}
    sp.encrypted_secret = encrypt_secret("serp-secret-key", "test-secret")
    db_session.commit()

    route = respx.get("https://serpapi.com/search.json").mock(
        return_value=httpx.Response(
            200,
            json={
                "jobs_results": [
                    {
                        "job_id": "serp-1",
                        "title": "SQA Engineer (Playwright)",
                        "company_name": "Pathao-Style Ltd",
                        "location": "Dhaka, Bangladesh",
                        "via": "via Bdjobs.com",
                        "description": "Own web and mobile QA testing. Email qa@company.com.bd",
                        "detected_extensions": {
                            "work_from_home": False,
                            "salary": "BDT 80,000 - 120,000",
                        },
                        "apply_options": [
                            {"title": "Apply on Bdjobs.com", "link": "https://jobs.bdjobs.com/jobdetails.asp?id=777"}
                        ],
                    },
                    {
                        "job_id": "serp-2",
                        "title": "QA Lead",
                        "company_name": "GlobalRemote",
                        "location": "Anywhere",
                        "via": "via LinkedIn",
                        "description": "Lead remote QA team.",
                        "detected_extensions": {"work_from_home": True},
                        "apply_options": [
                            {"title": "Apply on LinkedIn", "link": "javascript:alert(1)"},
                            {"title": "Company Site", "link": "https://www.linkedin.com/jobs/view/888"},
                        ],
                    },
                ]
            },
        )
    )

    report = await sync_all_sources(db_session, "test-secret", source_keys=["serpapi"])
    assert route.call_count == 1
    assert route.calls[0].request.url.params.get("engine") == "google_jobs"
    assert route.calls[0].request.url.params.get("gl") == "bd"
    assert report.added_count == 2

    j1 = db_session.query(JobListing).filter_by(company="Pathao-Style Ltd").one()
    assert j1.category == "Quality Assurance"
    assert j1.apply_url == "https://jobs.bdjobs.com/jobdetails.asp?id=777"
    assert j1.apply_email == "qa@company.com.bd"
    assert "Bdjobs.com" in j1.tags_json

    j2 = db_session.query(JobListing).filter_by(company="GlobalRemote").one()
    assert j2.is_remote is True
    assert j2.apply_url == "https://www.linkedin.com/jobs/view/888"


def test_settings_updates_serpapi_and_jsearch_country(authed_client, test_app):
    r1 = authed_client.post(
        "/settings/sources/serpapi",
        data={
            "enabled": "on",
            "api_secret": "serp-key-4321",
            "query": "QA engineer, SQA",
            "location": "Dhaka, Bangladesh",
            "country": "bd",
        },
    )
    assert r1.status_code == 200
    assert "serp-key-4321" not in r1.text

    # Blank secret preserves existing SerpApi key
    r2 = authed_client.post(
        "/settings/sources/serpapi",
        data={
            "enabled": "on",
            "api_secret": "",
            "query": "Quality Assurance",
            "location": "Bangladesh",
            "country": "bd",
        },
    )
    assert r2.status_code == 200
    with test_app.state.session_factory() as s:
        src = s.query(JobSourceConfig).filter_by(source_key="serpapi").one()
        assert src.config_json["location"] == "Bangladesh"
        assert src.config_json["gl"] == "bd"
        assert decrypt_secret(src.encrypted_secret or "", test_app.state.settings.app_secret_key) == "serp-key-4321"


def test_bookmarklet_capture_for_bdjobs_and_linkedin(authed_client, test_app):
    page = authed_client.get(
        "/jobs/capture",
        params={
            "title": "Senior SQA Engineer",
            "company": "Brain Station 23",
            "location": "Dhaka, Bangladesh",
            "apply_url": "https://jobs.bdjobs.com/jobdetails.asp?id=123456",
            "description": "Perform automation testing with Playwright and Selenium.",
        },
    )
    assert page.status_code == 200
    assert "Senior SQA Engineer" in page.text
    assert 'value="Quality Assurance" selected' in page.text
    assert "bdjobs" in page.text.lower()

    post = authed_client.post(
        "/jobs/capture",
        data={
            "title": "Senior SQA Engineer",
            "company": "Brain Station 23",
            "location": "Dhaka, Bangladesh",
            "category": "Quality Assurance",
            "source_label": "bdjobs",
            "apply_url": "https://jobs.bdjobs.com/jobdetails.asp?id=123456",
            "apply_email": "",
            "description": "<script>x()</script>Playwright automation in Dhaka.",
        },
        follow_redirects=False,
    )
    assert post.status_code == 303
    assert post.headers["location"].startswith("/jobs?open=")
    with test_app.state.session_factory() as s:
        job = s.query(JobListing).filter_by(company="Brain Station 23").one()
        assert job.source == "bdjobs"
        assert job.category == "Quality Assurance"
        assert "<script>" not in job.description_text


def test_login_safe_next_redirect_prevents_open_redirect(test_app):
    from fastapi.testclient import TestClient

    with TestClient(test_app) as client:
        # Safe relative next URL works
        ok = client.post(
            "/login",
            data={"password": "test-password-123", "next": "/jobs/capture?title=QA"},
            follow_redirects=False,
        )
        assert ok.status_code == 303
        assert ok.headers["location"] == "/jobs/capture?title=QA"

        # External / protocol-relative next URL is rejected back to /jobs
        bad = client.post(
            "/login",
            data={"password": "test-password-123", "next": "https://evil.example/phish"},
            follow_redirects=False,
        )
        assert bad.status_code == 303
        assert bad.headers["location"] == "/jobs"
