from app.models import Application, JobListing


def test_tracker_kanban_and_table_views_and_metrics(authed_client, test_app):
    with test_app.state.session_factory() as s:
        jobs = [
            JobListing(source="remotive", external_id=f"tr-{i}", title=f"Role {i}", company=f"Co {i}")
            for i in range(4)
        ]
        s.add_all(jobs)
        s.flush()
        s.add_all(
            [
                Application(job_id=jobs[0].id, status="saved"),
                Application(job_id=jobs[1].id, status="applied"),
                Application(job_id=jobs[2].id, status="interview", match_score=90),
                Application(job_id=jobs[3].id, status="offer", match_score=95),
            ]
        )
        s.commit()

    kanban = authed_client.get("/applications?view=kanban")
    assert kanban.status_code == 200
    assert "Role 0" in kanban.text and "Role 2" in kanban.text and "Role 3" in kanban.text
    assert "kanban-board" in kanban.text

    table = authed_client.get("/applications?view=table")
    assert table.status_code == 200
    assert "Role 1" in table.text and "<table" in table.text


def test_status_transition_sets_applied_at_notes_and_delete(authed_client, test_app):
    with test_app.state.session_factory() as s:
        job = JobListing(source="manual", external_id="tr-x", title="Staff Dev", company="TrackCo")
        s.add(job)
        s.flush()
        app_row = Application(job_id=job.id, status="tailored")
        s.add(app_row)
        s.commit()
        app_id = app_row.id

    st = authed_client.post(f"/applications/{app_id}/status", data={"status": "applied", "view": "kanban"})
    assert st.status_code == 200
    with test_app.state.session_factory() as s:
        row = s.query(Application).filter_by(id=app_id).one()
        assert row.status == "applied"
        assert row.applied_at is not None

    nt = authed_client.post(f"/applications/{app_id}/notes", data={"notes": "Phone screen Tuesday"})
    assert nt.status_code == 200
    with test_app.state.session_factory() as s:
        assert s.query(Application).filter_by(id=app_id).one().notes == "Phone screen Tuesday"

    dl = authed_client.delete(f"/applications/{app_id}")
    assert dl.status_code == 200
    with test_app.state.session_factory() as s:
        assert s.query(Application).filter_by(id=app_id).first() is None
