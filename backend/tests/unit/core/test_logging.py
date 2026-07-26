"""YAML-driven logging behavior tests."""

import logging
from pathlib import Path

import pytest
from backend.app.core.config import LogOutput, Settings
from backend.app.core.logging import configure_logging, shutdown_logging


@pytest.mark.plan01
def test_console_logging_uses_configured_color(
    settings: Settings,
    capsys: pytest.CaptureFixture[str],
) -> None:
    listener = configure_logging(settings.logging)
    try:
        logging.getLogger("pilot.test").info("colored message")
    finally:
        shutdown_logging(listener)

    output = capsys.readouterr().err
    assert "\033[32m" in output
    assert "INFO colored message" in output
    assert output.endswith("\033[0m\n")


@pytest.mark.plan01
def test_file_logging_is_queued_and_contains_no_ansi_codes(
    settings: Settings,
    tmp_path: Path,
) -> None:
    file_settings = settings.logging.file
    assert file_settings is not None
    log_path = tmp_path / "pilot.log"
    file_settings = file_settings.model_copy(update={"path": log_path})
    logging_settings = settings.logging.model_copy(
        update={
            "outputs": frozenset({LogOutput.FILE}),
            "file": file_settings,
        }
    )

    listener = configure_logging(logging_settings)
    try:
        logging.getLogger("pilot.test").warning("file message")
    finally:
        shutdown_logging(listener)

    output = log_path.read_text(encoding="utf-8")
    assert "WARNING file message" in output
    assert "\033[" not in output
