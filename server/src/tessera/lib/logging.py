"""Structured JSON log lines shaped like the reference's pino output: level, time, event, fields, msg."""

import json
import logging
import os
import socket
import sys
from typing import Any

LEVELS = {"info": (logging.INFO, 30), "warn": (logging.WARNING, 40), "error": (logging.ERROR, 50)}
logger = logging.getLogger("tessera")


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        fields: dict[str, Any] = getattr(record, "fields", {})
        entry = {
            "level": LEVELS_BY_NO[record.levelno],
            "time": int(record.created * 1000),
            "pid": os.getpid(),
            "hostname": socket.gethostname(),
            **fields,
            "msg": record.getMessage(),
        }
        return json.dumps(entry, default=str)


LEVELS_BY_NO = {no: pino for no, pino in LEVELS.values()}


def configure_logging(level: str = "info") -> None:
    """Idempotent: one JSON handler on the `tessera` logger."""
    logger.setLevel(level.upper())
    if not any(getattr(h, "_tessera", False) for h in logger.handlers):
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(_JsonFormatter())
        handler._tessera = True  # type: ignore[attr-defined]
        logger.addHandler(handler)


def log(level: str, event: str, **fields: Any) -> None:
    """`log("error", "request.failed", requestId=...)`. Field names are camelCase like the reference's."""
    # pino drops undefined fields; None is the equivalent here.
    kept = {k: v for k, v in fields.items() if v is not None}
    logger.log(LEVELS[level][0], event, extra={"fields": {"event": event, **kept}})
