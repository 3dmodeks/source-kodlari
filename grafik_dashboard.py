from __future__ import annotations
# ui/grafik_dashboard.py
# MODEKS — Üretim Akışı Grafik Paneli
# Tarih aralığında satış/CNC/etiket/membran/paket/teslim aşamalarını
# yatay bar chart olarak gösterir. Bağımlılık: sadece Tkinter + pyodbc.
# 2026-04-27 FIX:
#   - Onay Bekleyen sorgusu güçlendirildi.
#   - Onay bekleyen tarih aralığında 0 ise genel bekleyen fallback eklendi.
#   - Grafik satırları sabitlendi, canvas scrollbar eklendi; iç içe girme düzeltildi.
#   - Canvas kapanış/mouse wheel güvenliği eklendi.

import tkinter as tk
from tkinter import ttk, messagebox
from datetime import datetime, timedelta
from threading import Thread
import logging
import time

logger = logging.getLogger("grafik_dashboard")

try:
    from core.dashboard_shared_cache import get_dashboard_cache, set_dashboard_cache
except Exception:
    get_dashboard_cache = None
    set_dashboard_cache = None

try:
    from ui.date_widgets import create_tr_date_widget
except Exception:
    create_tr_date_widget = None

from ui.report_exporter import export_report_excel, export_report_pdf, print_report_pdf


# ── Ortak SQL ifadeleri ─────────────────────────────────────────────
TOTAL_M2_EXPR = "ISNULL(TOPLAMM2, ISNULL(M2, 0))"
TOTAL_ADET_EXPR = "ISNULL(KAPAKADET, ISNULL(ADET, 0))"

ONAY_TEXT_EXPR = "UPPER(LTRIM(RTRIM(CAST(ISNULL(ONAY,'') AS NVARCHAR(50)))))"
ONAY_APPROVED_SQL = "'ONAYLANDI', 'TAMAM', 'ONAY', '1', 'EVET', 'TRUE', 'OK'"

SIPARIS_TARIH_EXPR = (
    "COALESCE("
    "SIPARISTARIHI_Tarih, "
    "TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL(SIPARISTARIHI,'') AS NVARCHAR(50)))), ''), 104), "
    "TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL(SIPARISTARIHI,'') AS NVARCHAR(50)))), ''), 120), "
    "TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL(SIPARISTARIHI,'') AS NVARCHAR(50)))), ''), 103)"
    ")"
)

ONAY_DATE_EXPR = (
    "COALESCE("
    "ONAY_DT, "
    "TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL(ONAYTARIHI,'') AS NVARCHAR(50)))), ''), 104), "
    "TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL(ONAYTARIHI,'') AS NVARCHAR(50)))), ''), 120), "
    "TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL(ONAYTARIHI,'') AS NVARCHAR(50)))), ''), 103)"
    ")"
)

ONAY_VAR_EXPR = (
    "("
    f"{ONAY_TEXT_EXPR} IN ({ONAY_APPROVED_SQL}) "
    f"OR {ONAY_DATE_EXPR} IS NOT NULL"
    ")"
)

ONAY_BEKLEYEN_EXPR = (
    "("
    f"{ONAY_TEXT_EXPR} NOT IN ({ONAY_APPROVED_SQL}) "
    f"AND {ONAY_DATE_EXPR} IS NULL"
    ")"
)

ONAY_EFFECTIVE_DATE_EXPR = (
    "COALESCE("
    f"{ONAY_DATE_EXPR}, "
    f"CASE WHEN {ONAY_TEXT_EXPR} IN ({ONAY_APPROVED_SQL}) "
    f"THEN {SIPARIS_TARIH_EXPR} END"
    ")"
)

NON_CANCELLED = "(IPTAL IS NULL OR IPTAL = '' OR LTRIM(RTRIM(IPTAL)) = '')"
WAITING_DATA_START_DATE = "2026-01-01"


# ── Renk paleti ─────────────────────────────────────────────────────
COLORS = {
    "bg":          "#0b1220",
    "surface":     "#0f172a",
    "panel":       "#111827",
    "panel_light": "#1e293b",
    "panel_soft":  "#172033",
    "border":      "#2f3e55",
    "border_soft": "#253247",
    "text":        "#f8fafc",
    "text_dim":    "#a7b4c8",
    "muted":       "#708096",
    "accent":      "#38bdf8",
    "success":     "#22c55e",
    "danger":      "#ef4444",
}

# Her kategori için (etiket, yapılan_renk, bekleyen_renk)
CATEGORIES = [
    ("SATIŞ",   "Gelen (Onaylanan)",   "Onay Bekleyen",      "#14b8a6", "#6ee7b7"),
    ("CNC",     "Kesilen",             "Kesilecek",          "#3b82f6", "#93c5fd"),
    ("ETİKET",  "Etiket/Palet Yapılan","Etiket Bekleyen",    "#8b5cf6", "#c4b5fd"),
    ("MEMBRAN", "Membran Basılan",     "Membran Bekleyen",   "#64748b", "#cbd5e1"),
    ("PAKET",   "Paketlenen",          "Paket Bekleyen",     "#06b6d4", "#67e8f9"),
    ("TESLİM",  "Sevk/Teslim Edilen",  "Teslim Edilmeyen",   "#22c55e", "#f87171"),
]


def _format_number(value, decimals=2):
    try:
        v = float(value or 0)
    except Exception:
        v = 0.0
    s = f"{v:,.{decimals}f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def _format_int(value):
    try:
        v = int(round(float(value or 0)))
    except Exception:
        v = 0
    return f"{v:,}".replace(",", ".")


def _format_adet_per_m2(adet, m2):
    try:
        m2_v = float(m2 or 0)
        adet_v = float(adet or 0)
        if m2_v <= 0:
            return "0,000"
        return _format_number(adet_v / m2_v, 3)
    except Exception:
        return "0,000"


def _metric_summary(m2, kapak, siparis):
    return (
        f"{_format_number(m2)} m² • "
        f"{_format_int(siparis)} sipariş • "
        f"{_format_int(kapak)} kapak • "
        f"{_format_adet_per_m2(kapak, m2)} adet/m²"
    )


