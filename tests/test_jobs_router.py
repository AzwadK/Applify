from app.models import Application, CVProfile, JobListing


def test_jobs_feed_local_db_filtering_never_calls_upstream(authed_client, test_app):
    with test_app.state.session_factory() as s:
        s.add_all(
            [
                JobListing(
                    source="remotive",
                    external_id="j-py",
                    title="Senior Python Engineer",
                    company="CloudNine",
                    location="Worldwide",
                    is_remote=True,
                    category="Software Engineering",
                    description_text="FastAPI and HTMX",
                ),
                JobListing(
                    source="arbeitnow",
                    external_id="j-ml",
                    title="Machine Learning Researcher",
                    company="EuroAI",
                    location="Berlin, Germany",
                    is_remote=False,
                    category="AI & Data",
                    description_text="PyTorch & transformers",
                ),
            ]
        )
        s.commit()

    full = authed_client.get("/jobs")
    assert full.status_code == 200
    assert "Senior Python Engineer" in full.text and "Machine Learning Researcher" in full.text

    filtered = authed_client.get(
        "/jobs?category=AI+%26+Data&location=Berlin",
        headers={"HX-Request": "true", "HX-Target": "jobs-list"},
    )
    assert filtered.status_code == 200
    assert "Machine Learning Researcher" in filtered.text
    assert "Senior Python Engineer" not in filtered.text

    remote_only = authed_client.get(
        "/jobs?remote=1",
        headers={"HX-Request": "true", "HX-Target": "jobs-list"},
    )
    assert "Senior Python Engineer" in remote_only.text
    assert "Machine Learning Researcher" not in remote_only.text


def test_save_job_creates_saved_application_and_drawer_automatch_cv(authed_client, test_app):
    with test_app.state.session_factory() as s:
        cv_sw = CVProfile(
            title="Software Master",
            category="Software Engineering",
            is_default_for_category=True,
            is_global_default=True,
            content_json={"basics": {"full_name": "Azwad"}},
        )
        cv_ai = CVProfile(
            title="AI ML Master",
            category="AI & Data",
            is_default_for_category=True,
            is_global_default=False,
            content_json={"basics": {"full_name": "Azwad"}},
        )
        job = JobListing(
            source="arbeitnow",
            external_id="ai-1",
            title="LLM Engineer",
            company="TensorLab",
            location="Munich, Germany",
            is_remote=True,
            category="AI & Data",
            description_text="Build LLM pipelines <script>bad()</script>",
            apply_url="https://tensorlab.io/apply",
        )
        s.add_all([cv_sw, cv_ai, job])
        s.commit()
        job_id = job.id
        cv_ai_id = cv_ai.id

    save_resp = authed_client.post(f"/jobs/{job_id}/save")
    assert save_resp.status_code == 200
    with test_app.state.session_factory() as s:
        app_row = s.query(Application).filter_by(job_id=job_id).one()
        assert app_row.status == "saved"

    drawer = authed_client.get(f"/jobs/{job_id}/drawer")
    assert drawer.status_code == 200
    assert f'value="{cv_ai_id}" selected' in drawer.text
    assert "<script>bad()</script>" not in drawer.text
    assert "Apply with Base CV" in drawer.text


def test_quick_import_manual_job_appears_in_feed(authed_client):
    resp = authed_client.post(
        "/jobs/import-manual",
        data={
            "title": "Staff HTMX Developer",
            "company": "MinimalCo",
            "location": "Worldwide",
            "category": "Software Engineering",
            "apply_url": "https://minimal.co/jobs/1",
            "apply_email": "jobs@minimal.co",
            "is_remote": "on",
            "description": "<script>evil()</script>Build fast server-rendered apps.",
        },
        follow_redirects=False,
    )
    assert resp.status_code == 200
    assert "Staff HTMX Developer" in resp.text
    assert "<script>" not in resp.text
