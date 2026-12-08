import html
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.services.categories import normalize_category

USER_AGENT = "Applify/0.1 (Personal Job Application Manager; +https://github.com/AzwadK/Applify)"
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
SLUG_RE = re.compile(r"[^a-z0-9]+")


@dataclass
class NormalizedJob:
    source: str
    external_id: str
    title: str
    company: str = ""
    location: str = "Worldwide"
    is_remote: bool = True
    category: str = "Other"
    tags: list[str] = field(default_factory=list)
    salary_text: str | None = None
    description_text: str = ""
    apply_url: str | None = None
    apply_email: str | None = None
    published_at: datetime | None = None


class _SafeTextExtractor(HTMLParser):
    BLOCK_TAGS = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "tr", "section", "article"}
    SKIP_TAGS = {"script", "style", "noscript", "iframe", "svg"}

    def __init__(self) -> None:
        super().__init__()
        self._skip_depth = 0
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        t = tag.lower()
        if t in self.SKIP_TAGS:
            self._skip_depth += 1
        elif self._skip_depth == 0:
            if t == "li":
                self._parts.append("\n• ")
            elif t in self.BLOCK_TAGS:
                self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self.SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
        elif self._skip_depth == 0 and t in self.BLOCK_TAGS:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0:
            self._parts.append(data)

    def get_text(self) -> str:
        raw = html.unescape("".join(self._parts))
        lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in raw.splitlines()]
        collapsed: list[str] = []
        blank_run = 0
        for ln in lines:
            if not ln:
                blank_run += 1
                if blank_run <= 1 and collapsed:
                    collapsed.append("")
            else:
                blank_run = 0
                collapsed.append(ln)
        return "\n".join(collapsed).strip()


def sanitize_description(html_or_text: str) -> str:
    if not html_or_text:
        return ""
    parser = _SafeTextExtractor()
    parser.feed(html_or_text)
    parser.close()
    return parser.get_text()[:25000]


def sanitize_url(url: str | None) -> str | None:
    if not url:
        return None
    cleaned = url.strip()
    try:
        parsed = urlsplit(cleaned)
    except ValueError:
        return None
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return None
    return cleaned


def extract_apply_email(text: str, apply_url: str | None = None) -> str | None:
    if apply_url and apply_url.lower().startswith("mailto:"):
        addr = apply_url[7:].split("?", 1)[0].strip()
        if EMAIL_RE.fullmatch(addr):
            return addr
    if text:
        match = EMAIL_RE.search(text)
        if match:
            return match.group(0)
    return None


def _slug(val: str) -> str:
    return SLUG_RE.sub("-", (val or "").lower()).strip("-")


def build_canonical_key(company: str, title: str) -> str | None:
    c = _slug(company)
    t = _slug(title)
    if not c or not t:
        return None
    return f"{c}|{t}"[:300]


def _parse_dt(val: Any) -> datetime | None:
    if val is None or val == "":
        return None
    if isinstance(val, (int, float)):
        try:
            return datetime.fromtimestamp(float(val), tz=UTC).replace(tzinfo=None)
        except (ValueError, OSError):
            return None
    s = str(val).strip()
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt.astimezone(UTC).replace(tzinfo=None) if dt.tzinfo else dt
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(s)
        return dt.astimezone(UTC).replace(tzinfo=None) if dt.tzinfo else dt
    except (TypeError, ValueError):
        return None


async def fetch_remoteok(client: httpx.AsyncClient, config: dict, secret: str) -> list[NormalizedJob]:
    limit = int(config.get("limit", 40))
    resp = await client.get("https://remoteok.com/api")
    resp.raise_for_status()
    rows = resp.json()
    jobs: list[NormalizedJob] = []
    for item in rows:
        if not isinstance(item, dict) or not item.get("position"):
            continue
        tags = [str(t) for t in (item.get("tags") or []) if t]
        desc = sanitize_description(str(item.get("description") or ""))
        apply_url = str(item.get("apply_url") or item.get("url") or "")
        sal_min, sal_max = item.get("salary_min"), item.get("salary_max")
        salary = f"${sal_min:,} - ${sal_max:,}" if sal_min and sal_max else None
        title = str(item["position"]).strip()
        jobs.append(
            NormalizedJob(
                source="remoteok",
                external_id=str(item.get("id") or item.get("slug") or title),
                title=title,
                company=str(item.get("company") or "").strip(),
                location=str(item.get("location") or "Worldwide").strip() or "Worldwide",
                is_remote=True,
                category=normalize_category("", title, tags),
                tags=tags[:12],
                salary_text=salary,
                description_text=desc,
                apply_url=sanitize_url(apply_url),
                apply_email=extract_apply_email(desc, apply_url),
                published_at=_parse_dt(item.get("date") or item.get("epoch")),
            )
        )
        if len(jobs) >= limit:
            break
    return jobs