class GrafikDashboard(tk.Toplevel):
    """Üretim akışı yatay bar chart paneli."""

    _mds_has_own_close = True  # FormManager fazladan kapat butonu eklemesin

    # Sınıf düzeyi sonuç cache: {(st,en): (timestamp, data)}
    _result_cache: dict = {}
    _CACHE_TTL: int = 300  # 5 dakika
    _CACHE_VERSION: str = "v4_range_scoped_waiting"

    def __init__(self, parent, db_manager):
        super().__init__(parent)
        # Flash fix: Toplevel önce gizli hazırlanır; arayüz kurulduktan sonra tek seferde gösterilir.
        try:
            self.withdraw()
        except Exception:
            pass
        self.parent = parent
        self.db_manager = db_manager
        self.title("📊 MODEKS — Üretim Akışı Grafiği")
        self.configure(bg=COLORS["bg"])
        self.minsize(960, 640)
        try:
            self.geometry("1280x800+0+0")
        except Exception:
            pass

        self._is_closing = False
        self._refresh_after_id = None
        self._refresh_token = 0
        self._data = None  # son çekilen veri (dict)
        self._data_loading = False
        self._mousewheel_bound = False
        self._suspend_date_auto_refresh = False
        self._tooltip_seq = 0
        self._detail_tooltips = {}
        self._summary_tooltips = {}
        self._hover_speak_after_id = None
        self._hover_speak_key = ""
        self._last_hover_spoken_key = ""
        self._last_hover_spoken_at = 0.0

        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self._build_ui()
        self._bind_date_auto_refresh()
        self.after(10, self._show_smooth_open)
        self.after(260, self._set_this_month)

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
                self.geometry(f"{max(sw, 960)}x{max(sh, 640)}+0+0")
        except Exception:
            try:
                self.geometry("1280x800+0+0")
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

    # ------------------------------------------------------------------
    # UI
    # ------------------------------------------------------------------
    def _build_ui(self):
        s = ttk.Style(self)
        try:
            s.theme_use("clam")
        except Exception:
            pass
        s.configure(
            "Loading.Horizontal.TProgressbar",
            troughcolor=COLORS["panel_light"], background=COLORS["accent"],
            thickness=8,
        )
        s.configure(
            "Grafik.Vertical.TScrollbar",
            troughcolor=COLORS["surface"], background=COLORS["border"],
            bordercolor=COLORS["surface"], arrowcolor=COLORS["text_dim"],
            lightcolor=COLORS["border"], darkcolor=COLORS["border"],
        )
        # Header
        hdr = tk.Frame(self, bg=COLORS["surface"], height=68,
                       highlightthickness=1, highlightbackground=COLORS["border_soft"])
        hdr.pack(fill="x")
        hdr.pack_propagate(False)

        title_wrap = tk.Frame(hdr, bg=COLORS["surface"])
        title_wrap.pack(side="left", padx=20, pady=10)

        tk.Label(
            title_wrap, text="ÜRETİM AKIŞI",
            font=("Segoe UI", 17, "bold"),
            bg=COLORS["surface"], fg=COLORS["text"], anchor="w",
        ).pack(anchor="w")

        tk.Button(
            hdr, text="✕  Kapat", font=("Segoe UI", 9, "bold"),
            bg=COLORS["danger"], fg="white", relief="flat", padx=14, pady=7,
            activebackground="#dc2626", activeforeground="white",
            cursor="hand2", command=self._on_close,
        ).pack(side="right", padx=16, pady=15)
        tk.Label(
            hdr, text="CANLI PANEL", font=("Segoe UI", 8, "bold"),
            bg=COLORS["panel_light"], fg=COLORS["accent"],
            padx=12, pady=5,
        ).pack(side="right", padx=(0, 4), pady=18)

        # Kontrol paneli
        ctrl = tk.Frame(self, bg=COLORS["bg"], pady=12)
        ctrl.pack(fill="x", padx=20)

        tk.Label(ctrl, text="Başlangıç:", font=("Segoe UI", 10),
                 bg=COLORS["bg"], fg=COLORS["text_dim"]).pack(side="left", padx=(0, 6))

        self.start_cal = self._build_date_widget(ctrl)
        self.start_cal.pack(side="left", padx=(0, 12))

        tk.Label(ctrl, text="Bitiş:", font=("Segoe UI", 10),
                 bg=COLORS["bg"], fg=COLORS["text_dim"]).pack(side="left", padx=(0, 6))

        self.end_cal = self._build_date_widget(ctrl)
        self.end_cal.pack(side="left", padx=(0, 12))

        def _qbtn(label, cmd, color="#334155"):
            return tk.Button(
                ctrl, text=label, font=("Segoe UI", 9, "bold"),
                bg=color, fg="white", relief="flat", padx=12, pady=7,
                activebackground=color, activeforeground="white",
                cursor="hand2", command=cmd,
            )

        _qbtn("Bugün",     self._set_today,       "#1d4ed8").pack(side="left", padx=2)
        _qbtn("Bu Hafta",  self._set_this_week,   "#2563eb").pack(side="left", padx=2)
        _qbtn("Bu Ay",     self._set_this_month,  "#0ea5e9").pack(side="left", padx=2)
        _qbtn("Geçen Ay",  self._set_last_month,  "#475569").pack(side="left", padx=2)
        _qbtn("Bu Yıl",    self._set_this_year,   "#334155").pack(side="left", padx=2)

        tk.Button(
            ctrl, text="↻  Yenile", font=("Segoe UI", 10, "bold"),
            bg="#059669", fg="white", relief="flat", padx=18, pady=7,
            activebackground="#047857", activeforeground="white",
            cursor="hand2", command=self._refresh,
        ).pack(side="right", padx=(8, 0))

        for txt, bg, cmd in [
            ("Yazdır", "#334155", self._print_report),
            ("PDF", "#b91c1c", self._export_report_pdf),
            ("Excel", "#15803d", self._export_report_excel),
        ]:
            tk.Button(
                ctrl, text=txt, font=("Segoe UI", 9, "bold"),
                bg=bg, fg="white", relief="flat", padx=12, pady=7,
                activebackground=bg, activeforeground="white",
                cursor="hand2", command=cmd,
            ).pack(side="right", padx=3)

        self.status_var = tk.StringVar(value="Hazır")
        tk.Label(
            ctrl, textvariable=self.status_var, font=("Segoe UI", 9),
            bg=COLORS["bg"], fg=COLORS["accent"],
        ).pack(side="right", padx=10)

        self._pbar = ttk.Progressbar(
            ctrl, mode="indeterminate", length=160, style="Loading.Horizontal.TProgressbar"
        )
        self._pbar.pack(side="right", padx=(0, 6))
        self._pbar.pack_forget()  # başlangıçta gizli
        self._timer_id_g: str | None = None
        self._timer_start_g: float = 0.0

        # Bilgi etiketi
        self.range_label = tk.Label(
            self, text="Aralık: --",
            font=("Segoe UI", 10, "bold"),
            bg=COLORS["bg"], fg=COLORS["text_dim"], anchor="w",
        )
        self.range_label.pack(fill="x", padx=22, pady=(4, 8))

        self._build_kpi_summary()
        self._build_stage_summary_chart()

        # Canvas (grafik) — scrollbar eklendi, satırlar artık sıkışmaz
        canvas_wrap = tk.Frame(self, bg=COLORS["bg"])
        canvas_wrap.pack(fill="both", expand=True, padx=20, pady=(0, 12))

        self.canvas = tk.Canvas(
            canvas_wrap, bg=COLORS["surface"],
            highlightthickness=1, highlightbackground=COLORS["border_soft"],
            yscrollincrement=24,
        )
        self.canvas_vsb = ttk.Scrollbar(
            canvas_wrap, orient="vertical", command=self.canvas.yview,
            style="Grafik.Vertical.TScrollbar"
        )
        self.canvas.configure(yscrollcommand=self.canvas_vsb.set)
        self.canvas_vsb.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda e: self._render())
        self.canvas.bind("<Enter>", self._bind_canvas_wheel, add="+")
        self.canvas.bind("<Leave>", self._unbind_canvas_wheel, add="+")
        self.canvas.bind("<Motion>", lambda e: self._on_tooltip_motion(e, "detail"))
        self.canvas.bind("<Leave>", lambda e: self._hide_tooltip(self.canvas), add="+")
        self.bind("<Destroy>", self._on_destroy, add="+")

        # Footer / özet
        self.summary_var = tk.StringVar(
            value="m² değerine göre çizilmiştir. Dolu bar yapılan/tamamlanan, çizgili bar bekleyen iş yükünü gösterir."
        )
        tk.Label(
            self, textvariable=self.summary_var, font=("Segoe UI", 9),
            bg=COLORS["bg"], fg=COLORS["text_dim"], anchor="w",
        ).pack(fill="x", padx=20, pady=(0, 12))

    def _build_kpi_summary(self):
        self.kpi_frame = tk.Frame(self, bg=COLORS["bg"])
        self.kpi_frame.pack(fill="x", padx=20, pady=(0, 12))
        self.kpi_cards = {}

        specs = [
            ("done_m2", "SEÇİLİ SİPARİŞ m²", "0,00 m²", COLORS["success"]),
            ("wait_m2", "AŞAMA BEKLEYEN m²", "0,00 m²", "#f59e0b"),
            ("orders", "SİPARİŞ ADEDİ", "0", COLORS["accent"]),
            ("bottleneck", "EN YOĞUN BEKLEYEN", "-", "#f87171"),
        ]
        for idx, (key, title, value, accent) in enumerate(specs):
            card = tk.Frame(
                self.kpi_frame, bg=COLORS["panel_soft"],
                highlightthickness=1, highlightbackground=COLORS["border_soft"],
                height=78,
            )
            card.grid(row=0, column=idx, sticky="ew", padx=(0 if idx == 0 else 8, 0))
            card.grid_propagate(False)
            self.kpi_frame.grid_columnconfigure(idx, weight=1, uniform="kpi")

            tk.Frame(card, bg=accent, width=4).pack(side="left", fill="y")
            content = tk.Frame(card, bg=COLORS["panel_soft"])
            content.pack(side="left", fill="both", expand=True, padx=14, pady=10)

            tk.Label(
                content, text=title, font=("Segoe UI", 8, "bold"),
                bg=COLORS["panel_soft"], fg=COLORS["muted"], anchor="w",
            ).pack(anchor="w")
            value_lbl = tk.Label(
                content, text=value, font=("Segoe UI", 16, "bold"),
                bg=COLORS["panel_soft"], fg=COLORS["text"], anchor="w",
            )
            value_lbl.pack(anchor="w", pady=(4, 0))
            meta_lbl = tk.Label(
                content, text="Veri bekleniyor", font=("Segoe UI", 8),
                bg=COLORS["panel_soft"], fg=COLORS["text_dim"], anchor="w",
            )
            meta_lbl.pack(anchor="w", pady=(2, 0))
            self.kpi_cards[key] = (value_lbl, meta_lbl)

    def _build_stage_summary_chart(self):
        self.stage_chart = tk.Canvas(
            self, height=170, bg=COLORS["surface"],
            highlightthickness=1, highlightbackground=COLORS["border_soft"],
        )
        self.stage_chart.pack(fill="x", padx=20, pady=(0, 12))
        self.stage_chart.bind("<Configure>", lambda e: self._render_stage_summary_chart())
        self.stage_chart.bind("<Motion>", lambda e: self._on_tooltip_motion(e, "summary"))
        self.stage_chart.bind("<Leave>", lambda e: self._hide_tooltip(self.stage_chart))

    def _render_stage_summary_chart(self):
        c = getattr(self, "stage_chart", None)
        if c is None:
            return
        try:
            c.delete("all")
            self._summary_tooltips = {}
            W = max(int(c.winfo_width()), 600)
            H = max(int(c.winfo_height()), 150)
        except Exception:
            return

        c.create_rectangle(0, 0, W, H, fill=COLORS["surface"], outline=COLORS["border_soft"])
        c.create_text(
            18, 16, anchor="w",
            text="Aşama Bazlı m² Karşılaştırması",
            fill=COLORS["text"], font=("Segoe UI", 11, "bold"),
        )
        c.create_rectangle(W - 220, 15, W - 208, 27, fill=COLORS["success"], outline="")
        c.create_text(W - 202, 21, anchor="w", text="Tamamlanan", fill=COLORS["text_dim"], font=("Segoe UI", 8, "bold"))
        c.create_rectangle(W - 106, 15, W - 94, 27, fill="#f59e0b", outline="")
        c.create_text(W - 88, 21, anchor="w", text="Bekleyen", fill=COLORS["text_dim"], font=("Segoe UI", 8, "bold"))

        if not self._data:
            c.create_text(
                W // 2, H // 2 + 12, anchor="center",
                text="Özet grafik için veri bekleniyor",
                fill=COLORS["text_dim"], font=("Segoe UI", 10, "bold"),
            )
            return

        done = self._data.get("done", {})
        wait = self._data.get("wait", {})
        values = []
        for cat_key, *_rest in CATEGORIES:
            values.append(float((done.get(cat_key, (0.0,))[0]) or 0))
            values.append(float((wait.get(cat_key, (0.0,))[0]) or 0))
        max_value = max(values) if values else 0.0
        if max_value <= 0:
            max_value = 1.0

        chart_left = 42
        chart_right = 24
        chart_top = 44
        chart_bottom = 34
        baseline = H - chart_bottom
        plot_h = max(40, baseline - chart_top)
        plot_w = max(100, W - chart_left - chart_right)

        for i in range(4):
            y = baseline - int(plot_h * i / 3)
            c.create_line(chart_left, y, W - chart_right, y, fill=COLORS["border_soft"])

        group_w = plot_w / max(1, len(CATEGORIES))
        bar_w = max(10, min(22, int(group_w * 0.20)))
        for idx, (cat_key, _done_label, _wait_label, done_color, _wait_color) in enumerate(CATEGORIES):
            d_m2, d_kapak, d_sip = done.get(cat_key, (0.0, 0, 0))
            w_m2, w_kapak, w_sip = wait.get(cat_key, (0.0, 0, 0))
            d_m2 = float(d_m2 or 0)
            w_m2 = float(w_m2 or 0)
            cx = chart_left + group_w * idx + group_w / 2
            d_h = int((d_m2 / max_value) * plot_h)
            w_h = int((w_m2 / max_value) * plot_h)

            done_x0 = int(cx - bar_w - 3)
            wait_x0 = int(cx + 3)
            done_tag = self._register_tooltip(
                self._summary_tooltips,
                f"{cat_key} - Tamamlanan\n"
                f"{_metric_summary(d_m2, d_kapak, d_sip)}\n"
                f"Grafik ölçeği: maks {_format_number(max_value)} m²"
            )
            wait_tag = self._register_tooltip(
                self._summary_tooltips,
                f"{cat_key} - Bekleyen\n"
                f"{_metric_summary(w_m2, w_kapak, w_sip)}\n"
                f"Grafik ölçeği: maks {_format_number(max_value)} m²"
            )
            c.create_rectangle(done_x0, baseline - d_h, done_x0 + bar_w, baseline,
                               fill=done_color, outline="", tags=(done_tag,))
            c.create_rectangle(wait_x0, baseline - w_h, wait_x0 + bar_w, baseline,
                               fill="#f59e0b", outline="", tags=(wait_tag,))

            if W >= 1050 and d_h > 20:
                c.create_text(done_x0 + bar_w // 2, baseline - d_h - 8, anchor="center",
                              text=_format_number(d_m2, 0), fill=COLORS["text_dim"], font=("Segoe UI", 7, "bold"))
            if W >= 1050 and w_h > 20:
                c.create_text(wait_x0 + bar_w // 2, baseline - w_h - 8, anchor="center",
                              text=_format_number(w_m2, 0), fill=COLORS["text_dim"], font=("Segoe UI", 7, "bold"))

            c.create_text(cx, H - 14, anchor="center",
                          text=cat_key, fill=COLORS["text_dim"], font=("Segoe UI", 8, "bold"))

    def _register_tooltip(self, store, text):
        self._tooltip_seq += 1
        tag = f"tip_{self._tooltip_seq}"
        store[tag] = text
        return tag

    def _tooltip_store_for(self, kind):
        return self._summary_tooltips if kind == "summary" else self._detail_tooltips

    def _on_tooltip_motion(self, event, kind):
        canvas = event.widget
        store = self._tooltip_store_for(kind)
        text = None
        tip_key = ""
        try:
            current = canvas.find_withtag("current")
            if current:
                for tag in canvas.gettags(current[0]):
                    if tag in store:
                        text = store[tag]
                        tip_key = f"{kind}:{tag}"
                        break
        except Exception:
            text = None

        if not text:
            self._hide_tooltip(canvas)
            self._cancel_hover_speech()
            return
        self._show_canvas_tooltip(canvas, event.x, event.y, text)
        self._schedule_hover_speech(tip_key, text)

    def _hide_tooltip(self, canvas):
        try:
            canvas.delete("__tooltip")
        except Exception:
            pass
        self._cancel_hover_speech()

    def _cancel_hover_speech(self):
        self._hover_speak_key = ""
        if self._hover_speak_after_id is not None:
            try:
                self.after_cancel(self._hover_speak_after_id)
            except Exception:
                pass
            self._hover_speak_after_id = None

    def _schedule_hover_speech(self, tip_key, text):
        if not tip_key or not text:
            self._cancel_hover_speech()
            return
        if tip_key == self._hover_speak_key and self._hover_speak_after_id is not None:
            return
        if tip_key == self._last_hover_spoken_key and time.monotonic() - self._last_hover_spoken_at < 7.0:
            return
        self._cancel_hover_speech()
        self._hover_speak_key = tip_key

        def _run(expected_key=tip_key, speech_text=text):
            self._hover_speak_after_id = None
            if expected_key != self._hover_speak_key:
                return
            if expected_key == self._last_hover_spoken_key and time.monotonic() - self._last_hover_spoken_at < 7.0:
                return
            self._last_hover_spoken_key = expected_key
            self._last_hover_spoken_at = time.monotonic()
            self._speak_hover_text(speech_text)

        try:
            self._hover_speak_after_id = self.after(650, _run)
        except Exception:
            pass

    def _clean_hover_speech_text(self, text):
        replacements = {
            "\n": ". ",
            "•": ", ",
            "m²": "metrekare",
            "m2": "metrekare",
            "/": " bölü ",
            "%": "yüzde ",
            "-": " ",
        }
        s = str(text or "")
        for old, new in replacements.items():
            s = s.replace(old, new)
        return " ".join(s.split())

    def _speak_hover_text(self, text):
        speech = self._clean_hover_speech_text(text)
        if not speech:
            return
        try:
            from ui.main_app import _mds_speak_text_turkish
            _mds_speak_text_turkish(speech, beep=False, stop_music=False, blocking=False)
        except Exception as exc:
            logger.debug("Grafik hover sesi okunamadı: %s", exc)

    def _show_canvas_tooltip(self, canvas, event_x, event_y, text):
        try:
            canvas.delete("__tooltip")
            x = canvas.canvasx(event_x) + 16
            y = canvas.canvasy(event_y) + 16
            view_x0 = canvas.canvasx(0)
            view_y0 = canvas.canvasy(0)
            view_x1 = canvas.canvasx(max(1, canvas.winfo_width()))
            view_y1 = canvas.canvasy(max(1, canvas.winfo_height()))
            text_id = canvas.create_text(
                x + 10, y + 8, anchor="nw", text=text,
                fill=COLORS["text"], font=("Segoe UI", 9, "bold"),
                tags=("__tooltip",),
            )
            bbox = canvas.bbox(text_id)
            if not bbox:
                return
            pad_x, pad_y = 10, 8
            x0, y0, x1, y1 = bbox[0] - pad_x, bbox[1] - pad_y, bbox[2] + pad_x, bbox[3] + pad_y
            dx = 0
            dy = 0
            if x1 > view_x1 - 8:
                dx = (view_x1 - 8) - x1
            if y1 > view_y1 - 8:
                dy = (view_y1 - 8) - y1
            if x0 + dx < view_x0 + 8:
                dx = (view_x0 + 8) - x0
            if y0 + dy < view_y0 + 8:
                dy = (view_y0 + 8) - y0
            if dx or dy:
                canvas.move(text_id, dx, dy)
                bbox = canvas.bbox(text_id)
                x0, y0, x1, y1 = bbox[0] - pad_x, bbox[1] - pad_y, bbox[2] + pad_x, bbox[3] + pad_y
            rect_id = canvas.create_rectangle(
                x0, y0, x1, y1,
                fill="#020617", outline=COLORS["accent"], width=1,
                tags=("__tooltip",),
            )
            canvas.tag_lower(rect_id, text_id)
            canvas.tag_raise(text_id)
        except Exception:
            pass

    def _flow_metrics(self):
        if not self._data:
            return None
        done = self._data.get("done", {})
        wait = self._data.get("wait", {})
        range_total = self._data.get("range_total")
        if range_total:
            order_m2, order_kapak, order_count = range_total
        else:
            order_m2, order_kapak, order_count = done.get("SATIŞ", (0.0, 0, 0))
        total_wait_m2 = 0.0
        bottleneck = ("-", 0.0, 0, 0)
        wait_breakdown = []

        for cat_key, *_rest in CATEGORIES:
            w_m2, w_kapak, w_sip = wait.get(cat_key, (0.0, 0, 0))
            total_wait_m2 += float(w_m2 or 0)
            if float(w_m2 or 0) > 0:
                wait_breakdown.append((cat_key, float(w_m2 or 0), int(w_kapak or 0), int(w_sip or 0)))
            if float(w_m2 or 0) > bottleneck[1]:
                bottleneck = (cat_key, float(w_m2 or 0), int(w_kapak or 0), int(w_sip or 0))
        wait_breakdown.sort(key=lambda item: item[1], reverse=True)

        return {
            "order_m2": float(order_m2 or 0),
            "order_kapak": int(order_kapak or 0),
            "order_count": int(order_count or 0),
            "total_wait_m2": total_wait_m2,
            "wait_breakdown": wait_breakdown,
            "bottleneck": bottleneck,
        }

    def _update_kpi_summary(self):
        cards = getattr(self, "kpi_cards", {})
        if not cards:
            return
        metrics = self._flow_metrics()
        if not metrics:
            for value_lbl, meta_lbl in cards.values():
                value_lbl.config(text="-")
                meta_lbl.config(text="Veri bekleniyor")
            return

        order_m2 = metrics["order_m2"]
        order_kapak = metrics["order_kapak"]
        order_count = metrics["order_count"]
        wait_m2 = metrics["total_wait_m2"]
        wait_breakdown = metrics.get("wait_breakdown", [])
        bottleneck_name, bottleneck_m2, bottleneck_kapak, bottleneck_sip = metrics["bottleneck"]

        cards["done_m2"][0].config(text=f"{_format_number(order_m2)} m²")
        cards["done_m2"][1].config(
            text=f"{_format_int(order_count)} sipariş • {_format_int(order_kapak)} kapak • {_format_adet_per_m2(order_kapak, order_m2)} adet/m²"
        )

        cards["wait_m2"][0].config(text=f"{_format_number(wait_m2)} m²")
        if wait_breakdown:
            top_wait = " • ".join(
                f"{name}: {_format_number(m2)} m²/{_format_int(sip)} sip/{_format_int(kapak)} kapak"
                for name, m2, kapak, sip in wait_breakdown[:2]
            )
            cards["wait_m2"][1].config(text=f"Aşamalar: {top_wait}")
        else:
            cards["wait_m2"][1].config(text="Seçili aralıkta bekleyen iş yok")

        cards["orders"][0].config(text=_format_int(order_count))
        cards["orders"][1].config(text="Seçili aralıktaki tekil sipariş kaydı")

        cards["bottleneck"][0].config(text=bottleneck_name if bottleneck_m2 > 0 else "Yok")
        cards["bottleneck"][1].config(
            text=_metric_summary(bottleneck_m2, bottleneck_kapak, bottleneck_sip)
            if bottleneck_m2 > 0 else "Bekleyen iş yükü görünmüyor"
        )

    def _build_date_widget(self, parent):
        if create_tr_date_widget is not None:
            try:
                return create_tr_date_widget(
                    parent,
                    width=11, font=("Segoe UI", 10, "bold"),
                    on_change=lambda e=None: self._on_date_change(),
                    entry_bg=COLORS["panel_light"],
                    entry_fg="white",
                    entry_border=COLORS["accent"],
                    focus_border="#60a5fa",
                    calendar_bg=COLORS["panel_light"],
                    calendar_fg="white",
                    header_bg=COLORS["accent"],
                    header_fg="white",
                    select_bg="#14b8a6",
                    select_fg="white",
                )
            except Exception as e:
                logger.debug("Tarih widget hatası, fallback: %s", e)
        ent = tk.Entry(
            parent, width=12, font=("Segoe UI", 10, "bold"),
            bg=COLORS["panel_light"], fg="white", insertbackground="white",
            relief="flat", bd=0,
        )
        ent.bind("<FocusOut>", lambda e: self._on_date_change())
        return ent

    def _bind_date_auto_refresh(self):
        for widget in (getattr(self, "start_cal", None), getattr(self, "end_cal", None)):
            if widget is None:
                continue
            for event_name in ("<KeyRelease>", "<FocusOut>", "<Return>", "<<ModeksDateChanged>>"):
                try:
                    widget.bind(event_name, lambda e: self._on_date_change(), add="+")
                except Exception:
                    pass

    # ------------------------------------------------------------------
    # Canvas mouse wheel güvenliği
    # ------------------------------------------------------------------
    def _bind_canvas_wheel(self, event=None):
        if self._is_closing or self._mousewheel_bound:
            return
        try:
            self.canvas.bind_all("<MouseWheel>", self._on_canvas_mousewheel, add="+")
            self.canvas.bind_all("<Button-4>", self._on_canvas_mousewheel, add="+")
            self.canvas.bind_all("<Button-5>", self._on_canvas_mousewheel, add="+")
            self._mousewheel_bound = True
        except Exception:
            pass

    def _unbind_canvas_wheel(self, event=None):
        try:
            self.canvas.unbind_all("<MouseWheel>")
        except Exception:
            pass
        try:
            self.canvas.unbind_all("<Button-4>")
        except Exception:
            pass
        try:
            self.canvas.unbind_all("<Button-5>")
        except Exception:
            pass
        self._mousewheel_bound = False

    def _on_canvas_mousewheel(self, event):
        if self._is_closing:
            return "break"
        try:
            if not self.canvas.winfo_exists():
                return "break"
        except Exception:
            return "break"

        delta = getattr(event, "delta", 0)
        if delta:
            units = int(-1 * (delta / 120))
        elif getattr(event, "num", None) == 4:
            units = -1
        elif getattr(event, "num", None) == 5:
            units = 1
        else:
            units = 0

        if units:
            try:
                self.canvas.yview_scroll(units, "units")
            except Exception:
                pass
        return "break"

    def _on_destroy(self, event=None):
        try:
            if event is not None and event.widget is not self:
                return
        except Exception:
            pass
        self._is_closing = True
        self._unbind_canvas_wheel()

    # ------------------------------------------------------------------
    # Tarih yardımcıları
    # ------------------------------------------------------------------
    def _set_date(self, widget, date_obj):
        try:
            if hasattr(widget, "set_date"):
                widget.set_date(date_obj)
            else:
                widget.delete(0, tk.END)
                widget.insert(0, date_obj.strftime("%d.%m.%Y"))
        except Exception as e:
            logger.debug("Tarih widget set hatası: %s", e)

    def _get_date(self, widget):
        try:
            if hasattr(widget, "get_date"):
                d = widget.get_date()
                return d if isinstance(d, datetime) else datetime.combine(d, datetime.min.time()).date()
        except Exception:
            pass
        try:
            txt = widget.get().strip()
            if not txt:
                return None
            for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d/%m/%Y"):
                try:
                    return datetime.strptime(txt, fmt).date()
                except ValueError:
                    continue
            return None
        except Exception:
            return None

    def _set_range(self, st, en, refresh=True):
        self._suspend_date_auto_refresh = True
        try:
            self._set_date(self.start_cal, st)
            self._set_date(self.end_cal, en)
        finally:
            self._suspend_date_auto_refresh = False
        if refresh:
            self._refresh()

    def _set_today(self):
        t = datetime.now().date()
        self._set_range(t, t)

    def _set_this_week(self):
        t = datetime.now().date()
        s = t - timedelta(days=t.weekday())
        e = s + timedelta(days=6)
        self._set_range(s, e)

    def _set_this_month(self):
        t = datetime.now().date()
        s = t.replace(day=1)
        if t.month == 12:
            e = t.replace(year=t.year + 1, month=1, day=1) - timedelta(days=1)
        else:
            e = t.replace(month=t.month + 1, day=1) - timedelta(days=1)
        self._set_range(s, e)

    def _set_last_month(self):
        t = datetime.now().date().replace(day=1)
        e = t - timedelta(days=1)
        s = e.replace(day=1)
        self._set_range(s, e)

    def _set_this_year(self):
        t = datetime.now().date()
        s = t.replace(month=1, day=1)
        e = t.replace(month=12, day=31)
        self._set_range(s, e)

    def _on_date_change(self):
        if self._is_closing or self._suspend_date_auto_refresh:
            return
        if self._refresh_after_id is not None:
            try:
                self.after_cancel(self._refresh_after_id)
            except Exception:
                pass
        self._refresh_after_id = self.after(250, self._refresh)

    def _report_title(self):
        st = self._get_date(self.start_cal)
        en = self._get_date(self.end_cal)
        if st and en:
            return f"MODEKS Üretim Akışı Grafiği - {st.strftime('%d.%m.%Y')} / {en.strftime('%d.%m.%Y')}"
        return "MODEKS Üretim Akışı Grafiği"

    def _report_payload(self):
        if not self._data:
            messagebox.showwarning("Rapor", "Önce verinin yüklenmesini bekleyin.", parent=self)
            return None
        done = self._data.get("done", {})
        wait = self._data.get("wait", {})
        rows = []
        total_done_m2 = 0.0
        total_wait_m2 = 0.0
        for cat_key, done_label, wait_label, *_colors in CATEGORIES:
            d_m2, d_kapak, d_sip = done.get(cat_key, (0.0, 0, 0))
            w_m2, w_kapak, w_sip = wait.get(cat_key, (0.0, 0, 0))
            total_done_m2 += float(d_m2 or 0)
            total_wait_m2 += float(w_m2 or 0)
            rows.append([
                cat_key,
                done_label,
                f"{_format_number(d_m2)} m²",
                _format_int(d_kapak),
                f"{_format_adet_per_m2(d_kapak, d_m2)} adet/m²",
                _format_int(d_sip),
                wait_label,
                f"{_format_number(w_m2)} m²",
                _format_int(w_kapak),
                f"{_format_adet_per_m2(w_kapak, w_m2)} adet/m²",
                _format_int(w_sip),
            ])
        st, en = self._data.get("range", (None, None))
        summary = {
            "Başlangıç": st.strftime("%d.%m.%Y") if st else "",
            "Bitiş": en.strftime("%d.%m.%Y") if en else "",
            "Toplam Yapılan m²": f"{_format_number(total_done_m2)} m²",
            "Toplam Bekleyen m²": f"{_format_number(total_wait_m2)} m²",
        }
        sections = [{
            "title": "Üretim Akışı Özeti",
            "headers": ["Aşama", "Yapılan", "Yapılan m²", "Yapılan Kapak", "Yapılan adet/m²", "Yapılan Sipariş",
                        "Bekleyen", "Bekleyen m²", "Bekleyen Kapak", "Bekleyen adet/m²", "Bekleyen Sipariş"],
            "rows": rows,
        }]
        return self._report_title(), sections, summary

    def _export_report_excel(self):
        payload = self._report_payload()
        if payload:
            title, sections, summary = payload
            export_report_excel(self, title, sections, summary=summary)

    def _export_report_pdf(self):
        payload = self._report_payload()
        if payload:
            title, sections, summary = payload
            export_report_pdf(self, title, sections, summary=summary)

    def _print_report(self):
        payload = self._report_payload()
        if payload:
            title, sections, summary = payload
            print_report_pdf(self, title, sections, summary=summary)

    # ------------------------------------------------------------------
    # Veri çekme
    # ------------------------------------------------------------------
    def _refresh(self):
        if self._is_closing or self._data_loading:
            return
        st = self._get_date(self.start_cal)
        en = self._get_date(self.end_cal)
        if not st or not en:
            self.status_var.set("Tarih seçin")
            return
        if st > en:
            st, en = en, st
            self._set_date(self.start_cal, st)
            self._set_date(self.end_cal, en)

        self._refresh_token += 1
        token = self._refresh_token
        self._data_loading = True
        self.range_label.config(
            text=f"Aralık: {st.strftime('%d.%m.%Y')} – {en.strftime('%d.%m.%Y')}"
        )
        self._loading_start()
        Thread(
            target=self._worker, args=(token, st, en), daemon=True
        ).start()

    def _worker(self, token, st, en):
        cache_key = (GrafikDashboard._CACHE_VERSION, st, en)
        cached = GrafikDashboard._result_cache.get(cache_key)
        if cached:
            cached_ts, cached_data = cached
            if time.time() - cached_ts < GrafikDashboard._CACHE_TTL:
                def _apply_cached():
                    if self._is_closing or token != self._refresh_token:
                        return
                    self._data_loading = False
                    self._loading_stop()
                    self._data = cached_data
                    self.status_var.set(
                        f"Önbellekten {datetime.now().strftime('%H:%M:%S')}  (0.0s)"
                    )
                    self._render()
                self._safe_after(_apply_cached)
                return

        try:
            data = self._fetch_data(st, en)
        except Exception as e:
            logger.exception("Grafik veri çekme hatası: %s", e)
            data = None
            err = str(e)[:200]

            def _on_err():
                if self._is_closing or token != self._refresh_token:
                    return
                self._data_loading = False
                self._loading_stop()
                self.status_var.set(f"Hata: {err}")
                messagebox.showerror("Hata", f"Veri çekilemedi:\n{err}", parent=self)

            self._safe_after(_on_err)
            return

        if data is not None:
            GrafikDashboard._result_cache[cache_key] = (time.time(), data)

        def _apply():
            if self._is_closing or token != self._refresh_token:
                return
            self._data_loading = False
            self._loading_stop()
            elapsed = time.time() - self._timer_start_g  # noqa
            self._data = data
            self.status_var.set(
                f"Güncellendi {datetime.now().strftime('%H:%M:%S')}  ({elapsed:.1f}s)"
            )
            self._render()
        self._safe_after(_apply)

    def _loading_start(self):
        self._timer_start_g = time.time()
        try:
            self._pbar.pack(side="right", padx=(0, 6))
            self._pbar.start(12)
        except Exception:
            pass
        self.status_var.set("Yükleniyor…  0s")
        self._tick_g()

    def _tick_g(self):
        if not self._data_loading or self._is_closing:
            return
        elapsed = int(time.time() - self._timer_start_g)
        self.status_var.set(f"Yükleniyor…  {elapsed}s")
        self._timer_id_g = self.after(500, self._tick_g)

    def _loading_stop(self):
        if self._timer_id_g:
            try:
                self.after_cancel(self._timer_id_g)
            except Exception:
                pass
            self._timer_id_g = None
        try:
            self._pbar.stop()
            self._pbar.pack_forget()
        except Exception:
            pass

    def _safe_after(self, callback, delay=0):
        if self._is_closing:
            return
        try:
            if not self.winfo_exists():
                return
            self.after(delay, callback)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # SQL
    # ------------------------------------------------------------------
    def _column_set(self, cur, table_name):
        cur.execute(
            "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME = ?",
            (table_name,),
        )
        return {str(r[0]).strip().upper() for r in cur.fetchall() if r and r[0]}

    def _stage_done_expr(self, cols: set, stage: str) -> str:
        """Aşamanın tamamlanma tarihi ifadesi."""
        if stage == "ONAY":
            if "DASH_ONAY_DT" in cols:
                return "DASH_ONAY_DT"
            base = ONAY_EFFECTIVE_DATE_EXPR
            if "ONAY_DT" in cols:
                return f"COALESCE(ONAY_DT, {base})"
            return base
        candidates = {
            "KESIM":   ("DASH_KESIM_DT",   "KESIM_Tarih",       "KESIM"),
            "ETIKET":  ("DASH_ETIKET_DT",  "ETIKETTARIH_Tarih", "ETIKETTARIH"),
            "MEMBRAN": ("DASH_MEMBRAN_DT", "MEMBRAN_Tarih",     "MEMBRAN"),
            "PAKET":   ("DASH_PAKET_DT",   "PAKETLEME_Tarih",   "PAKETLEME"),
            "SEVK":    ("DASH_SEVK_DT",    "SEVKTARIHI_Tarih",  "SEVKTARIHI"),
        }
        cands = candidates.get(stage, ())
        existing = [c for c in cands if c.upper() in cols]
        if not existing:
            return "NULL"

        def _to_dt(col):
            """Sütunu her zaman DATETIME ifadesine dönüştür."""
            cu = col.upper()
            cl = col.lower()
            if cu.endswith("_DT") or cl.endswith("_tarih"):
                return col  # zaten DATETIME, direkt kullan
            # Metin/INT kolon — TRY_CAST ile güvenli NVARCHAR (INT kolon da patlamaz)
            _v = f"ISNULL(TRY_CAST({col} AS NVARCHAR(50)), '')"
            return (
                "COALESCE("
                f"TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM({_v})), ''), 104), "
                f"TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM({_v})), ''), 120), "
                f"TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM({_v})), ''), 103)"
                ")"
            )

        if len(existing) == 1:
            return _to_dt(existing[0])
        # Birden fazla sütun: her birini dönüştür, ilk NOT NULL'u al
        return "COALESCE(" + ", ".join(_to_dt(c) for c in existing) + ")"

    def _siparis_date_expr(self, cols: set) -> str:
        """Sipariş tarihi için mevcut kolonlara göre güvenli ifade üretir."""
        parts = []
        if "SIPARISTARIHI_TARIH" in cols:
            parts.append("SIPARISTARIHI_Tarih")
        if "TARIH" in cols:
            parts.append("TARIH")
        if "SIPARISTARIHI" in cols:
            parts.append(
                "COALESCE("
                "TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(ISNULL(TRY_CAST(SIPARISTARIHI AS NVARCHAR(50)),''))),''), 104),"
                "TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(ISNULL(TRY_CAST(SIPARISTARIHI AS NVARCHAR(50)),''))),''), 120),"
                "TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(ISNULL(TRY_CAST(SIPARISTARIHI AS NVARCHAR(50)),''))),''), 103))"
            )
        if not parts:
            return "NULL"
        return parts[0] if len(parts) == 1 else "COALESCE(" + ", ".join(parts) + ")"

    def _text_done_expr(self, cols: set, field: str) -> str:
        if not field or field.upper() not in cols:
            return "1=0"
        return f"({field} IS NOT NULL AND LTRIM(RTRIM(CAST(ISNULL({field}, '') AS NVARCHAR(100)))) <> '')"

    def _text_not_done_expr(self, cols: set, field: str) -> str:
        if not field or field.upper() not in cols:
            return "1=1"
        return f"({field} IS NULL OR LTRIM(RTRIM(CAST(ISNULL({field}, '') AS NVARCHAR(100)))) = '')"

    def _stage_done_state_exprs(self, cols: set, date_exprs: dict[str, str]) -> dict[str, str]:
        def _has_date(stage):
            expr = date_exprs.get(stage, "NULL")
            return "1=0" if expr == "NULL" else f"({expr}) IS NOT NULL"

        def _no_date(stage):
            expr = date_exprs.get(stage, "NULL")
            return "1=1" if expr == "NULL" else f"({expr}) IS NULL"

        def _done(stage, field):
            return f"({_has_date(stage)} OR {self._text_done_expr(cols, field)})"

        def _not_done(stage, field):
            return f"({_no_date(stage)} AND {self._text_not_done_expr(cols, field)})"

        return {
            "KESIM_DONE": _done("KESIM", "KESIM"),
            "KESIM_NOT": _not_done("KESIM", "KESIM"),
            "ETIKET_DONE": _done("ETIKET", "ETIKETTARIH"),
            "ETIKET_NOT": _not_done("ETIKET", "ETIKETTARIH"),
            "MEMBRAN_DONE": _done("MEMBRAN", "MEMBRAN"),
            "MEMBRAN_NOT": _not_done("MEMBRAN", "MEMBRAN"),
            "PAKET_DONE": _done("PAKET", "PAKETLEME"),
            "PAKET_NOT": _not_done("PAKET", "PAKETLEME"),
            "SEVK_NOT": _not_done("SEVK", "SEVKTARIHI"),
        }

    def _fetch_totals(self, cur, where: str) -> tuple[float, int, int]:
        sql = f"""
            SELECT
                ISNULL(SUM({TOTAL_M2_EXPR}), 0) AS M2,
                ISNULL(SUM({TOTAL_ADET_EXPR}), 0) AS ADET,
                COUNT(*) AS SIPARIS
            FROM SIPARISLER WITH (NOLOCK)
            WHERE {NON_CANCELLED} AND ({where})
        """
        cur.execute(sql)
        row = cur.fetchone() or (0, 0, 0)
        return float(row[0] or 0), int(float(row[1] or 0)), int(row[2] or 0)

    def _shared_cache_key(self, group: str, st, en, version="dashboard_shared_v27_dash_fast_waiting"):
        return (version, group, st.strftime("%Y-%m-%d"), en.strftime("%Y-%m-%d"))

    def _from_shared_dashboard_cache(self, st, en):
        # Bekleyen iş yükü artık seçili tarih aralığına göre hesaplanıyor.
        # Paylaşılan dashboard cache'i bekleyenleri genel aktif iş yükü olarak tuttuğu için
        # bu panelde doğrudan SQL ile aralık bazlı veri çekiyoruz.
        return None

    def _fetch_data(self, st, en):
        shared_data = self._from_shared_dashboard_cache(st, en)
        if shared_data is not None:
            return shared_data

        start_str = st.strftime("%Y-%m-%d 00:00:00")
        end_str = (en + timedelta(days=1)).strftime("%Y-%m-%d 00:00:00")
        _s = f"CONVERT(DATETIME, '{start_str}', 120)"
        _e = f"CONVERT(DATETIME, '{end_str}', 120)"

        conn = self.db_manager.get_sql_conn()
        cur = conn.cursor()
        try:
            cur.execute("SET TRANSACTION ISOLATION LEVEL READ UNCOMMITTED")
        except Exception:
            pass

        cols = self._column_set(cur, "SIPARISLER")

        kesim_done   = self._stage_done_expr(cols, "KESIM")
        etiket_done  = self._stage_done_expr(cols, "ETIKET")
        membran_done = self._stage_done_expr(cols, "MEMBRAN")
        paket_done   = self._stage_done_expr(cols, "PAKET")
        sevk_done    = self._stage_done_expr(cols, "SEVK")
        siparis_dt   = self._siparis_date_expr(cols)
        onay_date    = self._stage_done_expr(cols, "ONAY")
        onay_done    = (
            "COALESCE("
            f"{onay_date}, "
            f"CASE WHEN ({ONAY_TEXT_EXPR} IN ({ONAY_APPROVED_SQL}) OR {ONAY_TEXT_EXPR} LIKE 'TAMAM%') "
            f"THEN {siparis_dt} END"
            ")"
        )
        state_exprs = self._stage_done_state_exprs(cols, {
            "KESIM": kesim_done,
            "ETIKET": etiket_done,
            "MEMBRAN": membran_done,
            "PAKET": paket_done,
            "SEVK": sevk_done,
        })
        tutkal_parts = []
        for col in ("TUTKAL_Tarih", "TUTKAL1_Tarih", "TUTKAL2_Tarih"):
            if col.upper() in cols:
                tutkal_parts.append(f"({col} IS NOT NULL)")
        for col in ("TUTKAL", "TUTKAL1", "TUTKAL2"):
            if col.upper() in cols:
                tutkal_parts.append(self._text_done_expr(cols, col))
        tutkal_done = "(" + " OR ".join(tutkal_parts) + ")" if tutkal_parts else "1=1"

        def _rng(expr):
            if expr == "NULL":
                return "1=0"
            if " " not in expr and "(" not in expr:
                return f"{expr} >= {_s} AND {expr} < {_e}"
            return (f"TRY_CAST(({expr}) AS DATETIME) >= {_s}"
                    f" AND TRY_CAST(({expr}) AS DATETIME) < {_e}")

        def _null(expr):
            return "1=1" if expr == "NULL" else f"({expr}) IS NULL"

        def _nn(expr):
            return "1=0" if expr == "NULL" else f"({expr}) IS NOT NULL"

        M2   = TOTAL_M2_EXPR
        ADET = TOTAL_ADET_EXPR
        onay_status = f"({ONAY_TEXT_EXPR} IN ({ONAY_APPROVED_SQL}) OR {ONAY_TEXT_EXPR} LIKE 'TAMAM%')"
        OV   = f"({onay_status} OR {onay_date} IS NOT NULL)"
        OB   = f"(NOT {OV})"

        def _g(cond):
            return (
                f"ISNULL(SUM(CASE WHEN {cond} THEN {M2}   ELSE 0 END),0), "
                f"ISNULL(SUM(CASE WHEN {cond} THEN {ADET} ELSE 0 END),0), "
                f"COUNT(CASE WHEN {cond} THEN 1 END)"
            )

        sip_r   = _rng(siparis_dt)
        onay_r  = _rng(onay_done)
        kesim_r = _rng(kesim_done)
        etkt_r  = _rng(etiket_done)
        mbrn_r  = _rng(membran_done)
        pkt_r   = _rng(paket_done)
        sevk_r  = _rng(sevk_done)

        done_or = " OR ".join(filter(lambda x: x != "1=0",
            [f"({onay_r})", f"({kesim_r})", f"({etkt_r})",
             f"({mbrn_r})", f"({pkt_r})", f"({sevk_r})"]))
        if not done_or:
            done_or = "1=0"

        # ── SORGU 1: Yapılanlar — seçili tarih aralığında tamamlananlar
        sql_done = f"""
        SELECT
          {_g(f"({OV}) AND ({onay_r})")},
          {_g(f"({kesim_r})")},
          {_g(f"({etkt_r})")},
          {_g(f"({mbrn_r})")},
          {_g(f"({pkt_r})")},
          {_g(f"({sevk_r})")}
        FROM SIPARISLER WITH (NOLOCK)
        WHERE {NON_CANCELLED} AND ({done_or})
        """
        cur.execute(sql_done)
        rd = cur.fetchone() or ([0] * 18)
        range_total = self._fetch_totals(cur, sip_r)

        # ── SORGU 2: Seçili tarih aralığındaki siparişlerin aktif bekleyenleri
        # Bekleyen = ekrandaki başlangıç/bitiş aralığında açılmış siparişlerden kalan iş yükü.
        recent_orders = sip_r if siparis_dt != "NULL" else "1=0"
        try:
            sevk_cutoff_days = 90
        except Exception:
            sevk_cutoff_days = 90
        sevk_cutoff = (datetime.today() - timedelta(days=sevk_cutoff_days)).strftime("%Y-%m-%d 00:00:00")
        recent_paket = f"{paket_done} >= CONVERT(DATETIME, '{sevk_cutoff}', 120)" if paket_done != "NULL" else "1=0"
        baski_skip = "UPPER(ISNULL(LTRIM(RTRIM(BASKI)), '')) = 'BASILMICAK'" if "BASKI" in cols else "1=0"

        wait_onay = f"{recent_orders} AND {OB}"
        wait_cnc = f"{recent_orders} AND {OV} AND {state_exprs['KESIM_NOT']} AND {state_exprs['SEVK_NOT']}"
        wait_etiket = f"{recent_orders} AND {state_exprs['KESIM_DONE']} AND {state_exprs['ETIKET_NOT']} AND {state_exprs['SEVK_NOT']}"
        wait_membran = f"{recent_orders} AND {state_exprs['KESIM_DONE']} AND {state_exprs['ETIKET_DONE']} AND {tutkal_done} AND {state_exprs['MEMBRAN_NOT']} AND {state_exprs['SEVK_NOT']} AND NOT ({baski_skip})"
        wait_paket = f"{recent_orders} AND {state_exprs['ETIKET_DONE']} AND ({state_exprs['MEMBRAN_DONE']} OR {baski_skip}) AND {state_exprs['PAKET_NOT']} AND {state_exprs['SEVK_NOT']}"
        wait_sevk = f"{recent_orders} AND {state_exprs['PAKET_DONE']} AND {recent_paket} AND {state_exprs['SEVK_NOT']}"
        wait_any = " OR ".join(f"({x})" for x in (wait_onay, wait_cnc, wait_etiket, wait_membran, wait_paket, wait_sevk))
        sql_wait = f"""
        SELECT
          {_g(wait_onay)},
          {_g(wait_cnc)},
          {_g(wait_etiket)},
          {_g(wait_membran)},
          {_g(wait_paket)},
          {_g(wait_sevk)}
        FROM SIPARISLER WITH (NOLOCK)
        WHERE {NON_CANCELLED} AND ({wait_any})
        """
        cur.execute(sql_wait)
        rw = cur.fetchone() or ([0] * 18)

        try:
            cur.close()
        except Exception:
            pass

        dv = [float(x or 0) if i % 3 != 2 else int(x or 0) for i, x in enumerate(rd)]
        wv = [float(x or 0) if i % 3 != 2 else int(x or 0) for i, x in enumerate(rw)]

        def _t(arr, off):
            return (arr[off], int(arr[off + 1]), int(arr[off + 2]))

        satis_done  = _t(dv, 0)
        cnc_done    = _t(dv, 3)
        etkt_done_v = _t(dv, 6)
        mbrn_done_v = _t(dv, 9)
        pkt_done_v  = _t(dv, 12)
        sevk_done_v = _t(dv, 15)

        satis_wait = _t(wv, 0)
        cnc_wait   = _t(wv, 3)
        etkt_wait  = _t(wv, 6)
        mbrn_wait  = _t(wv, 9)
        pkt_wait   = _t(wv, 12)
        sevk_wait  = _t(wv, 15)

        result = {
            "done": {
                "SATIŞ":   satis_done,
                "CNC":     cnc_done,
                "ETİKET":  etkt_done_v,
                "MEMBRAN": mbrn_done_v,
                "PAKET":   pkt_done_v,
                "TESLİM":  sevk_done_v,
            },
            "wait": {
                "SATIŞ":   satis_wait,
                "CNC":     cnc_wait,
                "ETİKET":  etkt_wait,
                "MEMBRAN": mbrn_wait,
                "PAKET":   pkt_wait,
                "TESLİM":  sevk_wait,
            },
            "wait_scope": {k: "range" for k in ("SATIŞ","CNC","ETİKET","MEMBRAN","PAKET","TESLİM")},
            "range": (st, en),
            "range_total": range_total,
        }
        if set_dashboard_cache is not None:
            try:
                set_dashboard_cache(self._shared_cache_key("grafik_flow", st, en), result)
            except Exception:
                pass
        return result

    # ------------------------------------------------------------------
    # Çizim
    # ------------------------------------------------------------------
    def _render(self):
        self._update_kpi_summary()
        self._render_stage_summary_chart()
        c = self.canvas
        try:
            c.delete("all")
            self._detail_tooltips = {}
        except Exception:
            return

        if self._data is None:
            try:
                W = max(int(c.winfo_width()), 600)
            except Exception:
                W = 900
            c.create_text(
                W // 2, 72, anchor="center",
                text="Veri yükleniyor... Tarih aralığı seçip Yenile'ye basın.",
                fill=COLORS["text_dim"], font=("Segoe UI", 11, "bold"),
            )
            c.configure(scrollregion=(0, 0, 900, 500))
            return

        try:
            W = max(int(c.winfo_width()), 600)
            visible_h = max(int(c.winfo_height()), 400)
        except Exception:
            return

        # Marjlar
        left_margin = 300   # aşama + bar etiketi alanı
        right_margin = 38
        top_margin = 52
        bottom_margin = 68
        bar_area_width = max(W - left_margin - right_margin, 100)

        done = self._data["done"]
        wait = self._data["wait"]
        wait_scope = self._data.get("wait_scope", {})

        # Maksimum değer (m²) — bar normalleştirme için
        all_values = []
        for cat in CATEGORIES:
            label = cat[0]
            d_m2 = done.get(label, (0,))[0]
            w_m2 = wait.get(label, (0,))[0]
            all_values.extend([d_m2, w_m2])
        max_value = max(all_values) if all_values else 0.0
        if max_value <= 0:
            max_value = 1.0

        # Sabit rahat satır ölçüsü: ekran daralsa bile iç içe girmez, scrollbar devreye girer.
        n_cat = len(CATEGORIES)
        row_height = 118
        bar_height = 26
        done_wait_gap = 34
        content_h = max(visible_h, top_margin + n_cat * row_height + bottom_margin)
        c.configure(scrollregion=(0, 0, W, content_h))

        c.create_rectangle(0, 0, W, 40, fill=COLORS["panel"], outline=COLORS["border_soft"])
        c.create_text(
            left_margin, 13, anchor="nw",
            text=f"Tarih: {self._data['range'][0].strftime('%d.%m.%Y')} – {self._data['range'][1].strftime('%d.%m.%Y')}    "
                 f"Maks bar = {_format_number(max_value)} m²",
            fill=COLORS["text_dim"], font=("Segoe UI", 9, "bold"),
        )
        c.create_text(
            18, 13, anchor="nw",
            text="AŞAMA",
            fill=COLORS["muted"], font=("Segoe UI", 8, "bold"),
        )
        c.create_text(
            W - 34, 13, anchor="ne",
            text="Dolu bar: tamamlanan   Çizgili bar: bekleyen",
            fill=COLORS["muted"], font=("Segoe UI", 8, "bold"),
        )

        for idx, (cat_key, done_label, wait_label, done_color, wait_color) in enumerate(CATEGORIES):
            y_top = top_margin + idx * row_height
            y_done = y_top + 14
            y_wait = y_done + bar_height + done_wait_gap

            row_fill = COLORS["panel"] if idx % 2 == 0 else COLORS["surface"]
            c.create_rectangle(
                12, y_top, W - 22, y_top + row_height - 12,
                fill=row_fill, outline=COLORS["border_soft"],
            )

            # Kategori başlığı
            c.create_rectangle(
                26, y_top + 26, 30, y_top + row_height - 28,
                fill=done_color, outline="",
            )
            c.create_text(
                42, y_top + 36, anchor="w",
                text=cat_key,
                fill=COLORS["text"], font=("Segoe UI", 12, "bold"),
            )

            # Ayraç (kategori arası)
            if idx > 0:
                c.create_line(
                    18, y_top - 4, W - 18, y_top - 4,
                    fill=COLORS["border_soft"], dash=(2, 5),
                )

            d_m2, d_kapak, d_sip = done.get(cat_key, (0.0, 0, 0))
            w_m2, w_kapak, w_sip = wait.get(cat_key, (0.0, 0, 0))
            stage_total = float(d_m2 or 0) + float(w_m2 or 0)
            done_pct = 0.0 if stage_total <= 0 else (float(d_m2 or 0) / stage_total) * 100.0
            wait_pct = 0.0 if stage_total <= 0 else (float(w_m2 or 0) / stage_total) * 100.0
            done_meta = (
                f"{_format_int(d_sip)} sipariş • {_format_int(d_kapak)} kapak • "
                f"{_format_adet_per_m2(d_kapak, d_m2)} adet/m²"
            )
            wait_meta = (
                f"{_format_int(w_sip)} sipariş • {_format_int(w_kapak)} kapak • "
                f"{_format_adet_per_m2(w_kapak, w_m2)} adet/m²"
            )
            if cat_key == "SATIŞ" and wait_scope.get("SATIŞ") == "all":
                wait_meta = "Genel bekleyen • " + wait_meta

            # YAPILAN bar
            self._draw_bar(
                c, x=left_margin, y=y_done,
                width=bar_area_width,
                value=d_m2, max_value=max_value,
                bar_h=bar_height,
                color=done_color,
                inner_label=done_label,
                value_text=f"{_format_number(d_m2)} m²",
                meta_text=done_meta,
                tooltip_text=(
                    f"{cat_key} - {done_label}\n"
                    f"{_metric_summary(d_m2, d_kapak, d_sip)}\n"
                    f"Aşama içi pay: %{_format_number(done_pct, 1)}"
                ),
            )

            # BEKLEYEN bar
            self._draw_bar(
                c, x=left_margin, y=y_wait,
                width=bar_area_width,
                value=w_m2, max_value=max_value,
                bar_h=bar_height,
                color=wait_color,
                inner_label=wait_label,
                value_text=f"{_format_number(w_m2)} m²",
                meta_text=wait_meta,
                striped=True,
                tooltip_text=(
                    f"{cat_key} - {wait_label}\n"
                    f"{_metric_summary(w_m2, w_kapak, w_sip)}\n"
                    f"Aşama içi pay: %{_format_number(wait_pct, 1)}"
                ),
            )

        # Lejand
        legend_y = content_h - 38
        c.create_rectangle(left_margin, legend_y, left_margin + 18, legend_y + 12,
                           fill=COLORS["success"], outline="")
        c.create_text(left_margin + 26, legend_y + 6, anchor="w",
                      text="Yapılan / Tamamlanan",
                      fill=COLORS["text"], font=("Segoe UI", 9))

        c.create_rectangle(left_margin + 200, legend_y, left_margin + 218, legend_y + 12,
                           fill="#f87171", outline="")
        c.create_text(left_margin + 226, legend_y + 6, anchor="w",
                      text="Bekleyen",
                      fill=COLORS["text"], font=("Segoe UI", 9))

    def _draw_bar(self, c, x, y, width, value, max_value, bar_h, color,
                  inner_label, value_text, meta_text, striped=False, tooltip_text=None):
        tip_tag = self._register_tooltip(self._detail_tooltips, tooltip_text) if tooltip_text else ""
        tags = (tip_tag,) if tip_tag else ()
        # Arka plan kutusu (bar yatağı)
        c.create_rectangle(
            x, y, x + width, y + bar_h,
            fill=COLORS["panel_light"], outline=COLORS["border_soft"],
            tags=tags,
        )
        # Doluluk
        ratio = 0 if max_value <= 0 else max(0, min(1.0, value / max_value))
        fill_w = int(width * ratio)
        if fill_w > 1:
            c.create_rectangle(
                x, y, x + fill_w, y + bar_h,
                fill=color, outline="",
                tags=tags,
            )
            if striped:
                # ince diyagonal şeritler
                for i in range(0, fill_w, 14):
                    c.create_line(
                        x + i, y + bar_h, x + i + 10, y,
                        fill=COLORS["surface"], width=1,
                        tags=tags,
                    )

        # Sol etiket (kategori alt başlığı)
        c.create_text(
            x - 14, y + bar_h // 2, anchor="e",
            text=inner_label,
            fill=COLORS["text"], font=("Segoe UI", 10, "bold"),
            tags=tags,
        )

        # Bar üstünde sayısal değer — küçük barlarda dışarı, büyük barlarda içeride.
        if fill_w > 95:
            text_x = x + fill_w - 8
            anchor = "e"
            text_color = "white"
            badge_x0 = max(x + 4, text_x - 92)
            badge_x1 = text_x + 4
        else:
            text_x = x + fill_w + 10
            # Sağ kenara çok yaklaşırsa taşmasın.
            if text_x > x + width - 90:
                text_x = x + width - 8
                anchor = "e"
            else:
                anchor = "w"
            text_color = COLORS["text"]
            badge_x0 = text_x - 4
            badge_x1 = min(x + width - 4, text_x + 96)

        if value and value > 0 and fill_w <= 95:
            c.create_rectangle(
                badge_x0, y + 4, badge_x1, y + bar_h - 4,
                fill=COLORS["panel"],
                outline="",
                tags=tags,
            )

        c.create_text(
            text_x, y + bar_h // 2, anchor=anchor,
            text=value_text,
            fill=text_color, font=("Segoe UI", 10, "bold"),
            tags=tags,
        )

        # Bar altında meta (sipariş/kapak) — barlardan yeterli boşluk bırakıldı.
        c.create_text(
            x, y + bar_h + 6, anchor="nw",
            text=meta_text,
            fill=COLORS["text_dim"], font=("Segoe UI", 8),
            tags=tags,
        )

    # ------------------------------------------------------------------
    def _on_close(self):
        self._is_closing = True
        self._cancel_hover_speech()
        if self._refresh_after_id is not None:
            try:
                self.after_cancel(self._refresh_after_id)
            except Exception:
                pass
            self._refresh_after_id = None
        self._unbind_canvas_wheel()
        try:
            self.destroy()
        except Exception:
            pass
