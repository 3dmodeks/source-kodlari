from __future__ import annotations

import logging
import time
from typing import Any

logger = logging.getLogger("core.date_sync")

# varchar kolon → hedef _Tarih kolonu eşlemeleri
_SYNC_PAIRS = [
    ("SIPARISTARIHI",  "SIPARISTARIHI_Tarih"),
    ("KESIM",          "KESIM_Tarih"),
    ("ETIKETTARIH",    "ETIKETTARIH_Tarih"),
    ("MEMBRAN",        "MEMBRAN_Tarih"),
    ("PAKETLEME",      "PAKETLEME_Tarih"),
    ("SEVKTARIHI",     "SEVKTARIHI_Tarih"),
    ("ONAYTARIHI",     "ONAY_DT"),
    ("TUTKAL",         "TUTKAL_Tarih"),
    ("TUTKAL1",        "TUTKAL1_Tarih"),
]

def _to_dt_expr(col: str) -> str:
    v = f"NULLIF(LTRIM(RTRIM(ISNULL(TRY_CAST({col} AS NVARCHAR(50)),''))),'') "
    return (
        f"COALESCE("
        f"TRY_CONVERT(DATETIME,{v},104),"
        f"TRY_CONVERT(DATETIME,{v},120),"
        f"TRY_CONVERT(DATETIME,{v},103)"
        f")"
    )


def run_safe_date_sync(db_manager, batch_size: int = 500, query_timeout: int = 30) -> dict:
    """
    SIPARISLER tablosunda varchar tarih kolonlarını _Tarih datetime kolonlarına aktarır.
    Sadece _Tarih IS NULL olan satırları günceller — mevcut veriye dokunmaz.
    Arka plan thread'de çağrılmak üzere tasarlanmıştır.
    """
    t_start = time.time()
    total_updates = 0
    errors = []

    try:
        conn = db_manager.get_sql_conn()
        cur = conn.cursor()

        # Mevcut kolonları al
        cur.execute(
            "SELECT UPPER(COLUMN_NAME) FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME='SIPARISLER'"
        )
        existing_cols = {r[0] for r in cur.fetchall() if r and r[0]}

        for src_col, dst_col in _SYNC_PAIRS:
            if src_col.upper() not in existing_cols:
                continue
            if dst_col.upper() not in existing_cols:
                continue

            # Kaç satır güncellenmesi gerekiyor?
            try:
                cur.execute(
                    f"SELECT COUNT(*) FROM SIPARISLER WITH (NOLOCK) "
                    f"WHERE {dst_col} IS NULL "
                    f"AND LTRIM(RTRIM(ISNULL(TRY_CAST({src_col} AS NVARCHAR(50)),''))) != ''"
                )
                row = cur.fetchone()
                pending = int(row[0] or 0) if row else 0
            except Exception as e:
                logger.debug("Sayım hatası %s→%s: %s", src_col, dst_col, e)
                continue

            if pending == 0:
                logger.debug("Senkron: %s→%s (değişiklik yok)", src_col, dst_col)
                continue

            logger.info("Date sync başlıyor: %s→%s (%d satır)", src_col, dst_col, pending)
            col_updates = 0

            # Toplu update — büyük tablolarda lock'u dağıt
            while True:
                try:
                    sql = (
                        f"UPDATE TOP ({batch_size}) SIPARISLER "
                        f"SET {dst_col} = {_to_dt_expr(src_col)} "
                        f"WHERE {dst_col} IS NULL "
                        f"AND LTRIM(RTRIM(ISNULL(TRY_CAST({src_col} AS NVARCHAR(50)),''))) != ''"
                    )
                    cur.execute(sql)
                    affected = cur.rowcount
                    conn.commit()
                    if affected <= 0:
                        break
                    col_updates += affected
                    total_updates += affected
                    logger.debug("  %s→%s: %d satır güncellendi", src_col, dst_col, affected)
                    if affected < batch_size:
                        break
                    time.sleep(0.2)  # nefes — diğer sorgulara yer bırak
                except Exception as e:
                    logger.warning("Update hatası %s→%s: %s", src_col, dst_col, e)
                    errors.append(f"{src_col}→{dst_col}: {e}")
                    try:
                        conn.rollback()
                    except Exception:
                        pass
                    break

            if col_updates:
                logger.info("Tamamlandı: %s→%s (%d satır)", src_col, dst_col, col_updates)

        cur.close()

    except Exception as e:
        logger.error("Date sync genel hatası: %s", e)
        errors.append(str(e))

    elapsed = time.time() - t_start
    logger.info(
        "Date sync bitti: %d satır güncellendi, %.1fs, hata: %d",
        total_updates, elapsed, len(errors)
    )
    return {
        "dt_updates": total_updates,
        "varchar_updates": 0,
        "skipped": False,
        "elapsed": elapsed,
        "errors": errors,
    }


# Alias'lar — main.py ve diğer modüller farklı isimlerle çağırabilir
def sync_dates(*args, **kwargs): return run_safe_date_sync(*args, **kwargs)
def run_date_sync(*args, **kwargs): return run_safe_date_sync(*args, **kwargs)
def sync_date_columns(*args, **kwargs): return run_safe_date_sync(*args, **kwargs)
def sync_all_dates(*args, **kwargs): return run_safe_date_sync(*args, **kwargs)
def sync_all_date_fields(*args, **kwargs): return run_safe_date_sync(*args, **kwargs)
def ensure_date_sync(*args, **kwargs): return run_safe_date_sync(*args, **kwargs)
def run(*args, **kwargs): return run_safe_date_sync(*args, **kwargs)
def sync(*args, **kwargs): return run_safe_date_sync(*args, **kwargs)


class DateSyncManager:
    def __init__(self, db_manager=None, *args, **kwargs):
        self.db_manager = db_manager

    def run(self, *args, **kwargs):
        return run_safe_date_sync(self.db_manager, *args, **kwargs)

    def sync(self, *args, **kwargs):
        return self.run(*args, **kwargs)

    def sync_all(self, *args, **kwargs):
        return self.run(*args, **kwargs)
