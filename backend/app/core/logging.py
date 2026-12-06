import contextvars
import json
import logging
import re
from datetime import UTC, datetime
from typing import Any

request_id_ctx: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")

_SENSITIVE_PATTERN = re.compile(
    r"(?i)\b(password|token|secret|cookie|authorization|x-amz-signature|signature|sig)=([^\s&;\"']+)"
)


def redact_sensitive_text(message: str) -> str:
    """Redact credentials, tokens, and presigned signature parameters from log text."""
    return _SENSITIVE_PATTERN.sub(r"\1=[REDACTED]", message)


class SensitiveDataFilter(logging.Filter):
    """Logging filter that redacts sensitive query parameters and tokens from log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_sensitive_text(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(
                redact_sensitive_text(arg) if isinstance(arg, str) else arg for arg in record.args
            )
        elif isinstance(record.args, dict):
            record.args = {
                k: redact_sensitive_text(v) if isinstance(v, str) else v
                for k, v in record.args.items()
            }
        return True


class JsonLogFormatter(logging.Formatter):
    """Format log records as single-line JSON with request IDs and secret redaction."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "request_id": request_id_ctx.get(),
            "message": redact_sensitive_text(record.getMessage()),
        }
        if record.exc_info and record.exc_info[0] is not None:
            payload["exception_type"] = record.exc_info[0].__name__
        return json.dumps(payload, ensure_ascii=True)


def configure_logging(log_level: str = "INFO") -> None:
    """Configure root logging with structured JSON output."""
    root_logger = logging.getLogger()
    root_logger.setLevel(log_level.upper())

    handler = logging.StreamHandler()
    handler.setFormatter(JsonLogFormatter())

    root_logger.handlers.clear()
    root_logger.addHandler(handler)

    access_logger = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, SensitiveDataFilter) for f in access_logger.filters):
        access_logger.addFilter(SensitiveDataFilter())
