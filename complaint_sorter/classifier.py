"""Route complaint text to one of the supported authority categories."""

from __future__ import annotations

import re
import unicodedata

CATEGORIES: tuple[str, ...] = ("hostel", "account_section", "exam_cell", "other")

CATEGORY_LABELS: dict[str, str] = {
    "hostel": "Hostel",
    "account_section": "Account Section",
    "exam_cell": "Exam Cell",
    "other": "Other",
}

# Short category codes used in AI output, emails and log boxes.
CATEGORY_CODES: dict[str, str] = {
    "hostel": "HOSTEL",
    "account_section": "FEES",
    "exam_cell": "EXAMS",
    "other": "OTHER",
}

AI_CATEGORIES: tuple[str, ...] = ("HOSTEL", "FEES", "EXAMS", "OTHER")

AI_CATEGORY_TO_INTERNAL: dict[str, str] = {
    code: internal for internal, code in CATEGORY_CODES.items()
}

CATEGORY_AUTHORITY_NAMES: dict[str, str] = {
    "hostel": "Hostel Authority",
    "account_section": "Account Section Authority",
    "exam_cell": "Exam Cell Authority",
    "other": "Concerned Authority",
}

_EXACT_CATEGORY_ALIASES: dict[str, str] = {
    "hostel": "hostel",
    "hostels": "hostel",
    "hostel section": "hostel",
    "hostel department": "hostel",
    "hostel office": "hostel",
    "hostel authority": "hostel",
    "hostel related": "hostel",
    "account": "account_section",
    "accounts": "account_section",
    "account section": "account_section",
    "accounts section": "account_section",
    "account office": "account_section",
    "accounts office": "account_section",
    "account department": "account_section",
    "accounts department": "account_section",
    "account related": "account_section",
    "accounts related": "account_section",
    "finance": "account_section",
    "finance section": "account_section",
    "finance office": "account_section",
    "accounts and finance": "account_section",
    "exam": "exam_cell",
    "exams": "exam_cell",
    "exam cell": "exam_cell",
    "exams cell": "exam_cell",
    "examination": "exam_cell",
    "examination cell": "exam_cell",
    "exam section": "exam_cell",
    "examination section": "exam_cell",
    "exam office": "exam_cell",
    "examination office": "exam_cell",
    "exam department": "exam_cell",
    "examination department": "exam_cell",
    "exam related": "exam_cell",
    "other": "other",
    "others": "other",
    "other category": "other",
    "general": "other",
    "misc": "other",
    "miscellaneous": "other",
    "general administration": "other",
}

_HINT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("account_section", re.compile(r"\baccounts?\b")),
    ("exam_cell", re.compile(r"\b(?:exam|exams|examination)\b")),
    ("hostel", re.compile(r"\bhostels?\b")),
)

_LOCATION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "account_section",
        re.compile(
            r"\b(?:accounts?|accounts?\s+(?:section|office|department|counter)|"
            r"finance(?:\s+section)?|fee\s+section)\b"
        ),
    ),
    (
        "exam_cell",
        re.compile(
            r"\b(?:exam|exams|examination)(?:\s+(?:cell|section|office|department|branch))?\b"
        ),
    ),
    (
        "hostel",
        re.compile(
            r"\b(?:hostels?|hostel\s+office|hostel\s+section|hostel\s+department|warden)\b"
        ),
    ),
)

_BLANK_LOCATION_VALUES = {
    "",
    "na",
    "n a",
    "none",
    "nil",
    "not applicable",
    "unknown",
    "no",
}

_KEYWORD_PATTERNS: dict[str, tuple[re.Pattern[str], ...]] = {
    "hostel": tuple(
        re.compile(pattern)
        for pattern in (
            r"\bhostels?\b",
            r"\bwardens?\b",
            r"\bdorm\b",
            r"\bdormitory\b",
            r"\bdormitories\b",
            r"\bmess\b",
            r"\blaundry\b",
            r"\bgeysers?\b",
            r"\bmattress(?:es)?\b",
            r"\bbunks?\b",
            r"\broommates?\b",
            r"\bcommon\s+room\b",
        )
    ),
    "account_section": tuple(
        re.compile(pattern)
        for pattern in (
            r"\baccounts?\b",
            r"\bfees?\b",
            r"\bscholarships?\b",
            r"\brefunds?\b",
            r"\breceipts?\b",
            r"\bpayments?\b",
            r"\bpaid\b",
            r"\btransactions?\b",
            r"\bcheques?\b",
            r"\bemi\b",
            r"\binstallments?\b",
            r"\bdues?\b",
            r"\bfines?\b",
            r"\binvoices?\b",
            r"\bbilling\b",
            r"\bbank\b",
            r"\bcaution\s+money\b",
            r"\bchallans?\b",
            r"\bcharged\b",
            r"\bmoney\b",
        )
    ),
    "exam_cell": tuple(
        re.compile(pattern)
        for pattern in (
            r"\bexams?\b",
            r"\bexaminations?\b",
            r"\bvivas?\b",
            r"\bmarks?\b",
            r"\bmarksheets?\b",
            r"\bresults?\b",
            r"\brecheck(?:ing)?\b",
            r"\banswer\s+sheets?\b",
            r"\btranscripts?\b",
            r"\badmit\s+cards?\b",
            r"\bhall\s+tickets?\b",
            r"\btimetables?\b",
            r"\binvigilators?\b",
            r"\breappear\b",
            r"\binternals?\b",
            r"\bpracticals?\b",
            r"\bexternals?\b",
        )
    ),
}


def _normalize(value: str) -> str:
    text = unicodedata.normalize("NFKC", value or "")
    text = text.replace("&", " and ").casefold()
    return " ".join(text.split())


def _clean_words(value: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", _normalize(value)).split())


def normalize_category(value: str) -> str | None:
    """Return a category for a recognized category-column value, else ``None``."""

    normalized = _clean_words(value)
    if not normalized:
        return None

    exact = _EXACT_CATEGORY_ALIASES.get(normalized)
    if exact:
        return exact

    for category, pattern in _HINT_PATTERNS:
        if pattern.search(normalized):
            return category
    return None


def _category_from_location(location: str) -> str | None:
    normalized = _clean_words(location)
    if normalized in _BLANK_LOCATION_VALUES:
        return None

    for category, pattern in _LOCATION_PATTERNS:
        if pattern.search(normalized):
            return category

    # The location column names where the complaint was raised. If it is a
    # place such as a canteen, library, lab or bus office, it belongs to Other.
    return "other"


def _category_from_keywords(subject: str, body: str) -> str:
    text = _clean_words(f"{subject} {body}")
    if not text:
        return "other"

    scores = {
        category: sum(1 for pattern in patterns if pattern.search(text))
        for category, patterns in _KEYWORD_PATTERNS.items()
    }
    highest = max(scores.values())
    if highest == 0:
        return "other"

    winners = [category for category, score in scores.items() if score == highest]
    if len(winners) != 1:
        # Ambiguous wording is sent to the general office rather than guessed.
        return "other"
    return winners[0]


def classify_complaint(
    *,
    category_text: str = "",
    location: str = "",
    subject: str = "",
    body: str = "",
) -> str:
    """Classify a complaint.

    Priority:
    1. A recognized value in an explicit category column.
    2. A recognized department/place in the location column.
    3. Keyword scoring of the subject and complaint text.
    4. ``other`` when there is no match or the match is ambiguous.
    """

    from_category = normalize_category(category_text)
    if from_category:
        return from_category

    from_location = _category_from_location(location)
    if from_location:
        return from_location

    return _category_from_keywords(subject, body)
