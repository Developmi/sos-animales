"""Keep the secret tokens of link URLs out of every log line.

The token of a magic link is the credential, and it travels in the path, so the access log
(uvicorn writes the request line) and any message that echoes a path would store it in clear.
Redaction happens when the record is created, so it covers every logger and handler.
"""

import logging
import re
from typing import Any

# Path prefixes that carry a token as their next segment:
#   /panel/entrar/{token}   /panel/renovar/{token}   /sources/confirm/{token}
#   /reportes/{token}   /reportes/{token}/confirmar   /reportes/{token}/rechazar
TOKEN_PATH = re.compile(
    r"(/(?:panel/entrar|panel/renovar|sources/confirm|reportes)/)[^/\s?#\"']+"
)
REDACTED = r"\1[redacted]"


def redact(text: str) -> str:
    return TOKEN_PATH.sub(REDACTED, text)


def _clean(value: Any) -> Any:
    return redact(value) if isinstance(value, str) else value


def install() -> None:
    """Wrap the record factory once so every record is redacted as it is built."""
    factory = logging.getLogRecordFactory()
    if getattr(factory, "redacts_tokens", False):
        return

    def make_record(*args: Any, **kwargs: Any) -> logging.LogRecord:
        record = factory(*args, **kwargs)
        record.msg = _clean(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(_clean(arg) for arg in record.args)
        elif isinstance(record.args, dict):
            record.args = {key: _clean(arg) for key, arg in record.args.items()}
        return record

    make_record.redacts_tokens = True  # type: ignore[attr-defined]
    logging.setLogRecordFactory(make_record)
