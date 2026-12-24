"""Human-readable boxed table logs of successfully sent complaint digests.

Each successfully emailed category digest is appended to
``logs/YYYY-MM-DD-<input-file>.log`` as one box, so different complaint CSVs
processed on the same day get separate log files:

    ┌─ complaint1.csv ─────────────────────────────────────────────┐
    │ CATEGORY  : HOSTEL                                           │
    │ Recipient : hostel@college.edu                               │
    │ Sent      : 4                                                │
    │ Skipped   : 0                                                │
    │ Sent at   : 23 Dec 2026, 8:53 PM                              │
    ├──────────────┬──────────────────┬───────────────┬─────────────┤
    │ Complaint ID │ Timestamp        │ YOUR NAME     │ ...         │
    ...
    └──────────────┴──────────────────┴───────────────┴─────────────┘

Only these table columns are written: the stable Complaint ID plus the input
CSV's Timestamp, name, complaint, location and course columns. Duplicate
detection reconstructs a fingerprint from the parsed rows instead of storing a
separate fingerprint column.
"""

from __future__ import annotations

import re
import textwrap
import unicodedata
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Mapping, Sequence

from .classifier import (
    AI_CATEGORY_TO_INTERNAL,
    CATEGORIES,
    CATEGORY_CODES,
    normalize_category,
)
from .fingerprint import complaint_id_from_fingerprint, fingerprint_from_values
from .reader import canonical_field_for_header
from .timefmt import format_complaint_time

# Canonical fields shown in the log table, in this exact order.
LOG_FIELDS: tuple[str, ...] = ("submitted_at", "name", "body", "location", "course")

DEFAULT_LOG_HEADERS: dict[str, str] = {
    "submitted_at": "Timestamp",
    "name": "YOUR NAME",
    "body": "what is your complaint ?",
    "location": "where is your complaint?",
    "course": "course",
}

# Maximum display widths (characters) before a cell wraps onto another line.
_FIELD_MAX_WIDTHS: dict[str, int] = {
    "complaint_id": 14,
    "submitted_at": 22,
    "name": 22,
    "body": 34,
    "location": 24,
    "course": 16,
}
ID_COLUMN_LABEL = "Complaint ID"

_METADATA_KEYS = ("CATEGORY", "RECIPIENT", "SENT", "SKIPPED", "SENT AT")
_METADATA_WIDTH = 10  # longest key ("Recipient" = 9) plus one space before ':'


@dataclass(frozen=True)
class LogBox:
    """One parsed category box from a log file."""

    source: str
    input_file: str
    category: str
    category_code: str
    recipient: str
    sent: int
    skipped: int
    headers: tuple[str, ...]
    fields: tuple[str | None, ...]
    rows: tuple[dict[str, str], ...]
    row_ids: tuple[str, ...] = ()
    sent_at: str = ""

    def row_values(self) -> list[dict[str, str]]:
        """Rows keyed by canonical field names (missing fields are empty)."""

        result: list[dict[str, str]] = []
        for row in self.rows:
            values: dict[str, str] = {}
            for header, field in zip(self.headers, self.fields):
                if field:
                    values[field] = row.get(header, "")
            result.append(values)
        return result

    def row_fingerprints(self) -> list[str]:
        fingerprints: list[str] = []
        for values in self.row_values():
            fingerprints.append(
                fingerprint_from_values(
                    name=values.get("name", ""),
                    body=values.get("body", ""),
                    location=values.get("location", ""),
                    course=values.get("course", ""),
                )
            )
        return fingerprints

    def to_dict(self) -> dict[str, object]:
        return {
            "source": self.source,
            "input_file": self.input_file,
            "category": self.category,
            "category_code": self.category_code,
            "recipient": self.recipient,
            "sent": self.sent,
            "skipped": self.skipped,
            "sent_at": self.sent_at,
            "headers": list(self.headers),
            "fields": list(self.fields),
            "rows": [dict(row) for row in self.rows],
            "row_ids": list(self.row_ids),
        }


@dataclass(frozen=True)
class HistoryCategory:
    """One category's earlier digest details for a previously processed file."""

    category: str
    count: int
    recipients: tuple[str, ...]
    sent_at: str
    log_file: str

    def to_dict(self) -> dict[str, object]:
        return {
            "category": CATEGORY_CODES[self.category],
            "count": self.count,
            "recipients": list(self.recipients),
            "sent_at": self.sent_at,
            "log_file": self.log_file,
        }


