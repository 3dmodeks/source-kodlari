from __future__ import annotations

import logging
import os


def debug_steps_enabled() -> bool:
    value = os.getenv("MODEKS_DEBUG_STEPS", "")
    return str(value).strip().lower() in {"1", "true", "yes", "on", "debug"}


def log_debug_step(logger: logging.Logger, message: str) -> None:
    """Log noisy startup/UI trace messages only when explicitly enabled."""
    if not debug_steps_enabled():
        return
    logger.setLevel(logging.DEBUG)
    logger.debug("%s", message)
