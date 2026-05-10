# -*- coding: utf-8 -*-
"""
MODEKS CRM - İstatistik Dashboard
Tarihe göre en çok sipariş veren müşteriler, en çok satan modeller/renkler,
ek ücretler, teslim şekilleri ve aylık özetleri gösterir.
"""
from __future__ import annotations

import csv
import logging
import os
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from datetime import date, datetime, timedelta
from threading import Thread
from typing import Any

try:
    from ui.date_widgets import create_tr_date_widget, open_date_dropdown, set_date_widget_value
except Exception:  # pragma: no cover
    create_tr_date_widget = None
    open_date_dropdown = None
    set_date_widget_value = None

from ui.report_exporter import export_report_excel, export_report_pdf, print_report_pdf, treeview_to_section

logger = logging.getLogger("modeks_istatistik")


DARK_BG = "#0f172a"
CARD_BG = "#111827"
PANEL_BG = "#1e293b"
BORDER = "#334155"
ACCENT = "#2563eb"
SUCCESS = "#10b981"
WARNING = "#f59e0b"
DANGER = "#dc2626"
TEXT = "#f8fafc"
MUTED = "#94a3b8"
SURFACE = "#0b1220"
SURFACE_2 = "#101b2f"
CARD_HOVER = "#172554"
CYAN = "#22d3ee"
PINK = "#f472b6"
PURPLE = "#a855f7"
GOLD = "#fbbf24"
ROW_ODD = "#0b1220"
ROW_EVEN = "#111827"
ROW_TOP = "#172554"


def _fmt_num(value: Any, decimals: int = 2) -> str:
    try:
        v = float(value or 0)
    except Exception:
        v = 0.0
    return f"{v:,.{decimals}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _fmt_int(value: Any) -> str:
    try:
        v = int(round(float(value or 0)))
    except Exception:
        v = 0
    return f"{v:,}".replace(",", ".")


def _fmt_date(value: Any) -> str:
    if value is None:
        return ""
    try:
        if hasattr(value, "strftime"):
            if value.year <= 1900:
                return ""
            return value.strftime("%d.%m.%Y")
    except Exception:
        pass
    s = str(value or "")[:10]
    if s in ("1900-01-01", ""):
        return ""
    try:
        return datetime.strptime(s, "%Y-%m-%d").strftime("%d.%m.%Y")
    except Exception:
        return s


def _q(name: str, alias: str = "") -> str:
    safe = str(name or "").replace("]", "]]" )
    col = f"[{safe}]"
    return f"{alias}.{col}" if alias else col


def _find(cols: set[str], *names: str) -> str | None:
    lookup = {c.upper(): c for c in cols}
    for name in names:
        if str(name or "").upper() in lookup:
            return lookup[str(name).upper()]
    return None


def _num_expr(cols: set[str], names: tuple[str, ...], alias: str = "s", default: str = "0") -> str:
    parts = []
    for name in names:
        col = _find(cols, name)
        if col:
            ref = _q(col, alias)
            parts.append(f"TRY_CONVERT(DECIMAL(18,4), {ref})")
            parts.append(f"TRY_CONVERT(DECIMAL(18,4), NULLIF(LTRIM(RTRIM(CAST({ref} AS NVARCHAR(80)))), ''))")
    if not parts:
        return default
    return "COALESCE(" + ", ".join(parts) + f", {default})"


def _text_expr(cols: set[str], names: tuple[str, ...], alias: str = "s", default: str = "''") -> str:
    parts = []
    for name in names:
        col = _find(cols, name)
        if col:
            parts.append(f"NULLIF(LTRIM(RTRIM(CAST({_q(col, alias)} AS NVARCHAR(255)))), '')")
    if not parts:
        return f"CAST({default} AS NVARCHAR(255))"
    return "COALESCE(" + ", ".join(parts) + f", CAST({default} AS NVARCHAR(255)))"


def _date_expr(cols: set[str], alias: str = "s") -> str:
    parts = []
    direct = (
        "SIPARISTARIHI_Tarih", "SIPARISTARIHI_TARIH", "SIPARIS_Tarih", "SIPARIS_TARIH",
        "ONAY_DT", "ONAYTARIHI_Tarih", "ONAYTARIHI_TARIH",
    )
    text = ("SIPARISTARIHI", "SIPARIS_TARIHI", "SIPARIS_TARIH", "ONAYTARIHI")
    for name in direct:
        col = _find(cols, name)
        if col:
            parts.append(_q(col, alias))
    for name in text:
        col = _find(cols, name)
        if col:
            ref = _q(col, alias)
            val = f"NULLIF(LTRIM(RTRIM(CAST(ISNULL({ref}, '') AS NVARCHAR(50)))), '')"
            parts.append(f"TRY_CONVERT(DATETIME, {val}, 104)")
            parts.append(f"TRY_CONVERT(DATETIME, {val}, 120)")
            parts.append(f"TRY_CONVERT(DATETIME, {val}, 103)")
    if not parts:
        return "NULL"
    return "COALESCE(" + ", ".join(parts) + ")"