@dataclass(frozen=True)
class InputHistory:
    """Everything known about earlier runs of one input file."""

    total_logged: int
    email_count: int
    last_sent_at: str
    categories: tuple[HistoryCategory, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "total_logged": self.total_logged,
            "email_count": self.email_count,
            "last_sent_at": self.last_sent_at,
            "categories": [entry.to_dict() for entry in self.categories],
        }


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


def _display_width(text: str) -> int:
    width = 0
    for char in text:
        if unicodedata.combining(char):
            continue
        width += 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1
    return width


def _pad(text: str, width: int) -> str:
    return text + " " * max(0, width - _display_width(text))


def _sanitize_cell(value: object) -> str:
    text = "" if value is None else str(value)
    text = text.replace("\r\n", " ").replace("\r", " ").replace("\n", " ").replace("\t", " ")
    text = "".join(ch if ch >= " " else " " for ch in text)
    # Keep the box borders unambiguous.
    return text.replace("│", "|")


def _wrap_cell(text: str, width: int) -> list[str]:
    cleaned = " ".join(text.split())
    if not cleaned:
        return [""]
    lines = textwrap.wrap(
        cleaned,
        width=max(1, width),
        break_long_words=False,
        break_on_hyphens=False,
        replace_whitespace=True,
        drop_whitespace=True,
    )
    return lines or [""]


def _select_log_columns(headers: Sequence[str]) -> list[tuple[str, str]]:
    """Return ``(header label, canonical field)`` for the supported log columns."""

    header_for_field: dict[str, str] = {}
    for header in headers:
        field = canonical_field_for_header(header)
        if field in LOG_FIELDS and field not in header_for_field:
            header_for_field[field] = header.strip()
    columns: list[tuple[str, str]] = []
    for field in LOG_FIELDS:
        header = header_for_field.get(field)
        if header is None and field == "body":
            # The reader guarantees a complaint column exists; this fallback is
            # only reached when a caller passes headers without it.
            header = DEFAULT_LOG_HEADERS[field]
        if header is not None:
            columns.append((header, field))
    if not columns:
        raise ValueError("No recognized log columns were found in the CSV headers.")
    return columns


def _row_cells(
    row: Mapping[str, str],
    columns: Sequence[tuple[str, str]],
) -> list[str]:
    cells: list[str] = []
    for header, field in columns:
        value = row.get(header, "")
        if field == "submitted_at":
            # Keep the log readable: 23 Dec 2026, 5:02 PM instead of the raw
            # CSV value with seconds and a GMT offset. Dedupe ignores this
            # column, so the normalized form is safe.
            value = format_complaint_time(value)
        cells.append(_sanitize_cell(value))
    return cells


