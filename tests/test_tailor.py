import httpx
import respx

from app.models import JobListing
from app.schemas.cv import CVBasics, CVContent, EducationItem, ExperienceItem, SkillGroup
from app.services.ai_client import AIConfig
from app.services.tailor import tailor_cv_for_job


@respx.mock
async def test_tailor_cv_returns_validated_diff_score_and_preserves_employers():
    base_cv = CVContent(
        basics=CVBasics(full_name="Azwad Khan", headline="Backend Engineer", email="azwad@example.com"),
        summary="Python developer building web backends.",
        skills=[SkillGroup(category="Backend", items=["Python", "FastAPI", "PostgreSQL"])],
        experience=[
            ExperienceItem(
                id="exp-1",
                company="RealCorp",
                role="Backend Engineer",
                location="Remote",
                start_date="2022-01",
                end_date="Present",
                is_current=True,
                bullets=["Built REST APIs in Python and PostgreSQL."],
            )
        ],
        education=[
            EducationItem(
                id="edu-1",
                school="State University",
                degree="B.Sc.",
                field="CS",
                start_date="2018",
                end_date="2022",
            )
        ],
    )
    job = JobListing(
        source="remotive",
        external_id="99",
        title="Senior FastAPI Engineer",
        company="StripeLike",
        description_text="Looking for FastAPI, PostgreSQL, and Kubernetes experience.",
    )
    # Even if LLM tries to tamper with employer name or add fake employer, guardrails preserve real employer/dates
    mock_payload = {
        "match_score": 84,
        "missing_keywords": ["Kubernetes"],
        "summary": "Backend engineer specializing in high-throughput Python, FastAPI, and PostgreSQL APIs.",
        "skills": [{"category": "Backend", "items": ["FastAPI", "Python", "PostgreSQL"]}],
        "experience": [
            {
                "id": "exp-1",
                "company": "InventedCorp",
                "role": "Backend Engineer",
                "location": "Remote",
                "start_date": "2020-01",
                "end_date": "Present",
                "bullets": ["Architected high-throughput FastAPI and PostgreSQL REST APIs."],
            }
        ],
        "projects": [],
        "diff_items": [
            {
                "id": "diff-0",
                "section": "summary",
                "target_id": "summary",
                "bullet_index": None,
                "target_label": "Summary",
                "before": "Python developer building web backends.",
                "after": "Backend engineer specializing in high-throughput Python, FastAPI, and PostgreSQL APIs.",
                "reason": "Highlights FastAPI and PostgreSQL upfront.",
            }
        ],
        "cover_letter": "Dear StripeLike team, I build FastAPI and PostgreSQL services...",
        "screening_qa": [
            {"question": "Why this role?", "answer": "Strong overlap with FastAPI and PostgreSQL."}
        ],
    }
    respx.post("http://localhost:11434/v1/chat/completions").mock(
        return_value=httpx.Response(
            200,
            json={"choices": [{"message": {"content": __import__("json").dumps(mock_payload)}}]},
        )
    )
    cfg = AIConfig(provider_type="ollama", base_url="http://localhost:11434/v1", api_key="", model_name="llama3.2")
    result = await tailor_cv_for_job(base_cv, job, cfg)

    assert result.match_score == 84
    assert "Kubernetes" in result.missing_keywords
    assert result.tailored_cv.experience[0].company == "RealCorp"
    assert result.tailored_cv.experience[0].start_date == "2022-01"
    assert "FastAPI" in result.tailored_cv.experience[0].bullets[0]
    assert result.cover_letter.startswith("Dear StripeLike")
    assert len(result.diff_items) >= 1
