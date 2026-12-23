from __future__ import annotations

import pytest

from complaint_sorter.classifier import CATEGORIES, classify_complaint, normalize_category


@pytest.mark.parametrize(
    ("category_text", "expected"),
    [
        ("Hostel", "hostel"),
        ("Account Section", "account_section"),
        ("Exam Cell", "exam_cell"),
        ("Other", "other"),
        ("  accounts  ", "account_section"),
        ("Miscellaneous", "other"),
        ("Hostel Related", "hostel"),
        ("not a category", None),
        ("", None),
    ],
)
def test_normalize_category(category_text: str, expected: str | None) -> None:
    assert normalize_category(category_text) == expected


@pytest.mark.parametrize(
    ("category_text", "location", "subject", "body", "expected"),
    [
        # Explicit category wins over other hints.
        ("Hostel", "Exam Cell", "", "Fee receipt is wrong", "hostel"),
        ("Exam Cell", "Account Section", "", "Scholarship pending", "exam_cell"),
        ("Other", "Hostel A Block", "", "Fan not working", "other"),
        # Location is used when the category column is absent or unrecognized.
        ("", "Hostel A Block", "", "Fan is not working in room 204", "hostel"),
        ("", "Hostel Mess", "", "Mess food is too oily", "hostel"),
        ("", "Account Section Counter 1", "", "Bank details not updated", "account_section"),
        ("", "Exam Cell", "", "Practical exam marks not uploaded", "exam_cell"),
        ("Unknown value", "Exam Cell", "", "Marks not uploaded", "exam_cell"),
        # A recognized non-department place is routed to Other.
        ("", "Room 105", "", "Projector is not working in classroom", "other"),
        ("", "College Canteen", "", "Canteen is closed during lunch break", "other"),
        ("", "College Bus Office", "", "College transport fee is too high", "other"),
        # No category or location: keyword scoring.
        ("", "", "", "Scholarship amount not received yet", "account_section"),
        ("", "", "", "Fee receipt has wrong name printed", "account_section"),
        ("", "", "", "Practical exam marks not uploaded", "exam_cell"),
        ("", "", "", "Exam timetable clash between two subjects", "exam_cell"),
        ("", "", "", "No water in hostel bathroom at night", "hostel"),
        ("", "", "", "Hostel laundry is not working", "hostel"),
        ("", "N/A", "", "Mess timing is not suitable for evening classes", "hostel"),
        ("", "", "", "Projector is not working in classroom", "other"),
        # Ambiguous wording and empty text fall back to Other.
        ("", "", "", "Exam fee not refunded", "other"),
        ("", "", "", "", "other"),
    ],
)
def test_classify_complaint(
    category_text: str,
    location: str,
    subject: str,
    body: str,
    expected: str,
) -> None:
    assert (
        classify_complaint(
            category_text=category_text,
            location=location,
            subject=subject,
            body=body,
        )
        == expected
    )


def test_all_categories_are_covered() -> None:
    assert CATEGORIES == ("hostel", "account_section", "exam_cell", "other")
