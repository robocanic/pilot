"""YAML-driven logging configuration with bounded non-blocking queue output."""

from __future__ import annotations

import logging
import queue
import threading
from dataclasses import dataclass
from logging.handlers import QueueHandler, QueueListener, RotatingFileHandler

from backend.app.common.config import LoggingSettings, LogOutput

_ANSI_RESET = "\033[0m"
_ANSI_COLORS = {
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
_UVICORN_LOGGER_NAMES = ("uvicorn", "uvicorn.error", "uvicorn.access")
_MAX_LOG_QUEUE_SIZE = 10_000
_LOGGING_LOCK = threading.Lock()


class ColoredFormatter(logging.Formatter):
    """Apply configured ANSI colors to console log records."""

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
        rendered = super().format(record)
        color = self._colors.get(record.levelname)
        if not color:
            return rendered
        return f"{color}{rendered}{_ANSI_RESET}"


class _BoundedQueueHandler(QueueHandler):
    """QueueHandler that drops records instead of blocking or growing without bound."""

    def __init__(self, log_queue: queue.Queue[logging.LogRecord]) -> None:
        super().__init__(log_queue)
        self._bounded_queue = log_queue
        self.dropped_count = 0

    def enqueue(self, record: logging.LogRecord) -> None:
        try:
            self._bounded_queue.put_nowait(record)
        except queue.Full:
            self.dropped_count += 1


@dataclass(frozen=True, slots=True)
class LoggingRuntime:
    """Handle owning the queued log listener and root QueueHandler for clean shutdown."""

    listener: QueueListener
    queue_handler: QueueHandler


def configure_logging(settings: LoggingSettings) -> LoggingRuntime | None:
    """Replace root handlers atomically from validated YAML logging settings."""
    destinations: list[logging.Handler] = []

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
        destinations.append(console_handler)

    if LogOutput.FILE in settings.outputs:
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
        destinations.append(file_handler)

    if not destinations:
        return None

    log_queue: queue.Queue[logging.LogRecord] = queue.Queue(maxsize=_MAX_LOG_QUEUE_SIZE)
    queue_handler = _BoundedQueueHandler(log_queue)
    queue_handler.setLevel(settings.level.value)
    listener = QueueListener(log_queue, *destinations, respect_handler_level=True)

    with _LOGGING_LOCK:
        root_logger = logging.getLogger()
        previous_handlers = tuple(root_logger.handlers)
        listener.start()
        root_logger.setLevel(settings.level.value)
        root_logger.addHandler(queue_handler)
        for previous in previous_handlers:
            root_logger.removeHandler(previous)
            if isinstance(previous, QueueHandler):
                previous.close()

        for logger_name in _UVICORN_LOGGER_NAMES:
            logger = logging.getLogger(logger_name)
            logger.handlers.clear()
            logger.setLevel(settings.level.value)
            logger.propagate = True

    return LoggingRuntime(listener=listener, queue_handler=queue_handler)


def shutdown_logging(runtime: LoggingRuntime | QueueListener | None) -> None:
    """Detach the QueueHandler, flush pending records, and close destinations."""
    if runtime is None:
        return
    if isinstance(runtime, QueueListener):
        runtime.stop()
        for handler in runtime.handlers:
            handler.close()
        return

    with _LOGGING_LOCK:
        root_logger = logging.getLogger()
        root_logger.removeHandler(runtime.queue_handler)
        runtime.queue_handler.close()
    runtime.listener.stop()
    for handler in runtime.listener.handlers:
        handler.close()
