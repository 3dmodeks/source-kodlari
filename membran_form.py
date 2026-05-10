# ui/membran_form.py
# MDS CRM — Membran Operatörü Formu (Tarih formatı dd.mm.yy)

import tkinter as tk
from tkinter import ttk, messagebox
import logging
from datetime import datetime, date
import threading
import re
from ui.i18n import personal_greeting
from ui.ui_helpers import bind_operator_status_labels, fmt_date, format_modeks_header_center_date

try:
    from ui.user_avatar_mixin import UserAvatarMixin
    _MIXIN_BASE = UserAvatarMixin
except ImportError:
    _MIXIN_BASE = object

try:
    from _shared_utils import is_acil as _is_acil_util, uyari_metinleri
except ImportError:
    def _is_acil_util(r): return False
    def uyari_metinleri(m): return [], []

# BUG-05 FIX: OrderWorkflowService kullanılıyor — merkezi iş kuralları + SIPARIS_LOG
try:
    from core.order_workflow_service import OrderWorkflowService, OrderWorkflowError
    _WORKFLOW_AVAILABLE = True
except ImportError:
    _WORKFLOW_AVAILABLE = False
    OrderWorkflowError = Exception

logger = logging.getLogger(__name__)


def _set_cur_timeout(cur, secs=300):
    try:
        cur.timeout = int(secs)
    except Exception:
        pass

SIP_MIN     = 145_000
REFRESH_MS  = 30_000

BG_DARK     = "#1a1a2e"
BG_HDR      = "#16213e"
BG_STAT     = "#0f3460"
BG_SCAN     = "#1a1a2e"
BG_LIST     = "#16213e"
ACCENT      = "#e94560"
ACCENT2     = "#0f3460"
BLUE        = "#3498db"
GREEN       = "#2ecc71"
ORANGE      = "#f39c12"
RED         = "#e74c3c"
WHITE       = "#ecf0f1"
TEXT_DIM    = "#95a5a6"
CARD_BG     = "#1e2a3a"

BTN_ACTIVE  = "#e94560"
BTN_NORMAL  = "#2c3e50"
BTN_PARLAK  = "#8e44ad"
BTN_MAT     = "#27ae60"
BTN_TUM     = "#2980b9"
BTN_GUNCELLE= "#e67e22"

def _fmt(val):
    return fmt_date(val)

def _fmt_tarih(val):
    return fmt_date(val)

def _is_acil(s):
    if not s: return False
    t = str(s).lower()
    t = t.replace("ı","i").replace("ğ","g").replace("ü","u").replace("ş","s").replace("ö","o").replace("ç","c")
    return any(k in t for k in ["acil", "speshno", "urgent", "express"])

def _is_hg(renk):
    if not renk: return False
    return str(renk).strip().upper().startswith("HG")