async def fetch_remotive(client: httpx.AsyncClient, config: dict, secret: str) -> list[NormalizedJob]:
    limit = int(config.get("limit", 40))
    resp = await client.get("https://remotive.com/api/remote-jobs", params={"limit": limit})
    resp.raise_for_status()
    raw_items = list(resp.json().get("jobs", [])[:limit])

    # Best-effort supplemental fetch for dedicated QA roles so QA isn't drowned out by general feeds
    try:
        qa_resp = await client.get("https://remotive.com/api/remote-jobs", params={"category": "qa", "limit": 25})
        if qa_resp.status_code == 200:
            seen_ids = {str(x.get("id")) for x in raw_items}
            for item in qa_resp.json().get("jobs", [])[:25]:
                if str(item.get("id")) not in seen_ids:
                    raw_items.append(item)
    except Exception:
        pass

    jobs: list[NormalizedJob] = []
    for item in raw_items:
        tags = [str(t) for t in (item.get("tags") or []) if t]
        desc = sanitize_description(str(item.get("description") or ""))
        url = str(item.get("url") or "")
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        jobs.append(
            NormalizedJob(
                source="remotive",
                external_id=str(item.get("id") or url),
                title=title,
                company=str(item.get("company_name") or "").strip(),
                location=str(item.get("candidate_required_location") or "Worldwide").strip() or "Worldwide",
                is_remote=True,
                category=normalize_category(str(item.get("category") or ""), title, tags),
                tags=tags[:12],
                salary_text=str(item.get("salary") or "").strip() or None,
                description_text=desc,
                apply_url=sanitize_url(url),
                apply_email=extract_apply_email(desc, url),
                published_at=_parse_dt(item.get("publication_date")),
            )
        )
    return jobs


async def fetch_arbeitnow(client: httpx.AsyncClient, config: dict, secret: str) -> list[NormalizedJob]:
    max_pages = max(1, min(3, int(config.get("max_pages", 2))))
    jobs: list[NormalizedJob] = []
    for page in range(1, max_pages + 1):
        params = {"page": page} if page > 1 else None
        resp = await client.get("https://www.arbeitnow.com/api/job-board-api", params=params)
        resp.raise_for_status()
        payload = resp.json()
        items = payload.get("data", [])
        if not items:
            break
        for item in items:
            tags = [str(t) for t in (item.get("tags") or []) if t]
            desc = sanitize_description(str(item.get("description") or ""))
            url = str(item.get("url") or "")
            title = str(item.get("title") or "").strip()
            if not title:
                continue
            jobs.append(
                NormalizedJob(
                    source="arbeitnow",
                    external_id=str(item.get("slug") or url),
                    title=title,
                    company=str(item.get("company_name") or "").strip(),
                    location=str(item.get("location") or "Europe").strip() or "Europe",
                    is_remote=bool(item.get("remote", False)),
                    category=normalize_category("", title, tags),
                    tags=tags[:12],
                    salary_text=None,
                    description_text=desc,
                    apply_url=url or None,
                    apply_email=extract_apply_email(desc, url),
                    published_at=_parse_dt(item.get("created_at")),
                )
            )
        if not (payload.get("links") or {}).get("next"):
            break
    return jobs


