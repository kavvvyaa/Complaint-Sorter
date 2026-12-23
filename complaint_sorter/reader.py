"""Read complaint CSV files with flexible column names and encodings."""

from __future__ import annotations

import codecs
import csv
import io
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from .config import is_valid_email_address

# Canonical field -> accepted normalized header names, in order of preference.
COLUMN_ALIASES: dict[str, tuple[str, ...]] = {
    "complaint_id": (
        "complaint id",
        "complaint no",
        "complaint number",
        "ticket id",
        "ticket no",
        "ticket number",
        "reference id",
        "reference no",
        "ref no",
        "id",
    ),
    "name": (
        "your name",
        "name",
        "full name",
        "student name",
        "complainant",
        "complainant name",
        "sender name",
    ),
    "email": (
        "email",
        "email address",
        "e mail",
        "e mail address",
        "sender email",
        "student email",
        "complainant email",
        "email id",
        "mail id",
    ),
    "subject": (
        "subject",
        "complaint subject",
        "complaint title",
        "issue title",
        "title",
    ),
    "body": (
        "what is your complaint",
        "complaint",
        "complaint text",
        "complaint description",
        "complaint details",
        "description",
        "message",
        "body",
        "issue",
        "issue description",
        "problem",
        "grievance",
        "grievance details",
        "details",
    ),
    "location": (
        "where is your complaint",
        "complaint location",
        "location of complaint",
        "location",
        "place",
        "where",
        "where did this happen",
        "area",
    ),
    "category_text": (
        "complaint category",
        "category",
        "category name",
        "complaint type",
        "issue type",
        "type",
        "concerned department",
        "department",
        "complaint section",
        "section",
    ),
    "submitted_at": (
        "timestamp",
        "submitted at",
        "submission time",
        "submitted on",
        "complaint date",
        "date time",
        "date",
        "time",
    ),
    "course": (
        "course",
        "program",
        "programme",
        "branch",
        "stream",
        "class",
    ),
}

_ALIAS_TO_FIELD: dict[str, str] = {
    alias: field for field, aliases in COLUMN_ALIASES.items() for alias in aliases
}


class ReaderError(Exception):
    """Raised when the complaint file cannot be read or lacks a complaint column."""


@dataclass(frozen=True)
class Complaint:
    row_number: int
    complaint_id: str
    name: str
    email: str
    subject: str
    body: str
    location: str
    category_text: str
    submitted_at: str
    course: str
    raw: dict[str, str]


@dataclass(frozen=True)
class InvalidRow:
    row_number: int
    error: str
    raw: dict[str, str]
    extra_values: tuple[str, ...] = ()


@dataclass(frozen=True)
class ReadResult:
    headers: tuple[str, ...]
    complaints: tuple[Complaint, ...]
    invalid_rows: tuple[InvalidRow, ...]


def _normalize_header(value: str) -> str:
    text = unicodedata.normalize("NFKC", value or "").replace("\ufeff", "")
    text = text.casefold()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def canonical_field_for_header(header: str) -> str | None:
    """Return the canonical complaint field for a CSV header, if recognized."""

    return _ALIAS_TO_FIELD.get(_normalize_header(header))


def map_columns(headers: list[str] | tuple[str, ...]) -> dict[str, str]:
    """Return ``{canonical field: original header}`` for *headers*.

    Raises :class:`ReaderError` for duplicate or empty headers.
    """

    return _detect_columns(list(headers))


def _decode(data: bytes) -> str:
    if data.startswith(codecs.BOM_UTF16_LE) or data.startswith(codecs.BOM_UTF16_BE):
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError as exc:
            raise ReaderError("The complaint file is not valid UTF-16 text.") from exc

    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            text = data.decode("cp1252")
        except UnicodeDecodeError as exc:
            raise ReaderError(
                "Could not decode the complaint file as UTF-8 or Windows-1252."
            ) from exc

    if "\x00" in text:
        raise ReaderError(
            "The complaint file contains null bytes. Save it as CSV (UTF-8) and try again."
        )
    return text


