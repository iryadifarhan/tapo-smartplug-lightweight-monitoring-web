"""Configure machine-readable application logging."""

import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

MAX_LOG_BYTES = 1024 * 1024
LOG_BACKUPS = 2
DEFAULT_LOG_DIRECTORY = Path(__file__).resolve().parent.parent / "logs"
LOG_READ_BYTES = 64 * 1024


def get_log_file(directory: str | None) -> Path:
    folder = Path(directory) if directory else DEFAULT_LOG_DIRECTORY
    return folder / "smart-plug-monitor.log"


def recent_logs(log_file: Path, limit: int = 100) -> list[dict[str, str]]:
    entries: list[dict[str, str]] = []
    for index in range(LOG_BACKUPS + 1):
        path = log_file.with_name(f"{log_file.name}.{index}") if index else log_file
        try:
            with path.open("rb") as stream:
                start = max(0, stream.seek(0, 2) - LOG_READ_BYTES)
                stream.seek(start)
                chunk = stream.read(LOG_READ_BYTES)
        except FileNotFoundError:
            continue
        lines = chunk.splitlines()
        for line in reversed(lines[1:] if start else lines):
            try:
                record = json.loads(line)
            except (ValueError, UnicodeDecodeError):
                continue
            fields = ("timestamp", "level", "message")
            if isinstance(record, dict) and all(
                isinstance(record.get(field), str) for field in fields
            ):
                entries.append({field: record[field] for field in fields})
            if len(entries) == limit:
                return entries
    return entries


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for field in ("plug_id", "action", "error_type", "method", "route", "status"):
            if hasattr(record, field):
                entry[field] = getattr(record, field)
        return json.dumps(entry, ensure_ascii=True)


@contextmanager
def application_logging(log_file: Path | None = None) -> Iterator[logging.Logger]:
    logger = logging.getLogger("src")
    level, propagate = logger.level, logger.propagate
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(
            RotatingFileHandler(
                log_file,
                maxBytes=MAX_LOG_BYTES,
                backupCount=LOG_BACKUPS,
                encoding="utf-8",
            )
        )
    logger.setLevel(logging.INFO)
    logger.propagate = False
    for handler in handlers:
        handler.setFormatter(JsonFormatter())
        logger.addHandler(handler)
    try:
        yield logger
    finally:
        for handler in handlers:
            logger.removeHandler(handler)
            handler.close()
        logger.setLevel(level)
        logger.propagate = propagate
