from __future__ import annotations
# ui/smart_dashboard_integrated.py
# Smart Üretim Dashboard - v5.11 (ORIJINAL KOLON ISIMLERI)

import tkinter as tk
from tkinter import messagebox
import tkinter.ttk as ttk
from datetime import datetime, timedelta
import logging
import os
import time
from functools import partial
from threading import Thread
import importlib
from ui.ui_helpers import fmt_date
from ui.date_widgets import create_tr_date_widget, open_date_dropdown
from core.dashboard_perf import record_dashboard_query
from core.dashboard_shared_cache import get_dashboard_cache, set_dashboard_cache, get_or_compute_dashboard_cache

try:
    from tkcalendar import DateEntry
    HAS_CALENDAR = True
except ImportError:
    HAS_CALENDAR = False
    DateEntry = None

WORKDAY_START_HOUR = 8
WORKDAY_START_MINUTE = 0
WORKDAY_END_HOUR = 17
WORKDAY_END_MINUTE = 30
WORKDAY_BREAK_HOURS = 1.5
WORKDAY_GROSS_HOURS = 9.5
WORKING_HOURS_PER_DAY = 8
WORKDAY_HOUR_BUCKETS = tuple(range(8, 18))
WAITING_DATA_START_DATE = "2026-01-01"

logger = logging.getLogger("smart_dashboard")


def _sql_name(name: str, alias: str = "") -> str:
    return f"{alias}.{name}" if alias else name


def _looks_datetime_col(name: str) -> bool:
    upper = str(name or "").upper()
    return upper.endswith("_TARIH") or upper.endswith("_TARIHI") or upper.endswith("_DT") or upper.endswith("DT")


def _find_column_case(columns: set[str], name: str) -> str | None:
    """Kolon adını case-insensitive bulur; SQL'de gerçek kolon adını döndürür."""
    target = str(name or "").upper()
    for col in columns or set():
        if str(col).upper() == target:
            return str(col)
    return None


def _quote_col(name: str, alias: str = "") -> str:
    safe = str(name or "").strip().replace("]", "]]")
    quoted = f"[{safe}]"
    return f"{alias}.{quoted}" if alias else quoted


def _fast_datetime_expr_from_columns(columns: set[str], candidates: tuple[str, ...], alias: str = "") -> str:
    """
    Hız modu: _Tarih / _DT gibi gerçek tarih kolonlarını önce kullanır.
    Kolon var ama boşsa eski ham metin tarih kolonlarından fallback yapar.
    """
    direct_cols = []
    fallback_parts = []
    for cand in candidates:
        col = _find_column_case(columns, cand)
        if col and _looks_datetime_col(col):
            direct_cols.append(_sql_name(col, alias))
        elif col:
            ref = _sql_name(col, alias)
            fallback_parts.append(
                "TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL("
                + ref
                + ", '') AS NVARCHAR(50)))), ''), 104)"
            )
            fallback_parts.append(
                "TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL("
                + ref
                + ", '') AS NVARCHAR(50)))), ''), 120)"
            )

    parts = []
    seen = set()
    for part in direct_cols + fallback_parts:
        if part in seen:
            continue
        seen.add(part)
        parts.append(part)

    if parts:
        return parts[0] if len(parts) == 1 else "COALESCE(" + ", ".join(parts) + ")"

    return "NULL"


def _build_datetime_expr_from_columns(columns: set[str], candidates: tuple[str, ...], alias: str = "") -> str:
    existing = [c for c in candidates if c in columns]
    if not existing:
        return "NULL"
    parts = []
    for col in existing:
        ref = _sql_name(col, alias)
        if _looks_datetime_col(col):
            parts.append(ref)
        parts.append(
            "TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL("
            + ref
            + ", '') AS NVARCHAR(50)))), ''), 104)"
        )
        parts.append(
            "TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL("
            + ref
            + ", '') AS NVARCHAR(50)))), ''), 120)"
        )
    deduped = []
    seen = set()
    for part in parts:
        if part in seen:
            continue
        seen.add(part)
        deduped.append(part)
    return deduped[0] if len(deduped) == 1 else f"COALESCE({', '.join(deduped)})"


def _build_text_expr_from_columns(columns: set[str], candidates: tuple[str, ...], alias: str = "") -> str:
    existing = [_find_column_case(columns, c) for c in candidates]
    existing = [c for c in existing if c]
    if not existing:
        return "CAST('' AS NVARCHAR(50))"
    refs = [_sql_name(c, alias) for c in existing]
    return refs[0] if len(refs) == 1 else f"COALESCE({', '.join(refs)})"


def _build_numeric_expr_from_columns(columns: set[str], candidates: tuple[str, ...], alias: str = "") -> str:
    existing = [_find_column_case(columns, c) for c in candidates]
    existing = [c for c in existing if c]
    if not existing:
        return "0"

    parts = []
    for col in existing:
        ref = _sql_name(col, alias)
        parts.append(f"TRY_CONVERT(DECIMAL(18, 4), {ref})")
        parts.append(
            "TRY_CONVERT(DECIMAL(18, 4), NULLIF(LTRIM(RTRIM(CAST("
            + ref
            + " AS NVARCHAR(50)))), ''))"
        )

    deduped = []
    seen = set()
    for part in parts:
        if part in seen:
            continue
        seen.add(part)
        deduped.append(part)
    return f"COALESCE({', '.join(deduped)}, 0)"


def _nullify_fake_date_expr(expr: str) -> str:
    return (
        "(CASE "
        f"WHEN {expr} IS NULL THEN NULL "
        f"WHEN TRY_CONVERT(DATE, {expr}) = '1900-01-01' THEN NULL "
        f"WHEN {expr} < '1900-01-02' THEN NULL "
        f"ELSE {expr} END)"
    )


