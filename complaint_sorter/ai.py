"""Gemini-powered complaint classification and summarisation with rule fallback."""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Protocol, Sequence

from .classifier import (
    AI_CATEGORIES,
    AI_CATEGORY_TO_INTERNAL,
    CATEGORY_CODES,
    classify_complaint,
)
from .config import DEFAULT_GEMINI_MODEL
from .reader import Complaint

_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "category": {
            "type": "string",
            "enum": list(AI_CATEGORIES),
            "description": "The complaint category code.",
        },
        "summary": {
            "type": "string",
            "description": "A short factual summary of the complaint in 10-25 words.",
        },
    },
    "required": ["category", "summary"],
}

_BATCH_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "results": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "index": {
                        "type": "integer",
                        "description": "The 1-based complaint number from the prompt.",
                    },
                    "category": {
                        "type": "string",
                        "enum": list(AI_CATEGORIES),
                        "description": "The complaint category code.",
                    },
                    "summary": {
                        "type": "string",
                        "description": "A short factual summary of the complaint in 10-25 words.",
                    },
                },
                "required": ["index", "category", "summary"],
            },
        },
    },
    "required": ["results"],
}

_SYSTEM_INSTRUCTION = """\
You sort student complaints for a college and write short summaries for the \
college authorities.

Classify each complaint into exactly one category:
- HOSTEL: hostel building, rooms, warden, mess, laundry, water, electricity or \
Wi-Fi inside hostels.
- FEES: fees, accounts section, scholarships, refunds, receipts, fines, \
payments or bank/account details.
- EXAMS: exams, exam cell, marks, results, transcripts, admit cards, \
practicals, exam forms or exam centers.
- OTHER: anything else, such as classrooms, canteen, benches, projector, \
furniture, transport or general campus issues.

Write a brief, factual summary of 10-25 words that helps the authority \
understand the issue. Do not include personal names or email addresses.
Return only JSON matching the provided schema."""


class AiError(Exception):
    """Raised when the AI response cannot be used."""


@dataclass(frozen=True)
class AiResult:
    """Result of classifying and summarizing one complaint."""

    category: str  # internal category: hostel/account_section/exam_cell/other
    ai_category: str  # HOSTEL/FEES/EXAMS/OTHER
    summary: str
    source: str = "ai"  # "ai" or "fallback"
    error: str = ""

    def public_json(self) -> dict[str, str]:
        """The JSON shape requested from the AI: category + short summary."""

        return {"category": self.ai_category, "summary": self.summary}


class ComplaintAI(Protocol):
    def classify(self, complaint: Complaint) -> AiResult:
        """Classify and summarize *complaint*."""


def _short_summary(text: str, max_length: int = 120) -> str:
    collapsed = " ".join((text or "").split())
    if not collapsed:
        return "No complaint details provided."
    if len(collapsed) <= max_length:
        return collapsed
    return collapsed[: max_length - 3].rstrip() + "..."


def fallback_result(complaint: Complaint, error: str = "") -> AiResult:
    """Rule-based classification used when AI is unavailable or invalid."""

    internal = classify_complaint(
        category_text=complaint.category_text,
        location=complaint.location,
        subject=complaint.subject,
        body=complaint.body,
    )
    summary = _short_summary(complaint.subject or complaint.body)
    return AiResult(
        category=internal,
        ai_category=CATEGORY_CODES[internal],
        summary=summary,
        source="fallback",
        error=error,
    )


class FallbackComplaintAI:
    """Offline AI-compatible classifier that uses the rule-based logic."""

    def classify(self, complaint: Complaint) -> AiResult:
        return fallback_result(complaint, error="GEMINI_API_KEY is not configured.")

    def classify_many(self, complaints: Sequence[Complaint]) -> list[AiResult]:
        return [self.classify(complaint) for complaint in complaints]


