from app.models import CVProfile


def test_cv_crud_duplicate_category_default_and_pdf_download(authed_client, test_app):
    # Create CV
    create_resp = authed_client.post(
        "/cvs/new",
        data={
            "title": "Backend Python CV",
            "category": "Software Engineering",
            "is_default_for_category": "on",
            "is_global_default": "on",
            "full_name": "Azwad Khan",
            "headline": "Backend Engineer",
            "email": "azwad@example.com",
            "phone": "+1 555 0100",
            "location": "Remote",
            "summary": "Python & HTMX engineer.",
            "links_text": "GitHub | https://github.com/AzwadK",
            "skills_text": "Backend: Python, FastAPI, SQL",
            "exp_company": ["Acme Corp"],
            "exp_role": ["Senior Engineer"],
            "exp_location": ["Remote"],
            "exp_start": ["2022"],
            "exp_end": ["Present"],
            "exp_bullets": ["Scaled API throughput 3x\nReduced cloud cost by 40%"],
        },
        follow_redirects=False,
    )
    assert create_resp.status_code == 303

    with test_app.state.session_factory() as s:
        cv = s.query(CVProfile).filter_by(title="Backend Python CV").one()
        cv_id = cv.id
        assert cv.is_default_for_category is True
        assert cv.content_json["basics"]["full_name"] == "Azwad Khan"
        assert len(cv.content_json["experience"][0]["bullets"]) == 2

    # List page renders CV
    list_resp = authed_client.get("/cvs")
    assert list_resp.status_code == 200
    assert "Backend Python CV" in list_resp.text

    # Download Base PDF
    pdf_resp = authed_client.get(f"/cvs/{cv_id}/pdf?template=modern_clean")
    assert pdf_resp.status_code == 200
    assert pdf_resp.headers["content-type"] == "application/pdf"
    assert pdf_resp.content.startswith(b"%PDF")

    # Duplicate CV
    dup_resp = authed_client.post(f"/cvs/{cv_id}/duplicate", follow_redirects=False)
    assert dup_resp.status_code == 303
    with test_app.state.session_factory() as s:
        assert s.query(CVProfile).count() == 2
