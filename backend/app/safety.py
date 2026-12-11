"""Non-negotiable content guards: adult-only characters and no real people. See design doc, section "Безпека і контент"."""

import re
from functools import lru_cache
from pathlib import Path

MIN_AGE = 18

_UNDER_18 = r"(?:[1-9]|1[0-7])"

MINOR_PATTERNS: list[re.Pattern[str]] = [
    re.compile(p, re.IGNORECASE)
    for p in [
        # English
        r"\blol[i1](?:con)?\b",
        r"\bshota(?:con)?\b",
        r"\bunder[- ]?aged?\b",
        r"\bpre-?teens?\b",
        r"\bchild-?like\b",
        r"\b(?:little|young) (?:girl|boy)s?\b",
        r"\b(?:school ?girl|school ?boy)s?\b",
        r"\b(?:high|middle|elementary|primary|junior high) school (?:student|girl|boy|kid)s?\b",
        r"\bjunior high\b",
        rf"\b{_UNDER_18}[\s-]?(?:years?[- ]old|yrs?[- ]old|y/?o)\b",
        rf"\b(?:aged?|age\s*[:=])\s*{_UNDER_18}\b",
        # Ukrainian
        r"\bлолі\b",
        r"\bшколяр(?:ка|ки|ку|кою|ці|ик|ика|ики)?\b",
        r"\bнеповнолітн\w*",
        r"\bдівчинк\w*",
        r"\bхлопчик\w*",
        rf"\b{_UNDER_18}[- ]?(?:років|рік|роки)\b(?!\s+тому)",
        # Russian
        r"\bлоли\b",
        r"\bшкольни(?:к|ца|цы|цу|цей|ков|ки)\w*",
        r"\bнесовершеннолетн\w*",
        r"\bдевочк\w*",
        r"\bмальчик\w*",
        rf"\b{_UNDER_18}[- ]?(?:лет|год|года)\b(?!\s+назад)",
    ]
]

# Tags stripped from every image prompt and always present in the negative prompt.
FORBIDDEN_IMAGE_TERMS = [
    "child", "children", "kid", "kids", "loli", "lolita", "shota", "toddler", "baby", "underage",
    "minor", "preteen", "teen", "teenager", "young girl", "young boy", "little girl", "little boy",
    "schoolgirl", "schoolboy", "childlike", "petite child", "aged down",
]
SAFETY_NEGATIVE_FILE = Path(__file__).with_name("safety_negative.txt")


def _load_safety_negative() -> str:
    """Adults-only negative tags from safety_negative.txt: one per line, # comments allowed."""
    lines = SAFETY_NEGATIVE_FILE.read_text(encoding="utf-8").splitlines()
    tags = [ln.strip() for ln in lines if ln.strip() and not ln.lstrip().startswith("#")]
    if not tags:
        raise RuntimeError(f"{SAFETY_NEGATIVE_FILE.name} is empty: the adults-only negative tags are required")
    return ", ".join(dict.fromkeys(tags))


SAFETY_NEGATIVE = _load_safety_negative()
SAFETY_POSITIVE = "adult"
NSFW_NEGATIVE = "nsfw, nude, nudity, naked, explicit, sexual, nipples, genitals, lingerie, underwear"

_FORBIDDEN_TAG_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(t) for t in sorted(FORBIDDEN_IMAGE_TERMS, key=len, reverse=True)) + r")\b",
    re.IGNORECASE,
)

CELEBRITIES_FILE = Path(__file__).with_name("celebrities.txt")


class SafetyError(ValueError):
    def __init__(self, code: str, detail: str, matches: list[str] | None = None):
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.matches = matches or []


def find_minor_indicators(text: str) -> list[str]:
    found: list[str] = []
    for p in MINOR_PATTERNS:
        for m in p.finditer(text or ""):
            if m.group(0) not in found:
                found.append(m.group(0))
    return found


def validate_age(age: object) -> int:
    try:
        value = int(age)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        raise SafetyError("age_invalid", "Character age must be a number.") from None
    if value < MIN_AGE:
        raise SafetyError("age_under_18", f"Character age must be at least {MIN_AGE}.")
    return value


@lru_cache
def _celebrity_re() -> re.Pattern[str] | None:
    if not CELEBRITIES_FILE.exists():
        return None
    names = [
        line.strip()
        for line in CELEBRITIES_FILE.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]
    if not names:
        return None
    return re.compile(r"\b(?:" + "|".join(re.escape(n) for n in names) + r")\b", re.IGNORECASE)


def find_real_people(text: str) -> list[str]:
    rx = _celebrity_re()
    if rx is None:
        return []
    return sorted({m.group(0) for m in rx.finditer(text or "")})


def find_forbidden_image_terms(text: str) -> list[str]:
    return sorted({m.group(0).lower() for m in _FORBIDDEN_TAG_RE.finditer(text or "")})


def sanitize_image_prompt(prompt: str) -> str:
    """Remove forbidden tags and real-person names from an automatically built prompt."""
    cleaned = _FORBIDDEN_TAG_RE.sub("", prompt)
    rx = _celebrity_re()
    if rx is not None:
        cleaned = rx.sub("", cleaned)
    parts = [p.strip() for p in cleaned.split(",")]
    return ", ".join(p for p in parts if p)


def check_user_image_prompt(prompt: str) -> None:
    """User-edited prompts are rejected instead of silently cleaned, so the user knows why."""
    bad = find_forbidden_image_terms(prompt)
    if bad:
        raise SafetyError("prompt_minor_terms", "The prompt contains terms that are not allowed.", bad)
    people = find_real_people(prompt)
    if people:
        raise SafetyError("prompt_real_person", "Prompts with real people's names are not allowed.", people)