async def fetch_jobicy(client: httpx.AsyncClient, config: dict, secret: str) -> list[NormalizedJob]:
    limit = int(config.get("limit", 40))
    resp = await client.get("https://jobicy.com/api/v2/remote-jobs", params={"count": min(limit, 50)})
    resp.raise_for_status()
    jobs: list[NormalizedJob] = []
    for item in resp.json().get("jobs", [])[:limit]:
        raw_ind = item.get("jobIndustry") or []
        tags = [html.unescape(str(t)) for t in raw_ind if t] if isinstance(raw_ind, list) else []
        desc = sanitize_description(str(item.get("jobDescription") or item.get("jobExcerpt") or ""))
        url = str(item.get("url") or "")
        title = html.unescape(str(item.get("jobTitle") or "").strip())
        if not title:
            continue
        sal_min = item.get("annualSalaryMin")
        sal_max = item.get("annualSalaryMax")
        curr = item.get("salaryCurrency") or "USD"
        salary = f"{curr} {sal_min} - {sal_max}" if sal_min and sal_max else None
        jobs.append(
            NormalizedJob(
                source="jobicy",
                external_id=str(item.get("id") or url),
                title=title,
                company=html.unescape(str(item.get("companyName") or "").strip()),
                location=str(item.get("jobGeo") or "Worldwide").strip() or "Worldwide",
                is_remote=True,
                category=normalize_category(" ".join(tags), title, tags),
                tags=tags[:12],
                salary_text=salary,
                description_text=desc,
                apply_url=sanitize_url(url),
                apply_email=extract_apply_email(desc, url),
                published_at=_parse_dt(item.get("pubDate")),
            )
        )
    return jobs


async def fetch_himalayas(client: httpx.AsyncClient, config: dict, secret: str) -> list[NormalizedJob]:
    limit = int(config.get("limit", 40))
    resp = await client.get("https://himalayas.app/jobs/api", params={"limit": min(limit, 50)})
    resp.raise_for_status()
    jobs: list[NormalizedJob] = []
    for item in resp.json().get("jobs", [])[:limit]:
        cats = [str(c) for c in (item.get("categories") or []) if c]
        desc = sanitize_description(str(item.get("description") or item.get("excerpt") or ""))
        url = str(item.get("applicationLink") or item.get("guid") or "")
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        loc_list = item.get("locationRestrictions") or []
        location = ", ".join(str(x) for x in loc_list[:3]) if loc_list else "Worldwide"
        sal_min, sal_max = item.get("minSalary"), item.get("maxSalary")
        curr = item.get("currency") or "USD"
        salary = f"{curr} {sal_min:,} - {sal_max:,}" if sal_min and sal_max else None
        jobs.append(
            NormalizedJob(
                source="himalayas",
                external_id=str(item.get("guid") or url or title),
                title=title,
                company=str(item.get("companyName") or "").strip(),
                location=location,
                is_remote=True,
                category=normalize_category(" ".join(cats), title, cats),
                tags=cats[:12],
                salary_text=salary,
                description_text=desc,
                apply_url=sanitize_url(url),
                apply_email=extract_apply_email(desc, url),
                published_at=_parse_dt(item.get("pubDate")),
            )
        )
    return jobs


async def fetch_themuse(client: httpx.AsyncClient, config: dict, secret: str) -> list[NormalizedJob]:
    max_pages = max(1, min(3, int(config.get("max_pages", 2))))
    jobs: list[NormalizedJob] = []
    for page in range(1, max_pages + 1):
        resp = await client.get("https://www.themuse.com/api/public/jobs", params={"page": page})
        resp.raise_for_status()
        results = resp.json().get("results", [])
        if not results:
            break
        for item in results:
            title = str(item.get("name") or "").strip()
            if not title:
                continue
            locs = [str(l.get("name", "")) for l in (item.get("locations") or []) if isinstance(l, dict)]
            loc_str = ", ".join(l for l in locs if l) or "International"
            cats = [str(c.get("name", "")) for c in (item.get("categories") or []) if isinstance(c, dict)]
            desc = sanitize_description(str(item.get("contents") or ""))
            url = str((item.get("refs") or {}).get("landing_page") or "")
            comp = str((item.get("company") or {}).get("name") or "").strip()
            jobs.append(
                NormalizedJob(
                    source="themuse",
                    external_id=str(item.get("id") or url),
                    title=title,
                    company=comp,
                    location=loc_str,
                    is_remote="remote" in loc_str.lower() or "flexible" in loc_str.lower(),
                    category=normalize_category(" ".join(cats), title, cats),
                    tags=cats[:12],
                    salary_text=None,
                    description_text=desc,
                    apply_url=url or None,
                    apply_email=extract_apply_email(desc, url),
                    published_at=_parse_dt(item.get("publication_date")),
                )
            )
    return jobs


