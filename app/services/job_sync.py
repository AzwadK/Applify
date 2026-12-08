import asyncio
import hashlib
from dataclasses import dataclass, field
from datetime import timedelta

import httpx
from sqlalchemy.orm import Session

from app.models import JobListing, JobSourceConfig, utcnow
from app.security import decrypt_secret
from app.services.job_sources import (
    SOURCE_FETCHERS,
    USER_AGENT,
    NormalizedJob,
    build_canonical_key,
    sanitize_url,
)


def _fit_external_id(raw_id: str) -> str:
    cleaned = (raw_id or "").strip()
    if len(cleaned) <= 255:
        return cleaned
    digest = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()
    return f"{cleaned[:180]}-{digest}"[:255]


@dataclass
class SyncReport:
    added_count: int = 0
    updated_count: int = 0
    deduped_count: int = 0
    per_source_counts: dict[str, int] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)


async def _fetch_one(
    client: httpx.AsyncClient,
    source_key: str,
    config_json: dict,
    secret: str,
) -> tuple[str, list[NormalizedJob] | None, str | None]:
    fetcher = SOURCE_FETCHERS.get(source_key)
    if fetcher is None:
        return source_key, None, f"Unknown source '{source_key}'"
    try:
        items = await fetcher(client, config_json or {}, secret)
        return source_key, items, None
    except Exception as exc:
        return source_key, None, str(exc)[:300]


async def sync_all_sources(
    session: Session,
    secret_key: str,
    source_keys: list[str] | None = None,
) -> SyncReport:
    query = session.query(JobSourceConfig).filter(JobSourceConfig.enabled.is_(True))
    if source_keys is not None:
        query = query.filter(JobSourceConfig.source_key.in_(source_keys))
    sources = query.order_by(JobSourceConfig.id.asc()).all()

    report = SyncReport()
    if not sources:
        return report

    async with httpx.AsyncClient(
        timeout=10.0,
        follow_redirects=True,
        headers={"User-Agent": USER_AGENT},
    ) as client:
        tasks = [
            _fetch_one(
                client,
                src.source_key,
                dict(src.config_json or {}),
                decrypt_secret(src.encrypted_secret or "", secret_key),
            )
            for src in sources
        ]
        results = await asyncio.gather(*tasks)

    now = utcnow()
    cutoff = now - timedelta(days=30)
    src_map = {s.source_key: s for s in sources}

    for source_key, jobs, err in results:
        src_row = src_map[source_key]
        src_row.last_synced_at = now
        if err is not None or jobs is None:
            src_row.last_error = err or "Unknown fetch error"
            report.errors[source_key] = src_row.last_error
            continue

        src_row.last_error = None
        src_row.last_count = len(jobs)
        report.per_source_counts[source_key] = len(jobs)

        for job in jobs:
            ext_id = _fit_external_id(job.external_id)
            safe_url = sanitize_url(job.apply_url)
            safe_title = job.title[:300]
            safe_company = job.company[:200]
            safe_location = job.location[:200]
            safe_salary = job.salary_text[:160] if job.salary_text else None
            safe_email = job.apply_email[:255] if job.apply_email else None

            existing = (
                session.query(JobListing)
                .filter_by(source=job.source, external_id=ext_id)
                .first()
            )
            if existing is not None:
                existing.title = safe_title
                existing.company = safe_company or existing.company
                existing.location = safe_location or existing.location
                existing.is_remote = job.is_remote
                existing.category = job.category
                existing.tags_json = job.tags
                if safe_salary:
                    existing.salary_text = safe_salary
                if job.description_text:
                    existing.description_text = job.description_text
                if safe_url:
                    existing.apply_url = safe_url
                if safe_email and not existing.apply_email:
                    existing.apply_email = safe_email
                existing.fetched_at = now
                report.updated_count += 1
                continue

            canonical = build_canonical_key(safe_company, safe_title)
            if canonical:
                dup = (
                    session.query(JobListing)
                    .filter(
                        JobListing.canonical_key == canonical,
                        JobListing.fetched_at >= cutoff,
                    )
                    .first()
                )
                if dup is not None:
                    alts = list(dup.alternate_sources_json or [])
                    if not any(a.get("source") == job.source for a in alts):
                        alts.append({"source": job.source, "url": safe_url or ""})
                        dup.alternate_sources_json = alts
                    if not dup.apply_email and safe_email:
                        dup.apply_email = safe_email
                    if not dup.salary_text and safe_salary:
                        dup.salary_text = safe_salary
                    report.deduped_count += 1
                    continue

            session.add(
                JobListing(
                    source=job.source,
                    external_id=ext_id,
                    canonical_key=canonical,
                    alternate_sources_json=[],
                    title=safe_title,
                    company=safe_company,
                    location=safe_location,
                    is_remote=job.is_remote,
                    category=job.category,
                    tags_json=job.tags,
                    salary_text=safe_salary,
                    description_text=job.description_text,
                    apply_url=safe_url,
                    apply_email=safe_email,
                    published_at=job.published_at or now,
                    fetched_at=now,
                )
            )
            session.flush()
            report.added_count += 1

    session.commit()
    return report
