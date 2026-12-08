import httpx
import pytest
import respx

from app.models import AIProviderConfig, Application, CVProfile, JobListing
from app.schemas.cv import CVBasics, CVContent, ExperienceItem, SkillGroup
from app.services.ai_client import AIConfig, test_connection as check_ai_connection
from app.services.job_importer import create_manual_job
from app.services.job_sources import sanitize_url
from app.services.job_sync import sync_all_sources
from app.services.tailor import tailor_cv_for_job


def test_critical_1_and_2_open_mark_applied_and_safe_copy_button(authed_client, test_app):
    with test_app.state.session_factory() as s:
        cv = CVProfile(
            title="Base CV",
            category="Software Engineering",
            content_json=CVContent(basics=CVBasics(full_name="Azwad")).model_dump(),
        )
        job = JobListing(
            source="remotive",
            external_id="crit-1",
            title="Engineer",
            company="SafeCo",
            apply_url="https://safeco.example/apply",
        )
        s.add_all([cv, job])
        s.flush()
        app_row = Application(
            job_id=job.id,
            base_cv_id=cv.id,
            status="tailored",
            tailored_cv_json=cv.content_json,
            screening_qa_json=[
                {"question": "Why?", "answer": 'I love "HTMX" & Python" onmouseover="alert(1)'}
            ],
        )
        s.add(app_row)
        s.commit()
        app_id = app_row.id

    resp = authed_client.get(f"/applications/{app_id}")
    assert resp.status_code == 200
    html_text = resp.text

    # Critical 1: Anchor must NOT carry hx-post (which prevents opening the external URL in HTMX 2.x)
    assert 'href="https://safeco.example/apply"' in html_text
    assert 'target="_blank"' in html_text
    assert f'hx-post="/applications/{app_id}/mark-applied"' not in html_text
    assert f"htmx.ajax('POST', '/applications/{app_id}/mark-applied'" in html_text

    # Critical 2: Copy button uses escaped data-copy attribute, never broken onclick="copyText("..."
    assert 'onclick="copyText(this.dataset.copy, this)"' in html_text
    assert 'onmouseover="alert(1)' not in html_text


def test_critical_3_rejects_unsafe_url_schemes_in_sources_and_manual_import(authed_client, test_app):
    assert sanitize_url("https://example.com/apply") == "https://example.com/apply"
    assert sanitize_url("http://example.com/jobs/1") == "http://example.com/jobs/1"
    assert sanitize_url("javascript:alert(1)") is None
    assert sanitize_url("JAVASCRIPT:alert(1)") is None
    assert sanitize_url("data:text/html,<script>alert(1)</script>") is None
    assert sanitize_url("mailto:jobs@example.com") is None

    with test_app.state.session_factory() as s:
        row = create_manual_job(
            s,
            title="Evil Link Job",
            company="SketchCo",
            description="Test",
            apply_url="javascript:alert(document.cookie)",
        )
        assert row.apply_url is None
        job_id = row.id

    drawer = authed_client.get(f"/jobs/{job_id}/drawer")
    assert drawer.status_code == 200
    assert "javascript:" not in drawer.text


