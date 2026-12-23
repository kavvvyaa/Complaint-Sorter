"""Content fingerprints used to skip complaints that were already emailed."""

from __future__ import annotations

import hashlib
import unicodedata

from .reader import Complaint


def normalize_content(value: str) -> str:
    """Normalize text for duplicate comparisons.

    Case, Unicode compatibility forms and repeated whitespace are ignored so a
    re-imported row is still recognized as the same complaint.
    """

    text = unicodedata.normalize("NFKC", value or "").casefold()
    return " ".join(text.split())


def fingerprint_from_values(
    *,
    name: str = "",
    body: str = "",
    location: str = "",
    course: str = "",
) -> str:
    """Hash the fields that are stored in the log table.

    Submission time and row number are deliberately excluded. The same
    function works for incoming CSV rows and for rows reconstructed from a log
    box, so logs can be used for duplicate detection even though they do not
    contain a fingerprint column.
    """

    parts = (
        "name=" + normalize_content(name),
        "complaint=" + normalize_content(body),
        "location=" + normalize_content(location),
        "course=" + normalize_content(course),
    )
    basis = "content\x1f" + "\x1f".join(parts)
    digest = hashlib.sha256(basis.encode("utf-8")).hexdigest()
    return f"sha256:{digest}"


def complaint_fingerprint(complaint: Complaint) -> str:
    return fingerprint_from_values(
        name=complaint.name,
        body=complaint.body,
        location=complaint.location,
        course=complaint.course,
    )


def complaint_id_from_fingerprint(fingerprint: str) -> str:
    """Return the stable short Complaint ID derived from a fingerprint.

    Example: ``sha256:aa9e1f26...`` -> ``CMP-AA9E1F26``. The ID is stable
    across files and resends because the fingerprint is content-based.
    """

    digest = fingerprint.split(":", 1)[-1]
    return "CMP-" + digest[:8].upper()


def complaint_id(complaint: Complaint) -> str:
    return complaint_id_from_fingerprint(complaint_fingerprint(complaint))
