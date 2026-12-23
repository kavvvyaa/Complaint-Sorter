"""Command-line entry point for the complaint sorter."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Sequence

from complaint_sorter.ai import FallbackComplaintAI, GeminiComplaintAI
from complaint_sorter.classifier import CATEGORIES, CATEGORY_CODES
from complaint_sorter.config import ConfigError, load_config
from complaint_sorter.exporter import write_reports
from complaint_sorter.log_store import LogStore
from complaint_sorter.mailer import ResendMailer
from complaint_sorter.processor import ProcessedComplaint, RunSummary, process_complaints
from complaint_sorter.reader import ReaderError, read_complaints

PROJECT_ROOT = Path(__file__).resolve().parent
LOG_DIR = PROJECT_ROOT / "logs"
OUTPUT_DIR = PROJECT_ROOT / "sorted"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Sort complaints with Gemini AI, email one digest per category to the "
            "right authority through Resend, and record sent digests in boxed "
            "table logs."
        )
    )
    parser.add_argument(
        "file_path",
        nargs="?",
        metavar="COMPLAINT_CSV",
        help="Path to the complaint CSV. If omitted, you will be prompted for it.",
    )
    parser.add_argument(
        "-f",
        "--file",
        dest="file_option",
        metavar="COMPLAINT_CSV",
        help="Path to the complaint CSV (alternative to the positional argument).",
    )
    parser.add_argument(
        "--events",
        action="store_true",
        help="Print newline-delimited JSON events for the Ink terminal UI.",
    )
    parser.add_argument(
        "--logs-json",
        action="store_true",
        help="Print all parsed log boxes as JSON and exit.",
    )
    parser.add_argument(
        "--inspect",
        action="store_true",
        help=(
            "Read the CSV and print JSON with its complaint count and whether "
            "its filename already appears in the logs, then exit."
        ),
    )
    parser.add_argument(
        "--resend",
        action="store_true",
        help=(
            "Resend all unique complaints in the input file as fresh category "
            "digest emails, bypassing the cross-run duplicate check."
        ),
    )
    return parser


def _clean_path_input(value: str) -> str:
    cleaned = value.strip()
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in {'"', "'"}:
        cleaned = cleaned[1:-1].strip()
    return os.path.expandvars(os.path.expanduser(cleaned))


def _display_path(path: Path) -> str:
    try:
        return str(path.relative_to(PROJECT_ROOT))
    except ValueError:
        return str(path)


def _emit_event(event: dict[str, object]) -> None:
    print(json.dumps(event, ensure_ascii=False), flush=True)


def _human_emitter():
    def emit(event: dict[str, object]) -> None:
        kind = event.get("event")
        if kind == "ai":
            name = event.get("name") or "Complaint"
            print(f"\n[{event['index']}/{event['total']}] {name}")
            print("AI result: " + json.dumps(event.get("result", {}), ensure_ascii=False))
            if event.get("source") == "fallback":
                reason = event.get("error") or "Gemini unavailable"
                print(f"   rule-based fallback used ({reason})", file=sys.stderr)
        elif kind == "skip":
            name = event.get("name") or "Complaint"
            reason = event.get("reason") or "already logged"
            print(
                f"[{event['index']}/{event['total']}] {name}: skipped "
                f"({reason}) [{event.get('category')}]"
            )
        elif kind == "digest_sending":
            recipients = ", ".join(str(r) for r in event.get("recipients", []))
            print(
                f"Sending {event.get('category')} digest with {event.get('count')} "
                f"complaint(s) to {recipients}..."
            )
        elif kind == "digest_sent":
            recipients = ", ".join(str(r) for r in event.get("recipients", []))
            print(
                f"Sent {event.get('category')} digest ({event.get('count')} complaint(s)) "
                f"-> {recipients} [resend id: {event.get('resend_id') or 'n/a'}]"
            )
        elif kind == "digest_failed":
            print(
                f"Failed to send {event.get('category')} digest "
                f"({event.get('count')} complaint(s)): {event.get('error')}",
                file=sys.stderr,
            )
        elif kind == "warning":
            print(f"Warning: {event.get('message')}", file=sys.stderr)

    return emit


def _print_summary(summary: RunSummary) -> None:
    counts = summary.category_code_counts()
    category_summary = ", ".join(
        f"{CATEGORY_CODES[category]}={counts[CATEGORY_CODES[category]]}"
        for category in CATEGORIES
    )

    skipped_label = "Skipped (duplicates)" if summary.resend else "Skipped (already logged)"
    print("\nComplaint run summary")
    if summary.resend:
        print("  Mode:                     Resend all complaints")
    print(f"  Valid complaints:         {len(summary.processed)}")
    print(f"  Emails sent (digests):    {summary.emails_sent}")
    print(f"  Complaints sent:          {summary.sent}")
    print(f"  {skipped_label + ':':<25} {summary.skipped}")
    print(f"  Failed complaints:        {summary.failed}")
    print(f"  Invalid rows:             {len(summary.invalid_rows)}")
    print(f"  Categories:               {category_summary}")
    if summary.log_files:
        print(
            "  Log file(s):              "
            + ", ".join(_display_path(path) for path in summary.log_files)
        )
    else:
        print("  Log file(s):              no new entries")
    print(f"  Sorted output:            {_display_path(OUTPUT_DIR)}/")


def _failed_lines(failed_items: Sequence[ProcessedComplaint]) -> list[str]:
    lines: list[str] = []
    for item in failed_items:
        lines.append(
            f"  Row {item.complaint.row_number} "
            f"[{CATEGORY_CODES[item.category]} -> {', '.join(item.recipients)}]: "
            f"{item.send_error}"
        )
    return lines


def main(argv: Sequence[str] | None = None) -> int:
    # Make JSON events and Unicode names safe on Windows consoles with legacy
    # code pages (for example cp1252).
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass

    parser = build_parser()
    args = parser.parse_args(argv)

    if args.logs_json:
        boxes, warnings = LogStore(LOG_DIR).load_boxes()
        print(
            json.dumps(
                {
                    "log_dir": str(LOG_DIR),
                    "boxes": [box.to_dict() for box in boxes],
                    "warnings": warnings,
                },
                ensure_ascii=False,
            )
        )
        return 0

    if args.file_option and args.file_path:
        parser.error("Provide the complaint CSV once, either positionally or with --file.")

    raw_path = args.file_option or args.file_path
    if not raw_path:
        if args.events or args.inspect:
            flag = "--events" if args.events else "--inspect"
            print(f"Error: {flag} requires a complaint CSV path.", file=sys.stderr)
            return 2
        try:
            raw_path = input("Path to the complaint CSV: ")
        except (EOFError, KeyboardInterrupt):
            print("\nNo complaint file provided.", file=sys.stderr)
            return 130

    cleaned_path = _clean_path_input(raw_path)
    if not cleaned_path:
        print("No complaint file provided.", file=sys.stderr)
        return 2

    input_path = Path(cleaned_path)
    if not input_path.exists():
        print(f"Error: complaint file not found: {input_path}", file=sys.stderr)
        return 2
    if not input_path.is_file():
        print(f"Error: complaint path is not a file: {input_path}", file=sys.stderr)
        return 2

    if args.inspect:
        try:
            inspected = read_complaints(input_path)
        except ReaderError as exc:
            print(f"Could not read complaints: {exc}", file=sys.stderr)
            return 2
        log_store = LogStore(LOG_DIR)
        history = log_store.input_history(input_path.name)
        print(
            json.dumps(
                {
                    "file": input_path.name,
                    "path": str(input_path),
                    "total": len(inspected.complaints),
                    "invalid": len(inspected.invalid_rows),
                    "already_logged": history is not None,
                    "history": history.to_dict() if history else None,
                },
                ensure_ascii=False,
            )
        )
        return 0

    try:
        config = load_config()
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2

    try:
        read_result = read_complaints(input_path)
    except ReaderError as exc:
        print(f"Could not read complaints: {exc}", file=sys.stderr)
        return 2

    emitter = _emit_event if args.events else _human_emitter()
    if args.events:
        _emit_event(
            {
                "event": "read",
                "file": input_path.name,
                "path": str(input_path),
                "total": len(read_result.complaints),
                "invalid": len(read_result.invalid_rows),
                "headers": list(read_result.headers),
                "resend": bool(args.resend),
            }
        )

    if config.gemini_api_key:
        ai_engine = GeminiComplaintAI(config.gemini_api_key, config.gemini_model)
    else:
        ai_engine = FallbackComplaintAI()
        emitter(
            {
                "event": "warning",
                "message": "GEMINI_API_KEY is not set; using rule-based fallback classification.",
            }
        )

    mailer = ResendMailer(config.api_key, config.from_email)
    log_store = LogStore(LOG_DIR)

    try:
        summary = process_complaints(
            read_result.complaints,
            config=config,
            mailer=mailer,
            log_store=log_store,
            invalid_rows=read_result.invalid_rows,
            headers=read_result.headers,
            input_file=input_path.name,
            ai=ai_engine,
            emit=emitter,
            resend=bool(args.resend),
        )
    except KeyboardInterrupt:
        print(
            "\nInterrupted. Emails already sent have been logged; run again to continue.",
            file=sys.stderr,
        )
        return 130
    except OSError as exc:
        print(f"Run stopped because a log could not be written: {exc}", file=sys.stderr)
        return 1

    try:
        write_reports(summary, read_result.headers, OUTPUT_DIR)
    except OSError as exc:
        print(
            f"Emails were processed, but reports could not be written: {exc}",
            file=sys.stderr,
        )
        return 1

    for warning in summary.log_warnings:
        emitter({"event": "warning", "message": warning})

    failed_items = [item for item in summary.processed if item.status == "failed"]
    if failed_items and not args.events:
        print(
            "\nFailed emails (not logged, will be retried on the next run):",
            file=sys.stderr,
        )
        for line in _failed_lines(failed_items):
            print(line, file=sys.stderr)

    if args.events:
        payload = summary.to_dict()
        payload["output_dir"] = str(OUTPUT_DIR)
        payload["log_dir"] = str(LOG_DIR)
        _emit_event({"event": "done", "summary": payload})
    else:
        _print_summary(summary)

    return 0 if not failed_items else 1


if __name__ == "__main__":
    raise SystemExit(main())
