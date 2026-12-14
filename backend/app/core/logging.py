import contextvars
import json
import logging
import re
from datetime import UTC, datetime
from typing import Any

request_id_ctx: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")

_SENSITIVE_FIELDS = (
    "password|password_hash|token|token_hash|csrf_token|raw_session_token|"
    "secret|csrf_secret|rate_limit_key_secret|media_signing_secret|"
    "cookie|set-cookie|authorization|x-csrf-token|"
    "tuneflow_session|tuneflow_csrf|tuneflow_preauth_nonce|"
    "x-amz-signature|signature|sig"
)

_JSON_SENSITIVE_RE = re.compile(rf'(?i)"({_SENSITIVE_FIELDS})"\s*:\s*"([^"]*)"')
_AUTH_HEADER_RE = re.compile(
    r"(?i)\b(authorization)\s*:\s*(?!\[REDACTED\])"
    r"(?:'([^']*)'|\"([^\"]*)\"|(?:bearer|basic|token)\s+[^\s,;'\"}\]]+|[^\s,;'\"}\]]+)"
)
_COOKIE_HEADER_RE = re.compile(
    r"(?im)\b(set-cookie|cookie)\s*:\s*(?!\[REDACTED\])"
    r"(?:'[^']*'|\"[^\"]*\"|"
    r"[^\s;,\"'}\]]+(?:\s*;\s*(?:expires=[^;\r\n]+\b(?:gmt|utc|[+-]\d{4})\b|[^\s;,\"'}\]]+))*)"
)
_EQUALS_SENSITIVE_RE = re.compile(rf"(?i)\b({_SENSITIVE_FIELDS})=(?!\[REDACTED\])([^\s&;\"']+)")
_COLON_SENSITIVE_RE = re.compile(
    rf"(?i)\b({_SENSITIVE_FIELDS})\s*:\s*(?!\[REDACTED\])"
    r"(?:'([^']*)'|\"([^\"]*)\"|([^\s&;,\"'}\]]+))"
)

_EXC_FORMATTER = logging.Formatter()

TARGET_LOGGER_NAMES = (
    "uvicorn",
    "uvicorn.error",
    "uvicorn.access",
    "uvicorn.asgi",
    "fastapi",
    "sqlalchemy.engine",
    "httpx",
)


def redact_sensitive_text(message: str) -> str:
    """Redact credentials, tokens, cookies, CSRF headers, and presigned signatures."""
    redacted = _JSON_SENSITIVE_RE.sub(r'"\1": "[REDACTED]"', message)
    redacted = _AUTH_HEADER_RE.sub(r"\1: [REDACTED]", redacted)
    redacted = _COOKIE_HEADER_RE.sub(r"\1: [REDACTED]", redacted)
    redacted = _EQUALS_SENSITIVE_RE.sub(r"\1=[REDACTED]", redacted)
    return _COLON_SENSITIVE_RE.sub(r"\1: [REDACTED]", redacted)


_SENSITIVE_ARG_KEYS = frozenset(
    {
        "password",
        "password_hash",
        "token",
        "token_hash",
        "csrf_token",
        "raw_session_token",
        "secret",
        "csrf_secret",
        "rate_limit_key_secret",
        "media_signing_secret",
        "cookie",
        "set-cookie",
        "authorization",
        "x-csrf-token",
        "tuneflow_session",
        "tuneflow_csrf",
        "tuneflow_preauth_nonce",
        "signature",
        "sig",
        "x-amz-signature",
    }
)


def _sanitize_arg_value(value: Any, *, key: str | None = None) -> Any:
    if key is not None and key.lower() in _SENSITIVE_ARG_KEYS:
        return "[REDACTED]"
    if isinstance(value, str):
        return redact_sensitive_text(value)
    if isinstance(value, dict):
        return {k: _sanitize_arg_value(v, key=str(k)) for k, v in value.items()}
    return value


class SensitiveDataFilter(logging.Filter):
    """Logging filter that scrubs sensitive credentials, tokens, headers, and cookies."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(_sanitize_arg_value(arg) for arg in record.args)
        elif isinstance(record.args, dict):
            record.args = {k: _sanitize_arg_value(v, key=str(k)) for k, v in record.args.items()}

        if record.args and isinstance(record.msg, str):
            redacted_template = redact_sensitive_text(record.msg)
            try:
                _ = redacted_template % record.args
            except Exception:
                try:
                    formatted = record.getMessage()
                except Exception:
                    formatted = str(record.msg)
                record.msg = redact_sensitive_text(formatted)
                record.args = ()
            else:
                record.msg = redacted_template
        elif record.args:
            try:
                formatted = record.getMessage()
            except Exception:
                formatted = str(record.msg)
            record.msg = redact_sensitive_text(formatted)
            record.args = ()
        elif isinstance(record.msg, str):
            record.msg = redact_sensitive_text(record.msg)
        elif isinstance(record.msg, dict):
            record.msg = _sanitize_arg_value(record.msg)

        if isinstance(getattr(record, "message", None), str):
            record.message = redact_sensitive_text(record.message)
        if (
            isinstance(record.exc_info, tuple)
            and record.exc_info[0] is not None
            and not record.exc_text
        ):
            record.exc_text = _EXC_FORMATTER.formatException(record.exc_info)
        if isinstance(record.exc_text, str):
            record.exc_text = redact_sensitive_text(record.exc_text)
        return True


def _attach_filter_idempotent(target: logging.Filterer) -> None:
    if not any(isinstance(flt, SensitiveDataFilter) for flt in target.filters):
        target.addFilter(SensitiveDataFilter())


def install_sensitive_data_filters() -> None:
    """Attach SensitiveDataFilter to root, Uvicorn, FastAPI, SQLAlchemy, and all handlers."""
    root_logger = logging.getLogger()
    _attach_filter_idempotent(root_logger)
    for handler in root_logger.handlers:
        _attach_filter_idempotent(handler)

    for logger_name in TARGET_LOGGER_NAMES:
        target_logger = logging.getLogger(logger_name)
        _attach_filter_idempotent(target_logger)
        for handler in target_logger.handlers:
            _attach_filter_idempotent(handler)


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
    """Configure root logging with structured JSON output and secret redaction."""
    root_logger = logging.getLogger()
    root_logger.setLevel(log_level.upper())

    handler = logging.StreamHandler()
    handler.setFormatter(JsonLogFormatter())
    handler.addFilter(SensitiveDataFilter())

    root_logger.handlers.clear()
    root_logger.addHandler(handler)
    install_sensitive_data_filters()
