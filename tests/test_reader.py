from __future__ import annotations

import csv
from pathlib import Path

import pytest

from complaint_sorter.reader import ReaderError, read_complaints


def _write_rows(path: Path, rows: list[list[str]], encoding: str = "utf-8-sig") -> None:
    with path.open("w", encoding=encoding, newline="") as handle:
        writer = csv.writer(handle)
        writer.writerows(rows)


def test_reads_project_style_google_form_csv(tmp_path: Path) -> None:
    path = tmp_path / "complaints.csv"
    _write_rows(
        path,
        [
            [],
            ["Timestamp", "YOUR NAME", "what is your complaint ?", "where is your complaint? ", "course"],
            ["2026/12/23 5:02:14 pm GMT+5:30", "Ritik Sharma", "Fan is not working in room 204", "Hostel A Block", "BCA"],
            [],
            ["2026/12/23 5:03:27 pm GMT+5:30", "Muskan Bansal", "Scholarship amount not received yet", "Account Section", "B.Tech CS"],
            ["", "", "", "", ""],
        ],
    )

    result = read_complaints(path)

    assert result.headers == (
        "Timestamp",
        "YOUR NAME",
        "what is your complaint ?",
        "where is your complaint?",
        "course",
    )
    assert len(result.complaints) == 2
    assert result.invalid_rows == ()
    first = result.complaints[0]
    assert first.row_number == 3
    assert first.name == "Ritik Sharma"
    assert first.body == "Fan is not working in room 204"
    assert first.location == "Hostel A Block"
    assert first.course == "BCA"
    assert first.email == ""
    assert first.category_text == ""
    assert first.complaint_id == ""


def test_reads_alias_columns(tmp_path: Path) -> None:
    path = tmp_path / "aliases.csv"
    _write_rows(
        path,
        [
            ["Complaint ID", "Email Address", "Subject", "Description", "Category", "Location"],
            ["C-101", "student@college.edu", "Fee issue", "Late fee charged", "Account Section", "Counter 2"],
        ],
    )

    result = read_complaints(path)
    complaint = result.complaints[0]

    assert complaint.complaint_id == "C-101"
    assert complaint.email == "student@college.edu"
    assert complaint.subject == "Fee issue"
    assert complaint.body == "Late fee charged"
    assert complaint.category_text == "Account Section"
    assert complaint.location == "Counter 2"


def test_falls_back_to_windows_1252(tmp_path: Path) -> None:
    path = tmp_path / "legacy.csv"
    text = "Complaint,Location\nCafé water is cold,Hostel A Block\n"
    path.write_bytes(text.encode("cp1252"))

    result = read_complaints(path)

    assert result.complaints[0].body == "Café water is cold"


def test_debug_timestamp_and_extra_fields_do_not_break_reading(tmp_path: Path) -> None:
    path = tmp_path / "bom.csv"
    path.write_bytes(
        "\ufeffName,Complaint\r\n"
        '"Ritik","Fan is not working, please fix"\r\n'.encode("utf-8")
    )

    result = read_complaints(path)

    assert result.complaints[0].body == "Fan is not working, please fix"
    assert result.complaints[0].raw["Complaint"] == "Fan is not working, please fix"


def test_invalid_rows_are_reported_separately(tmp_path: Path) -> None:
    path = tmp_path / "mixed.csv"
    _write_rows(
        path,
        [
            ["Name", "Email", "Complaint", "Location"],
            ["Valid Person", "valid@college.edu", "No water in hostel", "Hostel C Block"],
            ["No Complaint", "person@college.edu", "   ", "Hostel A Block"],
            ["Bad Email", "not-an-email", "Fan is broken", "Hostel A Block"],
            ["Too Many", "extra@college.edu", "Lights are flickering", "Room 1", "unexpected extra"],
        ],
    )

    result = read_complaints(path)

    assert [c.name for c in result.complaints] == ["Valid Person"]
    assert len(result.invalid_rows) == 3
    errors = {row.row_number: row.error for row in result.invalid_rows}
    assert errors[3] == "Complaint text is missing."
    assert errors[4] == "Complainant email address is invalid."
    assert "5 values" in errors[5]
    assert result.invalid_rows[2].extra_values == ("unexpected extra",)
    assert result.invalid_rows[2].raw["Complaint"] == "Lights are flickering"


def test_missing_complaint_column_has_clear_error(tmp_path: Path) -> None:
    path = tmp_path / "wrong.csv"
    _write_rows(path, [["Name", "Course"], ["Ritik", "BCA"]])

    with pytest.raises(ReaderError, match="Could not find a complaint column"):
        read_complaints(path)


def test_duplicate_column_aliases_are_rejected(tmp_path: Path) -> None:
    path = tmp_path / "duplicate_fields.csv"
    _write_rows(
        path,
        [["Complaint", "Description"], ["Fan broken", "Fan broken in room 204"]],
    )

    with pytest.raises(ReaderError, match="both look like the body field"):
        read_complaints(path)


def test_empty_or_missing_file_errors(tmp_path: Path) -> None:
    empty = tmp_path / "empty.csv"
    empty.write_text("", encoding="utf-8")

    with pytest.raises(ReaderError, match="empty"):
        read_complaints(empty)

    with pytest.raises(ReaderError, match="not found"):
        read_complaints(tmp_path / "missing.csv")

    with pytest.raises(ReaderError, match="not a file"):
        read_complaints(tmp_path)
