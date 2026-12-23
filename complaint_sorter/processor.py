"""Classify complaints with AI, email one digest per category, and log results."""

from __future__ import annotations

import hashlib
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Sequence

from .ai import AiResult, ComplaintAI, FallbackComplaintAI, fallback_result
from .classifier import CATEGORIES, CATEGORY_CODES, classify_complaint
from .config import Config
from .fingerprint import complaint_fingerprint, complaint_id_from_fingerprint
from .log_store import LogStore
from .mailer import (
    DigestItem,
    EmailSendError,
    Mailer,
    build_digest_email,
    format_sent_at,
)
from .reader import Complaint, InvalidRow

EventCallback = Callable[[dict[str, object]], None]


def compute_fingerprint(complaint: Complaint) -> str:
    """Return the duplicate-detection fingerprint for a complaint.

    It is built from the normalized name, complaint text, location and course:
    the fields stored in the log table. Submission time and row number are
    excluded, so re-importing the same complaint later still counts as a
    duplicate.
    """

    return complaint_fingerprint(complaint)


def digest_idempotency_key(
    category: str,
    input_file: str,
    fingerprints: Sequence[str],
    nonce: str = "",
) -> str:
    digest = hashlib.sha256()
    digest.update(category.encode("utf-8"))
    digest.update(b"\x1f" + Path(input_file or "input").name.casefold().encode("utf-8"))
    for fingerprint in sorted(fingerprints):
        digest.update(b"\x1f" + fingerprint.encode("utf-8"))
    if nonce:
        digest.update(b"\x1fresend=" + nonce.encode("utf-8"))
    return f"digest/{digest.hexdigest()}"


@dataclass(frozen=True)
class ProcessedComplaint:
    complaint: Complaint
    fingerprint: str
    category: str
    recipients: tuple[str, ...]
    status: str  # "sent", "skipped_duplicate", or "failed"
    resend_id: str = ""
    send_error: str = ""
    ai_summary: str = ""
    ai_source: str = "ai"

    @property
    def complaint_id(self) -> str:
        return complaint_id_from_fingerprint(self.fingerprint)


@dataclass(frozen=True)
class DigestResult:
    category: str
    recipients: tuple[str, ...]
    status: str  # "sent" or "failed"
    complaint_count: int
    skipped: int
    resend_id: str = ""
    subject: str = ""
    error: str = ""


@dataclass
class RunSummary:
    input_file: str = ""
    resend: bool = False
    processed: list[ProcessedComplaint] = field(default_factory=list)
    invalid_rows: list[InvalidRow] = field(default_factory=list)
    log_warnings: list[str] = field(default_factory=list)
    log_files: list[Path] = field(default_factory=list)
    digests: list[DigestResult] = field(default_factory=list)
    finished_at: datetime | None = None

    def count(self, status: str) -> int:
        return sum(1 for item in self.processed if item.status == status)

    @property
    def sent(self) -> int:
        """Number of complaints included in successfully sent digest emails."""

        return self.count("sent")

    @property
    def skipped(self) -> int:
        return self.count("skipped_duplicate")

    @property
    def failed(self) -> int:
        return self.count("failed")

    @property
    def emails_sent(self) -> int:
        return sum(1 for digest in self.digests if digest.status == "sent")

    @property
    def emails_failed(self) -> int:
        return sum(1 for digest in self.digests if digest.status == "failed")

    def category_counts(self) -> dict[str, int]:
        counts = {category: 0 for category in CATEGORIES}
        for item in self.processed:
            counts[item.category] = counts.get(item.category, 0) + 1
        return counts

    def category_code_counts(self) -> dict[str, int]:
        return {
            CATEGORY_CODES[category]: count
            for category, count in self.category_counts().items()
        }

    def to_dict(self) -> dict[str, object]:
        return {
            "file": self.input_file,
            "resend": self.resend,
            "valid": len(self.processed),
            "emails_sent": self.emails_sent,
            "emails_failed": self.emails_failed,
            "complaints_sent": self.sent,
            "skipped": self.skipped,
            "failed": self.failed,
            "invalid": len(self.invalid_rows),
            "categories": self.category_code_counts(),
            "digests": [
                {
                    "category": CATEGORY_CODES[digest.category],
                    "status": digest.status,
                    "count": digest.complaint_count,
                    "skipped": digest.skipped,
                    "recipients": list(digest.recipients),
                    "resend_id": digest.resend_id,
                    "subject": digest.subject,
                    "error": digest.error,
                }
                for digest in self.digests
            ],
            "log_files": [str(path) for path in self.log_files],
            "log_warnings": list(self.log_warnings),
            "finished_at": (
                self.finished_at.isoformat() if self.finished_at is not None else None
            ),
        }


