import json
from typing import Any

from pydantic import BaseModel, Field

from app.models import JobListing
from app.schemas.cv import CVContent, SkillGroup
from app.services.ai_client import AIConfig, complete_json


class DiffItem(BaseModel):
    id: str
    section: str  # "summary" | "experience" | "project" | "skills"
    target_id: str = ""
    bullet_index: int | None = None
    target_label: str = ""
    before: str = ""
    after: str = ""
    reason: str = ""


class ScreeningQA(BaseModel):
    question: str
    answer: str


class TailorResult(BaseModel):
    tailored_cv: CVContent
    diff_items: list[DiffItem] = Field(default_factory=list)
    match_score: int = 70
    missing_keywords: list[str] = Field(default_factory=list)
    cover_letter: str = ""
    screening_qa: list[ScreeningQA] = Field(default_factory=list)


def _compute_real_diffs(base_cv: CVContent, tailored_cv: CVContent, ai_reasons: dict[str, str]) -> list[DiffItem]:
    diffs: list[DiffItem] = []
    idx = 0

    if base_cv.summary.strip() != tailored_cv.summary.strip():
        diffs.append(
            DiffItem(
                id=f"diff-{idx}",
                section="summary",
                target_id="summary",
                bullet_index=None,
                target_label="Summary",
                before=base_cv.summary,
                after=tailored_cv.summary,
                reason=ai_reasons.get("summary", "Aligned summary wording with job requirements."),
            )
        )
        idx += 1

    base_exp_by_id = {e.id: e for e in base_cv.experience}
    for exp in tailored_cv.experience:
        orig = base_exp_by_id.get(exp.id)
        if not orig:
            continue
        for b_idx, (old_b, new_b) in enumerate(zip(orig.bullets, exp.bullets)):
            if old_b.strip() != new_b.strip():
                key = f"exp:{exp.id}:{b_idx}"
                diffs.append(
                    DiffItem(
                        id=f"diff-{idx}",
                        section="experience",
                        target_id=exp.id,
                        bullet_index=b_idx,
                        target_label=f"{orig.role} @ {orig.company} (Bullet {b_idx + 1})",
                        before=old_b,
                        after=new_b,
                        reason=ai_reasons.get(key, "Emphasized relevant skills from this role."),
                    )
                )
                idx += 1

    base_proj_by_id = {p.id: p for p in base_cv.projects}
    for proj in tailored_cv.projects:
        orig = base_proj_by_id.get(proj.id)
        if not orig:
            continue
        for b_idx, (old_b, new_b) in enumerate(zip(orig.bullets, proj.bullets)):
            if old_b.strip() != new_b.strip():
                key = f"proj:{proj.id}:{b_idx}"
                diffs.append(
                    DiffItem(
                        id=f"diff-{idx}",
                        section="project",
                        target_id=proj.id,
                        bullet_index=b_idx,
                        target_label=f"Project: {orig.name} (Bullet {b_idx + 1})",
                        before=old_b,
                        after=new_b,
                        reason=ai_reasons.get(key, "Aligned project impact with target role."),
                    )
                )
                idx += 1

    base_skills_flat = [f"{g.category}: {', '.join(g.items)}" for g in base_cv.skills if g.items]
    tailored_skills_flat = [f"{g.category}: {', '.join(g.items)}" for g in tailored_cv.skills if g.items]
    if base_skills_flat != tailored_skills_flat:
        diffs.append(
            DiffItem(
                id=f"diff-{idx}",
                section="skills",
                target_id="skills",
                bullet_index=None,
                target_label="Skills Ordering",
                before="\n".join(base_skills_flat),
                after="\n".join(tailored_skills_flat),
                reason=ai_reasons.get("skills", "Reordered existing skills to prioritize JD matches."),
            )
        )
        idx += 1

    return diffs