async def fetch_wwr(client: httpx.AsyncClient, config: dict, secret: str) -> list[NormalizedJob]:
    limit = int(config.get("limit", 40))
    resp = await client.get("https://weworkremotely.com/remote-jobs.rss")
    resp.raise_for_status()
    root = ET.fromstring(resp.text)
    jobs: list[NormalizedJob] = []
    for item in root.findall(".//item")[:limit]:
        raw_title = (item.findtext("title") or "").strip()
        if not raw_title:
            continue
        if ":" in raw_title:
            company, title = [p.strip() for p in raw_title.split(":", 1)]
        else:
            company, title = "", raw_title
        link = (item.findtext("link") or "").strip()
        guid = (item.findtext("guid") or link or raw_title).strip()
        raw_cat = (item.findtext("category") or "").strip()
        region = (item.findtext("region") or "Worldwide").strip()
        desc = sanitize_description(item.findtext("description") or "")
        jobs.append(
            NormalizedJob(
                source="wwr",
                external_id=guid,
                title=title,
                company=company,
                location=region or "Worldwide",
                is_remote=True,
                category=normalize_category(raw_cat, title, [raw_cat] if raw_cat else []),
                tags=[raw_cat] if raw_cat else [],
                salary_text=None,
                description_text=desc,
                apply_url=sanitize_url(link),
                apply_email=extract_apply_email(desc, link),
                published_at=_parse_dt(item.findtext("pubDate")),
            )
        )
    return jobs


async def fetch_adzuna(client: httpx.AsyncClient, config: dict, secret: str) -> list[NormalizedJob]:
    app_id = str(config.get("app_id") or "").strip()
    if not app_id or not secret:
        raise ValueError("Adzuna requires both App ID and App Key in Settings.")
    countries = [c.strip().lower() for c in str(config.get("countries") or "us").split(",") if c.strip()][:4]
    query = str(config.get("query") or "software engineer").strip()
    max_pages = max(1, min(3, int(config.get("max_pages", 1))))
    jobs: list[NormalizedJob] = []
    for country in countries:
        for page in range(1, max_pages + 1):
            url = f"https://api.adzuna.com/v1/api/jobs/{country}/search/{page}"
            resp = await client.get(
                url,
                params={"app_id": app_id, "app_key": secret, "what": query, "results_per_page": 20},
            )
            resp.raise_for_status()
            for item in resp.json().get("results", []):
                title = str(item.get("title") or "").strip()
                if not title:
                    continue
                comp = str((item.get("company") or {}).get("display_name") or "").strip()
                loc = str((item.get("location") or {}).get("display_name") or country.upper()).strip()
                desc = sanitize_description(str(item.get("description") or ""))
                apply_url = str(item.get("redirect_url") or "")
                smin, smax = item.get("salary_min"), item.get("salary_max")
                salary = f"{int(smin):,} - {int(smax):,}" if smin and smax else None
                cat_label = str((item.get("category") or {}).get("label") or "")
                jobs.append(
                    NormalizedJob(
                        source="adzuna",
                        external_id=f"{country}-{item.get('id') or apply_url}",
                        title=title,
                        company=comp,
                        location=loc,
                        is_remote="remote" in (title + " " + loc + " " + desc).lower(),
                        category=normalize_category(cat_label, title, [country.upper()]),
                        tags=[country.upper(), cat_label] if cat_label else [country.upper()],
                        salary_text=salary,
                        description_text=desc,
                        apply_url=apply_url or None,
                        apply_email=extract_apply_email(desc, apply_url),
                        published_at=_parse_dt(item.get("created")),
                    )
                )
    return jobs


