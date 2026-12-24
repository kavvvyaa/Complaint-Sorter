from __future__ import annotations

import csv
import json
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

import main as main_module
from complaint_sorter.config import ConfigError
from complaint_sorter.log_store import LogStore
from complaint_sorter.reader import read_complaints


def _write_csv(path: Path, rows: list[list[str]]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        csv.writer(handle).writerows(rows)


def _patch(monkeypatch, config, fake_mailer, tmp_path: Path) -> None:
    monkeypatch.setattr(main_module, "load_config", lambda: config)
    monkeypatch.setattr(main_module, "ResendMailer", lambda api_key, from_email: fake_mailer)
    monkeypatch.setattr(main_module, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(main_module, "OUTPUT_DIR", tmp_path / "sorted")


def _project_rows() -> list[list[str]]:
    return [
        ["Timestamp", "YOUR NAME", "what is your complaint ?", "where is your complaint? ", "course"],
        ["t1", "Ritik Sharma", "Fan is not working in room 204", "Hostel A Block", "BCA"],
        ["t2", "Muskan Bansal", "Scholarship amount not received yet", "Account Section", "B.Tech CS"],
    ]


def test_missing_file_returns_2(tmp_path: Path, capsys) -> None:
    code = main_module.main(["--file", str(tmp_path / "missing.csv")])
    assert code == 2
    assert "complaint file not found" in capsys.readouterr().err.lower()


def test_missing_config_returns_2(tmp_path: Path, monkeypatch, capsys) -> None:
    source = tmp_path / "complaints.csv"
    _write_csv(source, [["Complaint"], ["Fan is broken"]])

    def fail_config():
        raise ConfigError("Missing required .env value(s): RESEND_API_KEY")

    monkeypatch.setattr(main_module, "load_config", fail_config)

    code = main_module.main([str(source)])

    assert code == 2
    output = capsys.readouterr()
    assert "Configuration error" in output.err
    assert "RESEND_API_KEY" in output.err


def test_unreadable_csv_returns_2(tmp_path: Path, config, monkeypatch, capsys) -> None:
    source = tmp_path / "bad.csv"
    _write_csv(source, [["Name"], ["No complaint column"]])
    monkeypatch.setattr(main_module, "load_config", lambda: config)

    code = main_module.main([str(source)])

    assert code == 2
    assert "Could not find a complaint column" in capsys.readouterr().err


def test_end_to_end_cli_run_and_rerun_skips_logged_complaints(
    tmp_path: Path,
    config,
    fake_mailer,
    monkeypatch,
    capsys,
) -> None:
    source = tmp_path / "complaints.csv"
    _write_csv(source, _project_rows())
    logs_dir = tmp_path / "logs"
    output_dir = tmp_path / "sorted"
    _patch(monkeypatch, config, fake_mailer, tmp_path)

    first_code = main_module.main(["--file", str(source)])
    first_output = capsys.readouterr()

    assert first_code == 0
    assert "Emails sent (digests):    2" in first_output.out
    assert "Complaints sent:          2" in first_output.out
    assert "Skipped (already logged): 0" in first_output.out
    assert "Hostel=1" not in first_output.out
    assert "Categories:               HOSTEL=1, FEES=1, EXAMS=0, OTHER=0" in first_output.out
    assert first_output.out.count("AI result:") == 2
    assert '"category": "HOSTEL"' in first_output.out
    assert '"summary": "Fan is not working in room 204"' in first_output.out
    assert len(fake_mailer.sent) == 2
    assert [message.subject for message in fake_mailer.sent] == [
        "[HOSTEL] Complaint digest: 1 complaint",
        "[FEES] Complaint digest: 1 complaint",
    ]
    log_path = logs_dir / f"{date.today().isoformat()}-complaints.log"
    assert log_path.is_file()
    boxes, warnings = LogStore(logs_dir).load_boxes()
    assert warnings == []
    assert [box.category for box in boxes] == ["hostel", "account_section"]
    assert (output_dir / "hostel.csv").is_file()
    assert (output_dir / "account_section.csv").is_file()
    assert (output_dir / "exam_cell.csv").is_file()
    assert (output_dir / "other.csv").is_file()
    assert (output_dir / "invalid_rows.csv").is_file()

    second_code = main_module.main(["--file", str(source)])
    second_output = capsys.readouterr()

    assert second_code == 0
    assert "Emails sent (digests):    0" in second_output.out
    assert "Complaints sent:          0" in second_output.out
    assert "Skipped (already logged): 2" in second_output.out
    assert "AI result:" not in second_output.out
    assert len(fake_mailer.sent) == 2


def test_prompts_for_path_and_strips_wrapping_quotes(
    tmp_path: Path,
    config,
    fake_mailer,
    monkeypatch,
    capsys,
) -> None:
    source = tmp_path / "complaints with spaces.csv"
    _write_csv(source, [["Complaint", "Location"], ["Fan is broken", "Hostel A Block"]])
    _patch(monkeypatch, config, fake_mailer, tmp_path)
    monkeypatch.setattr("builtins.input", lambda prompt="": f'"{source}"')

    code = main_module.main([])

    assert code == 0
    output = capsys.readouterr().out
    assert "Emails sent (digests):    1" in output
    assert "Complaints sent:          1" in output
    assert len(fake_mailer.sent) == 1


def test_failed_send_returns_1_and_is_not_logged(
    tmp_path: Path,
    config,
    mailer_factory,
    monkeypatch,
    capsys,
) -> None:
    source = tmp_path / "complaints.csv"
    _write_csv(source, [["Complaint", "Location"], ["Fan is broken", "Hostel A Block"]])
    failing_mailer = mailer_factory(fail_on_calls={1})
    _patch(monkeypatch, config, failing_mailer, tmp_path)

    code = main_module.main([str(source)])
    captured = capsys.readouterr()

    assert code == 1
    assert "Emails sent (digests):    0" in captured.out
    assert "Failed complaints:        1" in captured.out
    assert "Failed emails" in captured.err
    assert "Row 2 [HOSTEL -> hostel@college.edu]: simulated failure on call 1" in captured.err
    assert not (tmp_path / "logs").exists()


def test_events_mode_prints_machine_readable_json_lines(
    tmp_path: Path,
    config,
    fake_mailer,
    monkeypatch,
    capsys,
) -> None:
    source = tmp_path / "complaints.csv"
    _write_csv(source, _project_rows())
    _patch(monkeypatch, config, fake_mailer, tmp_path)

    code = main_module.main(["--file", str(source), "--events"])
    captured = capsys.readouterr()

    assert code == 0
    lines = [line for line in captured.out.splitlines() if line.strip()]
    events = [json.loads(line) for line in lines]  # every stdout line must be JSON
    kinds = [event["event"] for event in events]
    assert "read" in kinds
    assert "start" in kinds
    assert "done" in kinds

    read_event = next(event for event in events if event["event"] == "read")
    assert read_event["file"] == "complaints.csv"
    assert read_event["total"] == 2
    assert read_event["invalid"] == 0
    assert "what is your complaint ?" in read_event["headers"]

    ai_events = [event for event in events if event["event"] == "ai"]
    assert len(ai_events) == 2
    assert [event["result"]["category"] for event in ai_events] == ["HOSTEL", "FEES"]
    assert all(set(event["result"]) == {"category", "summary"} for event in ai_events)
    assert all(event["result"]["summary"] for event in ai_events)
    assert ai_events[0]["name"] == "Ritik Sharma"
    assert ai_events[0]["result"]["summary"] == "Fan is not working in room 204"

    sent_events = [event for event in events if event["event"] == "digest_sent"]
    assert [event["category"] for event in sent_events] == ["HOSTEL", "FEES"]
    assert sent_events[0]["recipients"] == ["hostel@college.edu"]
    assert sent_events[0]["resend_id"] == "email-1"
    assert sent_events[1]["count"] == 1

    done = next(event for event in events if event["event"] == "done")["summary"]
    assert done["file"] == "complaints.csv"
    assert done["valid"] == 2
    assert done["emails_sent"] == 2
    assert done["emails_failed"] == 0
    assert done["complaints_sent"] == 2
    assert done["skipped"] == 0
    assert done["failed"] == 0
    assert done["invalid"] == 0
    assert done["categories"] == {"HOSTEL": 1, "FEES": 1, "EXAMS": 0, "OTHER": 0}
    assert len(done["log_files"]) == 1
    assert Path(done["log_files"][0]).is_file()
    assert len(done["digests"]) == 2
    assert all(digest["status"] == "sent" for digest in done["digests"])


def test_events_mode_requires_a_file_path(tmp_path: Path, capsys) -> None:
    code = main_module.main(["--events"])
    assert code == 2
    assert "--events requires" in capsys.readouterr().err


def test_inspect_reports_counts_and_already_logged_without_loading_config(
    tmp_path: Path,
    monkeypatch,
    capsys,
) -> None:
    source = tmp_path / "complaints.csv"
    _write_csv(source, _project_rows())
    logs_dir = tmp_path / "logs"
    monkeypatch.setattr(main_module, "LOG_DIR", logs_dir)

    def fail_config():
        raise AssertionError("--inspect must not load configuration")

    monkeypatch.setattr(main_module, "load_config", fail_config)

    first_code = main_module.main(["--inspect", "--file", str(source)])
    first = json.loads(capsys.readouterr().out)
    assert first_code == 0
    assert first["file"] == "complaints.csv"
    assert first["total"] == 2
    assert first["invalid"] == 0
    assert first["already_logged"] is False
    assert first["history"] is None

    read_result = read_complaints(source)
    LogStore(logs_dir).append_digest(
        log_date=date(2026, 12, 23),
        input_file="complaints.csv",
        category="hostel",
        recipients=("hostel@college.edu",),
        skipped=0,
        sent_at="23 Dec 2026, 8:53 PM",
        headers=read_result.headers,
        rows=[read_result.complaints[0].raw],
    )

    second_code = main_module.main(["--inspect", "--file", str(source)])
    second = json.loads(capsys.readouterr().out)
    assert second_code == 0
    assert second["already_logged"] is True
    assert second["total"] == 2
    assert second["history"]["total_logged"] == 1
    assert second["history"]["email_count"] == 1
    assert second["history"]["last_sent_at"] == "23 Dec 2026, 8:53 PM"
    assert second["history"]["categories"] == [
        {
            "category": "HOSTEL",
            "count": 1,
            "recipients": ["hostel@college.edu"],
            "sent_at": "23 Dec 2026, 8:53 PM",
            "log_file": "2026-12-23-complaints.log",
        }
    ]


def test_inspect_requires_a_file_path(capsys) -> None:
    code = main_module.main(["--inspect"])
    assert code == 2
    assert "--inspect requires" in capsys.readouterr().err


def test_resend_flag_resends_logged_complaints_with_fresh_keys_and_keeps_old_boxes(
    tmp_path: Path,
    config,
    fake_mailer,
    monkeypatch,
    capsys,
) -> None:
    source = tmp_path / "complaints.csv"
    _write_csv(source, _project_rows())
    logs_dir = tmp_path / "logs"
    _patch(monkeypatch, config, fake_mailer, tmp_path)

    assert main_module.main(["--file", str(source)]) == 0
    capsys.readouterr()
    first_keys = [message.idempotency_key for message in fake_mailer.sent]
    assert len(first_keys) == 2
    assert len(LogStore(logs_dir).load_boxes()[0]) == 2

    code = main_module.main(["--file", str(source), "--events", "--resend"])
    captured = capsys.readouterr()

    assert code == 0
    events = [json.loads(line) for line in captured.out.splitlines() if line.strip()]
    read_event = next(event for event in events if event["event"] == "read")
    assert read_event["resend"] is True
    start_event = next(event for event in events if event["event"] == "start")
    assert start_event["resend"] is True
    ai_events = [event for event in events if event["event"] == "ai"]
    assert len(ai_events) == 2
    done = next(event for event in events if event["event"] == "done")["summary"]
    assert done["resend"] is True
    assert done["valid"] == 2
    assert done["skipped"] == 0
    assert done["complaints_sent"] == 2
    assert done["emails_sent"] == 2

    assert len(fake_mailer.sent) == 4
    second_keys = [message.idempotency_key for message in fake_mailer.sent[2:]]
    assert len(set(second_keys)) == 2
    assert set(second_keys).isdisjoint(first_keys)
    assert done["log_files"] == []
    boxes, warnings = LogStore(logs_dir).load_boxes()
    assert warnings == []
    assert len(boxes) == 2
    assert [box.category for box in boxes] == ["hostel", "account_section"]
    assert all(box.row_ids[0].startswith("CMP-") for box in boxes)


def test_logs_json_prints_parsed_boxes(
    tmp_path: Path,
    config,
    fake_mailer,
    monkeypatch,
    capsys,
) -> None:
    source = tmp_path / "complaints.csv"
    _write_csv(source, _project_rows())
    _patch(monkeypatch, config, fake_mailer, tmp_path)
    assert main_module.main(["--file", str(source)]) == 0
    capsys.readouterr()

    code = main_module.main(["--logs-json"])
    payload = json.loads(capsys.readouterr().out)

    assert code == 0
    assert payload["warnings"] == []
    assert [box["category_code"] for box in payload["boxes"]] == ["HOSTEL", "FEES"]
    assert payload["boxes"][0]["input_file"] == "complaints.csv"
    assert payload["boxes"][0]["sent"] == 1
    assert payload["boxes"][0]["rows"][0]["YOUR NAME"] == "Ritik Sharma"


def test_gemini_engine_is_used_when_api_key_is_configured(
    tmp_path: Path,
    config,
    fake_mailer,
    fake_ai,
    monkeypatch,
    capsys,
) -> None:
    source = tmp_path / "complaints.csv"
    _write_csv(source, _project_rows())
    gemini_config = replace(config, gemini_api_key="fake-gemini-key", gemini_model="gemini-test")
    calls: list[tuple[str, str]] = []

    def fake_gemini(api_key: str, model: str):
        calls.append((api_key, model))
        return fake_ai

    monkeypatch.setattr(main_module, "GeminiComplaintAI", fake_gemini)
    _patch(monkeypatch, gemini_config, fake_mailer, tmp_path)

    code = main_module.main(["--file", str(source), "--events"])
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]

    assert code == 0
    assert calls == [("fake-gemini-key", "gemini-test")]
    assert [call.name for call in fake_ai.calls] == ["Ritik Sharma", "Muskan Bansal"]
    ai_events = [event for event in events if event["event"] == "ai"]
    assert all(event["source"] == "ai" for event in ai_events)
    assert ai_events[0]["result"]["summary"] == "Summary: Fan is not working in room 204"


def test_both_positional_and_option_path_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as error:
        main_module.main(["--file", str(tmp_path / "a.csv"), str(tmp_path / "b.csv")])
    assert error.value.code == 2