class SmartDashboard(tk.Toplevel):
    _mds_has_own_close = True
    REFRESH_INTERVAL = 60000
    CACHE_TTL_SECONDS = 180
    LARGE_RANGE_DAYS = 60
    VERY_LARGE_RANGE_DAYS = 60
    SHARED_STAGE_CACHE_TTL = 300
    SHARED_WAITING_CACHE_TTL = 300
    TOTAL_M2_EXPR = "ISNULL(TOPLAMM2, ISNULL(M2, 0))"
    TOTAL_ADET_EXPR = "ISNULL(KAPAKADET, ISNULL(ADET, 0))"
    KARGO_MUSTERI_EXPR = "UPPER(LTRIM(RTRIM(ISNULL(MUSTERI,'')))) LIKE '%ANGEL DICHEV%'"
    # Oturum boyunca tüm dashboard örnekleri arasında paylaşılan şema önbelleği
    _CLASS_SCHEMA_CACHE: set | None = None
    SIPARIS_TARIH_EXPR = (
        "COALESCE(SIPARISTARIHI_Tarih, "
        "TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL(SIPARISTARIHI,'') AS NVARCHAR(50)))), ''), 104), "
        "TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL(SIPARISTARIHI,'') AS NVARCHAR(50)))), ''), 120))"
    )
    ONAY_DATE_EXPR = _nullify_fake_date_expr(
        "COALESCE("
        "ONAY_DT, "
        "TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL(ONAYTARIHI,'') AS NVARCHAR(50)))), ''), 104), "
        "TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL(ONAYTARIHI,'') AS NVARCHAR(50)))), ''), 120)"
        ")"
    )
    ONAY_VAR_EXPR = (
        "("
        "UPPER(LTRIM(RTRIM(CAST(ISNULL(ONAY,'') AS NVARCHAR(50))))) IN ('ONAYLANDI', 'TAMAM', 'ONAY', '1', 'EVET') "
        f"OR {ONAY_DATE_EXPR} IS NOT NULL"
        ")"
    )
    ONAY_EFFECTIVE_DATE_EXPR = (
        "COALESCE("
        f"{ONAY_DATE_EXPR}, "
        "CASE WHEN UPPER(LTRIM(RTRIM(CAST(ISNULL(ONAY,'') AS NVARCHAR(50))))) IN ('ONAYLANDI', 'TAMAM', 'ONAY', '1', 'EVET') "
        f"THEN {SIPARIS_TARIH_EXPR} END"
        ")"
    )

    def __init__(self, parent, db_manager):
        super().__init__(parent)
        # Açılış flash'ını engelle: pencere layout/zoom hazır olana kadar gizli kalsın.
        try:
            self.withdraw()
        except Exception:
            pass
        self.title("MODEKS SMART ÜRETİM DASHBOARD")
        self.resizable(True, True)

        self.db_manager = db_manager
        self.cards = {}
        self.waiting_cards = {}
        self.stage_stat_labels = {}
        self.smart_labels = {}
        self.smart_recommendation_labels = []
        self.current_stage_filter = None
        self._latest_snapshot = None
        self._analysis_window = None
        self._stage_stats_window = None
        self.after_id = None
        self._date_change_after_id = None
        self._refresh_after_id = None
        self._refresh_token = 0
        self._refresh_in_progress = False
        self._refresh_pending = False
        self._is_closing = False
        self._snapshot_cache = {}
        self._suspend_date_auto_refresh = False

        # ORIJINAL KOLON ISIMLERI (küçük harfli _tarih)
        self.stages = [
            {"n": "ONAY", "l": "Onay", "full": "Onaylanan Siparişler", "f": "ONAY", "d": "ONAY_DT", "d_fallback": True, "c": "#10b981", "i": "✓", "wait_key": "WAIT_ONAY", "kargo": "KARGO", "show_fab": True, "show_freight": True},
            {"n": "KESIM", "l": "Kesim", "full": "Kesim Yapılan", "f": "KESIM", "d": "KESIM_Tarih", "c": "#3b82f6", "i": "✂", "wait_key": "WAIT_KESIM", "show_fab": False},
            {"n": "ETIKET", "l": "Etiket", "full": "Etiketlenen", "f": "ETIKETTARIH", "d": "ETIKETTARIH_Tarih", "c": "#8b5cf6", "i": "🏷", "wait_key": "WAIT_ETIKET", "show_fab": False},
            {"n": "MEMBRAN", "l": "Membran", "full": "Preslenen (Membran)", "f": "MEMBRAN", "d": "MEMBRAN_Tarih", "c": "#f59e0b", "i": "⚙", "wait_key": "WAIT_MEMBRAN", "show_fab": False},
            {"n": "PAKET", "l": "Paket", "full": "Paketlenen", "f": "PAKETLEME", "d": "PAKETLEME_Tarih", "c": "#06b6d4", "i": "📦", "wait_key": "WAIT_PAKET", "fab": "FABRIKA_PAKET", "kargo": "KARGO", "show_fab": True},
            {"n": "SEVK", "l": "Sevk", "full": "Sevk Edilen", "f": "SEVKTARIHI", "d": "SEVKTARIHI_Tarih", "c": "#14b8a6", "i": "🚚", "wait_key": "WAIT_SEVK", "fab": "FABRIKA_SEVK", "kargo": "KARGO", "show_fab": True, "show_freight": True},
        ]

        self.waiting_defs = {
            "WAIT_ONAY": {"l": "Onay Bekleyenler", "f": "ONAY", "c": "#4ade80", "i": "⏳"},
            "WAIT_KESIM": {"l": "Kesim Bekleyenler", "f": "KESIM", "c": "#60a5fa", "i": "⏳"},
            "WAIT_ETIKET": {"l": "Etiket Bekleyenler", "f": "ETIKETTARIH", "c": "#a78bfa", "i": "⏳"},
            "WAIT_MEMBRAN": {"l": "Membran Bekleyenler", "f": "MEMBRAN", "c": "#facc15", "i": "⏳"},
            "WAIT_PAKET": {"l": "Paket Bekleyenler", "f": "PAKETLEME", "c": "#22d3ee", "i": "⏳"},
            "WAIT_SEVK": {"l": "Sevk Bekleyenler", "f": "SEVKTARIHI", "c": "#2dd4bf", "i": "⏳"},
        }

        self.transient(parent)
        self.protocol("WM_DELETE_WINDOW", self.on_closing)

        self._create_layout()

        logger.info("Smart Dashboard başlatıldı")
        self._set_this_month(refresh=False)
        self._schedule_refresh(2000)
        self._show_no_flash_on_open()

    def _show_no_flash_on_open(self):
        """Pencereyi tek hamlede zoomed gösterir; RDP'deki beyaz/siyah flash'ı azaltır."""
        def _apply():
            try:
                self.update_idletasks()
            except Exception:
                pass
            applied = False
            try:
                self.state("zoomed")
                applied = True
            except Exception:
                try:
                    self.wm_state("zoomed")
                    applied = True
                except Exception:
                    applied = False
            if not applied:
                try:
                    sw = max(int(self.winfo_screenwidth() or 0), 1200)
                    sh = max(int(self.winfo_screenheight() or 0), 760)
                    self.geometry(f"{sw}x{sh}+0+0")
                except Exception:
                    try:
                        self.geometry("1366x768+0+0")
                    except Exception:
                        pass
            try:
                self.deiconify()
            except Exception:
                pass
            try:
                self.lift()
            except Exception:
                pass
            try:
                self.focus_force()
            except Exception:
                pass

        try:
            self.after_idle(_apply)
        except Exception:
            _apply()

    def _perf_log(self, event, query_name, elapsed_ms=0.0, status="ok", note=""):
        record_dashboard_query("smart_dashboard", event, query_name, elapsed_ms, status, note)

    def _time_call(self, query_name, func, *args, **kwargs):
        import time
        started = time.perf_counter()
        try:
            result = func(*args, **kwargs)
            self._perf_log("query", query_name, (time.perf_counter() - started) * 1000.0, "ok")
            return result
        except Exception as exc:
            self._perf_log("query", query_name, (time.perf_counter() - started) * 1000.0, "error", str(exc))
            raise

    def _current_workday_net_hours(self, now=None):
        """08:00-17:30 aralığını 1,5 saat mola düşerek net 8 saate ölçekler."""
        now = now or datetime.now()
        start = now.replace(hour=WORKDAY_START_HOUR, minute=WORKDAY_START_MINUTE, second=0, microsecond=0)
        end = now.replace(hour=WORKDAY_END_HOUR, minute=WORKDAY_END_MINUTE, second=0, microsecond=0)
        if now <= start:
            return 0.0
        if now >= end:
            return float(WORKING_HOURS_PER_DAY)
        elapsed_gross = (now - start).total_seconds() / 3600.0
        net_ratio = WORKING_HOURS_PER_DAY / max(WORKDAY_GROSS_HOURS, 0.1)
        return max(0.0, min(float(WORKING_HOURS_PER_DAY), elapsed_gross * net_ratio))

    def _work_hours_for_active_days(self, active_days, has_today, now=None):
        active_days = max(0, int(active_days or 0))
        if active_days <= 0:
            return 0.0
        if not has_today:
            return active_days * float(WORKING_HOURS_PER_DAY)
        past_days = max(0, active_days - 1)
        return (past_days * float(WORKING_HOURS_PER_DAY)) + self._current_workday_net_hours(now)

    def _hour_bucket_label(self, hour):
        return "17-17:30" if int(hour) == 17 else f"{int(hour):02d}-{int(hour) + 1:02d}"

    def _hour_bucket_gross_hours(self, hour):
        return 0.5 if int(hour) == 17 else 1.0

    def _hour_bucket_net_hours_for_active_days(self, hour, active_days, has_today, now=None):
        active_days = max(0, int(active_days or 0))
        if active_days <= 0:
            return 0.0

        gross_hours = self._hour_bucket_gross_hours(hour)
        full_net_hours = gross_hours * (WORKING_HOURS_PER_DAY / max(WORKDAY_GROSS_HOURS, 0.1))
        if not has_today:
            return active_days * full_net_hours

        now = now or datetime.now()
        day_start = now.replace(hour=WORKDAY_START_HOUR, minute=WORKDAY_START_MINUTE, second=0, microsecond=0)
        bucket_start = day_start.replace(hour=int(hour), minute=0)
        today_elapsed = max(0.0, min((now - bucket_start).total_seconds() / 3600.0, gross_hours))
        today_net_hours = today_elapsed * (WORKING_HOURS_PER_DAY / max(WORKDAY_GROSS_HOURS, 0.1))
        past_days = max(0, active_days - 1)
        return (past_days * full_net_hours) + today_net_hours

    def _as_date(self, value):
        return value.date() if hasattr(value, "date") else value

    def _shared_query_key(self, group: str, st, en):
        live_bucket = ""
        today = datetime.now().date()
        if group == "stage_stats" and self._as_date(st) <= today <= self._as_date(en):
            live_bucket = f"live-{int(self._current_workday_net_hours() * 60)}"
        return (
            "dashboard_shared_v28_live_workhours",
            group,
            st.strftime("%Y-%m-%d"),
            en.strftime("%Y-%m-%d"),
            live_bucket,
        )

    def _teslime_hazir_cutoff_sql(self) -> str:
        try:
            gun = max(1, int(os.getenv("MODEKS_TESLIME_HAZIR_GUN", "90")))
        except Exception:
            gun = 90
        return (datetime.today() - timedelta(days=gun)).strftime("%Y-%m-%d")

    def _waiting_range_date_expr(self, key, siparis_tarih_expr=None):
        if key == "WAIT_SEVK":
            return self._stage_date_expr(next(s for s in self.stages if s["n"] == "PAKET"))
        return siparis_tarih_expr or self.SIPARIS_TARIH_EXPR


    def _waiting_where(self, key, siparis_tarih_expr=None, onay_var_expr=None):
        siparis_tarih_expr = siparis_tarih_expr or self.SIPARIS_TARIH_EXPR
        onay_var_expr = onay_var_expr or self.ONAY_VAR_EXPR

        kesim_expr = self._stage_date_expr(next(s for s in self.stages if s["n"] == "KESIM"))
        etiket_expr = self._stage_date_expr(next(s for s in self.stages if s["n"] == "ETIKET"))
        tutkal_expr = _nullify_fake_date_expr(
            "COALESCE(TUTKAL_Tarih, "
            "TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL(TUTKAL, '') AS NVARCHAR(50)))), ''), 104), "
            "TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL(TUTKAL, '') AS NVARCHAR(50)))), ''), 120))"
        )
        membran_expr = self._stage_date_expr(next(s for s in self.stages if s["n"] == "MEMBRAN"))
        paket_expr = self._stage_date_expr(next(s for s in self.stages if s["n"] == "PAKET"))
        sevk_expr = self._stage_date_expr(next(s for s in self.stages if s["n"] == "SEVK"))
        baski_skip = "UPPER(ISNULL(LTRIM(RTRIM(BASKI)), '')) = 'BASILMICAK'"

        common = f"(IPTAL IS NULL OR IPTAL = '')"
        if WAITING_DATA_START_DATE and key != "WAIT_SEVK":
            common += f" AND {siparis_tarih_expr} >= '{WAITING_DATA_START_DATE}'"

        if key == "WAIT_ONAY":
            stage = f"NOT {onay_var_expr}"
        elif key == "WAIT_KESIM":
            stage = f"{onay_var_expr} AND {kesim_expr} IS NULL AND {sevk_expr} IS NULL"
        elif key == "WAIT_ETIKET":
            stage = f"{kesim_expr} IS NOT NULL AND {etiket_expr} IS NULL AND {sevk_expr} IS NULL"
        elif key == "WAIT_MEMBRAN":
            stage = f"{kesim_expr} IS NOT NULL AND {etiket_expr} IS NOT NULL AND {tutkal_expr} IS NOT NULL AND {membran_expr} IS NULL AND {sevk_expr} IS NULL AND NOT ({baski_skip})"
        elif key == "WAIT_PAKET":
            stage = f"{etiket_expr} IS NOT NULL AND ({membran_expr} IS NOT NULL OR {baski_skip}) AND {paket_expr} IS NULL AND {sevk_expr} IS NULL"
        elif key == "WAIT_SEVK":
            cutoff = self._teslime_hazir_cutoff_sql()
            stage = (
                f"{paket_expr} IS NOT NULL "
                f"AND {paket_expr} >= '{cutoff}' "
                f"AND ({siparis_tarih_expr} IS NULL OR {siparis_tarih_expr} >= '{cutoff}') "
                f"AND {sevk_expr} IS NULL"
            )
        else:
            stage = "1=0"

        return f"{common} AND {stage}"

    def _waiting_scan_where(self, siparis_tarih_expr=None, onay_var_expr=None):
        siparis_tarih_expr = siparis_tarih_expr or self.SIPARIS_TARIH_EXPR
        onay_var_expr = onay_var_expr or self.ONAY_VAR_EXPR

        parts = [
            self._waiting_where(key, siparis_tarih_expr=siparis_tarih_expr, onay_var_expr=onay_var_expr)
            for key in self.waiting_defs
        ]
        return "(" + " OR ".join(f"({p})" for p in parts) + ")"

    def _waiting_stage_exprs(self, cur) -> dict[str, str]:
        return {
            "KESIM": self._stage_date_expr_dyn(cur, "KESIM"),
            "ETIKET": self._stage_date_expr_dyn(cur, "ETIKET"),
            "TUTKAL": _nullify_fake_date_expr(
                self._best_date_expr_dyn(
                    cur,
                    ("TUTKAL_Tarih", "TUTKAL_TARIH", "TUTKAL1_Tarih", "TUTKAL2_Tarih"),
                    ("TUTKAL", "TUTKAL1", "TUTKAL2"),
                )
            ),
            "MEMBRAN": self._stage_date_expr_dyn(cur, "MEMBRAN"),
            "PAKET": self._stage_date_expr_dyn(cur, "PAKET"),
            "SEVK": self._stage_date_expr_dyn(cur, "SEVK"),
        }

    def _field_done_expr(self, field: str) -> str:
        """Metin alan dolu mu? — tarih veya durum kodu fark etmez."""
        if not field:
            return "1=0"
        return f"({field} IS NOT NULL AND LTRIM(RTRIM(CAST(ISNULL({field}, '') AS NVARCHAR(100)))) <> '')"

    def _field_not_done_expr(self, field: str) -> str:
        """Metin alan boş mu?"""
        if not field:
            return "1=1"
        return f"({field} IS NULL OR LTRIM(RTRIM(CAST(ISNULL({field}, '') AS NVARCHAR(100)))) = '')"

    def _waiting_stage_done_exprs(self, cur) -> dict[str, str]:
        """Her aşama için tamamlanma kontrolü — metin alan dolu mu?
        Tarih içermeyen 'KESILDI', 'YAPILDI' gibi durum metinlerini de doğru yakalar."""
        cols = self._siparisler_columns(cur)
        tutkal_col = next(
            (_find_column_case(cols, tc) for tc in ("TUTKAL", "TUTKAL1", "TUTKAL2")
             if _find_column_case(cols, tc)),
            None,
        )
        return {
            "KESIM":      self._field_done_expr("KESIM"),
            "KESIM_NOT":  self._field_not_done_expr("KESIM"),
            "ETIKET":     self._field_done_expr("ETIKETTARIH"),
            "ETIKET_NOT": self._field_not_done_expr("ETIKETTARIH"),
            "TUTKAL":     self._field_done_expr(tutkal_col) if tutkal_col else "1=1",
            "MEMBRAN":    self._field_done_expr("MEMBRAN"),
            "MEMBRAN_NOT":self._field_not_done_expr("MEMBRAN"),
            "PAKET":      self._field_done_expr("PAKETLEME"),
            "PAKET_NOT":  self._field_not_done_expr("PAKETLEME"),
            "SEVK_NOT":   self._field_not_done_expr("SEVKTARIHI"),
        }

    def _waiting_range_date_expr_fast(self, key, exprs: dict[str, str], siparis_tarih_expr: str) -> str:
        if key == "WAIT_SEVK":
            return exprs["PAKET"]
        return siparis_tarih_expr

    def _waiting_where_fast(self, key, siparis_tarih_expr: str, onay_var_expr: str, exprs: dict[str, str], done_exprs: "dict[str, str] | None" = None) -> str:
        paket_expr = exprs["PAKET"]
        sevk_expr  = exprs["SEVK"]
        baski_skip = "UPPER(ISNULL(LTRIM(RTRIM(BASKI)), '')) = 'BASILMICAK'"

        # Metin alan kontrolleri (tarih veya durum kodu fark etmez)
        if done_exprs:
            kesim_done    = done_exprs["KESIM"]
            kesim_not     = done_exprs["KESIM_NOT"]
            etiket_done   = done_exprs["ETIKET"]
            etiket_not    = done_exprs["ETIKET_NOT"]
            tutkal_done   = done_exprs["TUTKAL"]
            membran_done  = done_exprs["MEMBRAN"]
            membran_not   = done_exprs["MEMBRAN_NOT"]
            paket_done    = done_exprs["PAKET"]
            paket_not     = done_exprs["PAKET_NOT"]
            sevk_not      = done_exprs["SEVK_NOT"]
        else:
            kesim_done    = f"{exprs['KESIM']} IS NOT NULL"
            kesim_not     = f"{exprs['KESIM']} IS NULL"
            etiket_done   = f"{exprs['ETIKET']} IS NOT NULL"
            etiket_not    = f"{exprs['ETIKET']} IS NULL"
            tutkal_done   = f"{exprs['TUTKAL']} IS NOT NULL"
            membran_done  = f"{exprs['MEMBRAN']} IS NOT NULL"
            membran_not   = f"{exprs['MEMBRAN']} IS NULL"
            paket_done    = f"{paket_expr} IS NOT NULL"
            paket_not     = f"{paket_expr} IS NULL"
            sevk_not      = f"{sevk_expr} IS NULL"

        common = "(IPTAL IS NULL OR IPTAL = '')"
        if WAITING_DATA_START_DATE and key != "WAIT_SEVK":
            common += f" AND {siparis_tarih_expr} >= '{WAITING_DATA_START_DATE}'"

        if key == "WAIT_ONAY":
            stage = f"NOT {onay_var_expr}"
        elif key == "WAIT_KESIM":
            stage = f"{onay_var_expr} AND {kesim_not} AND {sevk_not}"
        elif key == "WAIT_ETIKET":
            stage = f"{kesim_done} AND {etiket_not} AND {sevk_not}"
        elif key == "WAIT_MEMBRAN":
            stage = f"{kesim_done} AND {etiket_done} AND {tutkal_done} AND {membran_not} AND {sevk_not} AND NOT ({baski_skip})"
        elif key == "WAIT_PAKET":
            stage = f"{etiket_done} AND ({membran_done} OR {baski_skip}) AND {paket_not} AND {sevk_not}"
        elif key == "WAIT_SEVK":
            cutoff = self._teslime_hazir_cutoff_sql()
            stage = (
                f"{paket_done} "
                f"AND COALESCE({paket_expr}, {siparis_tarih_expr}) >= '{cutoff}' "
                f"AND {sevk_not}"
            )
        else:
            stage = "1=0"

        return f"{common} AND {stage}"

    def _siparisler_columns(self, cur) -> set[str]:
        # Önce sınıf düzeyinde önbelleğe bak (tüm örnekler + oturum boyunca paylaşılır)
        if SmartDashboard._CLASS_SCHEMA_CACHE is not None:
            self._siparisler_columns_cache = SmartDashboard._CLASS_SCHEMA_CACHE
            return self._siparisler_columns_cache
        cache = getattr(self, "_siparisler_columns_cache", None)
        if cache is not None:
            return cache
        cur.execute(
            """
            SELECT COLUMN_NAME
            FROM INFORMATION_SCHEMA.COLUMNS
            WHERE TABLE_NAME = 'SIPARISLER'
            """
        )
        cols = {str(row[0]).strip() for row in cur.fetchall() if row and row[0]}
        self._siparisler_columns_cache = cols
        SmartDashboard._CLASS_SCHEMA_CACHE = cols
        return cols

    def _column_has_real_date_data(self, cur, col: str) -> bool:
        cache = getattr(self, "_date_column_data_cache", None)
        if cache is None:
            cache = {}
            self._date_column_data_cache = cache
        key = str(col or "").upper()
        if key in cache:
            return cache[key]
        try:
            qcol = _quote_col(col)
            cur.execute(
                f"SELECT TOP 1 1 FROM SIPARISLER WITH (NOLOCK) "
                f"WHERE {qcol} IS NOT NULL AND TRY_CONVERT(DATE, {qcol}) >= '1900-01-02'"
            )
            ok = cur.fetchone() is not None
        except Exception:
            ok = False
        cache[key] = ok
        return ok

    def _best_date_expr_dyn(
        self,
        cur,
        direct_candidates: tuple[str, ...],
        text_candidates: tuple[str, ...],
        alias: str = "",
    ) -> str:
        cols = self._siparisler_columns(cur)
        direct_cols = [_find_column_case(cols, c) for c in direct_candidates]
        text_cols = [_find_column_case(cols, c) for c in text_candidates]
        direct_cols = [c for c in direct_cols if c]
        text_cols = [c for c in text_cols if c]

        # Always COALESCE datetime columns WITH text fallback so that records
        # with NULL _Tarih but a parseable text date are never silently dropped.
        all_parts: list[str] = []
        for col in direct_cols:
            all_parts.append(_quote_col(col, alias))

        for col in text_cols:
            ref = _quote_col(col, alias)
            val = f"ISNULL(TRY_CAST({ref} AS NVARCHAR(50)), '')"
            all_parts.append(
                "COALESCE("
                f"TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM({val})), ''), 104), "
                f"TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM({val})), ''), 120), "
                f"TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM({val})), ''), 103)"
                ")"
            )

        if not all_parts:
            return "NULL"
        if len(all_parts) == 1:
            return all_parts[0]
        return "COALESCE(" + ", ".join(all_parts) + ")"

    def _siparis_tarih_expr_dyn(self, cur, alias: str = "") -> str:
        return self._best_date_expr_dyn(
            cur,
            (
                "SIPARISTARIHI_Tarih",
                "SIPARISTARIHI_TARIH",
                "SIPARIS_Tarih",
                "SIPARIS_TARIH",
            ),
            (
                "SIPARISTARIHI",
                "SIPARIS_TARIHI",
                "SIPARIS_TARIH",
            ),
            alias=alias,
        )

    def _onay_date_expr_dyn(self, cur, alias: str = "") -> str:
        cols = self._siparisler_columns(cur)
        dash_onay = _find_column_case(cols, "DASH_ONAY_DT")
        if dash_onay:
            return _nullify_fake_date_expr(_quote_col(dash_onay, alias))
        expr = self._best_date_expr_dyn(
            cur,
            (
                "DASH_ONAY_DT",
                "ONAY_DT",
                "ONAYTARIHI_Tarih",
                "ONAYTARIHI_TARIH",
                "ONAY_TARIH",
            ),
            ("ONAYTARIHI",),
            alias=alias,
        )
        return _nullify_fake_date_expr(expr)

    def _onay_value_expr_dyn(self, cur, alias: str = "") -> str:
        cols = self._siparisler_columns(cur)
        return (
            "UPPER(LTRIM(RTRIM(CAST(ISNULL("
            + _build_text_expr_from_columns(cols, ("ONAY", "ONAY_DURUMU"), alias=alias)
            + ", '') AS NVARCHAR(50)))))"
        )

    def _onay_status_expr_dyn(self, cur, alias: str = "") -> str:
        onay_value_expr = self._onay_value_expr_dyn(cur, alias)
        return (
            "("
            f"{onay_value_expr} IN ('ONAYLANDI', 'TAMAM', 'ONAY', '1', 'EVET') "
            f"OR {onay_value_expr} LIKE 'TAMAM%'"
            ")"
        )

    def _onay_var_expr_dyn(self, cur, alias: str = "") -> str:
        return (
            "("
            f"{self._onay_status_expr_dyn(cur, alias)} "
            f"OR {self._onay_date_expr_dyn(cur, alias)} IS NOT NULL"
            ")"
        )

    def _onay_effective_date_expr_dyn(self, cur, alias: str = "") -> str:
        return (
            "COALESCE("
            f"{self._onay_date_expr_dyn(cur, alias)}, "
            f"CASE WHEN {self._onay_status_expr_dyn(cur, alias)} "
            f"THEN {self._siparis_tarih_expr_dyn(cur, alias)} END"
            ")"
        )

    def _stage_date_expr(self, stage):
        cols = getattr(self, "_siparisler_columns_cache", None) or set()

        if stage["n"] == "ONAY":
            return self.ONAY_EFFECTIVE_DATE_EXPR

        dash_col = f"DASH_{stage['n']}_DT"
        expr = _fast_datetime_expr_from_columns(
            cols,
            (dash_col, stage.get("d", ""), stage.get("f", "")),
        )
        return _nullify_fake_date_expr(expr)

    def _stage_date_expr_dyn(self, cur, stage, alias: str = "") -> str:
        stage_name = stage["n"] if isinstance(stage, dict) else str(stage)
        if stage_name == "ONAY":
            return self._onay_effective_date_expr_dyn(cur, alias)

        cols = self._siparisler_columns(cur)
        dash_col = _find_column_case(cols, f"DASH_{stage_name}_DT")
        if dash_col:
            return _nullify_fake_date_expr(_quote_col(dash_col, alias))

        candidates = {
            "KESIM": (("DASH_KESIM_DT", "KESIM_Tarih", "KESIM_TARIH"), ("KESIM", "KESIMTARIHI", "KESIM_TARIHI")),
            "ETIKET": (("DASH_ETIKET_DT", "ETIKETTARIH_Tarih", "ETIKETTARIH_TARIH"), ("ETIKETTARIH", "ETIKET", "ETIKET_TARIHI")),
            "MEMBRAN": (("DASH_MEMBRAN_DT", "MEMBRAN_Tarih", "MEMBRAN_TARIH"), ("MEMBRAN", "MEMBRANTARIHI", "MEMBRAN_TARIHI")),
            "PAKET": (("DASH_PAKET_DT", "PAKETLEME_Tarih", "PAKETLEME_TARIH"), ("PAKETLEME", "PAKETTARIHI", "PAKET_TARIHI")),
            "SEVK": (("DASH_SEVK_DT", "SEVKTARIHI_Tarih", "SEVKTARIHI_TARIH"), ("SEVKTARIHI", "SEVK", "SEVK_TARIHI")),
        }.get(stage_name)
        if not candidates:
            return "NULL"
        return _nullify_fake_date_expr(self._best_date_expr_dyn(cur, candidates[0], candidates[1], alias=alias))

    def _package_count_expr_dyn(self, cur, alias: str = "") -> str:
        cols = self._siparisler_columns(cur)
        return _build_numeric_expr_from_columns(
            cols,
            (
                "PKADET",
                "PAKETADET",
                "PAKET_ADET",
            ),
            alias=alias,
        )

    def _teslim_tarih_expr_dyn(self, cur, alias: str = "") -> str:
        cols = self._siparisler_columns(cur)
        expr = _fast_datetime_expr_from_columns(
            cols,
            (
                "TESLIMTARIHI_Tarih",
                "TESLIMTARIHI_TARIH",
                "TESLIM_Tarih",
                "TESLIM_TARIH",
                "TESLIMTARIHI",
                "TESLIM_TARIHI",
                "TESLIM",
            ),
            alias=alias,
        )
        return _nullify_fake_date_expr(expr)

    def _sevk_tarih_expr_dyn(self, cur, alias: str = "") -> str:
        cols = self._siparisler_columns(cur)
        expr = _fast_datetime_expr_from_columns(
            cols,
            (
                "SEVKTARIHI_Tarih",
                "SEVKTARIHI_TARIH",
                "SEVK_Tarih",
                "SEVK_TARIH",
                "SEVKTARIHI",
                "SEVK_TARIHI",
                "SEVK",
            ),
            alias=alias,
        )
        return _nullify_fake_date_expr(expr)

    def _stage_for_waiting_key(self, wait_key: str):
        for stage in self.stages:
            if stage.get("wait_key") == wait_key:
                return stage
        return None

    def _on_mousewheel(self, event):
        self.canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

    def _safe_after(self, callback, delay=0):
        if self._is_closing:
            return None
        try:
            if not self.winfo_exists():
                return None
        except Exception:
            return None
        try:
            return self.after(delay, callback)
        except Exception:
            return None

    def _get_date_from_widget(self, widget):
        try:
            if HAS_CALENDAR and hasattr(widget, 'get_date'):
                return widget.get_date()
            else:
                date_str = widget.get().strip()
                if not date_str:
                    return None
                if len(date_str) != 10:
                    logger.debug("Eksik tarih girişi bekleniyor: %r", date_str)
                    return None
                return datetime.strptime(date_str, "%d.%m.%Y").date()
        except Exception as e:
            logger.debug("Tarih okuma beklemede: %s", e)
            return None

    def _set_date_to_widget(self, widget, date_obj):
        try:
            if HAS_CALENDAR and hasattr(widget, 'set_date'):
                widget.set_date(date_obj)
            else:
                widget.delete(0, tk.END)
                widget.insert(0, date_obj.strftime("%d.%m.%Y"))
        except Exception as e:
            logger.error("Tarih yazma hatası: %s", e)

    def _get_current_date_range(self):
        st = self._get_date_from_widget(self.start_cal)
        en = self._get_date_from_widget(self.end_cal)
        if not st or not en:
            return None, None
        if st > en:
            st, en = en, st
        return st, en

    def _set_global_date_range(self, start_date, end_date, refresh=True):
        if not start_date or not end_date:
            return False
        if start_date > end_date:
            start_date, end_date = end_date, start_date
        self._suspend_date_auto_refresh = True
        try:
            self._set_date_to_widget(self.start_cal, start_date)
            self._set_date_to_widget(self.end_cal, end_date)
        finally:
            self._suspend_date_auto_refresh = False
        if refresh:
            self._schedule_refresh(0)
        return True

    def _open_order_form(self, order_no, parent=None):
        """Çift tıklama ile sipariş düzenleme formunu açar.

        Önce ana ekranın FormManager'ı üzerinden, olmazsa modülü doğrudan
        instantiate ederek dener. Açtıktan sonra sipariş numarasını forma
        yüklemeye çalışır (varsa load_order, siparis_yukle vb. metotlar)."""
        if not order_no:
            messagebox.showwarning("Sipariş", "Açılacak sipariş numarası bulunamadı.",
                                   parent=parent or self)
            return

        def _try_load_into_form(form_obj):
            if form_obj is None:
                return False
            for attr in ("siparis_no_var", "siparisno_var", "sipno_var",
                         "evrak_no_var", "evrakno_var"):
                obj = getattr(form_obj, attr, None)
                if obj is not None and hasattr(obj, "set"):
                    try:
                        obj.set(order_no)
                        break
                    except Exception:
                        pass
            for name in ("load_order_by_no", "load_order", "open_order",
                         "siparis_yukle", "load_siparis", "yukle_siparis",
                         "siparis_getir", "siparis_ara"):
                fn = getattr(form_obj, name, None)
                if callable(fn):
                    for args in ((order_no,), (str(order_no),), ()):
                        try:
                            fn(*args)
                            return True
                        except TypeError:
                            continue
                        except Exception:
                            continue
            search_entry = getattr(form_obj, "txt_siparis_no", None)
            if search_entry is not None:
                try:
                    search_entry.delete(0, "end")
                    search_entry.insert(0, order_no)
                except Exception:
                    pass
            return True

        root_candidates = [parent, getattr(self, "parent", None), self,
                           getattr(self, "master", None)]
        root_candidates = [x for x in root_candidates if x is not None]
        module_candidates = ("ui.siparis_form", "ui.siparis_ekle_form")
        class_candidates = ("SiparisForm", "SiparisEkleForm", "SiparisFormu")
        kwarg_names = ("siparis_no", "order_no", "evrak_no", "sipno")

        imported = []
        for module_name in module_candidates:
            try:
                imported.append(importlib.import_module(module_name))
            except Exception:
                continue

        # 1) Ana pencere form_manager üzerinden açmayı dene
        for root_obj in root_candidates:
            form_manager = getattr(root_obj, "form_manager", None)
            if form_manager is None:
                continue
            for mod in imported:
                for cls_name in class_candidates:
                    form_cls = getattr(mod, cls_name, None)
                    if form_cls is None:
                        continue
                    for kwargs in ({k: order_no} for k in kwarg_names):
                        try:
                            opened = form_manager.open_form("siparis_form", form_cls, **kwargs)
                            if opened is not None:
                                _try_load_into_form(opened)
                            return
                        except TypeError:
                            continue
                        except Exception:
                            continue
                    try:
                        opened = form_manager.open_form("siparis_form", form_cls)
                        _try_load_into_form(opened)
                        return
                    except Exception:
                        continue

        # 2) Doğrudan instantiate et
        db_manager = getattr(self, "db_manager", None)
        for mod in imported:
            for cls_name in class_candidates:
                form_cls = getattr(mod, cls_name, None)
                if form_cls is None:
                    continue
                for kwargs in ({k: order_no} for k in kwarg_names):
                    try:
                        form = form_cls(self.master or self, db_manager, **kwargs)
                        try:
                            form.state("zoomed")
                        except Exception:
                            pass
                        _try_load_into_form(form)
                        return
                    except TypeError:
                        continue
                    except Exception:
                        continue
                try:
                    form = form_cls(self.master or self, db_manager)
                    try:
                        form.state("zoomed")
                    except Exception:
                        pass
                    _try_load_into_form(form)
                    return
                except Exception:
                    continue

        messagebox.showinfo(
            "Sipariş Formu",
            f"Sipariş formu otomatik açılamadı.\nSipariş No: {order_no}\n"
            "Not: ui/siparis_form.py içindeki sınıf adı veya açma metodu farklı olabilir.",
            parent=parent or self,
        )

    def _open_siparis_items_window(self, siparis_no, bayi_adi):
        detail_win = tk.Toplevel(self)
        detail_win.title(f"SİPARİŞ İÇERİĞİ - NO: {siparis_no}")
        detail_win.geometry("1100x600")

        header = tk.Frame(detail_win, bg="#334155", height=60)
        header.pack(fill="x")
        tk.Label(header, text=f"Sipariş No: {siparis_no}", font=("Arial", 16, "bold"), fg="white", bg="#334155").pack(side="left", padx=20)
        tk.Label(header, text=f"Müşteri: {bayi_adi}", font=("Arial", 14), fg="#cbd5e1", bg="#334155").pack(side="left", padx=20)

        tree_frame = tk.Frame(detail_win)
        tree_frame.pack(fill="both", expand=True, padx=10, pady=10)

        scrollbar_y = ttk.Scrollbar(tree_frame)
        scrollbar_y.pack(side="right", fill="y")

        cols = ("MODEL", "RENK", "BOY", "EN", "ADET", "M2", "ACIKLAMA")
        tree = ttk.Treeview(tree_frame, columns=cols, show="headings", yscrollcommand=scrollbar_y.set)
        scrollbar_y.config(command=tree.yview)

        for col, text, width in zip(cols, ["Model", "Renk", "Boy", "En", "Adet", "M²", "Açıklama / Not"], [200, 200, 80, 80, 80, 100, 250]):
            tree.heading(col, text=text)
            anchor = "center" if col in ["BOY", "EN", "ADET"] else ("e" if col == "M2" else "w")
            tree.column(col, width=width, anchor=anchor)

        tree.pack(fill="both", expand=True)

        cur = None
        try:
            conn = self.db_manager.get_sql_conn()
            if not conn:
                raise Exception("Veritabanı bağlantısı yok")
            cur = conn.cursor()
            cur.execute("""
                SELECT COLUMN_NAME
                FROM INFORMATION_SCHEMA.COLUMNS
                WHERE TABLE_NAME = 'SIPAYRINTI'
            """)
            detail_cols = {str(r[0]).strip().upper() for r in cur.fetchall() if r and r[0]}
            aciklama_expr = "ACIKLAMA" if "ACIKLAMA" in detail_cols else "CAST('' AS NVARCHAR(255)) AS ACIKLAMA"
            sql = f"SELECT MODEL, RENK, BOY, EN, ADET, M2, {aciklama_expr} FROM SIPAYRINTI WHERE SIPARISNO = ?"
            cur.execute(sql, (siparis_no,))
            rows = cur.fetchall()

            total_adet = 0
            total_m2 = 0.0

            for r in rows:
                model, renk, boy, en = r[0], r[1], r[2], r[3]
                adet = int(r[4]) if r[4] else 0
                m2 = float(r[5]) if r[5] else 0.0
                aciklama = r[6] or ""

                total_adet += adet
                total_m2 += m2

                tree.insert("", "end", values=(model, renk, boy, en, adet, f"{m2:.2f}", aciklama))

            footer = tk.Label(detail_win, text=f"TOPLAM: {total_adet} ADET | {total_m2:.2f} M²",
                            font=("Arial", 12, "bold"), bg="#f1f5f9", fg="#334155", pady=10)
            footer.pack(fill="x")

        except Exception as e:
            messagebox.showerror("Hata", f"Sipariş ayrıntıları çekilemedi:\n{e}")
            logger.error("Sipariş detay hatası: %s", e)
        finally:
            if cur is not None:
                try:
                    cur.close()
                except Exception:
                    pass

    def _show_detail_popup(self, title, base_query_where):
        popup = tk.Toplevel(self)
        popup.title(f"{title} - DETAY LİSTESİ")
        popup.geometry("1000x600")

        h_frame = tk.Frame(popup, bg="#1e293b", height=50)
        h_frame.pack(fill="x")
        tk.Label(h_frame, text=f"{title}", font=("Arial", 14, "bold"), bg="#1e293b", fg="white").pack(pady=5)
        tk.Label(h_frame, text="(Detay için çift tıklayın)", font=("Arial", 9), bg="#1e293b", fg="#94a3b8").pack(pady=(0,5))

        search_frame = tk.Frame(popup, bg="#f1f5f9", padx=10, pady=10)
        search_frame.pack(fill="x")

        tk.Label(search_frame, text="🔍 Hızlı Arama:", bg="#f1f5f9", font=("Arial", 11, "bold")).pack(side="left")

        ent_search = tk.Entry(search_frame, width=40, font=("Arial", 11))
        ent_search.pack(side="left", padx=10)
        ent_search.focus()

        tk.Label(search_frame, text="(Sipariş No, Müşteri, Model veya Renk yazıp Enter'a basın)", bg="#f1f5f9", fg="#64748b").pack(side="left", padx=5)

        tree_frame = tk.Frame(popup)
        tree_frame.pack(fill="both", expand=True, padx=10, pady=10)

        scrollbar_y = ttk.Scrollbar(tree_frame)
        scrollbar_y.pack(side="right", fill="y")

        columns = ("SiparisNo", "Bayi", "M2", "Adet", "Tarih", "Durum")
        tree = ttk.Treeview(tree_frame, columns=columns, show="headings", yscrollcommand=scrollbar_y.set)
        scrollbar_y.config(command=tree.yview)

        for col, text, width in zip(columns, ["Sipariş No", "Bayi / Müşteri", "M²", "Adet", "Tarih", "Bilgi"], [100, 300, 80, 60, 100, 150]):
            tree.heading(col, text=text)
            anchor = "e" if col == "M2" else ("center" if col in ["Adet", "Tarih"] else "w")
            tree.column(col, width=width, anchor=anchor)

        tree.pack(fill="both", expand=True)

        lbl_footer = tk.Label(popup, text="...", font=("Arial", 11, "bold"), bg="#f1f5f9", fg="#334155")
        lbl_footer.pack(fill="x", pady=5)
        query_state = {"token": 0}

        def fetch_and_populate(search_term=""):
            query_state["token"] += 1
            token = query_state["token"]
            for item in tree.get_children():
                tree.delete(item)
            lbl_footer.config(text="Yükleniyor...")
            btn_ara.config(state="disabled")
            ent_search.config(state="disabled")

            def worker():
                cur = None
                try:
                    conn = self.db_manager.get_sql_conn()
                    if not conn:
                        def apply_no_conn():
                            if self._is_closing or not popup.winfo_exists() or token != query_state["token"]:
                                return
                            lbl_footer.config(text="Veritabanı bağlantısı yok")
                            btn_ara.config(state="normal")
                            ent_search.config(state="normal")

                        self._safe_after(apply_no_conn)
                        return
                    cur = conn.cursor()

                    # MODEKS FIX: base_query_where programatik olarak oluşturulur;
                    # ?/@ karakterlerini kaldırmak parametreli sorguları bozar.
                    safe_where = base_query_where

                    params = []
                    sql_where = safe_where

                    if search_term.strip():
                        st = f"%{search_term.strip()}%"
                        search_filter = """
                            AND (
                                CAST(SIPARISNO AS NVARCHAR(50)) LIKE ?
                                OR MUSTERI LIKE ?
                                OR SIPARISNO IN (
                                    SELECT SIPARISNO FROM SIPAYRINTI
                                    WHERE MODEL LIKE ? OR RENK LIKE ?
                                )
                            )
                        """
                        sql_where += search_filter
                        params = [st, st, st, st]

                    siparis_tarih_expr = self._siparis_tarih_expr_dyn(cur)
                    sip_cols = self._siparisler_columns(cur)
                    aciklama_expr = "ACIKLAMA" if "ACIKLAMA" in sip_cols else "CAST('' AS NVARCHAR(255)) AS ACIKLAMA"
                    full_sql = f"""SELECT SIPARISNO, MUSTERI,
                                          {self.TOTAL_M2_EXPR} AS TOPLAM_M2,
                                          {self.TOTAL_ADET_EXPR} AS TOPLAM_ADET,
                                          {siparis_tarih_expr} AS SIPARIS_TARIH, {aciklama_expr}
                                 FROM SIPARISLER WHERE {sql_where} ORDER BY {siparis_tarih_expr} ASC"""

                    cur.execute(full_sql, params)
                    rows = cur.fetchall()

                    prepared_rows = []
                    total_m2 = 0.0
                    for r in rows:
                        s_no, bayi = r[0], r[1]
                        m2_val = float(r[2]) if r[2] else 0.0
                        total_m2 += m2_val
                        prepared_rows.append((
                            s_no,
                            bayi,
                            f"{m2_val:,.2f}".replace(",", "X").replace(".", ",").replace("X", "."),
                            r[3],
                            fmt_date(r[4]),
                            r[5] or "",
                        ))

                    def apply_rows():
                        if self._is_closing or not popup.winfo_exists() or token != query_state["token"]:
                            return
                        for item in tree.get_children():
                            tree.delete(item)
                        for row in prepared_rows:
                            tree.insert("", "end", values=row)
                        _tm_str = f"{total_m2:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
                        lbl_footer.config(text=f"KAYIT SAYISI: {len(prepared_rows)} | TOPLAM M²: {_tm_str}")
                        btn_ara.config(state="normal")
                        ent_search.config(state="normal")

                    self._safe_after(apply_rows)

                except Exception as e:
                    logger.error("Detay popup hatası: %s", e, exc_info=True)

                    def show_error(err=e):
                        if self._is_closing or not popup.winfo_exists() or token != query_state["token"]:
                            return
                        btn_ara.config(state="normal")
                        ent_search.config(state="normal")
                        lbl_footer.config(text="Sorgu hatası")
                        messagebox.showerror("Hata", f"Veri sorgulama hatası:\n{err}")

                    self._safe_after(show_error)
                finally:
                    if cur is not None:
                        try:
                            cur.close()
                        except Exception:
                            pass

            Thread(target=worker, daemon=True).start()

        def on_tree_double_click(event):
            item_id = tree.selection()
            if not item_id:
                return
            vals = tree.item(item_id, "values")
            if not vals:
                return
            # Çift tık: ÖNCE sipariş düzenleme formunu aç (varsa),
            # sonra sipariş içerik (ayrıntı) penceresini de göster.
            order_no = str(vals[0] or "").strip()
            if order_no:
                self._open_order_form(order_no, parent=popup)
            self._open_siparis_items_window(vals[0], vals[1])

        def on_show_items(event=None):
            item_id = tree.selection()
            if not item_id:
                return
            vals = tree.item(item_id, "values")
            if vals:
                self._open_siparis_items_window(vals[0], vals[1])

        # Sağ tık menüsü
        ctx_menu = tk.Menu(popup, tearoff=0)
        ctx_menu.add_command(label="Sipariş Formunu Aç (Düzenle)",
                              command=lambda: (self._open_order_form(
                                  str(tree.item(tree.selection()[0], "values")[0]).strip(), parent=popup
                              ) if tree.selection() else None))
        ctx_menu.add_command(label="Sipariş Ayrıntıları", command=on_show_items)

        def _show_ctx(e):
            try:
                row_id = tree.identify_row(e.y)
                if row_id:
                    tree.selection_set(row_id)
                ctx_menu.tk_popup(e.x_root, e.y_root)
            finally:
                try:
                    ctx_menu.grab_release()
                except Exception:
                    pass

        def on_search(event=None):
            fetch_and_populate(ent_search.get())

        tree.bind("<Double-1>", on_tree_double_click)
        tree.bind("<Button-3>", _show_ctx)
        ent_search.bind("<Return>", on_search)

        btn_ara = tk.Button(search_frame, text="ARA", command=on_search, bg="#3b82f6", fg="white", font=("Arial", 10, "bold"))
        btn_ara.pack(side="left", padx=10)

        fetch_and_populate("")

    def _create_layout(self):
        main = tk.Frame(self, bg="#0f172a")
        main.pack(fill="both", expand=True)

        self._build_header(main)
        self._build_tabs(main)

        content = tk.Frame(main, bg="#0f172a")
        content.pack(fill="both", expand=True, padx=10, pady=(0, 10))

        self.left_container = tk.Frame(content, bg="#0f172a")
        self.left_container.pack(side="left", fill="both", expand=True, padx=(0, 5))

        self.canvas = tk.Canvas(self.left_container, bg="#0f172a", highlightthickness=0)
        scrollbar = tk.Scrollbar(self.left_container, orient="vertical", command=self.canvas.yview)
        self.scrollable_frame = tk.Frame(self.canvas, bg="#0f172a")

        self.canvas.configure(yscrollcommand=scrollbar.set)
        self.window_id = self.canvas.create_window((0, 0), window=self.scrollable_frame, anchor="nw")
        self.scrollable_frame.bind("<Configure>", self._on_frame_configure)
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        self.canvas.bind("<Enter>", lambda e: self.canvas.bind_all("<MouseWheel>", self._on_mousewheel))
        self.canvas.bind("<Leave>", lambda e: self.canvas.unbind_all("<MouseWheel>"))

        scrollbar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)

        self._build_content_area()

        ft = tk.Frame(main, bg="#1e293b", height=30)
        ft.pack(fill="x", side="bottom")
        ft.pack_propagate(False)
        self._dashboard_progress = ttk.Progressbar(
            ft, mode="indeterminate", length=170, style="Horizontal.TProgressbar"
        )
        self._dashboard_progress.pack(side="left", padx=(14, 8), pady=6)
        self._dashboard_progress.pack_forget()

        self._dashboard_elapsed = tk.Label(
            ft, text="", bg="#1e293b", fg="#fbbf24", font=("Arial", 10, "bold")
        )
        self._dashboard_elapsed.pack(side="left", padx=(0, 10), pady=5)
        self._dashboard_elapsed.pack_forget()

        self._dashboard_loading_after_id = None
        self._dashboard_loading_started = 0.0
        self._dashboard_loading_message = ""

        self.footer = tk.Label(ft, text="Hazır", bg="#1e293b", fg="#64748b", font=("Arial", 10))
        self.footer.pack(side="right", padx=15, pady=5)


    def _ensure_dashboard_loading_overlay(self):
        """Dashboard üzerinde her zaman görünür yükleme paneli oluştur."""
        try:
            panel = getattr(self, "_dashboard_loading_panel", None)
            if panel is not None and panel.winfo_exists():
                return
        except Exception:
            pass
        try:
            panel = tk.Frame(self, bg="#020617", bd=0, highlightbackground="#38bdf8", highlightthickness=1)
            title = tk.Label(panel, text="Dashboard yükleniyor... | 0.0 sn", bg="#020617", fg="#f8fafc", font=("Segoe UI", 11, "bold"), anchor="w")
            title.pack(fill="x", padx=14, pady=(10, 4))
            progress = ttk.Progressbar(panel, mode="indeterminate", length=430)
            progress.pack(fill="x", padx=14, pady=(0, 6))
            hint = tk.Label(panel, text="Veriler SQL Server'dan okunuyor; süre ölçümü canlı gösteriliyor.", bg="#020617", fg="#94a3b8", font=("Segoe UI", 8), anchor="w")
            hint.pack(fill="x", padx=14, pady=(0, 8))
            self._dashboard_loading_panel = panel
            self._dashboard_loading_panel_title = title
            self._dashboard_loading_panel_progress = progress
        except Exception:
            self._dashboard_loading_panel = None
            self._dashboard_loading_panel_title = None
            self._dashboard_loading_panel_progress = None

    def _start_dashboard_loading(self, message="Canlı veriler alınıyor..."):
        """Footer'da progressbar + geçen saniye göster."""
        if self._is_closing:
            return
        self._dashboard_loading_started = time.perf_counter()
        self._dashboard_loading_message = str(message or "Canlı veriler alınıyor...")
        self._ensure_dashboard_loading_overlay()
        try:
            if getattr(self, "_dashboard_progress", None) is not None:
                self._dashboard_progress.pack(side="left", padx=(14, 8), pady=6)
                self._dashboard_progress.start(12)
            if getattr(self, "_dashboard_elapsed", None) is not None:
                self._dashboard_elapsed.pack(side="left", padx=(0, 10), pady=5)
            if getattr(self, "footer", None) is not None:
                self.footer.config(text=f"{self._dashboard_loading_message} | 0.0 sn")
            if getattr(self, "_dashboard_loading_panel", None) is not None:
                self._dashboard_loading_panel.place(relx=0.5, y=14, anchor="n", width=560, height=84)
                self._dashboard_loading_panel.lift()
            if getattr(self, "_dashboard_loading_panel_progress", None) is not None:
                self._dashboard_loading_panel_progress.start(12)
            if getattr(self, "_dashboard_loading_panel_title", None) is not None:
                self._dashboard_loading_panel_title.config(text=f"{self._dashboard_loading_message} | 0.0 sn")
        except Exception:
            pass
        self._tick_dashboard_loading()

    def _tick_dashboard_loading(self):
        if self._is_closing or not self._refresh_in_progress:
            return
        try:
            elapsed = max(0.0, time.perf_counter() - float(self._dashboard_loading_started or time.perf_counter()))
            text = f"⏱ {elapsed:.1f} sn"
            if getattr(self, "_dashboard_elapsed", None) is not None:
                self._dashboard_elapsed.config(text=text)
            if getattr(self, "footer", None) is not None:
                self.footer.config(text=f"{self._dashboard_loading_message} | {elapsed:.1f} sn")
            if getattr(self, "_dashboard_loading_panel_title", None) is not None:
                self._dashboard_loading_panel_title.config(text=f"{self._dashboard_loading_message} | {elapsed:.1f} sn")
            self._dashboard_loading_after_id = self.after(250, self._tick_dashboard_loading)
        except Exception:
            pass

    def _stop_dashboard_loading(self):
        try:
            if self._dashboard_loading_after_id:
                self.after_cancel(self._dashboard_loading_after_id)
        except Exception:
            pass
        self._dashboard_loading_after_id = None
        try:
            if getattr(self, "_dashboard_progress", None) is not None:
                self._dashboard_progress.stop()
                self._dashboard_progress.pack_forget()
            if getattr(self, "_dashboard_elapsed", None) is not None:
                self._dashboard_elapsed.pack_forget()
            if getattr(self, "_dashboard_loading_panel_progress", None) is not None:
                self._dashboard_loading_panel_progress.stop()
            if getattr(self, "_dashboard_loading_panel", None) is not None:
                self._dashboard_loading_panel.place_forget()
        except Exception:
            pass

    def _on_frame_configure(self, event):
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _on_canvas_configure(self, event):
        self.canvas.itemconfig(self.window_id, width=event.width)

    def _build_header(self, parent):
        h = tk.Frame(parent, bg="#1e293b", height=82)
        h.pack(fill="x", padx=10, pady=10)
        h.pack_propagate(False)

        tk.Label(h, text="MODEKS ÜRETİM DASHBOARD", font=("Arial", 20, "bold"), bg="#1e293b", fg="white").pack(side="left", padx=15)

        c = tk.Frame(h, bg="#1e293b")
        c.pack(side="right", padx=(10, 15), pady=8, anchor="e")

        def _header_btn(parent_frame, text, command, bg, *, width, pad_left=0):
            btn = tk.Button(
                parent_frame,
                text=text,
                command=command,
                bg=bg,
                fg="white",
                font=("Arial", 9, "bold"),
                relief="flat",
                bd=0,
                width=width,
                padx=8,
                pady=6,
                cursor="hand2",
                activebackground=bg,
                activeforeground="white",
            )
            btn.pack(side="left", padx=(pad_left, 4))
            return btn

        date_frame = tk.Frame(c, bg="#1e293b")
        date_frame.pack(side="left")

        tk.Label(date_frame, text="Başlangıç:", bg="#1e293b", fg="white", font=("Arial", 10, "bold")).pack(side="left", padx=(0, 5))
        self.start_cal = create_tr_date_widget(
            date_frame,
            width=11,
            on_change=lambda e=None: self._on_date_change(),
            font=("Arial", 10, "bold"),
            entry_bg="#0f172a",
            entry_fg="#ffffff",
            entry_border="#3b82f6",
            focus_border="#60a5fa",
            calendar_bg="#0f172a",
            calendar_fg="#f8fafc",
            header_bg="#2563eb",
            header_fg="#ffffff",
            select_bg="#14b8a6",
            select_fg="#ffffff",
            weekend_fg="#bfdbfe",
            other_bg="#172133",
            other_fg="#64748b",
            fallback_bg="#0f172a",
            fallback_fg="#ffffff",
            fallback_border="#3b82f6",
        )
        self.start_cal.pack(side="left", padx=(0, 4), ipady=2)
        start_popup_btn = tk.Button(
            date_frame,
            text="📅",
            bg="#2563eb",
            fg="white",
            relief="flat",
            bd=0,
            padx=6,
            pady=3,
            font=("Arial", 9, "bold"),
            cursor="hand2",
            activebackground="#1d4ed8",
            activeforeground="white",
        )
        start_popup_btn.configure(command=lambda w=self.start_cal, a=start_popup_btn: open_date_dropdown(w, anchor_widget=a))
        start_popup_btn.pack(side="left", padx=(0, 10), pady=1)

        tk.Label(date_frame, text="Bitiş:", bg="#1e293b", fg="white", font=("Arial", 10, "bold")).pack(side="left", padx=(0, 5))
        self.end_cal = create_tr_date_widget(
            date_frame,
            width=11,
            on_change=lambda e=None: self._on_date_change(),
            font=("Arial", 10, "bold"),
            entry_bg="#0f172a",
            entry_fg="#ffffff",
            entry_border="#3b82f6",
            focus_border="#60a5fa",
            calendar_bg="#0f172a",
            calendar_fg="#f8fafc",
            header_bg="#2563eb",
            header_fg="#ffffff",
            select_bg="#14b8a6",
            select_fg="#ffffff",
            weekend_fg="#bfdbfe",
            other_bg="#172133",
            other_fg="#64748b",
            fallback_bg="#0f172a",
            fallback_fg="#ffffff",
            fallback_border="#3b82f6",
        )
        self.end_cal.pack(side="left", padx=(0, 4), ipady=2)
        end_popup_btn = tk.Button(
            date_frame,
            text="📅",
            bg="#2563eb",
            fg="white",
            relief="flat",
            bd=0,
            padx=6,
            pady=3,
            font=("Arial", 9, "bold"),
            cursor="hand2",
            activebackground="#1d4ed8",
            activeforeground="white",
        )
        end_popup_btn.configure(command=lambda w=self.end_cal, a=end_popup_btn: open_date_dropdown(w, anchor_widget=a))
        end_popup_btn.pack(side="left", padx=(0, 12), pady=1)
        self._bind_date_auto_refresh()

        quick_frame = tk.Frame(c, bg="#1e293b")
        quick_frame.pack(side="left", padx=(4, 0))

        _header_btn(quick_frame, "BUGÜN", self._set_today, "#10b981", width=7)
        _header_btn(quick_frame, "BU HAFTA", self._set_this_week, "#3b82f6", width=9)
        _header_btn(quick_frame, "BU AY", self._set_this_month, "#f59e0b", width=7)
        _header_btn(quick_frame, "ÜRETİM ANALİZİ", self._open_analysis_window, "#7c3aed", width=14, pad_left=6)
        _header_btn(quick_frame, "AŞAMA İSTATİSTİKLERİ", self._open_stage_stats_window, "#0ea5e9", width=17)
        _header_btn(quick_frame, "YENİLE", self._refresh, "#2563eb", width=7, pad_left=6)
        _header_btn(quick_frame, "KAPAT", self.on_closing, "#dc2626", width=7)

    def _open_analysis_window(self):
        if self._analysis_window and self._analysis_window.winfo_exists():
            self._analysis_window.lift()
            self._analysis_window.focus_force()
        else:
            self._analysis_window = ProductionAnalysisWindow(self)
        if self._latest_snapshot:
            self._analysis_window.apply_snapshot(self._latest_snapshot)
        else:
            self._schedule_refresh(0)

    def _open_stage_stats_window(self):
        if self._stage_stats_window and self._stage_stats_window.winfo_exists():
            self._stage_stats_window.lift()
            self._stage_stats_window.focus_force()
        else:
            self._stage_stats_window = StageStatsWindow(self)
        if self._latest_snapshot:
            self._stage_stats_window.apply_snapshot(self._latest_snapshot)
        else:
            self._schedule_refresh(0)

    def _on_date_selected(self, event=None):
        if HAS_CALENDAR:
            try:
                self.focus_set()
            except Exception as e:
                logger.debug("Focus ayarlanamadı: %s", e)
        self._on_date_change()

    def _bind_date_auto_refresh(self):
        for widget in (getattr(self, "start_cal", None), getattr(self, "end_cal", None)):
            if widget is None:
                continue
            for event_name in ("<KeyRelease>", "<FocusOut>", "<Return>", "<<ModeksDateChanged>>", "<<DateEntrySelected>>"):
                try:
                    widget.bind(event_name, lambda e: self._on_date_change(), add="+")
                except Exception:
                    pass

    def _build_tabs(self, parent):
        self.tab_frame = tk.Frame(parent, bg="#0f172a")
        self.tab_frame.pack(fill="x", padx=10, pady=(0, 10))

        btn_all = tk.Button(self.tab_frame, text="GENEL BAKIŞ", font=("Arial", 11, "bold"),
            bg="#334155", fg="white", activebackground="#475569", activeforeground="white",
            command=lambda: self._switch_tab(None), width=15, height=2, bd=0)
        btn_all.pack(side="left", padx=2)
        self.tab_buttons = {None: btn_all}

        for s in self.stages:
            btn = tk.Button(self.tab_frame, text=s["l"].upper(), font=("Arial", 11, "bold"),
                bg=s["c"], fg="white", activebackground="white", activeforeground=s["c"],
                command=partial(self._switch_tab, s["n"]), width=12, height=2, bd=0)
            btn.pack(side="left", padx=2)
            self.tab_buttons[s["n"]] = btn

    def _switch_tab(self, stage_name):
        self.current_stage_filter = stage_name
        for name, btn in self.tab_buttons.items():
            btn.config(relief="sunken" if name == stage_name else "flat", bd=3 if name == stage_name else 0)
        self._build_content_area()
        self.canvas.yview_moveto(0)
        self._schedule_refresh(10)

    def _build_content_area(self):
        for widget in self.scrollable_frame.winfo_children():
            widget.destroy()
        self.cards = {}
        self.waiting_cards = {}

        if self.current_stage_filter is None:
            grid_container = tk.Frame(self.scrollable_frame, bg="#0f172a", height=600)
            grid_container.pack(fill="both", expand=True, pady=5)
            grid_container.pack_propagate(False)

            for row in range(2):
                row_frame = tk.Frame(grid_container, bg="#0f172a")
                row_frame.pack(fill="both", expand=True, pady=5)
                for col in range(3):
                    idx = row * 3 + col
                    if idx < len(self.stages):
                        s = self.stages[idx]
                        self._create_process_card_grid(row_frame, s)

            tk.Label(self.scrollable_frame, text="BEKLEYEN İŞLER DURUMU", 
                    font=("Arial", 16, "bold"), bg="#0f172a", fg="#94a3b8").pack(pady=(30, 10))

            wait_container = tk.Frame(self.scrollable_frame, bg="#0f172a", height=300)
            wait_container.pack(fill="both", expand=True, pady=5)
            wait_container.pack_propagate(False)

            wait_row = tk.Frame(wait_container, bg="#0f172a")
            wait_row.pack(fill="both", expand=True, pady=5)

            for s in self.stages:
                if s["wait_key"]:
                    w_def = self.waiting_defs.get(s["wait_key"])
                    if w_def:
                        self._create_waiting_card_grid(wait_row, s["wait_key"], w_def)

        else:
            selected_stage = next((s for s in self.stages if s["n"] == self.current_stage_filter), None)
            if selected_stage:
                big_container = tk.Frame(self.scrollable_frame, bg="#0f172a", height=400)
                big_container.pack(fill="both", expand=True, pady=10, padx=10)
                big_container.pack_propagate(False)
                self._create_process_card_big(big_container, selected_stage)

                if selected_stage["wait_key"]:
                    w_def = self.waiting_defs.get(selected_stage["wait_key"])
                    if w_def:
                        tk.Label(self.scrollable_frame, text="▼ BEKLEYEN İŞLER DETAYI ▼", 
                                font=("Arial", 12, "bold"), bg="#0f172a", fg="#94a3b8").pack(pady=5)
                        wait_container = tk.Frame(self.scrollable_frame, bg="#0f172a", height=300)
                        wait_container.pack(fill="both", expand=True, pady=(5, 10), padx=10)
                        wait_container.pack_propagate(False)
                        self._create_waiting_card_big(wait_container, selected_stage["wait_key"], w_def)

    def _create_hourly_speed_panel(self, parent, bg, *, font_size=8, title_size=8):
        panel = tk.Frame(parent, bg=bg)
        tk.Label(
            panel,
            text="Saatlik m²/sa",
            font=("Arial", title_size, "bold"),
            bg=bg,
            fg="white",
            anchor="center",
        ).grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 4))

        labels = []
        for idx, hour in enumerate(WORKDAY_HOUR_BUCKETS):
            lbl = tk.Label(
                panel,
                text=f"{self._hour_bucket_label(hour)}  -",
                font=("Consolas", font_size, "bold"),
                bg=bg,
                fg="#eef2ff",
                anchor="e",
                width=13,
            )
            lbl.grid(row=(idx % 5) + 1, column=idx // 5, sticky="e", padx=(6 if idx // 5 else 0, 0), pady=1)
            labels.append(lbl)
        return panel, labels

    def _create_process_card_grid(self, parent, s):
        parent.grid_columnconfigure(len(parent.winfo_children()), weight=1)

        card = tk.Frame(parent, bg=s["c"], relief="raised", bd=2, height=280)
        card.pack(side="left", fill="both", expand=True, padx=5)
        card.pack_propagate(False)

        tk.Label(card, text=f"{s['i']} {s['full']}", font=("Arial", 14, "bold"), 
                bg=s["c"], fg="white").pack(fill="x", padx=10, pady=(10, 5))

        center_frame = tk.Frame(card, bg=s["c"])
        center_frame.pack(expand=True, fill="both")

        m2_frame = tk.Frame(center_frame, bg=s["c"])
        m2_frame.pack(side="left", expand=True, fill="both")

        m2 = tk.Label(m2_frame, text="0,00", font=("Arial", 32, "bold"), bg=s["c"], fg="white")
        m2.pack(side="left", expand=True)
        tk.Label(m2_frame, text="m²", font=("Arial", 14), bg=s["c"], fg="white").pack(side="left", padx=(2, 12))

        hourly_panel, hourly_labels = self._create_hourly_speed_panel(center_frame, s["c"], font_size=9, title_size=9)
        hourly_panel.pack(side="right", fill="y", padx=(4, 12), pady=(4, 2))

        tk.Frame(card, bg="white", height=2).pack(fill="x", padx=10, pady=5)

        info_frame = tk.Frame(card, bg=s["c"])
        info_frame.pack(fill="x", padx=10, pady=5)

        spd = tk.Label(info_frame, text="⚡ Hız: 0,0 m²/saat", font=("Arial", 11, "bold"), 
                      bg=s["c"], fg="white", anchor="w")
        spd.pack(fill="x", pady=1)

        cnt = tk.Label(info_frame, text="📋 Sipariş: 0 | Kapak: 0 | Gün: 0", font=("Arial", 10), 
                      bg=s["c"], fg="#e0e0e0", anchor="w")
        cnt.pack(fill="x", pady=1)
        self.cards[s["n"]] = {"card_frame": card, "s": s, "m2": m2, "spd": spd, "cnt": cnt,
                             "hourly": hourly_labels,
                             "fab": None, "kargo": None, "freight": None}

    def _create_process_card_big(self, parent, s):
        card = tk.Frame(parent, bg=s["c"], relief="raised", bd=2)
        card.pack(fill="both", expand=True)

        tk.Label(card, text=f"{s['i']} {s['full']}", font=("Arial", 24, "bold"), 
                bg=s["c"], fg="white").pack(fill="x", padx=20, pady=15)

        center = tk.Frame(card, bg=s["c"])
        center.pack(expand=True, fill="both")

        val_frame = tk.Frame(center, bg=s["c"])
        val_frame.pack(side="left", expand=True, fill="both")

        m2 = tk.Label(val_frame, text="0,00", font=("Arial", 72, "bold"), bg=s["c"], fg="white")
        m2.pack(side="left", expand=True)
        tk.Label(val_frame, text="m²", font=("Arial", 24), bg=s["c"], fg="white").pack(side="left", padx=(5, 18))

        hourly_panel, hourly_labels = self._create_hourly_speed_panel(center, s["c"], font_size=12, title_size=12)
        hourly_panel.pack(side="right", fill="y", padx=(8, 30), pady=(0, 6))

        tk.Frame(card, bg="white", height=2).pack(fill="x", padx=30, pady=10)

        info = tk.Frame(card, bg=s["c"])
        info.pack(fill="x", padx=30, pady=10)

        spd = tk.Label(info, text="⚡ Hız: 0,0 m²/saat", font=("Arial", 16, "bold"), 
                      bg=s["c"], fg="white", anchor="center")
        spd.pack(fill="x", pady=2)

        cnt = tk.Label(info, text="📋 Sipariş: 0 | Kapak: 0 | Gün: 0", font=("Arial", 14), 
                      bg=s["c"], fg="#e0e0e0", anchor="center")
        cnt.pack(fill="x", pady=2)
        self.cards[s["n"]] = {"card_frame": card, "s": s, "m2": m2, "spd": spd, "cnt": cnt,
                             "hourly": hourly_labels,
                             "fab": None, "kargo": None, "freight": None}

    def _create_waiting_card_grid(self, parent, key, w):
        card = tk.Frame(parent, bg=w["c"], relief="raised", bd=2, height=140)
        card.pack(side="left", fill="both", expand=True, padx=5)
        card.pack_propagate(False)

        tk.Label(card, text=f"{w['i']} {w['l']}", font=("Arial", 12, "bold"), 
                bg=w["c"], fg="#333").pack(fill="x", padx=10, pady=(8, 4))

        row = tk.Frame(card, bg=w["c"])
        row.pack(fill="x", padx=10, pady=2)

        aralik_frame = tk.Frame(row, bg=w["c"])
        aralik_frame.pack(side="left", expand=True)
        tk.Label(aralik_frame, text="Aralık", font=("Arial", 10, "bold"), bg=w["c"], fg="#333").pack()
        m2_range = tk.Label(aralik_frame, text="0,00", font=("Arial", 16, "bold"), bg=w["c"], fg="#333")
        m2_range.pack()
        tk.Label(aralik_frame, text="m²", font=("Arial", 9), bg=w["c"], fg="#333").pack()

        genel_frame = tk.Frame(row, bg=w["c"])
        genel_frame.pack(side="left", expand=True)
        tk.Label(genel_frame, text="Genel Toplam", font=("Arial", 10, "bold"), bg=w["c"], fg="#000").pack()
        m2_total = tk.Label(genel_frame, text="0,00", font=("Arial", 16, "bold"), bg=w["c"], fg="#000")
        m2_total.pack()
        tk.Label(genel_frame, text="m²", font=("Arial", 9), bg=w["c"], fg="#000").pack()

        cnt = tk.Label(card, text="0 Dosya", font=("Arial", 10), bg=w["c"], fg="#444", anchor="center")
        cnt.pack(fill="x", padx=10, pady=(2, 8))

        self.waiting_cards[key] = {"card_frame": card, "w": w, "m2_total": m2_total, 
                                   "m2_range": m2_range, "cnt": cnt}

    def _create_waiting_card_big(self, parent, key, w):
        card = tk.Frame(parent, bg=w["c"], relief="raised", bd=2)
        card.pack(fill="both", expand=True)

        tk.Label(card, text=f"{w['i']} {w['l']}", font=("Arial", 20, "bold"), 
                bg=w["c"], fg="#333").pack(fill="x", padx=20, pady=15)

        center = tk.Frame(card, bg=w["c"])
        center.pack(expand=True, fill="both")

        values = tk.Frame(center, bg=w["c"])
        values.pack(expand=True)

        aralik = tk.Frame(values, bg=w["c"])
        aralik.pack(side="left", padx=30)
        tk.Label(aralik, text="ARALIK", font=("Arial", 12, "bold"), bg=w["c"], fg="#333").pack()
        m2_range = tk.Label(aralik, text="0,00", font=("Arial", 36, "bold"), bg=w["c"], fg="#333")
        m2_range.pack()
        tk.Label(aralik, text="m²", font=("Arial", 14), bg=w["c"], fg="#333").pack()

        genel = tk.Frame(values, bg=w["c"])
        genel.pack(side="left", padx=30)
        tk.Label(genel, text="GENEL TOPLAM", font=("Arial", 12, "bold"), bg=w["c"], fg="#000").pack()
        m2_total = tk.Label(genel, text="0,00", font=("Arial", 36, "bold"), bg=w["c"], fg="#000")
        m2_total.pack()
        tk.Label(genel, text="m²", font=("Arial", 14), bg=w["c"], fg="#000").pack()

        cnt = tk.Label(card, text="0 Dosya", font=("Arial", 14), bg=w["c"], fg="#444", anchor="center")
        cnt.pack(fill="x", padx=20, pady=10)

        self.waiting_cards[key] = {"card_frame": card, "w": w, "m2_total": m2_total,
                                   "m2_range": m2_range, "cnt": cnt}

    def _create_side_info_card(self, parent, title, value_key, accent, row, col, *, width_wrap=118):
        card = tk.Frame(parent, bg="#0f172a", highlightbackground="#334155", highlightthickness=1, bd=0)
        card.grid(row=row, column=col, padx=6, pady=6, sticky="nsew")

        tk.Frame(card, bg=accent, height=4).pack(fill="x")

        body = tk.Frame(card, bg="#0f172a")
        body.pack(fill="both", expand=True, padx=10, pady=10)

        tk.Label(
            body,
            text=title,
            font=("Arial", 8, "bold"),
            bg="#0f172a",
            fg="#7c8aa5",
            anchor="w",
        ).pack(fill="x")

        value_lbl = tk.Label(
            body,
            text="--",
            font=("Arial", 10, "bold"),
            bg="#0f172a",
            fg="white",
            anchor="w",
            justify="left",
            wraplength=width_wrap,
        )
        value_lbl.pack(fill="x", pady=(8, 0))
        self.smart_labels[value_key] = value_lbl

    def _create_stage_stat_card(self, parent, stage, row, col):
        card = tk.Frame(parent, bg="#0f172a", highlightbackground="#334155", highlightthickness=1, bd=0)
        card.grid(row=row, column=col, padx=6, pady=6, sticky="nsew")

        tk.Frame(card, bg=stage["c"], height=4).pack(fill="x")

        body = tk.Frame(card, bg="#0f172a")
        body.pack(fill="both", expand=True, padx=10, pady=10)

        tk.Label(
            body,
            text=stage["l"].upper(),
            font=("Arial", 9, "bold"),
            bg="#0f172a",
            fg=stage["c"],
            anchor="w",
        ).pack(fill="x")

        l_m2 = tk.Label(
            body,
            text="0,00",
            font=("Arial", 16, "bold"),
            bg="#0f172a",
            fg="white",
            anchor="w",
        )
        l_m2.pack(fill="x", pady=(8, 0))

        tk.Label(
            body,
            text="m²",
            font=("Arial", 8),
            bg="#0f172a",
            fg="#94a3b8",
            anchor="w",
        ).pack(fill="x")

        l_spd = tk.Label(
            body,
            text="0,0 m²/sa",
            font=("Arial", 9, "bold"),
            bg="#0f172a",
            fg="#e2e8f0",
            anchor="w",
        )
        l_spd.pack(fill="x", pady=(8, 0))

        l_cnt = tk.Label(
            body,
            text="0 sipariş | 0 kapak",
            font=("Arial", 8),
            bg="#0f172a",
            fg="#7c8aa5",
            anchor="w",
            justify="left",
            wraplength=118,
        )
        l_cnt.pack(fill="x", pady=(4, 0))

        self.stage_stat_labels[stage["n"]] = {"m2": l_m2, "speed": l_spd, "count": l_cnt}

    def _build_right_panel(self, parent):
        tk.Label(parent, text="ÜRETİM ANALİZİ", font=("Arial", 16, "bold"), 
                bg="#1e293b", fg="white").pack(pady=15)
        tk.Label(parent, text="AKILLI İÇGÖRÜLER", font=("Arial", 13, "bold"), 
                bg="#1e293b", fg="#94a3b8").pack(pady=(2, 10))

        stats_canvas = tk.Canvas(parent, bg="#1e293b", highlightthickness=0)
        stats_scrollbar = tk.Scrollbar(parent, orient="vertical", command=stats_canvas.yview)
        stats_frame = tk.Frame(stats_canvas, bg="#1e293b")
        stats_canvas.configure(yscrollcommand=stats_scrollbar.set)
        stats_window = stats_canvas.create_window((0, 0), window=stats_frame, anchor="nw")
        stats_frame.bind("<Configure>", lambda e: stats_canvas.configure(scrollregion=stats_canvas.bbox("all")))
        stats_canvas.bind("<Configure>", lambda e: stats_canvas.itemconfigure(stats_window, width=e.width))

        stats_scrollbar.pack(side="right", fill="y")
        stats_canvas.pack(side="left", fill="both", expand=True)

        smart_card = tk.Frame(stats_frame, bg="#0f172a", highlightbackground="#334155",
                              highlightthickness=1, bd=0)
        smart_card.pack(fill="x", padx=12, pady=(0, 12))

        tk.Label(smart_card, text="Operasyon Sağlığı", font=("Arial", 12, "bold"),
                bg="#0f172a", fg="white").pack(anchor="w", padx=12, pady=(12, 2))

        score_row = tk.Frame(smart_card, bg="#0f172a")
        score_row.pack(fill="x", padx=12, pady=(2, 8))

        self.smart_labels["score"] = tk.Label(
            score_row,
            text="--",
            font=("Arial", 28, "bold"),
            bg="#0f172a",
            fg="#10b981",
        )
        self.smart_labels["score"].pack(side="left")

        score_text_frame = tk.Frame(score_row, bg="#0f172a")
        score_text_frame.pack(side="left", padx=10)

        self.smart_labels["score_caption"] = tk.Label(
            score_text_frame,
            text="Veri bekleniyor",
            font=("Arial", 11, "bold"),
            bg="#0f172a",
            fg="white",
            anchor="w",
        )
        self.smart_labels["score_caption"].pack(anchor="w")

        self.smart_labels["score_subtitle"] = tk.Label(
            score_text_frame,
            text="Dashboard ilk yüklemeyi bekliyor",
            font=("Arial", 9),
            bg="#0f172a",
            fg="#94a3b8",
            anchor="w",
            justify="left",
        )
        self.smart_labels["score_subtitle"].pack(anchor="w")

        summary_box = tk.Frame(smart_card, bg="#0f172a")
        summary_box.pack(fill="x", padx=6, pady=(0, 10))
        summary_box.grid_columnconfigure(0, weight=1)
        summary_box.grid_columnconfigure(1, weight=1)

        smart_items = [
            ("Toplam Bekleyen Yük", "backlog", "#22c55e"),
            ("Darboğaz", "bottleneck", "#f59e0b"),
            ("Akış Dengesi", "flow", "#3b82f6"),
            ("Teslim Riski", "risk", "#ef4444"),
            ("En Verimli Aşama", "fastest", "#8b5cf6"),
            ("Tahmini Temizleme", "eta", "#14b8a6"),
        ]
        for idx, (title, key, accent) in enumerate(smart_items):
            self._create_side_info_card(summary_box, title, key, accent, idx // 2, idx % 2)

        recommendation_card = tk.Frame(stats_frame, bg="#0f172a", highlightbackground="#334155",
                                       highlightthickness=1, bd=0)
        recommendation_card.pack(fill="x", padx=12, pady=(0, 12))
        tk.Label(recommendation_card, text="Canlı Öneriler", font=("Arial", 12, "bold"),
                bg="#0f172a", fg="white").pack(anchor="w", padx=12, pady=(12, 8))

        self.smart_recommendation_labels = []
        for _ in range(3):
            lbl = tk.Label(
                recommendation_card,
                text="• Analiz hazırlanıyor...",
                font=("Arial", 9),
                bg="#0f172a",
                fg="#cbd5e1",
                justify="left",
                wraplength=260,
                anchor="w",
            )
            lbl.pack(fill="x", padx=12, pady=(0, 8))
            self.smart_recommendation_labels.append(lbl)

        tk.Label(stats_frame, text="AŞAMA İSTATİSTİKLERİ", font=("Arial", 13, "bold"), 
                bg="#1e293b", fg="#94a3b8").pack(pady=(2, 10))

        stage_grid = tk.Frame(stats_frame, bg="#1e293b")
        stage_grid.pack(fill="x", padx=6, pady=(0, 12))
        stage_grid.grid_columnconfigure(0, weight=1)
        stage_grid.grid_columnconfigure(1, weight=1)

        self.stage_stat_labels = {}
        for idx, s in enumerate(self.stages):
            self._create_stage_stat_card(stage_grid, s, idx // 2, idx % 2)

    def _apply_stage_result(self, token, stage_name, result):
        if self._is_closing or token != self._refresh_token:
            return

        m2_value = float(result.get("m2", 0.0) or 0.0)
        speed_value = float(result.get("speed", 0.0) or 0.0)
        count_value = int(result.get("count", 0) or 0)
        adet_value = int(result.get("adet", 0) or 0)
        day_value = max(1, int(result.get("days", 1) or 1))

        if stage_name in self.stage_stat_labels:
            self.stage_stat_labels[stage_name]["m2"].config(
                text=result.get("m2_text", self._format_number(m2_value, 2))
            )
            self.stage_stat_labels[stage_name]["speed"].config(
                text=result.get("stage_speed_text", f"{self._format_number(speed_value, 1)} m²/sa")
            )
            self.stage_stat_labels[stage_name]["count"].config(
                text=result.get("stage_count_text", result.get("count_text", f"{count_value} sipariş | {adet_value} kapak | {day_value} gün"))
            )

        d = self.cards.get(stage_name)
        if not d:
            return

        d["m2"].config(text=result.get("m2_text", self._format_number(m2_value, 2)))
        d["spd"].config(text=result.get("speed_text", f"⚡ Hız: {self._format_number(speed_value, 1)} m²/saat"))
        d["cnt"].config(text=result.get("count_text", f"📋 Sipariş: {count_value} | Kapak: {adet_value} | Gün: {day_value}"))
        hourly_rows = result.get("hourly_speeds") or []
        hourly_labels = d.get("hourly") or []
        for idx, lbl in enumerate(hourly_labels):
            row = hourly_rows[idx] if idx < len(hourly_rows) else {}
            label = row.get("label", self._hour_bucket_label(WORKDAY_HOUR_BUCKETS[idx]))
            speed = float(row.get("speed", 0.0) or 0.0)
            lbl.config(text=f"{label}  {self._format_number(speed, 1)}")

        if d["kargo"] and result.get("kargo_text"):
            d["kargo"].config(text=result["kargo_text"])
        if d["fab"] and result.get("fab_text"):
            d["fab"].config(text=result["fab_text"])
        if d["freight"] and result.get("freight_text"):
            d["freight"].config(text=result["freight_text"])

        def on_proc_click(e, t=result["title"], w=result["where_clause"]):
            self._show_detail_popup(t, w)

        d["card_frame"].config(cursor="hand2")
        d["card_frame"].bind("<Button-1>", on_proc_click)
        d["m2"].bind("<Button-1>", on_proc_click)

    def _apply_waiting_result(self, token, key, result):
        if self._is_closing or token != self._refresh_token:
            return
        wd = self.waiting_cards.get(key)
        if not wd:
            return

        total_m2_value = float(result.get("total_m2", 0.0) or 0.0)
        today_m2_value = float(result.get("today_m2", 0.0) or 0.0)
        today_count_value = int(result.get("today_count", 0) or 0)
        total_count_value = int(result.get("total_count", 0) or 0)

        wd["m2_total"].config(text=result.get("m2_total_text", self._format_number(total_m2_value, 2)))
        wd["m2_range"].config(text=result.get("m2_range_text", self._format_number(today_m2_value, 2)))
        wd["cnt"].config(text=result.get("count_text", f"Aralık: {today_count_value} | Σ Toplam Dosya: {total_count_value}"))

        def on_wait_today_click(e, t=result["today_title"], q=result["range_cond"]):
            self._show_detail_popup(t, q)

        def on_wait_total_click(e, t=result["total_title"], q=result["field_cond"]):
            self._show_detail_popup(t, q)

        wd["card_frame"].config(cursor="hand2")
        wd["card_frame"].bind("<Button-1>", on_wait_today_click)
        wd["m2_range"].bind("<Button-1>", on_wait_today_click)
        wd["m2_total"].bind("<Button-1>", on_wait_total_click)
        wd["cnt"].bind("<Button-1>", on_wait_today_click)

    def _build_smart_analysis(self, stage_stats, waiting_stats, delivery_risk, calendar_days):
        backlog_total_m2 = sum(v.get("total_m2", 0.0) for v in waiting_stats.values())
        backlog_total_count = sum(v.get("total_count", 0) for v in waiting_stats.values())

        bottleneck_key = None
        bottleneck = None
        if waiting_stats:
            bottleneck_key, bottleneck = max(
                waiting_stats.items(),
                key=lambda item: (item[1].get("total_m2", 0.0), item[1].get("total_count", 0)),
            )

        fastest = None
        stage_values = [v for v in stage_stats.values() if v.get("count", 0) > 0 or v.get("m2", 0.0) > 0]
        if stage_values:
            fastest = max(stage_values, key=lambda item: item.get("speed", 0.0))

        onay_m2 = stage_stats.get("ONAY", {}).get("m2", 0.0)
        sevk_m2 = stage_stats.get("SEVK", {}).get("m2", 0.0)
        if onay_m2 > 0:
            flow_ratio = sevk_m2 / onay_m2
        else:
            flow_ratio = 1.0 if sevk_m2 <= 0 else 0.0

        score = 100
        if backlog_total_m2 >= 250:
            score -= 20
        elif backlog_total_m2 >= 100:
            score -= 12
        elif backlog_total_m2 >= 40:
            score -= 6

        risk_count = int(delivery_risk.get("count", 0) or 0)
        if risk_count:
            score -= min(22, 6 + risk_count * 2)

        bottleneck_m2 = float((bottleneck or {}).get("total_m2", 0.0) or 0.0)
        if bottleneck_m2 >= 100:
            score -= 14
        elif bottleneck_m2 >= 40:
            score -= 7

        if flow_ratio < 0.50:
            score -= 14
        elif flow_ratio < 0.80:
            score -= 7

        if fastest and fastest.get("speed", 0.0) >= 12:
            score += 4

        score = max(0, min(100, score))

        if score >= 80:
            score_caption = "Akış sağlıklı"
            score_color = "#10b981"
        elif score >= 60:
            score_caption = "Yakın takip gerekli"
            score_color = "#f59e0b"
        else:
            score_caption = "Müdahale gerekli"
            score_color = "#ef4444"

        bottleneck_stage = self._stage_for_waiting_key(bottleneck_key) if bottleneck_key else None
        bottleneck_stage_name = bottleneck_stage["l"] if bottleneck_stage else ((bottleneck or {}).get("label") or "—")
        bottleneck_speed = 0.0
        if bottleneck_stage:
            bottleneck_speed = float(stage_stats.get(bottleneck_stage["n"], {}).get("speed", 0.0) or 0.0)
        eta_days = bottleneck_m2 / max(bottleneck_speed * WORKING_HOURS_PER_DAY, 0.1) if bottleneck_m2 > 0 else 0.0

        recommendations = []
        if risk_count > 0:
            recommendations.append(
                f"Gecikmiş sevk riski bulunan {risk_count} sipariş var. Önce sevk kapanışını hızlandırın."
            )
        if bottleneck and bottleneck_m2 > 0:
            recommendations.append(
                f"{bottleneck_stage_name} aşamasında {self._format_number(bottleneck_m2, 2)} m² bekliyor. Kapasite kaydırması düşünün."
            )
        if onay_m2 > 0 and flow_ratio < 0.8:
            recommendations.append(
                f"Akış dengesi düşük. Sevk/Onay oranı %{int(round(flow_ratio * 100))}; çıkış hattını destekleyin."
            )
        if fastest:
            fastest_speed = float(fastest.get("speed", 0.0) or 0.0)
            recommendations.append(
                f"En iyi hız {(fastest.get('label') or next((s['l'] for s in self.stages if s['n'] == fastest.get('name')), '—'))} aşamasında: {self._format_number(fastest_speed, 1)} m²/saat. Benzer iş akışını diğer aşamalara taşıyın."
            )
        if not recommendations:
            recommendations.append("Dashboard verileri dengeli görünüyor. Mevcut akışı koruyup rutin yenilemeyi sürdürün.")

        while len(recommendations) < 3:
            recommendations.append("Ek öneri için daha fazla hareket verisi bekleniyor.")

        backlog_text = (
            f"{self._format_number(backlog_total_m2, 2)} m²  |  {backlog_total_count} dosya"
            if backlog_total_m2 or backlog_total_count
            else "Bekleyen üretim yükü görünmüyor"
        )
        bottleneck_text = (
            f"{bottleneck_stage_name}: {self._format_number(bottleneck_m2, 2)} m²  |  {int((bottleneck or {}).get('total_count', 0) or 0)} dosya"
            if bottleneck
            else "Darboğaz tespit edilmedi"
        )
        flow_text = (
            f"Sevk / Onay oranı %{int(round(flow_ratio * 100))}  |  Aralık {calendar_days} gün"
            if onay_m2 or sevk_m2
            else "Akış oranı için veri bulunamadı"
        )
        risk_text = (
            f"{risk_count} gecikmiş sevk  |  {self._format_number(float(delivery_risk.get('m2', 0.0) or 0.0), 2)} m²"
            if risk_count
            else "Gecikmiş sevk riski görünmüyor"
        )
        fastest_label = ((fastest or {}).get("label") or next((s["l"] for s in self.stages if s["n"] == (fastest or {}).get("name")), "—"))
        fastest_text = (
            f"{fastest_label}  |  {self._format_number(float((fastest or {}).get('speed', 0.0) or 0.0), 1)} m²/saat"
            if fastest
            else "Hız kıyaslaması için veri yok"
        )
        eta_text = (
            f"{bottleneck_stage_name} yükü yaklaşık {self._format_number(eta_days, 1)} iş günü"
            if bottleneck and bottleneck_m2 > 0 and bottleneck_speed > 0
            else "Tahmini temizleme süresi hesaplanamadı"
        )

        return {
            "score": str(int(round(score))),
            "score_caption": score_caption,
            "score_subtitle": f"Toplam bekleyen yük {self._format_number(backlog_total_m2, 2)} m²",
            "score_color": score_color,
            "backlog": backlog_text,
            "bottleneck": bottleneck_text,
            "flow": flow_text,
            "risk": risk_text,
            "fastest": fastest_text,
            "eta": eta_text,
            "recommendations": recommendations[:3],
        }

    def _apply_smart_analysis(self, token, analysis):
        if self._is_closing or token != self._refresh_token:
            return

        score_color = analysis.get("score_color", "#10b981")
        if "score" in self.smart_labels:
            self.smart_labels["score"].config(text=analysis.get("score", "--"), fg=score_color)
        if "score_caption" in self.smart_labels:
            self.smart_labels["score_caption"].config(text=analysis.get("score_caption", "Veri bekleniyor"))
        if "score_subtitle" in self.smart_labels:
            self.smart_labels["score_subtitle"].config(text=analysis.get("score_subtitle", ""))

        for key in ("backlog", "bottleneck", "flow", "risk", "fastest", "eta"):
            if key in self.smart_labels:
                self.smart_labels[key].config(text=analysis.get(key, "--"))

        for idx, lbl in enumerate(self.smart_recommendation_labels):
            text = analysis.get("recommendations", [])
            line = text[idx] if idx < len(text) else "Ek öneri için veri bekleniyor."
            lbl.config(text=f"• {line}")

    def _query_stage_aggregates(
        self,
        cur,
        start_date_str,
        end_date_str,
        siparis_tarih_expr,
        onay_var_expr,
        onay_status_expr,
        onay_date_expr,
        onay_effective_date_expr,
    ):
        cols = self._siparisler_columns(cur)
        # ONAY için ONAY_DT kolonu olsa bile boş olabilir;
        # gerçek tarih ONAYTARIHI'nda saklı olabilir. Bu yüzden
        # COALESCE(ONAY_DT, onay_effective_date_expr) kullan.
        onay_dt_expr = onay_effective_date_expr
        fast_date_map = {
            "ONAY": onay_dt_expr,
            "KESIM": self._stage_date_expr_dyn(cur, "KESIM"),
            "ETIKET": self._stage_date_expr_dyn(cur, "ETIKET"),
            "MEMBRAN": self._stage_date_expr_dyn(cur, "MEMBRAN"),
            "PAKET": self._stage_date_expr_dyn(cur, "PAKET"),
            "SEVK": self._stage_date_expr_dyn(cur, "SEVK"),
        }
        non_cancelled = "(IPTAL IS NULL OR IPTAL = '')"
        union_parts = []
        for key in ("ONAY", "KESIM", "ETIKET", "MEMBRAN", "PAKET", "SEVK"):
            dt_expr = fast_date_map[key]
            union_parts.append(
                f"""
                SELECT '{key}' AS STAGE_KEY,
                       {self.TOTAL_M2_EXPR} AS M2_VAL,
                       {self.TOTAL_ADET_EXPR} AS ADET_VAL,
                       {dt_expr} AS STAGE_DT
                FROM SIPARISLER WITH (NOLOCK)
                WHERE {non_cancelled}
                  AND {dt_expr} >= CAST(? AS DATETIME2)
                  AND {dt_expr} <= CAST(? AS DATETIME2)
                """
            )
        sql = f"""
        SELECT
            STAGE_KEY,
            ISNULL(SUM(M2_VAL), 0) AS M2_TOTAL,
            COUNT(*) AS ROW_COUNT,
            ISNULL(SUM(ADET_VAL), 0) AS ADET_TOTAL,
            COUNT(DISTINCT CAST(STAGE_DT AS DATE)) AS ACTIVE_DAYS,
            SUM(CASE WHEN CAST(STAGE_DT AS DATE) = CAST(GETDATE() AS DATE) THEN 1 ELSE 0 END) AS TODAY_COUNT
        FROM (
            {" UNION ALL ".join(union_parts)}
        ) AS stage_rows
        GROUP BY STAGE_KEY
        """
        stage_order = [
            ("ONAY", "Onay"),
            ("KESIM", "Kesim"),
            ("ETIKET", "Etiket"),
            ("MEMBRAN", "Membran"),
            ("PAKET", "Paket"),
            ("SEVK", "Sevk"),
        ]
        cur.execute(sql, (start_date_str, end_date_str) * 6)
        rows = cur.fetchall()
        result = {
            stage_key: {"label": label, "m2": 0.0, "count": 0, "adet": 0, "active_days": 0, "work_hours": 0.0, "speed": 0.0}
            for stage_key, label in stage_order
        }
        labels = dict(stage_order)
        for row in rows:
            stage_key = str(row[0] or "")
            label = labels.get(stage_key, stage_key)
            m2_total = float(row[1] or 0)
            count = int(float(row[2] or 0))
            adet = int(float(row[3] or 0))
            active_days = int(float(row[4] or 0)) or (1 if count else 0)
            has_today = bool(int(float(row[5] or 0)))
            work_hours = self._work_hours_for_active_days(active_days, has_today)
            result[stage_key] = {
                "label": label,
                "m2": m2_total,
                "count": count,
                "adet": adet,
                "active_days": active_days,
                "work_hours": work_hours,
                "speed": (m2_total / work_hours) if work_hours > 0 else 0.0,
            }

        for stage_key in result:
            result[stage_key]["hourly_speeds"] = [
                {"hour": hour, "label": self._hour_bucket_label(hour), "m2": 0.0, "count": 0, "speed": 0.0}
                for hour in WORKDAY_HOUR_BUCKETS
            ]

        hourly_sql = f"""
        SELECT
            STAGE_KEY,
            DATEPART(HOUR, STAGE_DT) AS HOUR_BUCKET,
            ISNULL(SUM(M2_VAL), 0) AS M2_TOTAL,
            COUNT(*) AS ROW_COUNT,
            COUNT(DISTINCT CAST(STAGE_DT AS DATE)) AS ACTIVE_DAYS,
            SUM(CASE WHEN CAST(STAGE_DT AS DATE) = CAST(GETDATE() AS DATE) THEN 1 ELSE 0 END) AS TODAY_COUNT
        FROM (
            {" UNION ALL ".join(union_parts)}
        ) AS stage_rows
        WHERE DATEPART(HOUR, STAGE_DT) BETWEEN 8 AND 17
          AND (DATEPART(HOUR, STAGE_DT) < 17 OR DATEPART(MINUTE, STAGE_DT) <= 30)
        GROUP BY STAGE_KEY, DATEPART(HOUR, STAGE_DT)
        """
        cur.execute(hourly_sql, (start_date_str, end_date_str) * 6)
        for row in cur.fetchall():
            stage_key = str(row[0] or "")
            hour = int(row[1] or 0)
            if stage_key not in result or hour not in WORKDAY_HOUR_BUCKETS:
                continue
            m2_total = float(row[2] or 0)
            count = int(float(row[3] or 0))
            active_days = int(float(row[4] or 0)) or (1 if count else 0)
            has_today = bool(int(float(row[5] or 0)))
            work_hours = self._hour_bucket_net_hours_for_active_days(hour, active_days, has_today)
            idx = WORKDAY_HOUR_BUCKETS.index(hour)
            result[stage_key]["hourly_speeds"][idx] = {
                "hour": hour,
                "label": self._hour_bucket_label(hour),
                "m2": m2_total,
                "count": count,
                "speed": (m2_total / work_hours) if work_hours > 0 else 0.0,
            }
        return result

    def _query_waiting_aggregates(self, cur, start_date_str, end_date_str, siparis_tarih_expr, onay_var_expr):
        """
        Tüm bekleyen aşamaları tek tablo taramasıyla hesapla.
        Önceki sürüm UNION ALL ile SIPARISLER tablosunu 6 kez tarıyordu;
        bu sürüm tek SELECT içinde CASE toplamları üretir.
        """
        keys = list(self.waiting_defs.keys())
        select_parts = []
        key_meta = []
        stage_exprs = self._waiting_stage_exprs(cur)
        done_exprs  = self._waiting_stage_done_exprs(cur)

        for key in keys:
            field_cond = self._waiting_where_fast(
                key,
                siparis_tarih_expr,
                onay_var_expr,
                stage_exprs,
                done_exprs,
            )
            range_date_expr = self._waiting_range_date_expr_fast(key, stage_exprs, siparis_tarih_expr)
            range_cond = (
                f"({field_cond}) AND {range_date_expr} >= CAST('{start_date_str}' AS DATETIME2)"
                f" AND {range_date_expr} <= CAST('{end_date_str}' AS DATETIME2)"
            )

            select_parts.extend([
                f"ISNULL(SUM(CASE WHEN {field_cond} THEN {self.TOTAL_M2_EXPR} ELSE 0 END), 0) AS [{key}_TOTAL_M2]",
                f"ISNULL(SUM(CASE WHEN {field_cond} THEN 1 ELSE 0 END), 0) AS [{key}_TOTAL_COUNT]",
                f"ISNULL(SUM(CASE WHEN {field_cond} THEN {self.TOTAL_ADET_EXPR} ELSE 0 END), 0) AS [{key}_TOTAL_ADET]",
                f"ISNULL(SUM(CASE WHEN {range_cond} THEN {self.TOTAL_M2_EXPR} ELSE 0 END), 0) AS [{key}_RANGE_M2]",
                f"ISNULL(SUM(CASE WHEN {range_cond} THEN 1 ELSE 0 END), 0) AS [{key}_RANGE_COUNT]",
                f"ISNULL(SUM(CASE WHEN {range_cond} THEN {self.TOTAL_ADET_EXPR} ELSE 0 END), 0) AS [{key}_RANGE_ADET]",
            ])
            key_meta.append(key)

        candidate_where = "(" + " OR ".join(
            f"({self._waiting_where_fast(key, siparis_tarih_expr, onay_var_expr, stage_exprs, done_exprs)})"
            for key in keys
        ) + ")"
        sql = f"""
            SELECT
                {', '.join(select_parts)}
            FROM SIPARISLER WITH (NOLOCK)
            WHERE {candidate_where}
        """
        cur.execute(sql)
        row = cur.fetchone()

        result = {}
        idx = 0
        for key in key_meta:
            waiting = self.waiting_defs[key]
            total_m2 = float(row[idx] if row and row[idx] is not None else 0); idx += 1
            total_count = int(float(row[idx] if row and row[idx] is not None else 0)); idx += 1
            total_adet = int(float(row[idx] if row and row[idx] is not None else 0)); idx += 1
            range_m2 = float(row[idx] if row and row[idx] is not None else 0); idx += 1
            range_count = int(float(row[idx] if row and row[idx] is not None else 0)); idx += 1
            range_adet = int(float(row[idx] if row and row[idx] is not None else 0)); idx += 1
            result[key] = {
                "label": waiting["l"],
                "total_m2": total_m2,
                "total_count": total_count,
                "total_adet": total_adet,
                "range_m2": range_m2,
                "range_count": range_count,
                "range_adet": range_adet,
            }
        return result

    def _query_delivery_risk(self, cur, teslim_expr, sevk_expr):
        if teslim_expr == "NULL" or sevk_expr == "NULL":
            return {"count": 0, "m2": 0.0}

        data_start_filter = ""
        if WAITING_DATA_START_DATE:
            data_start_filter = f"AND CAST({teslim_expr} AS DATE) >= '{WAITING_DATA_START_DATE}'"

        cur.execute(
            f"""
            SELECT COUNT(*), ISNULL(SUM({self.TOTAL_M2_EXPR}), 0)
            FROM SIPARISLER
            WHERE (IPTAL IS NULL OR IPTAL = '')
              AND {teslim_expr} IS NOT NULL
              {data_start_filter}
              AND CAST({teslim_expr} AS DATE) < CAST(GETDATE() AS DATE)
              AND {sevk_expr} IS NULL
            """
        )
        row = cur.fetchone()
        return {
            "count": int(row[0] or 0) if row else 0,
            "m2": float(row[1] or 0) if row else 0.0,
        }

    def _prefetch_to_shared_cache(self, cache_key, query_fn, args=(), kwargs=None, ttl=300):
        """Sorguyu ayrı bir bağlantıda çalıştır ve sonucu paylaşılan önbelleğe yaz.
        Arka plan thread'inden çağrılır."""
        if kwargs is None:
            kwargs = {}
        try:
            if get_dashboard_cache(cache_key, ttl) is not None:
                return
            with self.db_manager.sql_conn(autocommit=True) as conn:
                cur = conn.cursor()
                try:
                    cur.execute("SET TRANSACTION ISOLATION LEVEL READ UNCOMMITTED")
                except Exception:
                    pass
                result = query_fn(cur, *args, **kwargs)
                set_dashboard_cache(cache_key, result)
        except Exception as e:
            logger.debug("Prefetch hatası (%s): %s", cache_key, e)

    def _build_snapshot_from_cursor(self, cur, st, en, light_mode=False):
        siparis_tarih_expr = self._siparis_tarih_expr_dyn(cur)
        onay_var_expr = self._onay_var_expr_dyn(cur)
        onay_status_expr = self._onay_status_expr_dyn(cur)
        onay_date_expr = self._onay_date_expr_dyn(cur)
        onay_effective_date_expr = self._onay_effective_date_expr_dyn(cur)
        teslim_expr = self._teslim_tarih_expr_dyn(cur)
        sevk_expr = self._sevk_tarih_expr_dyn(cur)

        start_date_str = st.strftime("%Y-%m-%d")
        end_date_str = en.strftime("%Y-%m-%d 23:59:59")
        calendar_days = (en - st).days + 1

        shared_stage_key = self._shared_query_key("stage_stats", st, en)
        shared_waiting_key = self._shared_query_key("waiting_stats", st, en)

        # Aşama ve bekleme sorgularını paralel olarak başlat
        _prefetch_threads = []
        if get_dashboard_cache(shared_stage_key, self.SHARED_STAGE_CACHE_TTL) is None:
            _t = Thread(
                target=self._prefetch_to_shared_cache,
                kwargs={
                    "cache_key": shared_stage_key,
                    "query_fn": self._query_stage_aggregates,
                    "args": (start_date_str, end_date_str, siparis_tarih_expr,
                             onay_var_expr, onay_status_expr, onay_date_expr, onay_effective_date_expr),
                    "ttl": self.SHARED_STAGE_CACHE_TTL,
                },
                daemon=True,
            )
            _t.start()
            _prefetch_threads.append(_t)
        if not light_mode and get_dashboard_cache(shared_waiting_key, self.SHARED_WAITING_CACHE_TTL) is None:
            _t = Thread(
                target=self._prefetch_to_shared_cache,
                kwargs={
                    "cache_key": shared_waiting_key,
                    "query_fn": self._query_waiting_aggregates,
                    "args": (start_date_str, end_date_str, siparis_tarih_expr, onay_var_expr),
                    "ttl": self.SHARED_WAITING_CACHE_TTL,
                },
                daemon=True,
            )
            _t.start()
            _prefetch_threads.append(_t)

        # Paralel thread'lerin bitmesini bekle
        for _t in _prefetch_threads:
            _t.join(timeout=90)

        def _produce_stage_stats():
            return self._time_call(
                "stage_aggregates",
                self._query_stage_aggregates,
                cur,
                start_date_str,
                end_date_str,
                siparis_tarih_expr,
                onay_var_expr,
                onay_status_expr,
                onay_date_expr,
                onay_effective_date_expr,
            )
        stage_stats, _stage_src = get_or_compute_dashboard_cache(
            shared_stage_key,
            _produce_stage_stats,
            ttl_seconds=self.SHARED_STAGE_CACHE_TTL,
        )
        if _stage_src != "computed":
            self._perf_log("cache", "stage_aggregates_shared", 0.0, "ok", _stage_src)

        if light_mode:
            waiting_stats = {
                key: {
                    "label": waiting["l"],
                    "total_m2": 0.0,
                    "total_count": 0,
                    "total_adet": 0,
                    "range_m2": 0.0,
                    "range_count": 0,
                    "range_adet": 0,
                }
                for key, waiting in self.waiting_defs.items()
            }
            delivery_risk = {"count": 0, "m2": 0.0}
            analysis = {
                "score": 96,
                "score_caption": "Hızlı açılış modu",
                "score_color": "#22c55e",
                "backlog_total": 0.0,
                "bottleneck": ("Detay yükleniyor", 0, 0),
                "fastest": max(
                    [(next(s["l"] for s in self.stages if s["n"] == key), val["speed"], val["m2"]) for key, val in stage_stats.items()],
                    key=lambda x: x[1],
                    default=("Yok", 0, 0),
                ),
                "risk_count": 0,
                "flow_ratio": 0.0,
                "eta_days": 0.0,
                "recommendations": [
                    "İlk görünüm hızlandırıldı; bekleyen işler ve risk analizi arka planda tamamlanıyor.",
                    f"Seçili aralık {calendar_days} gün olduğu için hızlı açılış kullanıldı.",
                    "En hızlı sonuç için Bu Hafta veya Bu Ay aralıkları önerilir.",
                ],
            }
            footer_suffix = " | Hızlı açılış"
        else:
            shared_waiting_key = self._shared_query_key("waiting_stats", st, en)
            def _produce_waiting_stats():
                return self._time_call(
                    "waiting_aggregates",
                    self._query_waiting_aggregates,
                    cur,
                    start_date_str,
                    end_date_str,
                    siparis_tarih_expr,
                    onay_var_expr,
                )
            waiting_stats, _waiting_src = get_or_compute_dashboard_cache(
                shared_waiting_key,
                _produce_waiting_stats,
                ttl_seconds=self.SHARED_WAITING_CACHE_TTL,
            )
            if _waiting_src != "computed":
                self._perf_log("cache", "waiting_aggregates_shared", 0.0, "ok", _waiting_src)
            delivery_risk = self._query_delivery_risk(cur, teslim_expr, sevk_expr)
            analysis = self._build_smart_analysis(stage_stats, waiting_stats, delivery_risk, calendar_days)
            footer_suffix = ""

        stage_results = {}
        for stage in self.stages:
            stats = stage_stats.get(stage["n"], {})
            m2 = float(stats.get("m2", 0.0) or 0.0)
            speed = float(stats.get("speed", 0.0) or 0.0)
            count = int(stats.get("count", 0) or 0)
            adet = int(stats.get("adet", 0) or 0)
            days = max(1, int(stats.get("active_days", 1) or 1))

            if stage["n"] == "ONAY":
                where_clause = (
                    f"{onay_effective_date_expr} >= '{start_date_str}' "
                    f"AND {onay_effective_date_expr} <= '{end_date_str}' "
                    f"AND {onay_var_expr} AND (IPTAL IS NULL OR IPTAL = '')"
                )
            else:
                date_expr = self._stage_date_expr_dyn(cur, stage)
                where_clause = (
                    f"{date_expr} >= '{start_date_str}' AND {date_expr} <= '{end_date_str}' "
                    f"AND (IPTAL IS NULL OR IPTAL = '') "
                    f"AND {stage['f']} IS NOT NULL AND {stage['f']} <> ''"
                )

            stage_results[stage["n"]] = {
                "label": stage.get("l", stage["n"]),
                "title": stage.get("full", stage.get("l", stage["n"])),
                "where_clause": where_clause,
                "m2": m2,
                "speed": speed,
                "hourly_speeds": stats.get("hourly_speeds", []),
                "count": count,
                "adet": adet,
                "days": days,
                "m2_text": self._format_number(m2, 2),
                "speed_text": f"⚡ Hız: {self._format_number(speed, 1)} m²/saat",
                "count_text": f"📋 Sipariş: {count} | Kapak: {adet} | Gün: {days}",
                "stage_speed_text": f"{self._format_number(speed, 1)} m²/sa",
                "stage_count_text": f"{count} sipariş | {adet} kapak | {days} gün",
            }

        waiting_results = {}
        for key, waiting in self.waiting_defs.items():
            stats = waiting_stats.get(key, {})
            total_m2 = float(stats.get("total_m2", 0.0) or 0.0)
            total_count = int(stats.get("total_count", 0) or 0)
            total_adet = int(stats.get("total_adet", 0) or 0)
            range_m2 = float(stats.get("range_m2", 0.0) or 0.0)
            range_count = int(stats.get("range_count", 0) or 0)
            range_adet = int(stats.get("range_adet", 0) or 0)

            field_cond = self._waiting_where(
                key,
                siparis_tarih_expr=siparis_tarih_expr,
                onay_var_expr=onay_var_expr,
            )
            range_date_expr = self._waiting_range_date_expr(key, siparis_tarih_expr=siparis_tarih_expr)
            range_cond = f"({field_cond}) AND {range_date_expr} >= '{start_date_str}' AND {range_date_expr} <= '{end_date_str}'"

            waiting_results[key] = {
                "label": waiting["l"],
                "today_title": f"{waiting['l']} (Aralık)",
                "total_title": f"{waiting['l']} (Genel)",
                "field_cond": field_cond,
                "range_cond": range_cond,
                "today_m2": range_m2,
                "today_count": range_count,
                "today_adet": range_adet,
                "total_m2": total_m2,
                "total_count": total_count,
                "total_adet": total_adet,
                "m2_range_text": self._format_number(range_m2, 2),
                "m2_total_text": self._format_number(total_m2, 2),
                "count_text": f"Aralık: {range_count} | Σ Toplam Dosya: {total_count}",
            }

        footer_text = (
            f"Son güncelleme: {fmt_date(datetime.now())} | Aralık: {calendar_days} gün | "
            f"Canlı: {max(1, int(self.REFRESH_INTERVAL / 1000))} sn{footer_suffix}"
        )

        return {
            "stage_results": stage_results,
            "stage_stats": stage_stats,
            "waiting_results": waiting_results,
            "analysis": analysis,
            "delivery_risk": delivery_risk,
            "footer_text": footer_text,
            "date_range_text": f"{st.strftime('%d.%m.%Y')} - {en.strftime('%d.%m.%Y')}",
        }

    def _snapshot_cache_key(self, st, en, light_mode=False):
        return (st.isoformat(), en.isoformat(), bool(light_mode))

    def _get_cache_ttl(self, st, en):
        try:
            days = abs((en - st).days) + 1
        except Exception:
            days = 1
        if days > 120:
            return 300
        if days > 45:
            return 180
        if days > 14:
            return 120
        return self.CACHE_TTL_SECONDS

    def _get_cached_snapshot(self, st, en, light_mode=False):
        keys = [self._snapshot_cache_key(st, en, light_mode=light_mode)]
        if light_mode:
            keys.append(self._snapshot_cache_key(st, en, light_mode=False))
        for key in keys:
            item = self._snapshot_cache.get(key)
            if not item:
                continue
            created_at, snapshot = item
            if (datetime.now() - created_at).total_seconds() > self._get_cache_ttl(st, en):
                self._snapshot_cache.pop(key, None)
                continue
            return dict(snapshot)
        return None

    def _store_snapshot_cache(self, st, en, snapshot, light_mode=False):
        self._snapshot_cache[self._snapshot_cache_key(st, en, light_mode=light_mode)] = (datetime.now(), dict(snapshot))
        if len(self._snapshot_cache) > 24:
            oldest_key = min(self._snapshot_cache, key=lambda k: self._snapshot_cache[k][0])
            self._snapshot_cache.pop(oldest_key, None)

    def _push_snapshot_to_children(self, snapshot):
        if self._analysis_window and self._analysis_window.winfo_exists():
            self._analysis_window.apply_snapshot(snapshot)
        if self._stage_stats_window and self._stage_stats_window.winfo_exists():
            self._stage_stats_window.apply_snapshot(snapshot)

    def _apply_full_snapshot(self, token, snapshot):
        if self._is_closing or token != self._refresh_token:
            return
        for stage_name, result in snapshot.get("stage_results", {}).items():
            self._apply_stage_result(token, stage_name, result)
        for key, result in snapshot.get("waiting_results", {}).items():
            self._apply_waiting_result(token, key, result)
        self._latest_snapshot = snapshot
        self._push_snapshot_to_children(snapshot)
        if self.footer:
            self.footer.config(text=snapshot.get("footer_text", ""))

    def _finalize_refresh(self, token):
        if self._is_closing:
            return
        if token != self._refresh_token:
            return
        self._refresh_in_progress = False
        self._stop_dashboard_loading()
        if self._refresh_pending:
            self._refresh_pending = False
            self._schedule_refresh(120)
        elif not self._is_closing:
            self._schedule_refresh(self.REFRESH_INTERVAL)

    def _run_deferred_refresh_worker(self, token, st, en):
        try:
            cached = self._get_cached_snapshot(st, en, light_mode=False)
            if cached is not None:
                self._safe_after(lambda snap=cached: self._apply_full_snapshot(token, snap))
                return

            with self.db_manager.sql_conn(autocommit=True) as conn:
                cur = conn.cursor()
                try:
                    if hasattr(self.db_manager, "configure_cursor_timeout"):
                        self.db_manager.configure_cursor_timeout(cur)
                    cur.execute("SET TRANSACTION ISOLATION LEVEL READ UNCOMMITTED")
                    snapshot = self._build_snapshot_from_cursor(cur, st, en, light_mode=False)
                    self._store_snapshot_cache(st, en, snapshot, light_mode=False)
                finally:
                    try:
                        cur.close()
                    except Exception:
                        pass

            self._safe_after(lambda snap=snapshot: self._apply_full_snapshot(token, snap))
        except Exception as e:
            logger.error("Deferred refresh hatası: %s", e, exc_info=True)

    def _run_refresh_worker(self, token, st, en, card_defs, waiting_defs):
        import time
        _refresh_started = time.perf_counter()
        try:
            range_days = abs((en - st).days) + 1
            use_light_mode = range_days > self.LARGE_RANGE_DAYS
            cached = self._get_cached_snapshot(st, en, light_mode=use_light_mode)
            if cached is not None:
                elapsed_sec = time.perf_counter() - _refresh_started
                cached = dict(cached)
                cached["footer_text"] += f" | Yükleme: {elapsed_sec:.1f} sn | Cache(v17)"
                if token == self._refresh_token and not self._is_closing:
                    self._safe_after(lambda snap=cached: self._apply_full_snapshot(token, snap))
                return

            with self.db_manager.sql_conn(autocommit=True) as conn:
                cur = conn.cursor()
                try:
                    if hasattr(self.db_manager, "configure_cursor_timeout"):
                        self.db_manager.configure_cursor_timeout(cur)
                    cur.execute("SET TRANSACTION ISOLATION LEVEL READ UNCOMMITTED")
                    snapshot = self._build_snapshot_from_cursor(cur, st, en, light_mode=use_light_mode)
                    elapsed_sec = time.perf_counter() - _refresh_started
                    snapshot["footer_text"] = snapshot.get("footer_text", "") + f" | Yükleme: {elapsed_sec:.1f} sn"
                    self._store_snapshot_cache(st, en, snapshot, light_mode=use_light_mode)
                    if token != self._refresh_token or self._is_closing:
                        return
                finally:
                    try:
                        cur.close()
                    except Exception:
                        pass

            self._safe_after(lambda snap=snapshot: self._apply_full_snapshot(token, snap))
            if use_light_mode:
                Thread(target=self._run_deferred_refresh_worker, args=(token, st, en), daemon=True).start()
        except Exception as e:
            logger.error("Refresh hatası: %s", e, exc_info=True)
            err_text = str(e)[:50]
            def _show_err(tok=token, txt=err_text):
                if tok != self._refresh_token or self._is_closing:
                    return
                try:
                    if getattr(self, "footer", None) is not None and self.footer.winfo_exists():
                        self.footer.config(text=f"Hata: {txt}")
                except Exception:
                    pass
            self._safe_after(_show_err)
        finally:
            self._safe_after(lambda tok=token: self._finalize_refresh(tok))

    def _refresh(self):
        if self._is_closing:
            return

        if self._refresh_in_progress:
            self._refresh_pending = True
            return

        try:
            st, en = self._get_current_date_range()

            if not st or not en:
                self.footer.config(text="Tarih girişi tamamlanınca veriler yenilenecek")
                return

            self._refresh_in_progress = True
            self._refresh_pending = False
            self._refresh_token += 1
            token = self._refresh_token
            card_defs = [(n, d["s"]) for n, d in self.cards.items()]
            waiting_defs = [(key, wd["w"]) for key, wd in self.waiting_cards.items()]
            range_days = abs((en - st).days) + 1
            if range_days > self.VERY_LARGE_RANGE_DAYS:
                loading_message = "Canlı veriler alınıyor... geniş aralık için hızlı açılış kullanılacak"
            elif range_days > self.LARGE_RANGE_DAYS:
                loading_message = "Canlı veriler alınıyor... detaylar iki aşamada yüklenecek"
            else:
                loading_message = "Canlı veriler alınıyor..."
            self._start_dashboard_loading(loading_message)
            Thread(
                target=self._run_refresh_worker,
                args=(token, st, en, card_defs, waiting_defs),
                daemon=True,
            ).start()

        except Exception as e:
            self._refresh_in_progress = False
            logger.error("Refresh başlatma hatası: %s", e, exc_info=True)
            self.footer.config(text=f"Hata: {str(e)[:50]}")

    def _format_number(self, num, decimals=2):
        if decimals == 2:
            formatted = f"{num:,.2f}"
        else:
            formatted = f"{num:,.1f}"
        return formatted.replace(",", "X").replace(".", ",").replace("X", ".")

    def _collect_sub_stats(self, cur, s, date_col, start_date_str, end_date_str):
        paket_expr = self._package_count_expr_dyn(cur)

        def _get_sub_stats(condition):
            sql_sub = f"""
                SELECT
                    SUM({self.TOTAL_M2_EXPR}),
                    COUNT(*),
                    SUM({self.TOTAL_ADET_EXPR}),
                    SUM({paket_expr}),
                    ISNULL(COUNT(DISTINCT CAST({date_col} AS DATE)), 0),
                    SUM(CASE WHEN CAST({date_col} AS DATE) = CAST(GETDATE() AS DATE) THEN 1 ELSE 0 END)
                FROM SIPARISLER
                WHERE {date_col} >= ? AND {date_col} <= ?
                  AND (IPTAL IS NULL OR IPTAL = '')
                  AND {s['f']} IS NOT NULL AND {s['f']} <> ''
                  AND {condition}
            """
            cur.execute(sql_sub, (start_date_str, end_date_str))
            r = cur.fetchone()
            m2 = float(r[0]) if r and r[0] else 0
            siparis = int(r[1]) if r and r[1] else 0
            adet = int(float(r[2])) if r and r[2] else 0
            paket = int(float(r[3])) if r and r[3] else 0
            active_days = int(r[4] or 0) if r else 0
            if active_days <= 0:
                active_days = 1
            has_today = bool(int(r[5] or 0)) if r else False
            work_hours_sub = self._work_hours_for_active_days(active_days, has_today)
            speed = m2 / work_hours_sub if work_hours_sub > 0 else 0
            return m2, siparis, adet, paket, speed

        result = {"kargo": None, "fab": None, "freight": None}

        if s["n"] == "SEVK":
            kargo_condition = (
                "("
                f"{self.KARGO_MUSTERI_EXPR} "
                "OR (ISNULL(LTRIM(RTRIM(TESLIMAT)), '') <> '' AND UPPER(LTRIM(RTRIM(TESLIMAT))) = 'KARGO') "
                "OR (ISNULL(LTRIM(RTRIM(TESLIMAT)), '') = '' AND ISNULL(LTRIM(RTRIM(KARGO)), '') <> '')"
                ")"
            )
        elif s["n"] == "PAKET":
            kargo_condition = f"({s['kargo']} IS NOT NULL AND {s['kargo']} <> '' OR {self.KARGO_MUSTERI_EXPR})"
        else:
            kargo_condition = f"{s['kargo']} IS NOT NULL AND {s['kargo']} <> ''"
        km2, ksiparis, kadet, kpaket, kargo_speed = _get_sub_stats(kargo_condition)

        if s["n"] in {"PAKET", "SEVK"}:
            result["kargo"] = (
                f"Yapılan Kargo: {self._format_number(km2, 2)} m²\n"
                f"Sipariş: {ksiparis} | Kapak: {kadet} | Paket: {kpaket}"
            )
        else:
            result["kargo"] = (
                f"KARGO: {self._format_number(km2, 2)} m² | "
                f"Kapak: {kadet} | Hızı {self._format_number(kargo_speed, 1)} m²/saat"
            )

        if s.get("show_fab", False):
            if s["n"] == "SEVK":
                fab_condition = (
                    "("
                    f"NOT {self.KARGO_MUSTERI_EXPR} "
                    "AND ((ISNULL(LTRIM(RTRIM(TESLIMAT)), '') <> '' AND UPPER(LTRIM(RTRIM(TESLIMAT))) <> 'KARGO') "
                    "OR (ISNULL(LTRIM(RTRIM(TESLIMAT)), '') = '' AND ISNULL(LTRIM(RTRIM(KARGO)), '') = ''))"
                    ")" 
                )
            elif s["n"] == "PAKET":
                fab_condition = f"(({s['kargo']} IS NULL OR {s['kargo']} = '') AND NOT {self.KARGO_MUSTERI_EXPR})"
            else:
                fab_condition = f"({s['kargo']} IS NULL OR {s['kargo']} = '')"
            fm2, fsiparis, fadet, fpaket, fab_speed = _get_sub_stats(fab_condition)
            if s["n"] in {"PAKET", "SEVK"}:
                result["fab"] = (
                    f"Yapılan Fab.Tes: {self._format_number(fm2, 2)} m²\n"
                    f"Sipariş: {fsiparis} | Kapak: {fadet} | Paket: {fpaket}"
                )
            else:
                result["fab"] = (
                    f"FAB.TES: {self._format_number(fm2, 2)} m² | "
                    f"Kapak: {fadet} | Hızı {self._format_number(fab_speed, 1)} m²/saat"
                )

        if s.get("show_freight", False):
            result["freight"] = f"NAKLİYE: {self._format_number(km2 * 15.0, 2)}"

        return result

    def _update_sub_stats(self, cur, d, s, date_col, start_date_str, end_date_str, work_hours):
        result = self._collect_sub_stats(cur, s, date_col, start_date_str, end_date_str)
        if d["kargo"] and result["kargo"]:
            d["kargo"].config(text=result["kargo"])
        if d["fab"] and result["fab"]:
            d["fab"].config(text=result["fab"])
        if d["freight"] and result["freight"]:
            d["freight"].config(text=result["freight"])

    def _on_date_change(self):
        if self._is_closing or self._suspend_date_auto_refresh:
            return
        if self._date_change_after_id:
            try:
                self.after_cancel(self._date_change_after_id)
            except Exception:
                pass
        self._date_change_after_id = self._safe_after(
            lambda: self._schedule_refresh(0), delay=200
        )

    def _schedule_refresh(self, delay=0):
        if self._refresh_after_id:
            try:
                self.after_cancel(self._refresh_after_id)
            except Exception:
                pass
        self._refresh_after_id = self._safe_after(self._run_scheduled_refresh, delay=delay)

    def _run_scheduled_refresh(self):
        self._refresh_after_id = None
        self._refresh()

    def _set_today(self, refresh=True):
        t = datetime.now()
        self._set_global_date_range(t.date(), t.date(), refresh=False)
        if refresh:
            self._schedule_refresh(100)

    def _set_this_week(self):
        t = datetime.now()
        s = t - timedelta(days=t.weekday())
        e = s + timedelta(days=6)
        self._set_global_date_range(s.date(), e.date(), refresh=True)

    def _set_this_month(self, refresh=True):
        t = datetime.now()
        s = t.replace(day=1)
        if t.month == 12:
            e = t.replace(year=t.year + 1, month=1, day=1) - timedelta(days=1)
        else:
            e = t.replace(month=t.month + 1, day=1) - timedelta(days=1)
        self._set_global_date_range(s.date(), e.date(), refresh=refresh)

    def _start_auto_refresh(self):
        self._schedule_refresh(self.REFRESH_INTERVAL)

    def on_closing(self):
        self._is_closing = True
        self._refresh_token += 1
        self._stop_dashboard_loading()
        try:
            self.canvas.unbind_all("<MouseWheel>")
        except Exception:
            pass
        if self.after_id:
            try:
                self.after_cancel(self.after_id)
            except Exception:
                pass
        if self._refresh_after_id:
            try:
                self.after_cancel(self._refresh_after_id)
            except Exception:
                pass
        if self._date_change_after_id:
            try:
                self.after_cancel(self._date_change_after_id)
            except Exception:
                pass
        for child_name in ("_analysis_window", "_stage_stats_window"):
            child = getattr(self, child_name, None)
            if child and child.winfo_exists():
                try:
                    child.destroy()
                except Exception:
                    pass
        self.destroy()


class ProductionAnalysisWindow(tk.Toplevel):
    def __init__(self, dashboard: SmartDashboard):
        super().__init__(dashboard)
        self.dashboard = dashboard
        self.title("MODEKS - Üretim Analizi")
        self.geometry("1080x760")
        self.configure(bg="#0f172a")
        self.labels = {}
        self.recommendation_labels = []
        self._date_change_after_id = None
        self._build_ui()
        self._sync_date_controls_from_parent()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_date_entry(self, parent):
        return create_tr_date_widget(
            parent,
            width=11,
            on_change=lambda e=None: self._on_date_change(),
            font=("Arial", 10, "bold"),
            entry_bg="#0f172a",
            entry_fg="#ffffff",
            entry_border="#3b82f6",
            focus_border="#60a5fa",
            calendar_bg="#0f172a",
            calendar_fg="#f8fafc",
            header_bg="#2563eb",
            header_fg="#ffffff",
            select_bg="#14b8a6",
            select_fg="#ffffff",
            weekend_fg="#bfdbfe",
            other_bg="#172133",
            other_fg="#64748b",
            fallback_bg="#0f172a",
            fallback_fg="#ffffff",
            fallback_border="#3b82f6",
        )

    def _sync_date_controls_from_parent(self):
        if not hasattr(self, "start_cal") or not hasattr(self, "end_cal"):
            return
        st, en = self.dashboard._get_current_date_range()
        if not st or not en:
            return
        self.dashboard._set_date_to_widget(self.start_cal, st)
        self.dashboard._set_date_to_widget(self.end_cal, en)

    def _get_local_date_range(self):
        st = self.dashboard._get_date_from_widget(self.start_cal)
        en = self.dashboard._get_date_from_widget(self.end_cal)
        if not st or not en:
            return None, None
        if st > en:
            st, en = en, st
        return st, en

    def _on_date_change(self):
        if self._date_change_after_id:
            try:
                self.after_cancel(self._date_change_after_id)
            except Exception:
                pass
        self._date_change_after_id = self.after(250, self._apply_date_range)

    def _apply_date_range(self):
        self._date_change_after_id = None
        try:
            if not self.winfo_exists():
                return
        except Exception:
            return
        st, en = self._get_local_date_range()
        if not st or not en:
            return
        self.dashboard._set_date_to_widget(self.start_cal, st)
        self.dashboard._set_date_to_widget(self.end_cal, en)
        try:
            self.labels["date_range"].config(text=f"Aralık: {st.strftime('%d.%m.%Y')} - {en.strftime('%d.%m.%Y')}")
        except Exception:
            pass
        self.dashboard._set_global_date_range(st, en, refresh=True)

    def _build_metric_card(self, parent, title, key, accent, row, col):
        card = tk.Frame(parent, bg="#111827", highlightbackground="#334155", highlightthickness=1, bd=0)
        card.grid(row=row, column=col, padx=8, pady=8, sticky="nsew")
        tk.Frame(card, bg=accent, height=4).pack(fill="x")
        body = tk.Frame(card, bg="#111827")
        body.pack(fill="both", expand=True, padx=14, pady=14)
        tk.Label(body, text=title, font=("Arial", 10, "bold"),
                bg="#111827", fg="#7c8aa5", anchor="w").pack(fill="x")
        lbl = tk.Label(body, text="--", font=("Arial", 13, "bold"),
                       bg="#111827", fg="white", justify="left",
                       wraplength=280, anchor="w")
        lbl.pack(fill="x", pady=(10, 0))
        self.labels[key] = lbl

    def _build_ui(self):
        header = tk.Frame(self, bg="#1e293b", height=88)
        header.pack(fill="x", padx=12, pady=12)
        header.pack_propagate(False)

        left = tk.Frame(header, bg="#1e293b")
        left.pack(side="left", fill="y", padx=16, pady=10)
        tk.Label(left, text="ÜRETİM ANALİZİ", font=("Arial", 20, "bold"),
                bg="#1e293b", fg="white").pack(anchor="w")
        self.labels["date_range"] = tk.Label(left, text="Aralık: --", font=("Arial", 10),
                                             bg="#1e293b", fg="#94a3b8")
        self.labels["date_range"].pack(anchor="w", pady=(4, 0))

        right = tk.Frame(header, bg="#1e293b")
        right.pack(side="right", padx=16, pady=14)

        controls = tk.Frame(right, bg="#1e293b")
        controls.pack(anchor="e")
        tk.Label(controls, text="Başlangıç:", bg="#1e293b", fg="white",
                 font=("Arial", 10, "bold")).pack(side="left", padx=(0, 5))
        self.start_cal = self._build_date_entry(controls)
        self.start_cal.pack(side="left", padx=(0, 4), ipady=2)
        start_popup_btn = tk.Button(
            controls, text="📅", bg="#2563eb", fg="white", relief="flat", bd=0,
            padx=6, pady=2, font=("Arial", 10, "bold"), cursor="hand2"
        )
        start_popup_btn.configure(command=lambda w=self.start_cal, a=start_popup_btn: open_date_dropdown(w, anchor_widget=a))
        start_popup_btn.pack(side="left", padx=(0, 10))

        tk.Label(controls, text="Bitiş:", bg="#1e293b", fg="white",
                 font=("Arial", 10, "bold")).pack(side="left", padx=(0, 5))
        self.end_cal = self._build_date_entry(controls)
        self.end_cal.pack(side="left", padx=(0, 4), ipady=2)
        end_popup_btn = tk.Button(
            controls, text="📅", bg="#2563eb", fg="white", relief="flat", bd=0,
            padx=6, pady=2, font=("Arial", 10, "bold"), cursor="hand2"
        )
        end_popup_btn.configure(command=lambda w=self.end_cal, a=end_popup_btn: open_date_dropdown(w, anchor_widget=a))
        end_popup_btn.pack(side="left", padx=(0, 10))

        tk.Button(
            controls, text="UYGULA", command=self._apply_date_range,
            bg="#10b981", fg="white", relief="flat", bd=0, padx=14, pady=7,
            font=("Arial", 9, "bold"), cursor="hand2"
        ).pack(side="left", padx=(0, 8))
        tk.Button(
            controls, text="KAPAT", command=self._on_close,
            bg="#dc2626", fg="white", relief="flat", bd=0, padx=16, pady=7,
            font=("Arial", 9, "bold"), cursor="hand2"
        ).pack(side="left")

        top = tk.Frame(self, bg="#0f172a")
        top.pack(fill="x", padx=12, pady=(0, 8))
        score_card = tk.Frame(top, bg="#111827", highlightbackground="#334155", highlightthickness=1, bd=0)
        score_card.pack(fill="x")
        tk.Frame(score_card, bg="#7c3aed", height=4).pack(fill="x")
        score_body = tk.Frame(score_card, bg="#111827")
        score_body.pack(fill="x", padx=18, pady=18)

        self.labels["score"] = tk.Label(score_body, text="--", font=("Arial", 34, "bold"),
                                        bg="#111827", fg="#10b981")
        self.labels["score"].pack(side="left")

        score_text = tk.Frame(score_body, bg="#111827")
        score_text.pack(side="left", padx=16)
        self.labels["score_caption"] = tk.Label(score_text, text="Veri bekleniyor",
                                                font=("Arial", 14, "bold"), bg="#111827", fg="white")
        self.labels["score_caption"].pack(anchor="w")
        self.labels["score_subtitle"] = tk.Label(score_text, text="", font=("Arial", 10),
                                                 bg="#111827", fg="#94a3b8", justify="left")
        self.labels["score_subtitle"].pack(anchor="w", pady=(4, 0))

        grid = tk.Frame(self, bg="#0f172a")
        grid.pack(fill="x", padx=12, pady=(0, 8))
        for col in range(2):
            grid.grid_columnconfigure(col, weight=1)

        items = [
            ("Toplam Bekleyen Yük", "backlog", "#22c55e"),
            ("Darboğaz", "bottleneck", "#f59e0b"),
            ("Akış Dengesi", "flow", "#3b82f6"),
            ("Teslim Riski", "risk", "#ef4444"),
            ("En Verimli Aşama", "fastest", "#8b5cf6"),
            ("Tahmini Temizleme", "eta", "#14b8a6"),
        ]
        for idx, (title, key, accent) in enumerate(items):
            self._build_metric_card(grid, title, key, accent, idx // 2, idx % 2)

        recommendation_card = tk.Frame(self, bg="#111827", highlightbackground="#334155", highlightthickness=1, bd=0)
        recommendation_card.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        tk.Frame(recommendation_card, bg="#0ea5e9", height=4).pack(fill="x")
        tk.Label(recommendation_card, text="CANLI ÖNERİLER", font=("Arial", 13, "bold"),
                bg="#111827", fg="white").pack(anchor="w", padx=16, pady=(16, 10))

        self.recommendation_labels = []
        for _ in range(4):
            lbl = tk.Label(recommendation_card, text="• Analiz hazırlanıyor...",
                           font=("Arial", 11), bg="#111827", fg="#dbe4f0",
                           justify="left", wraplength=980, anchor="w")
            lbl.pack(fill="x", padx=16, pady=(0, 10))
            self.recommendation_labels.append(lbl)

    def apply_snapshot(self, snapshot):
        analysis = snapshot.get("analysis", {})
        score_color = analysis.get("score_color", "#10b981")
        self._sync_date_controls_from_parent()
        self.labels["date_range"].config(text=f"Aralık: {snapshot.get('date_range_text', '--')}")
        self.labels["score"].config(text=analysis.get("score", "--"), fg=score_color)
        self.labels["score_caption"].config(text=analysis.get("score_caption", "Veri bekleniyor"))
        self.labels["score_subtitle"].config(text=analysis.get("score_subtitle", ""))
        for key in ("backlog", "bottleneck", "flow", "risk", "fastest", "eta"):
            self.labels[key].config(text=analysis.get(key, "--"))
        recommendations = list(analysis.get("recommendations", []))
        while len(recommendations) < len(self.recommendation_labels):
            recommendations.append("Ek öneri için veri bekleniyor.")
        for idx, lbl in enumerate(self.recommendation_labels):
            lbl.config(text=f"• {recommendations[idx]}")

    def _on_close(self):
        if self._date_change_after_id:
            try:
                self.after_cancel(self._date_change_after_id)
            except Exception:
                pass
        self.dashboard._analysis_window = None
        self.destroy()


class StageStatsWindow(tk.Toplevel):
    def __init__(self, dashboard: SmartDashboard):
        super().__init__(dashboard)
        self.dashboard = dashboard
        self.title("MODEKS - Aşama İstatistikleri")
        self.geometry("1180x780")
        self.configure(bg="#0f172a")
        self.stage_cards = {}
        self._date_change_after_id = None
        self._build_ui()
        self._sync_date_controls_from_parent()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_date_entry(self, parent):
        return create_tr_date_widget(
            parent,
            width=11,
            on_change=lambda e=None: self._on_date_change(),
            font=("Arial", 10, "bold"),
            entry_bg="#0f172a",
            entry_fg="#ffffff",
            entry_border="#3b82f6",
            focus_border="#60a5fa",
            calendar_bg="#0f172a",
            calendar_fg="#f8fafc",
            header_bg="#2563eb",
            header_fg="#ffffff",
            select_bg="#14b8a6",
            select_fg="#ffffff",
            weekend_fg="#bfdbfe",
            other_bg="#172133",
            other_fg="#64748b",
            fallback_bg="#0f172a",
            fallback_fg="#ffffff",
            fallback_border="#3b82f6",
        )

    def _sync_date_controls_from_parent(self):
        if not hasattr(self, "start_cal") or not hasattr(self, "end_cal"):
            return
        st, en = self.dashboard._get_current_date_range()
        if not st or not en:
            return
        self.dashboard._set_date_to_widget(self.start_cal, st)
        self.dashboard._set_date_to_widget(self.end_cal, en)

    def _get_local_date_range(self):
        st = self.dashboard._get_date_from_widget(self.start_cal)
        en = self.dashboard._get_date_from_widget(self.end_cal)
        if not st or not en:
            return None, None
        if st > en:
            st, en = en, st
        return st, en

    def _on_date_change(self):
        if self._date_change_after_id:
            try:
                self.after_cancel(self._date_change_after_id)
            except Exception:
                pass
        self._date_change_after_id = self.after(250, self._apply_date_range)

    def _apply_date_range(self):
        self._date_change_after_id = None
        try:
            if not self.winfo_exists():
                return
        except Exception:
            return
        st, en = self._get_local_date_range()
        if not st or not en:
            return
        self.dashboard._set_date_to_widget(self.start_cal, st)
        self.dashboard._set_date_to_widget(self.end_cal, en)
        try:
            self.date_lbl.config(text=f"Aralık: {st.strftime('%d.%m.%Y')} - {en.strftime('%d.%m.%Y')}")
        except Exception:
            pass
        self.dashboard._set_global_date_range(st, en, refresh=True)

    def _build_stage_card(self, parent, stage, row, col):
        card = tk.Frame(parent, bg="#111827", highlightbackground="#334155", highlightthickness=1, bd=0)
        card.grid(row=row, column=col, padx=8, pady=8, sticky="nsew")
        tk.Frame(card, bg=stage["c"], height=4).pack(fill="x")
        body = tk.Frame(card, bg="#111827")
        body.pack(fill="both", expand=True, padx=16, pady=14)

        tk.Label(body, text=stage["l"].upper(), font=("Arial", 12, "bold"),
                bg="#111827", fg=stage["c"], anchor="w").pack(fill="x")
        m2_lbl = tk.Label(body, text="0,00", font=("Arial", 26, "bold"),
                          bg="#111827", fg="white", anchor="w")
        m2_lbl.pack(fill="x", pady=(10, 0))
        tk.Label(body, text="m²", font=("Arial", 9), bg="#111827", fg="#94a3b8").pack(anchor="w")
        speed_lbl = tk.Label(body, text="0,0 m²/sa", font=("Arial", 11, "bold"),
                             bg="#111827", fg="#e2e8f0", anchor="w")
        speed_lbl.pack(fill="x", pady=(12, 0))
        count_lbl = tk.Label(body, text="0 sipariş | 0 kapak", font=("Arial", 10),
                             bg="#111827", fg="#cbd5e1", anchor="w")
        count_lbl.pack(fill="x", pady=(10, 0))
        days_lbl = tk.Label(body, text="0 aktif gün", font=("Arial", 9),
                            bg="#111827", fg="#7c8aa5", anchor="w")
        days_lbl.pack(fill="x", pady=(4, 0))

        self.stage_cards[stage["n"]] = {
            "m2": m2_lbl,
            "speed": speed_lbl,
            "count": count_lbl,
            "days": days_lbl,
        }

    def _build_ui(self):
        header = tk.Frame(self, bg="#1e293b", height=88)
        header.pack(fill="x", padx=12, pady=12)
        header.pack_propagate(False)

        left = tk.Frame(header, bg="#1e293b")
        left.pack(side="left", fill="y", padx=16, pady=10)
        tk.Label(left, text="AŞAMA İSTATİSTİKLERİ", font=("Arial", 20, "bold"),
                bg="#1e293b", fg="white").pack(anchor="w")
        self.date_lbl = tk.Label(left, text="Aralık: --", font=("Arial", 10),
                                 bg="#1e293b", fg="#94a3b8")
        self.date_lbl.pack(anchor="w", pady=(4, 0))

        right = tk.Frame(header, bg="#1e293b")
        right.pack(side="right", padx=16, pady=14)

        controls = tk.Frame(right, bg="#1e293b")
        controls.pack(anchor="e")
        tk.Label(controls, text="Başlangıç:", bg="#1e293b", fg="white",
                 font=("Arial", 10, "bold")).pack(side="left", padx=(0, 5))
        self.start_cal = self._build_date_entry(controls)
        self.start_cal.pack(side="left", padx=(0, 4), ipady=2)
        start_popup_btn = tk.Button(
            controls, text="📅", bg="#2563eb", fg="white", relief="flat", bd=0,
            padx=6, pady=2, font=("Arial", 10, "bold"), cursor="hand2"
        )
        start_popup_btn.configure(command=lambda w=self.start_cal, a=start_popup_btn: open_date_dropdown(w, anchor_widget=a))
        start_popup_btn.pack(side="left", padx=(0, 10))

        tk.Label(controls, text="Bitiş:", bg="#1e293b", fg="white",
                 font=("Arial", 10, "bold")).pack(side="left", padx=(0, 5))
        self.end_cal = self._build_date_entry(controls)
        self.end_cal.pack(side="left", padx=(0, 4), ipady=2)
        end_popup_btn = tk.Button(
            controls, text="📅", bg="#2563eb", fg="white", relief="flat", bd=0,
            padx=6, pady=2, font=("Arial", 10, "bold"), cursor="hand2"
        )
        end_popup_btn.configure(command=lambda w=self.end_cal, a=end_popup_btn: open_date_dropdown(w, anchor_widget=a))
        end_popup_btn.pack(side="left", padx=(0, 10))

        tk.Button(
            controls, text="UYGULA", command=self._apply_date_range,
            bg="#10b981", fg="white", relief="flat", bd=0, padx=14, pady=7,
            font=("Arial", 9, "bold"), cursor="hand2"
        ).pack(side="left", padx=(0, 8))
        tk.Button(
            controls, text="KAPAT", command=self._on_close,
            bg="#dc2626", fg="white", relief="flat", bd=0, padx=16, pady=7,
            font=("Arial", 9, "bold"), cursor="hand2"
        ).pack(side="left")

        grid = tk.Frame(self, bg="#0f172a")
        grid.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        for col in range(2):
            grid.grid_columnconfigure(col, weight=1)
        for row in range(3):
            grid.grid_rowconfigure(row, weight=1)
        for idx, stage in enumerate(self.dashboard.stages):
            self._build_stage_card(grid, stage, idx // 2, idx % 2)

    def apply_snapshot(self, snapshot):
        self._sync_date_controls_from_parent()
        self.date_lbl.config(text=f"Aralık: {snapshot.get('date_range_text', '--')}")
        stage_stats = snapshot.get("stage_results") or snapshot.get("stage_stats", {})
        for stage in self.dashboard.stages:
            stats = stage_stats.get(stage["n"], {})
            card = self.stage_cards.get(stage["n"])
            if not card:
                continue
            m2 = float(stats.get("m2", 0.0))
            count = int(stats.get("count", 0))
            adet = int(stats.get("adet", 0))
            active_days = int(stats.get("active_days", stats.get("days", 1)) or 1)
            speed = float(stats.get("speed", 0.0) or 0.0)
            card["m2"].config(text=self.dashboard._format_number(m2, 2))
            card["speed"].config(text=f"{self.dashboard._format_number(speed, 1)} m²/sa")
            card["count"].config(text=f"{count} sipariş | {adet} kapak")
            card["days"].config(text=f"{active_days} aktif gün")

    def _on_close(self):
        if self._date_change_after_id:
            try:
                self.after_cancel(self._date_change_after_id)
            except Exception:
                pass
        self.dashboard._stage_stats_window = None
        self.destroy()


if __name__ == "__main__":
    import sys
    import os
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    try:
        from core.db_manager import DatabaseManager
        db = DatabaseManager()
        db.connect_all()
    except Exception as e:
        logger.error("DB bağlantısı kurulamadı: %s", e)
        db = None
    root = tk.Tk()
    root.withdraw()
    app = SmartDashboard(root, db_manager=db)
    app.protocol("WM_DELETE_WINDOW", lambda: (app.on_closing(), root.destroy()))
    root.mainloop()