def _local_now() -> datetime:
    return datetime.now().astimezone()


def _emit(emit: EventCallback | None, event: dict[str, object]) -> None:
    if emit is not None:
        emit(event)


def process_complaints(
    complaints: Sequence[Complaint],
    *,
    config: Config,
    mailer: Mailer,
    log_store: LogStore,
    invalid_rows: Sequence[InvalidRow] = (),
    headers: Sequence[str] = (),
    input_file: str = "",
    ai: ComplaintAI | None = None,
    emit: EventCallback | None = None,
    clock: Callable[[], datetime] | None = None,
    resend: bool = False,
) -> RunSummary:
    """Classify unseen complaints, send one digest per category and log it.

    Complaints already present in any log are skipped before calling the AI.
    Only new complaints are grouped by category and sent as one digest email
    per category. A boxed log table is appended only after Resend accepts the
    digest.

    With ``resend=True`` the cross-run duplicate check is bypassed so every
    unique complaint in the input file is emailed again as fresh category
    digests. Exact duplicates within the same file are still skipped.
    """

    now_fn = clock or _local_now
    ai_engine: ComplaintAI = ai or FallbackComplaintAI()
    display_file = input_file or "input.csv"
    total = len(complaints)

    header_list = [str(header) for header in headers]
    if not header_list:
        for complaint in complaints:
            if complaint.raw:
                header_list = list(complaint.raw.keys())
                break

    seen_categories, warnings = log_store.load_seen_fingerprints()
    if resend:
        # Ignore complaints from previous runs; only in-file duplicates are
        # tracked from this point on.
        seen_categories = {}
    summary = RunSummary(
        input_file=display_file,
        resend=resend,
        invalid_rows=list(invalid_rows),
        log_warnings=warnings,
    )
    logged_paths: set[str] = set()

    entries: list[ProcessedComplaint | None] = [None] * total
    pending: dict[str, list[tuple[int, str, DigestItem, str]]] = {
        category: [] for category in CATEGORIES
    }
    skipped_by_category: dict[str, int] = {category: 0 for category in CATEGORIES}

    _emit(
        emit,
        {"event": "start", "file": display_file, "total": total, "resend": resend},
    )

    to_classify: list[tuple[int, Complaint, str]] = []
    in_file_duplicates: list[tuple[int, Complaint, str]] = []
    scheduled_fingerprints: set[str] = set()

    for index, complaint in enumerate(complaints):
        fingerprint = compute_fingerprint(complaint)

        if fingerprint in seen_categories:
            category = seen_categories[fingerprint]
            if category not in CATEGORIES:
                category = fallback_result(complaint).category
            skipped_by_category[category] += 1
            entries[index] = ProcessedComplaint(
                complaint=complaint,
                fingerprint=fingerprint,
                category=category,
                recipients=config.recipients[category],
                status="skipped_duplicate",
                ai_source="skipped",
            )
            _emit(
                emit,
                {
                    "event": "skip",
                    "index": index + 1,
                    "total": total,
                    "name": complaint.name,
                    "category": CATEGORY_CODES[category],
                    "reason": "duplicate in this file" if resend else "already logged",
                },
            )
            continue

        if fingerprint in scheduled_fingerprints:
            # Repeated row inside this same file. Its category is filled in
            # after classification so it matches the first occurrence.
            in_file_duplicates.append((index, complaint, fingerprint))
            continue

        scheduled_fingerprints.add(fingerprint)
        to_classify.append((index, complaint, fingerprint))

    if to_classify:
        pending_complaints = [item[1] for item in to_classify]
        classify_many = getattr(ai_engine, "classify_many", None)
        if callable(classify_many):
            raw_results = list(classify_many(pending_complaints))
        else:
            raw_results = [ai_engine.classify(complaint) for complaint in pending_complaints]
        # Defensive padding in case a custom AI returns fewer results.
        results: list[AiResult] = []
        for position, complaint in enumerate(pending_complaints):
            if position < len(raw_results) and isinstance(raw_results[position], AiResult):
                results.append(raw_results[position])
            else:
                results.append(
                    fallback_result(
                        complaint,
                        error="AI did not return a result for this complaint.",
                    )
                )

        resolved_categories: dict[str, str] = {}
        for (index, complaint, fingerprint), result in zip(to_classify, results):
            if result.category not in CATEGORIES:
                result = fallback_result(
                    complaint,
                    error="AI returned an unsupported category.",
                )
            category = result.category
            seen_categories[fingerprint] = category
            resolved_categories[fingerprint] = category
            item = DigestItem(
                complaint=complaint,
                category=category,
                ai_summary=result.summary,
            )
            pending[category].append((index, fingerprint, item, result.source))

            _emit(
                emit,
                {
                    "event": "ai",
                    "index": index + 1,
                    "total": total,
                    "name": complaint.name,
                    "category": result.ai_category,
                    "result": result.public_json(),
                    "source": result.source,
                    "error": result.error,
                },
            )

        for index, complaint, fingerprint in in_file_duplicates:
            category = resolved_categories.get(fingerprint)
            if category not in CATEGORIES:
                category = fallback_result(complaint).category
            skipped_by_category[category] += 1
            entries[index] = ProcessedComplaint(
                complaint=complaint,
                fingerprint=fingerprint,
                category=category,
                recipients=config.recipients[category],
                status="skipped_duplicate",
                ai_source="skipped",
            )
            _emit(
                emit,
                {
                    "event": "skip",
                    "index": index + 1,
                    "total": total,
                    "name": complaint.name,
                    "category": CATEGORY_CODES[category],
                    "reason": "duplicate in this file",
                },
            )

    for category in CATEGORIES:
        group = pending[category]
        if not group:
            continue

        recipients = config.recipients[category]
        items = [item for _index, _fp, item, _source in group]
        fingerprints = [fingerprint for _index, fingerprint, _item, _source in group]
        sent_at = now_fn()
        if sent_at.tzinfo is None:
            sent_at = sent_at.astimezone()
        nonce = uuid.uuid4().hex if resend else ""
        message = build_digest_email(
            items,
            category,
            recipients,
            digest_idempotency_key(category, display_file, fingerprints, nonce=nonce),
            sent_at=sent_at,
        )
        code = CATEGORY_CODES[category]
        skipped_here = skipped_by_category[category]

        _emit(
            emit,
            {
                "event": "digest_sending",
                "category": code,
                "count": len(items),
                "recipients": list(recipients),
            },
        )

        try:
            resend_id = mailer.send(message)
        except EmailSendError as exc:
            error = str(exc)
            summary.digests.append(
                DigestResult(
                    category=category,
                    recipients=recipients,
                    status="failed",
                    complaint_count=len(items),
                    skipped=skipped_here,
                    subject=message.subject,
                    error=error,
                )
            )
            for index, fingerprint, item, source in group:
                entries[index] = ProcessedComplaint(
                    complaint=item.complaint,
                    fingerprint=fingerprint,
                    category=category,
                    recipients=recipients,
                    status="failed",
                    send_error=error,
                    ai_summary=item.ai_summary,
                    ai_source=source,
                )
            _emit(
                emit,
                {
                    "event": "digest_failed",
                    "category": code,
                    "count": len(items),
                    "recipients": list(recipients),
                    "subject": message.subject,
                    "error": error,
                },
            )
            continue

        # If this write fails the exception propagates. The email may already be
        # sent, so the caller sees an error instead of continuing silently.
        log_path = log_store.append_digest(
            log_date=sent_at.date(),
            input_file=display_file,
            category=category,
            recipients=recipients,
            skipped=skipped_here,
            sent_at=format_sent_at(sent_at),
            headers=header_list,
            rows=[item.complaint.raw for item in items],
        )
        if log_path is not None:
            logged_paths.add(str(log_path))

        summary.digests.append(
            DigestResult(
                category=category,
                recipients=recipients,
                status="sent",
                complaint_count=len(items),
                skipped=skipped_here,
                resend_id=resend_id,
                subject=message.subject,
            )
        )
        for index, fingerprint, item, source in group:
            entries[index] = ProcessedComplaint(
                complaint=item.complaint,
                fingerprint=fingerprint,
                category=category,
                recipients=recipients,
                status="sent",
                resend_id=resend_id,
                ai_summary=item.ai_summary,
                ai_source=source,
            )
        _emit(
            emit,
            {
                "event": "digest_sent",
                "category": code,
                "count": len(items),
                "skipped": skipped_here,
                "recipients": list(recipients),
                "resend_id": resend_id,
                "subject": message.subject,
            },
        )

    summary.processed = [entry for entry in entries if entry is not None]
    summary.log_files = [Path(path) for path in sorted(logged_paths)]
    finished_at = now_fn()
    if finished_at.tzinfo is None:
        finished_at = finished_at.astimezone()
    summary.finished_at = finished_at
    return summary