def _merge_grounded_cv(base_cv: CVContent, payload: dict[str, Any]) -> CVContent:
    """Apply AI edits strictly onto base_cv without allowing fabricated employers, degrees, or dates."""
    merged = base_cv.model_copy(deep=True)

    new_summary = payload.get("summary")
    if isinstance(new_summary, str) and new_summary.strip():
        merged.summary = new_summary.strip()

    # Skills: strictly constrain items to skills already present in base_cv (case-insensitive)
    base_skill_lookup = {
        item.strip().lower(): item.strip()
        for g in base_cv.skills
        for item in g.items
        if item.strip()
    }
    raw_skills = payload.get("skills")
    if isinstance(raw_skills, list) and raw_skills and base_skill_lookup:
        parsed_skills: list[SkillGroup] = []
        seen_lower: set[str] = set()
        for g in raw_skills:
            if isinstance(g, dict) and isinstance(g.get("items"), list):
                kept_items: list[str] = []
                for raw_item in g["items"]:
                    key = str(raw_item).strip().lower()
                    if key in base_skill_lookup and key not in seen_lower:
                        kept_items.append(base_skill_lookup[key])
                        seen_lower.add(key)
                if kept_items:
                    parsed_skills.append(
                        SkillGroup(category=str(g.get("category") or "Skills").strip(), items=kept_items)
                    )
        if parsed_skills:
            merged.skills = parsed_skills

    # Experience: ONLY update existing bullets 1-to-1 (preserving company, role, dates, location, bullet count)
    raw_exp = payload.get("experience")
    if isinstance(raw_exp, list):
        by_id = {str(item.get("id")): item for item in raw_exp if isinstance(item, dict) and item.get("id")}
        for idx, orig in enumerate(merged.experience):
            cand = by_id.get(orig.id)
            if cand is None and idx < len(raw_exp) and isinstance(raw_exp[idx], dict):
                cand = raw_exp[idx]
            if cand and isinstance(cand.get("bullets"), list) and orig.bullets:
                clean_bullets = [str(b).strip() for b in cand["bullets"] if str(b).strip()]
                if clean_bullets:
                    updated = list(orig.bullets)
                    for b_idx in range(min(len(orig.bullets), len(clean_bullets))):
                        updated[b_idx] = clean_bullets[b_idx]
                    orig.bullets = updated

    # Projects: ONLY update existing bullets 1-to-1
    raw_proj = payload.get("projects")
    if isinstance(raw_proj, list):
        by_id = {str(item.get("id")): item for item in raw_proj if isinstance(item, dict) and item.get("id")}
        for idx, orig in enumerate(merged.projects):
            cand = by_id.get(orig.id)
            if cand is None and idx < len(raw_proj) and isinstance(raw_proj[idx], dict):
                cand = raw_proj[idx]
            if cand and isinstance(cand.get("bullets"), list) and orig.bullets:
                clean_bullets = [str(b).strip() for b in cand["bullets"] if str(b).strip()]
                if clean_bullets:
                    updated = list(orig.bullets)
                    for b_idx in range(min(len(orig.bullets), len(clean_bullets))):
                        updated[b_idx] = clean_bullets[b_idx]
                    orig.bullets = updated

    return merged


async def tailor_cv_for_job(base_cv: CVContent, job: JobListing, ai_config: AIConfig) -> TailorResult:
    system_prompt = (
        "You are an honest, expert ATS resume coach. Tailor the candidate's CV to the job description.\n"
        "STRICT RULES:\n"
        "1. NEVER invent employers, job titles, dates, degrees, certifications, metrics, or skills the candidate does not have.\n"
        "2. Only rephrase summary and existing bullets, and reorder existing skills to highlight genuine matches.\n"
        "3. Put important skills/keywords from the job description that are NOT in the base CV into `missing_keywords`.\n"
        "4. Preserve exact `id` values on experience and project items.\n"
        "5. Return ONLY one valid JSON object with keys:\n"
        '{"match_score": 0-100, "missing_keywords": ["..."], "summary": "...", '
        '"skills": [{"category": "...", "items": ["..."]}], '
        '"experience": [{"id": "...", "bullets": ["..."]}], '
        '"projects": [{"id": "...", "bullets": ["..."]}], '
        '"diff_items": [{"section": "summary|experience|project", "target_id": "...", "bullet_index": 0, "reason": "..."}], '
        '"cover_letter": "concise 2-3 paragraph tailored cover letter", '
        '"screening_qa": [{"question": "...", "answer": "..."}]}'
    )
    user_prompt = (
        f"JOB TITLE: {job.title}\n"
        f"COMPANY: {job.company}\n"
        f"LOCATION: {job.location}\n"
        f"JOB DESCRIPTION:\n{(job.description_text or '')[:7000]}\n\n"
        f"CANDIDATE BASE CV (JSON):\n{json.dumps(base_cv.model_dump(), ensure_ascii=False)[:10000]}"
    )

    payload = await complete_json(ai_config, system_prompt, user_prompt, timeout=90.0)
    tailored_cv = _merge_grounded_cv(base_cv, payload)

    reasons: dict[str, str] = {}
    for d in payload.get("diff_items") or []:
        if not isinstance(d, dict):
            continue
        sec = str(d.get("section") or "")
        tid = str(d.get("target_id") or "")
        bidx = d.get("bullet_index")
        reason = str(d.get("reason") or "").strip()
        if not reason:
            continue
        if sec == "summary":
            reasons["summary"] = reason
        elif sec == "experience" and bidx is not None:
            reasons[f"exp:{tid}:{bidx}"] = reason
        elif sec == "project" and bidx is not None:
            reasons[f"proj:{tid}:{bidx}"] = reason

    diffs = _compute_real_diffs(base_cv, tailored_cv, reasons)

    raw_score = payload.get("match_score", 70)
    try:
        score = max(0, min(100, int(raw_score)))
    except (TypeError, ValueError):
        score = 70

    missing = [str(k).strip() for k in (payload.get("missing_keywords") or []) if str(k).strip()][:15]
    cover_letter = str(payload.get("cover_letter") or "").strip()
    qa_list: list[ScreeningQA] = []
    for item in payload.get("screening_qa") or []:
        if isinstance(item, dict) and item.get("question") and item.get("answer"):
            qa_list.append(ScreeningQA(question=str(item["question"]).strip(), answer=str(item["answer"]).strip()))

    return TailorResult(
        tailored_cv=tailored_cv,
        diff_items=diffs,
        match_score=score,
        missing_keywords=missing,
        cover_letter=cover_letter,
        screening_qa=qa_list[:6],
    )
