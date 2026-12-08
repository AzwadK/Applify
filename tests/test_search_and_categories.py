from app.models import JobListing
from app.services.categories import CATEGORIES, normalize_category, recategorize_all_jobs


def test_qa_category_exists_and_title_first_categorization():
    assert "Quality Assurance" in CATEGORIES

    # Title must win over noisy tags like "cloud", "operations", "devops"
    assert (
        normalize_category(
            raw_category="DevOps",
            title="Quality Assurance Engineer (Enterprise Solutions)",
            tags=["cloud", "enterprise", "saas"],
        )
        == "Quality Assurance"
    )
    assert (
        normalize_category(
            raw_category="Operations",
            title="Test Engineer",
            tags=["operations", "engineering"],
        )
        == "Quality Assurance"
    )
    assert normalize_category("", "Senior Agile Test Engineer", ["java", "selenium"]) == "Quality Assurance"
    assert normalize_category("", "SDET - Playwright & Python", ["python"]) == "Quality Assurance"
    assert normalize_category("", "Director of Quality", []) == "Quality Assurance"
    assert normalize_category("", "QA Automation Analyst", ["cypress"]) == "Quality Assurance"

    # Non-QA automation roles must NOT be misclassified as QA
    assert normalize_category("", "Marketing Automation Engineer", ["hubspot"]) == "Marketing & Growth"
    assert normalize_category("", "AI Automation Engineer", ["llm", "python"]) == "AI & Data"

    # Previously "Other" roles now classified cleanly
    assert normalize_category("", "Customer Service Representative", []) == "Sales & Ops"
    assert normalize_category("", "Sr Counsel", ["exec"]) == "Sales & Ops"
    assert normalize_category("", "Solutions Architect, EMEA", ["cloud"]) == "DevOps & Cloud"


def test_recategorize_all_jobs_updates_existing_rows(db_session):
    j1 = JobListing(
        source="remoteok",
        external_id="rc-1",
        title="Quality Assurance Engineer",
        company="Acme",
        category="DevOps & Cloud",
        tags_json=["cloud"],
    )
    j2 = JobListing(
        source="arbeitnow",
        external_id="rc-2",
        title="Customer Service Representative",
        company="HelpCo",
        category="Other",
        tags_json=[],
    )
    db_session.add_all([j1, j2])
    db_session.commit()

    changed = recategorize_all_jobs(db_session)
    assert changed == 2
    assert db_session.query(JobListing).filter_by(id=j1.id).one().category == "Quality Assurance"
    assert db_session.query(JobListing).filter_by(id=j2.id).one().category == "Sales & Ops"


def test_multiword_tag_and_synonym_search_and_active_filter_hint(authed_client, test_app):
    with test_app.state.session_factory() as s:
        s.add_all(
            [
                JobListing(
                    source="remotive",
                    external_id="s-1",
                    title="Senior QA Automation Engineer",
                    company="TestFlow",
                    location="Worldwide",
                    is_remote=True,
                    category="Quality Assurance",
                    tags_json=["playwright", "cypress", "qa"],
                    description_text="Own end-to-end automated testing for web apps.",
                ),
                JobListing(
                    source="arbeitnow",
                    external_id="s-2",
                    title="Quality Assurance Lead",
                    company="EuroSoft",
                    location="Berlin, Germany",
                    is_remote=True,
                    category="Quality Assurance",
                    tags_json=["selenium", "testing"],
                    description_text="Lead software quality assurance processes.",
                ),
            ]
        )
        s.commit()

    # Multi-word search "software quality assurance" matches both QA roles cleanly
    r1 = authed_client.get(
        "/jobs?q=software+quality+assurance",
        headers={"HX-Request": "true", "HX-Target": "jobs-list"},
    )
    assert r1.status_code == 200
    assert "Quality Assurance Lead" in r1.text

    # Searching "qa" finds Quality Assurance Lead via synonym expansion too
    r2 = authed_client.get(
        "/jobs?q=qa",
        headers={"HX-Request": "true", "HX-Target": "jobs-list"},
    )
    assert "Senior QA Automation Engineer" in r2.text
    assert "Quality Assurance Lead" in r2.text

    # Searching tag "playwright" matches via tags_json
    r3 = authed_client.get(
        "/jobs?q=playwright",
        headers={"HX-Request": "true", "HX-Target": "jobs-list"},
    )
    assert "Senior QA Automation Engineer" in r3.text
    assert "Quality Assurance Lead" not in r3.text

    # When stuck source filter returns 0 results, UI explicitly offers Clear Filters
    r4 = authed_client.get(
        "/jobs?q=qa&source=jsearch",
        headers={"HX-Request": "true", "HX-Target": "jobs-list"},
    )
    assert "Clear all filters" in r4.text
    assert "jsearch" in r4.text.lower()


def test_predictive_search_suggest_endpoint(authed_client, test_app):
    with test_app.state.session_factory() as s:
        s.add_all(
            [
                JobListing(
                    source="remotive",
                    external_id="p-1",
                    title="Senior Quality Assurance Engineer",
                    company="QACorp",
                    category="Quality Assurance",
                    tags_json=["playwright", "qa"],
                ),
                JobListing(
                    source="remotive",
                    external_id="p-2",
                    title="Playwright Test Specialist",
                    company="PlayLabs",
                    category="Quality Assurance",
                    tags_json=["playwright", "typescript"],
                ),
            ]
        )
        s.commit()

    resp = authed_client.get("/jobs/suggest?q=qua")
    assert resp.status_code == 200
    assert "Quality Assurance" in resp.text
    assert "Senior Quality Assurance Engineer" in resp.text

    resp_tag = authed_client.get("/jobs/suggest?q=play")
    assert resp_tag.status_code == 200
    assert "Playwright Test Specialist" in resp_tag.text
    assert "playwright" in resp_tag.text.lower()
