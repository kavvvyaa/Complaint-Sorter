from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any

import pytest

from complaint_sorter.ai import (
    AiError,
    FallbackComplaintAI,
    GeminiComplaintAI,
    fallback_result,
)


@dataclass
class _Response:
    text: str


@dataclass
class _FakeModels:
    responses: list[Any]
    calls: list[dict[str, Any]] = field(default_factory=list)

    def generate_content(self, *, model: str, contents: str, config: Any) -> _Response:
        self.calls.append({"model": model, "contents": contents, "config": config})
        next_response = self.responses.pop(0)
        if isinstance(next_response, Exception):
            raise next_response
        return _Response(text=next_response)


@dataclass
class _FakeClient:
    models: _FakeModels


def _client(*responses: Any) -> _FakeClient:
    return _FakeClient(models=_FakeModels(list(responses)))


def test_gemini_classify_returns_validated_category_and_summary(complaint_factory) -> None:
    client = _client('{"category": "HOSTEL", "summary": "Fan in room 204 is not working."}')
    ai = GeminiComplaintAI("fake-key", "gemini-test-model", client=client, max_retries=0)
    complaint = complaint_factory(
        name="Ritik Sharma",
        email="ritik@college.edu",
        location="Hostel A Block",
        body="Fan is not working in room 204",
    )

    result = ai.classify(complaint)

    assert result.category == "hostel"
    assert result.ai_category == "HOSTEL"
    assert result.summary == "Fan in room 204 is not working."
    assert result.source == "ai"
    assert result.error == ""
    assert result.public_json() == {
        "category": "HOSTEL",
        "summary": "Fan in room 204 is not working.",
    }

    assert len(client.models.calls) == 1
    call = client.models.calls[0]
    assert call["model"] == "gemini-test-model"
    # Only complaint text/subject/location go to the AI; never name/email.
    assert "Fan is not working in room 204" in call["contents"]
    assert "Hostel A Block" in call["contents"]
    assert "Ritik" not in call["contents"]
    assert "ritik@college.edu" not in call["contents"]
    assert call["config"].response_mime_type == "application/json"


@pytest.mark.parametrize(
    ("ai_category", "internal"),
    [
        ("HOSTEL", "hostel"),
        ("FEES", "account_section"),
        ("EXAMS", "exam_cell"),
        ("OTHER", "other"),
        (" fees ", "account_section"),
    ],
)
def test_gemini_parse_response_maps_ai_categories(ai_category: str, internal: str) -> None:
    result = GeminiComplaintAI.parse_response(
        json.dumps({"category": ai_category, "summary": "A short summary."})
    )
    assert result.category == internal
    assert result.summary == "A short summary."


def test_gemini_parse_response_accepts_fenced_json() -> None:
    result = GeminiComplaintAI.parse_response(
        '```json\n{"category": "EXAMS", "summary": "Marks are not uploaded."}\n```'
    )
    assert result.category == "exam_cell"
    assert result.ai_category == "EXAMS"


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ("not json", "valid JSON"),
        ("[]", "not an object"),
        ('{"category": "TRANSPORT", "summary": "Bus is late."}', "unsupported category"),
        ('{"category": "HOSTEL", "summary": "   "}', "empty summary"),
    ],
)
def test_gemini_parse_response_rejects_bad_output(raw: str, message: str) -> None:
    with pytest.raises(AiError, match=message):
        GeminiComplaintAI.parse_response(raw)


def test_gemini_retries_then_succeeds(complaint_factory) -> None:
    client = _client(
        RuntimeError("temporary outage"),
        '{"category": "FEES", "summary": "Scholarship amount has not been received."}',
    )
    sleeps: list[float] = []
    ai = GeminiComplaintAI(
        "fake-key",
        client=client,
        max_retries=1,
        retry_delay_seconds=0.5,
        sleep=sleeps.append,
    )

    result = ai.classify(complaint_factory(body="Scholarship pending", location="Account Section"))

    assert result.category == "account_section"
    assert result.source == "ai"
    assert len(client.models.calls) == 2
    assert sleeps == [0.5]


def test_gemini_falls_back_to_rules_after_failures(complaint_factory) -> None:
    client = _client("not json", "still not json")
    sleeps: list[float] = []
    ai = GeminiComplaintAI(
        "fake-key",
        client=client,
        max_retries=1,
        retry_delay_seconds=0.25,
        sleep=sleeps.append,
    )
    complaint = complaint_factory(
        name="Arjun Patel",
        body="Practical exam marks not uploaded",
        location="Exam Cell",
    )

    result = ai.classify(complaint)

    assert result.category == "exam_cell"
    assert result.ai_category == "EXAMS"
    assert result.source == "fallback"
    assert result.summary == "Practical exam marks not uploaded"
    assert "valid JSON" in result.error
    assert len(client.models.calls) == 2
    assert sleeps == [0.25]


