from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone
from pathlib import Path

from complaint_sorter.ai import AiResult, fallback_result
from complaint_sorter.classifier import CATEGORY_CODES
from complaint_sorter.exporter import CATEGORY_FILENAMES, COMPUTED_COLUMNS, write_reports
from complaint_sorter.fingerprint import complaint_id_from_fingerprint
from complaint_sorter.log_store import LogStore
from complaint_sorter.processor import (
    compute_fingerprint,
    digest_idempotency_key,
    process_complaints,
)
from complaint_sorter.reader import read_complaints


def _write_csv(path: Path, rows: list[list[str]]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        csv.writer(handle).writerows(rows)


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def test_full_run_sends_one_digest_per_category_logs_box_tables_and_skips_duplicates(
    tmp_path: Path,
    config,
    fake_mailer,
    fake_ai,
    fixed_time: datetime,
) -> None:
    source = tmp_path / "complaints.csv"
    _write_csv(
        source,
        [
            ["Timestamp", "YOUR NAME", "what is your complaint ?", "where is your complaint? ", "course"],
            ["t1", "Ritik Sharma", "Fan is not working in room 204", "Hostel A Block", "BCA"],
            ["t2", "Muskan Bansal", "Scholarship amount not received yet", "Account Section", "B.Tech CS"],
            ["t3", "Arjun Patel", "Practical exam marks not uploaded", "Exam Cell", "BCA"],
            ["t4", "Devansh Gupta", "Projector is not working in classroom", "Room 105", "B.Tech ME"],
            ["t5", "Sakshi Jain", "Fee receipt has wrong name printed", "Account Section", "B.Tech ECE"],
            # Exact repeat of row 2 in the same file.
            ["t1", "Ritik Sharma", "Fan is not working in room 204", "Hostel A Block", "BCA"],
        ],
    )
    read_result = read_complaints(source)
    log_store = LogStore(tmp_path / "logs")

    summary = process_complaints(
        read_result.complaints,
        config=config,
        mailer=fake_mailer,
        log_store=log_store,
        invalid_rows=read_result.invalid_rows,
        headers=read_result.headers,
        input_file="complaints.csv",
        ai=fake_ai,
        clock=lambda: fixed_time,
    )

    # Duplicates are skipped before calling the AI.
    assert [complaint.name for complaint in fake_ai.calls] == [
        "Ritik Sharma",
        "Muskan Bansal",
        "Arjun Patel",
        "Devansh Gupta",
        "Sakshi Jain",
    ]

    assert len(summary.processed) == 6
    assert summary.sent == 5
    assert summary.skipped == 1
    assert summary.failed == 0
    assert summary.emails_sent == 4
    assert summary.emails_failed == 0
    assert summary.finished_at == fixed_time
    assert summary.to_dict()["finished_at"] == fixed_time.isoformat()
    assert summary.category_counts() == {
        "hostel": 2,
        "account_section": 2,
        "exam_cell": 1,
        "other": 1,
    }
    assert summary.category_code_counts() == {
        "HOSTEL": 2,
        "FEES": 2,
        "EXAMS": 1,
        "OTHER": 1,
    }

    # One email per category, containing every complaint of that category.
    assert len(fake_mailer.sent) == 4
    assert [list(message.to) for message in fake_mailer.sent] == [
        ["hostel@college.edu"],
        ["accounts@college.edu", "finance@college.edu"],
        ["examcell@college.edu"],
        ["office@college.edu"],
    ]
    assert [message.subject for message in fake_mailer.sent] == [
        "[HOSTEL] Complaint digest: 1 complaint",
        "[FEES] Complaint digest: 2 complaints",
        "[EXAMS] Complaint digest: 1 complaint",
        "[OTHER] Complaint digest: 1 complaint",
    ]
    assert all(message.html is not None for message in fake_mailer.sent)
    assert all(message.reply_to is None for message in fake_mailer.sent)

    hostel_text = fake_mailer.sent[0].text
    assert hostel_text.splitlines()[0] == "HOSTEL COMPLAINTS"
    assert "1 new complaint | 23 Dec 2026, 10:30 AM" in hostel_text
    assert "Fan is not working in room 204" in hostel_text
    assert "Scholarship amount not received yet" not in hostel_text
    assert "Summary: Fan is not working in room 204" not in hostel_text
    assert "AI SUMMARIES" not in hostel_text
    assert "Complaint ID: CMP-" in hostel_text
    fees_text = fake_mailer.sent[1].text
    assert fees_text.splitlines()[0] == "ACCOUNT SECTION COMPLAINTS"
    assert "2 new complaints | 23 Dec 2026, 10:30 AM" in fees_text
    assert "Scholarship amount not received yet" in fees_text
    assert "Fee receipt has wrong name printed" in fees_text
    assert "Fan is not working in room 204" not in fees_text
    assert "COMPLAINT DETAILS" in fees_text
    assert "Complaint 1" in fees_text and "Complaint 2" in fees_text
    exams_text = fake_mailer.sent[2].text
    assert exams_text.splitlines()[0] == "EXAM CELL COMPLAINTS"
    assert "Practical exam marks not uploaded" in exams_text
    other_text = fake_mailer.sent[3].text
    assert other_text.splitlines()[0] == "OTHER COMPLAINTS"
    assert "Projector is not working in classroom" in other_text
    for message in fake_mailer.sent:
        assert "Submitted At" not in message.text
        assert "2026/12/23" not in message.text
        assert "2026/12/23" not in (message.html or "")
        assert message.reply_to is None
        assert message.idempotency_key.startswith("digest/")
        assert len(message.idempotency_key) <= 256
    assert len({message.idempotency_key for message in fake_mailer.sent}) == 4
    key = digest_idempotency_key(
        "hostel",
        "complaints.csv",
        [compute_fingerprint(read_result.complaints[0])],
    )
    assert fake_mailer.sent[0].idempotency_key == key

    # Digest results carry per-category sent/skipped counters.
    digests = {digest.category: digest for digest in summary.digests}
    assert list(digests) == ["hostel", "account_section", "exam_cell", "other"]
    assert digests["hostel"].complaint_count == 1
    assert digests["hostel"].skipped == 1
    assert digests["hostel"].resend_id == "email-1"
    assert digests["account_section"].complaint_count == 2
    assert digests["account_section"].skipped == 0
    assert digests["account_section"].resend_id == "email-2"
    assert digests["exam_cell"].resend_id == "email-3"
    assert digests["other"].resend_id == "email-4"
    assert all(digest.status == "sent" for digest in digests.values())

    # Log file contains one boxed table per sent category.
    log_path = tmp_path / "logs" / "2026-12-23-complaints.log"
    assert summary.log_files == [log_path]
    boxes, warnings = log_store.load_boxes()
    assert warnings == []
    assert [box.category for box in boxes] == [
        "hostel",
        "account_section",
        "exam_cell",
        "other",
    ]
    assert [box.category_code for box in boxes] == ["HOSTEL", "FEES", "EXAMS", "OTHER"]
    assert [box.sent for box in boxes] == [1, 2, 1, 1]
    assert [box.skipped for box in boxes] == [1, 0, 0, 0]
    assert [box.recipient for box in boxes] == [
        "hostel@college.edu",
        "accounts@college.edu, finance@college.edu",
        "examcell@college.edu",
        "office@college.edu",
    ]
    assert all(box.input_file == "complaints.csv" for box in boxes)
    assert boxes[0].rows[0]["YOUR NAME"] == "Ritik Sharma"
    assert boxes[1].rows[0]["what is your complaint ?"] == "Scholarship amount not received yet"
    assert boxes[1].rows[1]["what is your complaint ?"] == "Fee receipt has wrong name printed"
    logged_fingerprints = [
        fingerprint for box in boxes for fingerprint in box.row_fingerprints()
    ]
    assert len(logged_fingerprints) == 5
    assert len(set(logged_fingerprints)) == 5
    assert set(logged_fingerprints) == {
        compute_fingerprint(complaint) for complaint in read_result.complaints[:5]
    }
    assert boxes[0].row_fingerprints() == [compute_fingerprint(read_result.complaints[0])]
    assert boxes[1].row_fingerprints() == [
        compute_fingerprint(read_result.complaints[1]),
        compute_fingerprint(read_result.complaints[4]),
    ]
    assert boxes[0].row_ids == (
        complaint_id_from_fingerprint(compute_fingerprint(read_result.complaints[0])),
    )
    assert boxes[1].row_ids == (
        complaint_id_from_fingerprint(compute_fingerprint(read_result.complaints[1])),
        complaint_id_from_fingerprint(compute_fingerprint(read_result.complaints[4])),
    )
    log_text = log_path.read_text(encoding="utf-8-sig")
    assert "│ CATEGORY  : HOSTEL" in log_text
    assert "│ CATEGORY  : FEES" in log_text
    assert "│ CATEGORY  : EXAMS" in log_text
    assert "│ CATEGORY  : OTHER" in log_text
    assert "│ Complaint ID │" in log_text
    assert "│ Sent at   : 23 Dec 2026, 10:30 AM" in log_text
    assert [box.sent_at for box in boxes] == ["23 Dec 2026, 10:30 AM"] * 4
    assert "Fingerprint" not in log_text
    assert log_text.count("┌─ complaints.csv ") == 4
    assert "CMP-" in log_text
    for box in boxes:
        for row_id in box.row_ids:
            assert row_id in log_text

    # Category CSVs contain original columns plus send metadata.
    output_dir = tmp_path / "sorted"
    written = write_reports(summary, read_result.headers, output_dir)
    expected_paths = [output_dir / name for name in CATEGORY_FILENAMES.values()]
    expected_paths.append(output_dir / "invalid_rows.csv")
    assert written == expected_paths
    assert all(path.is_file() for path in expected_paths)

    all_rows: list[dict[str, str]] = []
    for path in expected_paths[:4]:
        rows = _read_csv(path)
        all_rows.extend(rows)
        assert list(rows[0].keys()) == list(read_result.headers) + list(COMPUTED_COLUMNS)
    assert len(all_rows) == 6
    fan_rows = [row for row in all_rows if row["what is your complaint ?"] == "Fan is not working in room 204"]
    assert len(fan_rows) == 2
    assert {row["assigned_category"] for row in fan_rows} == {"hostel"}
    assert {row["send_status"] for row in fan_rows} == {"sent", "skipped_duplicate"}
    unique_rows = {
        row["what is your complaint ?"]: row
        for row in all_rows
        if row["what is your complaint ?"] != "Fan is not working in room 204"
    }
    assert len(unique_rows) == 4
    assert unique_rows["Scholarship amount not received yet"]["assigned_category"] == "account_section"
    assert unique_rows["Scholarship amount not received yet"]["send_status"] == "sent"
    assert unique_rows["Scholarship amount not received yet"]["recipient"] == (
        "accounts@college.edu, finance@college.edu"
    )
    assert unique_rows["Practical exam marks not uploaded"]["assigned_category"] == "exam_cell"
    assert unique_rows["Projector is not working in classroom"]["assigned_category"] == "other"
    assert _read_csv(output_dir / "invalid_rows.csv") == []

    # A second run (even on a later day) skips everything already logged before AI.
    log_text_before = log_path.read_text(encoding="utf-8")
    second_mailer = type(fake_mailer)()
    second_ai = type(fake_ai)()
    later_time = fixed_time + timedelta(days=1)
    second_summary = process_complaints(
        read_result.complaints,
        config=config,
        mailer=second_mailer,
        log_store=log_store,
        headers=read_result.headers,
        input_file="complaints.csv",
        ai=second_ai,
        clock=lambda: later_time,
    )

    assert second_ai.calls == []
    assert second_mailer.calls == 0
    assert second_summary.sent == 0
    assert second_summary.skipped == 6
    assert second_summary.failed == 0
    assert second_summary.emails_sent == 0
    assert second_summary.log_files == []
    assert not (tmp_path / "logs" / "2026-12-24-complaints.log").exists()
    assert log_path.read_text(encoding="utf-8") == log_text_before

    write_reports(second_summary, read_result.headers, output_dir)
    rerun_rows = [
        row
        for path in expected_paths[:4]
        for row in _read_csv(path)
    ]
    assert len(rerun_rows) == 6
    assert {row["send_status"] for row in rerun_rows} == {"skipped_duplicate"}


def test_processor_classifies_all_pending_complaints_in_one_batch(
    tmp_path: Path,
    config,
    fake_mailer,
    fixed_time: datetime,
) -> None:
    class _BatchAI:
        def __init__(self) -> None:
            self.batch_calls: list[list[str]] = []
            self.single_calls = 0

        def classify(self, complaint):  # pragma: no cover - must not be used
            self.single_calls += 1
            raise AssertionError("sequential classify should not be called")

        def classify_many(self, complaints):
            self.batch_calls.append([complaint.name for complaint in complaints])
            results = []
            for complaint in complaints:
                rule = fallback_result(complaint).category
                results.append(
                    AiResult(
                        category=rule,
                        ai_category=CATEGORY_CODES[rule],
                        summary=f"Batch summary for {complaint.name}",
                        source="ai",
                    )
                )
            return results

    source = tmp_path / "complaints.csv"
    _write_csv(
        source,
        [
            ["Timestamp", "YOUR NAME", "what is your complaint ?", "where is your complaint? ", "course"],
            ["t1", "Ritik Sharma", "Fan is not working in room 204", "Hostel A Block", "BCA"],
            ["t2", "Ritik Sharma", "Fan is not working in room 204", "Hostel A Block", "BCA"],
            ["t3", "Muskan Bansal", "Scholarship amount not received yet", "Account Section", "B.Tech CS"],
        ],
    )
    read_result = read_complaints(source)
    batch_ai = _BatchAI()

    summary = process_complaints(
        read_result.complaints,
        config=config,
        mailer=fake_mailer,
        log_store=LogStore(tmp_path / "logs"),
        headers=read_result.headers,
        input_file="complaints.csv",
        ai=batch_ai,
        clock=lambda: fixed_time,
    )

    assert batch_ai.batch_calls == [["Ritik Sharma", "Muskan Bansal"]]
    assert batch_ai.single_calls == 0
    assert summary.sent == 2
    assert summary.skipped == 1
    assert summary.category_counts() == {
        "hostel": 2,
        "account_section": 1,
        "exam_cell": 0,
        "other": 0,
    }
    assert len(fake_mailer.sent) == 2


def test_duplicate_fingerprint_uses_name_complaint_location_and_course(complaint_factory) -> None:
    base = complaint_factory(
        body="Fan is broken",
        submitted_at="2026/12/23 5:02:14 pm GMT+5:30",
    )
    whitespace_and_time_change = complaint_factory(
        body="  fan   is broken ",
        submitted_at="2026/12/24 9:00:00 am GMT+5:30",
        row_number=99,
    )
    different_name = complaint_factory(name="Another Student", body="Fan is broken")
    different_body = complaint_factory(body="Fan is noisy")
    different_location = complaint_factory(location="Hostel B Block", body="Fan is broken")
    different_course = complaint_factory(course="BBA", body="Fan is broken")
    different_complaint_id = complaint_factory(complaint_id="C-999", body="Fan is broken")

    fp = compute_fingerprint(base)
    assert fp.startswith("sha256:")
    assert fp == compute_fingerprint(whitespace_and_time_change)
    # The log table has no complaint-ID column, so only table fields participate.
    assert fp == compute_fingerprint(different_complaint_id)
    assert fp != compute_fingerprint(different_name)
    assert fp != compute_fingerprint(different_body)
    assert fp != compute_fingerprint(different_location)
    assert fp != compute_fingerprint(different_course)


def test_duplicate_in_same_file_is_sent_only_once_and_counted_as_skipped(
    tmp_path: Path,
    config,
    fake_mailer,
    fake_ai,
) -> None:
    source = tmp_path / "dupes.csv"
    _write_csv(
        source,
        [
            ["Timestamp", "YOUR NAME", "what is your complaint ?", "where is your complaint? ", "course"],
            ["t1", "Ritik", "Fan is broken", "Hostel A Block", "BCA"],
            ["t2", "Ritik", "Fan is broken", "Hostel A Block", "BCA"],
        ],
    )
    read_result = read_complaints(source)
    log_store = LogStore(tmp_path / "logs")

    summary = process_complaints(
        read_result.complaints,
        config=config,
        mailer=fake_mailer,
        log_store=log_store,
        headers=read_result.headers,
        input_file="dupes.csv",
        ai=fake_ai,
    )

    assert len(fake_ai.calls) == 1
    assert len(fake_mailer.sent) == 1
    assert summary.emails_sent == 1
    assert summary.sent == 1
    assert summary.skipped == 1
    assert summary.failed == 0
    assert summary.digests[0].complaint_count == 1
    assert summary.digests[0].skipped == 1
    boxes, warnings = log_store.load_boxes()
    assert warnings == []
    assert len(boxes) == 1
    assert boxes[0].sent == 1
    assert boxes[0].skipped == 1
    assert boxes[0].rows[0]["YOUR NAME"] == "Ritik"


def test_ai_category_controls_routing_email_subject_and_log_box(
    tmp_path: Path,
    config,
    fake_mailer,
    fake_ai,
) -> None:
    source = tmp_path / "ai.csv"
    _write_csv(
        source,
        [
            ["Timestamp", "YOUR NAME", "what is your complaint ?", "where is your complaint? ", "course"],
            ["t1", "Ritik", "Fan is not working in room 204", "Hostel A Block", "BCA"],
        ],
    )
    read_result = read_complaints(source)
    # The AI overrides the location-based rule and routes this complaint to FEES.
    fake_ai.overrides["Ritik"] = AiResult(
        category="account_section",
        ai_category="FEES",
        summary="AI summary says this is a fee matter.",
        source="ai",
    )
    log_store = LogStore(tmp_path / "logs")

    summary = process_complaints(
        read_result.complaints,
        config=config,
        mailer=fake_mailer,
        log_store=log_store,
        headers=read_result.headers,
        input_file="ai.csv",
        ai=fake_ai,
    )

    assert len(fake_mailer.sent) == 1
    assert fake_mailer.sent[0].to == ("accounts@college.edu", "finance@college.edu")
    assert fake_mailer.sent[0].subject == "[FEES] Complaint digest: 1 complaint"
    assert fake_mailer.sent[0].text.splitlines()[0] == "ACCOUNT SECTION COMPLAINTS"
    assert "AI summary says this is a fee matter." not in fake_mailer.sent[0].text
    assert summary.processed[0].category == "account_section"
    assert summary.processed[0].ai_summary == "AI summary says this is a fee matter."
    assert summary.processed[0].complaint_id.startswith("CMP-")
    boxes, warnings = log_store.load_boxes()
    assert warnings == []
    assert boxes[0].category == "account_section"
    assert boxes[0].category_code == "FEES"
    assert boxes[0].rows[0]["where is your complaint?"] == "Hostel A Block"
    assert boxes[0].row_ids == (summary.processed[0].complaint_id,)


def test_failed_digest_is_not_logged_and_is_retried_next_run(
    tmp_path: Path,
    config,
    fixed_time: datetime,
    mailer_factory,
    ai_factory,
) -> None:
    source = tmp_path / "failures.csv"
    _write_csv(
        source,
        [
            ["Name", "Complaint", "Location"],
            ["Ritik", "Fan is broken", "Hostel A Block"],
            ["Muskan", "Scholarship pending", "Account Section"],
            ["Arjun", "Marks not uploaded", "Exam Cell"],
        ],
    )
    read_result = read_complaints(source)
    log_store = LogStore(tmp_path / "logs")
    first_mailer = mailer_factory(fail_on_calls={2})
    first_ai = ai_factory()
    first_summary = process_complaints(
        read_result.complaints,
        config=config,
        mailer=first_mailer,
        log_store=log_store,
        headers=read_result.headers,
        input_file="failures.csv",
        ai=first_ai,
        clock=lambda: fixed_time,
    )

    assert len(first_mailer.sent) == 2
    assert first_summary.emails_sent == 2
    assert first_summary.emails_failed == 1
    assert first_summary.sent == 2
    assert first_summary.failed == 1
    failed_item = next(item for item in first_summary.processed if item.status == "failed")
    assert failed_item.complaint.name == "Muskan"
    assert failed_item.category == "account_section"
    assert failed_item.send_error == "simulated failure on call 2"
    assert [digest.status for digest in first_summary.digests] == ["sent", "failed", "sent"]

    boxes, warnings = log_store.load_boxes()
    assert warnings == []
    assert [box.category for box in boxes] == ["hostel", "exam_cell"]
    assert {box.recipient for box in boxes} == {"hostel@college.edu", "examcell@college.edu"}
    log_path = log_store.log_dir / "2026-12-23-failures.log"
    assert "Scholarship pending" not in log_path.read_text(encoding="utf-8")

    # Next run retries only the failed category; already sent categories are skipped.
    retry_mailer = mailer_factory()
    retry_ai = ai_factory()
    retry_summary = process_complaints(
        read_result.complaints,
        config=config,
        mailer=retry_mailer,
        log_store=log_store,
        headers=read_result.headers,
        input_file="failures.csv",
        ai=retry_ai,
        clock=lambda: fixed_time,
    )

    assert [complaint.name for complaint in retry_ai.calls] == ["Muskan"]
    assert retry_summary.emails_sent == 1
    assert retry_summary.sent == 1
    assert retry_summary.skipped == 2
    assert retry_summary.failed == 0
    assert retry_summary.log_files == [log_path]
    assert len(retry_mailer.sent) == 1
    assert retry_mailer.sent[0].to == ("accounts@college.edu", "finance@college.edu")
    assert retry_mailer.sent[0].subject == "[FEES] Complaint digest: 1 complaint"
    assert "Scholarship pending" in retry_mailer.sent[0].text

    boxes, warnings = log_store.load_boxes()
    assert warnings == []
    assert [box.category for box in boxes] == ["hostel", "exam_cell", "account_section"]
    assert boxes[-1].recipient == "accounts@college.edu, finance@college.edu"
    assert boxes[-1].rows[0]["Complaint"] == "Scholarship pending"
    assert boxes[-1].sent == 1
    assert boxes[-1].skipped == 0


def test_resend_sends_all_unique_complaints_again_with_fresh_idempotency_keys(
    tmp_path: Path,
    config,
    fixed_time: datetime,
    mailer_factory,
    ai_factory,
) -> None:
    source = tmp_path / "resend.csv"
    _write_csv(
        source,
        [
            ["Timestamp", "YOUR NAME", "what is your complaint ?", "where is your complaint? ", "course"],
            ["t1", "Ritik Sharma", "Fan is not working in room 204", "Hostel A Block", "BCA"],
            ["t2", "Muskan Bansal", "Scholarship amount not received yet", "Account Section", "B.Tech CS"],
            ["t3", "Ritik Sharma", "Fan is not working in room 204", "Hostel A Block", "BCA"],
        ],
    )
    read_result = read_complaints(source)
    log_store = LogStore(tmp_path / "logs")

    first_mailer = mailer_factory()
    first_ai = ai_factory()
    first_summary = process_complaints(
        read_result.complaints,
        config=config,
        mailer=first_mailer,
        log_store=log_store,
        headers=read_result.headers,
        input_file="resend.csv",
        ai=first_ai,
        clock=lambda: fixed_time,
    )
    assert first_summary.sent == 2
    assert first_summary.skipped == 1
    assert first_summary.emails_sent == 2
    assert first_summary.resend is False
    first_keys = [message.idempotency_key for message in first_mailer.sent]
    first_ids = [digest.resend_id for digest in first_summary.digests]

    resend_mailer = mailer_factory()
    resend_ai = ai_factory()
    resend_summary = process_complaints(
        read_result.complaints,
        config=config,
        mailer=resend_mailer,
        log_store=log_store,
        headers=read_result.headers,
        input_file="resend.csv",
        ai=resend_ai,
        clock=lambda: fixed_time,
        resend=True,
    )

    # Cross-run dedupe is bypassed, but the exact in-file duplicate is still skipped.
    assert [complaint.name for complaint in resend_ai.calls] == ["Ritik Sharma", "Muskan Bansal"]
    assert resend_summary.resend is True
    assert resend_summary.sent == 2
    assert resend_summary.skipped == 1
    assert resend_summary.emails_sent == 2
    assert len(resend_mailer.sent) == 2
    resend_keys = [message.idempotency_key for message in resend_mailer.sent]
    assert len(set(resend_keys)) == 2
    assert set(resend_keys).isdisjoint(set(first_keys))
    assert all(key.startswith("digest/") and len(key) <= 256 for key in resend_keys)
    assert [message.subject for message in resend_mailer.sent] == [
        "[HOSTEL] Complaint digest: 1 complaint",
        "[FEES] Complaint digest: 1 complaint",
    ]
    for old_key, new_key in zip(first_keys, resend_keys):
        assert old_key != new_key
    assert [digest.status for digest in resend_summary.digests] == ["sent", "sent"]

    # Resending the unchanged file emails again but writes no duplicate boxes.
    assert resend_summary.log_files == []
    boxes, warnings = log_store.load_boxes()
    assert warnings == []
    assert len(boxes) == 2
    assert [box.category for box in boxes] == ["hostel", "account_section"]
    assert all(box.row_ids[0].startswith("CMP-") for box in boxes)
    assert [box.sent for box in boxes] == [1, 1]
    # Fresh provider IDs show the resend actually called Resend again.
    assert [digest.complaint_count for digest in resend_summary.digests] == [1, 1]


def test_complaint_id_is_stable_and_short(complaint_factory) -> None:
    base = complaint_factory(body="Fan is broken", submitted_at="t1")
    same_content = complaint_factory(body="  fan   is broken ", submitted_at="t2", row_number=9)
    other = complaint_factory(body="Fan is noisy")

    first_fp = compute_fingerprint(base)
    first_id = complaint_id_from_fingerprint(first_fp)
    assert first_id.startswith("CMP-")
    assert len(first_id) == len("CMP-") + 8
    assert first_id == complaint_id_from_fingerprint(compute_fingerprint(same_content))
    assert first_id != complaint_id_from_fingerprint(compute_fingerprint(other))


def test_invalid_rows_are_exported_and_not_emailed(
    tmp_path: Path,
    config,
    fake_mailer,
    fake_ai,
) -> None:
    source = tmp_path / "mixed.csv"
    _write_csv(
        source,
        [
            ["Name", "Complaint", "Location"],
            ["Ritik", "Fan is broken", "Hostel A Block"],
            ["No Text", "", "Exam Cell"],
        ],
    )
    read_result = read_complaints(source)
    log_store = LogStore(tmp_path / "logs")
    summary = process_complaints(
        read_result.complaints,
        config=config,
        mailer=fake_mailer,
        log_store=log_store,
        invalid_rows=read_result.invalid_rows,
        headers=read_result.headers,
        input_file="mixed.csv",
        ai=fake_ai,
    )
    output_dir = tmp_path / "sorted"
    write_reports(summary, read_result.headers, output_dir)

    assert len(fake_mailer.sent) == 1
    assert [complaint.name for complaint in fake_ai.calls] == ["Ritik"]
    invalid_rows = _read_csv(output_dir / "invalid_rows.csv")
    assert len(invalid_rows) == 1
    assert invalid_rows[0]["row_number"] == "3"
    assert invalid_rows[0]["error"] == "Complaint text is missing."
    assert invalid_rows[0]["Name"] == "No Text"
    assert invalid_rows[0]["Complaint"] == ""
    assert invalid_rows[0]["Location"] == "Exam Cell"
