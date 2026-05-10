from __future__ import annotations
# ui/unified_dashboard.py
# MODEKS Birleşik Dashboard v1
# Ana dashboard + smart dashboard mantığını tek ekranda birleştiren ilk sürüm
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from datetime import datetime, timedelta
from threading import Thread
from contextlib import contextmanager
import logging
import importlib
import os
import time
from core.dashboard_perf import record_dashboard_query
from core.dashboard_shared_cache import get_dashboard_cache, set_dashboard_cache, get_or_compute_dashboard_cache
logger = logging.getLogger("unified_dashboard")
try:
    from ui.date_widgets import create_tr_date_widget, open_date_dropdown
except Exception:
    create_tr_date_widget = None
    open_date_dropdown = None
try:
    from ui.ui_helpers import fmt_date
except Exception:
    def fmt_date(value):
        try:
            if isinstance(value, datetime):
                return value.strftime("%d.%m.%Y %H:%M")
            return str(value or "")
        except Exception:
            return str(value or "")
def format_number(v, decimals=2):
    try:
        val = float(v or 0)
    except Exception:
        val = 0.0
    s = f"{val:,.{decimals}f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")
def format_currency(v):
    return format_number(v, 2)
def format_m2(v):
    return f"{format_number(v, 2)} m²"
def format_adet(v):
    try:
        val = int(round(float(v or 0)))
    except Exception:
        val = 0
    return f"{val:,}".replace(",", ".")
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
class UnifiedDashboard(tk.Toplevel):
    _mds_has_own_close = True
    REFRESH_INTERVAL = 60000
    MEDIUM_REFRESH_INTERVAL = 90000
    SLOW_REFRESH_INTERVAL = 240000
    CACHE_TTL_SECONDS = 240
    LARGE_RANGE_DAYS = 120
    VERY_LARGE_RANGE_DAYS = 366
    SHARED_STAGE_CACHE_TTL = 300
    SHARED_WAITING_CACHE_TTL = 300
    SHARED_ONAY_CACHE_TTL = 240
    # MODEKS PERF FIX: İlk açılışta ekran geç gelmesin.
    INITIAL_REFRESH_DELAY_MS = 80
    PREFETCH_JOIN_TIMEOUT_SECONDS = 2.0
    FAST_FIRST_PAINT = True
    WAITING_DATA_START_DATE = "2026-01-01"
    WORKING_HOURS_PER_DAY = 8
    ORDER_DETAIL_LIMIT = 1500
    TOTAL_M2_EXPR = "ISNULL(TOPLAMM2, ISNULL(M2, 0))"
    TOTAL_ADET_EXPR = "ISNULL(KAPAKADET, ISNULL(ADET, 0))"
    # Oturum boyunca tüm dashboard örnekleri arasında paylaşılan şema önbelleği
    _CLASS_SCHEMA_CACHE: set | None = None
    def __init__(self, parent, db_manager):
        super().__init__(parent)
        # Açılış flash'ını engelle: pencere ölçü/zoom hazır olana kadar gizli kalsın.
        try:
            self.withdraw()
        except Exception:
            pass
        self.parent = parent
        self.db_manager = db_manager
        self.title("MODEKS DASHBOARD PRO")
        self.configure(bg="#0b1220")
        # 1366x768 / uzak masaüstü ekranlarda pencere taşmasın diye minsize dinamik tutulur.
        try:
            _sw = int(self.winfo_screenwidth() or 1366)
            _sh = int(self.winfo_screenheight() or 768)
            self.minsize(min(1180, max(1000, _sw - 80)), min(720, max(650, _sh - 80)))
        except Exception:
            self.minsize(1000, 650)
        # Zoom/geometri _request_fullscreen_on_open içinde tek seferde uygulanacak.
        self.summary_labels = {}
        self.stage_cards = {}
        self.waiting_cards = {}
        self.analysis_labels = {}
        self.recommendation_labels = []
        self._refresh_after_id = None
        self._refresh_token = 0
        self._refresh_in_progress = False
        self._refresh_pending = False
        self._is_closing = False
        self._date_change_after_id = None
        self._columns_cache = None
        self._expr_cache: dict | None = None
        self._suspend_date_traces = False
        self._date_trace_ids = []
        self._last_load_started_at = None
        self._last_load_ms = 0
        self._snapshot_cache = {}
        # İlk açılışta bekleyen/risk detayları arka planda tamamlansın; ekran hızlı dolsun.
        self._first_fast_paint_pending = bool(self.FAST_FIRST_PAINT)
        self.stages = [
            {"n": "ONAY", "l": "Onay", "full": "Onaylanan Siparişler", "f": "ONAY", "d": "ONAY_DT", "c": "#10b981", "i": "✓"},
            {"n": "KESIM", "l": "Kesim", "full": "Kesim Yapılan", "f": "KESIM", "d": "KESIM_Tarih", "c": "#3b82f6", "i": "✂"},
            {"n": "ETIKET", "l": "Etiket", "full": "Etiketlenen", "f": "ETIKETTARIH", "d": "ETIKETTARIH_Tarih", "c": "#8b5cf6", "i": "🏷"},
            {"n": "MEMBRAN", "l": "Membran", "full": "Preslenen", "f": "MEMBRAN", "d": "MEMBRAN_Tarih", "c": "#f59e0b", "i": "⚙"},
            {"n": "PAKET", "l": "Paket", "full": "Paketlenen", "f": "PAKETLEME", "d": "PAKETLEME_Tarih", "c": "#06b6d4", "i": "📦"},
            {"n": "SEVK", "l": "Sevk", "full": "Sevk Edilen", "f": "SEVKTARIHI", "d": "SEVKTARIHI_Tarih", "c": "#14b8a6", "i": "🚚"},
        ]
        self.waiting_defs = {
            "WAIT_ONAY": {"l": "Onay Bekleyenler", "c": "#4ade80", "i": "⏳"},
            "WAIT_KESIM": {"l": "Kesim Bekleyenler", "c": "#60a5fa", "i": "⏳"},
            "WAIT_ETIKET": {"l": "Etiket Bekleyenler", "c": "#a78bfa", "i": "⏳"},
            "WAIT_MEMBRAN": {"l": "Membran Bekleyenler", "c": "#facc15", "i": "⏳"},
            "WAIT_PAKET": {"l": "Paket Bekleyenler", "c": "#22d3ee", "i": "⏳"},
            "WAIT_SEVK": {"l": "Sevk Bekleyenler", "c": "#2dd4bf", "i": "⏳"},
        }
        self.stage_waiting_map = {
            "ONAY": "WAIT_ONAY",
            "KESIM": "WAIT_KESIM",
            "ETIKET": "WAIT_ETIKET",
            "MEMBRAN": "WAIT_MEMBRAN",
            "PAKET": "WAIT_PAKET",
            "SEVK": "WAIT_SEVK",
        }
        self.protocol("WM_DELETE_WINDOW", self.on_closing)
        self._build_ui()
        self._bind_window_shortcuts(self, fallback_geometry="1600x980")
        self._request_fullscreen_on_open(self, fallback_geometry="1600x980")
        self._set_this_month(refresh=False)
        self._schedule_refresh(self.INITIAL_REFRESH_DELAY_MS)

    def _perf_log(self, event, query_name, elapsed_ms=0.0, status="ok", note=""):
        record_dashboard_query("unified_dashboard", event, query_name, elapsed_ms, status, note)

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
    @contextmanager
    def _sql_connection(self):
        if hasattr(self.db_manager, "sql_conn"):
            with self.db_manager.sql_conn(autocommit=True) as conn:
                yield conn
        else:
            conn = self.db_manager.get_sql_conn()
            yield conn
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

    def _maximize_window(self, win, fallback_geometry="1260x760"):
        try:
            win.update_idletasks()
        except Exception:
            pass
        try:
            win.state("zoomed")
            return True
        except Exception:
            pass
        try:
            win.wm_state("zoomed")
            return True
        except Exception:
            pass
        try:
            sw = max(int(win.winfo_screenwidth() or 0), 1200)
            sh = max(int(win.winfo_screenheight() or 0), 800)
            win.geometry(f"{sw}x{sh}+0+0")
            return True
        except Exception:
            pass
        try:
            win.geometry(fallback_geometry)
            return True
        except Exception:
            return False

    def _capture_window_restore_state(self, win):
        if getattr(win, "_ud_restore_captured", False):
            return
        try:
            win.update_idletasks()
        except Exception:
            pass
        try:
            win._ud_restore_geometry = win.geometry()
        except Exception:
            win._ud_restore_geometry = "1260x760"
        try:
            win._ud_restore_state = str(win.state())
        except Exception:
            win._ud_restore_state = "normal"
        win._ud_restore_captured = True

    def _workarea_geometry(self, win, fallback_geometry="1260x760"):
        """Windows görev çubuğunu taşırmadan kullanılabilir ekran alanını döndürür."""
        try:
            import ctypes

            class RECT(ctypes.Structure):
                _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

            rect = RECT()
            SPI_GETWORKAREA = 48
            if ctypes.windll.user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rect), 0):
                x = int(rect.left)
                y = int(rect.top)
                w = max(int(rect.right - rect.left), 900)
                h = max(int(rect.bottom - rect.top), 620)
                return x, y, w, h
        except Exception:
            pass

        try:
            sw = max(int(win.winfo_screenwidth() or 0), 1200)
            sh = max(int(win.winfo_screenheight() or 0), 700)
            return 0, 0, sw, sh
        except Exception:
            pass

        try:
            size = str(fallback_geometry).split("+")[0]
            w, h = size.split("x", 1)
            return 0, 0, int(w), int(h)
        except Exception:
            return 0, 0, 1260, 760

    def _enter_fullscreen(self, win, fallback_geometry="1260x760"):
        """Gerçek fullscreen yerine görev çubuğuna taşmayan zoomed/workarea görünümü uygula."""
        self._capture_window_restore_state(win)
        try:
            win.update_idletasks()
        except Exception:
            pass

        # Windows/RDP tarafında -fullscreen bazen pencereyi ekrandan taşırıyor.
        # Bu yüzden önce normal pencereyi workarea ölçüsüne oturtup sonra zoomed yapıyoruz.
        try:
            win.attributes("-fullscreen", False)
        except Exception:
            pass
        try:
            win.overrideredirect(False)
        except Exception:
            pass
        try:
            win.state("normal")
        except Exception:
            pass

        x, y, sw, sh = self._workarea_geometry(win, fallback_geometry=fallback_geometry)
        try:
            win.geometry(f"{sw}x{sh}+{x}+{y}")
        except Exception:
            try:
                win.geometry(fallback_geometry)
            except Exception:
                pass

        try:
            win.update_idletasks()
        except Exception:
            pass
        try:
            win.state("zoomed")
        except Exception:
            try:
                win.wm_state("zoomed")
            except Exception:
                pass

        try:
            win.lift()
        except Exception:
            pass

        try:
            win.focus_force()
        except Exception:
            pass

        win._ud_used_fullscreen_attr = False
        win._ud_is_fullscreen = True
        return True

    def _exit_fullscreen(self, win, fallback_geometry="1260x760"):
        try:
            if getattr(win, "_ud_used_fullscreen_attr", False):
                win.attributes("-fullscreen", False)
        except Exception:
            pass

        try:
            win.overrideredirect(False)
        except Exception:
            pass

        restored = False
        prev_geo = getattr(win, "_ud_restore_geometry", "")
        if prev_geo:
            try:
                win.geometry(prev_geo)
                restored = True
            except Exception:
                pass

        if not restored:
            try:
                win.geometry(fallback_geometry)
            except Exception:
                pass

        try:
            prev_state = getattr(win, "_ud_restore_state", "normal")
            if prev_state == "zoomed":
                try:
                    win.state("zoomed")
                except Exception:
                    try:
                        win.wm_state("zoomed")
                    except Exception:
                        pass
            else:
                try:
                    win.state("normal")
                except Exception:
                    pass
        except Exception:
            pass

        try:
            win.lift()
        except Exception:
            pass

        try:
            win.focus_force()
        except Exception:
            pass

        win._ud_is_fullscreen = False
        return True

    def _toggle_window_fullscreen(self, win, fallback_geometry="1260x760", force=None):
        is_full = bool(getattr(win, "_ud_is_fullscreen", False))
        if force is True or (force is None and not is_full):
            self._enter_fullscreen(win, fallback_geometry=fallback_geometry)
        else:
            self._exit_fullscreen(win, fallback_geometry=fallback_geometry)
        return "break"

    def _request_fullscreen_on_open(self, win, fallback_geometry="1260x760"):
        """Pencereyi tek hamlede ekrana oturtur.

        Önceki sürüm 10/200/600 ms'de üst üste fullscreen denediği için
        özellikle RDP/CNC ekranlarında beyaz/siyah flash yapıyordu.
        Burada pencere önce gizlenir, geometri/zoom ayarlanır, sonra bir kez gösterilir.
        """
        def _apply_once():
            try:
                win.attributes("-fullscreen", False)
            except Exception:
                pass
            try:
                win.overrideredirect(False)
            except Exception:
                pass
            try:
                win.update_idletasks()
            except Exception:
                pass

            applied = False
            try:
                win.state("zoomed")
                applied = True
            except Exception:
                try:
                    win.wm_state("zoomed")
                    applied = True
                except Exception:
                    applied = False

            if not applied:
                try:
                    x, y, sw, sh = self._workarea_geometry(win, fallback_geometry=fallback_geometry)
                    win.geometry(f"{sw}x{sh}+{x}+{y}")
                except Exception:
                    try:
                        win.geometry(fallback_geometry)
                    except Exception:
                        pass

            try:
                win.deiconify()
            except Exception:
                pass
            try:
                win.lift()
            except Exception:
                pass
            try:
                win.focus_force()
            except Exception:
                pass
            win._ud_used_fullscreen_attr = False
            win._ud_is_fullscreen = True

        try:
            win.withdraw()
        except Exception:
            pass
        try:
            win.after_idle(_apply_once)
        except Exception:
            _apply_once()

    def _bind_window_shortcuts(self, win, fallback_geometry="1260x760"):
        try:
            win.bind("<F11>", lambda e, w=win, g=fallback_geometry: self._toggle_window_fullscreen(w, fallback_geometry=g))
            win.bind(
                "<Escape>",
                lambda e, w=win, g=fallback_geometry: self._toggle_window_fullscreen(w, fallback_geometry=g, force=False)
                if getattr(w, "_ud_is_fullscreen", False)
                else "break",
            )
        except Exception:
            pass
    def _open_order_form(self, order_no, parent=None):
        if not order_no:
            messagebox.showwarning("Sipariş", "Açılacak sipariş numarası bulunamadı.", parent=parent or self)
            return

        def _try_load_into_form(form_obj):
            if form_obj is None:
                return False
            candidate_attrs = (
                "siparis_no_var", "siparisno_var", "sipno_var", "evrak_no_var", "evrakno_var"
            )
            for attr in candidate_attrs:
                obj = getattr(form_obj, attr, None)
                if obj is not None and hasattr(obj, "set"):
                    try:
                        obj.set(order_no)
                        break
                    except Exception:
                        pass
            candidate_methods = (
                "load_order_by_no", "load_order", "load_by_order_no", "open_order", "show_order",
                "siparis_yukle", "load_siparis", "yukle_siparis", "siparis_getir", "siparis_ara"
            )
            for name in candidate_methods:
                fn = getattr(form_obj, name, None)
                if callable(fn):
                    for args in ((order_no,), (), (str(order_no),)):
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

        # 1) mevcut ana pencere içinden açmayı dene
        root_candidates = [parent, self.parent, self, getattr(self, "master", None)]
        root_candidates = [x for x in root_candidates if x is not None]
        module_candidates = ("ui.siparis_form", "ui.siparis_ekle_form")
        class_candidates = ("SiparisForm", "SiparisEkleForm", "SiparisFormu")
        kwarg_names = ("siparis_no", "order_no", "evrak_no", "sipno")

        imported = []
        for module_name in module_candidates:
            try:
                mod = importlib.import_module(module_name)
                imported.append(mod)
            except Exception:
                continue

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

        # 2) direkt formu instantiate etmeyi dene
        for mod in imported:
            for cls_name in class_candidates:
                form_cls = getattr(mod, cls_name, None)
                if form_cls is None:
                    continue
                for kwargs in ({k: order_no} for k in kwarg_names):
                    try:
                        form = form_cls(self.parent or self, self.db_manager, **kwargs)
                        self._maximize_window(form, fallback_geometry="1400x900")
                        self._bind_window_shortcuts(form, fallback_geometry="1400x900")
                        _try_load_into_form(form)
                        return
                    except TypeError:
                        continue
                    except Exception:
                        continue
                try:
                    form = form_cls(self.parent or self, self.db_manager)
                    self._maximize_window(form, fallback_geometry="1400x900")
                    self._bind_window_shortcuts(form, fallback_geometry="1400x900")
                    _try_load_into_form(form)
                    return
                except Exception:
                    continue

        messagebox.showinfo(
            "Sipariş Formu",
            f"Sipariş formu otomatik açılamadı.\nSipariş No: {order_no}\n\nNot: Form sınıf adı veya açma metodu projede farklı olabilir.",
            parent=parent or self,
        )
    def _build_date_entry(self, parent, textvariable):
        if create_tr_date_widget is not None:
            return create_tr_date_widget(
                parent,
                textvariable=textvariable,
                width=11,
                font=("Segoe UI", 10, "bold"),
                entry_bg="#111827",
                entry_fg="#f8fafc",
                entry_border="#334155",
                focus_border="#38bdf8",
                calendar_bg="#0f172a",
                calendar_fg="#f8fafc",
                header_bg="#1d4ed8",
                header_fg="#ffffff",
                select_bg="#38bdf8",
                select_fg="#ffffff",
                weekend_fg="#bfdbfe",
                other_bg="#111827",
                other_fg="#94a3b8",
                fallback_bg="#111827",
                fallback_fg="#f8fafc",
                fallback_border="#334155",
            )
        ent = tk.Entry(parent, textvariable=textvariable, width=12, font=("Segoe UI", 10, "bold"),
                       bg="#111827", fg="#f8fafc", insertbackground="white", relief="solid", bd=1)
        return ent
    def _build_ui(self):
        outer = tk.Frame(self, bg="#0b1220")
        outer.pack(fill="both", expand=True)
        header = tk.Frame(outer, bg="#111827", height=84)
        header.pack(fill="x", padx=12, pady=(12, 8))
        header.pack_propagate(False)
        left = tk.Frame(header, bg="#111827")
        left.pack(side="left", fill="y", padx=16, pady=12)
        tk.Label(left, text="🚀 DASHBOARD PRO", font=("Segoe UI", 22, "bold"),
                 bg="#111827", fg="white").pack(anchor="w")
        self.header_subtitle = tk.Label(left, text="Ana dashboard + smart dashboard birleşik görünüm",
                                        font=("Segoe UI", 10), bg="#111827", fg="#94a3b8")
        self.header_subtitle.pack(anchor="w", pady=(4, 0))
        right = tk.Frame(header, bg="#111827")
        right.pack(side="right", padx=16, pady=14)
        self.start_var = tk.StringVar()
        self.end_var = tk.StringVar()
        self._bind_date_var_traces()
        controls = tk.Frame(right, bg="#111827")
        controls.pack(anchor="e")
        tk.Label(controls, text="Başlangıç:", bg="#111827", fg="white",
                 font=("Segoe UI", 10, "bold")).pack(side="left", padx=(0, 4))
        self.start_cal = self._build_date_entry(controls, self.start_var)
        self.start_cal.pack(side="left", padx=(0, 4), ipady=2)
        if open_date_dropdown is not None:
            btn = tk.Button(controls, text="📅", bg="#2563eb", fg="white", relief="flat", bd=0,
                            padx=6, pady=2, font=("Segoe UI", 10, "bold"), cursor="hand2")
            btn.configure(command=lambda w=self.start_cal, a=btn: open_date_dropdown(w, anchor_widget=a))
            btn.pack(side="left", padx=(0, 10))
        tk.Label(controls, text="Bitiş:", bg="#111827", fg="white",
                 font=("Segoe UI", 10, "bold")).pack(side="left", padx=(0, 4))
        self.end_cal = self._build_date_entry(controls, self.end_var)
        self.end_cal.pack(side="left", padx=(0, 4), ipady=2)
        if open_date_dropdown is not None:
            btn = tk.Button(controls, text="📅", bg="#2563eb", fg="white", relief="flat", bd=0,
                            padx=6, pady=2, font=("Segoe UI", 10, "bold"), cursor="hand2")
            btn.configure(command=lambda w=self.end_cal, a=btn: open_date_dropdown(w, anchor_widget=a))
            btn.pack(side="left", padx=(0, 10))
        for widget in (self.start_cal, self.end_cal):
            try:
                widget.bind("<KeyRelease>", lambda e: self._on_date_change())
                widget.bind("<<DateEntrySelected>>", lambda e: self._on_date_change())
                widget.bind("<FocusOut>", lambda e: self._on_date_change())
                widget.bind("<Return>", lambda e: self._on_date_change())
            except Exception:
                pass
        tk.Button(controls, text="BUGÜN", command=lambda: self._set_today(refresh=True),
                  bg="#0f766e", fg="white", relief="flat", bd=0, padx=10, pady=6,
                  font=("Segoe UI", 9, "bold"), cursor="hand2").pack(side="left", padx=(0, 6))
        tk.Button(controls, text="BU HAFTA", command=self._set_this_week,
                  bg="#1d4ed8", fg="white", relief="flat", bd=0, padx=10, pady=6,
                  font=("Segoe UI", 9, "bold"), cursor="hand2").pack(side="left", padx=(0, 6))
        tk.Button(controls, text="BU AY", command=self._set_this_month,
                  bg="#6d28d9", fg="white", relief="flat", bd=0, padx=10, pady=6,
                  font=("Segoe UI", 9, "bold"), cursor="hand2").pack(side="left", padx=(0, 6))
        tk.Button(controls, text="YENİLE", command=lambda: self._schedule_refresh(0),
                  bg="#0ea5e9", fg="white", relief="flat", bd=0, padx=12, pady=6,
                  font=("Segoe UI", 9, "bold"), cursor="hand2").pack(side="left", padx=(0, 6))
        tk.Button(controls, text="KAPAT", command=self.on_closing,
                  bg="#dc2626", fg="white", relief="flat", bd=0, padx=12, pady=6,
                  font=("Segoe UI", 9, "bold"), cursor="hand2").pack(side="left")
        canvas_wrap = tk.Frame(outer, bg="#0b1220")
        canvas_wrap.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        self.canvas = tk.Canvas(canvas_wrap, bg="#0b1220", highlightthickness=0)
        self.vsb = ttk.Scrollbar(canvas_wrap, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.vsb.set)
        self.vsb.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.scroll_inner = tk.Frame(self.canvas, bg="#0b1220")
        self.canvas_window = self.canvas.create_window((0, 0), window=self.scroll_inner, anchor="nw")
        self.scroll_inner.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self.canvas_window, width=e.width))
        self.canvas.bind_all("<MouseWheel>", self._on_mousewheel)
        self._build_summary_section(self.scroll_inner)
        self._build_stage_section(self.scroll_inner)
        self._build_analysis_section(self.scroll_inner)
        footer_bar = tk.Frame(outer, bg="#111827")
        footer_bar.pack(fill="x")

        self._dashboard_progress = ttk.Progressbar(
            footer_bar, mode="indeterminate", length=180, style="Horizontal.TProgressbar"
        )
        self._dashboard_progress.pack(side="left", padx=(14, 8), pady=8)
        self._dashboard_progress.pack_forget()

        self._dashboard_elapsed = tk.Label(
            footer_bar, text="", font=("Segoe UI", 9, "bold"),
            bg="#111827", fg="#fbbf24", anchor="w"
        )
        self._dashboard_elapsed.pack(side="left", padx=(0, 10), pady=8)
        self._dashboard_elapsed.pack_forget()

        self._dashboard_loading_after_id = None
        self._dashboard_loading_started = 0.0
        self._dashboard_loading_message = ""

        self.footer = tk.Label(footer_bar, text="Hazırlanıyor...", font=("Segoe UI", 9),
                               bg="#111827", fg="#94a3b8", anchor="w", padx=16, pady=8)
        self.footer.pack(side="left", fill="x", expand=True)
    def _section_title(self, parent, text, icon):
        row = tk.Frame(parent, bg="#0b1220")
        row.pack(fill="x", pady=(10, 8))
        tk.Label(row, text=f"{icon}  {text}", font=("Segoe UI", 15, "bold"),
                 bg="#0b1220", fg="white", anchor="w").pack(side="left")
    def _build_summary_section(self, parent):
        self._section_title(parent, "YÖNETİM ÖZETİ", "📊")
        grid = tk.Frame(parent, bg="#0b1220")
        grid.pack(fill="x")
        for i in range(4):
            grid.grid_columnconfigure(i, weight=1)
        defs = [
            ("Onay Geliri", "onay_revenue", "#1d4ed8"),
            ("Onaylanan M²", "onay_m2", "#2563eb"),
            ("Sipariş / Kapak", "onay_count", "#0f766e"),
            ("Kargo Ek Ücret", "extra_kargo", "#b45309"),
            ("Acil Ek Ücret", "extra_acil", "#dc2626"),
            ("Kapak Farkı", "extra_kapak", "#a16207"),
            ("Canlı Skor", "score", "#7c3aed"),
            ("Teslim Riski", "risk", "#be123c"),
        ]
        for idx, (title, key, accent) in enumerate(defs):
            self._build_metric_card(grid, title, key, accent, idx // 4, idx % 4)
    def _build_stage_section(self, parent):
        self._section_title(parent, "ÜRETİM AKIŞI + BEKLEYENLER", "🏭")
        grid = tk.Frame(parent, bg="#0b1220")
        grid.pack(fill="x")
        for i in range(3):
            grid.grid_columnconfigure(i, weight=1)
        for idx, stage in enumerate(self.stages):
            self._build_stage_card(grid, stage, idx // 3, idx % 3)
    def _build_waiting_section(self, parent):
        self._section_title(parent, "BEKLEYEN İŞLER", "⏳")
        grid = tk.Frame(parent, bg="#0b1220")
        grid.pack(fill="x")
        for i in range(3):
            grid.grid_columnconfigure(i, weight=1)
        for idx, (key, wd) in enumerate(self.waiting_defs.items()):
            self._build_waiting_card(grid, key, wd, idx // 3, idx % 3)
    def _build_analysis_section(self, parent):
        self._section_title(parent, "AKILLI ANALİZ", "🧠")
        wrap = tk.Frame(parent, bg="#0b1220")
        wrap.pack(fill="both", expand=True)
        grid = tk.Frame(wrap, bg="#0b1220")
        grid.pack(fill="x")
        for i in range(3):
            grid.grid_columnconfigure(i, weight=1)
        defs = [
            ("Backlog", "backlog", "#0ea5e9"),
            ("Darboğaz", "bottleneck", "#f59e0b"),
            ("Akış Dengesi", "flow", "#3b82f6"),
            ("En Hızlı Aşama", "fastest", "#8b5cf6"),
            ("Tahmini Temizleme", "eta", "#14b8a6"),
            ("Aralık", "date_range", "#475569"),
        ]
        for idx, (title, key, accent) in enumerate(defs):
            self._build_metric_card(grid, title, key, accent, idx // 3, idx % 3)
        rec = tk.Frame(wrap, bg="#111827", highlightbackground="#334155", highlightthickness=1, bd=0)
        rec.pack(fill="both", expand=True, pady=(10, 0))
        tk.Frame(rec, bg="#06b6d4", height=4).pack(fill="x")
        tk.Label(rec, text="CANLI ÖNERİLER", font=("Segoe UI", 13, "bold"),
                 bg="#111827", fg="white").pack(anchor="w", padx=16, pady=(16, 8))
        self.recommendation_labels = []
        for _ in range(4):
            lbl = tk.Label(rec, text="• Analiz hazırlanıyor...",
                           font=("Segoe UI", 10),
                           bg="#111827", fg="#dbe4f0",
                           justify="left", wraplength=1400, anchor="w")
            lbl.pack(fill="x", padx=16, pady=(0, 8))
            self.recommendation_labels.append(lbl)
    def _build_metric_card(self, parent, title, value_key, accent, row, col):
        card = tk.Frame(parent, bg="#111827", highlightbackground="#334155", highlightthickness=1, bd=0)
        card.grid(row=row, column=col, padx=6, pady=6, sticky="nsew")
        tk.Frame(card, bg=accent, height=4).pack(fill="x")
        body = tk.Frame(card, bg="#111827")
        body.pack(fill="both", expand=True, padx=12, pady=12)
        tk.Label(body, text=title.upper(), font=("Segoe UI", 8, "bold"),
                 bg="#111827", fg="#94a3b8", anchor="w").pack(fill="x")
        lbl = tk.Label(body, text="--", font=("Segoe UI", 13, "bold"),
                       bg="#111827", fg="white", anchor="w", justify="left", wraplength=260)
        lbl.pack(fill="x", pady=(8, 2))
        self.analysis_labels[value_key] = lbl
        if value_key in self.summary_labels:
            self.summary_labels[value_key] = lbl
        else:
            self.summary_labels.setdefault(value_key, lbl)
    def _build_stage_card(self, parent, stage, row, col):
        card = tk.Frame(parent, bg="#111827", highlightbackground="#334155", highlightthickness=1, bd=0)
        card.grid(row=row, column=col, padx=6, pady=6, sticky="nsew")
        tk.Frame(card, bg=stage["c"], height=4).pack(fill="x")
        body = tk.Frame(card, bg="#111827")
        body.pack(fill="both", expand=True, padx=12, pady=12)
        wait_key = self.stage_waiting_map.get(stage["n"])
        wait_cfg = self.waiting_defs.get(wait_key, {"l": "Bekleyenler", "c": stage["c"], "i": "⏳"})
        done_box = tk.Frame(body, bg="#0f172a", highlightbackground="#22324c", highlightthickness=1, bd=0, cursor="hand2")
        done_box.pack(fill="x")
        done_head = tk.Frame(done_box, bg="#0f172a")
        done_head.pack(fill="x", padx=12, pady=(10, 2))
        tk.Label(done_head, text=f'{stage["i"]}  {stage["l"].upper()}', font=("Segoe UI", 11, "bold"),
                 bg="#0f172a", fg=stage["c"], anchor="w", cursor="hand2").pack(side="left")
        tk.Label(done_head, text="TAMAMLANAN", font=("Segoe UI", 8, "bold"),
                 bg="#0f172a", fg="#94a3b8", anchor="e", cursor="hand2").pack(side="right")
        m2_lbl = tk.Label(done_box, text="0,00 m²", font=("Segoe UI", 21, "bold"),
                          bg="#0f172a", fg="white", anchor="w", cursor="hand2")
        m2_lbl.pack(fill="x", padx=12, pady=(2, 0))
        speed_lbl = tk.Label(done_box, text="0,0 m²/sa", font=("Segoe UI", 10, "bold"),
                             bg="#0f172a", fg="#e2e8f0", anchor="w", cursor="hand2")
        speed_lbl.pack(fill="x", padx=12, pady=(8, 0))
        count_lbl = tk.Label(done_box, text="0 sipariş | 0 kapak", font=("Segoe UI", 9),
                             bg="#0f172a", fg="#cbd5e1", anchor="w", cursor="hand2")
        count_lbl.pack(fill="x", padx=12, pady=(5, 0))
        days_lbl = tk.Label(done_box, text="0 aktif gün", font=("Segoe UI", 8),
                            bg="#0f172a", fg="#7c8aa5", anchor="w", cursor="hand2")
        days_lbl.pack(fill="x", padx=12, pady=(4, 10))
        tk.Frame(body, bg="#111827", height=8).pack(fill="x")
        wait_box = tk.Frame(body, bg="#111827", highlightbackground="#22324c", highlightthickness=1, bd=0, cursor="hand2")
        wait_box.pack(fill="x")
        wait_head = tk.Frame(wait_box, bg="#111827")
        wait_head.pack(fill="x", padx=12, pady=(10, 2))
        tk.Label(wait_head, text=f'{wait_cfg["i"]}  {wait_cfg["l"].upper()}',
                 font=("Segoe UI", 10, "bold"),
                 bg="#111827", fg=wait_cfg["c"], anchor="w", cursor="hand2").pack(side="left")
        tk.Label(wait_head, text="BEKLEYEN", font=("Segoe UI", 8, "bold"),
                 bg="#111827", fg="#94a3b8", anchor="e", cursor="hand2").pack(side="right")
        wait_total_lbl = tk.Label(wait_box, text="0,00 m²", font=("Segoe UI", 15, "bold"),
                                  bg="#111827", fg="white", anchor="w", cursor="hand2")
        wait_total_lbl.pack(fill="x", padx=12, pady=(2, 0))
        wait_range_lbl = tk.Label(wait_box, text="Aralık: 0,00 m²", font=("Segoe UI", 9, "bold"),
                                  bg="#111827", fg="#cbd5e1", anchor="w", cursor="hand2")
        wait_range_lbl.pack(fill="x", padx=12, pady=(6, 0))
        wait_count_lbl = tk.Label(wait_box, text="Aralık: 0 dosya | Genel: 0 dosya", font=("Segoe UI", 8),
                                  bg="#111827", fg="#94a3b8", anchor="w", justify="left", wraplength=360, cursor="hand2")
        wait_count_lbl.pack(fill="x", padx=12, pady=(4, 10))
        progress_wrap = tk.Frame(body, bg="#111827")
        progress_wrap.pack(fill="x", pady=(10, 0))
        tk.Label(progress_wrap, text="Akış", font=("Segoe UI", 8, "bold"),
                 bg="#111827", fg="#94a3b8").pack(side="left")
        progress_text = tk.Label(progress_wrap, text="%0,0", font=("Segoe UI", 8, "bold"),
                                 bg="#111827", fg="#e2e8f0")
        progress_text.pack(side="right")
        progress_canvas = tk.Canvas(body, height=8, bg="#111827", highlightthickness=0, bd=0)
        progress_canvas.pack(fill="x", pady=(4, 0))
        progress_canvas.create_rectangle(0, 0, 1, 8, fill="#1f2937", outline="#1f2937", tags="track")
        progress_canvas.create_rectangle(0, 0, 1, 8, fill=stage["c"], outline=stage["c"], tags="fill")
        progress_canvas._progress_ratio = 0.0
        progress_canvas._progress_color = stage["c"]
        progress_canvas.bind("<Configure>", lambda e, c=progress_canvas: self._draw_progress_canvas(c))
        self._bind_click_recursive(done_box, lambda e=None, s=stage["n"]: self._open_stage_orders(s, waiting=False))
        # Smart Dashboard referansı: aralık ve genel toplam ayrı açılır.
        # Unified'da ana bekleyen kutusu/büyük m² -> genel toplam; "Aralık" satırı -> seçili tarih aralığı.
        try:
            wait_box.bind("<Button-1>", lambda e=None, s=stage["n"]: self._open_stage_orders(s, waiting=True, waiting_scope="total"))
            wait_head.bind("<Button-1>", lambda e=None, s=stage["n"]: self._open_stage_orders(s, waiting=True, waiting_scope="total"))
            wait_total_lbl.bind("<Button-1>", lambda e=None, s=stage["n"]: self._open_stage_orders(s, waiting=True, waiting_scope="total"))
            wait_range_lbl.bind("<Button-1>", lambda e=None, s=stage["n"]: self._open_stage_orders(s, waiting=True, waiting_scope="range"))
            wait_count_lbl.bind("<Button-1>", lambda e=None, s=stage["n"]: self._open_stage_orders(s, waiting=True, waiting_scope="range"))
        except Exception:
            pass
        self.stage_cards[stage["n"]] = {
            "m2": m2_lbl,
            "speed": speed_lbl,
            "count": count_lbl,
            "days": days_lbl,
            "progress_canvas": progress_canvas,
            "progress_text": progress_text,
            "stage_color": stage["c"],
        }
        if wait_key:
            self.waiting_cards[wait_key] = {
                "total": wait_total_lbl,
                "range": wait_range_lbl,
                "count": wait_count_lbl,
            }
    def _build_waiting_card(self, parent, key, waiting, row, col):
        card = tk.Frame(parent, bg="#111827", highlightbackground="#334155", highlightthickness=1, bd=0)
        card.grid(row=row, column=col, padx=6, pady=6, sticky="nsew")
        tk.Frame(card, bg=waiting["c"], height=4).pack(fill="x")
        body = tk.Frame(card, bg="#111827")
        body.pack(fill="both", expand=True, padx=14, pady=14)
        tk.Label(body, text=f'{waiting["i"]}  {waiting["l"].upper()}', font=("Segoe UI", 11, "bold"),
                 bg="#111827", fg=waiting["c"], anchor="w").pack(fill="x")
        total_lbl = tk.Label(body, text="0,00 m²", font=("Segoe UI", 18, "bold"),
                             bg="#111827", fg="white", anchor="w")
        total_lbl.pack(fill="x", pady=(10, 0))
        range_lbl = tk.Label(body, text="Aralık: 0,00 m²", font=("Segoe UI", 10, "bold"),
                             bg="#111827", fg="#cbd5e1", anchor="w")
        range_lbl.pack(fill="x", pady=(8, 0))
        count_lbl = tk.Label(body, text="0 dosya", font=("Segoe UI", 8),
                             bg="#111827", fg="#94a3b8", anchor="w", wraplength=360, justify="left")
        count_lbl.pack(fill="x", pady=(6, 0))
        self.waiting_cards[key] = {
            "total": total_lbl,
            "range": range_lbl,
            "count": count_lbl,
        }
    def _bind_click_recursive(self, widget, callback):
        try:
            widget.bind("<Button-1>", callback)
            widget.configure(cursor="hand2")
        except Exception:
            pass
        for child in widget.winfo_children():
            self._bind_click_recursive(child, callback)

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
                self._dashboard_progress.pack(side="left", padx=(14, 8), pady=8)
                self._dashboard_progress.start(12)
            if getattr(self, "_dashboard_elapsed", None) is not None:
                self._dashboard_elapsed.pack(side="left", padx=(0, 10), pady=8)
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
            if getattr(self, "_dashboard_elapsed", None) is not None:
                self._dashboard_elapsed.config(text=f"⏱ {elapsed:.1f} sn")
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

    def _draw_progress_canvas(self, canvas):
        try:
            width = max(int(canvas.winfo_width()), 1)
            height = max(int(canvas.winfo_height()), 1)
            ratio = max(0.0, min(float(getattr(canvas, "_progress_ratio", 0.0)), 1.0))
            color = str(getattr(canvas, "_progress_color", "#38bdf8"))
            canvas.coords("track", 0, 0, width, height)
            canvas.itemconfigure("track", fill="#1f2937", outline="#1f2937")
            canvas.coords("fill", 0, 0, int(width * ratio), height)
            canvas.itemconfigure("fill", fill=color, outline=color)
        except Exception:
            pass
    def _set_progress_value(self, canvas, ratio, color):
        try:
            canvas._progress_ratio = max(0.0, min(float(ratio or 0.0), 1.0))
            canvas._progress_color = color or "#38bdf8"
        except Exception:
            pass
        self._draw_progress_canvas(canvas)
    def _stage_config(self, stage_name):
        for stage in self.stages:
            if stage["n"] == stage_name:
                return stage
        return None
    def _order_no_expr(self, cur, alias="") -> str:
        cols = self._siparisler_columns(cur)
        return _build_text_expr_from_columns(cols, ("SIPARISNO", "SIPARIS_NO", "SIPNO", "EVRAKNO", "EVRAK_NO"), alias=alias)
    def _customer_expr(self, cur, alias="") -> str:
        cols = self._siparisler_columns(cur)
        return _build_text_expr_from_columns(cols, ("MUSTERI", "MUSTERIADI", "CARIADI", "FIRMAADI", "CARI_ADI"), alias=alias)
    def _model_expr(self, cur, alias="") -> str:
        cols = self._siparisler_columns(cur)
        return _build_text_expr_from_columns(cols, ("MODEL", "MODELADI", "URUNADI", "STOKADI", "KAPAKMODEL"), alias=alias)
    def _renk_expr(self, cur, alias="") -> str:
        cols = self._siparisler_columns(cur)
        return _build_text_expr_from_columns(cols, ("RENK", "RENK1", "RENKADI"), alias=alias)
    def _renk2_expr(self, cur, alias="") -> str:
        cols = self._siparisler_columns(cur)
        return _build_text_expr_from_columns(cols, ("RENK2", "RENK_2", "ARKARENK", "ARKA_RENK"), alias=alias)
    def _teslim_tarih_expr(self, cur, alias="") -> str:
        cols = self._siparisler_columns(cur)
        expr = _fast_datetime_expr_from_columns(
            cols,
            ("TESLIMTARIHI_Tarih", "TESLIMTARIHI_TARIH", "TESLIMTARIHI", "TESLIM_TARIHI", "TESLIM_TARIH"),
            alias=alias,
        )
        return _nullify_fake_date_expr(expr)

    def _open_stage_orders(self, stage_name, waiting=False, waiting_scope="range"):
        if self._is_closing:
            return
        st, en = self._get_current_date_range()
        if not st or not en:
            messagebox.showwarning("Tarih", "Önce geçerli başlangıç ve bitiş tarihi seçin.", parent=self)
            return
        stage = self._stage_config(stage_name)
        if not stage:
            return
        wait_key = self.stage_waiting_map.get(stage_name)
        wait_cfg = self.waiting_defs.get(wait_key, {"l": "Bekleyenler"})
        if waiting:
            scope_text = "Genel Toplam" if waiting_scope == "total" else "Seçili Aralık"
            title_text = f"{wait_cfg['l']} | {scope_text}"
        else:
            title_text = f"{stage['full']}"
        subtitle = f"Aralık: {st.strftime('%d.%m.%Y')} - {en.strftime('%d.%m.%Y')}"
        win = tk.Toplevel(self)
        try:
            win.withdraw()
        except Exception:
            pass
        win.title(f"{title_text} | Sipariş Listesi")
        win.configure(bg="#0b1220")
        self._bind_window_shortcuts(win, fallback_geometry="1260x760")
        self._request_fullscreen_on_open(win, fallback_geometry="1260x760")
        win._all_rows = []
        win._filtered_rows = []
        win._total_match = 0
        win._popup_title = title_text
        win._base_summary = subtitle
        outer = tk.Frame(win, bg="#0b1220")
        outer.pack(fill="both", expand=True)
        header = tk.Frame(outer, bg="#111827")
        header.pack(fill="x", padx=10, pady=(10, 6))
        tk.Label(header, text=title_text, font=("Segoe UI", 16, "bold"),
                 bg="#111827", fg="white").pack(anchor="w", padx=14, pady=(12, 2))
        tk.Label(header, text=subtitle, font=("Segoe UI", 9),
                 bg="#111827", fg="#94a3b8").pack(anchor="w", padx=14, pady=(0, 10))
        toolbar = tk.Frame(outer, bg="#0b1220")
        toolbar.pack(fill="x", padx=10, pady=(0, 6))
        status_var = tk.StringVar(value="Liste hazırlanıyor...")
        summary_var = tk.StringVar(value=subtitle)
        search_var = tk.StringVar()
        left_tools = tk.Frame(toolbar, bg="#0b1220")
        left_tools.pack(side="left", fill="x", expand=True)
        tk.Label(left_tools, text="Ara:", font=("Segoe UI", 9, "bold"),
                 bg="#0b1220", fg="#e2e8f0").pack(side="left", padx=(0, 6))
        search_entry = tk.Entry(left_tools, textvariable=search_var, width=34,
                                font=("Segoe UI", 10), bg="#111827", fg="#f8fafc",
                                insertbackground="white", relief="solid", bd=1)
        search_entry.pack(side="left", ipady=4, padx=(0, 6))
        tk.Button(left_tools, text="Temizle",
                  command=lambda: search_var.set(""),
                  bg="#334155", fg="white", relief="flat", bd=0, padx=10, pady=6,
                  font=("Segoe UI", 9, "bold"), cursor="hand2").pack(side="left", padx=(0, 6))
        tk.Button(left_tools, text="Excel'e Aktar",
                  command=lambda w=win: self._export_popup_rows(w),
                  bg="#0f766e", fg="white", relief="flat", bd=0, padx=12, pady=6,
                  font=("Segoe UI", 9, "bold"), cursor="hand2").pack(side="left", padx=(0, 6))
        tk.Button(left_tools, text="⛶ Tam Ekran",
                  command=lambda w=win: self._toggle_window_fullscreen(w, fallback_geometry="1260x760"),
                  bg="#334155", fg="white", relief="flat", bd=0, padx=12, pady=6,
                  font=("Segoe UI", 9, "bold"), cursor="hand2").pack(side="left")
        info = tk.Frame(outer, bg="#0b1220")
        info.pack(fill="x", padx=10, pady=(0, 6))
        tk.Label(info, textvariable=status_var, font=("Segoe UI", 9, "bold"),
                 bg="#0b1220", fg="#cbd5e1").pack(side="left")
        tk.Label(info, textvariable=summary_var, font=("Segoe UI", 9),
                 bg="#0b1220", fg="#94a3b8").pack(side="right")
        table_wrap = tk.Frame(outer, bg="#111827")
        table_wrap.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        columns = ("siparis_no", "musteri", "model", "renk", "renk2", "m2", "adet", "islem_tarihi", "teslim_tarihi")
        tree = ttk.Treeview(table_wrap, columns=columns, show="headings")
        headings = {
            "siparis_no": "Sipariş No",
            "musteri": "Müşteri",
            "model": "Model",
            "renk": "Renk",
            "renk2": "Renk2",
            "m2": "M²",
            "adet": "Kapak",
            "islem_tarihi": "İşlem Tarihi",
            "teslim_tarihi": "Teslim",
        }
        widths = {
            "siparis_no": 120,
            "musteri": 220,
            "model": 170,
            "renk": 120,
            "renk2": 120,
            "m2": 90,
            "adet": 90,
            "islem_tarihi": 145,
            "teslim_tarihi": 145,
        }
        for col in columns:
            tree.heading(col, text=headings[col])
            anchor = "e" if col in {"m2", "adet"} else "w"
            tree.column(col, width=widths[col], anchor=anchor, stretch=(col in {"musteri", "model"}))
        ysb = ttk.Scrollbar(table_wrap, orient="vertical", command=tree.yview)
        xsb = ttk.Scrollbar(table_wrap, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=ysb.set, xscrollcommand=xsb.set)
        tree.pack(side="left", fill="both", expand=True)
        ysb.pack(side="right", fill="y")
        xsb.pack(side="bottom", fill="x")
        try:
            # Çift tık → doğrudan SİPARİŞ FORMUNU aç (düzenleme + detay aynı yerde)
            tree.bind("<Double-1>", lambda e, w=win: self._open_selected_popup_order_form(w))
            tree.bind("<Return>", lambda e, w=win: self._open_selected_popup_order_form(w))
        except Exception:
            pass
        popup_menu = tk.Menu(win, tearoff=0)
        popup_menu.add_command(label="Sipariş Formunu Aç (Düzenle)", command=lambda w=win: self._open_selected_popup_order_form(w))
        popup_menu.add_command(label="Detay Aç", command=lambda w=win: self._open_selected_popup_order(w))
        popup_menu.add_separator()
        popup_menu.add_command(label="Excel'e Aktar", command=lambda w=win: self._export_popup_rows(w))
        win._popup_menu = popup_menu
        try:
            tree.bind("<Button-3>", lambda e, w=win: self._show_popup_context_menu(e, w))
            tree.bind("<ButtonRelease-3>", lambda e, w=win: self._show_popup_context_menu(e, w))
        except Exception:
            pass
        tk.Label(outer, text="İpucu: Çift tık → Sipariş formunu (düzenleme + detay) açar. Sağ tık menüsünden salt-okunur detay açılabilir. F11 tam ekran, Esc çıkış.",
                 font=("Segoe UI", 8), bg="#0b1220", fg="#7c8aa5").pack(anchor="w", padx=12, pady=(0, 8))
        win._tree = tree
        win._status_var = status_var
        win._summary_var = summary_var
        win._search_var = search_var
        def _on_search_change(*_):
            self._apply_popup_filter(win, search_var.get())
        try:
            search_var.trace_add("write", _on_search_change)
        except Exception:
            pass
        Thread(
            target=self._load_stage_orders_worker,
            args=(win, tree, status_var, summary_var, stage_name, waiting, st, en, waiting_scope),
            daemon=True,
        ).start()
    def _open_selected_popup_order(self, win):
        try:
            if not win.winfo_exists():
                return
        except Exception:
            return
        tree = getattr(win, "_tree", None)
        if tree is None:
            return
        try:
            selected = tree.selection()
        except Exception:
            selected = ()
        if not selected:
            return
        try:
            values = tree.item(selected[0], "values")
        except Exception:
            values = ()
        order_no = str(values[0] or "").strip() if values else ""
        if not order_no:
            messagebox.showwarning("Sipariş", "Detay açmak için geçerli bir sipariş seçin.", parent=win)
            return
        self._open_order_detail_popup(order_no, parent=win)

    def _open_selected_popup_order_form(self, win):
        try:
            if not win.winfo_exists():
                return
        except Exception:
            return
        tree = getattr(win, "_tree", None)
        if tree is None:
            return
        try:
            selected = tree.selection()
        except Exception:
            selected = ()
        if not selected:
            return
        try:
            values = tree.item(selected[0], "values")
        except Exception:
            values = ()
        order_no = str(values[0] or "").strip() if values else ""
        if not order_no:
            messagebox.showwarning("Sipariş", "Sipariş formunu açmak için geçerli bir sipariş seçin.", parent=win)
            return
        self._open_order_form(order_no, parent=win)

    def _show_popup_context_menu(self, event, win):
        tree = getattr(win, "_tree", None)
        menu = getattr(win, "_popup_menu", None)
        if tree is None or menu is None:
            return
        try:
            row_id = tree.identify_row(event.y)
            if row_id:
                tree.selection_set(row_id)
                tree.focus(row_id)
            elif not tree.selection():
                return
            menu.tk_popup(event.x_root, event.y_root)
        except Exception:
            return
        finally:
            try:
                menu.grab_release()
            except Exception:
                pass

    def _open_order_detail_popup(self, order_no, parent=None):
        detail_win = tk.Toplevel(parent or self)
        try:
            detail_win.withdraw()
        except Exception:
            pass
        detail_win.title(f"Sipariş Detayı | {order_no}")
        detail_win.configure(bg="#0b1220")
        self._bind_window_shortcuts(detail_win, fallback_geometry="1180x820")
        self._request_fullscreen_on_open(detail_win, fallback_geometry="1180x820")

        outer = tk.Frame(detail_win, bg="#0b1220")
        outer.pack(fill="both", expand=True)

        header = tk.Frame(outer, bg="#111827")
        header.pack(fill="x", padx=10, pady=(10, 8))
        top = tk.Frame(header, bg="#111827")
        top.pack(fill="x", padx=14, pady=(12, 2))
        tk.Label(top, text=f"📄 Sipariş Detayı  |  {order_no}",
                 font=("Segoe UI", 15, "bold"), bg="#111827", fg="white").pack(side="left", anchor="w")
        action_box = tk.Frame(top, bg="#111827")
        action_box.pack(side="right")
        tk.Button(action_box, text="⛶ Tam Ekran",
                  command=lambda w=detail_win: self._toggle_window_fullscreen(w, fallback_geometry="1180x820"),
                  bg="#334155", fg="white", relief="flat", bd=0, padx=12, pady=6,
                  font=("Segoe UI", 9, "bold"), cursor="hand2").pack(side="left", padx=(0, 6))
        tk.Button(action_box, text="📂 Sipariş Formunu Aç",
                  command=lambda o=order_no, w=detail_win: self._open_order_form(o, parent=w),
                  bg="#2563eb", fg="white", relief="flat", bd=0, padx=12, pady=6,
                  font=("Segoe UI", 9, "bold"), cursor="hand2").pack(side="left")
        status_var = tk.StringVar(value="Detay yükleniyor...")
        tk.Label(header, textvariable=status_var,
                 font=("Segoe UI", 9), bg="#111827", fg="#94a3b8").pack(anchor="w", padx=14, pady=(0, 10))

        info_card = tk.Frame(outer, bg="#111827", highlightbackground="#334155", highlightthickness=1, bd=0)
        info_card.pack(fill="both", expand=True, padx=10, pady=(0, 10))

        meta = tk.Frame(info_card, bg="#111827")
        meta.pack(fill="x", padx=14, pady=(14, 8))
        detail_title = tk.Label(meta, text="Sipariş bilgileri hazırlanıyor...",
                                font=("Segoe UI", 12, "bold"), bg="#111827", fg="white", anchor="w")
        detail_title.pack(side="left")

        olcu_frame = tk.Frame(info_card, bg="#0f172a", highlightbackground="#334155", highlightthickness=1, bd=0)
        olcu_frame.pack(fill="x", padx=14, pady=(0, 10))
        tk.Label(olcu_frame, text="ÖLÇÜLER",
                 font=("Segoe UI", 8, "bold"), bg="#0f172a", fg="#94a3b8").pack(anchor="w", padx=12, pady=(8, 2))
        olcu_label = tk.Label(olcu_frame, text="Boy / En / Kalınlık bilgileri hazırlanıyor...",
                              font=("Segoe UI", 11, "bold"), bg="#0f172a", fg="#f8fafc",
                              anchor="w", justify="left")
        olcu_label.pack(fill="x", padx=12, pady=(0, 10))

        content_wrap = tk.Frame(info_card, bg="#111827")
        content_wrap.pack(fill="both", expand=True, padx=14, pady=(0, 14))

        canvas = tk.Canvas(content_wrap, bg="#111827", highlightthickness=0)
        vsb = ttk.Scrollbar(content_wrap, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)

        inner = tk.Frame(canvas, bg="#111827")
        window_id = canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(window_id, width=e.width))

        detail_win._detail_title = detail_title
        detail_win._detail_status_var = status_var
        detail_win._detail_inner = inner
        detail_win._detail_olcu_label = olcu_label

        Thread(target=self._load_order_detail_worker, args=(detail_win, order_no), daemon=True).start()

    def _load_order_detail_worker(self, detail_win, order_no):
        try:
            with self._sql_connection() as conn:
                cur = conn.cursor()
                try:
                    if hasattr(self.db_manager, "configure_cursor_timeout"):
                        self.db_manager.configure_cursor_timeout(cur)
                    try:
                        cur.execute("SET TRANSACTION ISOLATION LEVEL READ UNCOMMITTED")
                    except Exception:
                        pass
                    details = self._fetch_order_detail(cur, order_no)
                finally:
                    try:
                        cur.close()
                    except Exception:
                        pass
        except Exception as e:
            logger.exception("Sipariş detay popup hatası: %s", e)
            err_text = str(e)
            self._safe_after(lambda m=err_text: self._apply_order_detail_error(detail_win, m))
            return
        self._safe_after(lambda d=details: self._apply_order_detail(detail_win, d))

    def _fetch_order_detail(self, cur, order_no):
        order_no_expr = self._order_no_expr(cur)
        sql = f"SELECT TOP (1) * FROM SIPARISLER WHERE {order_no_expr} = ? ORDER BY ID DESC"
        try:
            cur.execute(sql, order_no)
        except Exception:
            sql = f"SELECT TOP (1) * FROM SIPARISLER WHERE CAST({order_no_expr} AS NVARCHAR(120)) = ?"
            cur.execute(sql, order_no)
        row = cur.fetchone()
        if not row:
            return {"order_no": order_no, "title": f"{order_no} bulunamadı", "pairs": []}
        columns = [str(col[0]) for col in (cur.description or [])]
        data = {}
        for idx, col in enumerate(columns):
            try:
                data[col] = row[idx]
            except Exception:
                data[col] = None

        def first_of(*names):
            for name in names:
                if name in data and data[name] not in (None, ""):
                    return data[name]
            return None

        def _fmt_measure(v):
            if v in (None, ""):
                return None
            if isinstance(v, datetime):
                return fmt_date(v)
            try:
                return format_number(v, 2)
            except Exception:
                s = str(v).strip()
                return s or None

        title_parts = [str(order_no)]
        musteri = first_of("MUSTERI", "MUSTERIADI", "CARIADI", "FIRMAADI", "CARI_ADI")
        model = first_of("MODEL", "MODELADI", "URUNADI", "STOKADI", "KAPAKMODEL")
        if musteri:
            title_parts.append(str(musteri))
        if model:
            title_parts.append(str(model))

        olcu_parts = []
        boy = _fmt_measure(first_of("BOY", "BOY1", "YUKSEKLIK", "UZUNLUK"))
        en = _fmt_measure(first_of("EN", "EN1", "GENISLIK", "GENİSLİK"))
        kalinlik = _fmt_measure(first_of("KALINLIK", "KALINLIK_MM", "KALINLIKMM", "KALINLIK1"))
        adet = _fmt_measure(first_of("ADET", "KAPAKADET"))
        m2v = _fmt_measure(first_of("TOPLAMM2", "M2"))
        if boy:
            olcu_parts.append(f"Boy: {boy}")
        if en:
            olcu_parts.append(f"En: {en}")
        if kalinlik:
            olcu_parts.append(f"Kalınlık: {kalinlik}")
        if adet:
            olcu_parts.append(f"Adet: {adet}")
        if m2v:
            olcu_parts.append(f"M²: {m2v}")

        priority = [
            "SIPARISNO", "SIPARIS_NO", "SIPNO", "EVRAKNO", "EVRAK_NO",
            "MUSTERI", "MUSTERIADI", "CARIADI", "FIRMAADI", "CARI_ADI",
            "MODEL", "MODELADI", "URUNADI", "STOKADI", "KAPAKMODEL",
            "BOY", "EN", "BOY1", "EN1", "GENISLIK", "GENİSLİK", "YUKSEKLIK", "UZUNLUK",
            "KALINLIK", "KALINLIK_MM", "KALINLIKMM", "KALINLIK1", "EBAT", "OLCU", "ÖLÇÜ",
            "RENK", "RENK1", "RENKADI", "RENK2", "RENK_2", "ARKARENK", "ARKA_RENK",
            "ADET", "KAPAKADET", "M2", "TOPLAMM2", "BIRIMFIYAT", "TOPFIYAT", "DDSDAHILTOPLAM",
            "SIPARISTARIHI", "SIPARISTARIHI_Tarih", "TESLIMTARIHI", "TESLIMTARIHI_Tarih",
            "ONAY", "ONAY_DT", "KESIM", "KESIM_Tarih", "ETIKETTARIH", "ETIKETTARIH_Tarih",
            "TUTKAL", "TUTKAL_Tarih", "MEMBRAN", "MEMBRAN_Tarih", "PAKETLEME", "PAKETLEME_Tarih",
            "SEVKTARIHI", "SEVKTARIHI_Tarih", "ACIKLAMA", "SIPARISTURU", "TESLIM_SEKLI",
            "KARGO", "KARGOFIYATI", "ACILFIYATI", "M2KAPAKFARKI"
        ]
        seen = set()
        ordered_cols = []
        for col in priority + columns:
            if col in data and col not in seen:
                seen.add(col)
                ordered_cols.append(col)

        pairs = []
        for col in ordered_cols:
            value = data.get(col)
            if value is None:
                continue
            if isinstance(value, datetime):
                rendered = fmt_date(value)
            else:
                rendered = str(value).strip()
            if rendered == "":
                continue
            pairs.append((col, rendered))
        return {
            "order_no": order_no,
            "title": "  •  ".join(title_parts),
            "pairs": pairs,
            "olcu_ozet": "  |  ".join(olcu_parts),
        }

    def _apply_order_detail_error(self, detail_win, error_text):
        try:
            if not detail_win.winfo_exists():
                return
        except Exception:
            return
        status_var = getattr(detail_win, "_detail_status_var", None)
        inner = getattr(detail_win, "_detail_inner", None)
        if status_var is not None:
            try:
                status_var.set(f"Hata: {error_text[:180]}")
            except Exception:
                pass
        if inner is not None:
            for child in inner.winfo_children():
                try:
                    child.destroy()
                except Exception:
                    pass
            tk.Label(inner, text=f"Sipariş detayı alınamadı.\n{error_text[:220]}",
                     font=("Segoe UI", 10), bg="#111827", fg="#fca5a5",
                     justify="left", anchor="w").pack(fill="x", padx=6, pady=10)

    def _apply_order_detail(self, detail_win, details):
        try:
            if not detail_win.winfo_exists():
                return
        except Exception:
            return
        title_lbl = getattr(detail_win, "_detail_title", None)
        status_var = getattr(detail_win, "_detail_status_var", None)
        inner = getattr(detail_win, "_detail_inner", None)
        olcu_label = getattr(detail_win, "_detail_olcu_label", None)
        if title_lbl is not None:
            try:
                title_lbl.config(text=str(details.get("title", details.get("order_no", "Sipariş"))))
            except Exception:
                pass
        if status_var is not None:
            try:
                count = len(details.get("pairs", []) or [])
                status_var.set(f"{count} alan gösteriliyor")
            except Exception:
                pass
        if olcu_label is not None:
            try:
                olcu_text = str(details.get("olcu_ozet") or "Boy / En / Kalınlık bilgisi bulunamadı")
                olcu_label.config(text=olcu_text)
            except Exception:
                pass
        if inner is None:
            return
        for child in inner.winfo_children():
            try:
                child.destroy()
            except Exception:
                pass
        pairs = list(details.get("pairs", []) or [])
        if not pairs:
            tk.Label(inner, text="Gösterilecek sipariş detayı bulunamadı.",
                     font=("Segoe UI", 10), bg="#111827", fg="#cbd5e1",
                     justify="left", anchor="w").pack(fill="x", padx=6, pady=10)
            return
        for idx, (label_text, value_text) in enumerate(pairs):
            row_bg = "#0f172a" if idx % 2 == 0 else "#111827"
            row = tk.Frame(inner, bg=row_bg)
            row.pack(fill="x", pady=1)
            tk.Label(row, text=f"{label_text}", width=24,
                     font=("Segoe UI", 9, "bold"), bg=row_bg, fg="#93c5fd",
                     anchor="w", justify="left").pack(side="left", fill="y", padx=(8, 10), pady=8)
            tk.Label(row, text=value_text,
                     font=("Segoe UI", 9), bg=row_bg, fg="#e5e7eb",
                     anchor="w", justify="left", wraplength=640).pack(side="left", fill="x", expand=True, padx=(0, 8), pady=8)

    def _load_stage_orders_worker(self, win, tree, status_var, summary_var, stage_name, waiting, st, en, waiting_scope="range"):
        try:
            with self._sql_connection() as conn:
                cur = conn.cursor()
                try:
                    if hasattr(self.db_manager, "configure_cursor_timeout"):
                        self.db_manager.configure_cursor_timeout(cur)
                    try:
                        cur.execute("SET TRANSACTION ISOLATION LEVEL READ UNCOMMITTED")
                    except Exception:
                        pass
                    rows, summary = self._fetch_stage_order_rows(cur, stage_name, waiting, st, en, waiting_scope=waiting_scope)
                finally:
                    try:
                        cur.close()
                    except Exception:
                        pass
        except Exception as e:
            logger.exception("Stage order popup hatası: %s", e)
            err_text = str(e)
            self._safe_after(lambda m=err_text: (win.winfo_exists() and status_var.set(f"Hata: {m[:140]}")))
            return
        def apply_rows():
            try:
                if not win.winfo_exists():
                    return
            except Exception:
                return
            win._all_rows = list(rows)
            win._filtered_rows = list(rows)
            win._total_match = int(summary.get("total_match", len(rows)) or len(rows))
            win._base_summary = summary.get("summary", "")
            if status_var is not None:
                win._status_var = status_var
            if summary_var is not None:
                win._summary_var = summary_var
            self._apply_popup_filter(win, getattr(win, "_search_var", tk.StringVar()).get() if hasattr(win, "_search_var") else "")
        self._safe_after(apply_rows)
    def _fetch_stage_order_rows(self, cur, stage_name, waiting, st, en, waiting_scope="range"):
        cols = self._siparisler_columns(cur)
        stage = self._stage_config(stage_name)
        if not stage:
            return [], {"status": "Aşama bulunamadı.", "summary": ""}
        start_str = st.strftime("%Y-%m-%d 00:00:00")
        end_exclusive = (en + timedelta(days=1)).strftime("%Y-%m-%d 00:00:00")
        end_inclusive = en.strftime("%Y-%m-%d 23:59:59")
        siparis_tarih_expr = self._siparis_tarih_expr(cur)
        teslim_tarih_expr = self._teslim_tarih_expr(cur)
        onay_var_expr = self._onay_var_expr(cur)
        onay_status_expr = self._onay_status_expr(cur)
        order_no_expr = f"CAST(ISNULL({self._order_no_expr(cur)}, '') AS NVARCHAR(120))"
        musteri_expr = f"CAST(ISNULL({self._customer_expr(cur)}, '') AS NVARCHAR(255))"
        model_expr = f"CAST(ISNULL({self._model_expr(cur)}, '') AS NVARCHAR(255))"
        renk_expr = f"CAST(ISNULL({self._renk_expr(cur)}, '') AS NVARCHAR(120))"
        renk2_expr = f"CAST(ISNULL({self._renk2_expr(cur)}, '') AS NVARCHAR(120))"
        m2_expr = self.TOTAL_M2_EXPR
        adet_expr = self.TOTAL_ADET_EXPR
        if waiting:
            wait_key = self.stage_waiting_map.get(stage_name)
            stage_exprs = self._waiting_stage_exprs(cur)
            done_exprs = self._waiting_stage_done_exprs(cur)

            # SMART DASHBOARD REFERANSI:
            # Bekleyen kartında sayılan kayıt hangi koşulla bulunuyorsa,
            # tıklayınca açılan içerik de aynı fast/done_expr mantığıyla gelsin.
            # WAIT_SEVK için tarih filtresi sipariş tarihi değil paket tarihidir.
            field_cond = self._waiting_where_fast(
                wait_key,
                siparis_tarih_expr=siparis_tarih_expr,
                onay_var_expr=onay_var_expr,
                exprs=stage_exprs,
                done_exprs=done_exprs,
            )
            range_date_expr = self._waiting_range_date_expr_fast(wait_key, stage_exprs, siparis_tarih_expr)
            if waiting_scope == "total":
                # Smart Dashboard'daki m2_total tıklaması gibi: tarih aralığına boğmadan tüm bekleyenleri göster.
                where_clause = field_cond
                islem_tarih_expr = f"COALESCE({range_date_expr}, {siparis_tarih_expr}, {teslim_tarih_expr})"
                scope_label = "Genel Toplam"
            else:
                # Smart Dashboard'daki range_cond ile aynı fikir: sadece seçili tarih aralığı.
                where_clause = (
                    f"({field_cond}) AND {range_date_expr} >= CAST('{start_str}' AS DATETIME2)"
                    f" AND {range_date_expr} <= CAST('{end_inclusive}' AS DATETIME2)"
                )
                islem_tarih_expr = range_date_expr
                scope_label = "Seçili Aralık"
            order_expr = f"COALESCE({teslim_tarih_expr}, {range_date_expr}, {siparis_tarih_expr})"
            title = f"{self.waiting_defs.get(wait_key, {}).get('l', 'Bekleyenler')} | {scope_label}"
            sort_dir = "ASC"
        else:
            if stage_name == "ONAY":
                islem_tarih_expr = self._onay_effective_date_expr(cur)
                # ONAY_DT kolonu boş olsa bile ONAYTARIHI dolu olabilir;
                # bu nedenle effective_date_expr (COALESCE) üzerinden filtrele.
                where_clause = f"""
                    {islem_tarih_expr} >= '{start_str}'
                    AND {islem_tarih_expr} < '{end_exclusive}'
                    AND {onay_var_expr}
                    AND (IPTAL IS NULL OR IPTAL = '' OR LTRIM(RTRIM(IPTAL)) = '')
                """
            else:
                islem_tarih_expr = self._stage_date_expr(stage)
                where_clause = f"""
                    {islem_tarih_expr} >= '{start_str}'
                    AND {islem_tarih_expr} < '{end_exclusive}'
                    AND (IPTAL IS NULL OR IPTAL = '')
                    AND {stage['f']} IS NOT NULL AND {stage['f']} <> ''
                """
            order_expr = islem_tarih_expr
            title = stage["full"]
            sort_dir = "DESC"
        sql = f"""
            SELECT TOP ({self.ORDER_DETAIL_LIMIT})
                {order_no_expr} AS SIPARIS_NO,
                {musteri_expr} AS MUSTERI,
                {model_expr} AS MODEL,
                {renk_expr} AS RENK,
                {renk2_expr} AS RENK2,
                ISNULL({m2_expr}, 0) AS M2,
                ISNULL({adet_expr}, 0) AS ADET,
                {islem_tarih_expr} AS ISLEM_TARIHI,
                {teslim_tarih_expr} AS TESLIM_TARIHI,
                COUNT(*) OVER() AS TOTAL_MATCH
            FROM SIPARISLER WITH (NOLOCK)
            WHERE {where_clause}
            ORDER BY {order_expr} {sort_dir}, {order_no_expr} ASC
        """
        cur.execute(sql)
        rows = cur.fetchall()
        total_match = int(rows[0][9]) if rows else 0
        values = []
        for row in rows:
            islem_tarih = fmt_date(row[7]) if row[7] else ""
            teslim_tarih = fmt_date(row[8]) if row[8] else ""
            values.append((
                str(row[0] or ""),
                str(row[1] or ""),
                str(row[2] or ""),
                str(row[3] or ""),
                str(row[4] or ""),
                format_number(row[5]),
                format_adet(row[6]),
                islem_tarih,
                teslim_tarih,
            ))
        shown = len(values)
        status = f"{title}: {shown} kayıt"
        if total_match > shown:
            status += f" / toplam {format_adet(total_match)} kayıt (ilk {shown} gösteriliyor)"
        summary = f"Filtre: {st.strftime('%d.%m.%Y')} - {en.strftime('%d.%m.%Y')}"
        return values, {"status": status, "summary": summary, "total_match": total_match}
    def _popup_filter_key(self, row):
        try:
            return " | ".join(str(v or "") for v in row).lower()
        except Exception:
            return ""
    def _render_popup_rows(self, win, rows, query=""):
        try:
            tree = getattr(win, "_tree", None)
            if tree is None or not win.winfo_exists():
                return
        except Exception:
            return
        try:
            tree.delete(*tree.get_children())
        except Exception:
            return
        for row in rows:
            tree.insert("", "end", values=row)
        all_rows = list(getattr(win, "_all_rows", []) or [])
        total_loaded = len(all_rows)
        total_match = int(getattr(win, "_total_match", total_loaded) or total_loaded)
        title = str(getattr(win, "_popup_title", "Sipariş Listesi") or "Sipariş Listesi")
        base_summary = str(getattr(win, "_base_summary", "") or "")
        status_var = getattr(win, "_status_var", None)
        summary_var = getattr(win, "_summary_var", None)
        status_text = f"{title}: {len(rows)} kayıt"
        if query:
            status_text += f" | filtre: {query}"
        if total_loaded and len(rows) != total_loaded:
            status_text += f" | yüklenen: {format_adet(total_loaded)}"
        if total_match > total_loaded:
            status_text += f" | toplam eşleşen: {format_adet(total_match)} (ilk {format_adet(total_loaded)} yüklendi)"
        summary_text = base_summary
        if query:
            extra = f"Filtre sonucu: {format_adet(len(rows))} kayıt"
            summary_text = f"{base_summary} | {extra}" if base_summary else extra
        try:
            if status_var is not None:
                status_var.set(status_text)
            if summary_var is not None:
                summary_var.set(summary_text)
        except Exception:
            pass
    def _apply_popup_filter(self, win, query=""):
        try:
            all_rows = list(getattr(win, "_all_rows", []) or [])
        except Exception:
            all_rows = []
        query = str(query or "").strip().lower()
        if not query:
            filtered = all_rows
        else:
            filtered = [row for row in all_rows if query in self._popup_filter_key(row)]
        try:
            win._filtered_rows = filtered
        except Exception:
            pass
        self._render_popup_rows(win, filtered, query=query)
    def _export_popup_rows(self, win):
        rows = list(getattr(win, "_filtered_rows", []) or getattr(win, "_all_rows", []) or [])
        if not rows:
            messagebox.showwarning("Excel", "Aktarılacak kayıt bulunamadı.", parent=win)
            return
        popup_title = str(getattr(win, "_popup_title", "Sipariş Listesi") or "Sipariş Listesi")
        safe_name = "".join(ch if ch.isalnum() or ch in (' ', '-', '_') else '_' for ch in popup_title).strip() or 'siparis_listesi'
        default_name = safe_name.replace(' ', '_').lower() + '.xlsx'
        path = filedialog.asksaveasfilename(
            parent=win,
            title="Excel'e Aktar",
            defaultextension=".xlsx",
            initialfile=default_name,
            filetypes=[("Excel Dosyası", "*.xlsx"), ("CSV Dosyası", "*.csv"), ("Tüm Dosyalar", "*.*")],
        )
        if not path:
            return
        headings = [
            "Sipariş No",
            "Müşteri",
            "Model",
            "Renk",
            "Renk2",
            "M²",
            "Kapak",
            "İşlem Tarihi",
            "Teslim",
        ]
        lower = path.lower()
        try:
            if lower.endswith('.csv'):
                import csv
                with open(path, 'w', newline='', encoding='utf-8-sig') as f:
                    writer = csv.writer(f, delimiter=';')
                    writer.writerow(headings)
                    writer.writerows(rows)
            else:
                try:
                    from openpyxl import Workbook
                    from openpyxl.styles import Font, PatternFill, Border, Side, Alignment
                    from openpyxl.utils import get_column_letter
                except Exception:
                    import csv
                    csv_path = path.rsplit('.', 1)[0] + '.csv'
                    with open(csv_path, 'w', newline='', encoding='utf-8-sig') as f:
                        writer = csv.writer(f, delimiter=';')
                        writer.writerow(headings)
                        writer.writerows(rows)
                    messagebox.showinfo('Excel', 'openpyxl bulunamadı. CSV olarak kaydedildi\n' + csv_path, parent=win)
                    return
                wb = Workbook()
                ws = wb.active
                ws.title = 'Siparisler'
                ws.append(headings)
                for row in rows:
                    ws.append(list(row))
                header_fill = PatternFill('solid', fgColor='1F4E78')
                header_font = Font(color='FFFFFF', bold=True)
                thin = Side(style='thin', color='2F3B52')
                for cell in ws[1]:
                    cell.fill = header_fill
                    cell.font = header_font
                    cell.border = Border(bottom=thin)
                    cell.alignment = Alignment(horizontal='center', vertical='center')
                widths = [16, 28, 22, 16, 16, 12, 12, 20, 20]
                for idx, width in enumerate(widths, start=1):
                    ws.column_dimensions[get_column_letter(idx)].width = width
                ws.freeze_panes = 'A2'
                ws.auto_filter.ref = ws.dimensions
                for row in ws.iter_rows(min_row=2, min_col=6, max_col=7):
                    for cell in row:
                        cell.alignment = Alignment(horizontal='right')
                for row in ws.iter_rows(min_row=2, min_col=8, max_col=9):
                    for cell in row:
                        cell.alignment = Alignment(horizontal='center')
                wb.save(path)
            messagebox.showinfo('Excel', 'Aktarım tamamlandı\n' + path, parent=win)
        except Exception as e:
            logger.exception('Popup export hatası: %s', e)
            messagebox.showerror('Excel', f'Aktarım hatası: {e}', parent=win)
    def _bind_date_var_traces(self):
        for var in (self.start_var, self.end_var):
            try:
                trace_id = var.trace_add("write", self._on_date_var_write)
                self._date_trace_ids.append((var, trace_id))
            except Exception:
                pass
    def _on_date_var_write(self, *_):
        if self._suspend_date_traces:
            return
        self._on_date_change()
    def _on_mousewheel(self, event):
        try:
            self.canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
        except Exception:
            pass
    def _on_date_change(self, delay=180):
        if self._is_closing:
            return
        if self._date_change_after_id:
            try:
                self.after_cancel(self._date_change_after_id)
            except Exception:
                pass
            self._date_change_after_id = None
        self._date_change_after_id = self._safe_after(lambda: self._schedule_refresh(0), delay=delay)
    def _schedule_refresh(self, delay=0):
        if self._is_closing:
            return
        if self._refresh_after_id:
            try:
                self.after_cancel(self._refresh_after_id)
            except Exception:
                pass
            self._refresh_after_id = None
        def runner():
            self._refresh_after_id = None
            self._refresh()
        self._refresh_after_id = self._safe_after(runner, delay=delay)
    def _parse_widget_date(self, value: str):
        value = str(value or "").strip()
        if not value:
            return None
        for fmt in ("%d.%m.%Y", "%d/%m/%Y", "%Y-%m-%d"):
            try:
                return datetime.strptime(value, fmt).date()
            except Exception:
                continue
        return None
    def _get_current_date_range(self):
        st = self._parse_widget_date(self.start_var.get())
        en = self._parse_widget_date(self.end_var.get())
        if not st or not en:
            return None, None
        if st > en:
            st, en = en, st
        return st, en
    def _set_date_vars(self, st, en, refresh=True, delay=0):
        self._suspend_date_traces = True
        try:
            self.start_var.set(st.strftime("%d.%m.%Y"))
            self.end_var.set(en.strftime("%d.%m.%Y"))
        finally:
            self._suspend_date_traces = False
        if refresh:
            self._on_date_change(delay=delay)
    def _set_today(self, refresh=True):
        today = datetime.now().date()
        self._set_date_vars(today, today, refresh=refresh, delay=0)
    def _set_this_week(self):
        t = datetime.now().date()
        s = t - timedelta(days=t.weekday())
        e = s + timedelta(days=6)
        self._set_date_vars(s, e, refresh=True, delay=0)
    def _set_this_month(self, refresh=True):
        t = datetime.now().date()
        s = t.replace(day=1)
        if t.month == 12:
            e = t.replace(year=t.year + 1, month=1, day=1) - timedelta(days=1)
        else:
            e = t.replace(month=t.month + 1, day=1) - timedelta(days=1)
        self._set_date_vars(s, e, refresh=refresh, delay=0)
    def _siparisler_columns(self, cur) -> set[str]:
        # Önce sınıf düzeyinde önbelleğe bak (tüm örnekler + oturum boyunca paylaşılır)
        if UnifiedDashboard._CLASS_SCHEMA_CACHE is not None:
            self._columns_cache = UnifiedDashboard._CLASS_SCHEMA_CACHE
            return self._columns_cache
        if self._columns_cache is not None:
            return self._columns_cache
        cur.execute("""
            SELECT COLUMN_NAME
            FROM INFORMATION_SCHEMA.COLUMNS
            WHERE TABLE_NAME = 'SIPARISLER'
        """)
        cols = {str(row[0]).strip() for row in cur.fetchall() if row and row[0]}
        self._columns_cache = cols
        UnifiedDashboard._CLASS_SCHEMA_CACHE = cols
        return self._columns_cache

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

    def _best_date_expr(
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

    def _siparis_tarih_expr(self, cur, alias="") -> str:
        return self._best_date_expr(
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

    def _onay_date_expr(self, cur, alias="") -> str:
        cols = self._siparisler_columns(cur)
        dash_onay = _find_column_case(cols, "DASH_ONAY_DT")
        if dash_onay:
            return _nullify_fake_date_expr(_quote_col(dash_onay, alias))
        expr = self._best_date_expr(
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

    def _onay_value_expr(self, cur, alias="") -> str:
        cols = self._siparisler_columns(cur)
        return (
            "UPPER(LTRIM(RTRIM(CAST(ISNULL("
            + _build_text_expr_from_columns(cols, ("ONAY", "ONAY_DURUMU"), alias=alias)
            + ", '') AS NVARCHAR(50)))))"
        )
    def _onay_status_expr(self, cur, alias="") -> str:
        expr = self._onay_value_expr(cur, alias)
        return f"({expr} IN ('ONAYLANDI', 'TAMAM', 'ONAY', '1', 'EVET') OR {expr} LIKE 'TAMAM%')"
    def _onay_var_expr(self, cur, alias="") -> str:
        return f"({self._onay_status_expr(cur, alias)} OR {self._onay_date_expr(cur, alias)} IS NOT NULL)"
    def _onay_effective_date_expr(self, cur, alias="") -> str:
        return (
            "COALESCE("
            f"{self._onay_date_expr(cur, alias)}, "
            f"CASE WHEN {self._onay_status_expr(cur, alias)} THEN {self._siparis_tarih_expr(cur, alias)} END"
            ")"
        )
    def _stage_date_expr(self, stage):
        cols = getattr(self, "_columns_cache", None) or set()

        if stage["n"] == "ONAY":
            return _nullify_fake_date_expr(
                _fast_datetime_expr_from_columns(
                    cols,
                    ("ONAY_DT", "ONAYTARIHI_Tarih", "ONAYTARIHI_TARIH", "ONAYTARIHI", "ONAY_TARIH"),
                )
            )

        dash_col = f"DASH_{stage['n']}_DT"
        expr = _fast_datetime_expr_from_columns(
            cols,
            (dash_col, stage.get("d", ""), stage.get("f", "")),
        )
        return _nullify_fake_date_expr(expr)

    def _stage_date_expr_dyn(self, cur, stage, alias: str = "") -> str:
        stage_name = stage["n"] if isinstance(stage, dict) else str(stage)
        if stage_name == "ONAY":
            return self._onay_effective_date_expr(cur, alias)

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
        return _nullify_fake_date_expr(self._best_date_expr(cur, candidates[0], candidates[1], alias=alias))

    def _teslime_hazir_cutoff_sql(self) -> str:
        try:
            gun = max(1, int(os.getenv("MODEKS_TESLIME_HAZIR_GUN", "90")))
        except Exception:
            gun = 90
        return (datetime.today() - timedelta(days=gun)).strftime("%Y-%m-%d")

    def _waiting_range_date_expr(self, key, siparis_tarih_expr=None):
        if key == "WAIT_SEVK":
            return self._stage_date_expr(next(s for s in self.stages if s["n"] == "PAKET"))
        return siparis_tarih_expr or "SIPARISTARIHI_Tarih"

    def _waiting_where(self, key, siparis_tarih_expr=None, onay_var_expr=None):
        siparis_tarih_expr = siparis_tarih_expr or "SIPARISTARIHI_Tarih"
        onay_var_expr = onay_var_expr or "(1=0)"
        kesim_expr = self._stage_date_expr(next(s for s in self.stages if s["n"] == "KESIM"))
        etiket_expr = self._stage_date_expr(next(s for s in self.stages if s["n"] == "ETIKET"))
        membran_expr = self._stage_date_expr(next(s for s in self.stages if s["n"] == "MEMBRAN"))
        paket_expr = self._stage_date_expr(next(s for s in self.stages if s["n"] == "PAKET"))
        sevk_expr = self._stage_date_expr(next(s for s in self.stages if s["n"] == "SEVK"))
        tutkal_expr = _nullify_fake_date_expr(
            "COALESCE(TUTKAL_Tarih, "
            "TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL(TUTKAL, '') AS NVARCHAR(50)))), ''), 104), "
            "TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL(TUTKAL, '') AS NVARCHAR(50)))), ''), 120))"
        )
        baski_skip = "UPPER(ISNULL(LTRIM(RTRIM(BASKI)), '')) = 'BASILMICAK'"
        common = (
            f"(IPTAL IS NULL OR IPTAL = '')"
        )
        if key != "WAIT_SEVK":
            common += f" AND {siparis_tarih_expr} >= '{self.WAITING_DATA_START_DATE}'"
        if key == "WAIT_ONAY":
            stage = f"NOT {onay_var_expr}"
        elif key == "WAIT_KESIM":
            stage = f"{onay_var_expr} AND {kesim_expr} IS NULL AND {sevk_expr} IS NULL"
        elif key == "WAIT_ETIKET":
            stage = f"{kesim_expr} IS NOT NULL AND {etiket_expr} IS NULL AND {sevk_expr} IS NULL"
        elif key == "WAIT_MEMBRAN":
            stage = (
                f"{kesim_expr} IS NOT NULL "
                f"AND {etiket_expr} IS NOT NULL "
                f"AND {tutkal_expr} IS NOT NULL "
                f"AND {membran_expr} IS NULL "
                f"AND {sevk_expr} IS NULL "
                f"AND NOT ({baski_skip})"
            )
        elif key == "WAIT_PAKET":
            stage = (
                f"{etiket_expr} IS NOT NULL "
                f"AND ({membran_expr} IS NOT NULL OR {baski_skip}) "
                f"AND {paket_expr} IS NULL "
                f"AND {sevk_expr} IS NULL"
            )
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
        siparis_tarih_expr = siparis_tarih_expr or "SIPARISTARIHI_Tarih"
        onay_var_expr = onay_var_expr or "(1=0)"
        parts = [
            self._waiting_where(key, siparis_tarih_expr=siparis_tarih_expr, onay_var_expr=onay_var_expr)
            for key in self.waiting_defs
        ]
        return "(" + " OR ".join(f"({p})" for p in parts) + ")"

    def _field_done_expr(self, field: str) -> str:
        """Metin alan dolu mu? — smart dashboard referansı: tarih veya durum kodu fark etmez."""
        if not field:
            return "1=0"
        return f"({field} IS NOT NULL AND LTRIM(RTRIM(CAST(ISNULL({field}, '') AS NVARCHAR(100)))) <> '')"

    def _field_not_done_expr(self, field: str) -> str:
        """Metin alan boş mu? — smart dashboard referansı."""
        if not field:
            return "1=1"
        return f"({field} IS NULL OR LTRIM(RTRIM(CAST(ISNULL({field}, '') AS NVARCHAR(100)))) = '')"

    def _waiting_stage_done_exprs(self, cur) -> dict[str, str]:
        """Smart dashboard referansı: aşama tamam mı kontrolü metin alanın dolu olmasına bakar.
        Böylece KESILDI / YAPILDI gibi tarih olmayan durum metinleri de doğru sayılır.
        """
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

    def _waiting_stage_exprs(self, cur) -> dict[str, str]:
        return {
            "KESIM": self._stage_date_expr_dyn(cur, "KESIM"),
            "ETIKET": self._stage_date_expr_dyn(cur, "ETIKET"),
            "TUTKAL": _nullify_fake_date_expr(
                self._best_date_expr(
                    cur,
                    ("TUTKAL_Tarih", "TUTKAL_TARIH", "TUTKAL1_Tarih", "TUTKAL2_Tarih"),
                    ("TUTKAL", "TUTKAL1", "TUTKAL2"),
                )
            ),
            "MEMBRAN": self._stage_date_expr_dyn(cur, "MEMBRAN"),
            "PAKET": self._stage_date_expr_dyn(cur, "PAKET"),
            "SEVK": self._stage_date_expr_dyn(cur, "SEVK"),
        }

    def _waiting_range_date_expr_fast(self, key, exprs: dict[str, str], siparis_tarih_expr: str) -> str:
        if key == "WAIT_SEVK":
            return exprs["PAKET"]
        return siparis_tarih_expr

    def _waiting_where_fast(self, key, siparis_tarih_expr: str, onay_var_expr: str, exprs: dict[str, str], done_exprs: "dict[str, str] | None" = None) -> str:
        # Smart dashboard referansı: bekleyen koşulları burada birebir aynı mantıkla hesaplanır.
        paket_expr = exprs["PAKET"]
        sevk_expr  = exprs["SEVK"]
        baski_skip = "UPPER(ISNULL(LTRIM(RTRIM(BASKI)), '')) = 'BASILMICAK'"

        # Metin alan kontrolleri: tarih veya durum kodu fark etmez.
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
        if self.WAITING_DATA_START_DATE and key != "WAIT_SEVK":
            common += f" AND {siparis_tarih_expr} >= '{self.WAITING_DATA_START_DATE}'"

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

    def _shared_query_key(self, group: str, st, en):
        return (
            "dashboard_shared_v27_dash_fast_waiting",
            group,
            st.strftime("%Y-%m-%d"),
            en.strftime("%Y-%m-%d"),
        )

    def _hourly_speed(self, m2, active_days):
        try:
            days = max(int(active_days or 1), 1)
            return float(m2 or 0.0) / max(days * self.WORKING_HOURS_PER_DAY, 1)
        except Exception:
            return 0.0
    def _safe_float(self, value):
        try:
            return float(value or 0)
        except Exception:
            return 0.0
    def _safe_int(self, value):
        try:
            return int(float(value or 0))
        except Exception:
            return 0
    def _range_day_count(self, st, en):
        try:
            return abs((en - st).days) + 1
        except Exception:
            return 0
    def _get_effective_refresh_interval(self, st, en):
        days = self._range_day_count(st, en)
        if days > self.VERY_LARGE_RANGE_DAYS:
            return self.SLOW_REFRESH_INTERVAL
        if days > self.LARGE_RANGE_DAYS:
            return self.MEDIUM_REFRESH_INTERVAL
        return self.REFRESH_INTERVAL
    def _get_cache_ttl(self, st, en):
        days = self._range_day_count(st, en)
        if days > self.VERY_LARGE_RANGE_DAYS:
            return max(self.CACHE_TTL_SECONDS, 300)
        if days > self.LARGE_RANGE_DAYS:
            return max(self.CACHE_TTL_SECONDS, 120)
        return self.CACHE_TTL_SECONDS
    def _snapshot_cache_key(self, st, en, light_mode=False):
        return (st.isoformat(), en.isoformat(), bool(light_mode))
    def _get_cached_snapshot(self, st, en, light_mode=False):
        keys = [self._snapshot_cache_key(st, en, light_mode=light_mode)]
        if light_mode:
            keys.append(self._snapshot_cache_key(st, en, light_mode=False))
        for key in keys:
            item = self._snapshot_cache.get(key)
            if not item:
                continue
            created_at, snapshot = item
            age = (datetime.now() - created_at).total_seconds()
            if age > self._get_cache_ttl(st, en):
                self._snapshot_cache.pop(key, None)
                continue
            return dict(snapshot)
        return None
    def _store_snapshot_cache(self, st, en, snapshot, light_mode=False):
        key = self._snapshot_cache_key(st, en, light_mode=light_mode)
        self._snapshot_cache[key] = (datetime.now(), dict(snapshot))
        if len(self._snapshot_cache) > 24:
            oldest_key = min(self._snapshot_cache, key=lambda k: self._snapshot_cache[k][0])
            self._snapshot_cache.pop(oldest_key, None)
    def _query_waiting_stats_batch(self, cur, siparis_tarih_expr, onay_var_expr, start_str, end_inclusive):
        """
        Tüm bekleyen aşamaları tek tablo taramasıyla hesapla.
        Önceki sürüm UNION ALL ile SIPARISLER tablosunu 6 kez tarıyordu;
        bu sürüm tek SELECT içinde CASE toplamları üretir.
        """
        keys = list(self.waiting_defs.keys())
        select_parts = []
        stage_exprs = self._waiting_stage_exprs(cur)
        done_exprs = self._waiting_stage_done_exprs(cur)

        for key in keys:
            field_cond = self._waiting_where_fast(key, siparis_tarih_expr, onay_var_expr, stage_exprs, done_exprs)
            range_date_expr = self._waiting_range_date_expr_fast(key, stage_exprs, siparis_tarih_expr)
            range_cond = (
                f"({field_cond}) AND {range_date_expr} >= CAST('{start_str}' AS DATETIME2)"
                f" AND {range_date_expr} <= CAST('{end_inclusive}' AS DATETIME2)"
            )
            select_parts.extend([
                f"ISNULL(SUM(CASE WHEN {field_cond} THEN 1 ELSE 0 END), 0) AS [{key}_TOTAL_COUNT]",
                f"ISNULL(SUM(CASE WHEN {field_cond} THEN {self.TOTAL_M2_EXPR} ELSE 0 END), 0) AS [{key}_TOTAL_M2]",
                f"ISNULL(SUM(CASE WHEN {field_cond} THEN {self.TOTAL_ADET_EXPR} ELSE 0 END), 0) AS [{key}_TOTAL_ADET]",
                f"ISNULL(SUM(CASE WHEN {range_cond} THEN 1 ELSE 0 END), 0) AS [{key}_RANGE_COUNT]",
                f"ISNULL(SUM(CASE WHEN {range_cond} THEN {self.TOTAL_M2_EXPR} ELSE 0 END), 0) AS [{key}_RANGE_M2]",
                f"ISNULL(SUM(CASE WHEN {range_cond} THEN {self.TOTAL_ADET_EXPR} ELSE 0 END), 0) AS [{key}_RANGE_ADET]",
            ])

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
        for key in keys:
            result[key] = {
                "total_count": self._safe_int(row[idx] if row else 0),
                "total_m2": self._safe_float(row[idx + 1] if row else 0),
                "total_adet": self._safe_int(row[idx + 2] if row else 0),
                "range_count": self._safe_int(row[idx + 3] if row else 0),
                "range_m2": self._safe_float(row[idx + 4] if row else 0),
                "range_adet": self._safe_int(row[idx + 5] if row else 0),
            }
            idx += 6
        return result

    def _query_stage_stats_batch(self, cur, start_str, end_exclusive, where_onay):
        cols = self._siparisler_columns(cur)
        # ONAY için her zaman effective_date_expr kullan: ONAY_DT kolonu var
        # ama boş olabilir; gerçek tarih ONAYTARIHI'nda saklı olabilir.
        onay_effective_date_expr = self._onay_effective_date_expr(cur)
        onay_dt_expr = onay_effective_date_expr
        fast_date_map = {
            "ONAY": onay_dt_expr,
            "KESIM": self._stage_date_expr_dyn(cur, "KESIM"),
            "ETIKET": self._stage_date_expr_dyn(cur, "ETIKET"),
            "MEMBRAN": self._stage_date_expr_dyn(cur, "MEMBRAN"),
            "PAKET": self._stage_date_expr_dyn(cur, "PAKET"),
            "SEVK": self._stage_date_expr_dyn(cur, "SEVK"),
        }
        non_cancelled = "(IPTAL IS NULL OR IPTAL = '' OR LTRIM(RTRIM(IPTAL)) = '')"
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
                  AND {dt_expr} < CAST(? AS DATETIME2)
                """
            )
        sql = f"""
        SELECT
            STAGE_KEY,
            ISNULL(SUM(M2_VAL), 0) AS M2_TOTAL,
            COUNT(*) AS ROW_COUNT,
            ISNULL(SUM(ADET_VAL), 0) AS ADET_TOTAL,
            COUNT(DISTINCT CAST(STAGE_DT AS DATE)) AS ACTIVE_DAYS
        FROM (
            {" UNION ALL ".join(union_parts)}
        ) AS stage_rows
        GROUP BY STAGE_KEY
        """
        cur.execute(sql, (start_str, end_exclusive) * 6)
        rows = cur.fetchall()
        keys = ["ONAY", "KESIM", "ETIKET", "MEMBRAN", "PAKET", "SEVK"]
        result = {key: {"count": 0, "m2": 0.0, "adet": 0, "active_days": 0, "speed": 0.0} for key in keys}
        for row in rows:
            key = str(row[0] or "")
            m2 = self._safe_float(row[1])
            count = self._safe_int(row[2])
            adet = self._safe_int(row[3])
            active_days = max(self._safe_int(row[4]), 1 if count else 0)
            result[key] = {
                "count": count,
                "m2": m2,
                "adet": adet,
                "active_days": active_days,
                "speed": self._hourly_speed(m2, active_days if active_days > 0 else 0),
            }
        for stage in self.stages:
            result.setdefault(stage["n"], {
                "count": 0,
                "m2": 0.0,
                "adet": 0,
                "active_days": 0,
                "speed": 0.0,
            })
        return result

    def _query_onay_financial_summary(self, cur, where_onay, onay_effective_date_expr, start_str, end_exclusive, onay_var_expr):
        where_fin = f"""
            {where_onay}
        """
        cur.execute(f"""
            SELECT
                COUNT(*) AS SIPARIS_COUNT,
                ISNULL(SUM({self.TOTAL_M2_EXPR}), 0) AS M2_TOTAL,
                ISNULL(SUM(CASE
                    WHEN ISNULL(DDSDAHILTOPLAM, 0) > 0 THEN DDSDAHILTOPLAM
                    ELSE ISNULL(TOPFIYAT, 0)
                END), 0) AS REVENUE_TOTAL,
                ISNULL(SUM({self.TOTAL_ADET_EXPR}), 0) AS KAPAK_TOTAL,
                ISNULL(SUM(ISNULL(KARGOFIYATI, 0)), 0) AS KARGO_TOPLAM,
                ISNULL(SUM(ISNULL(ACILFIYATI, 0)), 0) AS ACIL_TOPLAM,
                ISNULL(SUM(ISNULL(M2KAPAKFARKI, 0)), 0) AS KAPAK_FARKI_TOPLAM
            FROM SIPARISLER WITH (NOLOCK)
            WHERE {where_fin}
        """)
        row = cur.fetchone()
        if not row:
            return (0, 0, 0, 0, 0, 0, 0)
        # pyodbc.Row → tuple: JSON cache serialize/deserialize sonrası
        # slice [:4] ve indeks erişimi doğru çalışsın diye dönüştür.
        return tuple(row)

    def _build_snapshot(self, cur, st, en, light_mode=False):
        start_str = st.strftime("%Y-%m-%d 00:00:00")
        end_exclusive = (en + timedelta(days=1)).strftime("%Y-%m-%d 00:00:00")
        end_inclusive = en.strftime("%Y-%m-%d 23:59:59")
        day_count = self._range_day_count(st, en)
        # SQL ifadelerini önbellekten al — şema değişmedikçe yeniden hesaplama
        if self._expr_cache is None:
            self._expr_cache = {
                "siparis_tarih": self._siparis_tarih_expr(cur),
                "onay_var": self._onay_var_expr(cur),
                "onay_status": self._onay_status_expr(cur),
                "onay_effective_date": self._onay_effective_date_expr(cur),
            }
        siparis_tarih_expr = self._expr_cache["siparis_tarih"]
        onay_var_expr = self._expr_cache["onay_var"]
        onay_status_expr = self._expr_cache["onay_status"]
        onay_effective_date_expr = self._expr_cache["onay_effective_date"]
        # 1) Gelir + onay özeti
        where_onay = f"""
            {onay_effective_date_expr} >= '{start_str}'
            AND {onay_effective_date_expr} < '{end_exclusive}'
            AND {onay_var_expr}
            AND (IPTAL IS NULL OR IPTAL = '' OR LTRIM(RTRIM(IPTAL)) = '')
        """
        shared_onay_key = self._shared_query_key("onay_financial_summary", st, en)
        shared_stage_key = self._shared_query_key("stage_stats", st, en)
        shared_waiting_key = self._shared_query_key("waiting_stats", st, en)

        # Aşama ve bekleme sorgularını ana sorguyla paralel olarak başlat
        _prefetch_threads = []
        if get_dashboard_cache(shared_stage_key, self.SHARED_STAGE_CACHE_TTL) is None:
            _t = Thread(
                target=self._prefetch_to_shared_cache,
                kwargs={
                    "cache_key": shared_stage_key,
                    "query_fn": self._query_stage_stats_batch,
                    "args": (start_str, end_exclusive, where_onay),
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
                    "query_fn": self._query_waiting_stats_batch,
                    "kwargs": {
                        "siparis_tarih_expr": siparis_tarih_expr,
                        "onay_var_expr": onay_var_expr,
                        "start_str": start_str,
                        "end_inclusive": end_inclusive,
                    },
                    "ttl": self.SHARED_WAITING_CACHE_TTL,
                },
                daemon=True,
            )
            _t.start()
            _prefetch_threads.append(_t)

        def _produce_onay_summary():
            return self._time_call(
                "onay_financial_summary",
                self._query_onay_financial_summary,
                cur,
                where_onay,
                onay_effective_date_expr,
                start_str,
                end_exclusive,
                onay_var_expr,
            )
        onay_summary_row, _onay_src = get_or_compute_dashboard_cache(
            shared_onay_key,
            _produce_onay_summary,
            ttl_seconds=self.SHARED_ONAY_CACHE_TTL,
        )

        # Paralel prefetch thread'lerinin bitmesini bekle
        for _t in _prefetch_threads:
            _t.join(timeout=self.PREFETCH_JOIN_TIMEOUT_SECONDS)

        if _onay_src != "computed":
            self._perf_log("cache", "onay_financial_summary_shared", 0.0, "ok", _onay_src)
        onay_row = onay_summary_row[:4]
        extra_row = onay_summary_row[4:]
        # 2) Üretim aşamaları — veriler paralel thread tarafından önbelleğe alındı
        def _produce_stage_stats():
            return self._time_call("stage_stats_batch", self._query_stage_stats_batch, cur, start_str, end_exclusive, where_onay)
        stage_stats, _stage_src = get_or_compute_dashboard_cache(
            shared_stage_key,
            _produce_stage_stats,
            ttl_seconds=self.SHARED_STAGE_CACHE_TTL,
        )
        if _stage_src != "computed":
            self._perf_log("cache", "stage_stats_batch_shared", 0.0, "ok", _stage_src)
        for stage in self.stages:
            if stage_stats[stage["n"]]["active_days"] <= 0:
                stage_stats[stage["n"]]["active_days"] = max(stage_stats[stage["n"]]["active_days"], 1)
                stage_stats[stage["n"]]["speed"] = self._hourly_speed(stage_stats[stage["n"]]["m2"], stage_stats[stage["n"]]["active_days"])
        # 3) Bekleyen işler + analiz
        waiting_stats = {}
        if light_mode:
            for key in self.waiting_defs:
                waiting_stats[key] = {
                    "range_count": 0,
                    "range_m2": 0.0,
                    "total_count": 0,
                    "total_m2": 0.0,
                }
            backlog_total = 0.0
            bottleneck = ("Detay yükleniyor", 0, 0)
            fastest = max(
                [(next(s["l"] for s in self.stages if s["n"] == key), val["speed"], val["m2"]) for key, val in stage_stats.items()],
                key=lambda x: x[1],
                default=("Yok", 0, 0),
            )
            risk_count = 0
            flow_ratio = 0.0
            eta_days = 0.0
            score = 97
            score_caption = "Hızlı açılış modu"
            score_color = "#22c55e"
            recommendations = [
                f"{day_count} günlük geniş aralık seçildi; detay bölümler arka planda yükleniyor.",
                "İlk açılış hızlansın diye bekleyen işler ve akıllı analiz ikinci aşamada hesaplanıyor.",
                "En hızlı sonuç için varsayılan olarak Bu Ay veya Bu Hafta kullanman önerilir.",
            ]
        else:
            shared_waiting_key = self._shared_query_key("waiting_stats", st, en)
            waiting_stats = get_dashboard_cache(shared_waiting_key, self.SHARED_WAITING_CACHE_TTL)
            if waiting_stats is None:
                waiting_stats = self._time_call(
                    "waiting_stats_batch",
                    self._query_waiting_stats_batch,
                    cur,
                    siparis_tarih_expr=siparis_tarih_expr,
                    onay_var_expr=onay_var_expr,
                    start_str=start_str,
                    end_inclusive=end_inclusive,
                )
                set_dashboard_cache(shared_waiting_key, waiting_stats)
            else:
                self._perf_log("cache", "waiting_stats_batch_shared", 0.0, "ok", "shared")
            backlog_total = sum(v["total_m2"] for v in waiting_stats.values())
            waiting_rank = [
                (self.waiting_defs[k]["l"], v["total_m2"], v["total_count"])
                for k, v in waiting_stats.items()
            ]
            waiting_rank.sort(key=lambda x: x[1], reverse=True)
            bottleneck = waiting_rank[0] if waiting_rank else ("Yok", 0, 0)
            fastest_rank = [
                (next(s["l"] for s in self.stages if s["n"] == key), val["speed"], val["m2"])
                for key, val in stage_stats.items()
            ]
            fastest_rank.sort(key=lambda x: x[1], reverse=True)
            fastest = fastest_rank[0] if fastest_rank else ("Yok", 0, 0)
            risk_count = waiting_stats.get("WAIT_SEVK", {}).get("total_count", 0) + waiting_stats.get("WAIT_PAKET", {}).get("total_count", 0)
            done_today = sum(v["m2"] for v in stage_stats.values())
            flow_ratio = 0.0
            if backlog_total > 0:
                flow_ratio = done_today / backlog_total
            combined_speed = sum(v["speed"] for v in stage_stats.values() if v["speed"] > 0)
            eta_hours = backlog_total / combined_speed if combined_speed > 0 else 0
            eta_days = eta_hours / self.WORKING_HOURS_PER_DAY if eta_hours > 0 else 0
            score = 100
            score -= min(int(backlog_total / 25), 35)
            score -= min(risk_count * 2, 25)
            score -= 15 if bottleneck[1] > 150 else 0
            score = max(min(score, 100), 0)
            if score >= 85:
                score_caption = "Akış çok iyi"
                score_color = "#10b981"
            elif score >= 70:
                score_caption = "Akış iyi"
                score_color = "#22c55e"
            elif score >= 55:
                score_caption = "Dikkat gerekli"
                score_color = "#f59e0b"
            else:
                score_caption = "Müdahale gerekli"
                score_color = "#ef4444"
            recommendations = []
            if bottleneck[1] > 0:
                recommendations.append(f"{bottleneck[0]} tarafında {format_number(bottleneck[1])} m² yığılma var; ilk müdahale buraya yapılmalı.")
            if risk_count > 0:
                recommendations.append(f"Sevk/Paket tarafında {risk_count} teslim riski taşıyan dosya var; teslim öncelik sırası gözden geçirilmeli.")
            if fastest[1] > 0:
                recommendations.append(f"En verimli aşama şu an {fastest[0]} ({format_number(fastest[1], 1)} m²/sa). Benzer iş dağıtımı bu hatta kaydırılabilir.")
            if extra_row and self._safe_float(extra_row[1]) > 0:
                recommendations.append(f"Acil fiyat toplamı {format_currency(extra_row[1])}; acil sipariş etkisi üretim planına ayrıca işlenmeli.")
            if not recommendations:
                recommendations.append("Şu an veri akışı dengeli görünüyor.")
        return {
            "onay_count": f"{format_adet(onay_row[0])} sipariş / {format_adet(onay_row[3])} kapak",
            "onay_m2": format_m2(onay_row[1]),
            "onay_revenue": format_currency(onay_row[2]),
            "extra_kargo": format_currency(extra_row[0]),
            "extra_acil": format_currency(extra_row[1]),
            "extra_kapak": format_currency(extra_row[2]),
            "score": f"{score}/100",
            "score_caption": score_caption,
            "score_color": score_color,
            "risk": f"{risk_count} kritik dosya",
            "backlog": f"{format_number(backlog_total)} m² toplam bekleyen iş",
            "bottleneck": f"{bottleneck[0]} • {format_number(bottleneck[1])} m² • {int(bottleneck[2])} dosya",
            "flow": f"%{format_number(flow_ratio * 100, 1)} akış oranı",
            "fastest": f"{fastest[0]} • {format_number(fastest[1], 1)} m²/sa",
            "eta": f"{format_number(eta_days, 1)} iş günü tahmini",
            "date_range": f"{st.strftime('%d.%m.%Y')} - {en.strftime('%d.%m.%Y')}",
            "recommendations": recommendations[:4],
            "stage_stats": stage_stats,
            "waiting_stats": waiting_stats,
            "footer_text": f"Son güncelleme: {fmt_date(datetime.now())} | Aralık: {st.strftime('%d.%m.%Y')} - {en.strftime('%d.%m.%Y')} | Canlı: {int(self._get_effective_refresh_interval(st, en)/1000)} sn",
            "is_partial": bool(light_mode),
        }
    def _apply_snapshot(self, token, snapshot):
        if self._is_closing or token != self._refresh_token:
            return
        subtitle = f"{snapshot['score_caption']} • Aralık: {snapshot['date_range']}"
        if snapshot.get("is_partial"):
            subtitle += " • detaylar arka planda"
        self.header_subtitle.config(text=subtitle)
        # Üst özet
        mapping = {
            "onay_revenue": snapshot["onay_revenue"],
            "onay_m2": snapshot["onay_m2"],
            "onay_count": snapshot["onay_count"],
            "extra_kargo": snapshot["extra_kargo"],
            "extra_acil": snapshot["extra_acil"],
            "extra_kapak": snapshot["extra_kapak"],
            "score": snapshot["score"],
            "risk": snapshot["risk"],
            "backlog": snapshot["backlog"],
            "bottleneck": snapshot["bottleneck"],
            "flow": snapshot["flow"],
            "fastest": snapshot["fastest"],
            "eta": snapshot["eta"],
            "date_range": snapshot["date_range"],
        }
        for key, value in mapping.items():
            lbl = self.analysis_labels.get(key)
            if lbl:
                if key == "score":
                    lbl.config(text=value, fg=snapshot["score_color"])
                else:
                    lbl.config(text=value)
        # Stage kartları
        for stage in self.stages:
            stats = snapshot["stage_stats"].get(stage["n"], {})
            card = self.stage_cards.get(stage["n"])
            if not card:
                continue
            m2 = self._safe_float(stats.get("m2", 0))
            speed = self._safe_float(stats.get("speed", 0))
            count = self._safe_int(stats.get("count", 0))
            adet = self._safe_int(stats.get("adet", 0))
            active_days = self._safe_int(stats.get("active_days", 0))
            wait_key = self.stage_waiting_map.get(stage["n"])
            wait_stats = snapshot["waiting_stats"].get(wait_key, {})
            wait_range_m2 = self._safe_float(wait_stats.get("range_m2", 0))
            progress_ratio = 0.0
            if (m2 + wait_range_m2) > 0:
                progress_ratio = m2 / (m2 + wait_range_m2)
            card["m2"].config(text=f"{format_number(m2)} m²")
            card["speed"].config(text=f"{format_number(speed, 1)} m²/sa")
            card["count"].config(text=f"{count} sipariş | {adet} kapak")
            card["days"].config(text=f"{active_days} aktif gün")
            card["progress_text"].config(text=f"%{format_number(progress_ratio * 100, 1)}")
            self._set_progress_value(card["progress_canvas"], progress_ratio, card.get("stage_color"))
        # Waiting kartları
        for key, wd in self.waiting_defs.items():
            stats = snapshot["waiting_stats"].get(key, {})
            card = self.waiting_cards.get(key)
            if not card:
                continue
            total_m2 = self._safe_float(stats.get("total_m2", 0))
            range_m2 = self._safe_float(stats.get("range_m2", 0))
            range_count = self._safe_int(stats.get("range_count", 0))
            total_count = self._safe_int(stats.get("total_count", 0))
            card["total"].config(text=f"{format_number(total_m2)} m²")
            card["range"].config(text=f"Aralık: {format_number(range_m2)} m²")
            card["count"].config(text=f"Aralık: {range_count} dosya | Genel: {total_count} dosya")
        recommendations = list(snapshot.get("recommendations", []))
        while len(recommendations) < len(self.recommendation_labels):
            recommendations.append("Ek öneri için veri bekleniyor.")
        for idx, lbl in enumerate(self.recommendation_labels):
            lbl.config(text=f"• {recommendations[idx]}")
        self.footer.config(text=snapshot["footer_text"])
    def _run_deferred_refresh_worker(self, token, st, en):
        try:
            cached = self._get_cached_snapshot(st, en, light_mode=False)
            if cached is not None:
                cached["footer_text"] += " | Cache(v17)"
                self._safe_after(lambda snap=cached, tok=token: self._apply_snapshot(tok, snap))
                if getattr(self, "_first_fast_paint_pending", False):
                    self._first_fast_paint_pending = False
                return
            with self._sql_connection() as conn:
                cur = conn.cursor()
                try:
                    if hasattr(self.db_manager, "configure_cursor_timeout"):
                        self.db_manager.configure_cursor_timeout(cur)
                    try:
                        cur.execute("SET TRANSACTION ISOLATION LEVEL READ UNCOMMITTED")
                    except Exception:
                        pass
                    snapshot = self._build_snapshot(cur, st, en, light_mode=False)
                    self._store_snapshot_cache(st, en, snapshot, light_mode=False)
                finally:
                    try:
                        cur.close()
                    except Exception:
                        pass
            self._safe_after(lambda snap=snapshot, tok=token: self._apply_snapshot(tok, snap))
        except Exception as e:
            logger.exception("Unified dashboard deferred refresh hatası: %s", e)
    def _prefetch_to_shared_cache(self, cache_key, query_fn, args=(), kwargs=None, ttl=300):
        """Sorguyu ayrı bir bağlantıda çalıştır ve sonucu paylaşılan önbelleğe yaz.
        Arka plan thread'inden çağrılır."""
        if kwargs is None:
            kwargs = {}
        try:
            if get_dashboard_cache(cache_key, ttl) is not None:
                return
            with self._sql_connection() as conn:
                cur = conn.cursor()
                try:
                    cur.execute("SET TRANSACTION ISOLATION LEVEL READ UNCOMMITTED")
                except Exception:
                    pass
                result = query_fn(cur, *args, **kwargs)
                set_dashboard_cache(cache_key, result)
        except Exception as e:
            logger.debug("Prefetch hatası (%s): %s", cache_key, e)

    def _run_refresh_worker(self, token, st, en):
        import time
        _refresh_started = time.perf_counter()
        try:
            range_days = self._range_day_count(st, en)
            # MODEKS PERF FIX: İlk açılış hızlı görünsün; bekleyen/risk detayları deferred worker ile tamamlanır.
            use_light_mode = bool(getattr(self, "_first_fast_paint_pending", False)) or range_days > self.LARGE_RANGE_DAYS
            cached = self._get_cached_snapshot(st, en, light_mode=use_light_mode)
            if cached is not None:
                try:
                    if self._last_load_started_at is not None:
                        self._last_load_ms = int((datetime.now() - self._last_load_started_at).total_seconds() * 1000)
                        cached["footer_text"] += f" | Yükleme: {self._last_load_ms / 1000:.1f} sn | Cache(v17)"
                except Exception:
                    pass
                self._safe_after(lambda snap=cached, tok=token: self._apply_snapshot(tok, snap))
                return
            with self._sql_connection() as conn:
                cur = conn.cursor()
                try:
                    if hasattr(self.db_manager, "configure_cursor_timeout"):
                        self.db_manager.configure_cursor_timeout(cur)
                    try:
                        cur.execute("SET TRANSACTION ISOLATION LEVEL READ UNCOMMITTED")
                    except Exception:
                        pass
                    snapshot = self._build_snapshot(cur, st, en, light_mode=use_light_mode)
                    self._store_snapshot_cache(st, en, snapshot, light_mode=use_light_mode)
                    if getattr(self, "_first_fast_paint_pending", False):
                        self._first_fast_paint_pending = False
                    try:
                        if self._last_load_started_at is not None:
                            self._last_load_ms = int((datetime.now() - self._last_load_started_at).total_seconds() * 1000)
                            snapshot["footer_text"] += f" | Yükleme: {self._last_load_ms / 1000:.1f} sn"
                            if use_light_mode:
                                snapshot["footer_text"] += " | Hızlı açılış"
                    except Exception:
                        pass
                finally:
                    try:
                        cur.close()
                    except Exception:
                        pass
            self._safe_after(lambda snap=snapshot, tok=token: self._apply_snapshot(tok, snap))
            if use_light_mode:
                Thread(target=self._run_deferred_refresh_worker, args=(token, st, en), daemon=True).start()
        except Exception as e:
            logger.exception("Unified dashboard refresh hatası: %s", e)
            err_text = str(e)[:120]
            def _show_err(tok=token, txt=err_text):
                if tok != self._refresh_token or self._is_closing:
                    return
                try:
                    if self.footer is not None and self.footer.winfo_exists():
                        self.footer.config(text=f"Hata: {txt}")
                except Exception:
                    pass
            self._safe_after(_show_err)
        finally:
            self._safe_after(lambda tok=token: self._finalize_refresh(tok))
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

    def _perf_log(self, event, query_name, elapsed_ms=0.0, status="ok", note=""):
        record_dashboard_query("unified_dashboard", event, query_name, elapsed_ms, status, note)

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
        else:
            st, en = self._get_current_date_range()
            interval = self.REFRESH_INTERVAL
            if st and en:
                interval = self._get_effective_refresh_interval(st, en)
            self._schedule_refresh(interval)
    def _refresh(self):
        if self._is_closing:
            return
        if self._refresh_in_progress:
            self._refresh_pending = True
            return
        st, en = self._get_current_date_range()
        if not st or not en:
            self.footer.config(text="Tarih girişi tamamlanınca veriler yenilenecek")
            return
        self._last_load_started_at = datetime.now()
        self._refresh_in_progress = True
        self._refresh_pending = False
        self._refresh_token += 1
        token = self._refresh_token
        range_days = self._range_day_count(st, en)
        if range_days > self.VERY_LARGE_RANGE_DAYS:
            loading_message = "Canlı veriler alınıyor... Geniş tarih aralığı için hızlı açılış kullanılacak"
        elif range_days > self.LARGE_RANGE_DAYS:
            loading_message = "Canlı veriler alınıyor... Detaylar iki aşamada yüklenecek"
        else:
            loading_message = "Canlı veriler alınıyor..."
        self._start_dashboard_loading(loading_message)
        Thread(target=self._run_refresh_worker, args=(token, st, en), daemon=True).start()
    def on_closing(self):
        self._is_closing = True
        self._refresh_token += 1
        self._stop_dashboard_loading()
        try:
            self.canvas.unbind_all("<MouseWheel>")
        except Exception:
            pass
        for after_id in (self._refresh_after_id, self._date_change_after_id):
            if after_id:
                try:
                    self.after_cancel(after_id)
                except Exception:
                    pass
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
    app = UnifiedDashboard(root, db_manager=db)
    app.mainloop()
