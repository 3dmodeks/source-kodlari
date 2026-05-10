"""
ui/stok_takip_form.py  —  MDS Stok Takip Ekranı  (v2.0)

Sekmeler:
  1. STOK KARTI    — ürün listesi, giriş/çıkış, kritik alarm
  2. HAREKET GEÇMİŞİ — son 500 hareket, sipariş bazlı filtre
  3. SİPARİŞ DÜŞÜM  — onaylı siparişlerin stok düşüm durumu
"""

import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import logging
import time
from typing import Optional, Dict, Any, List
from datetime import datetime, date, timedelta
from threading import Thread
import csv

logger = logging.getLogger(__name__)

try:
    from openpyxl import load_workbook, Workbook
    HAS_OPENPYXL = True
except Exception:
    HAS_OPENPYXL = False
    load_workbook = None
    Workbook = None

from core.db_manager import DatabaseManager
from core.stock_manager import StockManager
from ui.date_widgets import create_tr_date_widget, open_date_dropdown
from ui.report_exporter import export_report_excel, export_report_pdf, print_report_pdf
from ui.ui_helpers import fmt_date

# ─── Renk Paleti ────────────────────────────────────────────
BG       = "#1a1f2e"
BG2      = "#242938"
BG3      = "#2d3347"
CARD     = "#1e2333"
ACCENT   = "#3b82f6"
ACCENT2  = "#10b981"
ACCENT3  = "#f59e0b"
DANGER   = "#ef4444"
TEXT     = "#e2e8f0"
TEXT2    = "#94a3b8"
BORDER   = "#334155"
WHITE    = "#ffffff"
GREEN_BG = "#064e3b"
GREEN_FG = "#34d399"
RED_BG   = "#7f1d1d"
RED_FG   = "#fca5a5"
YEL_BG   = "#78350f"
YEL_FG   = "#fcd34d"

FONT_TITLE = ("Segoe UI", 13, "bold")
FONT_HEAD  = ("Segoe UI", 10, "bold")
FONT_BODY  = ("Segoe UI", 9)
FONT_SMALL = ("Segoe UI", 8)
FONT_BIG   = ("Segoe UI", 22, "bold")
FONT_MED   = ("Segoe UI", 14, "bold")


def _btn(parent, text, cmd, bg=ACCENT, fg=WHITE, width=None, padx=14, pady=5):
    kw = dict(text=text, command=cmd, bg=bg, fg=fg,
              font=FONT_HEAD, relief="flat", activebackground=bg,
              activeforeground=fg, cursor="hand2", padx=padx, pady=pady)
    if width:
        kw["width"] = width
    b = tk.Button(parent, **kw)
    b.bind("<Enter>", lambda e: b.config(bg=_lighten(bg)))
    b.bind("<Leave>", lambda e: b.config(bg=bg))
    return b


def _lighten(hex_color, amount=20):
    try:
        h = hex_color.lstrip("#")
        rgb = [min(255, int(h[i:i+2], 16) + amount) for i in (0, 2, 4)]
        return "#{:02x}{:02x}{:02x}".format(*rgb)
    except Exception:
        return hex_color


def _label(parent, text, font=FONT_BODY, fg=TEXT, bg=None, **kw):
    return tk.Label(parent, text=text, font=font, fg=fg,
                    bg=bg or parent.cget("bg"), **kw)


def _safe_num(v, default=0.0):
    try:
        if v is None:
            return default
        if isinstance(v, (int, float)):
            return float(v)
        s = str(v).strip()
        if not s:
            return default
        if "." in s and "," in s:
            s = s.replace(".", "").replace(",", ".")
        elif "," in s:
            s = s.replace(",", ".")
        return float(s)
    except Exception:
        return default


def _fmt_tr_num(v, digits=2):
    try:
        f = round(_safe_num(v, 0.0), digits)
        s = f"{f:,.{digits}f}"
        return s.replace(",", "__TMP__").replace(".", ",").replace("__TMP__", ".")
    except Exception:
        return f"{0:.{digits}f}".replace(".", ",")


def _parse_form_date(value) -> datetime:
    text = str(value or "").strip()
    if not text:
        raise ValueError("Tarih boş")
    for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d.%m.%y"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise ValueError(f"Geçersiz tarih: {text}")


