"""Shared date/time formatting for digest emails and boxed logs."""

from __future__ import annotations

import re
from datetime import datetime


def format_day_time(moment: datetime) -> str:
    """Format a datetime as ``23 Dec 2026, 5:02 PM``."""

    day = f"{moment.day} {moment.strftime('%b %Y')}"
    clock = moment.strftime("%I:%M %p").lstrip("0")
    return f"{day}, {clock}"


def format_sent_at(sent_at: datetime | None = None) -> str:
    """Format the digest send time as ``23 Dec 2026, 8:53 PM``."""

    moment = sent_at or datetime.now().astimezone()
    if moment.tzinfo is None:
        moment = moment.astimezone()
    return format_day_time(moment)


_CSV_TIME_RE = re.compile(
    r"^\s*(\d{4})[/-](\d{1,2})[/-](\d{1,2})[ T]+"
    r"(\d{1,2}):(\d{2})(?::\d{2})?\s*([ap]\.?m\.?)?",
    re.IGNORECASE,
)


def format_complaint_time(raw: str) -> str:
    """Format a CSV submission timestamp as ``23 Dec 2026, 5:02 PM``.

    The local clock time is kept and the numeric ``GMT+5:30`` offset is
    dropped. Unrecognized values are returned unchanged.
    """

    text = (raw or "").strip()
    if not text:
        return ""
    match = _CSV_TIME_RE.match(text)
    if match:
        year, month, day, hour, minute, meridiem = match.groups()
        hour_value = int(hour)
        if meridiem:
            marker = meridiem.replace(".", "").lower()
            if hour_value < 1 or hour_value > 12:
                return text
            if marker == "pm" and hour_value != 12:
                hour_value += 12
            elif marker == "am" and hour_value == 12:
                hour_value = 0
        try:
            moment = datetime(
                int(year), int(month), int(day), hour_value, int(minute)
            )
        except ValueError:
            return text
        return format_day_time(moment)
    try:
        return format_day_time(datetime.fromisoformat(text.replace("Z", "+00:00")))
    except ValueError:
        return text
