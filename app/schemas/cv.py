from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field


class CVLink(BaseModel):
    label: str = ""
    url: str = ""


class CVBasics(BaseModel):
    full_name: str = ""
    headline: str = ""
    email: str = ""
    phone: str = ""
    location: str = ""
    links: list[CVLink] = Field(default_factory=list)


class SkillGroup(BaseModel):
    category: str = "Skills"
    items: list[str] = Field(default_factory=list)


class ExperienceItem(BaseModel):
    id: str = Field(default_factory=lambda: f"exp-{uuid4().hex[:8]}")
    company: str = ""
    role: str = ""
    location: str = ""
    start_date: str = ""
    end_date: str = ""
    is_current: bool = False
    bullets: list[str] = Field(default_factory=list)


class ProjectItem(BaseModel):
    id: str = Field(default_factory=lambda: f"proj-{uuid4().hex[:8]}")
    name: str = ""
    url: str = ""
    tech_stack: list[str] = Field(default_factory=list)
    bullets: list[str] = Field(default_factory=list)


class EducationItem(BaseModel):
    id: str = Field(default_factory=lambda: f"edu-{uuid4().hex[:8]}")
    school: str = ""
    degree: str = ""
    field: str = ""
    start_date: str = ""
    end_date: str = ""
    details: str = ""


class CertificationItem(BaseModel):
    id: str = Field(default_factory=lambda: f"cert-{uuid4().hex[:8]}")
    name: str = ""
    issuer: str = ""
    date: str = ""


class CVContent(BaseModel):
    basics: CVBasics = Field(default_factory=CVBasics)
    summary: str = ""
    skills: list[SkillGroup] = Field(default_factory=list)
    experience: list[ExperienceItem] = Field(default_factory=list)
    projects: list[ProjectItem] = Field(default_factory=list)
    education: list[EducationItem] = Field(default_factory=list)
    certifications: list[CertificationItem] = Field(default_factory=list)


def empty_cv_content() -> CVContent:
    return CVContent()


def cv_from_dict(data: dict[str, Any] | None) -> CVContent:
    if not data:
        return empty_cv_content()
    return CVContent.model_validate(data)
