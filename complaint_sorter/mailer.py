"""Compose category digest emails and deliver them through Resend."""

from __future__ import annotations

import html
import textwrap
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Protocol, Sequence

import resend
from resend.exceptions import RateLimitError, ResendError

from .classifier import CATEGORY_CODES
from .fingerprint import complaint_fingerprint, complaint_id_from_fingerprint
from .reader import Complaint
from .timefmt import format_complaint_time, format_sent_at

_TRANSIENT_CODES = {"429", "500", "502", "503", "504"}

_EMAIL_HEADINGS: dict[str, str] = {
    "hostel": "HOSTEL COMPLAINTS",
    "account_section": "ACCOUNT SECTION COMPLAINTS",
    "exam_cell": "EXAM CELL COMPLAINTS",
    "other": "OTHER COMPLAINTS",
}

_CARD_ACCENTS: dict[str, str] = {
    "hostel": "#1f3a5f",
    "account_section": "#0f5132",
    "exam_cell": "#5b2a86",
    "other": "#7a3e00",
}

# Text email box geometry: outer box is 64 characters wide, text content line
# spans 60 characters (two leading spaces), nested complaint card content spans
# 54 characters.
_BOX_BORDER = 62
_OUTER_TEXT_WIDTH = 58
_CARD_BORDER = 56
_CARD_TEXT_WIDTH = 54


class EmailSendError(Exception):
    """Raised when Resend does not accept an email."""


@dataclass(frozen=True)
class DigestItem:
    """One complaint included in a category digest email."""

    complaint: Complaint
    category: str
    ai_summary: str = ""


@dataclass(frozen=True)
class OutgoingEmail:
    to: tuple[str, ...]
    subject: str
    text: str
    idempotency_key: str
    reply_to: str | None = None
    html: str | None = None
    # Unique per email; sent as X-Entity-Ref-ID so Gmail does not group
    # repeated digests into one thread and trim them behind "..." controls.
    entity_ref_id: str | None = None


class Mailer(Protocol):
    def send(self, message: OutgoingEmail) -> str:
        """Send *message* and return the provider email id."""


def _html_escape(value: str) -> str:
    return html.escape(value, quote=True)


def _html_multiline(value: str) -> str:
    normalized = value.replace("\r\n", "\n").replace("\r", "\n")
    return _html_escape(normalized).replace("\n", "<br>\n")


def _display_name(name: str, number: int) -> str:
    return name.strip() or f"Complainant {number}"


def _pad(text: str, width: int) -> str:
    return text + " " * max(0, width - len(text))


def _wrap_text(value: str, width: int) -> list[str]:
    cleaned = " ".join(value.split())
    if not cleaned:
        return [""]
    return (
        textwrap.wrap(
            cleaned,
            width=max(1, width),
            break_long_words=True,
            break_on_hyphens=False,
            replace_whitespace=True,
            drop_whitespace=True,
        )
        or [""]
    )


def _multiline_wrapped(value: str, width: int) -> list[str]:
    normalized = value.replace("\r\n", "\n").replace("\r", "\n")
    lines: list[str] = []
    for raw_line in normalized.split("\n"):
        if not raw_line.strip():
            lines.append("")
        else:
            lines.extend(_wrap_text(raw_line, width))
    return lines or [""]


def _labeled_line(label: str, value: str, width: int) -> list[str]:
    prefix = f"{label}: "
    cleaned = " ".join(value.split())
    if not cleaned:
        return [prefix.rstrip()]
    return (
        textwrap.wrap(
            cleaned,
            width=max(1, width),
            initial_indent=prefix,
            subsequent_indent=" " * len(prefix),
            break_long_words=True,
            break_on_hyphens=False,
            replace_whitespace=True,
            drop_whitespace=True,
        )
        or [prefix.rstrip()]
    )


def _outer_line(content: str = "") -> str:
    text = f" {content}" if content else ""
    return "│ " + _pad(text, 60) + " │"


def _outer_border(left: str, fill: str, right: str) -> str:
    return left + fill * _BOX_BORDER + right


def _card_line(content: str = "") -> str:
    return "│  │ " + _pad(content, _CARD_TEXT_WIDTH) + " │  │"


def _card_top() -> str:
    return "│  ┌" + "─" * _CARD_BORDER + "┐  │"


def _card_bottom() -> str:
    return "│  └" + "─" * _CARD_BORDER + "┘  │"


