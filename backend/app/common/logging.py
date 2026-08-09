"""YAML-driven process logging with colored console and queued file output."""

import logging
from logging.handlers import QueueHandler, QueueListener, RotatingFileHandler
from queue import SimpleQueue

from backend.app.common.config import LoggingSettings, LogOutput

_ANSI_COLORS: dict[str, str] = {
    "black": "\033[30m",
    "red": "\033[31m",
    "green": "\033[32m",
    "yellow": "\033[33m",
    "blue": "\033[34m",
    "magenta": "\033[35m",
    "cyan": "\033[36m",
    "white": "\033[37m",
    "bright_black": "\033[90m",
    "bright_red": "\033[91m",
    "bright_green": "\033[92m",
    "bright_yellow": "\033[93m",
    "bright_blue": "\033[94m",
    "bright_magenta": "\033[95m",
    "bright_cyan": "\033[96m",
    "bright_white": "\033[97m",
}
_ANSI_RESET = "\033[0m"
_UVICORN_LOGGER_NAMES: tuple[str, ...] = (
    "uvicorn",
    "uvicorn.error",
    "uvicorn.access",
)


class ColoredFormatter(logging.Formatter):
    """Apply a configured ANSI color to the complete console log line."""

    def __init__(
        self,
        *,
        format_string: str,
        date_format: str,
        colors: dict[str, str],
    ) -> None:
        super().__init__(fmt=format_string, datefmt=date_format)
        self._colors = colors

    def format(self, record: logging.LogRecord) -> str:
        """Format one record and color it when its level has a mapping."""
        message = super().format(record)
        color = self._colors.get(record.levelname)
        if color is None:
            return message
        return f"{color}{message}{_ANSI_RESET}"


def configure_logging(settings: LoggingSettings) -> QueueListener | None:
    """Replace root handlers from validated YAML logging settings."""
    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.setLevel(settings.level.value)

    for logger_name in _UVICORN_LOGGER_NAMES:
        logger = logging.getLogger(logger_name)
        logger.handlers.clear()
        logger.setLevel(settings.level.value)
        logger.propagate = True

    if LogOutput.CONSOLE in settings.outputs:
        console_handler = logging.StreamHandler()
        console_handler.setLevel(settings.level.value)
        console_handler.setFormatter(
            ColoredFormatter(
                format_string=settings.format,
                date_format=settings.date_format,
                colors={
                    level.value: _ANSI_COLORS[color.value]
                    for level, color in settings.colors.items()
                },
            )
        )
        root_logger.addHandler(console_handler)

    if LogOutput.FILE not in settings.outputs:
        return None

    file_settings = settings.file
    if file_settings is None:
        raise RuntimeError("validated file logging settings are missing")

    file_settings.path.parent.mkdir(parents=True, exist_ok=True)
    file_handler = RotatingFileHandler(
        file_settings.path,
        maxBytes=file_settings.max_bytes,
        backupCount=file_settings.backup_count,
        encoding="utf-8",
        delay=True,
    )
    file_handler.setLevel(settings.level.value)
    file_handler.setFormatter(logging.Formatter(settings.format, settings.date_format))

    log_queue: SimpleQueue[logging.LogRecord] = SimpleQueue()
    root_logger.addHandler(QueueHandler(log_queue))
    listener = QueueListener(log_queue, file_handler, respect_handler_level=True)
    listener.start()
    return listener


def shutdown_logging(listener: QueueListener | None) -> None:
    """Flush and close the optional queued file destination."""
    if listener is not None:
        listener.stop()
        for handler in listener.handlers:
            handler.close()
