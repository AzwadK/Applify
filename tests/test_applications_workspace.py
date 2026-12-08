from app.models import AIProviderConfig, Application, CVProfile, JobListing
from app.schemas.cv import CVBasics, CVContent, ExperienceItem, SkillGroup
from app.services.tailor import DiffItem, ScreeningQA, TailorResult


def _seed_cv_and_job(test_app):
    with test_app.state.session_factory() as s:
        cv = CVProfile(
            title="Python Backend CV",
            category="Software Engineering",
            is_default_for_category=True,
            is_global_default=True,
            content_json=CVContent(
                basics=CVBasics(full_name="Azwad Khan", email="azwad@example.com"),
                summary="Original summary.",
                skills=[SkillGroup(category="Tech", items=["Python", "FastAPI"])],
                experience=[
                    ExperienceItem(
                        id="exp-1",
                        company="Acme",
                        role="Engineer",
                        start_date="2022",
                        end_date="Present",
                        bullets=["Original bullet."],
                    )
                ],
            ).model_dump(),
        )
        job = JobListing(
            source="remotive",
            external_id="ws-1",
            title="Python Engineer",
            company="RocketCo",
            location="Worldwide",
            is_remote=True,
            category="Software Engineering",
            description_text="FastAPI role. Email jobs@rocket.co",
            apply_url="https://rocket.co/apply",
            apply_email="jobs@rocket.co",
        )
        s.add_all([cv, job])
        s.commit()
        return cv.id, job.id


def test_retailor_updates_existing_application_preserving_notes(authed_client, test_app, monkeypatch):
    cv_id, job_id = _seed_cv_and_job(test_app)
    with test_app.state.session_factory() as s:
        s.add(
            AIProviderConfig(
                name="Local Ollama",
                provider_type="ollama",
                base_url="http://localhost:11434/v1",
                model_name="llama3.2",
                is_default=True,
            )
        )
        existing = Application(job_id=job_id, status="saved", notes="Referred by Alex")
        s.add(existing)
        s.commit()
        existing_id = existing.id

    async def fake_tailor(base_cv, job, ai_config):
        tailored = base_cv.model_copy(deep=True)
        tailored.summary = "Tailored summary for RocketCo."
        return TailorResult(
            tailored_cv=tailored,
            diff_items=[
                DiffItem(
                    id="diff-0",
                    section="summary",
                    target_id="summary",
                    bullet_index=None,
                    target_label="Summary",
                    before="Original summary.",
                    after="Tailored summary for RocketCo.",
                    reason="Aligns with FastAPI role.",
                )
            ],
            match_score=88,
            missing_keywords=["Docker"],
            cover_letter="Hello RocketCo!",
            screening_qa=[ScreeningQA(question="Why RocketCo?", answer="Great Python stack.")],
        )

    monkeypatch.setattr("app.routers.applications.tailor_cv_for_job", fake_tailor)

    resp = authed_client.post(
        "/applications/tailor",
        data={"job_id": str(job_id), "base_cv_id": str(cv_id)},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert resp.headers["location"] == f"/applications/{existing_id}"

    with test_app.state.session_factory() as s:
        assert s.query(Application).count() == 1
        app_row = s.query(Application).filter_by(id=existing_id).one()
        assert app_row.notes == "Referred by Alex"
        assert app_row.status == "tailored"
        assert app_row.match_score == 88
        assert app_row.tailored_cv_json["summary"] == "Tailored summary for RocketCo."


def test_apply_base_cv_without_ai_and_download_pdf(authed_client, test_app):
    cv_id, job_id = _seed_cv_and_job(test_app)
    resp = authed_client.post(
        "/applications/apply-base",
        data={"job_id": str(job_id), "base_cv_id": str(cv_id)},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    app_url = resp.headers["location"]

    page = authed_client.get(app_url)
    assert page.status_code == 200
    assert "RocketCo" in page.text

    pdf = authed_client.get(f"{app_url}/pdf")
    assert pdf.status_code == 200
    assert pdf.headers["content-type"] == "application/pdf"
    assert pdf.content.startswith(b"%PDF")


def test_revert_diff_item_mark_applied_and_send_email(authed_client, test_app, monkeypatch):
    cv_id, job_id = _seed_cv_and_job(test_app)
    with test_app.state.session_factory() as s:
        cv = s.query(CVProfile).filter_by(id=cv_id).one()
        tailored = dict(cv.content_json)
        tailored["summary"] = "Changed summary"
        app_row = Application(
            job_id=job_id,
            base_cv_id=cv_id,
            status="tailored",
            tailored_cv_json=tailored,
            diff_items_json=[
                {
                    "id": "diff-0",
                    "section": "summary",
                    "target_id": "summary",
                    "bullet_index": None,
                    "target_label": "Summary",
                    "before": "Original summary.",
                    "after": "Changed summary",
                    "reason": "Tightened wording.",
                }
            ],
            cover_letter_text="Dear RocketCo",
        )
        s.add(app_row)
        s.commit()
        app_id = app_row.id

    # Revert diff item
    rev = authed_client.post(f"/applications/{app_id}/revert/diff-0")
    assert rev.status_code == 200
    with test_app.state.session_factory() as s:
        assert s.query(Application).filter_by(id=app_id).one().tailored_cv_json["summary"] == "Original summary."

    # Mark applied
    mark = authed_client.post(f"/applications/{app_id}/mark-applied")
    assert mark.status_code == 200
    with test_app.state.session_factory() as s:
        row = s.query(Application).filter_by(id=app_id).one()
        assert row.status == "applied"
        assert row.applied_at is not None

    # Send email (mocked SMTP)
    sent_calls = []

    async def fake_send(**kwargs):
        sent_calls.append(kwargs)

    monkeypatch.setattr("app.routers.applications.send_application_email", fake_send)
    email_resp = authed_client.post(
        f"/applications/{app_id}/send-email",
        data={
            "to_email": "jobs@rocket.co",
            "subject": "Application: Python Engineer",
            "body": "Please find my tailored CV attached.",
        },
    )
    assert email_resp.status_code == 200
    assert len(sent_calls) == 1
    assert sent_calls[0]["to_email"] == "jobs@rocket.co"
    assert sent_calls[0]["pdf_bytes"].startswith(b"%PDF")