class GeminiComplaintAI:
    """Call Gemini with a strict JSON schema and validate the response."""

    def __init__(
        self,
        api_key: str,
        model: str = DEFAULT_GEMINI_MODEL,
        *,
        client: Any | None = None,
        max_retries: int = 1,
        retry_delay_seconds: float = 0.25,
        request_timeout_ms: int = 2500,
        batch_timeout_seconds: float = 2.5,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if client is None and not api_key.strip():
            raise ValueError("api_key must not be empty")
        self._api_key = api_key
        self._model = model.strip() or DEFAULT_GEMINI_MODEL
        self._client = client
        self._client_lock = threading.Lock()
        self._max_retries = max(0, max_retries)
        self._retry_delay_seconds = max(0.0, retry_delay_seconds)
        self._request_timeout_ms = max(1, int(request_timeout_ms))
        self._batch_timeout_seconds = max(0.0, float(batch_timeout_seconds))
        self._sleep = sleep

    def _get_client(self) -> Any:
        if self._client is None:
            with self._client_lock:
                if self._client is None:
                    from google import genai
                    from google.genai import types

                    self._client = genai.Client(
                        api_key=self._api_key,
                        http_options=types.HttpOptions(timeout=self._request_timeout_ms),
                    )
        return self._client

    @staticmethod
    def build_prompt(complaint: Complaint) -> str:
        """Only complaint text, subject and location are sent to the AI."""

        parts: list[str] = []
        if complaint.location:
            parts.append(f"Location: {complaint.location}")
        if complaint.subject:
            parts.append(f"Subject: {complaint.subject}")
        parts.append(f"Complaint: {complaint.body}")
        return "\n".join(parts)

    @classmethod
    def build_batch_prompt(cls, complaints: Sequence[Complaint]) -> str:
        sections: list[str] = []
        for number, complaint in enumerate(complaints, start=1):
            sections.append(f"Complaint {number}:\n{cls.build_prompt(complaint)}")
        return "\n\n".join(sections)

    def _call_model(
        self,
        prompt: str,
        response_schema: dict[str, Any] | None = None,
    ) -> str:
        from google.genai import types

        response = self._get_client().models.generate_content(
            model=self._model,
            contents=prompt,
            config=types.GenerateContentConfig(
                system_instruction=_SYSTEM_INSTRUCTION,
                response_mime_type="application/json",
                response_json_schema=response_schema or _RESPONSE_SCHEMA,
                temperature=0.0,
            ),
        )
        return str(getattr(response, "text", "") or "")

    @staticmethod
    def _strip_json_fences(raw_text: str) -> str:
        text = raw_text.strip()
        if text.startswith("```"):
            lines = text.splitlines()
            if lines and lines[0].strip().startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            text = "\n".join(lines).strip()
        return text

    @staticmethod
    def _result_from_payload(data: Any) -> AiResult:
        if not isinstance(data, dict):
            raise AiError("Gemini returned JSON that is not an object.")

        category = str(data.get("category", "")).strip().upper()
        if category not in AI_CATEGORY_TO_INTERNAL:
            raise AiError(
                "Gemini returned an unsupported category. Expected one of: "
                + ", ".join(AI_CATEGORIES)
                + "."
            )

        summary = " ".join(str(data.get("summary", "")).split())
        if not summary:
            raise AiError("Gemini returned an empty summary.")
        if len(summary) > 300:
            summary = summary[:297].rstrip() + "..."

        return AiResult(
            category=AI_CATEGORY_TO_INTERNAL[category],
            ai_category=category,
            summary=summary,
            source="ai",
        )

    @classmethod
    def parse_response(cls, raw_text: str) -> AiResult:
        text = cls._strip_json_fences(raw_text)
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise AiError("Gemini did not return valid JSON.") from exc
        return cls._result_from_payload(data)

    @classmethod
    def parse_batch_response(
        cls,
        raw_text: str,
        complaints: Sequence[Complaint],
    ) -> dict[int, AiResult]:
        """Map each valid batch result to its 0-based complaint index."""

        text = cls._strip_json_fences(raw_text)
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise AiError("Gemini did not return valid JSON.") from exc
        if not isinstance(data, dict) or not isinstance(data.get("results"), list):
            raise AiError("Gemini returned JSON without a results list.")

        parsed: dict[int, AiResult] = {}
        for entry in data["results"]:
            if not isinstance(entry, dict):
                continue
            try:
                index = int(entry.get("index", 0))
            except (TypeError, ValueError):
                continue
            position = index - 1
            if position < 0 or position >= len(complaints) or position in parsed:
                continue
            try:
                parsed[position] = cls._result_from_payload(entry)
            except AiError:
                continue
        return parsed

    def classify(self, complaint: Complaint) -> AiResult:
        prompt = self.build_prompt(complaint)
        last_error = ""
        for attempt in range(self._max_retries + 1):
            try:
                raw_text = self._call_model(prompt)
                return self.parse_response(raw_text)
            except AiError as exc:
                last_error = str(exc)
            except Exception as exc:  # SDK/network/API errors
                last_error = f"Gemini request failed: {type(exc).__name__}: {exc}"
            if attempt < self._max_retries:
                self._sleep(self._retry_delay_seconds * (attempt + 1))

        return fallback_result(complaint, error=last_error or "Gemini classification failed.")

    def classify_many(self, complaints: Sequence[Complaint]) -> list[AiResult]:
        """Classify all complaints in one fast Gemini request.

        One batch call keeps ordinary files well under five seconds instead of
        waiting for a separate request per complaint. A hard wall-clock cap
        (``batch_timeout_seconds``, 2.5 seconds by default) makes any slow or
        failed request fall back to the rule-based classifier, so processing
        cannot stall on the network. Results keep the input order.
        """

        items = list(complaints)
        if not items:
            return []

        prompt = self.build_batch_prompt(items)
        outcome: dict[str, Any] = {}

        def call_model() -> None:
            try:
                outcome["raw"] = self._call_model(prompt, _BATCH_RESPONSE_SCHEMA)
            except Exception as exc:  # SDK/network/API errors
                outcome["error"] = f"{type(exc).__name__}: {exc}"

        worker = threading.Thread(
            target=call_model,
            name="gemini-batch-classify",
            daemon=True,
        )
        worker.start()
        worker.join(self._batch_timeout_seconds)

        if worker.is_alive():
            error = "Gemini timed out; used rule-based fallback."
            return [fallback_result(complaint, error=error) for complaint in items]

        if "error" in outcome:
            error = f"Gemini request failed: {outcome['error']}"
            return [fallback_result(complaint, error=error) for complaint in items]

        try:
            parsed = self.parse_batch_response(str(outcome.get("raw", "")), items)
        except AiError as exc:
            return [fallback_result(complaint, error=str(exc)) for complaint in items]

        results: list[AiResult] = []
        for position, complaint in enumerate(items):
            result = parsed.get(position)
            if result is None:
                result = fallback_result(
                    complaint,
                    error="Gemini did not return a result for this complaint.",
                )
            results.append(result)
        return results