def _detect_columns(headers: list[str]) -> dict[str, str]:
    columns: dict[str, str] = {}
    normalized_headers: dict[str, str] = {}

    for index, header in enumerate(headers, start=1):
        normalized = _normalize_header(header)
        if not normalized:
            raise ReaderError(f"CSV column {index} has an empty header.")
        if normalized in normalized_headers:
            raise ReaderError(
                f"CSV columns '{normalized_headers[normalized]}' and '{header}' "
                "have duplicate names."
            )
        normalized_headers[normalized] = header

        field = _ALIAS_TO_FIELD.get(normalized)
        if not field:
            continue
        if field in columns:
            raise ReaderError(
                f"Columns '{columns[field]}' and '{header}' both look like the "
                f"{field.replace('_', ' ')} field. Keep one of them."
            )
        columns[field] = header

    if "body" not in columns:
        raise ReaderError(
            "Could not find a complaint column. Expected a header such as "
            "'Complaint', 'Description', 'Message', or 'What is your complaint?'."
        )
    return columns


def read_complaints(path: str | Path) -> ReadResult:
    """Read *path* and split rows into valid complaints and invalid rows.

    Blank lines are ignored. A valid row needs non-empty complaint text and, if
    an email column is present with a value, a valid email address.
    """

    file_path = Path(path)
    if not file_path.exists():
        raise ReaderError(f"Complaint file not found: {file_path}")
    if not file_path.is_file():
        raise ReaderError(f"Complaint path is not a file: {file_path}")

    try:
        data = file_path.read_bytes()
    except OSError as exc:
        raise ReaderError(f"Could not read complaint file: {exc}") from exc
    if not data.strip():
        raise ReaderError("The complaint file is empty.")

    text = _decode(data)

    try:
        rows = list(csv.reader(io.StringIO(text, newline="")))
    except csv.Error as exc:
        raise ReaderError(f"Could not parse the complaint CSV: {exc}") from exc

    leading_blank_rows = 0
    while rows and not any(cell.strip() for cell in rows[0]):
        rows.pop(0)
        leading_blank_rows += 1
    if not rows:
        raise ReaderError("The complaint file is empty.")

    raw_headers = rows[0]
    headers = [header.strip().lstrip("\ufeff") for header in raw_headers]
    columns = _detect_columns(headers)

    complaints: list[Complaint] = []
    invalid_rows: list[InvalidRow] = []

    for row_number, row in enumerate(rows[1:], start=2 + leading_blank_rows):
        if not any(cell.strip() for cell in row):
            continue

        extra_values: tuple[str, ...] = ()
        row_error = ""
        if len(row) > len(headers):
            extra_values = tuple(cell.strip() for cell in row[len(headers) :])
            row_error = (
                f"Row has {len(row)} values but the header has {len(headers)} columns."
            )

        padded = row[: len(headers)] + [""] * max(0, len(headers) - len(row))
        values = [cell.strip() for cell in padded]
        raw = dict(zip(headers, values))

        def get(field: str) -> str:
            column = columns.get(field)
            return raw.get(column, "").strip() if column else ""

        body = get("body")
        email = get("email")

        if not row_error:
            if not body:
                row_error = "Complaint text is missing."
            elif email and not is_valid_email_address(email):
                row_error = "Complainant email address is invalid."

        if row_error:
            invalid_rows.append(
                InvalidRow(
                    row_number=row_number,
                    error=row_error,
                    raw=raw,
                    extra_values=extra_values,
                )
            )
            continue

        complaints.append(
            Complaint(
                row_number=row_number,
                complaint_id=get("complaint_id"),
                name=get("name"),
                email=email,
                subject=get("subject"),
                body=body,
                location=get("location"),
                category_text=get("category_text"),
                submitted_at=get("submitted_at"),
                course=get("course"),
                raw=raw,
            )
        )

    return ReadResult(
        headers=tuple(headers),
        complaints=tuple(complaints),
        invalid_rows=tuple(invalid_rows),
    )