def render_digest_box(
    *,
    input_file: str,
    category: str,
    recipients: Sequence[str],
    sent: int,
    skipped: int,
    sent_at: str,
    columns: Sequence[tuple[str, str]],
    rows: Sequence[Mapping[str, str]],
) -> str:
    """Render one category digest box as text (without trailing newline)."""

    code = CATEGORY_CODES[category]
    # Column list: "Complaint ID" first, then the selected CSV columns.
    all_columns: list[tuple[str, str, str]] = [
        (ID_COLUMN_LABEL, ID_COLUMN_LABEL, "complaint_id")
    ] + [(header, header, field) for header, field in columns]

    row_ids: list[str] = []
    rendered_rows: list[list[str]] = []
    for row in rows:
        field_values = {
            field: _sanitize_cell(row.get(header, "")) for header, field in columns
        }
        fingerprint = fingerprint_from_values(
            name=field_values.get("name", ""),
            body=field_values.get("body", ""),
            location=field_values.get("location", ""),
            course=field_values.get("course", ""),
        )
        row_ids.append(complaint_id_from_fingerprint(fingerprint))
        rendered_rows.append(_row_cells(row, columns))

    widths: list[int] = []
    for col_index, (label, _header, field) in enumerate(all_columns):
        max_width = _FIELD_MAX_WIDTHS.get(field, 24)
        candidate_values: list[str] = [label]
        if col_index == 0:
            candidate_values.extend(row_ids)
        else:
            candidate_values.extend(
                _sanitize_cell(row.get(columns[col_index - 1][0], "")) for row in rows
            )
        longest_word = 1
        widest = _display_width(label)
        for value in candidate_values:
            collapsed = " ".join(value.split())
            if not collapsed:
                continue
            widest = max(widest, _display_width(collapsed))
            for word in collapsed.split(" "):
                longest_word = max(longest_word, _display_width(word))
        desired = min(max_width, widest)
        widths.append(max(desired, longest_word, 1))
        # Never wider than needed for the label on one line when the label fits.
        if _display_width(label) <= max_width:
            widths[-1] = max(widths[-1], _display_width(label))

    def separator(left: str, middle: str, right: str) -> str:
        return left + middle.join("─" * (width + 2) for width in widths) + right

    total_width = sum(width + 3 for width in widths) + 1
    # Metadata lines use "│ " + content + " │", so leave room for those spaces.
    inner_width = total_width - 4

    caption = _sanitize_cell(input_file).strip() or "input"
    max_caption = max(0, total_width - 6)
    if _display_width(caption) > max_caption:
        caption = caption[:max_caption]
    fill = max(0, total_width - 5 - _display_width(caption))
    lines: list[str] = [f"┌─ {caption} " + "─" * fill + "┐"]

    metadata: list[tuple[str, str]] = [
        ("CATEGORY", code),
        ("Recipient", ", ".join(recipients)),
        ("Sent", str(sent)),
        ("Skipped", str(skipped)),
        ("Sent at", sent_at),
    ]
    value_width = max(1, inner_width - _METADATA_WIDTH - 2)
    for key, value in metadata:
        prefix = f"{key:<{_METADATA_WIDTH}}: "
        wrapped = _wrap_cell(_sanitize_cell(value), value_width)
        lines.append("│ " + _pad(prefix + wrapped[0], inner_width) + " │")
        for continuation in wrapped[1:]:
            lines.append("│ " + _pad(" " * _METADATA_WIDTH + "  " + continuation, inner_width) + " │")

    lines.append(separator("├", "┬", "┤"))

    header_wrapped = [
        _wrap_cell(label, width) for (label, _h, _f), width in zip(all_columns, widths)
    ]
    header_height = max(len(parts) for parts in header_wrapped)
    for line_index in range(header_height):
        cells: list[str] = []
        for parts, width in zip(header_wrapped, widths):
            text = parts[line_index] if line_index < len(parts) else ""
            cells.append(" " + _pad(text, width) + " ")
        lines.append("│" + "│".join(cells) + "│")

    lines.append(separator("├", "┼", "┤"))

    for complaint_id_value, cells in zip(row_ids, rendered_rows):
        wrapped_columns: list[list[str]] = [[complaint_id_value]]
        for text, width in zip(cells, widths[1:]):
            wrapped_columns.append(_wrap_cell(text, width))
        row_height = max(len(parts) for parts in wrapped_columns)
        for line_index in range(row_height):
            cells_line: list[str] = []
            for parts, width in zip(wrapped_columns, widths):
                text = parts[line_index] if line_index < len(parts) else ""
                cells_line.append(" " + _pad(text, width) + " ")
            lines.append("│" + "│".join(cells_line) + "│")

    lines.append(separator("└", "┴", "┘"))
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


def _split_border_line(line: str) -> list[str]:
    stripped = line.strip()
    if not stripped.startswith("│") or not stripped.endswith("│"):
        raise ValueError("table line is not enclosed by vertical borders")
    parts = stripped.split("│")
    # parts[0] and parts[-1] are the outer empty strings.
    return [part.strip() for part in parts[1:-1]]


def _parse_category(raw: str) -> str | None:
    text = " ".join(raw.split())
    if not text:
        return None
    upper = text.upper()
    if upper in AI_CATEGORY_TO_INTERNAL:
        return AI_CATEGORY_TO_INTERNAL[upper]
    internal = normalize_category(text)
    if internal:
        return internal
    for category, code in CATEGORY_CODES.items():
        if upper == code:
            return category
    return None


