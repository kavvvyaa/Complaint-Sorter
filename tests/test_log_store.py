from __future__ import annotations

import csv
from datetime import date
from pathlib import Path

from complaint_sorter.fingerprint import complaint_id_from_fingerprint
from complaint_sorter.log_store import LogStore, parse_log_text
from complaint_sorter.processor import compute_fingerprint
from complaint_sorter.reader import read_complaints
from complaint_sorter.timefmt import format_complaint_time

HEADERS = ["Timestamp", "YOUR NAME", "what is your complaint ?", "where is your complaint? ", "course"]
LOG_DATE = date(2026, 12, 23)
SENT_AT = "23 Dec 2026, 8:53 PM"


def _append(store: LogStore, **kwargs):
    kwargs.setdefault("sent_at", SENT_AT)
    return store.append_digest(**kwargs)


def _logged_raw(complaint) -> dict[str, str]:
    """The complaint row as stored in the log (Timestamp is normalized)."""

    row = dict(complaint.raw)
    for header in row:
        if header.strip().lower() == "timestamp":
            row[header] = format_complaint_time(row[header])
    return row


def _write_csv(path: Path, rows: list[list[str]]) -> Path:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(HEADERS)
        writer.writerows(rows)
    return path


def _read_sample(tmp_path: Path, rows: list[list[str]] | None = None):
    if rows is None:
        rows = [
            [
                "2026/12/23 5:02:14 pm GMT+5:30",
                "Ritik Sharma",
                "Fan is not working in room 204",
                "Hostel A Block",
                "BCA",
            ],
            [
                "2026/12/23 5:09:33 pm GMT+5:30",
                "Isha Malhotra",
                "No water in hostel bathroom at night",
                "Hostel C Block",
                "BBA",
            ],
        ]
    source = _write_csv(tmp_path / "complaint1.csv", rows)
    return read_complaints(source)


def test_append_digest_writes_box_with_requested_columns_and_metadata(tmp_path: Path) -> None:
    read_result = _read_sample(tmp_path)
    store = LogStore(tmp_path / "logs")

    path = _append(store,
        log_date=LOG_DATE,
        input_file="complaint1.csv",
        category="hostel",
        recipients=("hostel@college.edu",),
        skipped=1,
        headers=read_result.headers,
        rows=[complaint.raw for complaint in read_result.complaints],
    )

    assert path == tmp_path / "logs" / "2026-12-23-complaint1.log"
    raw_bytes = path.read_bytes()
    assert raw_bytes.startswith(b"\xef\xbb\xbf")
    assert b"\r\n" not in raw_bytes
    text = path.read_text(encoding="utf-8-sig")

    assert "┌─ complaint1.csv " in text
    assert "╭─ complaint1.csv " not in text
    assert "┐\n" in text and "┘\n" in text
    assert "│ CATEGORY  : HOSTEL" in text
    assert "│ Recipient : hostel@college.edu" in text
    assert "│ Sent      : 2" in text
    assert "│ Skipped   : 1" in text
    assert f"│ Sent at   : {SENT_AT}" in text
    assert "23 Dec 2026, 5:02 PM" in text
    assert "GMT+5:30" not in text
    for header in ("Complaint ID", "Timestamp", "YOUR NAME", "what is your complaint ?", "where is your complaint?", "course"):
        assert header in text
    assert "│ # " not in text
    assert "fingerprint" not in text.lower()
    assert "resend" not in text.lower()

    boxes, warnings = parse_log_text(text, path.name)
    assert warnings == []
    assert len(boxes) == 1
    box = boxes[0]
    assert box.input_file == "complaint1.csv"
    assert box.category == "hostel"
    assert box.category_code == "HOSTEL"
    assert box.recipient == "hostel@college.edu"
    assert box.sent == 2
    assert box.skipped == 1
    assert box.sent_at == SENT_AT
    assert box.to_dict()["sent_at"] == SENT_AT
    assert box.headers == tuple(h.strip() for h in HEADERS)
    assert box.fields == ("submitted_at", "name", "body", "location", "course")
    assert box.rows == tuple(_logged_raw(complaint) for complaint in read_result.complaints)
    assert box.row_fingerprints() == [
        compute_fingerprint(complaint) for complaint in read_result.complaints
    ]
    expected_ids = tuple(
        complaint_id_from_fingerprint(compute_fingerprint(complaint))
        for complaint in read_result.complaints
    )
    assert box.row_ids == expected_ids
    assert all(value.startswith("CMP-") for value in box.row_ids)
    for expected_id in expected_ids:
        assert expected_id in text


