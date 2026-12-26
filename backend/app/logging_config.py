"""
Logging configuration for the TOKENFUSE backend.

Safety rules applied here
--------------------------
* Message content is NEVER logged (it may contain PII or sensitive data).
* Only structural metadata is logged: request_id, model, token counts, latency.
* Log level is controlled by the LOG_LEVEL environment variable (default INFO).
* Format is JSON-friendly key=value so logs can be parsed by any log aggregator.
* CredentialRedactingFilter scrubs secrets from every log record before emission:
  - Authorization / Bearer tokens
  - password= query-string or JSON fields
  - api_key= / apikey= fields
  - Exception tracebacks are also sanitised through the same patterns.
"""

from __future__ import annotations

import logging
import os
import re
import sys
import traceback
from typing import List, Tuple

_LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()

# ---------------------------------------------------------------------------
# Redaction patterns
# Each tuple is (compiled_regex, replacement_string).
# Patterns are applied in order; earlier patterns take precedence.
# ---------------------------------------------------------------------------

_REDACT_PATTERNS: List[Tuple[re.Pattern[str], str]] = [
    # Authorization header value:  Authorization: Bearer sk-abc123
    (
        re.compile(r"(Authorization\s*[:=]\s*\S+\s*)\S+", re.IGNORECASE),
        r"\1[REDACTED]",
    ),
    # Bearer token anywhere in the string
    (
        re.compile(r"(Bearer\s+)\S+", re.IGNORECASE),
        r"\1[REDACTED]",
    ),
    # password= (URL param, JSON, key=value log field)
    (
        re.compile(r"(password\s*[=:]\s*)[^\s,&\"']+", re.IGNORECASE),
        r"\1[REDACTED]",
    ),
    # api_key= / apikey=
    (
        re.compile(r"(api_?key\s*[=:]\s*)[^\s,&\"']+", re.IGNORECASE),
        r"\1[REDACTED]",
    ),
    # secret= / secret_key=
    (
        re.compile(r"(secret(?:_key)?\s*[=:]\s*)[^\s,&\"']+", re.IGNORECASE),
        r"\1[REDACTED]",
    ),
    # token= (generic; must come after Bearer to avoid double-redaction)
    (
        re.compile(r"((?<!\w)token\s*[=:]\s*)[^\s,&\"']+", re.IGNORECASE),
        r"\1[REDACTED]",
    ),
]


def _redact(text: str) -> str:
    """Apply all redaction patterns to *text* and return the sanitised result."""
    for pattern, replacement in _REDACT_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


class CredentialRedactingFilter(logging.Filter):
    """
    A logging.Filter that scrubs credentials from log records in-place.

    Applied to every log message *and* to any attached exception traceback,
    so a leaked secret in an exception message is also caught.
    """

    def filter(self, record: logging.LogRecord) -> bool:  # noqa: A003
        # Redact the formatted message
        record.msg = _redact(str(record.msg))

        # Redact positional args (they are interpolated later by the Formatter,
        # but we sanitise them early so the raw args are also clean).
        # Only redact string args; leave numbers and other types untouched so
        # that %d / %f format specifiers in the message still work correctly.
        if record.args:
            if isinstance(record.args, dict):
                record.args = {
                    k: (_redact(v) if isinstance(v, str) else v)
                    for k, v in record.args.items()
                }
            else:
                record.args = tuple(
                    (_redact(a) if isinstance(a, str) else a)
                    for a in record.args
                )

        # Redact exception traceback text
        if record.exc_info:
            # Format the traceback to a string, redact it, then suppress the
            # original exc_info so the Formatter uses exc_text instead.
            tb_lines = traceback.format_exception(*record.exc_info)
            record.exc_text = _redact("".join(tb_lines))
            record.exc_info = None  # prevent double-formatting

        return True  # never drop records; only sanitise


def configure_logging() -> None:
    """Call once at application startup."""
    root = logging.getLogger()
    root.setLevel(getattr(logging, _LOG_LEVEL, logging.INFO))

    if not root.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(
            logging.Formatter(
                fmt="%(asctime)s  level=%(levelname)s  logger=%(name)s  %(message)s",
                datefmt="%Y-%m-%dT%H:%M:%SZ",
            )
        )
        root.addHandler(handler)

    # Attach the redacting filter to every existing and future handler on root.
    redact_filter = CredentialRedactingFilter()
    for handler in root.handlers:
        handler.addFilter(redact_filter)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