def _parse_box(box_lines: list[str], source: str) -> LogBox:
    if len(box_lines) < 6:
        raise ValueError("box is too short")
    top, bottom = box_lines[0], box_lines[-1]
    if not top.startswith(("┌", "╭")) or not bottom.startswith(("└", "╰")):
        raise ValueError("box borders are incomplete")

    inner_top = top[1:-1].strip()
    inner_top = inner_top.lstrip("─").strip()
    input_file = inner_top.rstrip("─").strip()

    content = box_lines[1:-1]
    for line in content:
        if not line.strip().startswith(("│", "├")):
            raise ValueError("unexpected content inside box")
    separators = [index for index, line in enumerate(content) if line.lstrip().startswith("├")]
    if len(separators) < 2:
        raise ValueError("missing table separator lines")

    metadata_lines = content[: separators[0]]
    header_lines = content[separators[0] + 1 : separators[1]]
    data_lines = [
        line
        for line in content[separators[1] + 1 :]
        if not line.lstrip().startswith("├")
    ]
    if not header_lines:
        raise ValueError("missing table header row")

    metadata: dict[str, str] = {}
    last_key: str | None = None
    for line in metadata_lines:
        cells = _split_border_line(line)
        if len(cells) != 1:
            raise ValueError("invalid metadata line")
        text = cells[0]
        if not text:
            continue
        key, colon, value = text.partition(":")
        upper_key = key.strip().upper()
        if colon and upper_key in _METADATA_KEYS:
            metadata[upper_key] = value.strip()
            last_key = upper_key
        elif last_key is not None:
            metadata[last_key] = (metadata[last_key] + " " + text.strip()).strip()

    missing = [key for key in ("CATEGORY", "RECIPIENT", "SENT", "SKIPPED") if key not in metadata]
    if missing:
        raise ValueError("missing metadata: " + ", ".join(missing))

    category = _parse_category(metadata["CATEGORY"])
    if category is None:
        raise ValueError(f"unrecognized category {metadata['CATEGORY']!r}")
    try:
        sent = int(metadata["SENT"])
        skipped = int(metadata["SKIPPED"])
    except ValueError as exc:
        raise ValueError("Sent/Skipped metadata is not a number") from exc
    if sent < 0 or skipped < 0:
        raise ValueError("Sent/Skipped metadata is negative")

    header_cells: list[list[str]] = []
    for line in header_lines:
        cells = _split_border_line(line)
        if not header_cells:
            header_cells = [[] for _ in cells]
        elif len(cells) != len(header_cells):
            raise ValueError("inconsistent header column count")
        for index, cell in enumerate(cells):
            if cell:
                header_cells[index].append(cell)

    headers_all = [" ".join(" ".join(parts).split()) for parts in header_cells]
    if not headers_all or len(headers_all) < 2:
        raise ValueError("table header is incomplete")
    first_header = headers_all[0].casefold()
    if first_header not in {"#", "complaint id", "complaint_id"}:
        raise ValueError("table header must start with '#' or 'Complaint ID'")
    legacy_numbered = headers_all[0] == "#"
    headers = tuple(headers_all[1:])
    fields = tuple(canonical_field_for_header(header) for header in headers)
    column_count = len(headers_all)

    logical_rows: list[list[list[str]]] = []
    current: list[list[str]] | None = None
    for line in data_lines:
        cells = _split_border_line(line)
        if len(cells) != column_count:
            raise ValueError("inconsistent table row column count")
        if cells[0]:
            if legacy_numbered:
                try:
                    int(cells[0])
                except ValueError as exc:
                    raise ValueError("table row number is not an integer") from exc
            current = [[] for _ in cells]
            logical_rows.append(current)
        elif current is None:
            if any(cells):
                raise ValueError("continuation line without a Complaint ID")
            continue
        for index, cell in enumerate(cells):
            if cell:
                current[index].append(cell)

    rows: list[dict[str, str]] = []
    row_ids: list[str] = []
    for raw_cells in logical_rows:
        values = [" ".join(" ".join(parts).split()) for parts in raw_cells]
        row_ids.append(values[0])
        rows.append(dict(zip(headers, values[1:])))

    if len(rows) != sent:
        raise ValueError(f"Sent says {sent} but the table has {len(rows)} rows")

    return LogBox(
        source=source,
        input_file=input_file,
        category=category,
        category_code=CATEGORY_CODES[category],
        recipient=metadata["RECIPIENT"],
        sent=sent,
        skipped=skipped,
        headers=headers,
        fields=fields,
        rows=tuple(rows),
        row_ids=tuple(row_ids),
        sent_at=metadata.get("SENT AT", ""),
    )


