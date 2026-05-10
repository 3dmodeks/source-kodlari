# -*- coding: utf-8 -*-
"""
Access -> SQL Server Migrator V5 HOTFIX
- Modern ilerleme gostergesi (cember gauge + progress bar + istatistikler)
- SIPARISLER yavaslik sorunu duzeltilmis surum
- Problemli / hesaplanmis Access kolonlari otomatik dislanir
- Tek parca, dogrudan calisir
"""

import os
import queue
import re
import threading
import time
from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

try:
    import pyodbc
except Exception as exc:
    raise SystemExit("pyodbc kurulu degil. Once: pip install pyodbc") from exc


APP_TITLE = "Access -> SQL Server Migrator V5 HOTFIX"

DEFAULT_TABLES = [
    "SIPARISLER",
    "SIPAYRINTI",
    "MUSTERILER",
    "MODELLER",
    "RENKLER",
    "KAPAKFIYAT",
    "RENKFIYAT",
    "KULLANICILAR",
    "STOK",
]

TABLE_PROFILES = {
    "SIPARISLER": {"batch_size": 500, "commit_every": 4},
    "SIPAYRINTI": {"batch_size": 1000, "commit_every": 5},
    "MUSTERILER": {"batch_size": 1000, "commit_every": 3},
}

SQL_DRIVERS = [
    "ODBC Driver 18 for SQL Server",
    "ODBC Driver 17 for SQL Server",
    "ODBC Driver 13 for SQL Server",
    "SQL Server",
]

PROBLEM_COLUMNS = {
    "SIPARISLER": {
        "SIPARISTARIHI_TARIH",
        "TESLIMTARIHI_TARIH",
        "SEVKTARIHI_TARIH",
        "KESIM_TARIH",
        "TUTKAL_TARIH",
        "TUTKAL1_TARIH",
        "TUTKAL2_TARIH",
        "ETIKETTARIH_TARIH",
        "MEMBRAN_TARIH",
        "PAKETLEME_TARIH",
    }
}

COLORS = {
    "bg_dark": "#1e1e2e",
    "bg_panel": "#2a2a3d",
    "bg_card": "#33334d",
    "bg_input": "#3d3d5c",
    "accent_blue": "#7aa2f7",
    "accent_cyan": "#7dcfff",
    "accent_green": "#9ece6a",
    "accent_red": "#f7768e",
    "accent_yellow": "#e0af68",
    "accent_magenta": "#bb9af7",
    "text_primary": "#c0caf5",
    "text_secondary": "#a9b1d6",
    "text_dim": "#565f89",
    "progress_bg": "#3d3d5c",
    "gauge_track": "#24283b",
    "gauge_fill_start": "#7aa2f7",
    "gauge_fill_end": "#bb9af7",
    "success": "#9ece6a",
    "error": "#f7768e",
    "warning": "#e0af68",
    "idle": "#565f89",
}


def now_str():
    return datetime.now().strftime("%H:%M:%S")


def tr_upper(s):
    if s is None:
        return ""
    trans = str.maketrans({
        "c": "C", "C": "C",
        "g": "G", "G": "G",
        "i": "I", "I": "I",
        "o": "O", "O": "O",
        "s": "S", "S": "S",
        "u": "U", "U": "U",
    })
    return s.translate(trans).upper()


def normalize_name(name):
    s = tr_upper(name or "")
    s = s.strip()
    s = s.replace("[", "").replace("]", "")
    s = s.replace("`", "").replace('"', "").replace("'", "")
    s = s.replace(" ", "")
    s = re.sub(r"__+", "_", s)
    return s


def qident(name):
    return f"[{name.replace(']', ']]')}]"


def lerp_color(c1, c2, t):
    r1, g1, b1 = int(c1[1:3], 16), int(c1[3:5], 16), int(c1[5:7], 16)
    r2, g2, b2 = int(c2[1:3], 16), int(c2[3:5], 16), int(c2[5:7], 16)
    r = int(r1 + (r2 - r1) * t)
    g = int(g1 + (g2 - g1) * t)
    b = int(b1 + (b2 - b1) * t)
    return f"#{r:02x}{g:02x}{b:02x}"


class MigrationLogger:
    def __init__(self, q):
        self.q = q

    def log(self, msg):
        self.q.put(("log", f"[{now_str()}] {msg}"))

    def sep(self):
        self.log("")
        self.log("=" * 72)


class ProgressEvent:
    __slots__ = (
        "current_table", "current_table_index", "total_tables",
        "processed", "total_rows", "inserted", "errors",
        "speed", "elapsed", "status", "table_status",
    )

    def __init__(self):
        self.current_table = ""
        self.current_table_index = 0
        self.total_tables = 0
        self.processed = 0
        self.total_rows = 0
        self.inserted = 0
        self.errors = 0
        self.speed = 0.0
        self.elapsed = 0.0
        self.status = "IDLE"
        self.table_status = {}


