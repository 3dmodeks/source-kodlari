# core/db_write_guard.py
# MODEKS CRM - DB Write Guard
# FB veya SQL bağlantısı sağlıklı değilse veri yazmayı merkezi olarak engeller.

from __future__ import annotations

import re
import threading
from typing import Callable, Any

_WRITE_RE = re.compile(
    r"\b("
    r"INSERT|UPDATE|DELETE|MERGE|CREATE|ALTER|DROP|TRUNCATE|"
    r"EXEC|EXECUTE|"
    r"DISABLE\s+TRIGGER|ENABLE\s+TRIGGER"
    r")\b",
    re.IGNORECASE | re.DOTALL,
)


def _sql_text(statement: Any) -> str:
    try:
        return str(statement or "").strip()
    except Exception:
        return ""


def _is_write_sql(statement: Any) -> bool:
    sql = _sql_text(statement)
    if not sql:
        return False

    sql = re.sub(r"^\s*--.*?$", "", sql, flags=re.MULTILINE).strip()
    sql = re.sub(r"^\s*/\*.*?\*/", "", sql, flags=re.DOTALL).strip()

    low = sql.lower()
    if low.startswith("select"):
        return False
    if low.startswith("with") and not _WRITE_RE.search(sql):
        return False

    return bool(_WRITE_RE.search(sql))


class WriteBlockedError(RuntimeError):
    pass


class GuardedCursor:
    def __init__(self, cursor, health_provider: Callable[[], bool], on_block: Callable[[str], None] | None = None):
        self._cursor = cursor
        self._health_provider = health_provider
        self._on_block = on_block

    def _check_write_allowed(self, statement: Any):
        if not _is_write_sql(statement):
            return
        try:
            safe = bool(self._health_provider())
        except Exception:
            safe = False
        if safe:
            return

        reason = (
            "FB veya SQL bağlantısı kopuk olduğu için veri yazma işlemi durduruldu. "
            "Kayıt veritabanına yazılmadı."
        )
        try:
            if callable(self._on_block):
                self._on_block(reason)
        except Exception:
            pass
        raise WriteBlockedError(reason)

    def execute(self, statement, *args, **kwargs):
        self._check_write_allowed(statement)
        return self._cursor.execute(statement, *args, **kwargs)

    def executemany(self, statement, seq_of_params):
        self._check_write_allowed(statement)
        return self._cursor.executemany(statement, seq_of_params)

    def __getattr__(self, name):
        return getattr(self._cursor, name)

    def __iter__(self):
        return iter(self._cursor)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            close = getattr(self._cursor, "close", None)
            if callable(close):
                close()
        except Exception:
            pass
        return False


class GuardedConnection:
    def __init__(self, conn, health_provider: Callable[[], bool], on_block: Callable[[str], None] | None = None):
        self._conn = conn
        self._health_provider = health_provider
        self._on_block = on_block

    def cursor(self, *args, **kwargs):
        cur = self._conn.cursor(*args, **kwargs)
        return GuardedCursor(cur, self._health_provider, self._on_block)

    def __getattr__(self, name):
        return getattr(self._conn, name)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def _wrap_conn(conn, health_provider, on_block):
    if conn is None:
        return conn
    if isinstance(conn, GuardedConnection):
        return conn
    return GuardedConnection(conn, health_provider, on_block)


def install_db_write_guard(db_manager, health_provider: Callable[[], bool], on_block: Callable[[str], None] | None = None):
    """
    DatabaseManager üzerinde get_sql_conn / get_firebird_conn benzeri bağlantı döndüren
    fonksiyonları sarar. Bağlantı kopuksa yazma SQL'lerini engeller.
    """
    if db_manager is None:
        return None

    lock = threading.RLock()
    if getattr(db_manager, "_mds_write_guard_installed", False):
        return db_manager

    original_get_sql_conn = getattr(db_manager, "get_sql_conn", None)
    if callable(original_get_sql_conn):
        def guarded_get_sql_conn(*args, **kwargs):
            conn = original_get_sql_conn(*args, **kwargs)
            return _wrap_conn(conn, health_provider, on_block)
        db_manager._mds_original_get_sql_conn = original_get_sql_conn
        db_manager.get_sql_conn = guarded_get_sql_conn

    for method_name in ("get_firebird_conn", "get_fb_conn", "get_firebird_connection", "get_fb_connection"):
        original = getattr(db_manager, method_name, None)
        if not callable(original):
            continue

        def make_guarded(orig_func):
            def guarded(*args, **kwargs):
                conn = orig_func(*args, **kwargs)
                return _wrap_conn(conn, health_provider, on_block)
            return guarded

        setattr(db_manager, f"_mds_original_{method_name}", original)
        setattr(db_manager, method_name, make_guarded(original))

    db_manager._mds_write_guard_installed = True
    db_manager._mds_write_guard_lock = lock
    return db_manager
