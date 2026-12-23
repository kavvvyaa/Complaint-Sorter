from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import pytest

from complaint_sorter.ai import AiResult, fallback_result
from complaint_sorter.config import Config
from complaint_sorter.mailer import EmailSendError, OutgoingEmail
from complaint_sorter.reader import Complaint


@dataclass
class FakeMailer:
    fail_on_calls: set[int] | None = None
    sent: list[OutgoingEmail] | None = None
    calls: int = 0

    def __post_init__(self) -> None:
        if self.sent is None:
            self.sent = []
        if self.fail_on_calls is None:
            self.fail_on_calls = set()

    def send(self, message: OutgoingEmail) -> str:
        self.calls += 1
        if self.calls in self.fail_on_calls:
            raise EmailSendError(f"simulated failure on call {self.calls}")
        assert self.sent is not None
        self.sent.append(message)
        return f"email-{self.calls}"


@dataclass
class FakeAI:
    """Deterministic AI stand-in for tests (no network calls)."""

    overrides: dict[str, AiResult] = field(default_factory=dict)
    calls: list[Complaint] = field(default_factory=list)

    def classify(self, complaint: Complaint) -> AiResult:
        self.calls.append(complaint)
        if complaint.name in self.overrides:
            return self.overrides[complaint.name]
        base = fallback_result(complaint)
        return AiResult(
            category=base.category,
            ai_category=base.ai_category,
            summary=f"Summary: {base.summary}",
            source="ai",
        )


@pytest.fixture
def config() -> Config:
    return Config(
        api_key="re_test_key",
        from_email="Complaints Desk <complaints@college.edu>",
        recipients={
            "hostel": ("hostel@college.edu",),
            "account_section": ("accounts@college.edu", "finance@college.edu"),
            "exam_cell": ("examcell@college.edu",),
            "other": ("office@college.edu",),
        },
    )


@pytest.fixture
def fake_mailer() -> FakeMailer:
    return FakeMailer()


@pytest.fixture
def fake_ai() -> FakeAI:
    return FakeAI()


@pytest.fixture
def fixed_time() -> datetime:
    return datetime(2026, 12, 23, 10, 30, 0, tzinfo=timezone(timedelta(hours=5, minutes=30)))


def make_complaint(**overrides: object) -> Complaint:
    values: dict[str, object] = {
        "row_number": 2,
        "complaint_id": "",
        "name": "Ritik Sharma",
        "email": "",
        "subject": "",
        "body": "Fan is not working in room 204",
        "location": "Hostel A Block",
        "category_text": "",
        "submitted_at": "2026/12/23 5:02:14 pm GMT+5:30",
        "course": "BCA",
        "raw": {},
    }
    values.update(overrides)
    return Complaint(**values)  # type: ignore[arg-type]


@pytest.fixture
def complaint_factory():
    return make_complaint


@pytest.fixture
def mailer_factory():
    return FakeMailer


@pytest.fixture
def ai_factory():
    return FakeAI