class StokTakipForm(tk.Toplevel):

    def __init__(self, parent, db_manager: DatabaseManager):
        super().__init__(parent)
        try:
            self.withdraw()
        except Exception:
            pass
        self.parent   = parent
        self.db_manager = db_manager
        try:
            self.stock = StockManager(db_manager)
        except Exception as _sm_err:
            logger.warning("StockManager başlatılamadı: %s", _sm_err)
            self.stock = None

        # ── widget referansları ──
        self.tree_stok: Optional[ttk.Treeview] = None
        self.tree_hareket: Optional[ttk.Treeview] = None
        self.tree_siparis: Optional[ttk.Treeview] = None

        # ── giriş değişkenleri ──
        self.var_urun_kodu   = tk.StringVar()
        self.var_miktar      = tk.StringVar()
        self.var_aciklama    = tk.StringVar()
        self.var_islem_tip   = tk.StringVar(value="GIRIS")
        self.var_hareket_tarih = tk.StringVar(value=datetime.now().strftime("%d.%m.%Y"))

        # ── yeni ürün ──
        self.var_yeni_kod     = tk.StringVar()
        self.var_yeni_ad      = tk.StringVar()
        self.var_yeni_birim   = tk.StringVar(value="m")
        self.var_yeni_tip     = tk.StringVar(value="PVC")
        self.var_yeni_renk    = tk.StringVar()
        self.var_yeni_baslangic = tk.StringVar(value="0")
        self.var_yeni_kritik  = tk.StringVar(value="0")

        # ── hareket geçmişi filtre ──
        self.var_filtre_kod   = tk.StringVar()
        self.var_filtre_tip   = tk.StringVar(value="TÜMÜ")

        # ── sipariş düşüm filtre ──
        self.var_sip_filtre   = tk.StringVar()
        self.var_cok_satan_donem = tk.StringVar(value="SON 90 GÜN")
        today = date.today()
        self.var_cok_satan_bas = tk.StringVar(value=(today - timedelta(days=89)).strftime("%d.%m.%Y"))
        self.var_cok_satan_bit = tk.StringVar(value=today.strftime("%d.%m.%Y"))

        # ── özet kartları ──
        self._kart_labels: dict = {}

        # ── alarm ──
        self._alarm_active = False
        self._alarm_on     = False
        self._alarm_items  = set()
        self._current_products: List[Dict[str, Any]] = []
        self._stok_search_after_id = None
        self._loading_started_at = 0.0
        self._loading_timer_id = None
        self._active_loads = 0
        self._load_token = 0

        self._mds_close_button_installed = True  # Kendi KAPAT butonu var
        self._configure_window()
        self._build_layout()
        self.after(60, self._load_stok)
        self.after(140, self._load_hareket)
        self.after(220, self._load_siparis_dusumler)

    # ═══════════════════════════════════════════════════════════
    def _configure_window(self):
        self.title("MDS — Stok Takip Sistemi")
        self.configure(bg=BG)
        self.resizable(True, True)
        try:
            self.state("zoomed")
        except Exception:
            self.geometry(f"{self.winfo_screenwidth()}x{self.winfo_screenheight()}+0+0")
        try:
            self.iconbitmap("assets/modeks.ico")
        except Exception:
            pass
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _require_stock_manager(self, action_text: str) -> bool:
        if self.stock is not None:
            return True
        messagebox.showerror(
            "Hata",
            f"{action_text} için stok modülü hazır değil.\n"
            "SQL Server bağlantısını kontrol edip ekranı yeniden açın.",
            parent=self,
        )
        return False

    # ═══════════════════════════════════════════════════════════
    def _build_layout(self):
        # ── başlık ──
        hdr = tk.Frame(self, bg=BG2, height=56)
        hdr.pack(fill="x")
        hdr.pack_propagate(False)

        tk.Label(hdr, text="📦", font=("Segoe UI Emoji", 18),
                 bg=BG2, fg=ACCENT).pack(side="left", padx=(16, 6), pady=10)
        _label(hdr, "STOK TAKİP SİSTEMİ", font=FONT_TITLE,
               fg=WHITE, bg=BG2).pack(side="left", pady=10)

        self._pbar = ttk.Progressbar(hdr, mode="indeterminate", length=140)
        self._pbar.pack(side="left", padx=(18, 6), pady=16)
        self._pbar.pack_forget()
        self.lbl_load_status = tk.Label(
            hdr, text="", font=("Segoe UI", 9, "bold"),
            bg=BG2, fg=YEL_FG, anchor="w"
        )
        self.lbl_load_status.pack(side="left", padx=(0, 10), pady=10)

        _btn(hdr, "✕ KAPAT", self._on_close, bg=DANGER, padx=18, pady=8
             ).pack(side="right", padx=16, pady=10)
        _btn(hdr, "🔄 Yenile", self._refresh_all, bg=BG3, padx=14, pady=8
             ).pack(side="right", padx=4, pady=10)
        _btn(hdr, "⚡ Index", self._indexleri_ac, bg=ACCENT3, padx=14, pady=8
             ).pack(side="right", padx=4, pady=10)
        _btn(hdr, "🏆 Çok Satanlar", self._open_cok_satanlar_report, bg="#7c3aed", padx=14, pady=8
             ).pack(side="right", padx=4, pady=10)

        # ── özet bantı ──
        self._build_summary_bar()

        # ── notebook ──
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("Dark.TNotebook",
                        background=BG, borderwidth=0, tabmargins=[0, 0, 0, 0])
        style.configure("Dark.TNotebook.Tab",
                        background=BG3, foreground=TEXT2,
                        font=FONT_HEAD, padding=[18, 8], borderwidth=0)
        style.map("Dark.TNotebook.Tab",
                  background=[("selected", ACCENT)],
                  foreground=[("selected", WHITE)])

        nb = ttk.Notebook(self, style="Dark.TNotebook")
        nb.pack(fill="both", expand=True, padx=10, pady=(6, 10))

        tab1 = tk.Frame(nb, bg=BG)
        tab2 = tk.Frame(nb, bg=BG)
        tab3 = tk.Frame(nb, bg=BG)

        nb.add(tab1, text="  📋 STOK KARTI  ")
        nb.add(tab2, text="  📜 HAREKET GEÇMİŞİ  ")
        nb.add(tab3, text="  ✅ SİPARİŞ STOK DÜŞÜM  ")

        self._build_tab_stok(tab1)
        self._build_tab_hareket(tab2)
        self._build_tab_siparis(tab3)

    # ── ÖZET BANTI ──────────────────────────────────────────
    def _build_summary_bar(self):
        bar = tk.Frame(self, bg=BG2, height=72)
        bar.pack(fill="x", padx=10, pady=(4, 0))
        bar.pack_propagate(False)

        kart_data = [
            ("mdf",    "🪵 MDF",    "0.00 m²",  ACCENT),
            ("tutkal", "🧴 TUTKAL", "0.00 kg",  ACCENT2),
            ("pvc",    "🎨 PVC",    "0 çeşit",  ACCENT3),
            ("kritik", "⚠️ KRİTİK", "0 ürün",   DANGER),
        ]
        for key, baslik, deger, renk in kart_data:
            kart = tk.Frame(bar, bg=BG3, relief="flat")
            kart.pack(side="left", padx=(8, 4), pady=8, ipadx=16, ipady=4)

            tk.Label(kart, text=baslik, font=FONT_SMALL,
                     fg=TEXT2, bg=BG3).pack()
            lbl = tk.Label(kart, text=deger, font=FONT_MED,
                           fg=renk, bg=BG3)
            lbl.pack()
            self._kart_labels[key] = lbl

    # ═══════════════════════════════════════════════════════════
    # SEKME 1 — STOK KARTI
    # ═══════════════════════════════════════════════════════════
    def _build_tab_stok(self, parent):
        # Sol panel: form
        left = tk.Frame(parent, bg=BG, width=360)
        left.pack(side="left", fill="y", padx=(0, 6), pady=6)
        left.pack_propagate(False)

        # Sağ panel: tablo
        right = tk.Frame(parent, bg=BG)
        right.pack(side="left", fill="both", expand=True, pady=6)

        self._build_hareket_form(left)
        self._build_urun_form(left)
        self._build_stok_tree(right)

    def _card(self, parent, baslik):
        frame = tk.Frame(parent, bg=CARD, relief="flat")
        frame.pack(fill="x", padx=6, pady=(0, 6), ipadx=8, ipady=6)
        _label(frame, baslik, font=FONT_HEAD, fg=ACCENT, bg=CARD
               ).pack(anchor="w", padx=8, pady=(6, 4))
        sep = tk.Frame(frame, bg=BORDER, height=1)
        sep.pack(fill="x", padx=8, pady=(0, 8))
        return frame

    def _build_hareket_form(self, parent):
        # Dış kart: pack ile yerleştir
        outer = tk.Frame(parent, bg=CARD, relief="flat")
        outer.pack(fill="x", padx=6, pady=(0, 6), ipadx=8, ipady=6)
        _label(outer, "⬆⬇  STOK HAREKETİ", font=FONT_HEAD, fg=ACCENT, bg=CARD
               ).pack(anchor="w", padx=8, pady=(6, 2))
        tk.Frame(outer, bg=BORDER, height=1).pack(fill="x", padx=8, pady=(0, 6))

        # İç grid frame
        card = tk.Frame(outer, bg=CARD)
        card.pack(fill="x", padx=4)

        ent_style = dict(bg=BG3, fg=TEXT, insertbackground=TEXT,
                         relief="flat", font=FONT_BODY, bd=0,
                         highlightthickness=1, highlightbackground=BORDER,
                         highlightcolor=ACCENT)

        # Ürün kodu
        _label(card, "Ürün Kodu:", font=FONT_SMALL, fg=TEXT2, bg=CARD
               ).grid(row=0, column=0, sticky="e", padx=(8,4), pady=3)
        tk.Entry(card, textvariable=self.var_urun_kodu,
                 width=22, **ent_style
                 ).grid(row=0, column=1, sticky="ew", padx=(0,8), pady=3)

        # Miktar
        _label(card, "Miktar:", font=FONT_SMALL, fg=TEXT2, bg=CARD
               ).grid(row=1, column=0, sticky="e", padx=(8,4), pady=3)
        tk.Entry(card, textvariable=self.var_miktar,
                 width=12, **ent_style
                 ).grid(row=1, column=1, sticky="ew", padx=(0,8), pady=3)

        # Giriş/Çıkış
        rb_frame = tk.Frame(card, bg=CARD)
        rb_frame.grid(row=2, column=0, columnspan=2, padx=8, pady=4, sticky="w")
        for txt, val, color in [("📥 Giriş","GIRIS",GREEN_FG), ("📤 Çıkış","CIKIS",RED_FG)]:
            tk.Radiobutton(rb_frame, text=txt, variable=self.var_islem_tip,
                           value=val, bg=CARD, fg=color, selectcolor=BG3,
                           activebackground=CARD, activeforeground=color,
                           font=FONT_BODY).pack(side="left", padx=(0, 12))

        # Açıklama
        _label(card, "Açıklama:", font=FONT_SMALL, fg=TEXT2, bg=CARD
               ).grid(row=3, column=0, sticky="e", padx=(8,4), pady=3)
        tk.Entry(card, textvariable=self.var_aciklama,
                 width=22, **ent_style
                 ).grid(row=3, column=1, sticky="ew", padx=(0,8), pady=3)

        # Tarih
        _label(card, "Tarih:", font=FONT_SMALL, fg=TEXT2, bg=CARD
               ).grid(row=4, column=0, sticky="e", padx=(8,4), pady=3)
        cal = create_tr_date_widget(
            card,
            textvariable=self.var_hareket_tarih,
            width=14,
            font=("Segoe UI", 10, "bold"),
            entry_bg=BG3,
            entry_fg=WHITE,
            entry_border=ACCENT,
            focus_border="#67E8F9",
            calendar_bg=CARD,
            calendar_fg=WHITE,
            header_bg=ACCENT,
            header_fg="#ffffff",
            select_bg=ACCENT2,
            select_fg="#ffffff",
            weekend_fg="#bfdbfe",
            other_bg=BG2,
            other_fg=TEXT2,
            fallback_bg=BG3,
            fallback_fg=WHITE,
            fallback_border=ACCENT,
        )
        cal.grid(row=4, column=1, sticky="ew", padx=(0,8), pady=3)
        cal_popup_btn = tk.Button(
            card,
            text="📅",
            font=FONT_SMALL,
            bg=ACCENT,
            fg=WHITE,
            activebackground=ACCENT2,
            activeforeground=WHITE,
            relief="flat",
            bd=0,
            padx=6,
            pady=3,
            cursor="hand2",
        )
        cal_popup_btn.configure(command=lambda w=cal, a=cal_popup_btn: open_date_dropdown(w, anchor_widget=a))
        cal_popup_btn.grid(row=4, column=2, sticky="w", padx=(0,8), pady=3)

        card.grid_columnconfigure(1, weight=1)

        _btn(card, "💾 HAREKETİ KAYDET", self._save_hareket,
             bg=ACCENT2, pady=6
             ).grid(row=5, column=0, columnspan=2, padx=8, pady=(8,4), sticky="ew")


    def _build_urun_form(self, parent):
        # Dış kart: pack
        outer = tk.Frame(parent, bg=CARD, relief="flat")
        outer.pack(fill="x", padx=6, pady=(0, 6), ipadx=8, ipady=6)
        _label(outer, "🆕  YENİ ÜRÜN / GÜNCELLE", font=FONT_HEAD, fg=ACCENT, bg=CARD
               ).pack(anchor="w", padx=8, pady=(6, 2))
        tk.Frame(outer, bg=BORDER, height=1).pack(fill="x", padx=8, pady=(0, 6))

        card = tk.Frame(outer, bg=CARD)
        card.pack(fill="x", padx=4)

        ent_style = dict(bg=BG3, fg=TEXT, insertbackground=TEXT,
                         relief="flat", font=FONT_BODY, bd=0,
                         highlightthickness=1, highlightbackground=BORDER,
                         highlightcolor=ACCENT)

        fields = [
            ("Ürün Kodu:",     self.var_yeni_kod),
            ("Ürün Adı:",      self.var_yeni_ad),
            ("Renk:",          self.var_yeni_renk),
            ("Başlangıç St.:", self.var_yeni_baslangic),
            ("Kritik Seviye:", self.var_yeni_kritik),
        ]
        for i, (lbl_txt, var) in enumerate(fields):
            _label(card, lbl_txt, font=FONT_SMALL, fg=TEXT2, bg=CARD
                   ).grid(row=i, column=0, sticky="e", padx=(8, 4), pady=2)
            tk.Entry(card, textvariable=var, width=20, **ent_style
                     ).grid(row=i, column=1, columnspan=3,
                            sticky="ew", padx=(0, 8), pady=2)

        r = len(fields)
        _label(card, "Tip:", font=FONT_SMALL, fg=TEXT2, bg=CARD
               ).grid(row=r, column=0, sticky="e", padx=(8, 4), pady=2)
        ttk.Combobox(card, textvariable=self.var_yeni_tip,
                     values=["PVC", "MDF", "TUTKAL", "DİĞER"],
                     state="readonly", width=10
                     ).grid(row=r, column=1, sticky="w", padx=(0, 4), pady=2)

        _label(card, "Birim:", font=FONT_SMALL, fg=TEXT2, bg=CARD
               ).grid(row=r, column=2, sticky="e", padx=(4, 4), pady=2)
        ttk.Combobox(card, textvariable=self.var_yeni_birim,
                     values=["m", "m2", "kg", "adet"],
                     state="readonly", width=6
                     ).grid(row=r, column=3, sticky="w", padx=(0, 8), pady=2)

        card.grid_columnconfigure(1, weight=1)
        card.grid_columnconfigure(3, weight=1)

        btn_row1 = tk.Frame(card, bg=CARD)
        btn_row1.grid(row=r+1, column=0, columnspan=4, padx=8, pady=(8, 4), sticky="ew")
        _btn(btn_row1, "💾 KAYDET / GÜNCELLE", self._save_product, bg=ACCENT, pady=5
             ).pack(side="left", fill="x", expand=True)
        _btn(btn_row1, "🗑 SİL", self._delete_product, bg=DANGER, pady=5
             ).pack(side="left", fill="x", expand=True, padx=(6, 0))

        btn_row2 = tk.Frame(card, bg=CARD)
        btn_row2.grid(row=r+2, column=0, columnspan=4, padx=8, pady=(4, 4), sticky="ew")
        _btn(btn_row2, "📥 CSV IMPORT", self._import_csv, bg=ACCENT2, pady=5
             ).pack(side="left", fill="x", expand=True)
        _btn(btn_row2, "📤 CSV EXPORT", self._export_csv, bg=ACCENT3, pady=5
             ).pack(side="left", fill="x", expand=True, padx=6)

        btn_row3 = tk.Frame(card, bg=CARD)
        btn_row3.grid(row=r+3, column=0, columnspan=4, padx=8, pady=(4, 4), sticky="ew")
        _btn(btn_row3, "📗 EXCEL YÜKLE", self._import_excel, bg=ACCENT2, pady=5
             ).pack(side="left", fill="x", expand=True)
        _btn(btn_row3, "📘 EXCEL EXPORT", self._export_excel, bg=BG3, pady=5
             ).pack(side="left", fill="x", expand=True, padx=6)

    def _build_stok_tree(self, parent):
        # Arama
        srch = tk.Frame(parent, bg=BG)
        srch.pack(fill="x", padx=4, pady=(0,4))

        # ── Primary Search (Left) ────────────────────────
        search_frame = tk.Frame(srch, bg=BG)
        search_frame.pack(side="left", padx=(0, 16))

        _label(search_frame, "🔍 Arama:", fg=TEXT2, bg=BG, font=FONT_SMALL).pack(side="left", padx=(0,4))
        self.var_stok_arama = tk.StringVar()
        self.var_stok_arama.trace_add("write", lambda *a: self._schedule_load_stok())
        ent = tk.Entry(search_frame, textvariable=self.var_stok_arama,
                       bg=BG3, fg=TEXT, insertbackground=TEXT,
                       relief="flat", font=FONT_BODY, width=24,
                       highlightthickness=1, highlightbackground=BORDER)
        ent.pack(side="left", padx=(0,8))

        # ── Secondary Actions (Right) ───────────────────
        action_frame = tk.Frame(srch, bg=BG)
        action_frame.pack(side="right", padx=(0, 4))

        # Treeview
        cols = ("kod","ad","tip","renk","birim","giren","cikan","stok","kritik","guncelleme")
        self.tree_stok = self._make_tree(parent, cols, [
            ("kod",       "Ürün Kodu",      140),
            ("ad",        "Ürün Adı",        220),
            ("tip",       "Tip",              60),
            ("renk",      "Renk",            180),
            ("birim",     "Birim",            55),
            ("giren",     "Giren",            90),
            ("cikan",     "Çıkan",            90),
            ("stok",      "KALAN",           100),
            ("kritik",    "Kritik",           80),
            ("guncelleme","Güncelleme",      140),
        ])
        self.tree_stok.bind("<<TreeviewSelect>>", self._on_stok_select)

        style = ttk.Style()
        style.configure("Stok.Treeview",
                        background=CARD, foreground=TEXT,
                        fieldbackground=CARD, font=FONT_BODY,
                        rowheight=24, borderwidth=0)
        style.configure("Stok.Treeview.Heading",
                        background=BG3, foreground=ACCENT,
                        font=FONT_HEAD, relief="flat")
        style.map("Stok.Treeview",
                  background=[("selected", ACCENT)],
                  foreground=[("selected", WHITE)])
        self.tree_stok.configure(style="Stok.Treeview")
        self.tree_stok.tag_configure("kritik_on",  background=RED_BG,  foreground=RED_FG)
        self.tree_stok.tag_configure("kritik_off", background=YEL_BG,  foreground=YEL_FG)
        self.tree_stok.tag_configure("normal",     background=CARD,    foreground=TEXT)
        self.tree_stok.tag_configure("pozitif",    background=GREEN_BG,foreground=GREEN_FG)

    # ═══════════════════════════════════════════════════════════
    # SEKME 2 — HAREKET GEÇMİŞİ
    # ═══════════════════════════════════════════════════════════
    def _build_tab_hareket(self, parent):
        # Filtre
        filtre = tk.Frame(parent, bg=BG2)
        filtre.pack(fill="x", padx=8, pady=6)

        _label(filtre, "Ürün Kodu:", fg=TEXT2, bg=BG2, font=FONT_SMALL).pack(side="left", padx=(8,4))
        ent_style = dict(bg=BG3, fg=TEXT, insertbackground=TEXT,
                         relief="flat", font=FONT_BODY, width=20,
                         highlightthickness=1, highlightbackground=BORDER)
        tk.Entry(filtre, textvariable=self.var_filtre_kod,
                 **ent_style).pack(side="left", padx=(0,12))

        _label(filtre, "Tür:", fg=TEXT2, bg=BG2, font=FONT_SMALL).pack(side="left", padx=(0,4))
        cmb = ttk.Combobox(filtre, textvariable=self.var_filtre_tip,
                           values=["TÜMÜ","GIRIS","CIKIS","ONAY"], state="readonly", width=10)
        cmb.pack(side="left", padx=(0,8))

        _btn(filtre, "🔍 Filtrele", self._load_hareket, bg=ACCENT, pady=4
             ).pack(side="left", padx=(0,8))
        _btn(filtre, "🗑 Temizle", self._clear_hareket_filter, bg=BG3, pady=4
             ).pack(side="left")

        # Tablo
        cols = ("tarih","urun","tur","miktar","birim","aciklama","siparis","kullanici")
        self.tree_hareket = self._make_tree(parent, cols, [
            ("tarih",    "Tarih",         140),
            ("urun",     "Ürün Kodu",     160),
            ("tur",      "Tür",            70),
            ("miktar",   "Miktar",         90),
            ("birim",    "Birim",           55),
            ("aciklama", "Açıklama",       260),
            ("siparis",  "Sipariş No",     100),
            ("kullanici","Kullanıcı",       90),
        ])

        style = ttk.Style()
        style.configure("Har.Treeview",
                        background=CARD, foreground=TEXT,
                        fieldbackground=CARD, font=FONT_BODY,
                        rowheight=22, borderwidth=0)
        style.configure("Har.Treeview.Heading",
                        background=BG3, foreground=ACCENT,
                        font=FONT_HEAD, relief="flat")
        style.map("Har.Treeview",
                  background=[("selected", ACCENT)],
                  foreground=[("selected", WHITE)])
        self.tree_hareket.configure(style="Har.Treeview")
        self.tree_hareket.tag_configure("giris", foreground=GREEN_FG)
        self.tree_hareket.tag_configure("cikis", foreground=RED_FG)
        self.tree_hareket.tag_configure("onay",  foreground=YEL_FG)

    # ═══════════════════════════════════════════════════════════
    # SEKME 3 — SİPARİŞ STOK DÜŞÜM
    # ═══════════════════════════════════════════════════════════
    def _build_tab_siparis(self, parent):
        # Üst araç çubuğu
        toolbar = tk.Frame(parent, bg=BG2)
        toolbar.pack(fill="x", padx=8, pady=6)

        _label(toolbar, "Sipariş No:", fg=TEXT2, bg=BG2, font=FONT_SMALL
               ).pack(side="left", padx=(8,4))
        ent_style = dict(bg=BG3, fg=TEXT, insertbackground=TEXT,
                         relief="flat", font=FONT_BODY, width=16,
                         highlightthickness=1, highlightbackground=BORDER)
        tk.Entry(toolbar, textvariable=self.var_sip_filtre,
                 **ent_style).pack(side="left", padx=(0,8))

        _btn(toolbar, "🔍 Ara", self._load_siparis_dusumler, bg=ACCENT, pady=4
             ).pack(side="left", padx=(0,4))
        _btn(toolbar, "🔄 Tümünü Getir", self._load_siparis_dusumler, bg=BG3, pady=4
             ).pack(side="left", padx=(0,12))

        _btn(toolbar, "🩺 ESKİ VERİ KONTROL",
             self._run_legacy_data_check, bg=ACCENT3, pady=4
             ).pack(side="right", padx=(0,8))

        # Stok düşüm butonu
        _btn(toolbar, "⬇ STOK DÜŞÜMÜ UYGULA",
             self._manuel_stok_dusumu, bg=DANGER, pady=4
             ).pack(side="right", padx=(0,8))

        # İstatistik bandı
        self._sip_stat_frame = tk.Frame(parent, bg=BG2)
        self._sip_stat_frame.pack(fill="x", padx=8, pady=(0,4))
        self._sip_stat_label = _label(self._sip_stat_frame, "",
                                      fg=TEXT2, bg=BG2, font=FONT_SMALL)
        self._sip_stat_label.pack(side="left", padx=8)

        # Tablo
        cols = ("sipno","musteri","model","m2","stok_dusuldu","dusum_tarihi","hatalar")
        self.tree_siparis = self._make_tree(parent, cols, [
            ("sipno",       "Sipariş No",    100),
            ("musteri",     "Müşteri",        200),
            ("model",       "Model",          160),
            ("m2",          "Toplam m²",       90),
            ("stok_dusuldu","Stok Düşüldü",   100),
            ("dusum_tarihi","Düşüm Tarihi",   140),
            ("hatalar",     "Notlar",          260),
        ])

        style = ttk.Style()
        style.configure("Sip.Treeview",
                        background=CARD, foreground=TEXT,
                        fieldbackground=CARD, font=FONT_BODY,
                        rowheight=24, borderwidth=0)
        style.configure("Sip.Treeview.Heading",
                        background=BG3, foreground=ACCENT,
                        font=FONT_HEAD, relief="flat")
        style.map("Sip.Treeview",
                  background=[("selected", ACCENT)],
                  foreground=[("selected", WHITE)])
        self.tree_siparis.configure(style="Sip.Treeview")
        self.tree_siparis.tag_configure("dusuldu",   background=GREEN_BG, foreground=GREEN_FG)
        self.tree_siparis.tag_configure("bekliyor",  background=YEL_BG,  foreground=YEL_FG)
        self.tree_siparis.tag_configure("hata",      background=RED_BG,  foreground=RED_FG)

    # ═══════════════════════════════════════════════════════════
    # YARDIMCI — TREEVIEW OLUŞTUR
    # ═══════════════════════════════════════════════════════════
    def _make_tree(self, parent, cols, headers):
        frame = tk.Frame(parent, bg=BG)
        frame.pack(fill="both", expand=True, padx=4, pady=(0,4))

        vsb = ttk.Scrollbar(frame, orient="vertical")
        hsb = ttk.Scrollbar(frame, orient="horizontal")
        tree = ttk.Treeview(frame, columns=cols, show="headings",
                            selectmode="browse",
                            yscrollcommand=vsb.set,
                            xscrollcommand=hsb.set)
        vsb.config(command=tree.yview)
        hsb.config(command=tree.xview)

        vsb.pack(side="right", fill="y")
        hsb.pack(side="bottom", fill="x")
        tree.pack(fill="both", expand=True)

        for col, text, width in headers:
            tree.heading(col, text=text,
                         command=lambda c=col: self._sort_tree(tree, c))
            tree.column(col, width=width, anchor="center", minwidth=50)

        return tree

    # ═══════════════════════════════════════════════════════════
    # ÇOK SATAN RENK / MODEL RAPORU
    # ═══════════════════════════════════════════════════════════
    def _open_cok_satanlar_report(self):
        try:
            old = getattr(self, "_cok_satanlar_win", None)
            if old is not None and old.winfo_exists():
                old.lift()
                old.focus_force()
                return
        except Exception:
            pass

        win = tk.Toplevel(self)
        self._cok_satanlar_win = win
        win.title("Çok Satan Renkler ve Modeller")
        win.configure(bg=BG)
        win.geometry("1180x760")
        win.minsize(980, 620)
        try:
            win.state("zoomed")
        except Exception:
            pass

        header = tk.Frame(win, bg=BG2, height=58)
        header.pack(fill="x")
        header.pack_propagate(False)
        _label(header, "🏆 ÇOK SATAN RENKLER / MODELLER", font=FONT_TITLE, fg=WHITE, bg=BG2
               ).pack(side="left", padx=18, pady=14)
        _btn(header, "✕ Kapat", win.destroy, bg=DANGER, padx=16, pady=7
             ).pack(side="right", padx=14, pady=10)
        _btn(header, "🔄 Yenile", lambda: _refresh(), bg=ACCENT, padx=14, pady=7
             ).pack(side="right", padx=4, pady=10)
        _btn(header, "🖨 Yazdır", lambda: _print_report(), bg=BG3, padx=14, pady=7
             ).pack(side="right", padx=4, pady=10)
        _btn(header, "📄 PDF", lambda: _export_pdf(), bg="#dc2626", padx=14, pady=7
             ).pack(side="right", padx=4, pady=10)
        _btn(header, "📊 Excel", lambda: _export_excel(), bg=ACCENT2, padx=14, pady=7
             ).pack(side="right", padx=4, pady=10)

        controls = tk.Frame(win, bg=BG)
        controls.pack(fill="x", padx=14, pady=(10, 6))
        period_frame = tk.Frame(controls, bg=BG)
        period_frame.pack(fill="x")
        range_frame = tk.Frame(controls, bg=BG)
        range_frame.pack(fill="x", pady=(8, 0))
        custom_range_after = {"id": None}
        custom_range_suspended = {"value": False}

        def _sync_period_dates(period: str):
            custom_range_suspended["value"] = True
            try:
                start, end = self._best_seller_period_range(period)
                if start:
                    self.var_cok_satan_bas.set(start.strftime("%d.%m.%Y"))
                if end:
                    self.var_cok_satan_bit.set((end - timedelta(days=1)).strftime("%d.%m.%Y"))
                if str(period or "").upper().strip() == "TÜMÜ":
                    self.var_cok_satan_bas.set("")
                    self.var_cok_satan_bit.set("")
            except Exception:
                pass
            finally:
                custom_range_suspended["value"] = False

        def _apply_custom_range():
            custom_range_after["id"] = None
            try:
                start = _parse_form_date(self.var_cok_satan_bas.get()).date()
                end = _parse_form_date(self.var_cok_satan_bit.get()).date()
                if end < start:
                    messagebox.showwarning(
                        "Tarih Aralığı",
                        "Bitiş tarihi başlangıç tarihinden önce olamaz.",
                        parent=win,
                    )
                    return
            except Exception:
                messagebox.showwarning(
                    "Tarih Aralığı",
                    "Başlangıç ve bitiş tarihini GG.AA.YYYY formatında girin.",
                    parent=win,
                )
                return
            self.var_cok_satan_donem.set("ÖZEL")
            _refresh()

        def _schedule_custom_range(*_args):
            if custom_range_suspended["value"]:
                return
            start_text = (self.var_cok_satan_bas.get() or "").strip()
            end_text = (self.var_cok_satan_bit.get() or "").strip()
            if len(start_text) != 10 or len(end_text) != 10:
                return
            if custom_range_after["id"]:
                try:
                    win.after_cancel(custom_range_after["id"])
                except Exception:
                    pass
            custom_range_after["id"] = win.after(450, _apply_custom_range)

        def _date_input(parent, title: str, var: tk.StringVar):
            wrap = tk.Frame(parent, bg=BG)
            wrap.pack(side="left", padx=(0, 10))
            _label(wrap, title, fg=TEXT2, bg=BG, font=FONT_SMALL).pack(side="left", padx=(0, 5))
            entry = create_tr_date_widget(
                wrap,
                textvariable=var,
                width=12,
                font=("Segoe UI", 9, "bold"),
                entry_bg=BG3,
                entry_fg=WHITE,
                entry_border=BORDER,
                focus_border=ACCENT,
                calendar_bg=CARD,
                calendar_fg=WHITE,
                header_bg=ACCENT,
                header_fg=WHITE,
                select_bg=ACCENT2,
                select_fg=WHITE,
                weekend_fg="#bfdbfe",
                other_bg=BG2,
                other_fg=TEXT2,
                fallback_bg=BG3,
                fallback_fg=WHITE,
                fallback_border=BORDER,
                on_change=lambda e=None: _schedule_custom_range(),
            )
            entry.pack(side="left")
            for event_name in ("<KeyRelease>", "<FocusOut>", "<Return>", "<<ModeksDateChanged>>"):
                try:
                    entry.bind(event_name, lambda e: _schedule_custom_range(), add="+")
                except Exception:
                    pass
            cal_btn = tk.Button(
                wrap,
                text="📅",
                font=FONT_SMALL,
                bg=ACCENT,
                fg=WHITE,
                activebackground=ACCENT2,
                activeforeground=WHITE,
                relief="flat",
                bd=0,
                padx=6,
                pady=2,
                cursor="hand2",
            )
            cal_btn.configure(command=lambda w=entry, a=cal_btn: open_date_dropdown(w, anchor_widget=a))
            cal_btn.pack(side="left", padx=(4, 0))
            return entry

        _label(period_frame, "Dönem:", fg=TEXT2, bg=BG, font=FONT_HEAD).pack(side="left", padx=(0, 8))
        for period in ("BUGÜN", "BU HAFTA", "BU AY", "SON 90 GÜN", "BU YIL", "TÜMÜ"):
            def _set_period(p=period):
                self.var_cok_satan_donem.set(p)
                _sync_period_dates(p)
                _refresh()
            _btn(
                period_frame,
                period,
                _set_period,
                bg=ACCENT if self.var_cok_satan_donem.get() == period else BG3,
                fg=WHITE,
                padx=10,
                pady=4,
            ).pack(side="left", padx=(0, 5))

        _label(range_frame, "Tarih Aralığı:", fg=TEXT2, bg=BG, font=FONT_HEAD).pack(side="left", padx=(0, 8))
        _date_input(range_frame, "Başlangıç", self.var_cok_satan_bas)
        _date_input(range_frame, "Bitiş", self.var_cok_satan_bit)
        try:
            self.var_cok_satan_bas.trace_add("write", _schedule_custom_range)
            self.var_cok_satan_bit.trace_add("write", _schedule_custom_range)
        except Exception:
            pass
        _btn(
            range_frame,
            "📅 Aralığı Uygula",
            _apply_custom_range,
            bg=ACCENT2 if self.var_cok_satan_donem.get() == "ÖZEL" else "#0f766e",
            fg=WHITE,
            padx=12,
            pady=4,
        ).pack(side="left", padx=(4, 0))

        summary = tk.Frame(win, bg=BG2, height=72)
        summary.pack(fill="x", padx=14, pady=(0, 8))
        summary.pack_propagate(False)
        summary_vars = {
            "orders": tk.StringVar(value="0 sipariş"),
            "m2": tk.StringVar(value="0,00 m²"),
            "color": tk.StringVar(value="-"),
            "model": tk.StringVar(value="-"),
        }
        for title, key, color in (
            ("Toplam Sipariş", "orders", ACCENT),
            ("Toplam m²", "m2", ACCENT2),
            ("Lider Renk", "color", ACCENT3),
            ("Lider Model", "model", "#a78bfa"),
        ):
            card = tk.Frame(summary, bg=BG3)
            card.pack(side="left", padx=(8, 4), pady=8, ipadx=16, ipady=4)
            _label(card, title, font=FONT_SMALL, fg=TEXT2, bg=BG3).pack()
            tk.Label(card, textvariable=summary_vars[key], font=FONT_MED, fg=color, bg=BG3).pack()

        status_var = tk.StringVar(value="Hazır")
        _label(win, "", bg=BG).pack_forget()
        status = tk.Label(win, textvariable=status_var, bg=BG, fg=YEL_FG, font=FONT_SMALL, anchor="w")
        status.pack(fill="x", padx=18, pady=(0, 6))

        content = tk.Frame(win, bg=BG)
        content.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        top = tk.Frame(content, bg=BG)
        top.pack(fill="both", expand=True)
        bottom = tk.Frame(content, bg=BG)
        bottom.pack(fill="both", expand=True, pady=(8, 0))

        trees = {
            "colors": self._make_best_seller_tree(top, "🎨 En Çok Satan Renkler", side="left"),
            "models": self._make_best_seller_tree(top, "🚪 En Çok Satan Modeller", side="left"),
            "combos": self._make_best_seller_tree(bottom, "🧩 En Çok Satan Model / Renk Kombinasyonları", side="top"),
        }
        current_report = {"data": None}

        def _report_caption():
            period = self.var_cok_satan_donem.get() or "SON 90 GÜN"
            if str(period).upper().strip() == "ÖZEL":
                return f"{self.var_cok_satan_bas.get() or '-'} - {self.var_cok_satan_bit.get() or '-'}"
            return period

        def _report_payload():
            data = current_report.get("data")
            if not data:
                messagebox.showwarning("Rapor", "Önce rapor verisinin yüklenmesini bekleyin.", parent=win)
                return None
            headers = ["#", "Ad", "Sipariş", "Toplam m²", "Ort. m²", "Son Sipariş"]
            titles = {
                "colors": "En Çok Satan Renkler",
                "models": "En Çok Satan Modeller",
                "combos": "En Çok Satan Model / Renk Kombinasyonları",
            }
            sections = []
            for key in ("colors", "models", "combos"):
                rows = []
                for idx, row in enumerate(data.get(key, []) or [], start=1):
                    rows.append([
                        idx,
                        row.get("name", ""),
                        f"{int(row.get('orders') or 0)} sipariş",
                        f"{_fmt_tr_num(row.get('m2', 0), 2)} m²",
                        f"{_fmt_tr_num(row.get('avg_m2', 0), 2)} m²",
                        row.get("last_date", "") or "-",
                    ])
                sections.append({"title": titles[key], "headers": headers, "rows": rows})

            summary_data = data.get("summary", {}) or {}
            summary = {
                "Dönem": _report_caption(),
                "Toplam Sipariş": f"{int(summary_data.get('orders') or 0)} sipariş",
                "Toplam m²": f"{_fmt_tr_num(summary_data.get('m2', 0), 2)} m²",
                "Lider Renk": (data.get("colors") or [{}])[0].get("name", "-") if data.get("colors") else "-",
                "Lider Model": (data.get("models") or [{}])[0].get("name", "-") if data.get("models") else "-",
            }
            title = f"MODEKS Çok Satanlar Raporu - {_report_caption()}"
            filename = f"MODEKS_Cok_Satanlar_{_report_caption().replace(' ', '_').replace('.', '-')}"
            return title, sections, summary, filename

        def _export_excel():
            payload = _report_payload()
            if not payload:
                return
            title, sections, summary, filename = payload
            export_report_excel(win, title, sections, summary=summary, default_filename=f"{filename}.xlsx")

        def _export_pdf():
            payload = _report_payload()
            if not payload:
                return
            title, sections, summary, filename = payload
            export_report_pdf(win, title, sections, summary=summary, default_filename=f"{filename}.pdf")

        def _print_report():
            payload = _report_payload()
            if not payload:
                return
            title, sections, summary, _filename = payload
            print_report_pdf(win, title, sections, summary=summary)

        def _apply_button_colors():
            try:
                selected = self.var_cok_satan_donem.get()
                for parent in (period_frame, range_frame):
                    for child in parent.winfo_children():
                        try:
                            text = str(child.cget("text") or "")
                            if text in {"BUGÜN", "BU HAFTA", "BU AY", "SON 90 GÜN", "BU YIL", "TÜMÜ"}:
                                bg = ACCENT if text == selected else BG3
                                child.config(bg=bg, activebackground=bg)
                            elif text == "📅 Aralığı Uygula":
                                bg = ACCENT2 if selected == "ÖZEL" else "#0f766e"
                                child.config(bg=bg, activebackground=bg)
                        except Exception:
                            pass
            except Exception:
                pass

        def _populate(data):
            try:
                if not win.winfo_exists():
                    return
            except Exception:
                return
            _apply_button_colors()
            current_report["data"] = data
            for key, tree in trees.items():
                try:
                    tree.delete(*tree.get_children())
                except Exception:
                    for iid in tree.get_children():
                        tree.delete(iid)
                rows = data.get(key, []) or []
                for idx, row in enumerate(rows, start=1):
                    tag = "leader" if idx == 1 else "normal"
                    tree.insert("", "end", tags=(tag,), values=(
                        idx,
                        row.get("name", ""),
                        f"{int(row.get('orders') or 0)} sipariş",
                        f"{_fmt_tr_num(row.get('m2', 0), 2)} m²",
                        f"{_fmt_tr_num(row.get('avg_m2', 0), 2)} m²",
                        row.get("last_date", "") or "-",
                    ))

            summary_data = data.get("summary", {}) or {}
            summary_vars["orders"].set(f"{int(summary_data.get('orders') or 0)} sipariş")
            summary_vars["m2"].set(f"{_fmt_tr_num(summary_data.get('m2', 0), 2)} m²")
            summary_vars["color"].set((data.get("colors") or [{}])[0].get("name", "-") if data.get("colors") else "-")
            summary_vars["model"].set((data.get("models") or [{}])[0].get("name", "-") if data.get("models") else "-")
            status_var.set(data.get("note", "Rapor hazır."))

        def _refresh():
            period = self.var_cok_satan_donem.get() or "SON 90 GÜN"
            if str(period).upper().strip() == "ÖZEL":
                caption = f"{self.var_cok_satan_bas.get() or '-'} - {self.var_cok_satan_bit.get() or '-'}"
            else:
                caption = period
            status_var.set(f"{caption} raporu hazırlanıyor...")

            def _worker():
                try:
                    data = self._fetch_cok_satanlar_data(period)
                    self._safe_after(0, lambda d=data: _populate(d))
                except Exception as exc:
                    logger.exception("Çok satanlar raporu yüklenemedi")
                    msg = str(exc)
                    self._safe_after(0, lambda m=msg: (
                        status_var.set("Rapor yüklenemedi."),
                        messagebox.showerror("Çok Satanlar", f"Rapor yüklenemedi:\n{m}", parent=win),
                    ))

            Thread(target=_worker, daemon=True).start()

        _refresh()

    def _make_best_seller_tree(self, parent, title: str, side="left"):
        frame = tk.Frame(parent, bg=CARD)
        if side == "left":
            frame.pack(side="left", fill="both", expand=True, padx=4, pady=4)
        else:
            frame.pack(fill="both", expand=True, padx=4, pady=4)
        _label(frame, title, font=FONT_HEAD, fg=ACCENT, bg=CARD).pack(anchor="w", padx=10, pady=(8, 4))
        cols = ("rank", "name", "orders", "m2", "avg", "last")
        tree = self._make_tree(frame, cols, [
            ("rank", "#", 44),
            ("name", "Ad", 260),
            ("orders", "Sipariş", 105),
            ("m2", "Toplam m²", 115),
            ("avg", "Ort. m²", 95),
            ("last", "Son Sipariş", 120),
        ])
        tree.configure(style="Sip.Treeview")
        tree.tag_configure("leader", background=GREEN_BG, foreground=GREEN_FG)
        tree.tag_configure("normal", background=CARD, foreground=TEXT)
        return tree

    def _sql_columns(self, cur, table: str) -> Dict[str, str]:
        cur.execute("SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME=?", (table,))
        return {str(r[0]).upper(): str(r[0]) for r in cur.fetchall() if r and r[0]}

    def _qcol(self, col: str, alias: str = "s") -> str:
        safe = str(col or "").replace("]", "]]")
        return f"{alias}.[{safe}]"

    def _text_expr(self, cols: Dict[str, str], candidates, alias: str = "s") -> str:
        parts = []
        for name in candidates:
            col = cols.get(str(name).upper())
            if col:
                parts.append(f"NULLIF(LTRIM(RTRIM(CONVERT(NVARCHAR(255), {self._qcol(col, alias)}))), '')")
        if not parts:
            return "''"
        return "COALESCE(" + ", ".join(parts + ["''"]) + ")"

    def _num_expr(self, cols: Dict[str, str], candidates, alias: str = "s") -> str:
        parts = []
        for name in candidates:
            col = cols.get(str(name).upper())
            if col:
                q = self._qcol(col, alias)
                parts.append(f"TRY_CONVERT(DECIMAL(18,3), {q})")
                parts.append(
                    "TRY_CONVERT(DECIMAL(18,3), "
                    f"REPLACE(REPLACE(CONVERT(NVARCHAR(60), {q}), '.', ''), ',', '.'))"
                )
        if not parts:
            return "0"
        return "COALESCE(" + ", ".join(parts + ["0"]) + ")"

    def _date_expr(self, cols: Dict[str, str], candidates, alias: str = "s") -> str:
        parts = []
        for name in candidates:
            col = cols.get(str(name).upper())
            if col:
                q = self._qcol(col, alias)
                parts.extend([
                    f"TRY_CONVERT(DATETIME, {q})",
                    f"TRY_CONVERT(DATETIME, CONVERT(NVARCHAR(50), {q}), 104)",
                    f"TRY_CONVERT(DATETIME, CONVERT(NVARCHAR(50), {q}), 120)",
                ])
        if not parts:
            return "NULL"
        return "COALESCE(" + ", ".join(parts + ["NULL"]) + ")"

    def _best_seller_period_range(self, period: str):
        today = date.today()
        key = str(period or "").upper().strip()
        if key in {"ÖZEL", "OZEL", "ARALIK", "TARİH ARALIĞI", "TARIH ARALIGI"}:
            start_text = self.var_cok_satan_bas.get().strip()
            end_text = self.var_cok_satan_bit.get().strip()
            start = _parse_form_date(start_text).date() if start_text else None
            end_day = _parse_form_date(end_text).date() if end_text else None
            if start and end_day and end_day < start:
                raise ValueError("Bitiş tarihi başlangıç tarihinden önce olamaz.")
            end = end_day + timedelta(days=1) if end_day else None
            return start, end
        if key == "BUGÜN":
            return today, today + timedelta(days=1)
        if key == "BU HAFTA":
            start = today - timedelta(days=today.weekday())
            return start, today + timedelta(days=1)
        if key == "BU AY":
            return today.replace(day=1), today + timedelta(days=1)
        if key == "BU YIL":
            return date(today.year, 1, 1), today + timedelta(days=1)
        if key == "TÜMÜ":
            return None, None
        return today - timedelta(days=90), today + timedelta(days=1)

    def _fetch_cok_satanlar_data(self, period: str) -> Dict[str, Any]:
        conn = self.db_manager.get_sql_conn()
        cur = conn.cursor()
        try:
            cols = self._sql_columns(cur, "SIPARISLER")
            if not cols:
                raise RuntimeError("SIPARISLER tablosu bulunamadı.")

            sip_expr = self._text_expr(cols, ("SIPARISNO", "SIPARIS_NO", "SIPNO", "EVRAKNO"))
            model_expr = self._text_expr(cols, ("MODEL", "MODELADI", "URUNADI", "STOKADI", "KAPAKMODEL"))
            renk_expr = self._text_expr(cols, ("RENK", "RENK1", "RENKADI", "RENK2"))
            m2_expr = self._num_expr(cols, ("TOPLAMM2", "M2", "METREKARE", "M²"))
            dt_expr = self._date_expr(cols, ("SIPARISTARIHI_Tarih", "SIPARISTARIHI", "ONAY_DT", "ONAYTARIHI"))

            where = ["1=1"]
            params = []
            if "IPTAL" in cols:
                iptal = self._qcol(cols["IPTAL"])
                where.append(
                    f"(ISNULL(CONVERT(NVARCHAR(30), {iptal}), '') NOT IN "
                    "('1','True','TRUE','true','EVET','Evet','evet','IPTAL','İPTAL','Iptal','iptal'))"
                )

            start, end = self._best_seller_period_range(period)
            date_filter_note = ""
            has_date_expr = dt_expr != "NULL"
            if start and has_date_expr:
                where.append(f"{dt_expr} >= ?")
                params.append(datetime.combine(start, datetime.min.time()))
            if end and has_date_expr:
                where.append(f"{dt_expr} < ?")
                params.append(datetime.combine(end, datetime.min.time()))
            if start and not has_date_expr:
                date_filter_note = "Tarih kolonu bulunamadığı için dönem filtresi uygulanamadı."

            where_sql = " AND ".join(where)

            def _run_group(group_expr: str, top: int = 30):
                sql = f"""
                    WITH src AS (
                        SELECT
                            {group_expr} AS AD,
                            {sip_expr} AS SIPNO,
                            {m2_expr} AS M2,
                            {dt_expr} AS SIP_DT
                        FROM SIPARISLER s WITH (NOLOCK)
                        WHERE {where_sql}
                    )
                    SELECT TOP {int(top)}
                        AD,
                        CASE
                            WHEN COUNT(DISTINCT NULLIF(SIPNO, '')) = 0 THEN COUNT(*)
                            ELSE COUNT(DISTINCT NULLIF(SIPNO, ''))
                        END AS SIPARIS_ADET,
                        SUM(ISNULL(M2, 0)) AS TOPLAM_M2,
                        AVG(NULLIF(M2, 0)) AS ORT_M2,
                        MAX(SIP_DT) AS SON_TARIH
                    FROM src
                    WHERE AD IS NOT NULL AND LTRIM(RTRIM(AD)) <> ''
                    GROUP BY AD
                    ORDER BY SUM(ISNULL(M2, 0)) DESC,
                             CASE
                                WHEN COUNT(DISTINCT NULLIF(SIPNO, '')) = 0 THEN COUNT(*)
                                ELSE COUNT(DISTINCT NULLIF(SIPNO, ''))
                             END DESC
                """
                cur.execute(sql, params)
                result = []
                for row in cur.fetchall():
                    result.append({
                        "name": str(row[0] or "").strip(),
                        "orders": int(row[1] or 0),
                        "m2": _safe_num(row[2], 0.0),
                        "avg_m2": _safe_num(row[3], 0.0),
                        "last_date": fmt_date(row[4]) if row[4] else "",
                    })
                return result

            combo_expr = (
                f"CASE "
                f"WHEN LTRIM(RTRIM({model_expr})) <> '' AND LTRIM(RTRIM({renk_expr})) <> '' "
                f"THEN LTRIM(RTRIM({model_expr})) + ' / ' + LTRIM(RTRIM({renk_expr})) "
                f"WHEN LTRIM(RTRIM({model_expr})) <> '' THEN LTRIM(RTRIM({model_expr})) "
                f"ELSE LTRIM(RTRIM({renk_expr})) END"
            )

            summary_sql = f"""
                WITH src AS (
                    SELECT {sip_expr} AS SIPNO, {m2_expr} AS M2
                    FROM SIPARISLER s WITH (NOLOCK)
                    WHERE {where_sql}
                )
                SELECT
                    CASE
                        WHEN COUNT(DISTINCT NULLIF(SIPNO, '')) = 0 THEN COUNT(*)
                        ELSE COUNT(DISTINCT NULLIF(SIPNO, ''))
                    END,
                    SUM(ISNULL(M2, 0))
                FROM src
            """
            cur.execute(summary_sql, params)
            row = cur.fetchone()
            summary = {"orders": int(row[0] or 0) if row else 0, "m2": _safe_num(row[1], 0.0) if row else 0.0}

            if str(period or "").upper().strip() in {"ÖZEL", "OZEL"}:
                note = f"{self.var_cok_satan_bas.get() or '-'} - {self.var_cok_satan_bit.get() or '-'} aralığı raporu hazır."
            else:
                note = f"{period} raporu hazır."
            if date_filter_note:
                note += " " + date_filter_note
            return {
                "summary": summary,
                "colors": _run_group(renk_expr),
                "models": _run_group(model_expr),
                "combos": _run_group(combo_expr),
                "note": note,
            }
        finally:
            try:
                cur.close()
            except Exception:
                pass


    def _sort_tree(self, tree, col):
        items = [(tree.set(iid, col), iid) for iid in tree.get_children()]
        try:
            items.sort(key=lambda x: _safe_num(x[0], 0.0))
        except Exception:
            items.sort(key=lambda x: str(x[0]).lower())
        for idx, (_, iid) in enumerate(items):
            tree.move(iid, "", idx)

    # ═══════════════════════════════════════════════════════════
    # VERİ YÜKLEME
    # ═══════════════════════════════════════════════════════════

    def _start_loading(self, message="Yükleniyor..."):
        self._active_loads += 1
        if self._active_loads == 1:
            self._loading_started_at = time.perf_counter()
            try:
                self._pbar.pack(side="left", padx=(18, 6), pady=16)
                self._pbar.start(12)
            except Exception:
                pass
            self.lbl_load_status.config(text=f"{message}  ⏱ 0.0 sn", fg=YEL_FG)
            self._tick_loading()

    def _tick_loading(self):
        if self._active_loads <= 0:
            return
        elapsed = time.perf_counter() - getattr(self, "_loading_started_at", time.perf_counter())
        try:
            self.lbl_load_status.config(text=f"Yükleniyor... ⏱ {elapsed:.1f} sn", fg=YEL_FG)
            self._loading_timer_id = self.after(250, self._tick_loading)
        except Exception:
            self._loading_timer_id = None

    def _stop_loading(self, message="Hazır"):
        self._active_loads = max(0, self._active_loads - 1)
        if self._active_loads > 0:
            return
        elapsed = time.perf_counter() - getattr(self, "_loading_started_at", time.perf_counter())
        try:
            if self._loading_timer_id:
                self.after_cancel(self._loading_timer_id)
                self._loading_timer_id = None
        except Exception:
            pass
        try:
            self._pbar.stop()
            self._pbar.pack_forget()
        except Exception:
            pass
        try:
            self.lbl_load_status.config(text=f"{message} ✓ ({elapsed:.1f} sn)", fg=GREEN_FG)
        except Exception:
            pass

    def _schedule_load_stok(self):
        try:
            if self._stok_search_after_id:
                self.after_cancel(self._stok_search_after_id)
        except Exception:
            pass
        self._stok_search_after_id = self.after(300, lambda: self._load_stok(force_db=False))

    def _safe_after(self, delay_ms, callback=None, *args):
        try:
            if not self.winfo_exists():
                return None
            return self.after(delay_ms, callback, *args)
        except Exception:
            return None

    def _load_stok(self, *_, force_db=True):
        if not self.tree_stok:
            return
        if self.stock is None:
            logger.warning("StockManager mevcut değil; stok listesi yüklenemedi.")
            return

        self._load_token += 1
        token = self._load_token
        arama = getattr(self, "var_stok_arama", None)
        filtre = arama.get().lower().strip() if arama else ""

        # Arama yazarken DB'ye tekrar gitme; mevcut ürün önbelleğinden filtrele.
        if not force_db and self._current_products:
            self._apply_stok_rows(list(self._current_products), filtre)
            return

        self._start_loading("Stok listesi yükleniyor...")

        def _worker():
            try:
                products = list(self.stock.list_products())
                self._safe_after(0, lambda p=products, f=filtre, tk=token: self._load_stok_done(p, f, tk))
            except Exception as exc:
                logger.exception("Stok listesi yüklenemedi")
                msg = str(exc)
                self._safe_after(0, lambda m=msg: (self._stop_loading("Stok hatası"), messagebox.showerror("Hata", f"Stok listesi yüklenemedi:\n{m}", parent=self)))

        Thread(target=_worker, daemon=True).start()

    def _load_stok_done(self, products, filtre, token):
        if token != self._load_token:
            self._stop_loading("Eski yükleme iptal")
            return
        self._current_products = list(products)
        self._apply_stok_rows(products, filtre)
        self._stop_loading("Stok listesi hazır")

    def _apply_stok_rows(self, products, filtre=""):
        if not self.tree_stok:
            return
        try:
            self.tree_stok.delete(*self.tree_stok.get_children())
        except Exception:
            for iid in self.tree_stok.get_children():
                self.tree_stok.delete(iid)
        self._alarm_items.clear()

        toplam_mdf = 0.0
        toplam_tutkal = 0.0
        pvc_cesit = 0
        kritik_sayi = 0

        for p in products:
            kod = str(p.get("URUN_KODU", "") or "")
            ad = str(p.get("URUN_ADI", "") or "")
            tip = str(p.get("TIP", "") or "")
            renk = str(p.get("RENK", "") or "")

            if filtre and filtre not in kod.lower() and filtre not in ad.lower() and filtre not in renk.lower():
                continue

            giris = _safe_num(p.get("GIRIS_TOPLAM_RAW", p.get("GIRIS_TOPLAM")), 0.0)
            cikan = _safe_num(p.get("CIKIS_TOPLAM_RAW", p.get("CIKIS_TOPLAM")), 0.0)
            kalan = _safe_num(p.get("STOK_MIKTAR_RAW", p.get("STOK_MIKTAR")), 0.0)
            kritik = _safe_num(p.get("KRITIK_SEVIYE_RAW", p.get("KRITIK_SEVIYE")), 0.0)
            birim = str(p.get("BIRIM", "") or "")
            gunc = fmt_date(p.get("SON_GUNCELLEME", ""))

            tip_up = tip.upper()
            if tip_up == "MDF":
                toplam_mdf += kalan
            elif tip_up == "TUTKAL":
                toplam_tutkal += kalan
            elif tip_up == "PVC":
                pvc_cesit += 1

            if kritik > 0 and kalan <= kritik:
                kritik_sayi += 1

            if kalan <= 0:
                tag = "cikis"
            elif kritik > 0 and kalan <= kritik:
                tag = "kritik_on"
            elif kritik > 0 and kalan <= kritik * 1.5:
                tag = "kritik_off"
            elif kalan > 0:
                tag = "pozitif"
            else:
                tag = "normal"

            iid = self.tree_stok.insert("", "end", tags=(tag,), values=(
                kod, ad, tip, renk, birim,
                _fmt_tr_num(giris, 2), _fmt_tr_num(cikan, 2), _fmt_tr_num(kalan, 2),
                _fmt_tr_num(kritik, 2), gunc,
            ))
            if tag == "kritik_on":
                self._alarm_items.add(iid)

        if "mdf" in self._kart_labels:
            self._kart_labels["mdf"].config(text=f"{_fmt_tr_num(toplam_mdf, 2)} m²")
        if "tutkal" in self._kart_labels:
            self._kart_labels["tutkal"].config(text=f"{_fmt_tr_num(toplam_tutkal, 2)} kg")
        if "pvc" in self._kart_labels:
            self._kart_labels["pvc"].config(text=f"{pvc_cesit} çeşit")
        if "kritik" in self._kart_labels:
            clr = DANGER if kritik_sayi > 0 else TEXT2
            self._kart_labels["kritik"].config(text=f"{kritik_sayi} ürün", fg=clr)

        if self._alarm_items and not self._alarm_active:
            self._start_alarm()



    def _load_hareket(self, *_):
        if not self.tree_hareket:
            return
        filtre_kod = self.var_filtre_kod.get().strip()
        filtre_tip = self.var_filtre_tip.get()
        self._start_loading("Hareket geçmişi yükleniyor...")

        def _worker():
            try:
                conn = self.db_manager.get_sql_conn()
                cur = conn.cursor()

                where_parts = []
                params = []

                if filtre_kod:
                    where_parts.append("h.URUN_KODU LIKE ?")
                    params.append(f"%{filtre_kod}%")
                if filtre_tip != "TÜMÜ":
                    if filtre_tip == "ONAY":
                        where_parts.append("h.ACIKLAMA LIKE ?")
                        params.append("%Sipariş onayı%")
                    else:
                        where_parts.append("h.ISLEM_TIP = ?")
                        params.append(filtre_tip)

                where = ("WHERE " + " AND ".join(where_parts)) if where_parts else ""

                sql = f"""
                    SELECT TOP 1000
                        h.TARIH AS TARIH,
                        h.URUN_KODU,
                        h.ISLEM_TIP,
                        h.MIKTAR,
                        ISNULL(k.BIRIM, '') AS BIRIM,
                        ISNULL(h.ACIKLAMA, '') AS ACIKLAMA,
                        ISNULL(h.SIPARISNO, '') AS SIPARISNO
                    FROM STOK_HAREKET h WITH (NOLOCK)
                    LEFT JOIN STOK_KART k WITH (NOLOCK) ON k.URUN_KODU = h.URUN_KODU
                    {where}
                    ORDER BY h.ID DESC
                """
                cur.execute(sql, params)
                rows = cur.fetchall()
                cur.close()
                self._safe_after(0, lambda r=rows: self._load_hareket_done(r))
            except Exception as exc:
                logger.exception("Hareket geçmişi yüklenemedi")
                msg = str(exc)
                self._safe_after(0, lambda m=msg: (self._stop_loading("Hareket hatası"), messagebox.showerror("Hata", f"Hareket geçmişi yüklenemedi:\n{m}", parent=self)))

        Thread(target=_worker, daemon=True).start()

    def _load_hareket_done(self, rows):
        if not self.tree_hareket:
            self._stop_loading("Hareket hazır")
            return
        try:
            self.tree_hareket.delete(*self.tree_hareket.get_children())
        except Exception:
            for iid in self.tree_hareket.get_children():
                self.tree_hareket.delete(iid)
        for tarih, urun, tur, miktar, birim, aciklama, sipno in rows:
            tag = "giris" if tur == "GIRIS" else "onay" if "onay" in str(aciklama or "").lower() else "cikis"
            self.tree_hareket.insert("", "end", tags=(tag,), values=(
                fmt_date(tarih), str(urun or ""), str(tur or ""), _fmt_tr_num(miktar, 2),
                str(birim or ""), str(aciklama or ""), str(sipno or ""), "",
            ))
        self._stop_loading("Hareket geçmişi hazır")



    def _load_siparis_dusumler(self, *_):
        if not self.tree_siparis:
            return
        for iid in self.tree_siparis.get_children():
            self.tree_siparis.delete(iid)

        filtre = self.var_sip_filtre.get().strip()

        try:
            conn = self.db_manager.get_sql_conn()
            cur  = conn.cursor()

            where = ""
            params = []
            if filtre:
                where = "AND CAST(s.SIPARISNO AS NVARCHAR(50)) LIKE ?"
                params.append(f"%{filtre}%")

            sql = f"""
                SELECT TOP 200
                    s.SIPARISNO,
                    s.MUSTERI,
                    s.MODEL,
                    COALESCE(s.TOPLAMM2, s.M2, 0) as M2,
                    COALESCE(s.ONAY_ISLENDI, 0) as ISLENDI,
                    s.ONAY_DT,
                    s.ONAYTARIHI
                FROM SIPARISLER s
                WHERE s.ONAY IN ('ONAYLANDI','TAMAM') {where}
                ORDER BY s.SIPARISTARIHI_Tarih DESC
            """
            cur.execute(sql, params)
            rows = cur.fetchall()
            cur.close()

            dusuldu_sayi   = 0
            bekliyor_sayi  = 0

            # DÜZELTME 3: N+1 sorgu yerine tek subquery — 200 cursor yerine 1
            # Hareket sayısı ve son tarih tek seferde geliyor
            sipno_list = [str(r[0]) for r in rows]

            har_map = {}   # sipno -> (count, max_tarih)
            if sipno_list:
                try:
                    placeholders = ",".join("?" * len(sipno_list))
                    cur2 = conn.cursor()
                    cur2.execute(f"""
                        SELECT SIPARISNO, COUNT(*) AS CNT, MAX(TARIH) AS MAXDT
                        FROM STOK_HAREKET
                        WHERE SIPARISNO IN ({placeholders})
                        GROUP BY SIPARISNO
                    """, sipno_list)
                    for row2 in cur2.fetchall():
                        har_map[str(row2[0])] = (int(row2[1] or 0), row2[2])
                    cur2.close()
                except Exception as _har_err:
                    logger.warning("Hareket map sorgusu başarısız: %s", _har_err)

            for r in rows:
                sipno, musteri, model, m2, islendi, onay_dt, onay_str = r
                islendi = bool(islendi)

                har_count, max_dt = har_map.get(str(sipno), (0, None))
                gercek_dusuldu = har_count > 0

                if gercek_dusuldu:
                    durum = "✅ DÜŞÜLDÜ"
                    tag   = "dusuldu"
                    dusuldu_sayi += 1
                elif islendi:
                    durum = "⚠️ İŞLENDİ(stok yok)"
                    tag   = "hata"
                else:
                    durum = "⏳ BEKLİYOR"
                    tag   = "bekliyor"
                    bekliyor_sayi += 1

                dusum_tarihi = fmt_date(max_dt)

                self.tree_siparis.insert("", "end", tags=(tag,), values=(
                    str(sipno),
                    str(musteri or ""),
                    str(model or ""),
                    _fmt_tr_num(m2, 2),
                    durum,
                    dusum_tarihi,
                    f"{har_count} hareket kaydı" if gercek_dusuldu else "",
                ))

            # İstatistik
            toplam = len(rows)
            if hasattr(self, "_sip_stat_label"):
                self._sip_stat_label.config(
                    text=f"Toplam: {toplam} onaylı sipariş  |  "
                         f"✅ Stok düşüldü: {dusuldu_sayi}  |  "
                         f"⏳ Bekliyor: {bekliyor_sayi}"
                )

        except Exception as e:
            logger.exception("Sipariş düşüm listesi yüklenemedi")
            messagebox.showerror("Hata", f"Sipariş listesi yüklenemedi:\n{e}", parent=self)

    # ═══════════════════════════════════════════════════════════
    # KAYDET / İŞLEM
    # ═══════════════════════════════════════════════════════════
    def _save_hareket(self):
        if not self._require_stock_manager("Stok hareketi kaydetme"):
            return
        kod = self.var_urun_kodu.get().strip()
        if not kod:
            messagebox.showwarning("Uyarı", "Ürün kodu boş olamaz.", parent=self)
            return
        try:
            miktar = float(self.var_miktar.get().replace(",", "."))
        except Exception:
            messagebox.showwarning("Uyarı", "Geçerli miktar girin.", parent=self)
            return
        if miktar <= 0:
            messagebox.showwarning("Uyarı", "Miktar > 0 olmalı.", parent=self)
            return

        try:
            tarih_obj = _parse_form_date(self.var_hareket_tarih.get())
        except Exception:
            messagebox.showwarning("Uyarı", "Geçerli tarih girin (GG.AA.YYYY).", parent=self)
            return

        is_giris = self.var_islem_tip.get() == "GIRIS"
        aciklama = self.var_aciklama.get().strip()

        # Kullanıcı adını al (MDSCRMApp'ten)
        kullanici = ""
        try:
            w = self.master
            while w:
                if hasattr(w, "kullanici"):
                    kullanici = str(w.kullanici or "")
                    break
                w = getattr(w, "master", None)
        except Exception:
            pass

        try:
            self.stock.manual_entry(kod, miktar, is_giris, aciklama, tarih_obj,
                                    kullanici=kullanici)
        except Exception as e:
            messagebox.showerror("Hata", f"Hareket kaydedilemedi:\n{e}", parent=self)
            return

        self.var_miktar.set("")
        self.var_aciklama.set("")
        self._refresh_all()
        messagebox.showinfo("Bilgi", "✅ Stok hareketi kaydedildi.", parent=self)

    def _save_product(self):
        if not self._require_stock_manager("Ürün kartı kaydetme"):
            return
        kod = self.var_yeni_kod.get().strip()
        if not kod:
            messagebox.showwarning("Uyarı", "Ürün kodu boş olamaz.", parent=self)
            return

        ad    = self.var_yeni_ad.get().strip() or kod
        tip   = self.var_yeni_tip.get().strip()
        renk  = self.var_yeni_renk.get().strip()
        birim = self.var_yeni_birim.get().strip()

        try:
            baslangic = float(self.var_yeni_baslangic.get().replace(",", ".") or "0")
        except Exception:
            messagebox.showwarning("Uyarı", "Başlangıç stok değeri hatalı.", parent=self)
            return
        try:
            kritik = float(self.var_yeni_kritik.get().replace(",", ".") or "0")
        except Exception:
            messagebox.showwarning("Uyarı", "Kritik seviye hatalı.", parent=self)
            return

        try:
            self.stock.add_product(kod, ad, birim, tip, renk,
                                   baslangic_miktar=baslangic,
                                   kritik_seviye=kritik)
        except Exception as e:
            messagebox.showerror("Hata", f"Ürün kaydedilemedi:\n{e}", parent=self)
            return

        self._refresh_all()
        messagebox.showinfo("Bilgi", "✅ Ürün kartı kaydedildi/güncellendi.", parent=self)




    def _delete_product(self):
        kod = self.var_yeni_kod.get().strip() or self.var_urun_kodu.get().strip()
        if not kod and self.tree_stok and self.tree_stok.selection():
            vals = self.tree_stok.item(self.tree_stok.selection()[0], "values")
            if vals:
                kod = str(vals[0]).strip()

        if not kod:
            messagebox.showwarning("Uyarı", "Silmek için ürün kodu seçin.", parent=self)
            return

        if not messagebox.askyesno(
            "Onay",
            f"{kod} stok kartı ve hareket geçmişi silinsin mi?",
            parent=self
        ):
            return

        try:
            if self.stock is not None and hasattr(self.stock, "delete_product"):
                self.stock.delete_product(kod)
            else:
                conn = self.db_manager.get_sql_conn()
                cur = conn.cursor()
                try:
                    cur.execute("DELETE FROM STOK_HAREKET WHERE URUN_KODU = ?", (kod,))
                    cur.execute("DELETE FROM STOK_KART WHERE URUN_KODU = ?", (kod,))
                    conn.commit()
                finally:
                    try:
                        cur.close()
                    except Exception:
                        pass
        except Exception as e:
            messagebox.showerror("Hata", f"Ürün silinemedi:\n{e}", parent=self)
            return

        self.var_yeni_kod.set("")
        self.var_yeni_ad.set("")
        self.var_yeni_renk.set("")
        self.var_yeni_baslangic.set("0")
        self.var_yeni_kritik.set("0")
        self._refresh_all()
        messagebox.showinfo("Bilgi", "✅ Ürün silindi.", parent=self)

    def _iter_export_rows(self):
        rows = []
        if self.tree_stok:
            for iid in self.tree_stok.get_children():
                vals = self.tree_stok.item(iid, "values")
                if vals:
                    rows.append(vals)
        return rows

    def _export_csv(self):
        rows = self._iter_export_rows()
        if not rows:
            messagebox.showwarning("Uyarı", "Dışa aktarılacak kayıt yok.", parent=self)
            return

        path = filedialog.asksaveasfilename(
            parent=self,
            title="CSV Kaydet",
            defaultextension=".csv",
            filetypes=[("CSV Dosyası", "*.csv")]
        )
        if not path:
            return

        headers = ["URUN_KODU", "URUN_ADI", "TIP", "RENK", "BIRIM", "GIRIS_TOPLAM", "CIKIS_TOPLAM", "STOK_MIKTAR", "KRITIK_SEVIYE", "SON_GUNCELLEME"]
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                wr = csv.writer(f, delimiter=";")
                wr.writerow(headers)
                for vals in rows:
                    wr.writerow(list(vals))
            messagebox.showinfo("Bilgi", f"✅ CSV export tamamlandı.\n{path}", parent=self)
        except Exception as e:
            messagebox.showerror("Hata", f"CSV export hatası:\n{e}", parent=self)

    def _import_csv(self):
        if not self._require_stock_manager("CSV içe aktarma"):
            return
        path = filedialog.askopenfilename(
            parent=self,
            title="CSV Seç",
            filetypes=[("CSV Dosyası", "*.csv"), ("Tüm Dosyalar", "*.*")]
        )
        if not path:
            return

        imported = 0
        try:
            with open(path, "r", newline="", encoding="utf-8-sig") as f:
                sample = f.read(4096)
                f.seek(0)
                delimiter = ";" if sample.count(";") >= sample.count(",") else ","
                reader = csv.DictReader(f, delimiter=delimiter)

                for row in reader:
                    kod = str(row.get("URUN_KODU") or row.get("kod") or "").strip()
                    if not kod:
                        continue
                    ad = str(row.get("URUN_ADI") or row.get("ad") or kod).strip()
                    tip = str(row.get("TIP") or row.get("tip") or "PVC").strip() or "PVC"
                    renk = str(row.get("RENK") or row.get("renk") or "").strip()
                    birim = str(row.get("BIRIM") or row.get("birim") or "m").strip() or "m"
                    stok = _safe_num(row.get("STOK_MIKTAR", row.get("stok", 0)), 0.0)
                    kritik = _safe_num(row.get("KRITIK_SEVIYE", row.get("kritik", 0)), 0.0)
                    giris = _safe_num(row.get("GIRIS_TOPLAM", stok), stok)
                    cikan = _safe_num(row.get("CIKIS_TOPLAM", 0), 0.0)

                    self.stock.add_product(
                        kod, ad, birim, tip, renk,
                        baslangic_miktar=stok,
                        giris_toplam=giris,
                        cikis_toplam=cikan,
                        kritik_seviye=kritik
                    )
                    imported += 1

            self._refresh_all()
            messagebox.showinfo("Bilgi", f"✅ CSV import tamamlandı.\nAktarılan kayıt: {imported}", parent=self)
        except Exception as e:
            messagebox.showerror("Hata", f"CSV import hatası:\n{e}", parent=self)

    def _import_excel(self):
        if not HAS_OPENPYXL:
            messagebox.showerror("Hata", "Excel yükleme için openpyxl gerekli.", parent=self)
            return
        if not self._require_stock_manager("Excel içe aktarma"):
            return

        path = filedialog.askopenfilename(
            parent=self,
            title="Excel Seç",
            filetypes=[("Excel Dosyası", "*.xlsx;*.xlsm"), ("Tüm Dosyalar", "*.*")]
        )
        if not path:
            return

        imported = 0
        try:
            wb = load_workbook(path, data_only=True)
            ws = wb.active
            rows = list(ws.iter_rows(values_only=True))
            if not rows:
                messagebox.showwarning("Uyarı", "Excel boş.", parent=self)
                return

            headers = [str(h or "").strip().upper() for h in rows[0]]
            idx = {h: i for i, h in enumerate(headers)}

            def cell(r, *names, default=""):
                for name in names:
                    i = idx.get(name.upper())
                    if i is not None and i < len(r):
                        return r[i]
                return default

            for r in rows[1:]:
                kod = str(cell(r, "URUN_KODU", "KOD", default="") or "").strip()
                if not kod:
                    continue
                ad = str(cell(r, "URUN_ADI", "AD", default=kod) or kod).strip()
                tip = str(cell(r, "TIP", default="PVC") or "PVC").strip() or "PVC"
                renk = str(cell(r, "RENK", default="") or "").strip()
                birim = str(cell(r, "BIRIM", default="m") or "m").strip() or "m"
                stok = _safe_num(cell(r, "STOK_MIKTAR", "STOK", default=0), 0.0)
                kritik = _safe_num(cell(r, "KRITIK_SEVIYE", "KRITIK", default=0), 0.0)
                giris = _safe_num(cell(r, "GIRIS_TOPLAM", default=stok), stok)
                cikan = _safe_num(cell(r, "CIKIS_TOPLAM", default=0), 0.0)

                self.stock.add_product(
                    kod, ad, birim, tip, renk,
                    baslangic_miktar=stok,
                    giris_toplam=giris,
                    cikis_toplam=cikan,
                    kritik_seviye=kritik
                )
                imported += 1

            self._refresh_all()
            messagebox.showinfo("Bilgi", f"✅ Excel yükleme tamamlandı.\nAktarılan kayıt: {imported}", parent=self)
        except Exception as e:
            messagebox.showerror("Hata", f"Excel yükleme hatası:\n{e}", parent=self)

    def _export_excel(self):
        if not HAS_OPENPYXL:
            messagebox.showerror("Hata", "Excel export için openpyxl gerekli.", parent=self)
            return

        rows = self._iter_export_rows()
        if not rows:
            messagebox.showwarning("Uyarı", "Dışa aktarılacak kayıt yok.", parent=self)
            return

        path = filedialog.asksaveasfilename(
            parent=self,
            title="Excel Kaydet",
            defaultextension=".xlsx",
            filetypes=[("Excel Dosyası", "*.xlsx")]
        )
        if not path:
            return

        headers = ["URUN_KODU", "URUN_ADI", "TIP", "RENK", "BIRIM", "GIRIS_TOPLAM", "CIKIS_TOPLAM", "STOK_MIKTAR", "KRITIK_SEVIYE", "SON_GUNCELLEME"]
        try:
            wb = Workbook()
            ws = wb.active
            ws.title = "STOK"
            ws.append(headers)
            for vals in rows:
                ws.append(list(vals))
            wb.save(path)
            messagebox.showinfo("Bilgi", f"✅ Excel export tamamlandı.\n{path}", parent=self)
        except Exception as e:
            messagebox.showerror("Hata", f"Excel export hatası:\n{e}", parent=self)


    def _clear_hareket_filter(self):
        self.var_filtre_kod.set("")
        self.var_filtre_tip.set("TÜMÜ")
        self._load_hareket()

    def _format_legacy_audit_text(self, report: Dict[str, Any]) -> str:
        fixable_total = (
            int(report.get("processed_without_history_count", 0) or 0)
            + int(report.get("history_without_processed_count", 0) or 0)
            + int(report.get("stock_balance_mismatch_count", 0) or 0)
        )
        lines = [
            "Eski veri kontrolü tamamlandı.",
            "",
            "Güvenli düzeltilebilir kayıtlar:",
            f"• İşlendi ama hareket yok: {report.get('processed_without_history_count', 0)}",
            f"• Hareket var ama işlendi değil: {report.get('history_without_processed_count', 0)}",
            f"• Stok kartı formül farkı: {report.get('stock_balance_mismatch_count', 0)}",
            "",
            "İnceleme isteyen kayıtlar:",
            f"• Şüpheli mükerrer sipariş hareketi: {report.get('duplicate_order_moves_count', 0)}",
            f"• Logsuz çıkış farkı: {report.get('unlogged_outflow_count', 0)}",
        ]

        samples = []
        if report.get("processed_without_history"):
            row = report["processed_without_history"][0]
            samples.append(
                f"İşlendi/hareketsiz örnek: #{row.get('SIPARISNO')} {str(row.get('MUSTERI') or '').strip()}"
            )
        if report.get("history_without_processed"):
            row = report["history_without_processed"][0]
            samples.append(
                f"Hareketli/işlenmemiş örnek: #{row.get('SIPARISNO')} {str(row.get('MUSTERI') or '').strip()}"
            )
        if report.get("stock_balance_mismatch"):
            row = report["stock_balance_mismatch"][0]
            samples.append(
                f"Stok farkı örnek: {row.get('URUN_KODU')} | fark { _fmt_tr_num(row.get('FARK', 0), 2) }"
            )
        if report.get("duplicate_order_moves"):
            row = report["duplicate_order_moves"][0]
            samples.append(
                f"Mükerrer örnek: #{row.get('SIPARISNO')} / {row.get('URUN_KODU')} x{row.get('KAYIT_SAYISI')}"
            )
        if report.get("unlogged_outflow"):
            row = report["unlogged_outflow"][0]
            samples.append(
                f"Logsuz çıkış örnek: {row.get('URUN_KODU')} | fark { _fmt_tr_num(row.get('FARK', 0), 2) }"
            )

        if samples:
            lines.extend(["", "Örnekler:"])
            lines.extend(f"• {item}" for item in samples[:4])

        if fixable_total <= 0:
            lines.extend(["", "Güvenli otomatik düzeltme gerektiren kayıt bulunmadı."])

        return "\n".join(lines)

    def _run_legacy_data_check(self):
        if not self._require_stock_manager("Eski veri kontrolü"):
            return

        try:
            self.configure(cursor="watch")
            self.update_idletasks()
            report = self.stock.audit_legacy_consistency(sample_limit=8)
        except Exception as e:
            logger.exception("Eski veri kontrolü hatası")
            messagebox.showerror("Hata", f"Eski veri kontrolü yapılamadı:\n{e}", parent=self)
            return
        finally:
            try:
                self.configure(cursor="")
            except Exception:
                pass

        summary_text = self._format_legacy_audit_text(report)
        fixable_total = (
            int(report.get("processed_without_history_count", 0) or 0)
            + int(report.get("history_without_processed_count", 0) or 0)
            + int(report.get("stock_balance_mismatch_count", 0) or 0)
        )

        if fixable_total <= 0:
            messagebox.showinfo("Eski Veri Kontrolü", summary_text, parent=self)
            return

        confirm_text = (
            summary_text
            + "\n\nGüvenli düzeltmeler şimdi uygulansın mı?\n"
            + "• ONAY_ISLENDI bayrakları hareket geçmişine göre eşitlenir\n"
            + "• STOK_MIKTAR alanı GIRIS_TOPLAM - CIKIS_TOPLAM formülüne çekilir\n"
            + "• Şüpheli mükerrer/logsuz çıkış kayıtlarına dokunulmaz"
        )
        if not messagebox.askyesno("Eski Veri Kontrolü", confirm_text, parent=self):
            return

        try:
            self.configure(cursor="watch")
            self.update_idletasks()
            applied = self.stock.apply_legacy_consistency_fixes()
        except Exception as e:
            logger.exception("Eski veri düzeltme hatası")
            messagebox.showerror("Hata", f"Eski veri düzeltme tamamlanamadı:\n{e}", parent=self)
            return
        finally:
            try:
                self.configure(cursor="")
            except Exception:
                pass

        self._refresh_all()
        messagebox.showinfo(
            "Eski Veri Düzeltme",
            "\n".join([
                "Güvenli düzeltmeler uygulandı.",
                f"• İşlendi ama hareketsiz -> beklemeye alındı: {applied.get('reset_processed_without_history', 0)}",
                f"• Hareketli ama işlenmemiş -> işlendi yapıldı: {applied.get('mark_processed_from_history', 0)}",
                f"• Stok kartı formülü düzeltildi: {applied.get('recalculated_stock_balance', 0)}",
                "",
                "Not: Şüpheli mükerrer ve logsuz çıkış farkları sadece raporlandı.",
            ]),
            parent=self,
        )

    def _manuel_stok_dusumu(self):
        """Seçili siparişe manuel stok düşümü uygula."""
        if not self._require_stock_manager("Manuel stok düşümü"):
            return
        if not self.tree_siparis:
            return
        sel = self.tree_siparis.selection()
        if not sel:
            messagebox.showwarning("Uyarı",
                "Önce bir sipariş seçin.", parent=self)
            return

        vals = self.tree_siparis.item(sel[0], "values")
        siparis_no = vals[0]
        durum      = vals[4]

        if "DÜŞÜLDÜ" in durum:
            if not messagebox.askyesno("Onay",
                f"Sipariş {siparis_no} zaten düşüldü.\nYeniden düşmek istiyor musunuz?",
                parent=self):
                return

        if not messagebox.askyesno("Onay",
            f"Sipariş {siparis_no} için stok düşümü uygulanacak.\nDevam?",
            parent=self):
            return

        try:
            from core.order_status_manager import OrderStatusManager
            osm = OrderStatusManager(self.db_manager,
                                     stock_manager=self.stock)

            # Zaten düşüldü mü kontrol et — _reset_processed ÇAĞIRMA
            already = osm._is_already_processed(siparis_no)
            if already:
                # Stok hareket kayıtlarını göster, tekrar düşme
                conn = self.db_manager.get_sql_conn()
                cur = conn.cursor()
                cur.execute("""
                    SELECT URUN_KODU, MIKTAR, TARIH
                    FROM STOK_HAREKET
                    WHERE SIPARISNO=? AND ISLEM_TIP='CIKIS'
                    ORDER BY TARIH
                """, (siparis_no,))
                rows = cur.fetchall()
                cur.close()
                detay_str = "\n".join(
                    f"  • {r[0]}: {_fmt_tr_num(r[1], 2)}" for r in rows
                ) or "  (kayıt yok)"
                messagebox.showinfo("Bilgi",
                    f"✅ Sipariş {siparis_no} stok düşümü zaten yapılmış!\n\n"
                    f"Mevcut kayıtlar:\n{detay_str}",
                    parent=self)
            else:
                result = osm.process_on_approval(siparis_no)
                if result.get("success"):
                    dusumler = result.get("stock_deducted", [])
                    detay_str = "\n".join(
                        f"  • {kod}: {_fmt_tr_num(mik, 2)}" for kod, mik in dusumler
                    ) or "  (detay yok)"
                    messagebox.showinfo("Başarılı",
                        f"✅ Sipariş {siparis_no} stok düşümü tamamlandı!\n\n"
                        f"Düşülen kalemler:\n{detay_str}",
                        parent=self)
                else:
                    hatalar = "\n".join(result.get("errors", ["Bilinmeyen hata"]))
                    messagebox.showerror("Hata",
                        f"Stok düşümü tamamlanamadı:\n{hatalar}", parent=self)

        except Exception as e:
            logger.exception("Manuel stok düşümü hatası")
            messagebox.showerror("Hata", f"Stok düşümü hatası:\n{e}", parent=self)
            return

        self._refresh_all()

    # ═══════════════════════════════════════════════════════════
    # SEÇİM
    # ═══════════════════════════════════════════════════════════
    def _on_stok_select(self, event):
        if not self.tree_stok:
            return
        sel = self.tree_stok.selection()
        if not sel:
            return
        vals = self.tree_stok.item(sel[0], "values")
        if not vals:
            return
        self.var_urun_kodu.set(vals[0])
        self.var_yeni_kod.set(vals[0])
        self.var_yeni_ad.set(vals[1])
        self.var_yeni_tip.set(vals[2] or "PVC")
        self.var_yeni_renk.set(vals[3])
        self.var_yeni_birim.set(vals[4] or "m")
        self.var_yeni_baslangic.set(str(vals[7]))
        self.var_yeni_kritik.set(str(vals[8]))

    # ═══════════════════════════════════════════════════════════
    # ALARM
    # ═══════════════════════════════════════════════════════════
    def _start_alarm(self):
        self._alarm_active = True
        self._alarm_on     = True
        self._blink()

    def _stop_alarm(self):
        self._alarm_active = False
        try:
            for iid in self._alarm_items:
                self.tree_stok.item(iid, tags=("kritik_on",))
        except Exception:
            pass

    def _blink(self):
        if not self._alarm_active:
            return
        try:
            for iid in self._alarm_items:
                tag = "kritik_on" if self._alarm_on else "kritik_off"
                self.tree_stok.item(iid, tags=(tag,))
        except Exception:
            self._alarm_active = False
            return
        self._alarm_on = not self._alarm_on
        self.after(700, self._blink)

    def _indexleri_ac(self):
        """Stok ekranı için güvenli SQL indexleri açar."""
        if not messagebox.askyesno(
            "Index Aç",
            "STOK_KART / STOK_HAREKET / SIPARISLER için stok takip hız indexleri açılacak.\n\nDevam edilsin mi?",
            parent=self,
        ):
            return
        self._start_loading("Stok indexleri hazırlanıyor...")

        def _worker():
            created = []
            try:
                conn = self.db_manager.get_sql_conn()
                cur = conn.cursor()
                commands = [
                    ("IX_MDS_STOK_KART_KOD", "STOK_KART", "URUN_KODU", "URUN_ADI, TIP, RENK, BIRIM, KRITIK_SEVIYE"),
                    ("IX_MDS_STOK_HAREKET_ID", "STOK_HAREKET", "ID", "TARIH, URUN_KODU, ISLEM_TIP, MIKTAR, SIPARISNO"),
                    ("IX_MDS_STOK_HAREKET_URUN", "STOK_HAREKET", "URUN_KODU, ID", "TARIH, ISLEM_TIP, MIKTAR, SIPARISNO"),
                    ("IX_MDS_STOK_HAREKET_SIP", "STOK_HAREKET", "SIPARISNO", "TARIH, URUN_KODU, ISLEM_TIP, MIKTAR"),
                    ("IX_MDS_STOK_SIP_ONAY", "SIPARISLER", "ONAY, SIPARISTARIHI_Tarih", "SIPARISNO, MUSTERI, MODEL, TOPLAMM2, M2, ONAY_ISLENDI, ONAY_DT, ONAYTARIHI"),
                ]
                for ix, table, keys, includes in commands:
                    cur.execute("SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME=?", (table,))
                    cols = {str(r[0]).upper(): str(r[0]) for r in cur.fetchall() if r and r[0]}
                    key_cols = [cols[k.strip().upper()] for k in keys.split(',') if k.strip().upper() in cols]
                    inc_cols = [cols[k.strip().upper()] for k in includes.split(',') if k.strip().upper() in cols and cols[k.strip().upper()] not in key_cols]
                    if not key_cols:
                        continue
                    key_sql = ", ".join(f"[{c}]" for c in key_cols)
                    inc_sql = (" INCLUDE (" + ", ".join(f"[{c}]" for c in inc_cols) + ")") if inc_cols else ""
                    cur.execute(f"""
                    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name=N'{ix}' AND object_id=OBJECT_ID(N'dbo.{table}'))
                    BEGIN
                        CREATE NONCLUSTERED INDEX [{ix}] ON dbo.[{table}] ({key_sql}) {inc_sql};
                    END
                    """)
                    created.append(ix)
                for table in ("STOK_KART", "STOK_HAREKET", "SIPARISLER"):
                    try:
                        cur.execute(f"UPDATE STATISTICS dbo.[{table}]")
                    except Exception:
                        pass
                try:
                    cur.close()
                except Exception:
                    pass
                self._safe_after(0, lambda: (self._stop_loading("Indexler hazır"), messagebox.showinfo("Index", "Hazırlandı / kontrol edildi:\n" + "\n".join(created), parent=self)))
            except Exception as exc:
                msg = str(exc)
                logger.exception("Stok index hatası")
                self._safe_after(0, lambda m=msg: (self._stop_loading("Index hatası"), messagebox.showerror("Index Hatası", m, parent=self)))

        Thread(target=_worker, daemon=True).start()

    # ═══════════════════════════════════════════════════════════
    # GENEL
    # ═══════════════════════════════════════════════════════════
    def _refresh_all(self):
        try:
            self._load_stok(force_db=True)
        except TypeError:
            self._load_stok()
        self._load_hareket()
        self._load_siparis_dusumler()

    def _on_close(self):
        self._alarm_active = False
        logger.info("Stok takip formu kapatılıyor.")
        self.destroy()