def test_gemini_falls_back_on_transport_error(complaint_factory) -> None:
    client = _client(RuntimeError("network down"), RuntimeError("network down"))
    ai = GeminiComplaintAI("fake-key", client=client, max_retries=1, sleep=lambda _: None)

    result = ai.classify(complaint_factory(body="Fee receipt has wrong name", location="Account Section"))

    assert result.source == "fallback"
    assert result.category == "account_section"
    assert "Gemini request failed" in result.error


def test_gemini_classify_many_uses_one_batch_request(complaint_factory) -> None:
    first = complaint_factory(
        name="Ritik Sharma",
        email="ritik@college.edu",
        location="Hostel A Block",
        body="Fan is not working in room 204",
    )
    second = complaint_factory(
        name="Muskan Bansal",
        email="muskan@college.edu",
        location="Account Section",
        body="Scholarship amount not received yet",
    )
    client = _client(
        json.dumps(
            {
                "results": [
                    {
                        "index": 1,
                        "category": "HOSTEL",
                        "summary": "Fan in room 204 is not working.",
                    },
                    {
                        "index": 2,
                        "category": "FEES",
                        "summary": "Scholarship amount is still pending.",
                    },
                ]
            }
        )
    )
    ai = GeminiComplaintAI("fake-key", "gemini-test-model", client=client)

    results = ai.classify_many([first, second])

    assert [result.ai_category for result in results] == ["HOSTEL", "FEES"]
    assert [result.summary for result in results] == [
        "Fan in room 204 is not working.",
        "Scholarship amount is still pending.",
    ]
    assert all(result.source == "ai" for result in results)
    assert len(client.models.calls) == 1
    call = client.models.calls[0]
    assert "Fan is not working in room 204" in call["contents"]
    assert "Scholarship amount not received yet" in call["contents"]
    assert "Ritik" not in call["contents"]
    assert "Muskan" not in call["contents"]
    assert "ritik@college.edu" not in call["contents"]
    assert call["config"].response_json_schema["required"] == ["results"]


def test_gemini_classify_many_falls_back_only_for_missing_or_bad_items(
    complaint_factory,
) -> None:
    first = complaint_factory(body="Fan is not working in room 204", location="Hostel A Block")
    second = complaint_factory(body="Scholarship pending", location="Account Section")
    third = complaint_factory(body="Projector is broken", location="Room 105")
    client = _client(
        json.dumps(
            {
                "results": [
                    {
                        "index": 1,
                        "category": "HOSTEL",
                        "summary": "Fan in room 204 is not working.",
                    },
                    {
                        "index": 2,
                        "category": "TRANSPORT",
                        "summary": "Unsupported category should be ignored.",
                    },
                ]
            }
        )
    )
    ai = GeminiComplaintAI("fake-key", "gemini-test-model", client=client)

    results = ai.classify_many([first, second, third])

    assert results[0].source == "ai"
    assert results[0].ai_category == "HOSTEL"
    assert results[1].source == "fallback"
    assert results[2].source == "fallback"
    assert "did not return a result" in results[1].error
    assert "did not return a result" in results[2].error


def test_gemini_classify_many_times_out_and_falls_back_promptly(complaint_factory) -> None:
    class _SlowModels:
        def generate_content(self, *, model: str, contents: str, config: Any) -> _Response:
            time.sleep(0.6)
            return _Response('{"category": "HOSTEL", "summary": "Too late."}')

    class _SlowClient:
        models = _SlowModels()

    ai = GeminiComplaintAI(
        "fake-key",
        client=_SlowClient(),
        request_timeout_ms=50,
        batch_timeout_seconds=0.05,
    )
    complaints = [
        complaint_factory(body="Fan is not working in room 204", location="Hostel A Block"),
        complaint_factory(body="Fee receipt has wrong name", location="Account Section"),
    ]
    started = time.monotonic()

    results = ai.classify_many(complaints)

    elapsed = time.monotonic() - started
    assert elapsed < 0.4
    assert len(results) == 2
    assert all(result.source == "fallback" for result in results)
    assert all("timed out" in result.error for result in results)
    assert [result.ai_category for result in results] == ["HOSTEL", "FEES"]


def test_fallback_ai_and_short_summary(complaint_factory) -> None:
    ai = FallbackComplaintAI()
    long_body = "A" * 200
    result = ai.classify(complaint_factory(body=long_body, location="College Canteen"))
    assert result.category == "other"
    assert result.ai_category == "OTHER"
    assert result.source == "fallback"
    assert len(result.summary) <= 120
    assert result.summary.endswith("...")
    assert "GEMINI_API_KEY" in result.error

    empty = fallback_result(complaint_factory(body="   "))
    assert empty.source == "fallback"
    assert empty.summary == "No complaint details provided."
