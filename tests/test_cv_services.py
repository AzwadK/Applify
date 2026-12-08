import io

import docx
import httpx
import respx

from app.schemas.cv import CVBasics, CVContent, EducationItem, ExperienceItem, ProjectItem, SkillGroup
from app.services.ai_client import AIConfig
from app.services.cv_importer import extract_text_from_upload, parse_cv_text
from app.services.pdf_generator import render_cv_pdf


def _sample_cv() -> CVContent:
    return CVContent(
        basics=CVBasics(
            full_name="Søren Müller",
            headline="Senior Backend Engineer",
            email="soren@example.com",
            phone="+41 44 123 4567",
            location="Zürich / München / São Paulo",
            links=[{"label": "GitHub", "url": "https://github.com/soren"}],
        ),
        summary="Backend engineer specializing in Python, FastAPI & distributed APIs.",
        skills=[SkillGroup(category="Languages", items=["Python", "SQL", "Go"])],
        experience=[
            ExperienceItem(
                id="exp-1",
                company="Alpine Tech GmbH",
                role="Senior Python Engineer",
                location="Zürich, CH",
                start_date="2022-01",
                end_date="Present",
                is_current=True,
                bullets=["Built FastAPI microservices serving 2M requests/day & cut p95 latency by 35%."],
            )
        ],
        projects=[
            ProjectItem(
                id="proj-1",
                name="OpenQueue",
                url="https://github.com/soren/openqueue",
                tech_stack=["Python", "PostgreSQL"],
                bullets=["Designed lightweight job queue with zero external broker dependencies."],
            )
        ],
        education=[
            EducationItem(
                id="edu-1",
                school="ETH Zürich",
                degree="B.Sc.",
                field="Computer Science",
                start_date="2016",
                end_date="2020",
                details="Focus on Distributed Systems",
            )
        ],
    )


def test_render_cv_pdf_classic_and_modern_with_unicode_accents():
    cv = _sample_cv()
    for tpl in ("classic_ats", "modern_clean"):
        pdf_bytes = render_cv_pdf(cv, template=tpl)
        assert pdf_bytes.startswith(b"%PDF")
        extracted = extract_text_from_upload("out.pdf", pdf_bytes)
        assert "Müller" in extracted
        assert "Zürich" in extracted
        assert "São Paulo" in extracted
        assert "Alpine Tech GmbH" in extracted


async def test_extract_text_from_docx_and_fallback_import_without_ai():
    doc = docx.Document()
    doc.add_paragraph("Ada Lovelace")
    doc.add_paragraph("ada@example.com | London, UK")
    doc.add_paragraph("Experienced systems engineer building reliable analytical engines.")
    buf = io.BytesIO()
    doc.save(buf)

    raw = extract_text_from_upload("resume.docx", buf.getvalue())
    assert "Ada Lovelace" in raw
    parsed = await parse_cv_text(raw, ai_config=None)
    assert isinstance(parsed, CVContent)
    assert "Ada Lovelace" in parsed.basics.full_name or "Ada Lovelace" in parsed.summary
    assert parsed.basics.email == "ada@example.com"


@respx.mock
async def test_parse_cv_text_with_mocked_ai():
    respx.post("http://localhost:11434/v1/chat/completions").mock(
        return_value=httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": '{"basics":{"full_name":"Azwad Khan","headline":"Full-Stack Engineer","email":"azwad@example.com","phone":"","location":"Dhaka","links":[]},"summary":"Builds fast web apps.","skills":[{"category":"Backend","items":["Python","FastAPI"]}],"experience":[{"id":"exp-1","company":"Acme","role":"Engineer","location":"Remote","start_date":"2023","end_date":"Present","is_current":true,"bullets":["Shipped HTMX portal."]}],"projects":[],"education":[],"certifications":[]}'
                        }
                    }
                ]
            },
        )
    )
    cfg = AIConfig(provider_type="ollama", base_url="http://localhost:11434/v1", api_key="", model_name="llama3.2")
    cv = await parse_cv_text("Azwad Khan raw resume text", ai_config=cfg)
    assert cv.basics.full_name == "Azwad Khan"
    assert cv.experience[0].company == "Acme"
