import io
import json
import re

import docx
from pypdf import PdfReader

from app.schemas.cv import CVBasics, CVContent, SkillGroup, cv_from_dict
from app.services.ai_client import AIConfig, AIProviderError, complete_json

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"(?:\+?\d[\d\s().-]{7,}\d)")


def extract_text_from_upload(filename: str, data: bytes) -> str:
    lower = (filename or "").lower()
    if lower.endswith(".pdf"):
        reader = PdfReader(io.BytesIO(data))
        pages = [(page.extract_text() or "").strip() for page in reader.pages]
        return "\n\n".join(p for p in pages if p)
    if lower.endswith(".docx"):
        document = docx.Document(io.BytesIO(data))
        lines = [p.text.strip() for p in document.paragraphs if p.text.strip()]
        for table in document.tables:
            for row in table.rows:
                cells = [c.text.strip() for c in row.cells if c.text.strip()]
                if cells:
                    lines.append(" | ".join(cells))
        return "\n".join(lines)
    return data.decode("utf-8", errors="ignore").strip()


def _fallback_parse(raw_text: str) -> CVContent:
    lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
    email_match = EMAIL_RE.search(raw_text)
    phone_match = PHONE_RE.search(raw_text)
    full_name = lines[0][:100] if lines else ""
    summary = "\n".join(lines[:12])[:1500]
    return CVContent(
        basics=CVBasics(
            full_name=full_name,
            email=email_match.group(0) if email_match else "",
            phone=phone_match.group(0).strip() if phone_match else "",
        ),
        summary=summary,
        skills=[SkillGroup(category="General", items=[])],
    )


async def parse_cv_text(raw_text: str, ai_config: AIConfig | None) -> CVContent:
    cleaned = raw_text.strip()
    if not cleaned:
        return CVContent()
    if ai_config is None:
        return _fallback_parse(cleaned)

    system_prompt = (
        "You are a precise resume parser. Extract the user's resume text into strict JSON matching "
        "this schema without inventing any facts:\n"
        '{"basics":{"full_name":"","headline":"","email":"","phone":"","location":"","links":[{"label":"","url":""}]},'
        '"summary":"","skills":[{"category":"","items":[""]}],'
        '"experience":[{"id":"exp-1","company":"","role":"","location":"","start_date":"","end_date":"","is_current":false,"bullets":[""]}],'
        '"projects":[{"id":"proj-1","name":"","url":"","tech_stack":[""],"bullets":[""]}],'
        '"education":[{"id":"edu-1","school":"","degree":"","field":"","start_date":"","end_date":"","details":""}],'
        '"certifications":[{"id":"cert-1","name":"","issuer":"","date":""}]}\n'
        "Return ONLY valid JSON."
    )
    user_prompt = f"Parse this resume text into the exact JSON structure:\n\n{cleaned[:14000]}"
    try:
        payload = await complete_json(ai_config, system_prompt, user_prompt, timeout=60.0)
        return cv_from_dict(payload)
    except (AIProviderError, ValueError, json.JSONDecodeError):
        return _fallback_parse(cleaned)