class MembranForm(tk.Frame, _MIXIN_BASE):
    _mds_has_own_close = True
    REFRESH_MS = REFRESH_MS

    def __init__(self, parent, db_manager, on_logout=None, kullanici="", ad_soyad="", rol="membran", host_app=None):
        super().__init__(parent, bg=BG_DARK)
        self.db         = db_manager
        self.on_logout  = on_logout
        self.kullanici  = kullanici
        self.ad_soyad   = ad_soyad
        self.rol        = rol
        self.host_app   = host_app
        self._refresh_job = None
        self._loading   = False
        self._pending_refresh = False
        self._active_ops = set()
        self._db_lock   = threading.Lock()
        self._filtre    = ""
        self._son_okutulan = ""
        self._blink_job = None
        self._blink_on  = True
        self._last_key_time = 0.0  # barkod hızı algılama

        self._build_ui()
        self.after(80, self._refresh)
        self._schedule_refresh()

    def _sql_stage_datetime_expr(self, dt_col: str, text_col: str) -> str:
        parsed_104 = (
            f"TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL({text_col},'') AS NVARCHAR(50)))), ''), 104)"
        )
        parsed_120 = (
            f"TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL({text_col},'') AS NVARCHAR(50)))), ''), 120)"
        )
        return (
            "COALESCE("
            f"CASE WHEN TRY_CONVERT(DATE, {dt_col}) = '1900-01-01' THEN NULL ELSE {dt_col} END, "
            f"CASE WHEN TRY_CONVERT(DATE, {parsed_104}) = '1900-01-01' THEN NULL ELSE {parsed_104} END, "
            f"CASE WHEN TRY_CONVERT(DATE, {parsed_120}) = '1900-01-01' THEN NULL ELSE {parsed_120} END"
            ")"
        )

    def _sql_effective_onay_expr(self) -> str:
        onay_dt = self._sql_stage_datetime_expr("s.ONAY_DT", "s.ONAYTARIHI")
        sip_dt = self._sql_stage_datetime_expr("s.SIPARISTARIHI_Tarih", "s.SIPARISTARIHI")
        return (
            "COALESCE("
            f"{onay_dt}, "
            "CASE "
            "WHEN UPPER(LTRIM(RTRIM(CAST(ISNULL(s.ONAY,'') AS NVARCHAR(50))))) IN ('ONAYLANDI', 'TAMAM', 'ONAY', '1', 'EVET') "
            f"THEN {sip_dt} "
            "END"
            ")"
        )

    def _build_ui(self):
        self.pack(fill="both", expand=True)
        self._build_header()
        self._build_stat_bar()
        self._build_scan_row()
        self._build_filter_row()
        self._build_list()
        self._build_status_bar()

    def _update_header_clock(self):
        try:
            if not self.winfo_exists():
                return
            now = datetime.now()
            if getattr(self, "lbl_header_date", None) and self.lbl_header_date.winfo_exists():
                self.lbl_header_date.config(text=format_modeks_header_center_date(now))
            if getattr(self, "lbl_header_time", None) and self.lbl_header_time.winfo_exists():
                self.lbl_header_time.config(text=now.strftime("%H:%M:%S"))
            self.after(1000, self._update_header_clock)
        except Exception:
            pass

    def _build_header(self):
        hdr = tk.Frame(self, bg=BG_HDR, height=112)
        hdr.pack(fill="x")
        hdr.pack_propagate(False)

        sol = tk.Frame(hdr, bg=BG_HDR)
        sol.pack(side="left", anchor="nw", padx=(10, 0), pady=(4, 6))

        logo_frame = tk.Frame(sol, bg=BG_HDR)
        logo_frame.pack(side="left", anchor="n", padx=(0, 12))

        self._logo_ref = None
        try:
            import os as _os
            from PIL import Image as _Img, ImageTk as _ITk
            for _lp in [
                _os.path.join(_os.path.dirname(__file__), "..", "assets", "modeks_logo.png"),
                _os.path.join(_os.path.dirname(__file__), "..", "assets", "logo.png"),
                r"C:\MDSABLON_BG\LOGO\logo.png",
                r"C:\MDSABLON_BG\LOGO\logo.jpg",
                r"C:\MDSABLON_BG\LOGO\LOGO.png",
                _os.path.join(_os.path.dirname(__file__), "..", "modeks_logo.png"),
                _os.path.join(_os.path.dirname(__file__), "modeks_logo.png"),
                _os.path.join(_os.path.dirname(__file__), "logo.png"),
            ]:
                if _os.path.exists(_lp):
                    _img = _Img.open(_lp)
                    _h = 52; _w = int(_img.width * _h / _img.height)
                    _img = _img.resize((_w, _h), _Img.LANCZOS)
                    self._logo_ref = _ITk.PhotoImage(_img)
                    tk.Label(logo_frame, image=self._logo_ref, bg=BG_HDR, bd=0).pack(anchor="w")
                    break
        except Exception:
            pass
        if not self._logo_ref:
            tk.Label(logo_frame, text="MODEKS", font=("Segoe UI", 18, "bold"),
                     fg=ACCENT, bg=BG_HDR).pack(anchor="w")

        title_col = tk.Frame(sol, bg=BG_HDR)
        title_col.pack(side="left", anchor="n", pady=(6, 0))

        tk.Label(title_col, text="MEMBRAN PRESLENECEK",
                 font=("Segoe UI", 16, "bold"), fg=ACCENT, bg=BG_HDR, anchor="w"
                 ).pack(anchor="w")
        tk.Label(title_col, text="Membran Operatörü",
                 font=("Segoe UI", 9), fg=TEXT_DIM, bg=BG_HDR, anchor="w"
                 ).pack(anchor="w")
        self._greeting_lbl = tk.Label(
            title_col,
            text=personal_greeting(self.ad_soyad or self.kullanici or "Kullanıcı"),
            font=("Segoe UI", 14, "bold"),
            fg="#60a5fa",
            bg=BG_HDR,
            anchor="w",
        )
        self._greeting_lbl.pack(anchor="w", pady=(4, 0))

        center_col = tk.Frame(hdr, bg=BG_HDR)
        center_col.pack(side="left", expand=True, fill="both", pady=(10, 4))
        self.lbl_header_date = tk.Label(
            center_col,
            text="",
            font=("Segoe UI", 25, "bold"),
            fg=WHITE,
            bg=BG_HDR,
            anchor="center",
            justify="center",
        )
        self.lbl_header_date.pack(anchor="center")
        self.lbl_header_time = tk.Label(
            center_col,
            text="",
            font=("Segoe UI", 25, "bold"),
            fg=WHITE,
            bg=BG_HDR,
            anchor="center",
            justify="center",
        )
        self.lbl_header_time.pack(anchor="center")

        sag = tk.Frame(hdr, bg=BG_HDR)
        sag.pack(side="right", anchor="ne", padx=8, pady=(4, 6), fill="y")

        top_row = tk.Frame(sag, bg=BG_HDR)
        top_row.pack(anchor="e")

        status_host = tk.Frame(top_row, bg=BG_HDR)
        status_host.pack(side="left", padx=(0, 12))

        av_frame = tk.Frame(top_row, bg=BG_HDR)
        av_frame.pack(side="left", fill="y", padx=(0, 10))

        try:
            from ui.user_avatar_mixin import UserAvatarMixin
            if isinstance(self, UserAvatarMixin):
                av = self.build_user_avatar_widget(av_frame, bg=BG_HDR, size=56)
                av.pack(anchor="center", pady=(8, 4))
        except Exception as _e:
            import logging as _lg
            _lg.getLogger(__name__).debug("Avatar widget hatasi: %s", _e)
            _fb = tk.Frame(av_frame, bg=BG_HDR)
            _fb.pack(anchor="e", pady=(8, 4))
            tk.Label(_fb,
                     text=getattr(self, "ad_soyad", "") or getattr(self, "kullanici", "") or "Kullanici",
                     font=("Segoe UI", 10, "bold"), fg=WHITE, bg=BG_HDR).pack(anchor="e")
            tk.Label(_fb,
                     text=(getattr(self, "rol", "") or "").upper(),
                     font=("Segoe UI", 8), fg="#60a5fa", bg=BG_HDR).pack(anchor="e")

        if self.on_logout:
            tk.Button(top_row, text="✖  Kapat",
                      font=("Segoe UI", 9, "bold"),
                      bg="#c0392b", fg="white",
                      activebackground="#922b21",
                      relief="flat", padx=14, pady=5,
                      cursor="hand2",
                      command=self._logout).pack(side="left", anchor="e", pady=(4, 4))

        if self.host_app is not None:
            status_row = tk.Frame(status_host, bg=BG_HDR)
            status_row.pack(anchor="e", pady=(10, 0))
            self.lbl_status_firebird_header = tk.Label(
                status_row,
                text="FB: ...",
                font=("Segoe UI", 9, "bold"),
                fg="#d29922",
                bg=BG_HDR,
            )
            self.lbl_status_firebird_header.pack(side="left", padx=(0, 8))
            self.lbl_status_sql_header = tk.Label(
                status_row,
                text="SQL: ...",
                font=("Segoe UI", 9, "bold"),
                fg="#d29922",
                bg=BG_HDR,
            )
            self.lbl_status_sql_header.pack(side="left")
            bind_operator_status_labels(
                self.host_app,
                sql_label=self.lbl_status_sql_header,
                firebird_label=self.lbl_status_firebird_header,
            )

        self._update_header_clock()

        tk.Frame(self, bg=ACCENT, height=2).pack(fill="x")

    def _build_stat_bar(self):
        bar = tk.Frame(self, bg=BG_STAT)
        bar.pack(fill="x")

        son_fr = tk.Frame(bar, bg=BG_STAT)
        son_fr.pack(side="right", padx=20, pady=8)
        tk.Label(son_fr, text="son okutulan",
                 font=("Segoe UI", 9), fg=TEXT_DIM, bg=BG_STAT
                 ).pack(anchor="e")
        self.lbl_son_okutulan = tk.Label(son_fr, text="—",
                                         font=("Segoe UI", 13, "bold"),
                                         fg=BLUE, bg=BG_STAT)
        self.lbl_son_okutulan.pack(anchor="e")

        center_wrap = tk.Frame(bar, bg=BG_STAT)
        center_wrap.pack(side="left", expand=True, fill="x", pady=8)

        stats_row = tk.Frame(center_wrap, bg=BG_STAT)
        stats_row.pack(anchor="center")

        left = tk.Frame(stats_row, bg=BG_STAT)
        left.pack(side="left", padx=20)
        tk.Label(left, text="PRESLENECEK",
                 font=("Segoe UI", 9, "bold"), fg=TEXT_DIM, bg=BG_STAT
                 ).pack(anchor="center")
        self.lbl_bekleyen_m2 = tk.Label(left, text="0.00 m²",
                                        font=("Segoe UI", 16, "bold"), fg=ORANGE, bg=BG_STAT)
        self.lbl_bekleyen_m2.pack(anchor="center")
        self.lbl_bekleyen_adet = tk.Label(left, text="0 Adet",
                                          font=("Segoe UI", 9), fg=TEXT_DIM, bg=BG_STAT)
        self.lbl_bekleyen_adet.pack(anchor="center")

        tk.Frame(stats_row, bg="#2c3e50", width=2).pack(side="left", fill="y", pady=8, padx=10)

        right = tk.Frame(stats_row, bg=BG_STAT)
        right.pack(side="left", padx=20)
        tk.Label(right, text="BUGÜN PRESLENEN",
                 font=("Segoe UI", 9, "bold"), fg=TEXT_DIM, bg=BG_STAT
                 ).pack(anchor="center")
        self.lbl_bugun_m2 = tk.Label(right, text="0.00 m²",
                                     font=("Segoe UI", 16, "bold"), fg=GREEN, bg=BG_STAT)
        self.lbl_bugun_m2.pack(anchor="center")
        self.lbl_bugun_adet = tk.Label(right, text="0 Adet",
                                       font=("Segoe UI", 9), fg=TEXT_DIM, bg=BG_STAT)
        self.lbl_bugun_adet.pack(anchor="center")

    def _build_scan_row(self):
        scan = tk.Frame(self, bg=CARD_BG, pady=10)
        scan.pack(fill="x", padx=10, pady=(8, 0))

        primary_frame = tk.Frame(scan, bg=CARD_BG)
        primary_frame.pack(side="left", padx=(0, 12))

        tk.Label(primary_frame, text="📷  Barkod / Sipariş No:",
                 font=("Segoe UI", 11, "bold"),
                 fg=WHITE, bg=CARD_BG
                 ).pack(side="left", padx=(16, 8))

        self.ent_barkod = tk.Entry(primary_frame,
                                   font=("Courier New", 15, "bold"),
                                   width=18, relief="flat",
                                   bg="#2c3e50", fg=WHITE,
                                   insertbackground=WHITE,
                                   highlightthickness=2,
                                   highlightcolor=ACCENT,
                                   highlightbackground="#34495e")
        self.ent_barkod.pack(side="left", padx=(0, 10), ipady=5)
        self.ent_barkod.bind("<Return>",    self._on_scan)
        self.ent_barkod.bind("<KeyPress>",  self._on_barkod_keypress)
        self.ent_barkod.bind("<KeyRelease>", self._on_barkod_key)
        self.ent_barkod.focus_set()

        self._btn(primary_frame, "🔧 MEMBRAN TAMAM → PAKETE",
                  self._on_scan, bg=ACCENT, padx=20, pady=6
                  ).pack(side="left", padx=(0, 12))

        self.lbl_msg = tk.Label(primary_frame, text="",
                                font=("Segoe UI", 10, "bold"),
                                bg=CARD_BG, fg=GREEN, wraplength=500, anchor="w")
        self.lbl_msg.pack(side="left", padx=8, fill="x", expand=True)

        secondary_frame = tk.Frame(scan, bg=CARD_BG)
        secondary_frame.pack(side="right", padx=(0, 4))

        self._btn(secondary_frame, "🔄 GÜNCELLE",
                  self._refresh, bg=BTN_GUNCELLE, padx=18, pady=6
                  ).pack(side="right", padx=(4, 0))

    def _build_filter_row(self):
        row = tk.Frame(self, bg=BG_DARK, pady=6)
        row.pack(fill="x", padx=10)

        center = tk.Frame(row, bg=BG_DARK)
        center.pack(expand=True)

        self.btn_guncelle = self._btn(center, "🔄 GÜNCELLE",
                                      self._refresh, bg=BTN_GUNCELLE, padx=18, pady=7)
        self.btn_guncelle.pack(side="left", padx=(0, 16))

        self.btn_parlak = self._btn(center, "✨ PARLAK",
                                    lambda: self._set_filtre("HG"),
                                    bg=BTN_PARLAK, padx=16, pady=7)
        self.btn_parlak.pack(side="left", padx=4)

        self.btn_mat = self._btn(center, "🔲 MAT",
                                 lambda: self._set_filtre("MAT"),
                                 bg=BTN_MAT, padx=16, pady=7)
        self.btn_mat.pack(side="left", padx=4)

        self.btn_tum = self._btn(center, "⊞ TÜMÜ",
                                 lambda: self._set_filtre(""),
                                 bg=BTN_TUM, padx=16, pady=7)
        self.btn_tum.pack(side="left", padx=4)

        self.lbl_filtre = tk.Label(row, text="Filtre: TÜMÜ",
                                   font=("Segoe UI", 9),
                                   fg=TEXT_DIM, bg=BG_DARK)
        self.lbl_filtre.pack(side="left", padx=16)

    def _build_list(self):
        lf = tk.Frame(self, bg=BG_LIST)
        lf.pack(fill="both", expand=True, padx=10, pady=(4, 4))

        self.lbl_acil = tk.Label(lf, text="",
                                  font=("Segoe UI", 10, "bold"),
                                  bg="#1a0000", fg="#ff4444",
                                  anchor="w", padx=10, pady=3)

        # Kayan yazı bandı (ticker) - tam şerit
        self._ticker_frame = tk.Frame(lf, bg="#1a0a00", height=36)
        self._ticker_frame.pack(fill="x", pady=(0, 2))
        self._ticker_frame.pack_propagate(False)

        tk.Label(self._ticker_frame, text="!",
                 font=("Segoe UI", 16, "bold"),
                 fg="#f1c40f", bg="#1a0a00", width=2
                 ).pack(side="left", padx=(8, 0))

        self._ticker_canvas = tk.Canvas(self._ticker_frame,
                                        bg="#1a0a00", bd=0,
                                        highlightthickness=0,
                                        height=36)
        self._ticker_canvas.pack(side="left", fill="both", expand=True)

        self._ticker_text = "MEMBRAN İŞLEMLERİ İÇİN BARKOD OKUTUNUZ."
        self._ticker_pos = 1500
        self._ticker_speed = 1
        self._ticker_running = False

        self._ticker_label = self._ticker_canvas.create_text(
            1500, 18, text=self._ticker_text, fill="#f1c40f",
            font=("Segoe UI", 11, "bold"), anchor="w"
        )

        self.after(200, lambda: self._start_ticker_internal(["MEMBRAN İŞLEMLERİ İÇİN BARKOD OKUTUNUZ."]))

        tk.Label(lf,
                 text="MEMBRAN KUYRUĞU — Tutkal tamamlandı, membran bekleniyor",
                 font=("Segoe UI", 10, "bold"),
                 bg=BG_LIST, fg=TEXT_DIM, anchor="w"
                 ).pack(fill="x", padx=4, pady=(4, 2))

        cols = ("sipno", "musteri", "model", "renk", "onay",
                "m2", "adet", "tutkal_t", "sip_tarihi", "tes_tarihi", "tur")
        col_defs = [
            ("sipno",     "Sipariş No",    90),
            ("musteri",   "Müşteri",        220),
            ("model",     "Model",           90),
            ("renk",      "Renk",            220),
            ("onay",      "Onay",             80),
            ("m2",        "M2",               70),
            ("adet",      "Adet",             60),
            ("tutkal_t",  "TUTKAL Zamanı",   160),
            ("sip_tarihi","Sipariş Tarihi",  160),
            ("tes_tarihi","Teslim Tarihi",   110),
            ("tur",       "Tür",              90),
        ]

        self._tree_cols = cols
        self._tree_base_widths = [w for _, _, w in col_defs]
        self._tree_base_total_width = sum(self._tree_base_widths)
        self._all_rows_data = []

        content_wrap = tk.Frame(lf, bg=BG_LIST)
        content_wrap.pack(fill="both", expand=True)

        filter_canvas = tk.Canvas(
            content_wrap,
            bg=BG_LIST,
            height=30,
            highlightthickness=0,
            bd=0,
        )
        filter_canvas.pack(fill="x", side="top")

        filter_inner = tk.Frame(filter_canvas, bg=BG_LIST)
        filter_window = filter_canvas.create_window((0, 0), window=filter_inner, anchor="nw")

        self._filter_canvas = filter_canvas
        self._filter_inner = filter_inner
        self._filter_window = filter_window
        self._filter_holders = {}
        self._column_filter_vars = {}
        self._column_filter_entries = {}

        for col, _, w in col_defs:
            holder = tk.Frame(
                filter_inner,
                bg=BG_LIST,
                width=w,
                height=30,
                highlightthickness=1,
                highlightbackground="#34495e",
                highlightcolor="#34495e",
                bd=0,
            )
            holder.pack(side="left", fill="y")
            holder.pack_propagate(False)

            var = tk.StringVar()
            self._column_filter_vars[col] = var
            self._filter_holders[col] = holder

            ent = tk.Entry(
                holder,
                textvariable=var,
                font=("Segoe UI", 9),
                bg="white",
                fg="#2c3e50",
                insertbackground="#2c3e50",
                relief="flat",
                justify="left",
                bd=0,
            )
            ent.pack(fill="both", expand=True, padx=1, pady=1)
            ent.bind("<KeyRelease>", self._filtrele)
            self._column_filter_entries[col] = ent

        filter_inner.update_idletasks()
        filter_canvas.configure(scrollregion=(0, 0, self._tree_base_total_width, 30))

        table_body = tk.Frame(content_wrap, bg=BG_LIST)
        table_body.pack(fill="both", expand=True)

        vsb = ttk.Scrollbar(table_body, orient="vertical")
        hsb = ttk.Scrollbar(content_wrap, orient="horizontal")

        style = ttk.Style()
        try: style.theme_use("clam")
        except Exception: pass
        style.configure("Membran.Treeview",
                        background=CARD_BG,
                        foreground=WHITE,
                        fieldbackground=CARD_BG,
                        font=("Segoe UI", 9),
                        rowheight=26,
                        borderwidth=0)
        style.configure("Membran.Treeview.Heading",
                        background=BG_STAT,
                        foreground=ORANGE,
                        font=("Segoe UI", 9, "bold"),
                        relief="flat")
        style.map("Membran.Treeview",
                  background=[("selected", ACCENT)],
                  foreground=[("selected", WHITE)])

        self.tree = ttk.Treeview(table_body, columns=cols, show="headings",
                                 style="Membran.Treeview",
                                 yscrollcommand=vsb.set)
        vsb.config(command=self.tree.yview)

        def _xscroll(*args):
            try:
                self.tree.xview(*args)
            except Exception:
                pass
            try:
                filter_canvas.xview(*args)
            except Exception:
                pass

        def _on_tree_x(first, last):
            try:
                hsb.set(first, last)
            except Exception:
                pass
            try:
                filter_canvas.xview_moveto(first)
            except Exception:
                pass

        self.tree.configure(xscrollcommand=_on_tree_x)
        hsb.config(command=_xscroll)

        vsb.pack(side="right", fill="y")
        hsb.pack(fill="x", side="bottom")
        self.tree.pack(side="left", fill="both", expand=True)

        for col, txt, w in col_defs:
            self.tree.heading(col, text=txt,
                              command=lambda c=col: self._sort(c))
            self.tree.column(col, width=w, anchor="center", minwidth=50, stretch=False)

        self.tree.tag_configure("normal",  background=CARD_BG,    foreground=WHITE)
        self.tree.tag_configure("acil",    background="#b71c1c",  foreground="white")
        self.tree.tag_configure("parlak",  background="#1a2a4a",  foreground="#a8d8ff")
        self.tree.tag_configure("mat",     background="#1a3a2a",  foreground="#a8ffd8")
        self.tree.tag_configure("acil_hg", background="#b71c1c",  foreground="white")

        self._list_resize_job = None

        def _fit_columns_to_width():
            try:
                if not getattr(self, "tree", None) or not self.tree.winfo_exists():
                    return
                visible_width = self.tree.winfo_width()
                if visible_width <= 1:
                    return

                base_widths = list(self._tree_base_widths)
                base_total = sum(base_widths)

                if visible_width <= base_total:
                    effective_widths = list(base_widths)
                else:
                    scale = visible_width / base_total
                    effective_widths = [max(50, int(round(w * scale))) for w in base_widths]
                    fark = visible_width - sum(effective_widths)
                    effective_widths[-1] += fark

                total_width = sum(effective_widths)

                for col, w, base_w in zip(self._tree_cols, effective_widths, base_widths):
                    self.tree.column(col, width=w, minwidth=max(50, int(base_w * 0.75)), stretch=False)
                    holder = self._filter_holders.get(col)
                    if holder and holder.winfo_exists():
                        holder.configure(width=w)

                try:
                    self._filter_inner.update_idletasks()
                except Exception:
                    pass

                try:
                    self._filter_canvas.itemconfigure(self._filter_window, width=total_width)
                except Exception:
                    pass

                try:
                    self._filter_canvas.configure(scrollregion=(0, 0, total_width, 30))
                except Exception:
                    pass
            except Exception:
                pass

        def _schedule_fit_columns(_event=None):
            try:
                if self._list_resize_job:
                    self.after_cancel(self._list_resize_job)
            except Exception:
                pass
            self._list_resize_job = self.after(30, _fit_columns_to_width)

        self.tree.bind("<Configure>", _schedule_fit_columns, add="+")
        content_wrap.bind("<Configure>", _schedule_fit_columns, add="+")
        self.after(120, _fit_columns_to_width)

        self.tree.bind("<Double-1>", self._on_dbl)
        self.tree.bind("<Return>",   self._on_enter)

    def _build_status_bar(self):
        sb = tk.Frame(self, bg=BG_STAT, height=28)
        sb.pack(fill="x")
        sb.pack_propagate(False)
        self.lbl_status = tk.Label(sb, text="Hazır",
                                   font=("Segoe UI", 9),
                                   fg=WHITE, bg=BG_STAT, anchor="w")
        self.lbl_status.pack(side="left", padx=12)
        self.lbl_sayi = tk.Label(sb, text="",
                                 font=("Segoe UI", 9, "bold"),
                                 fg=ORANGE, bg=BG_STAT, anchor="e")
        self.lbl_sayi.pack(side="right", padx=12)

    def _refresh(self, *_):
        if self._loading:
            self._pending_refresh = True
            return
        self._loading = True
        self.lbl_status.config(text="⏳ Yükleniyor...", fg=ORANGE)
        threading.Thread(target=self._load, daemon=True).start()

    def _load(self):
        with self._db_lock:
            try:
                conn = self.db.get_sql_conn()
                cur  = conn.cursor()

                filtre_where = ""
                if self._filtre == "HG":
                    filtre_where = "AND LEFT(UPPER(ISNULL(s.RENK,'')),2) = 'HG'"
                elif self._filtre == "MAT":
                    filtre_where = "AND LEFT(UPPER(ISNULL(s.RENK,'')),2) <> 'HG'"

                onay_expr = self._sql_effective_onay_expr()
                kesim_expr = self._sql_stage_datetime_expr("s.KESIM_Tarih", "s.KESIM")
                etiket_expr = self._sql_stage_datetime_expr("s.ETIKETTARIH_Tarih", "s.ETIKETTARIH")
                tutkal_expr = self._sql_stage_datetime_expr("s.TUTKAL_Tarih", "s.TUTKAL")
                membran_expr = self._sql_stage_datetime_expr("s.MEMBRAN_Tarih", "s.MEMBRAN")
                sip_t_expr = self._sql_stage_datetime_expr("s.SIPARISTARIHI_Tarih", "s.SIPARISTARIHI")
                tes_t_expr = self._sql_stage_datetime_expr("s.TESLIMTARIHI_Tarih", "s.TESLIMTARIHI")
                sevk_expr = self._sql_stage_datetime_expr("s.SEVKTARIHI_Tarih", "s.SEVKTARIHI")

                # TARIH UYUMSUZLUĞU FIX: VW_SIPARISLER_TARIHLI yerine doğrudan
                # SIPARISLER tablosu — view'ın tarih kolonlarını nasıl expose ettiğinden
                # bağımsız, tüm COALESCE/TRY_CAST normalize işlemleri explicit yapılıyor.
                sql = f"""
                    SELECT
                        s.SIPARISNO,
                        s.MUSTERI,
                        s.MODEL,
                        s.RENK,
                        s.ONAY,
                        ISNULL(s.TOPLAMM2, ISNULL(s.M2, 0)) AS M2,
                        ISNULL(s.KAPAKADET, ISNULL(s.ADET, 0)) AS ADET,
                        {tutkal_expr}                        AS TUTKALDT,
                        s.TUTKAL                             AS TUTKALTXT,
                        {sip_t_expr}                         AS SIPTAR,
                        {tes_t_expr}                         AS TESTAR,
                        ISNULL(s.KARGO, s.SIPARISTURU)       AS TURTXT,
                        s.SIPARISTURU
                    FROM SIPARISLER s WITH (NOLOCK)
                    WHERE {onay_expr} IS NOT NULL
                      AND {kesim_expr} IS NOT NULL
                      AND {etiket_expr} IS NOT NULL
                      AND {tutkal_expr} IS NOT NULL
                      AND {membran_expr} IS NULL
                      AND (s.BASKI IS NULL OR UPPER(LTRIM(RTRIM(ISNULL(s.BASKI,'')))) <> 'BASILMICAK')
                      AND {sevk_expr} IS NULL
                      AND (s.IPTAL IS NULL OR LTRIM(RTRIM(ISNULL(CAST(s.IPTAL AS VARCHAR(20)), ''))) = '')
                      AND TRY_CAST(s.SIPARISNO AS INT) > {SIP_MIN}
                      {filtre_where}
                    ORDER BY
                      CASE WHEN ISNULL(s.RENK2,'') LIKE '%speshno%' THEN 0 ELSE 1 END,
                      CASE WHEN {tes_t_expr} IS NULL THEN 1 ELSE 0 END,
                      {tes_t_expr} ASC,
                      {tutkal_expr} DESC,
                      s.RENK ASC
                """
                cur.execute(sql)
                rows = cur.fetchall()

                self.after(0, lambda r=rows: self._safe_upd(r, 0.0, 0, keep_loading=True))

                cur.execute(f"""
                    SELECT
                        ISNULL(SUM(ISNULL(s.TOPLAMM2, ISNULL(s.M2,0))), 0),
                        COUNT(*)
                    FROM SIPARISLER s WITH (NOLOCK)
                    WHERE CAST({membran_expr} AS DATE) = CAST(GETDATE() AS DATE)
                      AND TRY_CAST(s.SIPARISNO AS INT) > {SIP_MIN}
                """)
                bugun_row = cur.fetchone()
                bugun_m2  = float(bugun_row[0] or 0)
                bugun_adet = int(bugun_row[1] or 0)

                cur.close()
                self.after(0, lambda r=rows, bm=bugun_m2, ba=bugun_adet:
                           self._safe_upd(r, bm, ba, keep_loading=False))
            except Exception as e:
                logger.exception("Membran yükleme hatası")
                msg = str(e)
                self._loading = False
                self.after(0, lambda m=msg:
                    self.lbl_status.config(text=f"❌ {m}", fg=RED))

    def _safe_upd(self, rows, bugun_m2, bugun_adet, keep_loading=False):
        try:
            if not self.winfo_exists(): return
        except Exception: return

        self._all_rows_data = []
        self.tree.delete(*self.tree.get_children())

        toplam_m2   = 0.0
        toplam_adet = 0
        meta_liste  = []

        for r in rows:
            (sipno, musteri, model, renk, onay,
             m2, adet, tutkaldt, tutkaltxt,
             siptar, testar, turtxt, turu) = r

            m2_val   = float(m2 or 0)
            adet_val = int(adet or 0)
            toplam_m2   += m2_val
            toplam_adet += adet_val

            if tutkaldt:
                tutkal_str = _fmt(tutkaldt)
            else:
                tutkal_str = str(tutkaltxt or "")

            is_hg   = _is_hg(renk)
            is_acil_row = _is_acil(turu) or _is_acil_util(turu)
            if is_acil_row and is_hg:
                tag = "acil_hg"
            elif is_acil_row:
                tag = "acil"
            elif is_hg:
                tag = "parlak"
            else:
                tag = "mat"

            musteri_norm = str(musteri or "").upper().replace("İ","I").replace("Ş","S").replace("Ğ","G").replace("Ü","U").replace("Ö","O").replace("Ç","C").strip()
            turtxt_ust   = str(turtxt  or "").upper().strip()
            if "ANGEL" in musteri_norm and "DICHEV" in musteri_norm:
                tur_goster = "KARGO"
            elif turtxt_ust == "KARGO":
                tur_goster = "KARGO"
            else:
                tur_goster = "FAB.TESLİM"

            values = (
                sipno,
                musteri  or "",
                model    or "",
                renk     or "",
                onay     or "",
                f"{m2_val:.2f}",
                str(adet_val),
                tutkal_str,
                _fmt(siptar),
                _fmt_tarih(testar),
                tur_goster,
            )
            self._all_rows_data.append((values, (tag,)))
            self.tree.insert("", "end", iid=str(sipno), tags=(tag,), values=values)
            meta_liste.append({"sipno": sipno, "musteri": musteri or "",
                                "renk2": turu or "", "tes_t": testar})

        acil_list, yaklasan_list = uyari_metinleri(meta_liste)
        tum_uyari = acil_list + yaklasan_list
        if tum_uyari:
            self.lbl_acil.config(text="  |  ".join(tum_uyari), bg="#1a0000", fg="#ff4444")
            self._start_blink()
        else:
            self._stop_blink()
            self.lbl_acil.config(text="", bg=BG_LIST)

        tarih_str = datetime.now().strftime("%d.%m.%Y %H:%M")
        self.lbl_bekleyen_m2.config(
            text=f"{toplam_m2:.2f} m²",
            fg=ORANGE if toplam_m2 > 0 else TEXT_DIM
        )
        self.lbl_bekleyen_adet.config(text=f"{toplam_adet} Adet")
        self.lbl_bugun_m2.config(
            text=f"{bugun_m2:.2f} m²",
            fg=GREEN if bugun_m2 > 0 else TEXT_DIM
        )
        self.lbl_bugun_adet.config(text=f"{bugun_adet} Adet")
        if keep_loading:
            self.lbl_status.config(
                text=f"✓ {len(rows)} sipariş listelendi  |  İstatistikler hazırlanıyor...",
                fg=WHITE
            )
        else:
            self.lbl_status.config(
                text=f"✓ {len(rows)} sipariş bekliyor  |  "
                     f"{fmt_date(datetime.now())}",
                fg=WHITE
            )
        self.lbl_sayi.config(
            text=f"Toplam: {toplam_m2:.2f} m² / {toplam_adet} Adet"
        )

        # Ticker mesajlarini guncelle
        self._load_ticker_messages(rows)
        if keep_loading:
            return

        self._loading = False

    # ---------- KAYAN UYARI BANDI (TICKER) ----------
    def _start_ticker_internal(self, messages):
        """Ticker'ı dahili olarak başlatır"""
        try:
            if not hasattr(self, '_ticker_canvas'):
                return
            if not self._ticker_canvas.winfo_exists():
                return

            if not messages:
                messages = ["MEMBRAN İŞLEMLERİ İÇİN BARKOD OKUTUNUZ."]

            full_text = "   |   ".join(messages)
            self._ticker_text = full_text + "     " + full_text

            self._ticker_canvas.delete("all")
            self._ticker_label = self._ticker_canvas.create_text(
                1500, 18, text=self._ticker_text, fill="#f1c40f",
                font=("Segoe UI", 11, "bold"), anchor="w"
            )

            self._ticker_pos = 1500
            self._ticker_running = True
            self._animate_ticker()
        except Exception:
            pass

    def _start_ticker(self, messages):
        """Ticker'ı başlatır ve verilen mesajlarla günceller - thread-safe"""
        self.after(10, lambda: self._start_ticker_internal(messages))

    def _animate_ticker(self):
        """Ticker animasyonu"""
        if not self._ticker_running:
            return

        try:
            if not hasattr(self, '_ticker_canvas'):
                return
            if not self._ticker_canvas.winfo_exists():
                return

            self._ticker_pos -= self._ticker_speed
            text_width = len(self._ticker_text) * 7

            if self._ticker_pos < -text_width:
                self._ticker_pos = 1500

            self._ticker_canvas.delete("all")
            self._ticker_label = self._ticker_canvas.create_text(
                self._ticker_pos, 18, text=self._ticker_text, fill="#f1c40f",
                font=("Segoe UI", 11, "bold"), anchor="w"
            )

            self.after(45, self._animate_ticker)
        except Exception:
            pass

    def _stop_ticker(self):
        """Ticker'ı durdurur"""
        self._ticker_running = False

    def _update_ticker_messages(self, messages):
        self._start_ticker(messages)

    def _load_ticker_messages(self, rows):
        """Ticker için acil sipariş mesajlarını oluşturur"""
        mesajlar = []
        today = date.today()
        YAKLASAN_GUN = 5

        def _chk_acil_str(s):
            if not s:
                return False
            sl = str(s).lower().strip().replace("ı", "i").replace("ş", "s")
            return any(k in sl for k in ["acil", "speshno", "urgent", "express"])

        for r in rows:
            (sipno, musteri, model, renk, onay,
             m2, adet, tutkaldt, tutkaltxt,
             siptar, testar, turtxt, turu) = r

            if not testar:
                continue

            try:
                tes_date = testar.date() if hasattr(testar, 'date') else testar
                kalan = (tes_date - today).days
            except Exception:
                continue

            if kalan < 0:
                mesajlar.append(f"#{sipno} -> {-kalan} gun GECIKTI")
            elif kalan <= YAKLASAN_GUN:
                if _chk_acil_str(turu):
                    mesajlar.append(f"#{sipno} -> {kalan} gun KALDI (ACIL)")

        if not mesajlar:
            mesajlar = ["MEMBRAN İŞLEMLERİ İÇİN BARKOD OKUTUNUZ."]

        self._start_ticker(mesajlar)

    def _start_blink(self):
        if self._blink_job: return
        self._blink()

    def _stop_blink(self):
        if self._blink_job:
            try: self.after_cancel(self._blink_job)
            except Exception: pass
            self._blink_job = None
        self._blink_on = True

    def _blink(self):
        try:
            if not self.winfo_exists(): return
            self._blink_on = not self._blink_on
            self.lbl_acil.config(fg="#ff4444" if self._blink_on else "#ff9900")
            self._blink_job = self.after(600, self._blink)
        except Exception:
            self._blink_job = None

    def _on_barkod_keypress(self, event=None):
        import time
        self._last_key_time = time.monotonic()

    def _on_barkod_key(self, event=None):
        import time
        v = self.ent_barkod.get().strip()
        if not (len(v) >= 6 and v.isdigit()):
            return
        elapsed_ms = (time.monotonic() - self._last_key_time) * 1000
        delay = 0 if elapsed_ms < 60 else 50
        self.after(delay, self._on_scan)

    def _on_scan(self, event=None):
        raw = self.ent_barkod.get().strip()
        self.ent_barkod.delete(0, tk.END)
        if not raw: return
        m = re.search(r"(\d{4,})", raw)
        sipno = m.group(1) if m else raw
        self._membran_isle(sipno)

    def _on_dbl(self, event=None):
        sel = self.tree.selection()
        if not sel: return
        self._show_detay(sel[0])

    def _on_enter(self, event=None):
        sel = self.tree.selection()
        if not sel: return
        self._membran_isle(sel[0])

    def _show_detay(self, sipno: str):
        from datetime import datetime as _dt
        sipno = str(sipno).strip()
        if not sipno: return

        row = None; detaylar = []; hata = None
        with self._db_lock:
            try:
                conn = self.db.get_sql_conn(); cur = conn.cursor()
                _set_cur_timeout(cur)
                onay_expr = self._sql_effective_onay_expr()
                sip_t_expr = self._sql_stage_datetime_expr("s.SIPARISTARIHI_Tarih", "s.SIPARISTARIHI")
                tes_t_expr = self._sql_stage_datetime_expr("s.TESLIMTARIHI_Tarih", "s.TESLIMTARIHI")
                kesim_expr = self._sql_stage_datetime_expr("s.KESIM_Tarih", "s.KESIM")
                etiket_expr = self._sql_stage_datetime_expr("s.ETIKETTARIH_Tarih", "s.ETIKETTARIH")
                membran_expr = self._sql_stage_datetime_expr("s.MEMBRAN_Tarih", "s.MEMBRAN")
                paket_expr = self._sql_stage_datetime_expr("s.PAKETLEME_Tarih", "s.PAKETLEME")
                sevk_expr = self._sql_stage_datetime_expr("s.SEVKTARIHI_Tarih", "s.SEVKTARIHI")
                cur.execute(f"""
                    SELECT s.SIPARISNO, s.MUSTERI, s.RENK, s.RENK2, s.MODEL,
                           s.ONAY, s.PALET, s.PKADET,
                           s.ADRES, s.ACIKLAMA, s.SIPARISTURU, s.KARGO,
                           {sip_t_expr} AS SIP_T,
                           {tes_t_expr} AS TES_T,
                           {kesim_expr} AS KESIM_T,
                           {etiket_expr} AS ETIKET_T,
                           {membran_expr} AS MEMBRAN_T,
                           {paket_expr} AS PAKET_T,
                           {sevk_expr} AS SEVK_T,
                           s.MEMBRAN1RENK, s.MEMBRAN2RENK,
                           s.OZELLIK, s.BASKI,
                           {onay_expr} AS ONAY_DT
                    FROM SIPARISLER s WHERE s.SIPARISNO = ?
                """, (sipno,))
                row = cur.fetchone()
                if row:
                    cur.execute("""
                        SELECT MODEL, OZELLIK, RENK, RENK2,
                               BOY, EN, ADET,
                               ISNULL(M2, ROUND((BOY*EN*ADET)/10000.0,3)) AS M2,
                               DESEN
                        FROM SIPAYRINTI WHERE SIPARISNO = ? ORDER BY ID
                    """, (sipno,))
                    detaylar = cur.fetchall()
                cur.close()
            except Exception as e:
                hata = str(e)

        if hata:
            messagebox.showerror("Hata", hata, parent=self); return
        if not row:
            messagebox.showinfo("Bilgi", f"Sipariş bulunamadı: {sipno}", parent=self); return

        (sno, musteri, renk, renk2, model,
         onay, palet, pkadet,
         adres, aciklama, turu, kargo,
         sip_t, tes_t,
         kesim_t, etiket_t, membran_t, paket_t, sevk_t,
         membran1renk, membran2renk, ozellik, baski,
         onay_dt) = row

        if sevk_t:      asama = "🚚 SEVKEDİLDİ"
        elif paket_t:   asama = "✅ TESLİME HAZIR"
        elif membran_t: asama = "📦 Paket Bekliyor"
        elif etiket_t:  asama = "🟣 Membran Bekliyor"
        elif kesim_t:   asama = "🏷 Etiket/Palet Bekliyor"
        elif onay_dt:   asama = "⚙ CNC Bekliyor"
        else:           asama = f"🕐 {onay or 'Onay Bekleniyor'}"

        def _fd(v):
            if not v: return "—"
            if isinstance(v, _dt): return v.strftime("%d.%m.%Y %H:%M")
            return str(v)[:16]
        def _fdo(v):
            if not v: return "—"
            if isinstance(v, _dt): return v.strftime("%d.%m.%Y %H:%M")
            return str(v)[:10]

        dlg = tk.Toplevel(self)
        dlg.title(f"Sipariş #{sno}")
        dlg.geometry("820x620")
        dlg.resizable(True, True)
        dlg.grab_set()
        dlg.focus_set()

        hdr_f = tk.Frame(dlg, bg="#2c3e50", height=52)
        hdr_f.pack(fill="x"); hdr_f.pack_propagate(False)
        tk.Label(hdr_f, text=f"📋  #{sno}  —  {musteri or '—'}",
            font=("Segoe UI", 13, "bold"), fg="white", bg="#2c3e50"
        ).pack(side="left", padx=16, pady=13)
        tk.Label(hdr_f, text=asama,
            font=("Segoe UI", 11, "bold"), fg="#f1c40f", bg="#2c3e50"
        ).pack(side="right", padx=16)

        frm = tk.Frame(dlg, bg="white")
        frm.pack(fill="both", expand=True)
        canvas = tk.Canvas(frm, bg="white", highlightthickness=0)
        vsb = ttk.Scrollbar(frm, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        inner = tk.Frame(canvas, bg="white")
        cwin = canvas.create_window((0,0), window=inner, anchor="nw")
        canvas.bind("<Configure>", lambda e: canvas.itemconfig(cwin, width=e.width))
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        dlg.bind("<MouseWheel>", lambda e: canvas.yview_scroll(-1*(e.delta//120), "units"))

        def sec(txt, bg="#34495e"):
            f2 = tk.Frame(inner, bg=bg, height=26)
            f2.pack(fill="x", pady=(0,2))
            tk.Label(f2, text=f"  {txt}",
                font=("Segoe UI", 9, "bold"), fg="white", bg=bg, anchor="w"
            ).pack(fill="x", ipady=4)

        def fld(lbl, val, bold=False):
            f = tk.Frame(inner, bg="white"); f.pack(fill="x", padx=20, pady=1)
            tk.Label(f, text=lbl+":", width=22, anchor="w",
                font=("Segoe UI", 9), fg="#95a5a6", bg="white"
            ).pack(side="left")
            tk.Label(f, text=str(val) if val else "—", anchor="w",
                font=("Segoe UI", 9, "bold" if bold else "normal"),
                fg="#2c3e50", bg="white", wraplength=520, justify="left"
            ).pack(side="left")

        f_sip = tk.Frame(inner, bg="#34495e", height=26)
        f_sip.pack(fill="x", pady=(10,0))
        tk.Label(f_sip, text="  SİPARİŞ BİLGİLERİ",
            font=("Segoe UI", 9, "bold"), fg="white", bg="#34495e", anchor="w"
        ).pack(fill="x", ipady=4)

        fld("Sipariş No",     sno,       bold=True)
        fld("Müşteri",        musteri,   bold=True)
        fld("Model",          model)
        fld("Renk",           renk,      bold=True)
        if renk2:    fld("Renk 2",      renk2)
        if ozellik:  fld("Özellik",     ozellik)
        if baski:    fld("Baskı",       baski)
        fld("Sipariş Türü",  turu)
        fld("Sipariş Tarihi",_fdo(sip_t))
        fld("Teslim Tarihi", _fdo(tes_t), bold=True)
        if adres:    fld("Adres",       adres)
        if aciklama: fld("Açıklama",   aciklama)
        if kargo:    fld("Kargo",       kargo)
        if palet:    fld("Palet No",    palet,    bold=True)
        if pkadet:   fld("Paket Adedi", pkadet)

        if membran1renk or membran2renk:
            f_mb = tk.Frame(inner, bg="#8e44ad", height=26)
            f_mb.pack(fill="x", pady=(10,0))
            tk.Label(f_mb, text="  MEMBRAN BİLGİLERİ",
                font=("Segoe UI", 9, "bold"), fg="white", bg="#8e44ad", anchor="w"
            ).pack(fill="x", ipady=4)
            if membran1renk: fld("Membran 1 Renk", membran1renk)
            if membran2renk: fld("Membran 2 Renk", membran2renk)

        f_as = tk.Frame(inner, bg="#16a085", height=26)
        f_as.pack(fill="x", pady=(10,0))
        tk.Label(f_as, text="  AŞAMA TAKİP",
            font=("Segoe UI", 9, "bold"), fg="white", bg="#16a085", anchor="w"
        ).pack(fill="x", ipady=4)

        fld("✔  Onay",    _fd(onay_dt))
        fld("⚙  Kesim",   _fd(kesim_t))
        fld("🏷  Etiket",  _fd(etiket_t))
        fld("🟣 Membran", _fd(membran_t))
        pk_str = _fd(paket_t)
        if pkadet and paket_t: pk_str += f"  ({pkadet} paket)"
        fld("📦 Paket",   pk_str)
        fld("🚚 Sevk",    _fd(sevk_t))

        if detaylar:
            f_ic = tk.Frame(inner, bg="#e67e22", height=26)
            f_ic.pack(fill="x", pady=(10,0))
            tk.Label(f_ic, text="  SİPARİŞ İÇERİĞİ — KAPAKLAR",
                font=("Segoe UI", 9, "bold"), fg="white", bg="#e67e22", anchor="w"
            ).pack(fill="x", ipady=4)

            COLS = [("Model",110),("Özellik",80),("Renk",110),("Renk2",80),
                    ("Boy(cm)",65),("En(cm)",65),("Adet",50),("m²",70),("Desen",80)]
            hrow = tk.Frame(inner, bg="#fef9e7"); hrow.pack(fill="x", padx=16, pady=(4,0))
            for ctxt, cw in COLS:
                tk.Label(hrow, text=ctxt, font=("Segoe UI", 8, "bold"),
                    width=cw//7, anchor="center", bg="#fef9e7", fg="#784212"
                ).pack(side="left", padx=1)

            tm2 = 0.0; tadet = 0
            for i, (dm, doz, dr, dr2, dboy, den, dadet, dm2, ddes) in enumerate(detaylar):
                bg2 = "#ffffff" if i%2==0 else "#f9f9f9"
                rrow = tk.Frame(inner, bg=bg2); rrow.pack(fill="x", padx=16, pady=1)
                vals = [dm or "", doz or "", dr or "", dr2 or "",
                        f"{float(dboy or 0):.0f}", f"{float(den or 0):.0f}",
                        str(int(dadet or 0)), f"{float(dm2 or 0):.3f}", ddes or ""]
                for v, (_, cw) in zip(vals, COLS):
                    tk.Label(rrow, text=v, font=("Segoe UI", 8),
                        width=cw//7, anchor="center", bg=bg2, fg="#2c3e50"
                    ).pack(side="left", padx=1)
                tm2   += float(dm2   or 0)
                tadet += int(dadet or 0)

            trow = tk.Frame(inner, bg="#ecf0f1"); trow.pack(fill="x", padx=16, pady=(2,10))
            tk.Label(trow,
                text=f"  TOPLAM:  {tadet} kapak  |  {tm2:.3f} m²",
                font=("Segoe UI", 10, "bold"), fg="#2c3e50", bg="#ecf0f1"
            ).pack(side="left", ipady=5)

        tk.Button(dlg, text="✖  Kapat",
            font=("Segoe UI", 10, "bold"), bg="#e74c3c", fg="white",
            relief="flat", padx=24, pady=7, cursor="hand2",
            command=dlg.destroy
        ).pack(pady=10)

    def _membran_isle(self, sipno: str):
        sipno = str(sipno).strip()
        if not sipno: return

        # BUG-05 FIX: OrderWorkflowService → merkezi ön koşul + SIPARIS_LOG kaydı
        if _WORKFLOW_AVAILABLE:
            self._membran_isle_via_service(sipno)
        else:
            self._membran_isle_direct(sipno)

        self._refresh()

    def _membran_isle_via_service(self, sipno: str):
        """OrderWorkflowService üzerinden membran tamamla (BUG-05 fix)."""
        actor = getattr(self, "kullanici", "") or ""
        with self._db_lock:
            try:
                svc = OrderWorkflowService(self.db)
                result = svc.mark_membran(sipno, actor=actor)
            except OrderWorkflowError as e:
                self._msg(f"🚫 {sipno} — {e}", RED)
                return
            except Exception as e:
                logger.exception("Membran işleme hatası (service): %s", sipno)
                self._msg(f"❌ Hata: {e}", RED)
                return

        now     = result["when"]
        musteri = result.get("musteri", "")
        palet   = result.get("palet", "")
        pstr    = f" | Palet: {palet}" if palet else ""
        self._msg(
            f"✅ {sipno} membran tamamlandı → Pakete gönderildi"
            f" — {musteri}{pstr}  {fmt_date(now)}",
            GREEN
        )
        self._son_okutulan = f"{sipno}  •  {fmt_date(now)}"
        self.lbl_son_okutulan.config(text=self._son_okutulan)
        logger.info("Membran tamamlandı (service): sipariş=%s palet=%s", sipno, palet)
        try: self.tree.delete(sipno)
        except Exception: pass

    def _membran_isle_direct(self, sipno: str):
        """Fallback: service import edilemezse doğrudan SQL ile membran tamamla."""
        with self._db_lock:
            try:
                conn = self.db.get_sql_conn()
                cur  = conn.cursor()

                # BUG-08 FIX: ETIKETTARIH varchar→datetime COALESCE ile normalize et
                onay_expr = self._sql_stage_datetime_expr("ONAY_DT", "ONAYTARIHI")
                kesim_expr = self._sql_stage_datetime_expr("KESIM_Tarih", "KESIM")
                etiket_expr = self._sql_stage_datetime_expr("ETIKETTARIH_Tarih", "ETIKETTARIH")
                tutkal_expr = self._sql_stage_datetime_expr("TUTKAL_Tarih", "TUTKAL")
                membran_expr = self._sql_stage_datetime_expr("MEMBRAN_Tarih", "MEMBRAN")
                cur.execute(f"""
                    SELECT {tutkal_expr} AS TUTKAL_T,
                           {membran_expr} AS MEMBRAN_T,
                           MUSTERI, RENK, PALET, ONAY,
                           {kesim_expr} AS KESIM_T,
                           {etiket_expr} AS ETIKETTARIH_T,
                           {onay_expr} AS ONAY_Tarih
                    FROM SIPARISLER
                    WHERE SIPARISNO = ?
                """, (sipno,))
                row = cur.fetchone()

                if not row:
                    self._msg(f"❌ Sipariş bulunamadı: {sipno}", RED)
                    cur.close(); return

                tt, mt, musteri, renk, palet, onay, kesim_t, etiket_t, onay_tarih = row

                onaylandi = bool(onay_tarih) or bool(str(onay or "").strip())
                if not onaylandi:
                    self._msg(f"🚫 {sipno} — Sipariş onaylanmamış! Membrana gönderilemez.", RED)
                    cur.close(); return
                if not kesim_t:
                    self._msg(f"🚫 {sipno} — CNC kesimi yapılmamış! Önce kesilmesi gerekir.", RED)
                    cur.close(); return
                if not etiket_t:
                    self._msg(f"🚫 {sipno} — Etiket/Palet tamamlanmamış! ETİKET formundan PALETİ GÖNDER yapın.", ORANGE)
                    cur.close(); return
                if not tt:
                    self._msg(f"🚫 {sipno} — Tutkal aşaması eksik! ETİKET formundan PALETİ GÖNDER yapın.", ORANGE)
                    cur.close(); return
                if mt:
                    self._msg(f"ℹ {sipno} zaten membran tamamlanmış  ({_fmt(mt)})", BLUE)
                    cur.close(); return

                now     = datetime.now()
                dt_text = now.strftime("%d.%m.%Y %H:%M")
                cur.execute("""
                    UPDATE SIPARISLER
                    SET MEMBRAN       = ?,
                        MEMBRAN_Tarih = ?
                    WHERE SIPARISNO = ?
                """, (dt_text, now, sipno))
                conn.commit()
                affected = cur.rowcount
                cur.close()

                if affected == 0:
                    self._msg(f"⚠ Güncelleme yapılamadı: {sipno}", ORANGE)
                    return

                pstr = f" | Palet: {palet}" if palet else ""
                self._msg(
                    f"✅ {sipno} membran tamamlandı → Pakete gönderildi"
                    f" — {musteri}{pstr}  {fmt_date(now)}",
                    GREEN
                )
                self._son_okutulan = f"{sipno}  •  {fmt_date(now)}"
                self.lbl_son_okutulan.config(text=self._son_okutulan)
                logger.info("Membran tamamlandı (direct): sipariş=%s palet=%s", sipno, palet)
                try: self.tree.delete(sipno)
                except Exception: pass

            except Exception as e:
                logger.exception("Membran işleme hatası: %s", sipno)
                self._msg(f"❌ Hata: {e}", RED)
                return

    def _set_filtre(self, filtre: str):
        self._filtre = filtre
        etiket = {"HG": "PARLAK (HG)", "MAT": "MAT", "": "TÜMÜ"}.get(filtre, "TÜMÜ")
        self.lbl_filtre.config(text=f"Filtre: {etiket}", fg=WHITE)

        for btn, f in [
            (self.btn_parlak, "HG"),
            (self.btn_mat,    "MAT"),
            (self.btn_tum,    ""),
        ]:
            btn.config(relief="sunken" if f == filtre else "flat")

        self._refresh()

    def _sort(self, col):
        items = [(self.tree.set(iid, col), iid) for iid in self.tree.get_children()]
        try:
            items.sort(key=lambda x: float(x[0].replace(",", ".")))
        except Exception:
            items.sort()
        for idx, (_, iid) in enumerate(items):
            self.tree.move(iid, "", idx)

    def _filtrele(self, event=None):
        if not getattr(self, "_all_rows_data", None):
            return
        column_filters = {col: var.get().strip().lower() for col, var in getattr(self, "_column_filter_vars", {}).items()}
        self.tree.delete(*self.tree.get_children())
        for values, tags in self._all_rows_data:
            kolon_uygun = True
            for idx, col in enumerate(getattr(self, "_tree_cols", ())):
                filtre_text = column_filters.get(col, "")
                if not filtre_text:
                    continue
                ham_deger = ""
                if len(values) > idx and values[idx] is not None:
                    ham_deger = str(values[idx]).strip().lower()
                if filtre_text not in ham_deger:
                    kolon_uygun = False
                    break
            if not kolon_uygun:
                continue
            self.tree.insert("", "end", values=values, tags=tags)

    def _msg(self, text, color=GREEN):
        try:
            self.lbl_msg.config(text=text, fg=color)
            self.after(8000, lambda: self.lbl_msg.config(text=""))
        except Exception: pass

    def _schedule_refresh(self):
        self._refresh_job = self.after(self.REFRESH_MS, self._auto_refresh)

    def _auto_refresh(self):
        self._refresh()
        self._schedule_refresh()

    def _logout(self):
        if self._refresh_job:
            try: self.after_cancel(self._refresh_job)
            except Exception: pass
        if self.on_logout:
            self.on_logout()

    @staticmethod
    def _btn(parent, text, cmd, bg="#2c3e50", fg=WHITE,
             padx=14, pady=5):
        b = tk.Button(parent, text=text, command=cmd,
                      bg=bg, fg=fg,
                      font=("Segoe UI", 10, "bold"),
                      relief="flat",
                      activebackground=bg, activeforeground=fg,
                      cursor="hand2", padx=padx, pady=pady)
        return b