def parse_log_text(text: str, source: str = "") -> tuple[list[LogBox], list[str]]:
    """Parse all boxes in *text*, returning boxes and human-readable warnings."""

    boxes: list[LogBox] = []
    warnings: list[str] = []
    if text.startswith("\ufeff"):
        text = text[1:]
    lines = text.splitlines()
    index = 0
    while index < len(lines):
        line = lines[index].rstrip("\r")
        if not line.strip():
            index += 1
            continue
        if not line.startswith(("┌", "╭")):
            warnings.append(
                f"Ignored unrecognized content in {source or 'log'} at line {index + 1}."
            )
            index += 1
            continue

        start = index
        box_lines = [line]
        index += 1
        while index < len(lines) and not lines[index].startswith(("└", "╰")):
            box_lines.append(lines[index].rstrip("\r"))
            index += 1
        if index >= len(lines):
            warnings.append(
                f"Ignored unclosed log box in {source or 'log'} at line {start + 1}."
            )
            break
        box_lines.append(lines[index].rstrip("\r"))
        index += 1
        try:
            boxes.append(_parse_box(box_lines, source))
        except ValueError as exc:
            warnings.append(
                f"Ignored malformed log box in {source or 'log'} at line {start + 1}: {exc}"
            )

    return boxes, warnings


# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------


def _input_file_slug(input_file: str) -> str:
    """Return a filesystem-safe stem for *input_file* used in log filenames."""

    normalized = str(input_file or "").strip().replace("\\", "/")
    name = Path(normalized).name
    stem = Path(name).stem if name else ""
    slug = re.sub(r"[^\w.-]+", "-", stem, flags=re.UNICODE)
    slug = re.sub(r"-{2,}", "-", slug).strip("-._")
    return (slug or "input")[:80]