@respx.mock
def test_critical_4_escapes_remote_model_ids_and_errors_in_html_responses(authed_client, test_app):
    with test_app.state.session_factory() as s:
        p = AIProviderConfig(
            name="Untrusted Proxy",
            provider_type="custom_openai",
            base_url="http://mock-proxy.local/v1",
            model_name="m1",
            is_default=True,
        )
        cv = CVProfile(
            title="CV",
            category="Software Engineering",
            content_json=CVContent(basics=CVBasics(full_name="Azwad")).model_dump(),
        )
        job = JobListing(source="manual", external_id="xss-1", title="Dev", company="Co")
        s.add_all([p, cv, job])
        s.commit()
        pid, cv_id, job_id = p.id, cv.id, job.id

    respx.get("http://mock-proxy.local/v1/models").mock(
        return_value=httpx.Response(
            200,
            json={"data": [{"id": '"><script>alert("xss")</script>'}]},
        )
    )
    models_resp = authed_client.post(f"/settings/providers/{pid}/models")
    assert models_resp.status_code == 200
    assert '<script>alert("xss")</script>' not in models_resp.text
    assert "&lt;script&gt;" in models_resp.text

    respx.post("http://mock-proxy.local/v1/chat/completions").mock(
        return_value=httpx.Response(500, text='<img src=x onerror="alert(9)">')
    )
    tailor_resp = authed_client.post(
        "/applications/tailor",
        data={"job_id": str(job_id), "base_cv_id": str(cv_id), "provider_id": str(pid)},
    )
    assert tailor_resp.status_code == 502
    assert '<img src=x onerror="alert(9)">' not in tailor_resp.text
    assert "&lt;img" in tailor_resp.text


def test_important_5_htmx_app_js_swaps_inline_400_errors(authed_client):
    js_resp = authed_client.get("/static/js/app.js")
    assert js_resp.status_code == 200
    assert "htmx:beforeSwap" in js_resp.text
    assert "400" in js_resp.text


@respx.mock
async def test_important_6_truncates_overlong_fields_for_postgres_safety(db_session):
    long_id = "x" * 400
    long_salary = "$" + ("9" * 250)
    long_title = "Senior " + ("A" * 350)
    long_company = "MegaCorp " + ("B" * 250)
    respx.get("https://remotive.com/api/remote-jobs").mock(
        return_value=httpx.Response(
            200,
            json={
                "jobs": [
                    {
                        "id": long_id,
                        "title": long_title,
                        "company_name": long_company,
                        "candidate_required_location": "Z" * 260,
                        "salary": long_salary,
                        "description": "Desc",
                        "url": "https://example.com/" + ("q" * 1200),
                    }
                ]
            },
        )
    )
    report = await sync_all_sources(db_session, "test-secret", source_keys=["remotive"])
    assert report.added_count == 1
    row = db_session.query(JobListing).one()
    assert len(row.external_id) <= 255
    assert len(row.title) <= 300
    assert len(row.company) <= 200
    assert len(row.location) <= 200
    assert len(row.salary_text or "") <= 160
    assert row.apply_url and len(row.apply_url) > 1000  # Text column allows long redirect URLs


@respx.mock
async def test_important_7_anthropic_test_connection_rejects_invalid_or_blank_key():
    blank_cfg = AIConfig(provider_type="anthropic", base_url=None, api_key="", model_name="claude-sonnet-4-20250514")
    ok_blank, _ = await check_ai_connection(blank_cfg)
    assert ok_blank is False

    respx.get("https://api.anthropic.com/v1/models").mock(
        return_value=httpx.Response(401, json={"error": {"message": "invalid x-api-key"}})
    )
    bad_cfg = AIConfig(provider_type="anthropic", base_url=None, api_key="sk-ant-wrong", model_name="claude-sonnet-4-20250514")
    ok_bad, msg = await check_ai_connection(bad_cfg)
    assert ok_bad is False
    assert "401" in msg or "invalid" in msg.lower()