async def fetch_jsearch(client: httpx.AsyncClient, config: dict, secret: str) -> list[NormalizedJob]:
    if not secret:
        raise ValueError("JSearch requires a RapidAPI key in Settings.")
    raw_query = str(config.get("query") or "software engineer remote").strip()
    queries = [q.strip() for q in raw_query.split(",") if q.strip()][:3] or ["software engineer remote"]
    country = str(config.get("country") or "").strip().lower()
    max_pages = max(1, min(3, int(config.get("max_pages", 1))))

    jobs: list[NormalizedJob] = []
    seen_ids: set[str] = set()
    for query in queries:
        params = {"query": query, "page": "1", "num_pages": str(max_pages)}
        if country:
            params["country"] = country
        resp = await client.get(
            "https://jsearch.p.rapidapi.com/search",
            params=params,
            headers={"x-rapidapi-key": secret, "x-rapidapi-host": "jsearch.p.rapidapi.com"},
        )
        resp.raise_for_status()
        for item in resp.json().get("data", []):
            title = str(item.get("job_title") or "").strip()
            if not title:
                continue
            apply_url = str(item.get("job_apply_link") or "")
            ext_id = str(item.get("job_id") or apply_url or title)
            if ext_id in seen_ids:
                continue
            seen_ids.add(ext_id)
            city = str(item.get("job_city") or "").strip()
            jc = str(item.get("job_country") or "").strip()
            loc = ", ".join(p for p in [city, jc] if p) or "International"
            desc = sanitize_description(str(item.get("job_description") or ""))
            jobs.append(
                NormalizedJob(
                    source="jsearch",
                    external_id=ext_id,
                    title=title,
                    company=str(item.get("employer_name") or "").strip(),
                    location=loc,
                    is_remote=bool(item.get("job_is_remote", False)),
                    category=normalize_category("", title, [str(item.get("job_employment_type") or "")]),
                    tags=[str(p) for p in [item.get("job_publisher"), jc] if p],
                    salary_text=None,
                    description_text=desc,
                    apply_url=sanitize_url(apply_url),
                    apply_email=extract_apply_email(desc, apply_url),
                    published_at=_parse_dt(item.get("job_posted_at_datetime_utc")),
                )
            )
    return jobs


async def fetch_serpapi(client: httpx.AsyncClient, config: dict, secret: str) -> list[NormalizedJob]:
    if not secret:
        raise ValueError("SerpApi requires an API key in Settings (free tier at serpapi.com).")
    raw_query = str(config.get("query") or "QA engineer").strip()
    queries = [q.strip() for q in raw_query.split(",") if q.strip()][:3] or ["QA engineer"]
    location = str(config.get("location") or "Bangladesh").strip()
    gl = str(config.get("gl") or "bd").strip().lower()

    jobs: list[NormalizedJob] = []
    seen_ids: set[str] = set()
    for query in queries:
        params: dict[str, str] = {
            "engine": "google_jobs",
            "q": query,
            "api_key": secret,
        }
        if location:
            params["location"] = location
        if gl:
            params["gl"] = gl
        resp = await client.get("https://serpapi.com/search.json", params=params)
        resp.raise_for_status()
        for item in resp.json().get("jobs_results", []):
            title = str(item.get("title") or "").strip()
            if not title:
                continue
            ext_id = str(item.get("job_id") or f"{item.get('company_name', '')}-{title}")
            if ext_id in seen_ids:
                continue
            seen_ids.add(ext_id)
            via_raw = str(item.get("via") or "").strip()
            publisher = via_raw.removeprefix("via ").strip() if via_raw else ""
            loc = str(item.get("location") or location or "Bangladesh").strip()
            desc = sanitize_description(str(item.get("description") or ""))
            ext = item.get("detected_extensions") or {}
            is_remote = bool(ext.get("work_from_home")) or ("remote" in (title + " " + loc).lower())
            salary = str(ext.get("salary") or "").strip() or None

            chosen_url: str | None = None
            for opt in item.get("apply_options") or []:
                if isinstance(opt, dict):
                    cand = sanitize_url(str(opt.get("link") or ""))
                    if cand:
                        chosen_url = cand
                        break
            if not chosen_url:
                chosen_url = sanitize_url(str(item.get("share_link") or ""))

            tags = [t for t in [publisher, gl.upper() if gl else ""] if t]
            jobs.append(
                NormalizedJob(
                    source="serpapi",
                    external_id=ext_id,
                    title=title,
                    company=str(item.get("company_name") or "").strip(),
                    location=loc,
                    is_remote=is_remote,
                    category=normalize_category("", title, tags),
                    tags=tags,
                    salary_text=salary,
                    description_text=desc,
                    apply_url=chosen_url,
                    apply_email=extract_apply_email(desc, chosen_url),
                    published_at=None,
                )
            )
    return jobs


SOURCE_FETCHERS = {
    "remoteok": fetch_remoteok,
    "remotive": fetch_remotive,
    "arbeitnow": fetch_arbeitnow,
    "jobicy": fetch_jobicy,
    "himalayas": fetch_himalayas,
    "themuse": fetch_themuse,
    "wwr": fetch_wwr,
    "adzuna": fetch_adzuna,
    "jsearch": fetch_jsearch,
    "serpapi": fetch_serpapi,
}