class LogStore:
    """Read existing box logs and append new digest boxes per input file.

    Log files are named ``YYYY-MM-DD-<input-file-stem>.log`` so different
    complaint CSVs processed on the same day are stored separately. Older
    ``YYYY-MM-DD.log`` files are still read for duplicate detection and history.
    """

    def __init__(self, log_dir: str | Path) -> None:
        self.log_dir = Path(log_dir)

    def path_for(self, log_date: date, input_file: str = "") -> Path:
        if not str(input_file or "").strip():
            return self.log_dir / f"{log_date.isoformat()}.log"
        return self.log_dir / f"{log_date.isoformat()}-{_input_file_slug(input_file)}.log"

    def _log_files(self) -> list[Path]:
        if not self.log_dir.exists() or not self.log_dir.is_dir():
            return []
        return sorted(
            path
            for path in self.log_dir.iterdir()
            if path.is_file() and path.suffix.lower() == ".log"
        )

    def load_boxes(self) -> tuple[list[LogBox], list[str]]:
        boxes: list[LogBox] = []
        warnings: list[str] = []
        if self.log_dir.exists() and not self.log_dir.is_dir():
            warnings.append(f"Log path is not a directory: {self.log_dir}")
            return boxes, warnings

        for path in self._log_files():
            try:
                text = path.read_text(encoding="utf-8-sig")
            except (OSError, UnicodeDecodeError) as exc:
                warnings.append(f"Could not read log {path.name}: {exc}")
                continue
            file_boxes, file_warnings = parse_log_text(text, path.name)
            boxes.extend(file_boxes)
            warnings.extend(file_warnings)
        return boxes, warnings

    def load_seen_fingerprints(self) -> tuple[dict[str, str], list[str]]:
        """Return ``{fingerprint: category}`` for every complaint already logged."""

        boxes, warnings = self.load_boxes()
        seen: dict[str, str] = {}
        for box in boxes:
            for fingerprint in box.row_fingerprints():
                seen.setdefault(fingerprint, box.category)
        return seen, warnings

    def input_files(self) -> list[str]:
        """Return distinct input filenames recorded in the logs, sorted."""

        boxes, _warnings = self.load_boxes()
        names: dict[str, str] = {}
        for box in boxes:
            display = box.input_file.strip()
            if display and display.casefold() not in names:
                names[display.casefold()] = display
        return sorted(names.values(), key=str.casefold)

    def has_input_file(self, input_file: str) -> bool:
        """Return True when any log box was created from *input_file*."""

        target = Path(input_file).name.casefold()
        if not target:
            return False
        return any(Path(name).name.casefold() == target for name in self.input_files())

    def input_history(self, input_file: str) -> InputHistory | None:
        """Summarize earlier digest boxes for *input_file*, newest per category."""

        target = Path(input_file).name.casefold()
        if not target:
            return None
        boxes, _warnings = self.load_boxes()
        matching = [
            box
            for box in boxes
            if Path(box.input_file).name.casefold() == target
        ]
        if not matching:
            return None

        grouped: dict[str, list[LogBox]] = {}
        for box in matching:
            grouped.setdefault(box.category, []).append(box)

        entries: list[HistoryCategory] = []
        for category in CATEGORIES:
            group = grouped.get(category)
            if not group:
                continue
            unique_ids = {
                row_id for box in group for row_id in box.row_ids if row_id
            }
            count = (
                len(unique_ids) if unique_ids else sum(box.sent for box in group)
            )
            recipients = tuple(
                dict.fromkeys(
                    address.strip()
                    for box in group
                    for address in box.recipient.split(",")
                    if address.strip()
                )
            )
            # Boxes are loaded in log-file order and appended in send order,
            # so the last box in the group is the most recent send.
            latest = group[-1]
            entries.append(
                HistoryCategory(
                    category=category,
                    count=count,
                    recipients=recipients,
                    sent_at=latest.sent_at,
                    log_file=latest.source,
                )
            )

        last_sent_at = next(
            (box.sent_at for box in reversed(matching) if box.sent_at), ""
        )
        return InputHistory(
            total_logged=sum(entry.count for entry in entries),
            email_count=len(entries),
            last_sent_at=last_sent_at,
            categories=tuple(entries),
        )

    def append_digest(
        self,
        *,
        log_date: date,
        input_file: str,
        category: str,
        recipients: Sequence[str],
        skipped: int,
        sent_at: str,
        headers: Sequence[str],
        rows: Sequence[Mapping[str, str]],
    ) -> Path | None:
        """Append one category digest box and return the log file path.

        Rows whose Complaint ID/fingerprint already exists in any log are
        dropped first. Resending an already logged file therefore sends the
        emails again without storing duplicate boxes. Returns ``None`` when no
        new rows remain and nothing was written.
        """

        columns = _select_log_columns(headers)
        existing_boxes, _warnings = self.load_boxes()
        logged_fingerprints = {
            fingerprint
            for box in existing_boxes
            for fingerprint in box.row_fingerprints()
        }
        fresh_rows: list[Mapping[str, str]] = []
        for row in rows:
            values = {field: row.get(header, "") for header, field in columns}
            fingerprint = fingerprint_from_values(
                name=values.get("name", ""),
                body=values.get("body", ""),
                location=values.get("location", ""),
                course=values.get("course", ""),
            )
            if fingerprint in logged_fingerprints:
                continue
            logged_fingerprints.add(fingerprint)
            fresh_rows.append(row)
        if not fresh_rows:
            return None

        box = render_digest_box(
            input_file=input_file,
            category=category,
            recipients=recipients,
            sent=len(fresh_rows),
            skipped=skipped,
            sent_at=sent_at,
            columns=columns,
            rows=fresh_rows,
        )

        self.log_dir.mkdir(parents=True, exist_ok=True)
        path = self.path_for(log_date, input_file)
        exists_nonempty = path.exists() and path.stat().st_size > 0
        with path.open("a", encoding="utf-8", newline="\n") as handle:
            if not exists_nonempty:
                # UTF-8 BOM lets Windows PowerShell's plain ``cat`` detect the
                # encoding instead of displaying ANSI mojibake.
                handle.write("\ufeff")
            else:
                handle.write("\n")
            handle.write(box + "\n")
        return path
