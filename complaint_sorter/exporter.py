"""Write sorted category CSVs and the invalid-row report."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Iterable

from .classifier import CATEGORIES
from .processor import ProcessedComplaint, RunSummary
from .reader import InvalidRow

CATEGORY_FILENAMES: dict[str, str] = {
    "hostel": "hostel.csv",
    "account_section": "account_section.csv",
    "exam_cell": "exam_cell.csv",
    "other": "other.csv",
}

COMPUTED_COLUMNS: tuple[str, ...] = (
    "assigned_category",
    "recipient",
    "send_status",
    "send_error",
)


def _write_csv(path: Path, fieldnames: list[str], rows: Iterable[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def _processed_row(item: ProcessedComplaint) -> dict[str, str]:
    row = dict(item.complaint.raw)
    row.update(
        {
            "assigned_category": item.category,
            "recipient": ", ".join(item.recipients),
            "send_status": item.status,
            "send_error": item.send_error,
        }
    )
    return row


def _invalid_row_payload(row: InvalidRow, headers: list[str]) -> dict[str, str]:
    payload = {"row_number": str(row.row_number), "error": row.error}
    for header in headers:
        payload[header] = row.raw.get(header, "")
    payload["extra_values"] = (
        json.dumps(list(row.extra_values), ensure_ascii=False) if row.extra_values else ""
    )
    return payload


def write_reports(summary: RunSummary, headers: Iterable[str], output_dir: str | Path) -> list[Path]:
    """Write one CSV per category plus ``invalid_rows.csv``.

    Category files always exist, even when they only contain a header row.
    """

    output_path = Path(output_dir)
    original_headers = list(headers)
    fieldnames = original_headers + list(COMPUTED_COLUMNS)
    written: list[Path] = []

    for category in CATEGORIES:
        rows = [
            _processed_row(item)
            for item in summary.processed
            if item.category == category
        ]
        path = output_path / CATEGORY_FILENAMES[category]
        _write_csv(path, fieldnames, rows)
        written.append(path)

    invalid_path = output_path / "invalid_rows.csv"
    invalid_fields = ["row_number", "error", *original_headers, "extra_values"]
    _write_csv(
        invalid_path,
        invalid_fields,
        (_invalid_row_payload(row, original_headers) for row in summary.invalid_rows),
    )
    written.append(invalid_path)
    return written