def test_multiple_boxes_are_separate_and_can_include_multiple_recipients(tmp_path: Path) -> None:
    read_result = _read_sample(tmp_path)
    store = LogStore(tmp_path / "logs")

    _append(store,
        log_date=LOG_DATE,
        input_file="complaint1.csv",
        category="hostel",
        recipients=("hostel@college.edu", "warden@college.edu"),
        skipped=0,
        headers=read_result.headers,
        rows=[read_result.complaints[0].raw],
    )
    path = _append(store,
        log_date=LOG_DATE,
        input_file="complaint1.csv",
        category="account_section",
        recipients=("accounts@college.edu", "finance@college.edu"),
        skipped=3,
        headers=read_result.headers,
        rows=[read_result.complaints[1].raw],
    )

    raw_bytes = path.read_bytes()
    assert raw_bytes.startswith(b"\xef\xbb\xbf")
    assert raw_bytes.count(b"\xef\xbb\xbf") == 1
    text = path.read_text(encoding="utf-8-sig")
    assert text.count("┌─ complaint1.csv ") == 2
    assert "\n\n┌─ complaint1.csv " in text
    assert "╭" not in text and "╮" not in text and "╰" not in text and "╯" not in text

    boxes, warnings = parse_log_text(text, path.name)
    assert warnings == []
    assert [box.category for box in boxes] == ["hostel", "account_section"]
    assert [box.category_code for box in boxes] == ["HOSTEL", "FEES"]
    assert boxes[0].recipient == "hostel@college.edu, warden@college.edu"
    assert boxes[0].sent == 1 and boxes[0].skipped == 0
    assert boxes[1].recipient == "accounts@college.edu, finance@college.edu"
    assert boxes[1].sent == 1 and boxes[1].skipped == 3
    assert boxes[1].rows == (_logged_raw(read_result.complaints[1]),)


def test_wrapped_cells_round_trip_and_fingerprints_match(tmp_path: Path) -> None:
    long_body = (
        "The scholarship amount for the current semester has not been credited "
        "to my bank account even after submitting all required documents."
    )
    rows = [
        [
            "2026/12/23 5:03:27 pm GMT+5:30",
            "Muskan Bansal-Srivastava",
            long_body,
            "Account Section Counter Number One near the main administrative building",
            "B.Tech Computer Science",
        ]
    ]
    read_result = _read_sample(tmp_path, rows)
    store = LogStore(tmp_path / "logs")
    path = _append(store,
        log_date=LOG_DATE,
        input_file="complaint1.csv",
        category="account_section",
        recipients=("accounts@college.edu",),
        skipped=0,
        headers=read_result.headers,
        rows=[read_result.complaints[0].raw],
    )

    # The long cells must have been wrapped onto multiple lines.
    text = path.read_text(encoding="utf-8")
    expected_id = complaint_id_from_fingerprint(
        compute_fingerprint(read_result.complaints[0])
    )
    data_lines = [
        line for line in text.splitlines() if line.startswith("│ ") and f"│ {expected_id} │" in line
    ]
    assert len(data_lines) >= 1
    assert text.count("\n") > 10

    boxes, warnings = parse_log_text(text, path.name)
    assert warnings == []
    assert boxes[0].rows[0]["what is your complaint ?"] == long_body
    assert boxes[0].rows[0]["YOUR NAME"] == "Muskan Bansal-Srivastava"
    assert boxes[0].row_fingerprints() == [compute_fingerprint(read_result.complaints[0])]
    assert boxes[0].row_ids == (expected_id,)