@respx.mock
async def test_important_8_tailor_blocks_fabricated_skills_and_caps_bullet_count():
    base_cv = CVContent(
        basics=CVBasics(full_name="Azwad"),
        summary="Python engineer.",
        skills=[SkillGroup(category="Backend", items=["Python", "FastAPI", "SQL"])],
        experience=[
            ExperienceItem(
                id="exp-1",
                company="Acme",
                role="Dev",
                bullets=["Built FastAPI services."],
            )
        ],
    )
    job = JobListing(source="manual", external_id="g-1", title="Rust & K8s Dev", company="Co", description_text="Need Rust and Kubernetes")
    mock_payload = {
        "match_score": 60,
        "missing_keywords": ["Rust"],
        "summary": "Python engineer.",
        "skills": [{"category": "Backend", "items": ["FastAPI", "Python", "Kubernetes", "Rust"]}],
        "experience": [
            {
                "id": "exp-1",
                "bullets": [
                    "Built scalable FastAPI services.",
                    "Fabricated extra bullet that never existed in base CV.",
                ],
            }
        ],
        "projects": [],
        "diff_items": [],
        "cover_letter": "Hi",
        "screening_qa": [],
    }
    respx.post("http://localhost:11434/v1/chat/completions").mock(
        return_value=httpx.Response(200, json={"choices": [{"message": {"content": __import__("json").dumps(mock_payload)}}]})
    )
    cfg = AIConfig(provider_type="ollama", base_url="http://localhost:11434/v1", api_key="", model_name="llama3.2")
    result = await tailor_cv_for_job(base_cv, job, cfg)

    all_skills = [s for g in result.tailored_cv.skills for s in g.items]
    assert "Kubernetes" not in all_skills
    assert "Rust" not in all_skills
    assert "FastAPI" in all_skills and "Python" in all_skills
    # Bullet count strictly preserved (no silent extra bullet outside diff review)
    assert len(result.tailored_cv.experience[0].bullets) == 1
    assert any(d.section == "experience" for d in result.diff_items)


def test_important_9_workspace_oob_preview_and_apply_base_clears_stale_ai_fields(authed_client, test_app):
    with test_app.state.session_factory() as s:
        cv = CVProfile(
            title="Base CV",
            category="Software Engineering",
            content_json=CVContent(
                basics=CVBasics(full_name="Azwad"),
                summary="Original base summary",
            ).model_dump(),
        )
        job = JobListing(source="manual", external_id="oob-1", title="Engineer", company="Co")
        s.add_all([cv, job])
        s.flush()
        app_row = Application(
            job_id=job.id,
            base_cv_id=cv.id,
            status="tailored",
            ai_provider_name="Gemini",
            ai_model_name="gemini-2.5-flash",
            match_score=91,
            missing_keywords_json=["Go"],
            cover_letter_text="Old AI cover letter",
            screening_qa_json=[{"question": "Q", "answer": "A"}],
            tailored_cv_json=CVContent(
                basics=CVBasics(full_name="Azwad"),
                summary="AI tweaked summary",
            ).model_dump(),
            diff_items_json=[
                {
                    "id": "diff-0",
                    "section": "summary",
                    "target_id": "summary",
                    "bullet_index": None,
                    "target_label": "Summary",
                    "before": "Original base summary",
                    "after": "AI tweaked summary",
                    "reason": "Test",
                }
            ],
        )
        s.add(app_row)
        s.commit()
        app_id, job_id, cv_id = app_row.id, job.id, cv.id

    # Edit tailored content must OOB-refresh live preview
    ed = authed_client.post(
        f"/applications/{app_id}/edit-tailored",
        data={
            "summary": "Manually refined summary",
            "cover_letter_text": "CL",
            "pdf_template": "classic_ats",
            "notes": "",
        },
    )
    assert ed.status_code == 200
    assert 'id="app-cv-preview"' in ed.text and "Manually refined summary" in ed.text

    # Revert diff item must OOB-refresh live preview AND summary textarea
    rev = authed_client.post(f"/applications/{app_id}/revert/diff-0")
    assert rev.status_code == 200
    assert 'id="app-cv-preview"' in rev.text and "Original base summary" in rev.text

    # Re-applying with base CV must clear stale AI metadata (match_score, missing_keywords, cover_letter, screening_qa)
    base_resp = authed_client.post(
        "/applications/apply-base",
        data={"job_id": str(job_id), "base_cv_id": str(cv_id)},
        follow_redirects=False,
    )
    assert base_resp.status_code == 303
    with test_app.state.session_factory() as s:
        refreshed = s.query(Application).filter_by(id=app_id).one()
        assert refreshed.match_score is None
        assert refreshed.missing_keywords_json is None
        assert refreshed.cover_letter_text is None
        assert refreshed.screening_qa_json is None
