"""Load and validate Resend, authority email and Gemini settings from ``.env``."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from email.utils import parseaddr
from pathlib import Path
from typing import Mapping

from dotenv import dotenv_values

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ENV_PATH = PROJECT_ROOT / ".env"

API_KEY_ENV = "RESEND_API_KEY"
FROM_EMAIL_ENV = "SENDER_MAIL"
GEMINI_API_KEY_ENV = "GEMINI_API_KEY"
GEMINI_MODEL_ENV = "GEMINI_MODEL"
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash"

CATEGORY_ENV_VARS: dict[str, str] = {
    "hostel": "HOSTEL_MAIL",
    "account_section": "ACCOUNT_SECTION_MAIL",
    "exam_cell": "EXAM_CELL_MAIL",
    "other": "OTHERS_MAIL",
}

_EMAIL_RE = re.compile(r"^[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+$")


class ConfigError(Exception):
    """Raised when required configuration is missing or invalid."""


@dataclass(frozen=True)
class Config:
    api_key: str
    from_email: str
    recipients: dict[str, tuple[str, ...]]
    gemini_api_key: str = ""
    gemini_model: str = DEFAULT_GEMINI_MODEL


def is_valid_email_address(value: str) -> bool:
    """Return True when *value* is a plain, syntactically valid email address."""

    return bool(_EMAIL_RE.fullmatch(value.strip()))


def _validated_from_email(value: str) -> str:
    raw = value.strip()
    if is_valid_email_address(raw):
        return raw

    # Also allow the friendly format "Complaint Desk <desk@example.com>".
    if "<" in raw and ">" in raw and "," not in raw:
        display_name, address = parseaddr(raw)
        if display_name and is_valid_email_address(address):
            return raw

    raise ConfigError(
        f"{FROM_EMAIL_ENV} must be a valid email address, for example "
        "'Complaints Desk <complaints@yourcollege.edu>'."
    )


def _parse_recipients(raw: str, env_name: str) -> tuple[str, ...]:
    addresses: list[str] = []
    seen: set[str] = set()
    for part in re.split(r"[,;]", raw):
        address = part.strip()
        if not address:
            continue
        if not is_valid_email_address(address):
            raise ConfigError(f"{env_name} contains an invalid email address.")
        key = address.casefold()
        if key not in seen:
            seen.add(key)
            addresses.append(address)
    if not addresses:
        raise ConfigError(f"{env_name} must contain at least one email address.")
    return tuple(addresses)


def load_config(
    env_path: str | os.PathLike[str] = DEFAULT_ENV_PATH,
    environ: Mapping[str, str] | None = None,
) -> Config:
    """Read configuration from ``.env`` and the process environment.

    Real environment variables take precedence over values in the ``.env`` file.
    Passing *environ* is mainly useful for tests; when omitted, ``os.environ``
    is used as the process environment.

    ``GEMINI_API_KEY`` is optional: when it is empty, complaint classification
    falls back to the built-in rule-based classifier. ``GEMINI_MODEL`` is also
    optional and defaults to :data:`DEFAULT_GEMINI_MODEL`.
    """

    path = Path(env_path)
    file_values: dict[str, str] = {}
    if path.is_file():
        try:
            raw_values = dotenv_values(path)
        except OSError as exc:
            raise ConfigError(f"Could not read {path.name}: {exc}") from exc
        file_values = {key: value for key, value in raw_values.items() if value is not None}

    process_values = os.environ if environ is None else environ
    values = {**file_values, **{key: str(value) for key, value in process_values.items()}}

    required = [API_KEY_ENV, FROM_EMAIL_ENV, *CATEGORY_ENV_VARS.values()]
    missing = [name for name in required if not values.get(name, "").strip()]
    if missing:
        raise ConfigError(
            "Missing required .env value(s): "
            + ", ".join(missing)
            + ". Copy .env.example to .env and fill in the values."
        )

    api_key = values[API_KEY_ENV].strip()
    from_email = _validated_from_email(values[FROM_EMAIL_ENV])
    recipients = {
        category: _parse_recipients(values[env_name], env_name)
        for category, env_name in CATEGORY_ENV_VARS.items()
    }
    gemini_api_key = values.get(GEMINI_API_KEY_ENV, "").strip()
    gemini_model = values.get(GEMINI_MODEL_ENV, "").strip() or DEFAULT_GEMINI_MODEL

    return Config(
        api_key=api_key,
        from_email=from_email,
        recipients=recipients,
        gemini_api_key=gemini_api_key,
        gemini_model=gemini_model,
    )