def test_load_seen_fingerprints_scans_all_logs_and_skips_bad_content(tmp_path: Path) -> None:
    read_result = _read_sample(tmp_path)
    log_dir = tmp_path / "logs"
    store = LogStore(log_dir)
    _append(store,
        log_date=date(2026, 12, 23),
        input_file="complaint1.csv",
        category="hostel",
        recipients=("hostel@college.edu",),
        skipped=0,
        headers=read_result.headers,
        rows=[read_result.complaints[0].raw],
    )
    _append(store,
        log_date=date(2026, 12, 22),
        input_file="complaint2.csv",
        category="account_section",
        recipients=("accounts@college.edu",),
        skipped=0,
        headers=read_result.headers,
        rows=[read_result.complaints[1].raw],
    )
    # Non-.log files are ignored completely.
    (log_dir / "notes.txt").write_text(
        store.path_for(date(2026, 12, 23), "complaint1.csv").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    # A legacy/corrupt file produces warnings but does not stop scanning.
    (log_dir / "2026-12-21.log").write_text(
        "\n".join(
            [
                '{"status":"sent","fingerprint":"sha256:old-format"}',
                "╭─ broken.csv ─────────────────╮",
                "│ not a valid box             │",
                "╰─────────────────────────────╯",
                "",
            ]
        ),
        encoding="utf-8",
    )

    seen, warnings = store.load_seen_fingerprints()

    assert seen == {
        compute_fingerprint(read_result.complaints[0]): "hostel",
        compute_fingerprint(read_result.complaints[1]): "account_section",
    }
    assert len(warnings) == 2
    assert any("unrecognized content" in warning and "2026-12-21.log" in warning for warning in warnings)
    assert any("malformed log box" in warning and "2026-12-21.log" in warning for warning in warnings)


def test_missing_log_directory_is_empty(tmp_path: Path) -> None:
    store = LogStore(tmp_path / "not-created")
    seen, warnings = store.load_seen_fingerprints()
    assert seen == {}
    assert warnings == []
    assert not store.log_dir.exists()


def test_optional_columns_are_omitted_from_box_and_fingerprint_still_round_trips(
    tmp_path: Path,
) -> None:
    source = tmp_path / "minimal.csv"
    with source.open("w", encoding="utf-8", newline="") as handle:
        csv.writer(handle).writerows(
            [
                ["Complaint", "Location"],
                ["Lights are flickering in the corridor", "Hostel B Block"],
            ]
        )
    read_result = read_complaints(source)
    store = LogStore(tmp_path / "logs")
    path = _append(store,
        log_date=LOG_DATE,
        input_file="minimal.csv",
        category="hostel",
        recipients=("hostel@college.edu",),
        skipped=0,
        headers=read_result.headers,
        rows=[read_result.complaints[0].raw],
    )

    text = path.read_text(encoding="utf-8-sig")
    assert "Timestamp" not in text
    assert "YOUR NAME" not in text
    assert "course" not in text

    boxes, warnings = parse_log_text(text, path.name)
    assert warnings == []
    assert boxes[0].headers == ("Complaint", "Location")
    assert boxes[0].fields == ("body", "location")
    assert boxes[0].row_fingerprints() == [compute_fingerprint(read_result.complaints[0])]
    assert boxes[0].row_ids == (
        complaint_id_from_fingerprint(compute_fingerprint(read_result.complaints[0])),
    )


def test_legacy_numbered_boxes_are_still_parsed(tmp_path: Path) -> None:
    legacy_box = "\n".join(
        [
            "╭─ old.csv ─────────────────────────────────────────╮",
            "│ CATEGORY  : HOSTEL                                │",
            "│ Recipient : hostel@college.edu                    │",
            "│ Sent      : 1                                     │",
            "│ Skipped   : 0                                     │",
            "├───┬──────────────┬──────────────┬──────────────────┤",
            "│ # │ YOUR NAME    │ what is your complaint ?       │",
            "├───┼──────────────┼──────────────┼──────────────────┤",
            "│ 1 │ Ritik Sharma │ Fan is not working in room 204 │",
            "╰───┴──────────────┴──────────────┴──────────────────╯",
        ]
    )
    boxes, warnings = parse_log_text(legacy_box, "legacy.log")
    assert warnings == []
    assert len(boxes) == 1
    assert boxes[0].row_ids == ("1",)
    assert boxes[0].rows[0]["YOUR NAME"] == "Ritik Sharma"


def test_input_files_and_has_input_file_use_captions(tmp_path: Path) -> None:
    read_result = _read_sample(tmp_path)
    store = LogStore(tmp_path / "logs")
    _append(store,
        log_date=LOG_DATE,
        input_file="complaints/complaint1.csv",
        category="hostel",
        recipients=("hostel@college.edu",),
        skipped=0,
        headers=read_result.headers,
        rows=[read_result.complaints[0].raw],
    )
    _append(store,
        log_date=LOG_DATE,
        input_file="complaint2.csv",
        category="other",
        recipients=("office@college.edu",),
        skipped=0,
        headers=read_result.headers,
        rows=[read_result.complaints[1].raw],
    )
    # Different complaint files on the same day get separate date-named logs.
    first_log = tmp_path / "logs" / "2026-12-23-complaint1.log"
    second_log = tmp_path / "logs" / "2026-12-23-complaint2.log"
    assert first_log.is_file()
    assert second_log.is_file()
    assert first_log.read_text(encoding="utf-8-sig").count("┌─") == 1
    assert second_log.read_text(encoding="utf-8-sig").count("┌─") == 1
    assert "complaint2.csv" not in first_log.read_text(encoding="utf-8-sig")
    assert "complaint1.csv" not in second_log.read_text(encoding="utf-8-sig")

    # Raw log viewer uses basename matching for file selection.
    assert store.input_files() == ["complaint2.csv", "complaints/complaint1.csv"]
    assert store.has_input_file("complaint1.csv") is True
    assert store.has_input_file(r"C:\data\COMPLAINT1.CSV") is True
    assert store.has_input_file("complaint2.csv") is True
    assert store.has_input_file("complaint3.csv") is False
    assert LogStore(tmp_path / "missing").input_files() == []
    assert LogStore(tmp_path / "missing").has_input_file("complaint1.csv") is False
    assert store.path_for(LOG_DATE) == tmp_path / "logs" / "2026-12-23.log"
    assert store.path_for(LOG_DATE, r"C:\data\My File?.CSV") == (
        tmp_path / "logs" / "2026-12-23-My-File.log"
    )


def test_append_digest_drops_already_logged_rows_and_returns_none_when_empty(
    tmp_path: Path,
) -> None:
    read_result = _read_sample(tmp_path)
    store = LogStore(tmp_path / "logs")
    path = _append(store,
        log_date=LOG_DATE,
        input_file="complaint1.csv",
        category="hostel",
        recipients=("hostel@college.edu",),
        skipped=0,
        headers=read_result.headers,
        rows=[complaint.raw for complaint in read_result.complaints],
    )
    assert path is not None
    before = path.read_bytes()

    # Resending the exact same rows writes nothing and returns None.
    assert (
        _append(store,
            log_date=LOG_DATE,
            input_file="complaint1.csv",
            category="hostel",
            recipients=("hostel@college.edu",),
            skipped=0,
            headers=read_result.headers,
            rows=[complaint.raw for complaint in read_result.complaints],
        )
        is None
    )
    assert path.read_bytes() == before
    # Cross-date dedupe also avoids creating an empty log file.
    assert (
        _append(store,
            log_date=date(2026, 12, 24),
            input_file="complaint1.csv",
            category="hostel",
            recipients=("hostel@college.edu",),
            skipped=0,
            headers=read_result.headers,
            rows=[complaint.raw for complaint in read_result.complaints],
        )
        is None
    )
    assert not store.path_for(date(2026, 12, 24), "complaint1.csv").exists()

    # A mixed batch only writes the row whose fingerprint is not logged yet.
    extra_rows = [
        [
            "2026/12/23 5:20:00 pm GMT+5:30",
            "New Student",
            "New hostel complaint",
            "Hostel D Block",
            "BCA",
        ]
    ]
    extra_source = _write_csv(tmp_path / "extra.csv", extra_rows)
    extra = read_complaints(extra_source)
    path2 = _append(store,
        log_date=LOG_DATE,
        input_file="extra.csv",
        category="hostel",
        recipients=("hostel@college.edu",),
        skipped=0,
        headers=extra.headers,
        rows=[read_result.complaints[0].raw, extra.complaints[0].raw],
    )
    assert path2 == tmp_path / "logs" / "2026-12-23-extra.log"
    assert path2 != path
    boxes, warnings = store.load_boxes()
    assert warnings == []
    assert len(boxes) == 2
    assert boxes[1].rows == (_logged_raw(extra.complaints[0]),)
    assert boxes[1].sent == 1
    assert boxes[1].row_fingerprints() == [compute_fingerprint(extra.complaints[0])]


def test_input_history_summarizes_categories_recipients_and_send_time(
    tmp_path: Path,
) -> None:
    read_result = _read_sample(tmp_path)
    store = LogStore(tmp_path / "logs")
    _append(
        store,
        log_date=LOG_DATE,
        input_file="complaint1.csv",
        category="hostel",
        recipients=("hostel@college.edu", "warden@college.edu"),
        skipped=0,
        headers=read_result.headers,
        rows=[read_result.complaints[0].raw],
    )
    _append(
        store,
        log_date=LOG_DATE,
        input_file="complaint1.csv",
        category="account_section",
        recipients=("accounts@college.edu",),
        skipped=0,
        headers=read_result.headers,
        rows=[read_result.complaints[1].raw],
    )

    history = store.input_history("complaint1.csv")
    assert history is not None
    assert history.total_logged == 2
    assert history.email_count == 2
    assert history.last_sent_at == SENT_AT
    assert [entry.category for entry in history.categories] == [
        "hostel",
        "account_section",
    ]
    assert history.categories[0].count == 1
    assert history.categories[0].recipients == (
        "hostel@college.edu",
        "warden@college.edu",
    )
    assert history.categories[0].sent_at == SENT_AT
    assert history.categories[0].log_file == "2026-12-23-complaint1.log"
    assert history.to_dict()["categories"][0]["category"] == "HOSTEL"
    assert store.input_history("missing.csv") is None
    assert LogStore(tmp_path / "missing").input_history("complaint1.csv") is None


def test_parse_log_text_strips_bom_and_accepts_square_boxes(tmp_path: Path) -> None:
    read_result = _read_sample(tmp_path)
    store = LogStore(tmp_path / "logs")
    path = _append(store,
        log_date=LOG_DATE,
        input_file="complaint1.csv",
        category="hostel",
        recipients=("hostel@college.edu",),
        skipped=0,
        headers=read_result.headers,
        rows=[read_result.complaints[0].raw],
    )
    assert path is not None
    text_with_bom = path.read_text(encoding="utf-8")
    assert text_with_bom.startswith("\ufeff")
    boxes, warnings = parse_log_text(text_with_bom, path.name)
    assert warnings == []
    assert len(boxes) == 1
    assert boxes[0].input_file == "complaint1.csv"
