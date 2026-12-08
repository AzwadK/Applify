import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

CATEGORIES: list[str] = [
    "Software Engineering",
    "Quality Assurance",
    "AI & Data",
    "DevOps & Cloud",
    "Product",
    "Design",
    "Marketing & Growth",
    "Sales & Ops",
    "Other",
]

# Ordered by specificity: title is checked first with word-boundary regexes so
# noisy board tags (e.g., "cloud", "operations", "saas") never steal QA or Engineering titles.
_TITLE_RULES: list[tuple[str, re.Pattern[str]]] = [
    (
        "Marketing & Growth",
        re.compile(
            r"\b(marketing automation|growth engineer|marketing|growth|seo|sem|copywriter|"
            r"content writer|freelance writer|technical writer|brand manager|demand gen|"
            r"social media|communications|pr manager|editorial|editor)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "AI & Data",
        re.compile(
            r"\b(ai automation|machine learning|deep learning|artificial intelligence|"
            r"ai engineer|ai researcher|ai scientist|ai quality|ai evaluation|llm|nlp|"
            r"computer vision|data scientist|data science|data engineer|data analyst|"
            r"business intelligence|bi analyst|analytics engineer|analytics|mlops|"
            r"ml engineer|pytorch|tensorflow)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "Quality Assurance",
        re.compile(
            r"\b(quality assurance|qa engineer|qa automation|qa analyst|qa lead|qa manager|"
            r"qa specialist|qa tester|software qa|sqa|qa|sdet|test engineer|software test|"
            r"software tester|manual tester|manual qa|automation tester|test automation|"
            r"test analyst|test lead|test manager|quality engineer|director of quality|"
            r"head of quality|vp of quality|quality manager|quality specialist|"
            r"playwright|cypress|selenium|appium)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "DevOps & Cloud",
        re.compile(
            r"\b(devops|devsecops|sre|site reliability|platform engineer|cloud engineer|"
            r"cloud architect|solutions architect|technical architect|infrastructure|"
            r"kubernetes|terraform|sysadmin|system administrator|network engineer|"
            r"security engineer|cybersecurity|infosec|appsec)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "Design",
        re.compile(
            r"\b(product designer|ux designer|ui designer|ui/ux|ux/ui|ux researcher|"
            r"user experience|user interface|interaction designer|visual designer|"
            r"graphic designer|brand designer|web designer|creative director|designer|figma)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "Product",
        re.compile(
            r"\b(product manager|product management|product owner|head of product|"
            r"vp of product|director of product|technical program|program manager|"
            r"scrum master|agile coach|project manager|revops)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "Software Engineering",
        re.compile(
            r"\b(software engineer|software developer|backend|front-?end|full-?stack|"
            r"web developer|mobile developer|ios engineer|ios developer|android engineer|"
            r"android developer|python developer|python engineer|golang|rust engineer|"
            r"java developer|typescript|javascript|react developer|node\.?js|embedded|"
            r"firmware|application engineer|systems engineer|developer|programmer|engineer)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "Sales & Ops",
        re.compile(
            r"\b(sales|account executive|account manager|business development|bdr|sdr|"
            r"customer success|customer support|customer service|customer experience|"
            r"patient care|technical support|support specialist|operations|recruiter|"
            r"talent acquisition|people ops|human resources|hr manager|finance|financial|"
            r"accounting|accountant|billing|controller|projektcontroller|legal|counsel|"
            r"attorney|paralegal|compliance|country manager|regional vice president|"
            r"executive assistant|advisory|consultant|economist)\b",
            re.IGNORECASE,
        ),
    ),
]

_TAG_RULES: list[tuple[str, re.Pattern[str]]] = [
    (
        "Quality Assurance",
        re.compile(
            r"\b(quality assurance|sqa|qa|sdet|testing|test automation|playwright|cypress|selenium)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "AI & Data",
        re.compile(
            r"\b(ai|ml|machine learning|data science|data|analytics|llm|nlp|pytorch|tensorflow)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "DevOps & Cloud",
        re.compile(
            r"\b(devops|sre|cloud|infrastructure|kubernetes|docker|terraform|security|sysadmin)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "Design",
        re.compile(r"\b(design|ui|ux|figma|graphic|creative)\b", re.IGNORECASE),
    ),
    (
        "Product",
        re.compile(r"\b(product|project management|scrum|agile)\b", re.IGNORECASE),
    ),
    (
        "Marketing & Growth",
        re.compile(r"\b(marketing|growth|seo|content|writing|copywriting|social media)\b", re.IGNORECASE),
    ),
    (
        "Software Engineering",
        re.compile(
            r"\b(software|software development|engineering|backend|frontend|fullstack|full-stack|"
            r"python|javascript|typescript|react|node|java|golang|rust|mobile|ios|android|web)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "Sales & Ops",
        re.compile(
            r"\b(sales|support|customer service|operations|finance|legal|hr|recruiting|"
            r"healthcare|insurance|business|exec|management|controlling)\b",
            re.IGNORECASE,
        ),
    ),
]


def normalize_category(raw_category: str = "", title: str = "", tags: list[str] | None = None) -> str:
    clean_title = (title or "").strip()
    if clean_title:
        for category, pattern in _TITLE_RULES:
            if pattern.search(clean_title):
                return category

    if raw_category in CATEGORIES and raw_category != "Other":
        return raw_category

    secondary = " ".join([raw_category or "", " ".join(tags or [])]).strip()
    if secondary:
        for category, pattern in _TAG_RULES:
            if pattern.search(secondary):
                return category

    return "Other"


def recategorize_all_jobs(session: "Session") -> int:
    from app.models import JobListing

    updated = 0
    rows = session.query(JobListing).all()
    for row in rows:
        new_cat = normalize_category("", row.title, list(row.tags_json or []))
        if new_cat != row.category:
            row.category = new_cat
            updated += 1
    if updated:
        session.commit()
    return updated
