
from __future__ import annotations
import csv
import threading
from datetime import datetime
from pathlib import Path

_LOCK = threading.Lock()
_BASE_DIR = Path(__file__).resolve().parent.parent
_LOG_DIR = _BASE_DIR / 'logs'
_CSV_PATH = _LOG_DIR / 'dashboard_query_perf.csv'
_HEADER = ['timestamp', 'dashboard', 'event', 'query_name', 'elapsed_ms', 'status', 'note']


def get_dashboard_perf_csv_path() -> str:
    return str(_CSV_PATH)


def _ensure_header() -> None:
    _LOG_DIR.mkdir(parents=True, exist_ok=True)
    if not _CSV_PATH.exists():
        with _CSV_PATH.open('w', newline='', encoding='utf-8-sig') as f:
            writer = csv.writer(f, delimiter=';')
            writer.writerow(_HEADER)


def reset_dashboard_perf_log() -> None:
    with _LOCK:
        _ensure_header()
        with _CSV_PATH.open('w', newline='', encoding='utf-8-sig') as f:
            writer = csv.writer(f, delimiter=';')
            writer.writerow(_HEADER)


def record_dashboard_query(dashboard: str, event: str, query_name: str = '', elapsed_ms: float = 0.0, status: str = 'ok', note: str = '') -> None:
    try:
        with _LOCK:
            _ensure_header()
            with _CSV_PATH.open('a', newline='', encoding='utf-8-sig') as f:
                writer = csv.writer(f, delimiter=';')
                writer.writerow([
                    datetime.now().strftime('%Y-%m-%d %H:%M:%S.%f')[:-3],
                    str(dashboard or ''),
                    str(event or ''),
                    str(query_name or ''),
                    f'{float(elapsed_ms or 0.0):.2f}',
                    str(status or ''),
                    str(note or ''),
                ])
    except Exception:
        pass