def _complaint_id(complaint: Complaint) -> str:
    return complaint_id_from_fingerprint(complaint_fingerprint(complaint))


def _meta_line(label: str, value_html: str, *, margin: str = "0") -> str:
    """Render one compact ``Label: value`` metadata row for an HTML card."""

    return (
        f'<div style="font-size:13px;line-height:1.7;color:#1f2933;margin:{margin};">'
        f'<span style="color:#52606d;font-weight:600;">{_html_escape(label)}:</span> '
        f"{value_html}</div>"
    )


def _hidden_token(token: str) -> str:
    """Return a unique invisible token that stops Gmail trimming chunks.

    Gmail collapses repeated/similar HTML email regions behind a three-dot
    "Show trimmed content" control. A unique marker in each generated email
    (and card) keeps the content distinct from earlier sends. ``opacity:0`` is
    used instead of ``display:none`` because Gmail ignores hidden elements for
    this heuristic.
    """

    return (
        '<span style="opacity:0;color:transparent;font-size:0;line-height:0;'
        'font-family:Arial,sans-serif;" aria-hidden="true">'
        f"{_html_escape(token)}</span>"
    )


def _plain_card_lines(item: DigestItem, number: int) -> list[str]:
    complaint = item.complaint
    lines: list[str] = [f"Complaint {number}", ""]
    lines.extend(_wrap_text(_display_name(complaint.name, number), _CARD_TEXT_WIDTH))
    complaint_time = format_complaint_time(complaint.submitted_at)
    if complaint_time:
        lines.extend(_wrap_text(complaint_time, _CARD_TEXT_WIDTH))
    if complaint.course:
        lines.extend(_labeled_line("Course", complaint.course, _CARD_TEXT_WIDTH))
    lines.append("Complaint    :")
    lines.extend(_multiline_wrapped(complaint.body, _CARD_TEXT_WIDTH))
    # Only hostel complaints include Location in the email; the log table
    # still records location for every category.
    if item.category == "hostel" and complaint.location:
        lines.extend(_labeled_line("Location", complaint.location, _CARD_TEXT_WIDTH))
    lines.extend(
        _labeled_line("Complaint ID", _complaint_id(complaint), _CARD_TEXT_WIDTH)
    )
    return lines


def _plain_details(item: DigestItem, number: int) -> list[str]:
    """Compatibility helper returning the plain-text card content."""

    return _plain_card_lines(item, number)