class AccessToSQLMigrator:
    def __init__(self, logger, progress_queue, access_path, access_password,
                 sql_server, sql_database, sql_schema, sql_driver,
                 use_windows_auth, sql_user, sql_password,
                 selected_tables, report_dir, stop_event):
        self.logger = logger
        self.progress_queue = progress_queue
        self.access_path = access_path
        self.access_password = access_password or ""
        self.sql_server = sql_server
        self.sql_database = sql_database
        self.sql_schema = sql_schema or "dbo"
        self.sql_driver = sql_driver
        self.use_windows_auth = use_windows_auth
        self.sql_user = sql_user or ""
        self.sql_password = sql_password or ""
        self.selected_tables = list(selected_tables)
        self.report_dir = Path(report_dir)
        self.stop_event = stop_event
        self.summary = {
            "successful_tables": 0, "total_tables": 0,
            "inserted": 0, "errors": 0,
            "skipped_tables": [], "failed_tables": [],
        }

    def _emit_progress(self, **kwargs):
        self.progress_queue.put(("progress", kwargs))

    def _check_stop(self):
        if self.stop_event.is_set():
            raise InterruptedError("Islem kullanici tarafindan durduruldu.")

    def _build_access_conn_str(self):
        parts = [r"Driver={Microsoft Access Driver (*.mdb, *.accdb)}", f"Dbq={self.access_path}"]
        if self.access_password:
            parts.append(f"PWD={self.access_password}")
        return ";".join(parts) + ";"

    def _build_sql_conn_str(self):
        parts = [
            f"Driver={{{self.sql_driver}}}",
            f"Server={self.sql_server}",
            f"Database={self.sql_database}",
            "TrustServerCertificate=yes", "Encrypt=no",
            "APP=AccessToSQLMigratorV5Hotfix",
        ]
        if self.use_windows_auth:
            parts.append("Trusted_Connection=yes")
        else:
            parts.append(f"UID={self.sql_user}")
            parts.append(f"PWD={self.sql_password}")
        return ";".join(parts) + ";"

    def _connect_access(self):
        return pyodbc.connect(self._build_access_conn_str(), autocommit=True)

    def _connect_sql(self):
        return pyodbc.connect(self._build_sql_conn_str(), autocommit=False)

    def _table_exists_access(self, acc_cur, table_name):
        try:
            tables = {tr_upper(t.table_name) for t in acc_cur.tables(tableType="TABLE")}
            return tr_upper(table_name) in tables
        except Exception:
            return False

    def _table_exists_sql(self, sql_cur, table_name):
        sql = "SELECT 1 FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_SCHEMA = ? AND TABLE_NAME = ?"
        return sql_cur.execute(sql, (self.sql_schema, table_name)).fetchone() is not None

    def _get_access_columns(self, acc_cur, table_name):
        return [c.column_name for c in acc_cur.columns(table=table_name)]

    def _get_sql_columns(self, sql_cur, table_name):
        sql = """SELECT c.name AS column_name, c.is_identity, c.is_computed, t.name AS type_name
                 FROM sys.columns c
                 INNER JOIN sys.tables tb ON tb.object_id = c.object_id
                 INNER JOIN sys.schemas s ON s.schema_id = tb.schema_id
                 INNER JOIN sys.types t ON t.user_type_id = c.user_type_id
                 WHERE s.name = ? AND tb.name = ?
                 ORDER BY c.column_id"""
        rows = sql_cur.execute(sql, (self.sql_schema, table_name)).fetchall()
        return [{"name": r.column_name, "is_identity": bool(r.is_identity),
                 "is_computed": bool(r.is_computed),
                 "type_name": (r.type_name or "").lower()} for r in rows]

    def _get_identity_column(self, sql_columns):
        for c in sql_columns:
            if c["is_identity"]:
                return c["name"]
        return None

    def _problem_norm_set(self, table_name):
        raw = PROBLEM_COLUMNS.get(tr_upper(table_name), set())
        return {normalize_name(x) for x in raw}

    def _get_insertable_columns(self, table_name, access_cols, sql_columns):
        sql_ok, skipped_sql = [], []
        for c in sql_columns:
            if c["is_computed"] or c["type_name"] in ("timestamp", "rowversion"):
                skipped_sql.append(c["name"])
                continue
            sql_ok.append(c["name"])

        sql_map = {normalize_name(c): c for c in sql_ok}
        problem_norm = self._problem_norm_set(table_name)
        matched, excluded_access = [], []
        for ac in access_cols:
            norm = normalize_name(ac)
            if norm in problem_norm:
                excluded_access.append(ac)
            elif norm in sql_map:
                matched.append((ac, sql_map[norm]))
            else:
                excluded_access.append(ac)
        return matched, excluded_access, skipped_sql

    def _disable_triggers(self, sql_cur, table_name):
        sql_cur.execute(f"DISABLE TRIGGER ALL ON {qident(self.sql_schema)}.{qident(table_name)}")
        self.logger.log(f"[{table_name}] trigger'lar gecici olarak kapatildi")

    def _enable_triggers(self, sql_cur, table_name):
        sql_cur.execute(f"ENABLE TRIGGER ALL ON {qident(self.sql_schema)}.{qident(table_name)}")
        self.logger.log(f"[{table_name}] trigger'lar yeniden acildi")

    def _truncate_table(self, sql_cur, table_name):
        sql_cur.execute(f"TRUNCATE TABLE {qident(self.sql_schema)}.{qident(table_name)}")
        self.logger.log(f"[{table_name}] TRUNCATE TABLE uygulandi")

    def _count_access_rows(self, acc_cur, table_name):
        row = acc_cur.execute(f"SELECT COUNT(*) FROM {qident(table_name)}").fetchone()
        return int(row[0]) if row else 0

    def _count_sql_rows(self, sql_cur, table_name):
        row = sql_cur.execute(f"SELECT COUNT(*) FROM {qident(self.sql_schema)}.{qident(table_name)}").fetchone()
        return int(row[0]) if row else 0

    def _write_table_report(self, table_name, info):
        table_dir = self.report_dir / table_name
        table_dir.mkdir(parents=True, exist_ok=True)
        txt = table_dir / "report.txt"
        with txt.open("w", encoding="utf-8") as f:
            f.write(f"Tablo: {table_name}\n")
            for k, v in info.items():
                f.write(f"{k}: {v}\n")
        return txt

    def _save_summary(self):
        path = self.report_dir / "migration_summary.txt"
        with path.open("w", encoding="utf-8") as f:
            f.write("Access -> SQL Server Migration Summary\n")
            f.write("=" * 50 + "\n")
            f.write(f"Tarih: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
            f.write(f"Basarili tablolar: {self.summary['successful_tables']}/{self.summary['total_tables']}\n")
            f.write(f"Toplam eklenen kayit: {self.summary['inserted']}\n")
            f.write(f"Toplam hata: {self.summary['errors']}\n")
            if self.summary["skipped_tables"]:
                f.write("\nAtlanan tablolar:\n")
                for x in self.summary["skipped_tables"]:
                    f.write(f" - {x}\n")
            if self.summary["failed_tables"]:
                f.write("\nHatali tablolar:\n")
                for x in self.summary["failed_tables"]:
                    f.write(f" - {x}\n")
        return path

    def migrate_all(self):
        self.summary["total_tables"] = len(self.selected_tables)
        self.report_dir.mkdir(parents=True, exist_ok=True)
        self._emit_progress(status="RUNNING", total_tables=self.summary["total_tables"])

        self.logger.log("MIGRATION BASLATILIYOR")
        self.logger.log(f"Kaynak: {self.access_path}")
        self.logger.log(f"Hedef: {self.sql_server}\\{self.sql_database}")
        self.logger.log(f"SQL Driver: {self.sql_driver}")
        self.logger.log(f"Rapor klasoru: {self.report_dir}")
        self.logger.log("=" * 72)

        acc_conn = None
        sql_conn = None
        try:
            acc_conn = self._connect_access()
        except Exception as exc:
            raise RuntimeError(f"Access baglantisi kurulamadi.\nDetay: {exc}") from exc
        try:
            sql_conn = self._connect_sql()
        except Exception as exc:
            if acc_conn:
                acc_conn.close()
            raise RuntimeError(f"SQL Server baglantisi kurulamadi.\nDetay: {exc}") from exc

        acc_cur = acc_conn.cursor()
        sql_cur = sql_conn.cursor()

        try:
            for idx, table_name in enumerate(self.selected_tables):
                self._check_stop()
                self.logger.sep()
                self.logger.log(f"TABLO: {table_name}")
                self.logger.log("=" * 72)
                self._emit_progress(status="RUNNING", current_table=table_name,
                                    current_table_index=idx, processed=0, total_rows=0,
                                    inserted=0, errors=0, speed=0.0, elapsed=0.0)

                table_info = {"access_rows": 0, "sql_rows": 0, "inserted": 0, "errors": 0, "status": "UNKNOWN"}
                identity_on = False
                triggers_disabled = False

                try:
                    if not self._table_exists_access(acc_cur, table_name):
                        self.logger.log(f"[{table_name}] Access'te tablo bulunamadi, atlandi")
                        self.summary["skipped_tables"].append(table_name)
                        table_info["status"] = "SKIPPED_ACCESS"
                        self._write_table_report(table_name, table_info)
                        self._emit_progress(table_status={table_name: "SKIPPED"})
                        continue

                    if not self._table_exists_sql(sql_cur, table_name):
                        self.logger.log(f"[{table_name}] SQL Server'da tablo bulunamadi, atlandi")
                        self.summary["skipped_tables"].append(table_name)
                        table_info["status"] = "SKIPPED_SQL"
                        self._write_table_report(table_name, table_info)
                        self._emit_progress(table_status={table_name: "SKIPPED"})
                        continue

                    access_cols = self._get_access_columns(acc_cur, table_name)
                    sql_columns = self._get_sql_columns(sql_cur, table_name)
                    matched_cols, excluded_access_cols, skipped_sql_cols = self._get_insertable_columns(
                        table_name, access_cols, sql_columns)

                    self.logger.log(f"Kolon eslesmesi: {len(matched_cols)} | Access={len(access_cols)} | SQL={len(sql_columns)}")
                    if excluded_access_cols:
                        self.logger.log("Calistirilabilir olmayan kolonlar dislandi: " + ", ".join(excluded_access_cols[:40]))

                    if not matched_cols:
                        self.logger.log(f"[{table_name}] Ortak insert kolonu bulunamadi")
                        self.summary["failed_tables"].append(table_name)
                        self.summary["errors"] += 1
                        table_info["status"] = "FAILED_NO_COLS"
                        self._write_table_report(table_name, table_info)
                        self._emit_progress(table_status={table_name: "FAILED"})
                        continue

                    profile = TABLE_PROFILES.get(table_name.upper(), {"batch_size": 1000, "commit_every": 2})
                    batch_size = profile["batch_size"]
                    commit_every = profile["commit_every"]
                    access_total = self._count_access_rows(acc_cur, table_name)
                    table_info["access_rows"] = access_total
                    self.logger.log(f"Batch: size={batch_size}, commit={commit_every}, total={access_total}")

                    self._truncate_table(sql_cur, table_name)
                    self._disable_triggers(sql_cur, table_name)
                    triggers_disabled = True

                    identity_col = self._get_identity_column(sql_columns)
                    if identity_col:
                        sql_cur.execute(f"SET IDENTITY_INSERT {qident(self.sql_schema)}.{qident(table_name)} ON")
                        identity_on = True
                        self.logger.log(f"IDENTITY_INSERT acildi ({identity_col})")
                    sql_conn.commit()

                    src_cols = [qident(a) for a, _ in matched_cols]
                    dst_cols = [qident(b) for _, b in matched_cols]
                    select_sql = f"SELECT {', '.join(src_cols)} FROM {qident(table_name)}"
                    placeholders = ", ".join("?" for _ in dst_cols)
                    insert_sql = (f"INSERT INTO {qident(self.sql_schema)}.{qident(table_name)} WITH (TABLOCK) "
                                  f"({', '.join(dst_cols)}) VALUES ({placeholders})")

                    read_cur = acc_conn.cursor()
                    read_cur.execute(select_sql)
                    write_cur = sql_conn.cursor()
                    write_cur.fast_executemany = True

                    inserted = 0
                    errors = 0
                    processed = 0
                    batch_no = 0
                    start_ts = time.perf_counter()
                    last_log_ts = 0.0

                    while True:
                        self._check_stop()
                        rows = read_cur.fetchmany(batch_size)
                        if not rows:
                            break
                        prepared = [tuple(r) for r in rows]
                        try:
                            write_cur.executemany(insert_sql, prepared)
                            inserted += len(prepared)
                        except Exception as batch_exc:
                            try:
                                normal_sql = (f"INSERT INTO {qident(self.sql_schema)}.{qident(table_name)} "
                                              f"({', '.join(dst_cols)}) VALUES ({placeholders})")
                                write_cur.executemany(normal_sql, prepared)
                                inserted += len(prepared)
                            except Exception:
                                self.logger.log(f"Batch hata, tek tek deneniyor: {batch_exc}")
                                for row in prepared:
                                    self._check_stop()
                                    try:
                                        write_cur.execute(normal_sql, row)
                                        inserted += 1
                                    except Exception as row_exc:
                                        errors += 1
                                        if errors <= 10:
                                            self.logger.log(f"  Tekil hata #{errors}: {row_exc}")

                        processed += len(prepared)
                        batch_no += 1
                        if batch_no % commit_every == 0:
                            sql_conn.commit()

                        now_t = time.perf_counter()
                        elapsed = max(now_t - start_ts, 0.001)
                        speed = processed / elapsed
                        if (now_t - last_log_ts) >= 1.0 or processed >= access_total:
                            pct = (processed / access_total * 100.0) if access_total else 100.0
                            self.logger.log(f"Ilerleme: {processed}/{access_total} (%{pct:.1f}) | Yazilan={inserted} | Hata={errors} | {speed:.1f} satir/sn")
                            last_log_ts = now_t

                        self._emit_progress(status="RUNNING", current_table=table_name,
                                            current_table_index=idx, processed=processed,
                                            total_rows=access_total, inserted=inserted,
                                            errors=errors, speed=speed, elapsed=elapsed)

                    sql_conn.commit()
                    if identity_on:
                        sql_cur.execute(f"SET IDENTITY_INSERT {qident(self.sql_schema)}.{qident(table_name)} OFF")
                        identity_on = False
                    if triggers_disabled:
                        self._enable_triggers(sql_cur, table_name)
                        triggers_disabled = False
                    sql_conn.commit()

                    elapsed = max(time.perf_counter() - start_ts, 0.001)
                    self.logger.log(f"Aktarim bitti | {table_name} | Yazilan={inserted} | Hata={errors} | Sure={elapsed:.1f}s")

                    sql_count = self._count_sql_rows(sql_cur, table_name)
                    table_info["sql_rows"] = sql_count
                    table_info["inserted"] = inserted
                    table_info["errors"] = errors

                    if sql_count == access_total and errors == 0:
                        self.logger.log(f"Sayim dogrulandi | {table_name} | Access={access_total} | SQL={sql_count}")
                        self.summary["successful_tables"] += 1
                        self.summary["inserted"] += inserted
                        self.summary["errors"] += errors
                        table_info["status"] = "SUCCESS"
                        self._emit_progress(table_status={table_name: "SUCCESS"})
                    else:
                        self.logger.log(f"Sayim uyusmuyor | {table_name} | Access={access_total} | SQL={sql_count}")
                        self.summary["failed_tables"].append(table_name)
                        self.summary["inserted"] += inserted
                        self.summary["errors"] += errors
                        table_info["status"] = "ROWCOUNT_MISMATCH"
                        self._emit_progress(table_status={table_name: "MISMATCH"})
                    self._write_table_report(table_name, table_info)

                except InterruptedError:
                    self._safe_cleanup(sql_conn, sql_cur, table_name, identity_on, triggers_disabled)
                    self.logger.log("Islem durduruldu")
                    table_info["status"] = "STOPPED"
                    self._write_table_report(table_name, table_info)
                    self._emit_progress(status="STOPPED", table_status={table_name: "STOPPED"})
                    raise

                except Exception as exc:
                    self._safe_cleanup(sql_conn, sql_cur, table_name, identity_on, triggers_disabled)
                    self.logger.log(f"[{table_name}] Hata: {exc}")
                    self.summary["failed_tables"].append(table_name)
                    self.summary["errors"] += 1
                    table_info["status"] = f"FAILED: {exc}"
                    self._write_table_report(table_name, table_info)
                    self._emit_progress(table_status={table_name: "FAILED"})

            self.logger.sep()
            self.logger.log("MIGRATION TAMAMLANDI")
            self.logger.log("=" * 72)
            self.logger.log(f"Basarili tablolar: {self.summary['successful_tables']}/{self.summary['total_tables']}")
            self.logger.log(f"Toplam eklenen kayit: {self.summary['inserted']}")
            self.logger.log(f"Toplam hata: {self.summary['errors']}")
            summary_file = self._save_summary()
            self.logger.log(f"Ozet dosyasi: {summary_file}")
            if self.summary["failed_tables"]:
                self.logger.log("Sorunlu tablolar:")
                for t in self.summary["failed_tables"]:
                    self.logger.log(f"   - {t}")
            self._emit_progress(status="COMPLETED", processed=self.summary["inserted"], errors=self.summary["errors"])
            return True
        finally:
            for c in (acc_cur, sql_cur):
                try:
                    c.close()
                except Exception:
                    pass
            for conn in (acc_conn, sql_conn):
                try:
                    conn.close()
                except Exception:
                    pass

    def _safe_cleanup(self, sql_conn, sql_cur, table_name, identity_on, triggers_disabled):
        try:
            sql_conn.rollback()
        except Exception:
            pass
        try:
            if identity_on:
                sql_cur.execute(f"SET IDENTITY_INSERT {qident(self.sql_schema)}.{qident(table_name)} OFF")
        except Exception:
            pass
        try:
            if triggers_disabled:
                sql_cur.execute(f"ENABLE TRIGGER ALL ON {qident(self.sql_schema)}.{qident(table_name)}")
        except Exception:
            pass
        try:
            sql_conn.commit()
        except Exception:
            pass


# ============================================================================
# MODERN ILERLEME GOSTERGESI
# ============================================================================

class CircularGauge(tk.Canvas):
    def __init__(self, parent, size=140, **kw):
        super().__init__(parent, width=size, height=size, highlightthickness=0, **kw)
        self.size = size
        self.cx = size / 2
        self.cy = size / 2
        self.radius = size / 2 - 14
        self.lw = 12
        self._value = 0.0
        self._target = 0.0
        self._aid = None
        self.configure(bg=COLORS["bg_panel"])

    def set_value(self, value, animated=True):
        self._target = max(0.0, min(100.0, value))
        if animated:
            self._animate()
        else:
            self._value = self._target
            self._draw()

    def _animate(self):
        if self._aid:
            self.after_cancel(self._aid)
        diff = self._target - self._value
        if abs(diff) < 0.5:
            self._value = self._target
            self._draw()
            self._aid = None
            return
        step = diff * 0.6 + (1.5 if diff > 0 else -1.5)
        self._value = max(0.0, min(100.0, self._value + step))
        self._draw()
        self._aid = self.after(10, self._animate)

    def _draw(self):
        self.delete("all")
        r, cx, cy, lw = self.radius, self.cx, self.cy, self.lw
        self.create_arc(cx-r, cy-r, cx+r, cy+r, start=90, extent=360,
                        outline=COLORS["gauge_track"], width=lw, style="arc")
        if self._value > 0.1:
            ext = -self._value * 3.6
            col = lerp_color(COLORS["gauge_fill_start"], COLORS["gauge_fill_end"], self._value / 100.0)
            self.create_arc(cx-r, cy-r, cx+r, cy+r, start=90, extent=ext,
                            outline=lerp_color(col, COLORS["bg_panel"], 0.5), width=lw+6, style="arc")
            self.create_arc(cx-r, cy-r, cx+r, cy+r, start=90, extent=ext,
                            outline=col, width=lw, style="arc")
        self.create_text(cx, cy-8, text=f"%{self._value:.0f}", fill=COLORS["text_primary"],
                         font=("Segoe UI", 22, "bold"))
        self.create_text(cx, cy+18, text="TAMAMLANDI", fill=COLORS["text_dim"],
                         font=("Segoe UI", 8))


class ModernProgressBar(tk.Canvas):
    def __init__(self, parent, height=28, **kw):
        super().__init__(parent, height=height, highlightthickness=0, **kw)
        self.height = height
        self._value = 0.0
        self._target = 0.0
        self._aid = None
        self._label_text = ""
        self.configure(bg=COLORS["bg_panel"])
        self.bind("<Configure>", lambda e: self._draw())

    def set_progress(self, value, label="", animated=True):
        self._target = max(0.0, min(100.0, value))
        self._label_text = label
        if animated:
            self._animate()
        else:
            self._value = self._target
            self._draw()

    def _animate(self):
        if self._aid:
            self.after_cancel(self._aid)
        diff = self._target - self._value
        if abs(diff) < 0.5:
            self._value = self._target
            self._draw()
            self._aid = None
            return
        step = diff * 0.7 + (1.0 if diff > 0 else -1.0)
        self._value = max(0.0, min(100.0, self._value + step))
        self._draw()
        self._aid = self.after(8, self._animate)

    def _draw(self):
        self.delete("all")
        w = self.winfo_width()
        if w < 50:
            w = self.winfo_reqwidth() or 600
        h, pad = self.height, 4
        bar_y, bar_h = pad, h - pad * 2
        cr = bar_h / 2
        self.create_rectangle(pad, bar_y, w-pad, bar_y+bar_h, fill=COLORS["progress_bg"], outline="")
        fill_w = max(0, (w - pad*2) * (self._value / 100.0))
        if fill_w > 1:
            segs = max(1, int(fill_w / 4))
            for i in range(segs):
                t = i / max(segs - 1, 1)
                c = lerp_color(COLORS["accent_blue"], COLORS["accent_cyan"], t)
                x1 = pad + fill_w * i / segs
                x2 = pad + fill_w * (i+1) / segs
                self.create_rectangle(x1, bar_y+1, x2, bar_y+bar_h-1, fill=c, outline="")
        if self._label_text:
            self.create_text(w/2, h/2, text=self._label_text, fill=COLORS["text_primary"],
                             font=("Segoe UI", 9, "bold"))


class StatCard(tk.Frame):
    def __init__(self, parent, label, icon="", color=COLORS["accent_blue"], **kw):
        super().__init__(parent, bg=COLORS["bg_card"], padx=12, pady=8, **kw)
        self._color = color
        top = tk.Frame(self, bg=COLORS["bg_card"])
        top.pack(fill="x")
        tk.Label(top, text=icon, font=("Segoe UI", 10), bg=COLORS["bg_card"], fg=color).pack(side="left")
        tk.Label(top, text=label, font=("Segoe UI", 8), bg=COLORS["bg_card"], fg=COLORS["text_dim"]).pack(side="left", padx=(4,0))
        self.lbl_value = tk.Label(self, text="--", font=("Segoe UI", 18, "bold"),
                                  bg=COLORS["bg_card"], fg=COLORS["text_primary"])
        self.lbl_value.pack(fill="x", pady=(2, 0))

    def set_value(self, text, color=None):
        self.lbl_value.configure(text=text, fg=color or self._color)


class TableStatusBadge(tk.Frame):
    SCOLORS = {"PENDING": COLORS["idle"], "RUNNING": COLORS["accent_blue"],
               "SUCCESS": COLORS["success"], "FAILED": COLORS["error"],
               "SKIPPED": COLORS["warning"], "MISMATCH": COLORS["warning"],
               "STOPPED": COLORS["error"]}
    SLABELS = {"PENDING": "Bekliyor", "RUNNING": "Aktariliyor...",
               "SUCCESS": "Basarili", "FAILED": "Hatali",
               "SKIPPED": "Atlandi", "MISMATCH": "Uyusmazlik", "STOPPED": "Durduruldu"}
    SICONS = {"PENDING": "[-]", "RUNNING": "[>]", "SUCCESS": "[+]",
              "FAILED": "[X]", "SKIPPED": "[o]", "MISMATCH": "[!]", "STOPPED": "[#]"}

    def __init__(self, parent, table_name, **kw):
        super().__init__(parent, bg=COLORS["bg_card"], padx=10, pady=6, **kw)
        self.table_name = table_name
        self.lbl_icon = tk.Label(self, text="[-]", font=("Segoe UI", 11, "bold"),
                                 bg=COLORS["bg_card"], fg=COLORS["idle"])
        self.lbl_icon.pack(side="left")
        self.lbl_name = tk.Label(self, text=table_name, font=("Segoe UI", 9, "bold"),
                                 bg=COLORS["bg_card"], fg=COLORS["text_secondary"])
        self.lbl_name.pack(side="left", padx=(6, 0))
        self.lbl_status = tk.Label(self, text="Bekliyor", font=("Segoe UI", 8),
                                   bg=COLORS["bg_card"], fg=COLORS["idle"])
        self.lbl_status.pack(side="right")

    def set_status(self, status):
        color = self.SCOLORS.get(status, COLORS["idle"])
        self.lbl_icon.configure(text=self.SICONS.get(status, "?"), fg=color)
        self.lbl_status.configure(text=self.SLABELS.get(status, status.upper()), fg=color)
        self.lbl_name.configure(fg=COLORS["text_primary"])


class ProgressPanel(tk.Frame):
    def __init__(self, parent, **kw):
        super().__init__(parent, bg=COLORS["bg_panel"], padx=16, pady=16, **kw)

        top = tk.Frame(self, bg=COLORS["bg_panel"])
        top.pack(fill="x")

        gf = tk.Frame(top, bg=COLORS["bg_panel"])
        gf.pack(side="left", padx=(0, 20))
        self.gauge = CircularGauge(gf, size=140)
        self.gauge.pack()

        sg = tk.Frame(top, bg=COLORS["bg_panel"])
        sg.pack(side="left", fill="both", expand=True)
        self.stat_speed = StatCard(sg, "Hiz", ">>", COLORS["accent_cyan"])
        self.stat_speed.grid(row=0, column=0, padx=(0,8), pady=(0,8), sticky="nsew")
        self.stat_rows = StatCard(sg, "Satir", "#", COLORS["accent_blue"])
        self.stat_rows.grid(row=0, column=1, padx=(0,8), pady=(0,8), sticky="nsew")
        self.stat_errors = StatCard(sg, "Hata", "!!", COLORS["accent_red"])
        self.stat_errors.grid(row=0, column=2, pady=(0,8), sticky="nsew")
        self.stat_elapsed = StatCard(sg, "Sure", "T", COLORS["accent_magenta"])
        self.stat_elapsed.grid(row=1, column=0, padx=(0,8), sticky="nsew")
        self.stat_eta = StatCard(sg, "Kalan", "~", COLORS["accent_yellow"])
        self.stat_eta.grid(row=1, column=1, padx=(0,8), sticky="nsew")
        self.stat_tables = StatCard(sg, "Tablolar", "=", COLORS["accent_green"])
        self.stat_tables.grid(row=1, column=2, sticky="nsew")
        for i in range(3):
            sg.columnconfigure(i, weight=1)
        sg.rowconfigure(0, weight=1)
        sg.rowconfigure(1, weight=1)

        tbs = tk.Frame(self, bg=COLORS["bg_panel"])
        tbs.pack(fill="x", pady=(14, 0))
        self.lbl_current_table = tk.Label(tbs, text="Aktarim bekleniyor...",
                                          font=("Segoe UI", 10, "bold"),
                                          bg=COLORS["bg_panel"], fg=COLORS["text_dim"], anchor="w")
        self.lbl_current_table.pack(fill="x")
        self.table_progress = ModernProgressBar(tbs, height=24)
        self.table_progress.pack(fill="x", pady=(4, 0))

        bs = tk.LabelFrame(self, text=" Tablo Durumlari ", font=("Segoe UI", 9, "bold"),
                           bg=COLORS["bg_panel"], fg=COLORS["text_dim"], bd=1, relief="groove",
                           padx=8, pady=8)
        bs.pack(fill="x", pady=(14, 0))
        self.badge_container = tk.Frame(bs, bg=COLORS["bg_panel"])
        self.badge_container.pack(fill="x")
        self.badges = {}

    def init_badges(self, table_names):
        for w in self.badge_container.winfo_children():
            w.destroy()
        self.badges.clear()
        for i, name in enumerate(table_names):
            badge = TableStatusBadge(self.badge_container, name)
            r, c = divmod(i, 3)
            badge.grid(row=r, column=c, padx=(0, 8), pady=(0, 6), sticky="nsew")
            self.badges[name] = badge
        for c in range(3):
            self.badge_container.columnconfigure(c, weight=1)

    def update_from_event(self, evt):
        if evt.total_tables > 0:
            overall = (evt.current_table_index * 100.0) / evt.total_tables
            if evt.total_rows > 0:
                overall += (evt.processed / evt.total_rows * 100.0) / evt.total_tables
            table_pct = (evt.processed / evt.total_rows * 100.0) if evt.total_rows > 0 else 0
        else:
            overall = 0
            table_pct = 0

        self.gauge.set_value(overall)

        self.stat_speed.set_value(f"{evt.speed:.0f} satir/sn" if evt.speed > 0 else "--")
        self.stat_rows.set_value(f"{evt.processed:,} / {evt.total_rows:,}")
        self.stat_errors.set_value(str(evt.errors), color=COLORS["accent_red"] if evt.errors > 0 else None)

        es = int(evt.elapsed)
        self.stat_elapsed.set_value(self._fmt(es) if es > 0 else "00:00")

        if evt.speed > 0 and evt.total_rows > evt.processed:
            eta_s = int((evt.total_rows - evt.processed) / evt.speed)
            self.stat_eta.set_value(self._fmt(eta_s))
        else:
            self.stat_eta.set_value("--")

        self.stat_tables.set_value(f"{evt.current_table_index} / {evt.total_tables}")

        if evt.current_table:
            self.lbl_current_table.configure(text=f">> {evt.current_table}", fg=COLORS["accent_cyan"])
            self.table_progress.set_progress(table_pct, label=f"{evt.processed:,} / {evt.total_rows:,}  (%{table_pct:.1f})")

        for name, status in evt.table_status.items():
            if name in self.badges:
                self.badges[name].set_status(status)
        if evt.current_table and evt.status == "RUNNING" and evt.current_table in self.badges:
            self.badges[evt.current_table].set_status("RUNNING")

    def reset(self):
        self.gauge.set_value(0, animated=False)
        self.stat_speed.set_value("--")
        self.stat_rows.set_value("--")
        self.stat_errors.set_value("0")
        self.stat_elapsed.set_value("00:00")
        self.stat_eta.set_value("--")
        self.stat_tables.set_value("0")
        self.lbl_current_table.configure(text="Aktarim bekleniyor...", fg=COLORS["text_dim"])
        self.table_progress.set_progress(0, animated=False)
        for b in self.badges.values():
            b.set_status("PENDING")

    @staticmethod
    def _fmt(s):
        if s < 60:
            return f"{s}s"
        m, sec = divmod(s, 60)
        if m < 60:
            return f"{m:02d}:{sec:02d}"
        h, m2 = divmod(m, 60)
        return f"{h}:{m2:02d}:{sec:02d}"


# ============================================================================
# ANA UYGULAMA
# ============================================================================

class App:
    def __init__(self, root):
        self.root = root
        self.root.title(APP_TITLE)
        self.root.geometry("1100x900")
        self.root.minsize(1000, 800)
        self.root.configure(bg=COLORS["bg_dark"])

        self.log_queue = queue.Queue()
        self.progress_queue = queue.Queue()
        self.logger = MigrationLogger(self.log_queue)
        self.worker = None
        self.stop_event = threading.Event()
        self.last_report_dir = None
        self._progress_state = ProgressEvent()

        self._build_ui()
        self._load_drivers()
        self._poll_queues()

    def _build_ui(self):
        pad = {"padx": 8, "pady": 4}

        # --- Baglanti Paneli ---
        top = tk.LabelFrame(self.root, text="  Baglanti ve Ayarlar  ",
                            font=("Segoe UI", 10, "bold"),
                            bg=COLORS["bg_panel"], fg=COLORS["accent_blue"], bd=1, relief="groove")
        top.pack(fill="x", padx=12, pady=(12, 6))

        self.var_access_path = tk.StringVar()
        self.var_access_password = tk.StringVar()
        self.var_sql_server = tk.StringVar(value=r".\SQLEXPRESS")
        self.var_sql_db = tk.StringVar(value="movedb")
        self.var_schema = tk.StringVar(value="dbo")
        self.var_driver = tk.StringVar(value="ODBC Driver 17 for SQL Server")
        self.var_win_auth = tk.BooleanVar(value=True)
        self.var_sql_user = tk.StringVar()
        self.var_sql_pass = tk.StringVar()

        eo = dict(bg=COLORS["bg_input"], fg=COLORS["text_primary"],
                  insertbackground=COLORS["text_primary"],
                  selectbackground=COLORS["accent_blue"], selectforeground=COLORS["bg_dark"],
                  font=("Segoe UI", 9), relief="flat", bd=4)
        lo = dict(bg=COLORS["bg_panel"], fg=COLORS["text_secondary"], font=("Segoe UI", 9))

        tk.Label(top, text="Access dosyasi", **lo).grid(row=0, column=0, sticky="w", **pad)
        tk.Entry(top, textvariable=self.var_access_path, width=90, **eo).grid(row=0, column=1, sticky="we", **pad)
        tk.Button(top, text="Sec...", command=self._pick_access,
                  bg=COLORS["bg_card"], fg=COLORS["text_primary"],
                  activebackground=COLORS["accent_blue"], activeforeground="white",
                  font=("Segoe UI", 9), relief="flat", bd=0, padx=10, pady=3).grid(row=0, column=2, **pad)

        tk.Label(top, text="Access parola", **lo).grid(row=1, column=0, sticky="w", **pad)
        tk.Entry(top, textvariable=self.var_access_password, show="*", width=28, **eo).grid(row=1, column=1, sticky="w", **pad)

        tk.Label(top, text="SQL Server", **lo).grid(row=2, column=0, sticky="w", **pad)
        tk.Entry(top, textvariable=self.var_sql_server, width=28, **eo).grid(row=2, column=1, sticky="w", **pad)

        tk.Label(top, text="Veritabani", **lo).grid(row=3, column=0, sticky="w", **pad)
        tk.Entry(top, textvariable=self.var_sql_db, width=28, **eo).grid(row=3, column=1, sticky="w", **pad)

        tk.Label(top, text="Schema", **lo).grid(row=4, column=0, sticky="w", **pad)
        tk.Entry(top, textvariable=self.var_schema, width=28, **eo).grid(row=4, column=1, sticky="w", **pad)

        tk.Label(top, text="ODBC Driver", **lo).grid(row=5, column=0, sticky="w", **pad)
        self.cmb_driver = ttk.Combobox(top, textvariable=self.var_driver, state="readonly", width=36)
        self.cmb_driver.grid(row=5, column=1, sticky="w", **pad)

        tk.Checkbutton(top, text="Windows Authentication kullan",
                       variable=self.var_win_auth, command=self._toggle_auth_fields,
                       bg=COLORS["bg_panel"], fg=COLORS["text_secondary"],
                       selectcolor=COLORS["bg_input"], activebackground=COLORS["bg_panel"],
                       activeforeground=COLORS["text_primary"], font=("Segoe UI", 9)).grid(row=6, column=1, sticky="w", **pad)

        tk.Label(top, text="SQL kullanici", **lo).grid(row=7, column=0, sticky="w", **pad)
        self.ent_sql_user = tk.Entry(top, textvariable=self.var_sql_user, width=28, **eo)
        self.ent_sql_user.grid(row=7, column=1, sticky="w", **pad)

        tk.Label(top, text="SQL parola", **lo).grid(row=8, column=0, sticky="w", **pad)
        self.ent_sql_pass = tk.Entry(top, textvariable=self.var_sql_pass, show="*", width=28, **eo)
        self.ent_sql_pass.grid(row=8, column=1, sticky="w", **pad)

        top.columnconfigure(1, weight=1)

        # --- Tablo Secimi ---
        mid = tk.LabelFrame(self.root, text="  Aktarilacak Tablolar  ",
                            font=("Segoe UI", 10, "bold"),
                            bg=COLORS["bg_panel"], fg=COLORS["accent_blue"], bd=1, relief="groove")
        mid.pack(fill="x", padx=12, pady=6)

        btns = tk.Frame(mid, bg=COLORS["bg_panel"])
        btns.pack(fill="x", padx=8, pady=8)
        bs = dict(bg=COLORS["bg_card"], fg=COLORS["text_primary"],
                  activebackground=COLORS["accent_blue"], activeforeground="white",
                  font=("Segoe UI", 9), relief="flat", bd=0, padx=12, pady=4)
        tk.Button(btns, text="Tumunu Sec", command=self._select_all_tables, **bs).pack(side="left", padx=(0, 6))
        tk.Button(btns, text="Tumunu Kaldir", command=self._clear_all_tables, **bs).pack(side="left")

        self.table_vars = {}
        grid = tk.Frame(mid, bg=COLORS["bg_panel"])
        grid.pack(fill="x", padx=8, pady=(0, 8))
        cbo = dict(bg=COLORS["bg_panel"], fg=COLORS["text_secondary"],
                   selectcolor=COLORS["bg_input"], activebackground=COLORS["bg_panel"],
                   activeforeground=COLORS["text_primary"], font=("Segoe UI", 9))
        for i, tn in enumerate(DEFAULT_TABLES):
            var = tk.BooleanVar(value=tn in ("SIPARISLER", "SIPAYRINTI", "MUSTERILER"))
            self.table_vars[tn] = var
            r, c = divmod(i, 3)
            tk.Checkbutton(grid, text=tn, variable=var, **cbo).grid(row=r, column=c, sticky="w", padx=8, pady=4)

        # --- Aksiyon Butonlari ---
        actions = tk.Frame(self.root, bg=COLORS["bg_dark"])
        actions.pack(fill="x", padx=12, pady=6)
        self.btn_start = tk.Button(actions, text="  BASLAT  ", command=self.start_migration,
                                   bg=COLORS["accent_green"], fg=COLORS["bg_dark"],
                                   activebackground="#b9e87c", font=("Segoe UI", 11, "bold"),
                                   relief="flat", bd=0, padx=20, pady=8, cursor="hand2")
        self.btn_start.pack(side="left")
        self.btn_stop = tk.Button(actions, text="  DURDUR  ", command=self.stop_migration,
                                  bg=COLORS["accent_red"], fg="white",
                                  activebackground="#ff9aaf", font=("Segoe UI", 11, "bold"),
                                  relief="flat", bd=0, padx=20, pady=8, state="disabled", cursor="hand2")
        self.btn_stop.pack(side="left", padx=(8, 0))
        tk.Button(actions, text="Rapor Klasoru", command=self.open_report_dir,
                  bg=COLORS["bg_card"], fg=COLORS["text_primary"],
                  activebackground=COLORS["accent_blue"], font=("Segoe UI", 9),
                  relief="flat", bd=0, padx=12, pady=8, cursor="hand2").pack(side="right")

        # --- Modern Ilerleme Gostergesi ---
        self.progress_panel = ProgressPanel(self.root)
        self.progress_panel.pack(fill="x", padx=12, pady=6)

        # --- Log Paneli ---
        lf = tk.LabelFrame(self.root, text="  Canli Log  ",
                           font=("Segoe UI", 10, "bold"),
                           bg=COLORS["bg_panel"], fg=COLORS["accent_blue"], bd=1, relief="groove")
        lf.pack(fill="both", expand=True, padx=12, pady=(6, 12))
        self.txt_log = tk.Text(lf, wrap="word", height=12, bg=COLORS["bg_dark"],
                               fg=COLORS["text_secondary"], insertbackground=COLORS["text_primary"],
                               font=("Consolas", 9), relief="flat", bd=6,
                               selectbackground=COLORS["accent_blue"], selectforeground=COLORS["bg_dark"])
        self.txt_log.pack(side="left", fill="both", expand=True)
        self.txt_log.tag_configure("log", foreground=COLORS["text_secondary"])
        self.txt_log.tag_configure("success", foreground=COLORS["success"])
        self.txt_log.tag_configure("error", foreground=COLORS["error"])
        self.txt_log.tag_configure("warning", foreground=COLORS["warning"])
        self.txt_log.tag_configure("info", foreground=COLORS["accent_cyan"])
        yscroll = ttk.Scrollbar(lf, orient="vertical", command=self.txt_log.yview)
        yscroll.pack(side="right", fill="y")
        self.txt_log.configure(yscrollcommand=yscroll.set)
        self._toggle_auth_fields()

    def _load_drivers(self):
        installed = set()
        try:
            installed = set(pyodbc.drivers())
        except Exception:
            pass
        drivers = [d for d in SQL_DRIVERS if d in installed] or SQL_DRIVERS
        self.cmb_driver["values"] = drivers
        if self.var_driver.get() not in drivers:
            self.var_driver.set(drivers[0])

    def _toggle_auth_fields(self):
        st = "disabled" if self.var_win_auth.get() else "normal"
        self.ent_sql_user.configure(state=st)
        self.ent_sql_pass.configure(state=st)

    def _pick_access(self):
        path = filedialog.askopenfilename(title="Access dosyasi sec",
                                          filetypes=[("Access Database", "*.mdb *.accdb"), ("All", "*.*")])
        if path:
            self.var_access_path.set(path)
            self._log_ui(f"Secilen dosya: {path}", "info")

    def _select_all_tables(self):
        for v in self.table_vars.values():
            v.set(True)

    def _clear_all_tables(self):
        for v in self.table_vars.values():
            v.set(False)

    def _poll_queues(self):
        try:
            while True:
                kind, msg = self.log_queue.get_nowait()
                tag = "log"
                if "dogrulandi" in msg.lower() or "bitti" in msg.lower() or "success" in msg.lower():
                    tag = "success"
                elif "hata" in msg.lower() or "failed" in msg.lower():
                    tag = "error"
                elif "uyusmuyor" in msg.lower() or "dislandi" in msg.lower():
                    tag = "warning"
                elif "ilerleme" in msg.lower() or "baslatil" in msg.lower():
                    tag = "info"
                self._log_ui(msg, tag)
        except queue.Empty:
            pass
        try:
            while True:
                kind, data = self.progress_queue.get_nowait()
                for k, v in data.items():
                    if hasattr(self._progress_state, k):
                        setattr(self._progress_state, k, v)
                self.progress_panel.update_from_event(self._progress_state)
        except queue.Empty:
            pass
        self.root.after(30, self._poll_queues)

    def _log_ui(self, msg, tag="log"):
        self.txt_log.insert("end", msg + "\n", tag)
        self.txt_log.see("end")

    def _validate(self):
        if not self.var_access_path.get().strip():
            messagebox.showwarning("Eksik", "Access dosyasi secilmedi.")
            return False
        if not Path(self.var_access_path.get().strip()).exists():
            messagebox.showwarning("Dosya yok", "Secilen Access dosyasi bulunamadi.")
            return False
        if not self.var_sql_server.get().strip():
            messagebox.showwarning("Eksik", "SQL Server alani bos.")
            return False
        if not self.var_sql_db.get().strip():
            messagebox.showwarning("Eksik", "Veritabani alani bos.")
            return False
        selected = [t for t, v in self.table_vars.items() if v.get()]
        if not selected:
            messagebox.showwarning("Eksik", "En az bir tablo secin.")
            return False
        if not self.var_win_auth.get() and not self.var_sql_user.get().strip():
            messagebox.showwarning("Eksik", "SQL kullanici bos.")
            return False
        return True

    def start_migration(self):
        if self.worker and self.worker.is_alive():
            messagebox.showinfo("Bilgi", "Migration zaten calisiyor.")
            return
        if not self._validate():
            return
        self.stop_event.clear()
        self.btn_start.configure(state="disabled", bg=COLORS["idle"])
        self.btn_stop.configure(state="normal")

        selected_tables = [t for t, v in self.table_vars.items() if v.get()]
        self._progress_state = ProgressEvent()
        self._progress_state.total_tables = len(selected_tables)
        self.progress_panel.reset()
        self.progress_panel.init_badges(selected_tables)

        report_dir = Path.cwd() / f"migration_reports_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        self.last_report_dir = report_dir

        migrator = AccessToSQLMigrator(
            logger=self.logger, progress_queue=self.progress_queue,
            access_path=self.var_access_path.get().strip(),
            access_password=self.var_access_password.get(),
            sql_server=self.var_sql_server.get().strip(),
            sql_database=self.var_sql_db.get().strip(),
            sql_schema=self.var_schema.get().strip() or "dbo",
            sql_driver=self.var_driver.get().strip(),
            use_windows_auth=self.var_win_auth.get(),
            sql_user=self.var_sql_user.get().strip(),
            sql_password=self.var_sql_pass.get(),
            selected_tables=selected_tables,
            report_dir=report_dir, stop_event=self.stop_event)

        def _run():
            try:
                success = migrator.migrate_all()
                self.root.after(0, lambda: messagebox.showinfo("Bitti",
                    "Migration tamamlandi." if success else "Migration tamamlanamadi."))
            except InterruptedError:
                self.root.after(0, lambda: messagebox.showinfo("Durduruldu",
                    "Islem kullanici tarafindan durduruldu."))
            except Exception as exc:
                t = str(exc)
                self.root.after(0, lambda msg=t: messagebox.showerror("Hata", f"Kritik hata:\n{msg}"))
            finally:
                self.root.after(0, self._on_worker_finished)

        self.worker = threading.Thread(target=_run, daemon=True)
        self.worker.start()

    def stop_migration(self):
        if self.worker and self.worker.is_alive():
            self.stop_event.set()
            self._log_ui(f"[{now_str()}] Durdurma istendi...", "error")

    def _on_worker_finished(self):
        self.btn_start.configure(state="normal", bg=COLORS["accent_green"])
        self.btn_stop.configure(state="disabled")

    def open_report_dir(self):
        if not self.last_report_dir or not Path(self.last_report_dir).exists():
            messagebox.showinfo("Bilgi", "Henuz rapor klasoru yok.")
            return
        try:
            os.startfile(str(self.last_report_dir))
        except Exception:
            messagebox.showinfo("Rapor klasoru", str(self.last_report_dir))


def main():
    root = tk.Tk()
    style = ttk.Style()
    try:
        style.theme_use("vista")
    except Exception:
        pass
    style.configure("TCombobox", fieldbackground=COLORS["bg_input"], background=COLORS["bg_card"])
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