class IstatistikDashboard(tk.Toplevel):
    _mds_has_own_close = True

    def __init__(self, parent, db_manager, initial_tab: str | None = None):
        super().__init__(parent)
        # Flash fix: pencere görünmeden önce tüm widget'ları hazırla.
        try:
            self.withdraw()
        except Exception:
            pass
        self.parent = parent
        self.db_manager = db_manager
        self.initial_tab = initial_tab
        self._is_closing = False
        self._load_token = 0
        self._sip_cols_cache: set[str] | None = None
        self._det_cols_cache: set[str] | None = None
        self._last_export_rows: dict[str, list[tuple]] = {}
        self.chart_canvases: dict[str, tk.Canvas] = {}

        self.title("MODEKS İSTATİSTİK DASHBOARD")
        self.configure(bg=DARK_BG)
        try:
            self.geometry("1320x780+0+0")
        except Exception:
            pass
        self.minsize(1050, 650)
        self.protocol("WM_DELETE_WINDOW", self.on_closing)

        today = date.today()
        self.start_var = tk.StringVar(value=today.replace(day=1).strftime("%d.%m.%Y"))
        self.end_var = tk.StringVar(value=today.strftime("%d.%m.%Y"))
        self._date_refresh_after_id = None
        self._suspend_date_auto_refresh = False

        self._setup_styles()
        self._build_ui()
        self._bind_date_auto_refresh()
        self.after(10, self._show_smooth_open)
        self.after(280, self.refresh)
        if initial_tab:
            self.after(460, lambda: self.select_tab(initial_tab))

    def _show_smooth_open(self):
        """Pencereyi flash yapmadan, tek seferde görünür hale getirir."""
        if getattr(self, "_is_closing", False):
            return
        try:
            self.update_idletasks()
        except Exception:
            pass
        try:
            sw = int(self.winfo_screenwidth() or 0)
            sh = int(self.winfo_screenheight() or 0)
            if sw > 0 and sh > 0:
                self.geometry(f"{max(sw, 1050)}x{max(sh, 650)}+0+0")
        except Exception:
            try:
                self.geometry("1320x780+0+0")
            except Exception:
                pass
        try:
            self.state("zoomed")
        except Exception:
            pass
        try:
            self.deiconify()
        except Exception:
            pass
        try:
            self.lift()
            self.focus_force()
        except Exception:
            pass

    def on_closing(self):
        self._is_closing = True
        try:
            self.destroy()
        except Exception:
            pass

    def _setup_styles(self):
        """İstatistik dashboard için profesyonel koyu tema stilleri."""
        try:
            style = ttk.Style(self)
            try:
                style.theme_use("clam")
            except Exception:
                pass

            style.configure(
                "Modeks.TNotebook",
                background=DARK_BG,
                borderwidth=0,
                tabmargins=(0, 0, 0, 0),
            )
            style.configure(
                "Modeks.TNotebook.Tab",
                background=SURFACE_2,
                foreground=MUTED,
                padding=(14, 8),
                font=("Segoe UI", 9, "bold"),
                borderwidth=0,
            )
            style.map(
                "Modeks.TNotebook.Tab",
                background=[("selected", ACCENT), ("active", CARD_HOVER)],
                foreground=[("selected", "#ffffff"), ("active", "#ffffff")],
            )

            style.configure(
                "Modeks.Treeview",
                background=SURFACE,
                foreground=TEXT,
                fieldbackground=SURFACE,
                rowheight=29,
                borderwidth=0,
                relief="flat",
                font=("Segoe UI", 9),
            )
            style.map(
                "Modeks.Treeview",
                background=[("selected", ACCENT)],
                foreground=[("selected", "#ffffff")],
            )
            style.configure(
                "Modeks.Treeview.Heading",
                background="#182235",
                foreground="#e2e8f0",
                relief="flat",
                borderwidth=0,
                font=("Segoe UI", 9, "bold"),
            )
            style.map(
                "Modeks.Treeview.Heading",
                background=[("active", "#24324a")],
                foreground=[("active", "#ffffff")],
            )
            style.configure(
                "Horizontal.TProgressbar",
                troughcolor="#020617",
                background=CYAN,
                bordercolor="#020617",
                lightcolor=CYAN,
                darkcolor=CYAN,
            )
        except Exception:
            pass

    def _build_ui(self):
        self.configure(bg=DARK_BG)

        # Ana başlık / filtre barı
        header = tk.Frame(self, bg=PANEL_BG, height=105, highlightbackground="#26364f", highlightthickness=1)
        header.pack(fill="x", padx=8, pady=(8, 8))
        header.pack_propagate(False)

        left = tk.Frame(header, bg=PANEL_BG)
        left.pack(side="left", padx=16, pady=10, fill="y")
        tk.Label(left, text="📊 MODEKS İSTATİSTİK DASHBOARD", font=("Segoe UI", 19, "bold"), bg=PANEL_BG, fg=TEXT).pack(anchor="w")
        tk.Label(left, text="Tarih bazlı müşteri, model, renk, ek ücret ve aylık performans analizi", font=("Segoe UI", 9), bg=PANEL_BG, fg=MUTED).pack(anchor="w", pady=(3, 0))
        self._clock_lbl = tk.Label(left, text="", bg=PANEL_BG, fg=MUTED, font=("Segoe UI", 8), anchor="w")
        self._clock_lbl.pack(anchor="w")
        self._date_lbl = tk.Label(left, text="", bg=PANEL_BG, fg=MUTED, font=("Segoe UI", 8), anchor="w")
        self._date_lbl.pack(anchor="w")
        self._tick_clock()

        right = tk.Frame(header, bg=PANEL_BG)
        right.pack(side="right", padx=12, pady=14)

        self._date_widget(right, "Başlangıç", self.start_var).pack(side="left", padx=(0, 10))
        self._date_widget(right, "Bitiş", self.end_var).pack(side="left", padx=(0, 12))

        self._btn(right, "BUGÜN", lambda: self._set_range(date.today(), date.today()), SUCCESS).pack(side="left", padx=3)
        self._btn(right, "BU HAFTA", self._set_week, "#0ea5e9").pack(side="left", padx=3)
        self._btn(right, "BU AY", self._set_month, WARNING).pack(side="left", padx=3)
        self._btn(right, "YENİLE", self.refresh, ACCENT).pack(side="left", padx=(8, 3))
        self._btn(right, "EXCEL", self._export_report_excel, SUCCESS).pack(side="left", padx=3)
        self._btn(right, "PDF", self._export_report_pdf, DANGER).pack(side="left", padx=3)
        self._btn(right, "YAZDIR", self._print_report, "#334155").pack(side="left", padx=3)
        self._btn(right, "KAPAT", self.on_closing, DANGER).pack(side="left", padx=3)

        # KPI kartları
        summary = tk.Frame(self, bg=DARK_BG)
        summary.pack(fill="x", padx=8, pady=(0, 8))
        self.summary_vars = {}
        kpis = (
            ("orders", "Sipariş", "🧾", "#60a5fa"),
            ("customers", "Müşteri", "👥", "#34d399"),
            ("adet", "Adet", "📦", GOLD),
            ("m2", "m²", "📐", PINK),
            ("amount", "Tutar", "₺", PURPLE),
        )
        for i, (key, title, icon, color) in enumerate(kpis):
            card = tk.Frame(summary, bg=CARD_BG, highlightbackground=BORDER, highlightthickness=1)
            card.grid(row=0, column=i, sticky="nsew", padx=5, ipady=2)
            summary.columnconfigure(i, weight=1)
            top_row = tk.Frame(card, bg=CARD_BG)
            top_row.pack(fill="x", padx=12, pady=(8, 0))
            tk.Label(top_row, text=icon, bg=CARD_BG, fg=color, font=("Segoe UI", 15, "bold")).pack(side="left")
            tk.Label(top_row, text=title.upper(), bg=CARD_BG, fg=MUTED, font=("Segoe UI", 8, "bold")).pack(side="left", padx=(8, 0), pady=(4, 0))
            var = tk.StringVar(value="...")
            self.summary_vars[key] = var
            tk.Label(card, textvariable=var, bg=CARD_BG, fg=color, font=("Segoe UI", 18, "bold")).pack(anchor="e", padx=12, pady=(2, 9))

        self.nb = ttk.Notebook(self, style="Modeks.TNotebook")
        self.nb.pack(fill="both", expand=True, padx=8, pady=(0, 8))

        self.tabs = {}
        self.trees = {}
        self.info_labels = {}
        tab_defs = [
            ("customers", "👥 Müşteriler", ("Sıra", "Müşteri", "Sipariş", "Adet", "m²", "Tutar"), (60, 360, 90, 90, 110, 140)),
            ("models", "🏆 Modeller", ("Sıra", "Model", "Sipariş", "Adet", "m²"), (60, 400, 90, 90, 130)),
            ("colors", "🎨 Renkler", ("Sıra", "Renk", "Sipariş", "Adet", "m²", "Tüketim m²"), (60, 360, 90, 90, 125, 135)),
            ("delivery", "🚚 Teslim", ("Sıra", "Teslim Şekli", "Sipariş", "Adet", "m²"), (60, 360, 90, 90, 130)),
            ("extra", "💰 Ek Ücret", ("Sıra", "Ek Ücret", "Sipariş", "Toplam"), (60, 360, 110, 160)),
            ("monthly", "📅 Aylık", ("Ay", "Sipariş", "Müşteri", "Adet", "m²", "Tutar"), (120, 100, 100, 100, 130, 150)),
        ]
        for key, title, cols, widths in tab_defs:
            self._make_tab(key, title, cols, widths)

        bottom = tk.Frame(self, bg=PANEL_BG, height=36, highlightbackground="#26364f", highlightthickness=1)
        bottom.pack(fill="x", side="bottom", padx=8, pady=(0, 8))
        bottom.pack_propagate(False)
        self.progress = ttk.Progressbar(bottom, mode="indeterminate", length=190, style="Horizontal.TProgressbar")
        self.footer = tk.Label(bottom, text="Hazır", bg=PANEL_BG, fg=MUTED, font=("Segoe UI", 9, "bold"))
        # MODEKS FIX: grid kullanarak layout jump'ı önle (pack yerine)
        bottom.columnconfigure(0, weight=0)
        bottom.columnconfigure(1, weight=1)
        self.progress.grid(row=0, column=0, sticky="w", padx=14, pady=8)
        self.footer.grid(row=0, column=1, sticky="e", padx=14, pady=8)
        self.progress.grid_remove()  # başta gizli, ama yer kaplamaya devam eder

    def _tick_clock(self):
        try:
            now = datetime.now()
            self._clock_lbl.config(text=now.strftime("%H:%M:%S"))
            months = ["ocak", "şubat", "mart", "nisan", "mayıs", "haziran", "temmuz", "ağustos", "eylül", "ekim", "kasım", "aralık"]
            days = ["pazartesi", "salı", "çarşamba", "perşembe", "cuma", "cumartesi", "pazar"]
            self._date_lbl.config(text=f"{now.day:02d} {months[now.month-1]} {days[now.weekday()]} {now.year}")
            self.after(1000, self._tick_clock)
        except Exception:
            pass

    def _btn(self, parent, text, cmd, bg):
        return tk.Button(
            parent, text=text, command=cmd, bg=bg, fg="white",
            relief="flat", bd=0, padx=12, pady=7,
            font=("Segoe UI", 9, "bold"), cursor="hand2",
            activebackground=bg, activeforeground="white",
        )

    def _date_widget(self, parent, label, var):
        f = tk.Frame(parent, bg=PANEL_BG)
        tk.Label(f, text=label + ":", bg=PANEL_BG, fg=TEXT, font=("Segoe UI", 9, "bold")).pack(side="left", padx=(0, 5))
        if create_tr_date_widget:
            entry = create_tr_date_widget(
                f, textvariable=var, width=11, font=("Segoe UI", 9, "bold"),
                entry_bg=DARK_BG, entry_fg=TEXT, entry_border=ACCENT,
                focus_border="#60a5fa", calendar_bg=DARK_BG, calendar_fg=TEXT,
                header_bg=ACCENT, header_fg="white", select_bg=SUCCESS,
                select_fg="white", weekend_fg="#bfdbfe", other_bg="#172133",
                other_fg="#64748b", fallback_bg=DARK_BG, fallback_fg=TEXT,
                fallback_border=ACCENT,
            )
        else:
            entry = tk.Entry(f, textvariable=var, width=11, font=("Segoe UI", 9, "bold"), bg=DARK_BG, fg=TEXT, insertbackground=TEXT)
        entry.pack(side="left")
        btn = tk.Button(f, text="📅", bg=ACCENT, fg="white", relief="flat", bd=0, padx=5, cursor="hand2")
        if open_date_dropdown:
            btn.configure(command=lambda w=entry, a=btn: open_date_dropdown(w, anchor_widget=a))
        btn.pack(side="left", padx=(4, 0))
        return f

    def _bind_date_auto_refresh(self):
        for var in (self.start_var, self.end_var):
            try:
                var.trace_add("write", self._schedule_date_auto_refresh)
            except Exception:
                pass

    def _schedule_date_auto_refresh(self, *_):
        if self._is_closing or self._suspend_date_auto_refresh:
            return
        if self._date_refresh_after_id is not None:
            try:
                self.after_cancel(self._date_refresh_after_id)
            except Exception:
                pass
        self._date_refresh_after_id = self.after(400, self._run_date_auto_refresh)

    def _run_date_auto_refresh(self):
        self._date_refresh_after_id = None
        if len(self.start_var.get().strip()) != 10 or len(self.end_var.get().strip()) != 10:
            return
        st, _en = self._parse_dates()
        if not st:
            return
        self.refresh()

    def _make_tab(self, key, title, cols, widths):
        frame = tk.Frame(self.nb, bg=DARK_BG)
        self.tabs[key] = frame
        self.nb.add(frame, text=title)

        top = tk.Frame(frame, bg=SURFACE, highlightbackground=BORDER, highlightthickness=1)
        top.pack(fill="x", padx=0, pady=(0, 0))
        info = tk.Label(top, text="Yükleniyor...", bg=SURFACE, fg=CYAN, font=("Segoe UI", 10, "bold"), anchor="w")
        info.pack(side="left", padx=12, pady=10)
        self.info_labels[key] = info
        self._btn(top, "CSV AKTAR", lambda k=key: self._export_csv(k), "#475569").pack(side="right", padx=10, pady=7)

        chart_box = tk.Frame(frame, bg=SURFACE, highlightbackground=BORDER, highlightthickness=1)
        chart_box.pack(fill="x", padx=0, pady=(0, 6))
        chart = tk.Canvas(chart_box, height=145, bg=SURFACE, highlightthickness=0)
        chart.pack(fill="x", expand=False, padx=10, pady=8)
        chart.bind("<Configure>", lambda e, k=key: self._redraw_chart(k))
        self.chart_canvases[key] = chart

        box = tk.Frame(frame, bg=SURFACE, highlightbackground=BORDER, highlightthickness=1)
        box.pack(fill="both", expand=True, padx=0, pady=(0, 0))
        tree = ttk.Treeview(box, columns=cols, show="headings", selectmode="browse", style="Modeks.Treeview")
        vsb = ttk.Scrollbar(box, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=vsb.set)
        for col, width in zip(cols, widths):
            tree.heading(col, text=col)
            anchor = "e" if col in ("Adet", "m²", "Tüketim m²", "Tutar", "Toplam") else ("center" if col in ("Sıra", "Sipariş", "Müşteri", "Ay") else "w")
            tree.column(col, width=width, anchor=anchor)
        tree.tag_configure("odd", background=ROW_ODD, foreground=TEXT)
        tree.tag_configure("even", background=ROW_EVEN, foreground=TEXT)
        tree.tag_configure("top", background=ROW_TOP, foreground="#ffffff")
        tree.pack(side="left", fill="both", expand=True, padx=(8, 0), pady=8)
        vsb.pack(side="right", fill="y", pady=8, padx=(0, 8))
        tree.bind("<Double-1>", lambda e, k=key: self._open_group_detail(k))
        self.trees[key] = tree

    def select_tab(self, key: str | None):
        if not key:
            return
        key = {"ek": "extra", "extras": "extra", "ek_ucret": "extra"}.get(key, key)
        frame = self.tabs.get(key)
        if frame is not None:
            try:
                self.nb.select(frame)
            except Exception:
                pass

    def _parse_dates(self):
        def parse(v):
            s = str(v.get() if hasattr(v, "get") else v).strip()
            return datetime.strptime(s, "%d.%m.%Y").date()
        try:
            st = parse(self.start_var)
            en = parse(self.end_var)
            if st > en:
                st, en = en, st
            return st, en
        except Exception:
            messagebox.showwarning("Tarih", "Tarihleri gg.aa.yyyy formatında girin.", parent=self)
            return None, None

    def _set_range(self, st, en):
        self._suspend_date_auto_refresh = True
        try:
            self.start_var.set(st.strftime("%d.%m.%Y"))
            self.end_var.set(en.strftime("%d.%m.%Y"))
        finally:
            self._suspend_date_auto_refresh = False
        try:
            for child in self.winfo_children():
                pass
        except Exception:
            pass
        self.refresh()

    def _set_week(self):
        today = date.today()
        self._set_range(today - timedelta(days=today.weekday()), today)

    def _set_month(self):
        today = date.today()
        self._set_range(today.replace(day=1), today)

    def _report_title(self):
        return f"MODEKS İstatistik Dashboard - {self.start_var.get()} / {self.end_var.get()}"

    def _report_summary(self):
        summary = {
            "Başlangıç": self.start_var.get(),
            "Bitiş": self.end_var.get(),
        }
        for key, label in (
            ("orders", "Sipariş"),
            ("customers", "Müşteri"),
            ("adet", "Adet"),
            ("m2", "m²"),
            ("amount", "Tutar"),
        ):
            var = self.summary_vars.get(key)
            summary[label] = var.get() if var is not None else ""
        return summary

    def _report_sections(self):
        titles = {
            "customers": "Müşteriler",
            "models": "Modeller",
            "colors": "Renkler",
            "delivery": "Teslim",
            "extra": "Ek Ücret",
            "monthly": "Aylık",
        }
        sections = []
        for key in ("customers", "models", "colors", "delivery", "extra", "monthly"):
            tree = self.trees.get(key)
            if tree is not None:
                sections.append(treeview_to_section(tree, titles.get(key, key)))
        return sections

    def _export_report_excel(self):
        export_report_excel(self, self._report_title(), self._report_sections(), summary=self._report_summary())

    def _export_report_pdf(self):
        export_report_pdf(self, self._report_title(), self._report_sections(), summary=self._report_summary())

    def _print_report(self):
        print_report_pdf(self, self._report_title(), self._report_sections(), summary=self._report_summary())

    def _get_conn(self):
        conn = self.db_manager.get_sql_conn()
        if conn is None:
            raise RuntimeError("SQL Server bağlantısı yok")
        return conn

    def _columns(self, cur, table: str) -> set[str]:
        attr = "_sip_cols_cache" if table.upper() == "SIPARISLER" else "_det_cols_cache"
        cached = getattr(self, attr, None)
        if cached is not None:
            return cached
        cur.execute("SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME=?", (table,))
        cols = {str(r[0]).strip() for r in cur.fetchall() if r and r[0]}
        setattr(self, attr, cols)
        return cols

    def refresh(self):
        st, en = self._parse_dates()
        if not st:
            return
        self._load_token += 1
        token = self._load_token
        # MODEKS FIX: grid() yerine grid_remove()/grid() kullan, layout jump önlenir
        try:
            self.progress.grid()
        except Exception:
            pass
        try:
            self.progress.start(12)
        except Exception:
            pass
        self.footer.config(text="İstatistikler yükleniyor...")

        def worker():
            try:
                data = self._query_all(st, en)
                if self._is_closing or token != self._load_token:
                    return
                # MODEKS FIX: after_idle ile mevcut event döngüsü bitince güncelle
                self.after_idle(lambda d=data: self._apply_data(d))
            except Exception as exc:
                logger.exception("İstatistik dashboard sorgu hatası")
                if not self._is_closing:
                    self.after_idle(lambda e=exc: self._show_error(e))
        Thread(target=worker, daemon=True).start()

    def _query_all(self, st: date, en: date) -> dict[str, Any]:
        start = st.strftime("%Y-%m-%d")
        end = (en + timedelta(days=1)).strftime("%Y-%m-%d")
        conn = self._get_conn()
        cur = conn.cursor()
        try:
            try:
                cur.execute("SET TRANSACTION ISOLATION LEVEL READ UNCOMMITTED")
            except Exception:
                pass
            try:
                if hasattr(self.db_manager, "configure_cursor_timeout"):
                    self.db_manager.configure_cursor_timeout(cur)
            except Exception:
                pass

            sip_cols = self._columns(cur, "SIPARISLER")
            det_cols = self._columns(cur, "SIPAYRINTI")
            dtexpr = _date_expr(sip_cols, "s")
            musteri = _text_expr(sip_cols, ("MUSTERI", "MUSTERIADI", "CARIADI"), "s", "'MÜŞTERİSİZ'")
            model = _text_expr(sip_cols, ("MODEL",), "s", "'MODELSİZ'")
            renk = _text_expr(sip_cols, ("RENK", "RENK2"), "s", "'RENKSİZ'")
            teslim = _text_expr(sip_cols, ("TESLIMSEKLI", "TESLIMAT", "KARGO"), "s", "'BELİRSİZ'")
            adet = _num_expr(sip_cols, ("KAPAKADET", "ADET"), "s")
            m2 = _num_expr(sip_cols, ("TOPLAMM2", "M2"), "s")
            amount = _num_expr(sip_cols, ("DDSDAHILTOPLAM", "ARATOPLAM", "TOPFIYAT"), "s")
            not_cancelled = "(s.IPTAL IS NULL OR LTRIM(RTRIM(CAST(ISNULL(s.IPTAL,'') AS NVARCHAR(20))))='')"
            date_filter = f"{dtexpr} >= ? AND {dtexpr} < ?"
            common = f"{not_cancelled} AND {date_filter}"
            params = (start, end)

            result: dict[str, Any] = {}

            cur.execute(f"""
                SELECT COUNT_BIG(1), COUNT(DISTINCT {musteri}), SUM({adet}), SUM({m2}), SUM({amount})
                FROM SIPARISLER s WITH (NOLOCK)
                WHERE {common}
            """, params)
            result["summary"] = cur.fetchone()

            cur.execute(f"""
                SELECT TOP 100 {musteri} AS GRUP, COUNT_BIG(1) AS SIPARIS, SUM({adet}) AS ADET,
                       SUM({m2}) AS M2, SUM({amount}) AS TUTAR
                FROM SIPARISLER s WITH (NOLOCK)
                WHERE {common}
                GROUP BY {musteri}
                ORDER BY COUNT_BIG(1) DESC, SUM({m2}) DESC
            """, params)
            result["customers"] = cur.fetchall()

            if {"SIPARISNO", "MODEL"}.issubset({c.upper() for c in det_cols}):
                d_model = _text_expr(det_cols, ("MODEL",), "d", "'MODELSİZ'")
                d_adet = _num_expr(det_cols, ("ADET",), "d")
                d_m2 = _num_expr(det_cols, ("M2",), "d")
                cur.execute(f"""
                    SELECT TOP 100 {d_model} AS GRUP, COUNT(DISTINCT s.SIPARISNO) AS SIPARIS,
                           SUM({d_adet}) AS ADET, SUM({d_m2}) AS M2
                    FROM SIPAYRINTI d WITH (NOLOCK)
                    INNER JOIN SIPARISLER s WITH (NOLOCK) ON LTRIM(RTRIM(CAST(s.SIPARISNO AS NVARCHAR(100)))) = LTRIM(RTRIM(CAST(d.SIPARISNO AS NVARCHAR(100))))
                    WHERE {common}
                    GROUP BY {d_model}
                    ORDER BY SUM({d_m2}) DESC, SUM({d_adet}) DESC
                """, params)
            else:
                cur.execute(f"""
                    SELECT TOP 100 {model} AS GRUP, COUNT_BIG(1) AS SIPARIS, SUM({adet}) AS ADET, SUM({m2}) AS M2
                    FROM SIPARISLER s WITH (NOLOCK)
                    WHERE {common}
                    GROUP BY {model}
                    ORDER BY SUM({m2}) DESC, SUM({adet}) DESC
                """, params)
            result["models"] = cur.fetchall()

            if {"SIPARISNO", "RENK"}.issubset({c.upper() for c in det_cols}):
                d_renk = _text_expr(det_cols, ("RENK", "RENK2"), "d", "'RENKSİZ'")
                d_adet = _num_expr(det_cols, ("ADET",), "d")
                d_m2 = _num_expr(det_cols, ("M2",), "d")
                cur.execute(f"""
                    SELECT TOP 100 {d_renk} AS GRUP, COUNT(DISTINCT s.SIPARISNO) AS SIPARIS,
                           SUM({d_adet}) AS ADET, SUM({d_m2}) AS M2
                    FROM SIPAYRINTI d WITH (NOLOCK)
                    INNER JOIN SIPARISLER s WITH (NOLOCK) ON LTRIM(RTRIM(CAST(s.SIPARISNO AS NVARCHAR(100)))) = LTRIM(RTRIM(CAST(d.SIPARISNO AS NVARCHAR(100))))
                    WHERE {common}
                    GROUP BY {d_renk}
                    ORDER BY SUM({d_m2}) DESC, SUM({d_adet}) DESC
                """, params)
            else:
                cur.execute(f"""
                    SELECT TOP 100 {renk} AS GRUP, COUNT_BIG(1) AS SIPARIS, SUM({adet}) AS ADET, SUM({m2}) AS M2
                    FROM SIPARISLER s WITH (NOLOCK)
                    WHERE {common}
                    GROUP BY {renk}
                    ORDER BY SUM({m2}) DESC, SUM({adet}) DESC
                """, params)
            result["colors"] = cur.fetchall()

            cur.execute(f"""
                SELECT TOP 50 {teslim} AS GRUP, COUNT_BIG(1) AS SIPARIS, SUM({adet}) AS ADET, SUM({m2}) AS M2
                FROM SIPARISLER s WITH (NOLOCK)
                WHERE {common}
                GROUP BY {teslim}
                ORDER BY COUNT_BIG(1) DESC
            """, params)
            result["delivery"] = cur.fetchall()

            extra_rows = []
            extra_defs = [
                ("Kargo Ücreti", _num_expr(sip_cols, ("KARGOFIYATI", "KARGO_FIYATI", "KARGO"), "s")),
                ("Acil Ücreti", _num_expr(sip_cols, ("ACILFIYATI", "ACIL_FIYATI"), "s")),
                ("Kapak Farkı", _num_expr(sip_cols, ("KAPAKTOPLAMI", "M2KAPAKFARKI", "KAPAK_FARKI"), "s")),
                ("DDS", _num_expr(sip_cols, ("DDS",), "s")),
                ("İskonto TL", _num_expr(sip_cols, ("ISKONTO_TL", "ISKONTOTL"), "s")),
            ]
            for label, expr in extra_defs:
                cur.execute(f"""
                    SELECT COUNT_BIG(1), SUM({expr})
                    FROM SIPARISLER s WITH (NOLOCK)
                    WHERE {common} AND {expr} <> 0
                """, params)
                cnt, total = cur.fetchone()
                extra_rows.append((label, cnt or 0, total or 0))
            result["extra"] = extra_rows

            cur.execute(f"""
                SELECT CONVERT(VARCHAR(7), {dtexpr}, 120) AS AY,
                       COUNT_BIG(1) AS SIPARIS, COUNT(DISTINCT {musteri}) AS MUSTERI,
                       SUM({adet}) AS ADET, SUM({m2}) AS M2, SUM({amount}) AS TUTAR
                FROM SIPARISLER s WITH (NOLOCK)
                WHERE {common}
                GROUP BY CONVERT(VARCHAR(7), {dtexpr}, 120)
                ORDER BY AY DESC
            """, params)
            result["monthly"] = cur.fetchall()

            return result
        finally:
            try:
                cur.close()
            except Exception:
                pass

    def _apply_data(self, data: dict[str, Any]):
        try:
            self.progress.stop()
            # MODEKS FIX: grid_remove() yerine grid_remove() kullan (layout jump önlenir)
            self.progress.grid_remove()
        except Exception:
            pass
        summary = data.get("summary")
        if summary:
            self.summary_vars["orders"].set(_fmt_int(summary[0]))
            self.summary_vars["customers"].set(_fmt_int(summary[1]))
            self.summary_vars["adet"].set(_fmt_int(summary[2]))
            self.summary_vars["m2"].set(_fmt_num(summary[3]) + " m²")
            self.summary_vars["amount"].set(_fmt_num(summary[4]) + " ₺")
        # MODEKS FIX: Tree güncellemelerini batch yap, ekran her insert'te yenilenmesin
        self._fill_rank_tree("customers", data.get("customers") or [], money=True)
        self._fill_rank_tree("models", data.get("models") or [])
        self._fill_rank_tree("colors", data.get("colors") or [])
        self._fill_rank_tree("delivery", data.get("delivery") or [])
        self._fill_extra_tree(data.get("extra") or [])
        self._fill_monthly_tree(data.get("monthly") or [])
        self.footer.config(text="Hazır")

    def _show_error(self, exc):
        try:
            self.progress.stop()
            self.progress.grid_remove()
        except Exception:
            pass
        self.footer.config(text="Hata")
        messagebox.showerror("İstatistik Dashboard", f"İstatistikler yüklenemedi:\n{exc}", parent=self)

    def _fill_rank_tree(self, key, rows, money=False):
        tree = self.trees[key]
        try:
            if not tree.winfo_exists():
                return
        except Exception:
            return
        tree.delete(*tree.get_children())
        out = []
        for idx, r in enumerate(rows, 1):
            tag = "top" if idx <= 3 else ("even" if idx % 2 == 0 else "odd")
            if money:
                vals = (idx, r[0] or "", _fmt_int(r[1]), _fmt_int(r[2]), _fmt_num(r[3]), _fmt_num(r[4]) + " ₺")
            elif key == "colors":
                try:
                    m2_val = float(r[3] or 0)
                except Exception:
                    m2_val = 0.0
                consumption_m2 = m2_val * 2.0
                vals = (idx, r[0] or "", _fmt_int(r[1]), _fmt_int(r[2]), _fmt_num(m2_val), _fmt_num(consumption_m2))
            else:
                vals = (idx, r[0] or "", _fmt_int(r[1]), _fmt_int(r[2]), _fmt_num(r[3]))
            tree.insert("", "end", values=vals, tags=(tag,))
            out.append(vals)
        self._last_export_rows[key] = out
        try:
            if key == "customers":
                chart_items = [(str(r[0] or ""), float(r[3] or 0)) for r in rows]
                self._store_chart_data(key, chart_items, "Top müşteriler — m²")
            elif key == "models":
                chart_items = [(str(r[0] or ""), float(r[3] or 0)) for r in rows]
                self._store_chart_data(key, chart_items, "En çok satan modeller — m²")
            elif key == "colors":
                chart_items = [(str(r[0] or ""), float(r[3] or 0) * 2.0) for r in rows]
                self._store_chart_data(key, chart_items, "Renk tüketimi — Tüketim m² = m² x 2")
            elif key == "delivery":
                chart_items = [(str(r[0] or ""), float(r[3] or 0)) for r in rows]
                self._store_chart_data(key, chart_items, "Teslim dağılımı — m²")
        except Exception:
            pass
        if key == "colors":
            self.info_labels[key].config(text=f"Toplam {len(out)} renk — Tüketim m² = m² x 2 — çift tıkla renk siparişlerini gör")
        else:
            self.info_labels[key].config(text=f"Toplam {len(out)} satır — çift tıkla grup siparişlerini gör")

    def _fill_extra_tree(self, rows):
        key = "extra"
        tree = self.trees[key]
        try:
            if not tree.winfo_exists():
                return
        except Exception:
            return
        tree.delete(*tree.get_children())
        out = []
        for idx, r in enumerate(rows, 1):
            vals = (idx, r[0] or "", _fmt_int(r[1]), _fmt_num(r[2]) + " ₺")
            tree.insert("", "end", values=vals, tags=("top" if idx <= 3 else ("even" if idx % 2 == 0 else "odd"),))
            out.append(vals)
        self._last_export_rows[key] = out
        try:
            self._store_chart_data(key, [(str(r[0] or ""), float(r[2] or 0)) for r in rows], "Ek ücret dağılımı — ₺")
        except Exception:
            pass
        self.info_labels[key].config(text=f"Toplam {len(out)} ek ücret kalemi — çift tıkla ilgili siparişleri gör")

    def _fill_monthly_tree(self, rows):
        key = "monthly"
        tree = self.trees[key]
        try:
            if not tree.winfo_exists():
                return
        except Exception:
            return
        tree.delete(*tree.get_children())
        out = []
        for idx, r in enumerate(rows, 1):
            vals = (r[0] or "", _fmt_int(r[1]), _fmt_int(r[2]), _fmt_int(r[3]), _fmt_num(r[4]), _fmt_num(r[5]) + " ₺")
            tree.insert("", "end", values=vals, tags=("even" if idx % 2 == 0 else "odd",))
            out.append(vals)
        self._last_export_rows[key] = out
        try:
            self._store_chart_data(key, [(str(r[0] or ""), float(r[4] or 0)) for r in rows], "Aylık trend — m²")
        except Exception:
            pass
        self.info_labels[key].config(text=f"Toplam {len(out)} ay — çift tıkla ayın siparişlerini gör")


    def _store_chart_data(self, key: str, items: list[tuple[str, float]], title: str = ""):
        if not hasattr(self, "_chart_data"):
            self._chart_data = {}
        self._chart_data[key] = (items[:8], title)
        self._redraw_chart(key)

    def _redraw_chart(self, key: str):
        canvas = getattr(self, "chart_canvases", {}).get(key)
        if canvas is None:
            return
        try:
            canvas.delete("all")
            data, title = getattr(self, "_chart_data", {}).get(key, ([], ""))
            w = max(500, int(canvas.winfo_width() or 900))
            h = max(120, int(canvas.winfo_height() or 145))
            canvas.create_rectangle(0, 0, w, h, fill=SURFACE, outline="")
            if title:
                canvas.create_text(12, 14, text=title, anchor="w", fill=TEXT, font=("Segoe UI", 10, "bold"))
            if not data:
                canvas.create_text(w // 2, h // 2, text="Grafik için veri bekleniyor...", fill=MUTED, font=("Segoe UI", 10, "bold"))
                return
            max_val = max([float(v or 0) for _, v in data] or [1.0]) or 1.0
            left = 190
            right = 18
            top = 34
            row_h = max(13, int((h - top - 10) / max(1, len(data))))
            bar_max = max(120, w - left - right)
            colors = [ACCENT, SUCCESS, WARNING, PURPLE, CYAN, PINK, GOLD, "#38bdf8"]
            for idx, (label, val) in enumerate(data):
                y = top + idx * row_h
                label = str(label or "—")[:26]
                val = float(val or 0)
                bw = int((val / max_val) * bar_max)
                color = colors[idx % len(colors)]
                canvas.create_text(12, y + row_h / 2, text=label, anchor="w", fill="#cbd5e1", font=("Segoe UI", 8, "bold"))
                canvas.create_rectangle(left, y + 3, left + bar_max, y + row_h - 3, fill="#111827", outline="#1f2937")
                canvas.create_rectangle(left, y + 3, left + bw, y + row_h - 3, fill=color, outline="")
                canvas.create_text(left + min(bw + 8, bar_max - 50), y + row_h / 2, text=_fmt_num(val), anchor="w", fill="#ffffff", font=("Segoe UI", 8, "bold"))
        except Exception:
            pass

    def _export_csv(self, key):
        rows = self._last_export_rows.get(key) or []
        if not rows:
            messagebox.showinfo("CSV", "Aktarılacak satır yok.", parent=self)
            return
        path = filedialog.asksaveasfilename(
            parent=self,
            title="CSV Aktar",
            defaultextension=".csv",
            filetypes=[("CSV", "*.csv")],
            initialfile=f"modeks_istatistik_{key}.csv",
        )
        if not path:
            return
        cols = list(self.trees[key]["columns"])
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(cols)
            w.writerows(rows)
        messagebox.showinfo("CSV", f"Aktarıldı:\n{path}", parent=self)

    def _selected_value(self, key):
        tree = self.trees[key]
        sel = tree.selection()
        if not sel:
            return None
        vals = tree.item(sel[0], "values")
        if not vals:
            return None
        if key == "monthly":
            return vals[0]
        return vals[1]

    def _open_group_detail(self, key):
        value = self._selected_value(key)
        if not value:
            return
        st, en = self._parse_dates()
        if not st:
            return
        self._show_order_list(key, value, st, en)

    def _show_order_list(self, key, value, st, en):
        win = tk.Toplevel(self)
        # Flash fix: popup görünmeden önce hazırlanır.
        try:
            win.withdraw()
        except Exception:
            pass
        win.title(f"Sipariş Detayı — {value}")
        win.geometry("1150x650")
        win.configure(bg="#f1f5f9")
        hdr = tk.Frame(win, bg="#1e293b", height=56)
        hdr.pack(fill="x")
        tk.Label(hdr, text=f"📋 {value}", bg="#1e293b", fg="white", font=("Segoe UI", 14, "bold")).pack(side="left", padx=14, pady=12)
        tk.Button(hdr, text="Kapat", command=win.destroy, bg=DANGER, fg="white", relief="flat", padx=12).pack(side="right", padx=10, pady=10)

        box = tk.Frame(win, bg="#f1f5f9")
        box.pack(fill="both", expand=True, padx=10, pady=10)
        cols = ("Sipariş No", "Müşteri", "Model", "Renk", "Adet", "m²", "Tarih")
        tree = ttk.Treeview(box, columns=cols, show="headings", selectmode="browse", style="Modeks.Treeview")
        tree.tag_configure("odd", background=ROW_ODD, foreground=TEXT)
        tree.tag_configure("even", background=ROW_EVEN, foreground=TEXT)
        vsb = ttk.Scrollbar(box, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=vsb.set)
        for c, w in zip(cols, (100, 260, 160, 180, 80, 90, 110)):
            tree.heading(c, text=c)
            tree.column(c, width=w, anchor="e" if c in ("Adet", "m²") else ("center" if c in ("Sipariş No", "Tarih") else "w"))
        tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        footer = tk.Label(win, text="Yükleniyor...", bg="#f1f5f9", fg="#334155", font=("Segoe UI", 10, "bold"))
        footer.pack(fill="x", padx=10, pady=(0, 8))
        tree.bind("<Double-1>", lambda e: self._open_items_from_tree(tree, win))

        # Flash fix: tüm widget'lar kurulduktan sonra tek seferde göster.
        try:
            win.update_idletasks()
            win.deiconify()
            win.lift()
        except Exception:
            pass

        def worker():
            try:
                rows = self._query_order_list(key, value, st, en)
                if self._is_closing:
                    return
                win.after(0, lambda: self._fill_order_list(tree, footer, rows))
            except Exception as exc:
                logger.exception("İstatistik detay sipariş listesi hatası")
                try:
                    win.after(0, lambda e=exc: messagebox.showerror("Detay", f"Liste alınamadı:\n{e}", parent=win))
                except Exception:
                    pass
        Thread(target=worker, daemon=True).start()

    def _query_order_list(self, key, value, st, en):
        start = st.strftime("%Y-%m-%d")
        end = (en + timedelta(days=1)).strftime("%Y-%m-%d")
        conn = self._get_conn()
        cur = conn.cursor()
        try:
            try:
                cur.execute("SET TRANSACTION ISOLATION LEVEL READ UNCOMMITTED")
            except Exception:
                pass
            sip_cols = self._columns(cur, "SIPARISLER")
            det_cols = self._columns(cur, "SIPAYRINTI")
            dtexpr = _date_expr(sip_cols, "s")
            musteri = _text_expr(sip_cols, ("MUSTERI", "MUSTERIADI", "CARIADI"), "s", "''")
            model = _text_expr(sip_cols, ("MODEL",), "s", "''")
            renk = _text_expr(sip_cols, ("RENK", "RENK2"), "s", "''")
            adet = _num_expr(sip_cols, ("KAPAKADET", "ADET"), "s")
            m2 = _num_expr(sip_cols, ("TOPLAMM2", "M2"), "s")
            not_cancelled = "(s.IPTAL IS NULL OR LTRIM(RTRIM(CAST(ISNULL(s.IPTAL,'') AS NVARCHAR(20))))='')"
            common = f"{not_cancelled} AND {dtexpr} >= ? AND {dtexpr} < ?"
            params: list[Any] = [start, end]
            joins = ""
            where_extra = ""

            if key == "customers":
                where_extra = f" AND {musteri} = ?"
                params.append(value)
            elif key == "models" and {"SIPARISNO", "MODEL"}.issubset({c.upper() for c in det_cols}):
                joins = " INNER JOIN SIPAYRINTI d WITH (NOLOCK) ON LTRIM(RTRIM(CAST(d.SIPARISNO AS NVARCHAR(100)))) = LTRIM(RTRIM(CAST(s.SIPARISNO AS NVARCHAR(100))))"
                d_model = _text_expr(det_cols, ("MODEL",), "d", "''")
                where_extra = f" AND {d_model} = ?"
                params.append(value)
            elif key == "models":
                where_extra = f" AND {model} = ?"
                params.append(value)
            elif key == "colors" and {"SIPARISNO", "RENK"}.issubset({c.upper() for c in det_cols}):
                joins = " INNER JOIN SIPAYRINTI d WITH (NOLOCK) ON LTRIM(RTRIM(CAST(d.SIPARISNO AS NVARCHAR(100)))) = LTRIM(RTRIM(CAST(s.SIPARISNO AS NVARCHAR(100))))"
                d_renk = _text_expr(det_cols, ("RENK", "RENK2"), "d", "''")
                where_extra = f" AND {d_renk} = ?"
                params.append(value)
            elif key == "colors":
                where_extra = f" AND {renk} = ?"
                params.append(value)
            elif key == "delivery":
                teslim = _text_expr(sip_cols, ("TESLIMSEKLI", "TESLIMAT", "KARGO"), "s", "''")
                where_extra = f" AND {teslim} = ?"
                params.append(value)
            elif key == "extra":
                expr_map = {
                    "Kargo Ücreti": _num_expr(sip_cols, ("KARGOFIYATI", "KARGO_FIYATI", "KARGO"), "s"),
                    "Acil Ücreti": _num_expr(sip_cols, ("ACILFIYATI", "ACIL_FIYATI"), "s"),
                    "Kapak Farkı": _num_expr(sip_cols, ("KAPAKTOPLAMI", "M2KAPAKFARKI", "KAPAK_FARKI"), "s"),
                    "DDS": _num_expr(sip_cols, ("DDS",), "s"),
                    "İskonto TL": _num_expr(sip_cols, ("ISKONTO_TL", "ISKONTOTL"), "s"),
                }
                expr = expr_map.get(value)
                if expr:
                    where_extra = f" AND {expr} <> 0"
            elif key == "monthly":
                where_extra = f" AND CONVERT(VARCHAR(7), {dtexpr}, 120) = ?"
                params.append(value)

            cur.execute(f"""
                SELECT DISTINCT TOP 5000 s.SIPARISNO, {musteri} AS MUSTERI, {model} AS MODEL, {renk} AS RENK,
                       {adet} AS ADET, {m2} AS M2, {dtexpr} AS TARIH
                FROM SIPARISLER s WITH (NOLOCK)
                {joins}
                WHERE {common} {where_extra}
                ORDER BY TARIH DESC
            """, params)
            return cur.fetchall()
        finally:
            try:
                cur.close()
            except Exception:
                pass

    def _fill_order_list(self, tree, footer, rows):
        tree.delete(*tree.get_children())
        total_m2 = 0.0
        for r in rows:
            try:
                m2v = float(r[5] or 0)
            except Exception:
                m2v = 0.0
            total_m2 += m2v
            vals = (r[0] or "", r[1] or "", r[2] or "", r[3] or "", _fmt_int(r[4]), _fmt_num(m2v), _fmt_date(r[6]))
            tree.insert("", "end", values=vals, tags=("even" if len(tree.get_children()) % 2 == 0 else "odd",))
        footer.config(text=f"Toplam {len(rows)} sipariş | {_fmt_num(total_m2)} m² — sipariş içeriği için çift tıkla")

    def _open_items_from_tree(self, tree, parent):
        sel = tree.selection()
        if not sel:
            return
        vals = tree.item(sel[0], "values")
        if not vals:
            return
        self._open_siparis_items_window(vals[0], vals[1] if len(vals) > 1 else "", parent=parent)

    def _open_siparis_items_window(self, siparis_no, musteri="", parent=None):
        if not siparis_no:
            return
        detail_win = tk.Toplevel(parent or self)
        # Flash fix: sipariş içeriği popup'ı görünmeden önce hazırlanır.
        try:
            detail_win.withdraw()
        except Exception:
            pass
        detail_win.title(f"SİPARİŞ İÇERİĞİ - {siparis_no}")
        detail_win.geometry("1100x620")
        header = tk.Frame(detail_win, bg="#334155", height=60)
        header.pack(fill="x")
        tk.Label(header, text=f"Sipariş No: {siparis_no}", font=("Segoe UI", 15, "bold"), fg="white", bg="#334155").pack(side="left", padx=18)
        tk.Label(header, text=f"Müşteri: {musteri or ''}", font=("Segoe UI", 12), fg="#cbd5e1", bg="#334155").pack(side="left", padx=18)
        box = tk.Frame(detail_win)
        box.pack(fill="both", expand=True, padx=10, pady=10)
        cols = ("MODEL", "RENK", "BOY", "EN", "ADET", "M2", "ACIKLAMA")
        tree = ttk.Treeview(box, columns=cols, show="headings")
        vsb = ttk.Scrollbar(box, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=vsb.set)
        for col, text, width in zip(cols, ["Model", "Renk", "Boy", "En", "Adet", "M²", "Açıklama"], [220, 220, 80, 80, 80, 100, 260]):
            tree.heading(col, text=text)
            tree.column(col, width=width, anchor="e" if col == "M2" else ("center" if col in ("BOY", "EN", "ADET") else "w"))
        tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        footer = tk.Label(detail_win, text="Yükleniyor...", bg="#f1f5f9", fg="#334155", font=("Segoe UI", 10, "bold"))
        footer.pack(fill="x")

        # Flash fix: tüm widget'lar kurulduktan sonra tek seferde göster.
        try:
            detail_win.update_idletasks()
            detail_win.deiconify()
            detail_win.lift()
        except Exception:
            pass

        def worker():
            try:
                rows = self._query_items(siparis_no)
                detail_win.after(0, lambda: self._fill_items(tree, footer, rows))
            except Exception as exc:
                detail_win.after(0, lambda e=exc: messagebox.showerror("Sipariş İçeriği", f"İçerik alınamadı:\n{e}", parent=detail_win))
        Thread(target=worker, daemon=True).start()

    def _query_items(self, siparis_no):
        conn = self._get_conn()
        cur = conn.cursor()
        try:
            det_cols = self._columns(cur, "SIPAYRINTI")
            if not det_cols:
                return []
            def col(name, fallback="CAST('' AS NVARCHAR(255))"):
                c = _find(det_cols, name)
                return _q(c) if c else fallback
            aciklama = col("ACIKLAMA", "CAST('' AS NVARCHAR(255))")
            siparis_no_raw = str(siparis_no or "").strip()
            siparis_no_digits = "".join(ch for ch in siparis_no_raw if ch.isdigit())
            siparisno_col = col('SIPARISNO')
            siparisno_expr = f"LTRIM(RTRIM(CAST({siparisno_col} AS NVARCHAR(100))))"
            cur.execute(f"""
                SELECT {col('MODEL')}, {col('RENK')}, {col('BOY', '0')}, {col('EN', '0')},
                       {col('ADET', '0')}, {col('M2', '0')}, {aciklama}
                FROM SIPAYRINTI WITH (NOLOCK)
                WHERE {siparisno_expr} = ?
                   OR (? <> '' AND {siparisno_expr} = ?)
            """, (siparis_no_raw, siparis_no_digits, siparis_no_digits))
            return cur.fetchall()
        finally:
            try:
                cur.close()
            except Exception:
                pass

    def _fill_items(self, tree, footer, rows):
        tree.delete(*tree.get_children())
        total_adet = 0
        total_m2 = 0.0
        for r in rows:
            try:
                adet = int(float(r[4] or 0))
            except Exception:
                adet = 0
            try:
                m2 = float(r[5] or 0)
            except Exception:
                m2 = 0.0
            total_adet += adet
            total_m2 += m2
            tree.insert("", "end", values=(r[0] or "", r[1] or "", r[2] or "", r[3] or "", adet, _fmt_num(m2), r[6] or ""), tags=("even" if len(tree.get_children()) % 2 == 0 else "odd",))
        footer.config(text=f"TOPLAM: {total_adet} ADET | {_fmt_num(total_m2)} m²")