def build_digest_email(
    items: Sequence[DigestItem],
    category: str,
    recipients: tuple[str, ...],
    idempotency_key: str,
    *,
    sent_at: datetime | None = None,
) -> OutgoingEmail:
    """Build one HTML + plain-text category digest email.

    The email uses the boxed digest layout with the category heading, the
    digest send date/time, and one card per complaint. Student email addresses
    and AI summaries are not included.
    """

    if not items:
        raise ValueError("A digest email needs at least one complaint.")
    if category not in CATEGORY_CODES:
        raise ValueError(f"Unknown category: {category}")

    code = CATEGORY_CODES[category]
    heading = _EMAIL_HEADINGS[category]
    accent = _CARD_ACCENTS[category]
    count = len(items)
    noun = "complaint" if count == 1 else "complaints"
    subject = f"[{code}] Complaint digest: {count} {noun}"
    has_have = "has" if count == 1 else "have"
    sent_time = format_sent_at(sent_at)
    subtitle = f"{count} new {noun} | {sent_time}"
    intro = (
        f"{count} {noun} {has_have} been received and routed to your office "
        "for review."
    )

    # ------------------------------------------------------------------ text
    text_lines: list[str] = [
        heading,
        subtitle,
        _outer_border("┌", "─", "┐"),
        _outer_line(),
    ]
    for line in _wrap_text(intro, _OUTER_TEXT_WIDTH):
        text_lines.append(_outer_line(line))
    text_lines.extend(
        [
            _outer_line(),
            _outer_line("COMPLAINT DETAILS"),
        ]
    )
    for number, item in enumerate(items, start=1):
        card_lines = _plain_card_lines(item, number)
        text_lines.append(_card_top())
        for line in card_lines:
            text_lines.append(_card_line(line))
        text_lines.append(_card_bottom())
    text_lines.append(_outer_line())
    for line in _wrap_text(
        "Please review these complaints and take the necessary action at the earliest.",
        _OUTER_TEXT_WIDTH,
    ):
        text_lines.append(_outer_line(line))
    text_lines.extend(
        [
            _outer_line(),
            _outer_line("Regards,"),
            _outer_line("Complaint Cell"),
            _outer_border("├", "─", "┤"),
            _outer_line("This email was generated by the Complaint Sorting System."),
            _outer_border("└", "─", "┘"),
        ]
    )
    text_body = "\n".join(text_lines)

    # ------------------------------------------------------------------ html
    email_token = uuid.uuid4().hex
    detail_cards: list[str] = []
    for number, item in enumerate(items, start=1):
        complaint = item.complaint
        name = _display_name(complaint.name, number)
        complaint_time = format_complaint_time(complaint.submitted_at)
        course_html = (
            _meta_line("Course", _html_escape(complaint.course), margin="0 0 12px 0")
            if complaint.course
            else ""
        )
        footer_rows: list[str] = []
        # Only hostel complaints include Location in the email.
        if item.category == "hostel" and complaint.location:
            footer_rows.append(
                _meta_line("Location", _html_escape(complaint.location))
            )
        complaint_id_value = _complaint_id(complaint)
        id_chip = (
            '<span style="font-family:Consolas,Menlo,monospace;font-size:12px;'
            "background-color:#f1f5f9;border:1px solid #e2e8f0;border-radius:4px;"
            'padding:2px 6px;color:#334155;">'
            f"{_html_escape(complaint_id_value)}</span>"
        )
        footer_rows.append(_meta_line("Complaint ID", id_chip))
        footer_html = (
            '<div style="border-top:1px solid #eef2f6;margin:14px 0 0 0;'
            'padding:10px 0 0 0;">'
            f'{"".join(footer_rows)}</div>'
        )
        timestamp_html = (
            '<div style="font-size:13px;color:#8a97a6;margin:0 0 12px 0;">'
            f"{_html_escape(complaint_time)}</div>"
            if complaint_time
            else ""
        )
        name_margin = "0 0 4px 0" if complaint_time else "0 0 12px 0"

        body_html = _html_multiline(complaint.body)
        detail_cards.append(
            "<tr>"
            '<td style="padding:0 0 18px 0;">'
            f'<div style="border:1px solid #e2e8f0;border-left:4px solid {accent};'
            'border-radius:8px;background-color:#ffffff;padding:18px 20px;">'
            f"{_hidden_token(email_token + '-card-' + str(number))}"
            '<div style="font-size:11px;font-weight:700;letter-spacing:1px;'
            'text-transform:uppercase;color:#66788a;margin:0 0 6px 0;">'
            f"Complaint {number}"
            "</div>"
            '<div style="font-size:20px;font-weight:700;line-height:1.3;'
            f'color:#1f3a5f;margin:{name_margin};">'
            f"{_html_escape(name)}"
            "</div>"
            f"{timestamp_html}"
            f"{course_html}"
            '<div style="font-size:11px;font-weight:700;letter-spacing:1px;'
            'text-transform:uppercase;color:#52606d;margin:0 0 6px 0;">Complaint</div>'
            '<div style="font-size:14px;line-height:1.65;color:#1f2933;margin:0;'
            'background-color:#f8fafc;border:1px solid #edf1f5;border-radius:6px;'
            'padding:10px 12px;">'
            f"{body_html}"
            "</div>"
            f"{footer_html}"
            "</div>"
            "</td>"
            "</tr>"
        )

    html_body = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{_html_escape(heading)}</title>
