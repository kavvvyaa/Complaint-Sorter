from __future__ import annotations

from pathlib import Path

import pytest

from complaint_sorter.config import DEFAULT_GEMINI_MODEL, ConfigError, load_config

BASE_ENV = {
    "RESEND_API_KEY": "re_test_key",
    "SENDER_MAIL": "Complaints Desk <complaints@college.edu>",
    "HOSTEL_MAIL": "hostel@college.edu",
    "ACCOUNT_SECTION_MAIL": "accounts@college.edu",
    "EXAM_CELL_MAIL": "examcell@college.edu",
    "OTHERS_MAIL": "office@college.edu",
}


def test_loads_values_from_env_file_and_supports_multiple_recipients(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                "RESEND_API_KEY=re_file_key",
                'SENDER_MAIL="Complaints Desk <complaints@college.edu>"',
                'HOSTEL_MAIL="hostel@college.edu, warden@college.edu"',
                "ACCOUNT_SECTION_MAIL=accounts@college.edu;finance@college.edu",
                "EXAM_CELL_MAIL=examcell@college.edu",
                "OTHERS_MAIL=office@college.edu",
            ]
        ),
        encoding="utf-8",
    )

    config = load_config(env_file, environ={})

    assert config.api_key == "re_file_key"
    assert config.from_email == "Complaints Desk <complaints@college.edu>"
    assert config.recipients["hostel"] == ("hostel@college.edu", "warden@college.edu")
    assert config.recipients["account_section"] == (
        "accounts@college.edu",
        "finance@college.edu",
    )
    assert config.recipients["other"] == ("office@college.edu",)


def test_process_environment_overrides_env_file(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("RESEND_API_KEY=re_file_key\n", encoding="utf-8")
    environ = {**BASE_ENV, "RESEND_API_KEY": "re_process_key"}

    config = load_config(env_file, environ=environ)

    assert config.api_key == "re_process_key"


def test_missing_values_are_all_listed_and_no_values_are_echoed() -> None:
    with pytest.raises(ConfigError) as error:
        load_config("does-not-exist.env", environ={"RESEND_API_KEY": "re_secret_key"})

    message = str(error.value)
    assert "SENDER_MAIL" in message
    assert "HOSTEL_MAIL" in message
    assert "ACCOUNT_SECTION_MAIL" in message
    assert "EXAM_CELL_MAIL" in message
    assert "OTHERS_MAIL" in message
    assert "re_secret_key" not in message
    assert ".env.example" in message


@pytest.mark.parametrize(
    "from_value",
    ["not-an-email", "Name <not-an-email>", "a@college.edu, b@college.edu", "<a@college.edu>"],
)
def test_invalid_from_address_is_rejected(from_value: str) -> None:
    environ = {**BASE_ENV, "SENDER_MAIL": from_value}
    with pytest.raises(ConfigError, match="SENDER_MAIL"):
        load_config("missing.env", environ=environ)


@pytest.mark.parametrize("recipients", ["not-an-email", "good@college.edu, bad", ", ;"])
def test_invalid_recipient_is_rejected_without_echoing_address(recipients: str) -> None:
    environ = {**BASE_ENV, "HOSTEL_MAIL": recipients}
    with pytest.raises(ConfigError) as error:
        load_config("missing.env", environ=environ)

    assert "HOSTEL_MAIL" in str(error.value)
    assert "good@college.edu" not in str(error.value)


def test_recipient_list_deduplicates_addresses_case_insensitively() -> None:
    environ = {
        **BASE_ENV,
        "OTHERS_MAIL": "Office@college.edu, office@college.edu",
    }
    config = load_config("missing.env", environ=environ)
    assert config.recipients["other"] == ("Office@college.edu",)


def test_plain_from_address_is_accepted() -> None:
    environ = {**BASE_ENV, "SENDER_MAIL": "complaints@college.edu"}
    config = load_config("missing.env", environ=environ)
    assert config.from_email == "complaints@college.edu"


def test_gemini_settings_are_optional_with_a_default_model(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("GEMINI_MODEL=gemini-from-file\n", encoding="utf-8")

    config_without_key = load_config("missing.env", environ=BASE_ENV)
    assert config_without_key.gemini_api_key == ""
    assert config_without_key.gemini_model == DEFAULT_GEMINI_MODEL

    config_from_file = load_config(env_file, environ={**BASE_ENV, "GEMINI_API_KEY": "fake-key"})
    assert config_from_file.gemini_api_key == "fake-key"
    assert config_from_file.gemini_model == "gemini-from-file"

    config_override = load_config(
        env_file,
        environ={**BASE_ENV, "GEMINI_API_KEY": "process-key", "GEMINI_MODEL": "gemini-from-env"},
    )
    assert config_override.gemini_api_key == "process-key"
    assert config_override.gemini_model == "gemini-from-env"


def test_blank_gemini_model_falls_back_to_default() -> None:
    config = load_config("missing.env", environ={**BASE_ENV, "GEMINI_MODEL": "   "})
    assert config.gemini_model == DEFAULT_GEMINI_MODEL
