CATEGORIES: list[str] = [
    "Software Engineering",
    "AI & Data",
    "Product",
    "Design",
    "DevOps & Cloud",
    "Marketing & Growth",
    "Sales & Ops",
    "Other",
]

_RULES: list[tuple[str, tuple[str, ...]]] = [
    (
        "AI & Data",
        (
            "machine learning",
            "deep learning",
            "ai ",
            " ai",
            "llm",
            "nlp",
            "computer vision",
            "data scientist",
            "data science",
            "data engineer",
            "data analyst",
            "analytics",
            "mlops",
            "ml ",
            "pytorch",
            "tensorflow",
        ),
    ),
    (
        "DevOps & Cloud",
        (
            "devops",
            "sre",
            "site reliability",
            "platform engineer",
            "cloud engineer",
            "infrastructure",
            "kubernetes",
            "terraform",
            "sysadmin",
            "security engineer",
            "cybersecurity",
            "devsecops",
        ),
    ),
    (
        "Design",
        (
            "designer",
            "ui/ux",
            "ux ",
            "ui ",
            "user experience",
            "user interface",
            "figma",
            "graphic design",
            "brand design",
            "visual design",
            "creative director",
        ),
    ),
    (
        "Product",
        (
            "product manager",
            "product management",
            "product owner",
            "head of product",
            "vp of product",
            "technical program",
            "scrum master",
            "project manager",
        ),
    ),
    (
        "Marketing & Growth",
        (
            "marketing",
            "growth",
            "seo",
            "content ",
            "copywriter",
            "social media",
            "demand gen",
            "brand manager",
            "communications",
        ),
    ),
    (
        "Sales & Ops",
        (
            "sales",
            "account executive",
            "business development",
            "bdr",
            "sdr",
            "customer success",
            "customer support",
            "operations",
            "recruiter",
            "people ops",
            "human resources",
            "finance",
            "accounting",
            "legal",
        ),
    ),
    (
        "Software Engineering",
        (
            "software",
            "engineer",
            "developer",
            "backend",
            "frontend",
            "full stack",
            "full-stack",
            "fullstack",
            "python",
            "golang",
            "rust",
            "java",
            "typescript",
            "javascript",
            "react",
            "node",
            "mobile",
            "ios",
            "android",
            "qa ",
            "quality assurance",
            "embedded",
            "firmware",
            "programming",
            "web dev",
        ),
    ),
]


def normalize_category(raw_category: str = "", title: str = "", tags: list[str] | None = None) -> str:
    if raw_category in CATEGORIES:
        return raw_category
    haystack = " ".join([raw_category or "", title or "", " ".join(tags or [])]).lower()
    padded = f" {haystack} "
    for category, keywords in _RULES:
        for kw in keywords:
            if kw in padded:
                return category
    return "Other"
