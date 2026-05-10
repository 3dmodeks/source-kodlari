from __future__ import annotations
import csv
import threading
import time
from datetime import datetime
from pathlib import Path

_LOCK = threading.Lock()
_BASE_DIR = Path(__file__).resolve().parent.parent
_LOG_DIR = _BASE_DIR / 'logs'
_CSV_PATH = _LOG_DIR / 'form_load_times.csv'


def get_perf_csv_path() -> str:
    return str(_CSV_PATH)


def _ensure_header():
    _LOG_DIR.mkdir(parents=True, exist_ok=True)
    if not _CSV_PATH.exists():
        with _CSV_PATH.open('w', newline='', encoding='utf-8-sig') as f:
            writer = csv.writer(f, delimiter=';')
            writer.writerow(['timestamp', 'event', 'form_name', 'class_name', 'mode', 'elapsed_ms', 'status', 'note'])


def reset_perf_log():
    with _LOCK:
        _ensure_header()
        with _CSV_PATH.open('w', newline='', encoding='utf-8-sig') as f:
            writer = csv.writer(f, delimiter=';')
            writer.writerow(['timestamp', 'event', 'form_name', 'class_name', 'mode', 'elapsed_ms', 'status', 'note'])


def record_form_event(event: str, form_name: str, class_name: str = '', mode: str = '', elapsed_ms: float = 0.0, status: str = 'ok', note: str = ''):
    try:
        with _LOCK:
            _ensure_header()
            with _CSV_PATH.open('a', newline='', encoding='utf-8-sig') as f:
                writer = csv.writer(f, delimiter=';')
                writer.writerow([
                    datetime.now().strftime('%Y-%m-%d %H:%M:%S.%f')[:-3],
                    str(event or ''),
                    str(form_name or ''),
                    str(class_name or ''),
                    str(mode or ''),
                    f'{float(elapsed_ms or 0.0):.2f}',
                    str(status or ''),
                    str(note or ''),
                ])
    except Exception:
        pass


def record_form_phase(form_name: str, phase_name: str, elapsed_ms: float, note: str = ''):
    record_form_event(event=f'phase:{phase_name}', form_name=form_name, elapsed_ms=elapsed_ms, note=note)


def install_form_idle_probes(widget, form_name: str, class_name: str, mode: str, start_perf: float):
    try:
        if widget is None:
            return

        def _first_idle():
            elapsed = (time.perf_counter() - start_perf) * 1000.0
            record_form_event('first_idle', form_name, class_name, mode, elapsed, 'ok')

        def _settled():
            elapsed = (time.perf_counter() - start_perf) * 1000.0
            record_form_event('settled_1500', form_name, class_name, mode, elapsed, 'ok')

        if hasattr(widget, 'after_idle'):
            widget.after_idle(_first_idle)
        if hasattr(widget, 'after'):
            widget.after(1500, _settled)
    except Exception:
        pass