</head>
<body style="margin:0;padding:0;background-color:#f3f5f8;font-family:Segoe UI,Arial,Helvetica,sans-serif;color:#1f2933;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="background-color:#f3f5f8;padding:24px 12px;">
    <tr>
      <td align="center">
        <table role="presentation" width="680" cellspacing="0" cellpadding="0" border="0" style="width:100%;max-width:680px;background-color:#ffffff;border:1px solid #dfe5ec;border-radius:8px;overflow:hidden;">
          <tr>
            <td style="background-color:{accent};color:#ffffff;padding:24px 28px;">
              <div style="font-size:24px;line-height:1.3;font-weight:700;margin:0 0 6px 0;">{_html_escape(heading)}</div>
              <div style="font-size:14px;color:#e6eef7;">{_html_escape(subtitle)}</div>
              {_hidden_token(email_token + '-top')}
            </td>
          </tr>
          <tr>
            <td style="padding:28px;">
              <p style="margin:0 0 22px 0;font-size:15px;line-height:1.6;">{_html_escape(intro)}</p>

              <div style="font-size:12px;font-weight:700;letter-spacing:1.1px;text-transform:uppercase;color:#52606d;margin:0 0 10px 0;">Complaint Details</div>
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="border-collapse:collapse;">{''.join(detail_cards)}</table>

              <p style="margin:0 0 20px 0;font-size:15px;line-height:1.6;">Please review these complaints and take the necessary action at the earliest.</p>

              <p style="margin:0;font-size:15px;line-height:1.6;">Regards,<br><strong>Complaint Cell</strong></p>
            </td>
          </tr>
          <tr>
            <td style="background-color:#f7f9fc;border-top:1px solid #e5eaf0;padding:14px 28px;font-size:12px;line-height:1.5;color:#9aa5b1;">
              This email was generated by the Complaint Sorting System.
              {_hidden_token(email_token + '-bottom')}
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""

    return OutgoingEmail(
        to=tuple(recipients),
        subject=subject,
        text=text_body,
        html=html_body,
        idempotency_key=idempotency_key,
        reply_to=None,
        entity_ref_id=email_token,
    )


class ResendMailer:
    """Small Resend client with throttling, retries and idempotency keys."""

    def __init__(
        self,
        api_key: str,
        from_email: str,
        *,
        max_retries: int = 3,
        min_interval_seconds: float = 0.12,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        if not api_key.strip():
            raise ValueError("api_key must not be empty")
        if not from_email.strip():
            raise ValueError("from_email must not be empty")
        self._api_key = api_key
        self._from_email = from_email
        self._max_retries = max(0, max_retries)
        self._min_interval = max(0.0, min_interval_seconds)
        self._sleep = sleep
        self._monotonic = monotonic
        self._last_request_at: float | None = None

    def _wait_for_rate_limit(self) -> None:
        if self._last_request_at is None or self._min_interval == 0:
            return
        remaining = self._min_interval - (self._monotonic() - self._last_request_at)
        if remaining > 0:
            self._sleep(remaining)

    def _retry_delay(self, error: ResendError, attempt: int) -> float:
        headers = getattr(error, "headers", None) or {}
        for key, value in headers.items():
            if str(key).lower() == "retry-after":
                try:
                    return max(0.0, min(60.0, float(value)))
                except (TypeError, ValueError):
                    break
        return min(30.0, 1.0 * (2**attempt))

    @staticmethod
    def _describe(error: ResendError) -> str:
        details = f"Resend error {error.code}"
        if error.error_type:
            details += f" ({error.error_type})"
        if error.message:
            details += f": {error.message}"
        return details

    def send(self, message: OutgoingEmail) -> str:
        resend.api_key = self._api_key

        params: resend.Emails.SendParams = {
            "from": self._from_email,
            "to": list(message.to),
            "subject": message.subject,
            "text": message.text,
        }
        if message.html:
            params["html"] = message.html
        if message.reply_to:
            params["reply_to"] = message.reply_to
        if message.entity_ref_id:
            params["headers"] = {"X-Entity-Ref-ID": message.entity_ref_id}
        options: resend.Emails.SendOptions = {
            "idempotency_key": message.idempotency_key,
        }

        for attempt in range(self._max_retries + 1):
            self._wait_for_rate_limit()
            self._last_request_at = self._monotonic()
            try:
                response = resend.Emails.send(params, options)
            except RateLimitError as exc:
                if attempt >= self._max_retries:
                    raise EmailSendError(self._describe(exc)) from exc
                self._sleep(self._retry_delay(exc, attempt))
                continue
            except ResendError as exc:
                is_transient = str(exc.code) in _TRANSIENT_CODES
                if is_transient and attempt < self._max_retries:
                    self._sleep(self._retry_delay(exc, attempt))
                    continue
                raise EmailSendError(self._describe(exc)) from exc
            except ValueError as exc:
                raise EmailSendError(f"Resend rejected the email request: {exc}") from exc

            if isinstance(response, dict):
                email_id = response.get("id", "")
            else:
                email_id = getattr(response, "id", "")
            return str(email_id or "")

        # The loop always returns or raises; this keeps type checkers satisfied.
        raise EmailSendError("Resend did not accept the email after retries.")
