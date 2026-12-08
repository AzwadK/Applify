import html
import re
from uuid import uuid4

import httpx
from sqlalchemy.orm import Session

from app.models import JobListing, utcnow
from app.services.categories import normalize_category
from app.services.job_sources import (
    USER_AGENT,
    NormalizedJob,
    build_canonical_key,
    extract_apply_email,
    sanitize_description,
    sanitize_url,
)

TITLE_RE = re.compile(r"<title[^>]*>([\s\S]*?)</title>", re.IGNORECASE)
H1_RE = re.compile(r"<h1[^>]*>([\s\S]*?)</h1>", re.IGNORECASE)
OG_SITE_RE = re.compile(
    r'<meta[^>]+property=["\']og:site_name["\'][^>]+content=["\']([^"\']+)["\']', re.IGNORECASE
)


async def import_job_from_url(url: str) -> NormalizedJob:
    clean_url = url.strip()
    if not clean_url.startswith(("http://", "https://")):
        raise ValueError("Please provide a valid http:// or https:// job URL.")

    async with httpx.AsyncClient(
        timeout=12.0,
        follow_redirects=True,
        headers={"User-Agent": USER_AGENT},
    ) as client:
        resp = await client.get(clean_url)
        resp.raise_for_status()
        body = resp.text

    title_match = H1_RE.search(body) or TITLE_RE.search(body)
    raw_title = html.unescape(re.sub(r"<[^>]+>", "", title_match.group(1)).strip()) if title_match else ""
    og_site = OG_SITE_RE.search(body)
    company = html.unescape(og_site.group(1).strip()) if og_site else ""

    if not company and " — " in raw_title:
        parts = [p.strip() for p in raw_title.split(" — ", 1)]
        raw_title, company = parts[0], parts[1]
    elif not company and " | " in raw_title:
        parts = [p.strip() for p in raw_title.split(" | ", 1)]
        raw_title, company = parts[0], parts[1]

    desc = sanitize_description(body)
    title = raw_title[:250] or "Imported Job"
    return NormalizedJob(
        source="manual",
        external_id=f"url-{uuid4().hex[:12]}",
        title=title,
        company=company[:180],
        location="Remote" if "remote" in desc.lower() else "See listing",
        is_remote="remote" in (title + " " + desc).lower(),
        category=normalize_category("", title, []),
        tags=["Imported"],
        description_text=desc,
        apply_url=clean_url,
        apply_email=extract_apply_email(desc, clean_url),
        published_at=utcnow(),
    )


def create_manual_job(
    session: Session,
    title: str,
    company: str,
    description: str,
    apply_url: str | None = None,
    location: str = "",
    is_remote: bool = True,
    category: str | None = None,
    apply_email: str | None = None,
    source: str = "manual",
) -> JobListing:
    clean_desc = sanitize_description(description)
    clean_title = title.strip()[:300] or "Untitled Role"
    clean_company = company.strip()[:200]
    raw_url = (apply_url or "").strip() or None
    clean_url = sanitize_url(raw_url)
    detected_email = ((apply_email or "").strip() or extract_apply_email(clean_desc, raw_url) or "")[:255] or None
    resolved_cat = category.strip() if category and category.strip() else normalize_category("", clean_title, [])
    clean_source = re.sub(r"[^a-z0-9_-]+", "", (source or "manual").lower())[:32] or "manual"
    row = JobListing(
        source=clean_source,
        external_id=f"{clean_source}-{uuid4().hex[:12]}",
        canonical_key=build_canonical_key(clean_company, clean_title),
        alternate_sources_json=[],
        title=clean_title,
        company=clean_company,
        location=(location.strip() or ("Remote" if is_remote else "Not specified"))[:200],
        is_remote=is_remote,
        category=resolved_cat,
        tags_json=[clean_source.title()],
        description_text=clean_desc,
        apply_url=clean_url,
        apply_email=detected_email,
        published_at=utcnow(),
        fetched_at=utcnow(),
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row
