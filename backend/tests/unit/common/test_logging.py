"""YAML-driven logging behavior tests."""

import logging
from pathlib import Path

import pytest
from backend.app.common.config import LogOutput, Settings
from backend.app.common.logging import configure_logging, shutdown_logging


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
def test_uvicorn_loggers_use_configured_root_handler(
    settings: Settings,
    capsys: pytest.CaptureFixture[str],
) -> None:
    logger_names = ("uvicorn", "uvicorn.error", "uvicorn.access")
    original_states = {
        name: (
            tuple(logging.getLogger(name).handlers),
            logging.getLogger(name).level,
            logging.getLogger(name).propagate,
        )
        for name in logger_names
    }
    for name in logger_names:
        logging.getLogger(name).addHandler(logging.NullHandler())

    listener = configure_logging(settings.logging)
    try:
        for name in logger_names:
            logger = logging.getLogger(name)
            assert logger.handlers == []
            assert logger.level == logging.INFO
            assert logger.propagate is True
        logging.getLogger("uvicorn.access").info('127.0.0.1 - "GET /api HTTP/1.1" 200')
    finally:
        shutdown_logging(listener)
        for name, (handlers, level, propagate) in original_states.items():
            logger = logging.getLogger(name)
            logger.handlers[:] = handlers
            logger.setLevel(level)
            logger.propagate = propagate

    output = capsys.readouterr().err
    assert 'INFO 127.0.0.1 - "GET /api HTTP/1.1" 200' in output
    assert output.count("GET /api") == 1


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
