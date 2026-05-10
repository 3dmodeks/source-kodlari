from __future__ import annotations
from typing import Optional

import logging
import logging.handlers
import os
import sys
import re
from pathlib import Path


def _coerce_level(value, default):
    if value is None:
        return default
    if isinstance(value, int):
        return value
    try:
        return int(value)
    except Exception:
        pass
    return getattr(logging, str(value).strip().upper(), default)


def _default_log_file() -> str:
    try:
        from config import Config
        log_dir = Path(getattr(Config, 'LOG_DIR', 'logs'))
    except Exception:
        log_dir = Path('logs')
    return str(log_dir / 'application.log')


def _safe_log_file_path(log_file_path: str) -> Optional[str]:
    target = Path(log_file_path)
    try:
        if target.parent:
            target.parent.mkdir(parents=True, exist_ok=True)
        return str(target)
    except Exception:
        fallback = Path(__file__).resolve().parent / "logs" / "application.log"
        try:
            fallback.parent.mkdir(parents=True, exist_ok=True)
            return str(fallback)
        except Exception:
            return None


class MaskingFormatter(logging.Formatter):
    """Formatter that masks sensitive information in log messages."""
    _PATTERNS = [
        # key=value veya key: value (boşluklu/boşluksuz, tırnaklı/tırnaksız)
        re.compile(r'(?i)(password|pwd|sifre|token|secret|api[-_]?key|authorization|bearer)\s*[:=]\s*["\']?[^\s"\'&;,]+["\']?'),
        # URL query string: ?password=abc&
        re.compile(r'(?i)([?&](password|pwd|token|secret|api[-_]?key)=)[^&\s]+'),
        # JSON: "password": "value"
        re.compile(r'(?i)("(?:password|pwd|token|secret|api[-_]?key|authorization)":\s*")[^"]+("?)'),
        # PWD=xxx; UID=xxx içeren connection string'ler
        re.compile(r'(?i)(PWD=)[^;]+'),
    ]

    def format(self, record: logging.LogRecord) -> str:
        msg = super().format(record)
        for pat in self._PATTERNS:
            msg = pat.sub(r'\1***', msg)
        return msg

def setup_logging(
    log_file_path: Optional[str] = None,
    level: int | Optional[str] = None,
    *,
    console_level: int | Optional[str] = None,
    force: bool = False,
):
    """Merkezi ve idempotent log yapılandırması.

    Varsayılan davranış:
    - Dosya: WARNING
    - Konsol: WARNING
    - Aynı süreçte ikinci kez çağrılırsa handler çoğaltmaz.
    """
    root_logger = logging.getLogger()
    if getattr(root_logger, '_mds_logging_configured', False) and not force:
        return root_logger

    file_level = _coerce_level(os.getenv('MDS_LOG_LEVEL'), level or logging.WARNING)
    console_level = _coerce_level(os.getenv('MDS_CONSOLE_LOG_LEVEL'), console_level or logging.WARNING)
    log_file_path = log_file_path or os.getenv('MDS_LOG_FILE') or _default_log_file()

    log_file_path = _safe_log_file_path(log_file_path)

    # Use masking formatter to avoid leaking sensitive data in logs
    formatter = MaskingFormatter(
        '%(asctime)s [%(levelname)s] %(name)s: %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S',
    )

    # Güvenli seviye karşılaştırması
    try:
        effective_level = min(file_level, console_level, logging.INFO)
    except TypeError:
        effective_level = logging.INFO
    root_logger.setLevel(effective_level)

    for handler in list(root_logger.handlers):
        root_logger.removeHandler(handler)
        try:
            handler.close()
        except Exception:
            pass

    if log_file_path:
        try:
            file_handler = logging.handlers.RotatingFileHandler(
                log_file_path,
                maxBytes=5 * 1024 * 1024,
                backupCount=5,
                encoding='utf-8',
            )
            file_handler.setLevel(file_level)
            file_handler.setFormatter(formatter)
            root_logger.addHandler(file_handler)
        except Exception as e:
            print(f'Log dosyası oluşturulamadı ({log_file_path}): {e}')
    else:
        print('Log dosyası oluşturulamadı, yalnızca konsol loglama kullanılacak.')

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(console_level)
    console_handler.setFormatter(formatter)
    root_logger.addHandler(console_handler)

    noisy_loggers = {
        'core.db_manager': logging.WARNING,
        'core.price_calculator': logging.WARNING,
        'core.order_status_manager': logging.WARNING,
        'core.auto_reconnect': logging.WARNING,
        'core.auto_backup': logging.WARNING,
        'ui.siparis_form': logging.WARNING,
        'ui.siparis_ozet_form': logging.WARNING,
        'ui.login_form': logging.WARNING,
        'mds_crm': logging.WARNING,
        'mds_crm_main': logging.WARNING,
    }
    for logger_name, logger_level in noisy_loggers.items():
        logging.getLogger(logger_name).setLevel(logger_level)

    root_logger._mds_logging_configured = True
    logging.getLogger(__name__).debug(
        'Loglama sistemi yapılandırıldı. file=%s console=%s',
        logging.getLevelName(file_level),
        logging.getLevelName(console_level),
    )
    return root_logger

