# ui/siparis_ozet_form.py
# MDS CRM — Sipariş Özet Formu (İPTAL EDİLENLERİ GÖSTER ÖZELLİĞİ EKLENDİ)

from __future__ import annotations

import os
import sys
import logging
import time
import tkinter as tk
from tkinter import ttk, messagebox
from datetime import datetime, timedelta
from threading import Thread
from typing import Any, Dict, List, Optional
from ui.i18n import tr
from ui.date_widgets import create_tr_date_widget, open_date_dropdown
from ui.report_exporter import export_report_excel, export_report_pdf, print_report_pdf, treeview_to_section
from ui.ui_helpers import fmt_date

# ------------------------------------------------------------------
# DATE_SYNC SAFE IMPORT
# ------------------------------------------------------------------
# date_sync yoksa Sipariş Özeti hata vermesin; güvenli no-op çalışsın.
import importlib


def _date_sync_disabled_result(*args, **kwargs):
    return {
        "dt_updates": 0,
        "varchar_updates": 0,
        "skipped": True,
        "message": "DATE_SYNC disabled / module not required at startup",
    }


def _load_run_safe_date_sync():
    root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if root_dir not in sys.path:
        sys.path.insert(0, root_dir)

    for module_name in ("date_sync", "core.date_sync"):
        try:
            mod = importlib.import_module(module_name)
        except Exception:
            continue

        for fn_name in (
            "run_safe_date_sync",
            "sync_dates",
            "run_date_sync",
            "sync_all_dates",
            "sync_all_date_fields",
            "ensure_date_sync",
            "run",
            "sync",
        ):
            fn = getattr(mod, fn_name, None)
            if callable(fn):
                return fn

    return _date_sync_disabled_result


run_safe_date_sync = _load_run_safe_date_sync()

logger = logging.getLogger(__name__)


class SiparisOzetForm(tk.Toplevel):
    BATCH_SIZE = 80
    INITIAL_FETCH_SIZE = 80
    DETAIL_FETCH_CHUNK = 200
    SEARCH_DELAY_MS = 350

    def __init__(self, parent, db_manager):
        super().__init__(parent)
        try:
            self.withdraw()
            self._mds_flash_hidden = True
        except Exception:
            self._mds_flash_hidden = False
        self.master = parent
        self.db = db_manager

        self.title(tr("siparis_ozet.title", default="MDS - Sipariş Özeti"))
        self.configure(bg="#ecf0f1")
        self.resizable(True, True)
        try:
            self.state("zoomed")
        except Exception:
            self.geometry(f"{self.winfo_screenwidth()}x{self.winfo_screenheight()}+0+0")

        self.var_arama = tk.StringVar()
        self.var_limit = tk.StringVar(value="2000")
        self.var_show_cancelled = tk.BooleanVar(value=False)  # YENİ: İptal edilenleri göster
        self.var_tarih_bas = tk.StringVar()
        self.var_tarih_bit = tk.StringVar()
        self._stage_labels: Dict[str, tk.Label] = {}

        self.tree: Optional[ttk.Treeview] = None
        self.lbl_durum = None
        self.lbl_siparis_sayisi = None
        self.lbl_status = None
        self.progress_var = tk.DoubleVar(value=0.0)
        self.progress: Optional[ttk.Progressbar] = None
        self.lbl_progress = None
        self._vsb = None

        self._siparis_form_instance = None
        self._search_timer = None
        self._is_closed = False
        self.is_loading = False
        self._loading_batch = False
        self._progress_running = False
        self._load_started_at: float = 0.0
        self._load_timer_after_id = None
        self._progress_base_text = ""

        self.all_rows: List[Dict[str, Any]] = []
        self.displayed_rows = 0
        self._siparisler_columns_upper: set[str] = set()
        self._siparisler_columns_map: Dict[str, str] = {}
        self._prepared_rows: List[tuple] = []
        self._rows_by_sipno: Dict[str, Dict[str, Any]] = {}
        self._ordered_siparis_ids: List[str] = []
        self._load_token = 0
        self._full_data_ready = False
        self._loaded_cancelled_count = 0

        self._build_ui()
        self._style_tree()
        self._bind_date_filter_traces()
        self.after(60, self._apply_filter)
        self.after(10, self._show_no_flash)

    def _show_no_flash(self):
        """Pencereyi UI hazırlandıktan sonra tek seferde gösterir; açılış flashını azaltır."""
        try:
            self.update_idletasks()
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
            try:
                self.focus()
            except Exception:
                pass


    def _tr(self, key: str, default: str | None = None, **kwargs):
        return tr(key, default=default, **kwargs)

    def _report_title(self):
        return "MODEKS Sipariş Özeti"

    def _report_summary(self):
        return {
            "Arama": self.var_arama.get() or "-",
            "Limit": self.var_limit.get(),
            "Başlangıç": self.var_tarih_bas.get() or "-",
            "Bitiş": self.var_tarih_bit.get() or "-",
            "İptal Dahil": "Evet" if self.var_show_cancelled.get() else "Hayır",
            "Hazır Kayıt": str(len(self._prepared_rows)),
            "Ekrandaki Kayıt": str(self.displayed_rows),
        }

    def _report_sections(self):
        if self.tree is None:
            return []
        if self._prepared_rows:
            headers = []
            cols = list(self.tree["columns"] or [])
            for col in cols:
                headers.append(str(self.tree.heading(col).get("text") or col))
            rows = [list(vals) for _row, vals, _tags in self._prepared_rows]
            return [{"title": "Siparişler", "headers": headers, "rows": rows}]
        return [treeview_to_section(self.tree, "Siparişler")]

    def _export_report_excel(self):
        export_report_excel(self, self._report_title(), self._report_sections(), summary=self._report_summary())

    def _export_report_pdf(self):
        export_report_pdf(self, self._report_title(), self._report_sections(), summary=self._report_summary())

    def _print_report(self):
        print_report_pdf(self, self._report_title(), self._report_sections(), summary=self._report_summary())

    def _bind_date_filter_traces(self):
        self._date_filter_after_id = None

        def _schedule(*_args):
            self._schedule_date_filter_refresh()

        try:
            self.var_tarih_bas.trace_add("write", _schedule)
            self.var_tarih_bit.trace_add("write", _schedule)
        except Exception:
            pass

    def _date_filter_inputs_ready(self) -> bool:
        for var in (self.var_tarih_bas, self.var_tarih_bit):
            raw = (var.get() or "").strip()
            if raw and raw != "gg.aa.yyyy" and len(raw) != 10:
                return False
        return True

    def _schedule_date_filter_refresh(self, delay: int = 250):
        if self._is_closed or not self._date_filter_inputs_ready():
            return
        try:
            if self._date_filter_after_id:
                self.after_cancel(self._date_filter_after_id)
        except Exception:
            pass
        self._date_filter_after_id = self.after(delay, self._apply_filter)

    # ------------------------------------------------------------
    # TAKVİM POPUP
    # ------------------------------------------------------------
    def _open_calendar(self, var: tk.StringVar, anchor_widget: tk.Widget):
        try:
            from tkcalendar import Calendar
        except ImportError:
            return

        top = tk.Toplevel(self)
        top.title("")
        top.resizable(False, False)
        top.transient(self)
        top.grab_set()

        try:
            cur = var.get().strip()
            init_date = datetime.strptime(cur, "%d.%m.%Y")
        except Exception:
            init_date = datetime.today()

        cal = Calendar(
            top,
            selectmode="day",
            year=init_date.year,
            month=init_date.month,
            day=init_date.day,
            date_pattern="dd.mm.yyyy",
            locale="tr_TR",
            font=("Segoe UI", 10),
            headersbackground="#2c3e50",
            headersforeground="white",
            selectbackground="#3498db",
            weekendbackground="#f8f9fa",
            normalbackground="white",
            bordercolor="#bdc3c7",
        )
        cal.pack(padx=8, pady=8)

        def _sec():
            var.set(cal.get_date())
            top.destroy()
            self._apply_filter()

        tk.Button(
            top, text="Seç", font=("Segoe UI", 10, "bold"),
            bg="#3498db", fg="white", relief="flat", padx=20, pady=4,
            command=_sec
        ).pack(pady=(0, 8))

        # Pencereyi anchor widget'ın altına konumlandır
        top.update_idletasks()
        x = anchor_widget.winfo_rootx()
        y = anchor_widget.winfo_rooty() + anchor_widget.winfo_height()
        sw = self.winfo_screenwidth()
        pw = top.winfo_width()
        if x + pw > sw:
            x = sw - pw - 10
        top.geometry(f"+{x}+{y}")

    # ------------------------------------------------------------
    # UI
    # ------------------------------------------------------------
    def _build_ui(self):
        main = tk.Frame(self, bg="#ecf0f1")
        main.pack(fill="both", expand=True)

        hdr = tk.Frame(main, bg="#2c3e50", height=62)
        hdr.pack(fill="x")
        hdr.pack_propagate(False)

        tk.Label(
            hdr,
            text=self._tr("siparis_ozet.header", default="📋 SİPARİŞ ÖZETİ"),
            font=("Segoe UI", 15, "bold"),
            fg="white",
            bg="#2c3e50"
        ).pack(side="left", padx=18, pady=14)

        tk.Button(
            hdr,
            text=self._tr("siparis_ozet.close", default="✖ Kapat"),
            font=("Segoe UI", 10, "bold"),
            bg="#c0392b",
            fg="white",
            relief="flat",
            padx=12,
            pady=6,
            command=self.destroy
        ).pack(side="right", padx=(0, 8), pady=12)

        tk.Button(
            hdr,
            text=self._tr("siparis_ozet.refresh", default="🔄 Yenile"),
            font=("Segoe UI", 10, "bold"),
            bg="#3498db",
            fg="white",
            relief="flat",
            padx=12,
            pady=6,
            command=self._apply_filter
        ).pack(side="right", padx=4, pady=12)

        for txt, bg, cmd in [
            ("🖨 Yazdır", "#34495e", self._print_report),
            ("📄 PDF", "#c0392b", self._export_report_pdf),
            ("📊 Excel", "#27ae60", self._export_report_excel),
        ]:
            tk.Button(
                hdr,
                text=txt,
                font=("Segoe UI", 10, "bold"),
                bg=bg,
                fg="white",
                relief="flat",
                padx=10,
                pady=6,
                cursor="hand2",
                command=cmd,
            ).pack(side="right", padx=4, pady=12)

        tk.Button(
            hdr,
            text=self._tr("siparis_ozet.main_menu", default="🏠 Ana Menü"),
            font=("Segoe UI", 10, "bold"),
            bg="#7f8c8d",
            fg="white",
            relief="flat",
            padx=12,
            pady=6,
            command=self._ana_menu
        ).pack(side="right", padx=4, pady=12)

        flt = tk.Frame(main, bg="#ffffff", bd=1, relief="solid")
        flt.pack(fill="x", padx=10, pady=(8, 6))

        # ── Sol Taraf: Arama Alanları ─────────────────────
        search_frame = tk.Frame(flt, bg="#ffffff")
        search_frame.pack(side="left", padx=(12, 20))

        tk.Label(
            search_frame,
            text=self._tr("siparis_ozet.search", default="Ara:"),
            font=("Segoe UI", 10, "bold"),
            bg="#ffffff",
            fg="#2c3e50"
        ).grid(row=0, column=0, padx=(0, 4), pady=10, sticky="w")

        ent_ara = tk.Entry(
            search_frame,
            textvariable=self.var_arama,
            font=("Segoe UI", 10),
            width=36
        )
        ent_ara.grid(row=0, column=1, padx=(0, 10), pady=10, sticky="w")
        ent_ara.bind("<KeyRelease>", self._on_search_debounced)
        ent_ara.bind("<Return>", lambda e: self._apply_filter())

        tk.Label(
            search_frame,
            text=self._tr("siparis_ozet.limit", default="Kayıt Limiti:"),
            font=("Segoe UI", 10),
            bg="#ffffff",
            fg="#2c3e50"
        ).grid(row=0, column=2, padx=(20, 4), pady=10, sticky="w")

        cmb_limit = ttk.Combobox(
            search_frame,
            textvariable=self.var_limit,
            values=["500", "1000", "2000", "5000", "10000", "TÜMÜ"],
            state="readonly",
            width=8,
            font=("Segoe UI", 10)
        )
        cmb_limit.grid(row=0, column=3, padx=(0, 10), pady=10, sticky="w")
        cmb_limit.bind("<<ComboboxSelected>>", lambda e: self._apply_filter())

        # ── Tarih Aralığı ─────────────────────────────────
        tarih_frame = tk.Frame(flt, bg="#ffffff")
        tarih_frame.pack(side="left", padx=(0, 12), pady=5)

        tk.Label(
            tarih_frame,
            text="Tarih Aralığı",
            font=("Segoe UI", 8, "bold"),
            bg="#ffffff",
            fg="#2c3e50",
        ).grid(row=0, column=0, columnspan=7, sticky="w", padx=(0, 0), pady=(0, 2))

        def _date_box(col: int, label: str, var: tk.StringVar):
            tk.Label(
                tarih_frame,
                text=label,
                font=("Segoe UI", 8, "bold"),
                bg="#ffffff",
                fg="#607d8b",
            ).grid(row=1, column=col, sticky="e", padx=(0, 4), pady=2)
            ent = create_tr_date_widget(
                tarih_frame,
                textvariable=var,
                width=12,
                font=("Segoe UI", 9, "bold"),
                entry_bg="#f8fafc",
                entry_fg="#1f2937",
                entry_border="#3498db",
                focus_border="#16a085",
                calendar_bg="#1e293b",
                calendar_fg="#ffffff",
                header_bg="#3498db",
                header_fg="#ffffff",
                select_bg="#16a085",
                select_fg="#ffffff",
                weekend_fg="#93c5fd",
                other_bg="#334155",
                other_fg="#94a3b8",
                fallback_bg="#f8fafc",
                fallback_fg="#1f2937",
                fallback_border="#3498db",
            )
            ent.grid(row=1, column=col + 1, padx=(0, 2), pady=2, ipady=2)
            ent.bind("<Return>", lambda e: self._schedule_date_filter_refresh(0))
            ent.bind("<FocusOut>", lambda e: self._schedule_date_filter_refresh(100))
            ent.bind("<<ModeksDateChanged>>", lambda e: self._schedule_date_filter_refresh(100))

            btn = tk.Button(
                tarih_frame,
                text="📅",
                font=("Segoe UI", 9, "bold"),
                bg="#3498db",
                fg="white",
                activebackground="#16a085",
                activeforeground="white",
                relief="flat",
                padx=5,
                pady=2,
                cursor="hand2",
            )
            btn.configure(command=lambda w=ent, a=btn: open_date_dropdown(w, anchor_widget=a))
            btn.grid(row=1, column=col + 2, padx=(0, 8), pady=2)
            return ent

        self._tarih_bas_widget = _date_box(0, "Başlangıç", self.var_tarih_bas)
        self._tarih_bit_widget = _date_box(3, "Bitiş", self.var_tarih_bit)

        tk.Button(
            tarih_frame, text="↺", font=("Segoe UI", 9, "bold"), bg="#ecf0f1", fg="#e74c3c",
            relief="flat", padx=6, pady=3, cursor="hand2",
            command=lambda: (self.var_tarih_bas.set(""), self.var_tarih_bit.set(""), self._apply_filter())
        ).grid(row=1, column=6, padx=(0, 4), pady=2)

        # ── Primary Actions ────────────────────────────────
        action_frame = tk.Frame(flt, bg="#ffffff")
        action_frame.pack(side="left", padx=(0, 20))

        tk.Button(
            action_frame,
            text=self._tr("siparis_ozet.clear", default="✖ Temizle"),
            font=("Segoe UI", 9, "bold"),
            bg="#bdc3c7",
            fg="#2c3e50",
            relief="flat",
            padx=10,
            pady=4,
            command=self._temizle_arama
        ).pack(side="left", padx=(0, 6))

        tk.Button(
            action_frame,
            text=self._tr("siparis_ozet.sync_dates", default="🗓 Tarihleri Güncelle"),
            font=("Segoe UI", 9, "bold"),
            bg="#8e44ad",
            fg="white",
            relief="flat",
            padx=12,
            pady=4,
            command=self._tarihleri_guncelle
        ).pack(side="left", padx=(0, 6))

        tk.Button(
            action_frame,
            text="⚡ Index",
            font=("Segoe UI", 9, "bold"),
            bg="#16a085",
            fg="white",
            relief="flat",
            padx=10,
            pady=4,
            cursor="hand2",
            command=self._indexleri_ac
        ).pack(side="left", padx=(0, 6))

        # YENİ: İptal edilenleri göster checkbox
        chk_iptal = tk.Checkbutton(
            action_frame,
            text=self._tr("siparis_ozet.show_cancelled", default="🚫 İptal Edilenleri Göster"),
            variable=self.var_show_cancelled,
            font=("Segoe UI", 9, "bold"),
            bg="#ffffff",
            fg="#c0392b",
            activebackground="#ffffff",
            activeforeground="#922b21",
            selectcolor="#fadbd8",
            command=self._apply_filter
        )
        chk_iptal.pack(side="left", padx=(0, 12))

        # ── Sağ Taraf: Durum ───────────────────────────────
        self.lbl_status = tk.Label(
            flt,
            text=self._tr("common.ready", default="Hazır"),
            font=("Segoe UI", 9),
            bg="#ffffff",
            fg="#7f8c8d"
        )
        self.lbl_status.pack(side="right", padx=(0, 12), pady=10)

        status_card = tk.Frame(main, bg="#0d1b2a", bd=1, relief="solid")
        # Inline panel gizli — detaylar popup'ta açılıyor
        # status_card.pack(fill="x", padx=10, pady=(0, 6))

        # Başlık satırı
        hdr_bar = tk.Frame(status_card, bg="#1b2838", height=36)
        hdr_bar.pack(fill="x")
        hdr_bar.pack_propagate(False)
        self.lbl_durum = tk.Label(
            hdr_bar,
            text="  Siparis secin...",
            font=("Segoe UI", 10, "bold"),
            bg="#1b2838", fg="#1abc9c", anchor="w"
        )
        self.lbl_durum.pack(side="left", padx=12, pady=6)
        tk.Frame(status_card, bg="#1abc9c", height=2).pack(fill="x")

        # Timeline container
        self._durum_frame = tk.Frame(status_card, bg="#0d1b2a")
        self._durum_frame.pack(fill="x")
        self._durum_rows: list = []

        # ── Aşama Şeridi ──────────────────────────────────
        stage_strip = tk.Frame(main, bg="#1a252f", height=46)
        stage_strip.pack(fill="x", padx=10, pady=(0, 4))
        stage_strip.pack_propagate(False)

        _STAGES = [
            ("onay_bek",    "ONAY BEKLİYOR",    "#e74c3c", "#fdecea"),
            ("kesim_bek",   "KESİM BEKLİYOR",   "#e67e22", "#fef5ec"),
            ("etiket_bek",  "ETİKET BEKLİYOR",  "#f39c12", "#fefaf0"),
            ("tutkal_bek",  "TUTKAL BEKLİYOR",   "#8e44ad", "#f5eafb"),
            ("membran_bek", "MEMBRAN BEKLİYOR",  "#2980b9", "#eaf4fb"),
            ("paket_bek",   "PAKET BEKLİYOR",    "#16a085", "#e8f8f5"),
            ("teslime_haz", "TESLİME HAZIR",     "#27ae60", "#eafaf1"),
            ("sevk_edildi", "SEVK EDİLDİ",       "#7f8c8d", "#f2f3f4"),
        ]
        for key, label_text, clr, bg in _STAGES:
            cell = tk.Frame(stage_strip, bg="#1a252f")
            cell.pack(side="left", expand=True, fill="both", padx=1, pady=3)
            lbl = tk.Label(
                cell,
                text=f"{label_text}\n— sipariş  |  — m²",
                font=("Segoe UI", 7, "bold"),
                bg=bg,
                fg=clr,
                relief="flat",
                bd=0,
                justify="center",
                padx=2,
                cursor="hand2",
            )
            lbl.pack(fill="both", expand=True)
            lbl.bind("<Button-1>", lambda e, k=key, lt=label_text, c=clr, b=bg: self._open_stage_list(k, lt, c, b))
            lbl.bind("<Enter>", lambda e, w=lbl, b=bg: w.config(relief="groove", bd=1))
            lbl.bind("<Leave>", lambda e, w=lbl: w.config(relief="flat", bd=0))
            self._stage_labels[key] = lbl

        list_outer = tk.Frame(main, bg="#ecf0f1")
        list_outer.pack(fill="both", expand=True, padx=10, pady=(0, 10))

        list_frame = tk.Frame(list_outer, bg="#ffffff", bd=1, relief="solid")
        list_frame.pack(fill="both", expand=True)

        cols = (
            "sipno", "musteri", "model", "renk", "sip_tarih",
            "onay", "onay_tarih", "kesim", "etiket", "tutkal",
            "membran", "paketleme", "teslim_t", "sevk", "sip_turu",
            "kargo", "renk2", "aciklama", "bid"
        )

        self.tree = ttk.Treeview(list_frame, columns=cols, show="headings")
        self._vsb = ttk.Scrollbar(list_frame, orient="vertical", command=self._on_vscroll)
        hsb = ttk.Scrollbar(list_frame, orient="horizontal", command=self.tree.xview)

        self.tree.configure(yscrollcommand=self._tree_scroll_proxy, xscrollcommand=hsb.set)

        self._vsb.pack(side="right", fill="y")
        hsb.pack(side="bottom", fill="x")
        self.tree.pack(side="left", fill="both", expand=True)

        headers = [
            ("sipno", self._tr("siparis_ozet.col_order_no", default="Sipariş No"), 90),
            ("musteri", self._tr("siparis_ozet.col_customer", default="Müşteri"), 180),
            ("model", self._tr("siparis_ozet.col_model", default="Model"), 110),
            ("renk", self._tr("siparis_ozet.col_color", default="Renk"), 130),
            ("sip_tarih", self._tr("siparis_ozet.col_order_date", default="Sipariş Tarihi"), 120),
            ("onay", self._tr("siparis_ozet.col_approval", default="Onay"), 100),
            ("onay_tarih", self._tr("siparis_ozet.col_approval_date", default="Onay Tarihi"), 120),
            ("kesim", self._tr("siparis_ozet.col_cutting", default="Kesim"), 110),
            ("etiket", self._tr("siparis_ozet.col_label", default="Etiket"), 110),
            ("tutkal", self._tr("siparis_ozet.col_glue", default="Tutkal"), 110),
            ("membran", self._tr("siparis_ozet.col_membrane", default="Membran"), 110),
            ("paketleme", self._tr("siparis_ozet.col_packaging", default="Paketleme"), 110),
            ("teslim_t", self._tr("siparis_ozet.col_delivery_date", default="Teslim Tarihi"), 110),
            ("sevk", self._tr("siparis_ozet.col_shipping", default="Sevk"), 110),
            ("sip_turu", self._tr("siparis_ozet.col_order_type", default="Sipariş Türü"), 120),
            ("kargo", self._tr("siparis_ozet.col_cargo", default="Kargo"), 80),
            ("renk2", self._tr("siparis_ozet.col_color2", default="Renk 2"), 100),
            ("aciklama", self._tr("siparis_ozet.col_description", default="Açıklama"), 220),
            ("bid", "B.I.D", 100),
        ]
        for col, text, width in headers:
            self.tree.heading(col, text=text)
            self.tree.column(col, width=width, anchor="center")

        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.tree.bind("<Double-1>", self._on_double_click)
        self.tree.bind("<MouseWheel>", self._on_mousewheel)
        self.tree.bind("<Button-4>", self._on_mousewheel)
        self.tree.bind("<Button-5>", self._on_mousewheel)

        bottom = tk.Frame(main, bg="#ecf0f1")
        bottom.pack(fill="x", padx=10, pady=(0, 8))

        self.lbl_siparis_sayisi = tk.Label(
            bottom,
            text=self._tr("siparis_ozet.records_zero", default="0 kayıt"),
            font=("Segoe UI", 9, "bold"),
            bg="#ecf0f1",
            fg="#2c3e50"
        )
        self.lbl_siparis_sayisi.pack(side="left")

        self.progress = ttk.Progressbar(
            bottom,
            variable=self.progress_var,
            maximum=100,
            mode="determinate",
            style="SiparisOzet.Horizontal.TProgressbar",
            length=260,
        )
        self.progress.pack(side="left", fill="x", expand=True, padx=(12, 8))

        self.lbl_progress = tk.Label(
            bottom,
            text=self._tr("common.ready", default="Hazır"),
            font=("Segoe UI", 9),
            bg="#ecf0f1",
            fg="#7f8c8d",
            width=22,
            anchor="e",
        )
        self.lbl_progress.pack(side="left")

    def _style_tree(self):
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except Exception:
            pass

        style.configure(
            "Treeview",
            font=("Segoe UI", 9),
            rowheight=23,
            background="#ffffff",
            fieldbackground="#ffffff"
        )
        style.configure(
            "Treeview.Heading",
            font=("Segoe UI", 9, "bold"),
            background="#ecf0f1"
        )
        style.configure(
            "SiparisOzet.Horizontal.TProgressbar",
            troughcolor="#d7dbdd",
            background="#3498db",
            lightcolor="#3498db",
            darkcolor="#3498db",
            bordercolor="#d7dbdd",
        )

        self.tree.tag_configure("normal", background="#ffffff", foreground="#2c3e50")
        self.tree.tag_configure("etiketlendi", background="#d5f5e3", foreground="#1e8449")
        self.tree.tag_configure("membranda", background="#d6eaf8", foreground="#1a5276")
        self.tree.tag_configure("paketlendi", background="#fdebd0", foreground="#784212")
        self.tree.tag_configure("sevk_edildi", background="#d5d8dc", foreground="#626567")
        # YENİ: İptal edilenler için kırmızı tag
        self.tree.tag_configure("iptal", background="#fadbd8", foreground="#922b21", font=("Segoe UI", 9, "italic"))

    def _format_elapsed_suffix(self) -> str:
        try:
            if self._load_started_at:
                return f" | {time.perf_counter() - self._load_started_at:.1f} sn"
        except Exception:
            pass
        return ""

    def _progress_text_with_elapsed(self, text: str) -> str:
        base = str(text or "")
        if self.is_loading:
            return base + self._format_elapsed_suffix()
        return base

    def _start_load_timer(self) -> None:
        self._stop_load_timer(clear_started=False)

        def _tick():
            if self._is_closed or not self.is_loading:
                self._load_timer_after_id = None
                return
            try:
                if self.lbl_progress is not None:
                    self.lbl_progress.config(text=self._progress_text_with_elapsed(self._progress_base_text))
            except Exception:
                pass
            try:
                self._load_timer_after_id = self.after(500, _tick)
            except Exception:
                self._load_timer_after_id = None

        try:
            self._load_timer_after_id = self.after(500, _tick)
        except Exception:
            self._load_timer_after_id = None

    def _stop_load_timer(self, *, clear_started: bool = True) -> float:
        elapsed = 0.0
        try:
            if self._load_started_at:
                elapsed = time.perf_counter() - self._load_started_at
        except Exception:
            elapsed = 0.0
        if self._load_timer_after_id:
            try:
                self.after_cancel(self._load_timer_after_id)
            except Exception:
                pass
            self._load_timer_after_id = None
        if clear_started:
            self._load_started_at = 0.0
        return elapsed

    def _set_progress_state(
        self,
        *,
        text: str,
        fg: str = "#7f8c8d",
        mode: str = "determinate",
        value: float = 0.0,
        maximum: float = 100.0,
    ) -> None:
        if self._is_closed or self.progress is None or self.lbl_progress is None:
            return

        maximum = max(float(maximum or 1.0), 1.0)
        value = min(max(float(value or 0.0), 0.0), maximum)
        self._progress_base_text = str(text or "")

        try:
            if self._progress_running:
                self.progress.stop()
                self._progress_running = False

            if mode == "indeterminate":
                self.progress.configure(mode="indeterminate", maximum=100)
                self.progress_var.set(0.0)
                self.progress.start(10)
                self._progress_running = True
            else:
                self.progress.configure(mode="determinate", maximum=maximum)
                self.progress_var.set(value)

            self.lbl_progress.config(text=self._progress_text_with_elapsed(self._progress_base_text), fg=fg)
        except Exception:
            logger.debug("Progress durumu güncellenemedi", exc_info=True)

    def _set_loading_progress(self, ready: int, total: int, *, text: Optional[str] = None, fg: str = "#3498db") -> None:
        safe_total = max(int(total or 0), 1)
        safe_ready = min(max(int(ready or 0), 0), safe_total)
        percent = int((safe_ready / safe_total) * 100) if total else 0
        label = text or self._tr(
            "siparis_ozet.progress_ratio",
            default="%{percent} ({ready}/{total})",
            percent=percent,
            ready=safe_ready,
            total=max(int(total or 0), 0),
        )
        self._set_progress_state(text=label, fg=fg, mode="determinate", value=safe_ready, maximum=safe_total)

    def _set_progress_ready(self, text: Optional[str] = None) -> None:
        self._set_progress_state(
            text=text or self._tr("common.ready", default="Hazır"),
            fg="#7f8c8d",
            mode="determinate",
            value=0,
            maximum=100,
        )

    # ------------------------------------------------------------
    # yardımcılar
    # ------------------------------------------------------------
    def _nz(self, val):
        return "" if val is None else str(val).strip()

    def _to_date_obj(self, value: Any) -> Optional[datetime]:
        if value is None:
            return None
        # DB TRY_CONVERT(DATETIME,...) zaten datetime döndürüyor — doğrudan kullan
        if isinstance(value, datetime):
            return None if (value.year, value.month, value.day) == (1900, 1, 1) else value
        from datetime import date as _date
        if isinstance(value, _date):
            if (value.year, value.month, value.day) == (1900, 1, 1):
                return None
            return datetime(value.year, value.month, value.day)
        s = str(value).strip()
        if not s:
            return None
        if s.startswith("1900-01-01") or s.startswith("01.01.1900"):
            return None
        for fmt in ("%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M", "%d.%m.%Y",
                    "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d",
                    "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M",
                    "%b %d %Y %I:%M:%S%p", "%b %d %Y %I:%M%p",
                    "%b %d %Y %I:%M:%S %p", "%b %d %Y %I:%M %p",
                    "%B %d %Y %I:%M:%S%p", "%B %d %Y %I:%M%p",
                    "%B %d %Y %I:%M:%S %p", "%B %d %Y %I:%M %p",
                    "%b %d %Y %H:%M:%S", "%b %d %Y %H:%M", "%b %d %Y",
                    "%B %d %Y %H:%M:%S", "%B %d %Y %H:%M", "%B %d %Y"):
            try:
                dt = datetime.strptime(s[:len(fmt)], fmt)
                return None if (dt.year, dt.month, dt.day) == (1900, 1, 1) else dt
            except Exception:
                continue
        return None

    def _fmt_date(self, val):
        return fmt_date(val)

    def _fmt_datetime(self, val):
        return fmt_date(val)

    def _fmt_onay(self, val):
        if val and str(val).strip():
            return self._tr("teklif_select.approved", default="✅ ONAYLANDI")
        return self._tr("teklif_select.awaiting_approval", default="🔴 ONAY BEKLİYOR")

    def _fmt_kargo(self, val):
        """Kargo alanı boşsa 'FAB.TESLİM' döndür"""
        s = self._nz(val)
        if not s:
            return "FAB.TESLİM"
        return s

    def _fmt_siparis_turu(self, val):
        """Sipariş türünü düzenle: SPESHNO -> ACİL SPESHNO, NORMALNO -> NORMALNO"""
        s = self._nz(val).upper()
        if s == "SPESHNO":
            return "ACİL SPESHNO"
        else:
            return s if s else ""

    def _load_siparisler_columns(self):
        with self.db.sql_cursor() as cur:
            cur.execute("""
                SELECT COLUMN_NAME
                FROM INFORMATION_SCHEMA.COLUMNS
                WHERE TABLE_NAME = 'SIPARISLER'
            """)
            rows = cur.fetchall()
        self._siparisler_columns_map = {str(r[0]).upper(): str(r[0]) for r in rows}
        self._siparisler_columns_upper = set(self._siparisler_columns_map.keys())

    def _actual_col(self, *candidates: str) -> str:
        for c in candidates:
            actual = self._siparisler_columns_map.get(str(c).upper())
            if actual:
                return actual
        return ""

    def _normalize_sipno(self, value: Any) -> str:
        s = self._nz(value)
        if not s:
            return ""
        try:
            return str(int(float(s)))
        except Exception:
            return s.upper()

    def _col_expr(self, alias: str, *candidates: str) -> str:
        col = self._actual_col(*candidates)
        if col:
            return f"CAST(s.{col} AS NVARCHAR(255)) AS {alias}"
        return f"CAST(NULL AS NVARCHAR(255)) AS {alias}"

    def _first_existing_col(self, *candidates: str) -> str:
        return self._actual_col(*candidates)

    def _build_where_expr(self, *candidates: str) -> str:
        actuals = [self._actual_col(c) for c in candidates]
        actuals = [c for c in actuals if c]
        if not actuals:
            return "CAST('' AS NVARCHAR(255))"
        parts = [f"NULLIF(LTRIM(RTRIM(CAST(s.{c} AS NVARCHAR(255)))), '')" for c in actuals]
        if len(parts) == 1:
            return f"CAST(ISNULL({parts[0]}, '') AS NVARCHAR(255))"
        return f"CAST(ISNULL(COALESCE({', '.join(parts)}), '') AS NVARCHAR(255))"

    def _coalesced_text_expr(self, alias: str, *candidates: str) -> str:
        actuals = [self._actual_col(c) for c in candidates]
        actuals = [c for c in actuals if c]
        if not actuals:
            return f"CAST(NULL AS NVARCHAR(255)) AS {alias}"
        parts = [f"NULLIF(LTRIM(RTRIM(CAST(s.{c} AS NVARCHAR(255)))), '')" for c in actuals]
        if len(parts) == 1:
            return f"CAST({parts[0]} AS NVARCHAR(255)) AS {alias}"
        return f"CAST(COALESCE({', '.join(parts)}) AS NVARCHAR(255)) AS {alias}"

    def _is_fast_datetime_col(self, col: str) -> bool:
        """_Tarih/_DT kolonları güncellenmişse SQL indexi kullanabilecek direkt alanlardır."""
        upper = str(col or "").upper()
        return (
            upper.endswith("_TARIH")
            or upper.endswith("_TARIHI")
            or upper.endswith("_DT")
            or upper.endswith("DT")
        )

    def _safe_datetime_expr(self, col: str, *, prefer_direct: bool = False) -> str:
        if prefer_direct or self._is_fast_datetime_col(col):
            # _Tarih/_DT kolonunu doğrudan döndür: raporları hızlandıran ana nokta bu.
            return (
                f"CASE "
                f"WHEN s.{col} IS NULL THEN NULL "
                f"WHEN TRY_CONVERT(DATE, s.{col}) = '1900-01-01' THEN NULL "
                f"ELSE s.{col} END"
            )
        raw = f"NULLIF(LTRIM(RTRIM(CAST(s.{col} AS NVARCHAR(255)))), '')"
        return (
            f"COALESCE("
            f"TRY_CONVERT(DATETIME, {raw}, 104), "
            f"TRY_CONVERT(DATETIME, {raw}, 120), "
            f"TRY_CONVERT(DATETIME, {raw}, 121), "
            f"TRY_CONVERT(DATETIME, {raw}, 126), "
            f"TRY_CONVERT(DATETIME, {raw})"
            f")"
        )

    def _build_try_datetime_expr(self, alias: str, *candidates: str) -> str:
        """
        Tarih alanı için güvenli SQL ifadesi üretir.

        Önemli fix:
        _Tarih kolonu var ama NULL ise eski metin alanına fallback yapar.
        Örnek:
            COALESCE(KESIM_Tarih, TRY_CONVERT(KESIM), ...)
        """
        actuals = [self._actual_col(c) for c in candidates]
        actuals = [c for c in actuals if c]

        if not actuals:
            return f"CAST(NULL AS DATETIME) AS {alias}"

        fast_actuals = [c for c in actuals if self._is_fast_datetime_col(c)]
        slow_actuals = [c for c in actuals if c not in fast_actuals]

        ordered = []
        seen = set()
        for c in fast_actuals + slow_actuals:
            key = str(c).upper()
            if key not in seen:
                ordered.append(c)
                seen.add(key)

        parts = [
            self._safe_datetime_expr(c, prefer_direct=self._is_fast_datetime_col(c))
            for c in ordered
        ]

        if len(parts) == 1:
            return f"{parts[0]} AS {alias}"
        return f"COALESCE({', '.join(parts)}) AS {alias}"

    def _has_value(self, val: Any) -> bool:
        if val is None:
            return False
        s = str(val).strip()
        if not s:
            return False
        if s.startswith("1900-01-01") or s.startswith("01.01.1900"):
            return False
        if isinstance(val, datetime):
            return (val.year, val.month, val.day) != (1900, 1, 1)
        return True

    def _is_onayli_row(self, row: Dict[str, Any]) -> bool:
        onay = self._nz(row.get("ONAY")).upper()
        return onay in {"ONAYLANDI", "TAMAM", "ONAY", "1", "EVET"} or self._has_value(row.get("RAW_ONAY_DT"))

    def _teslime_hazir_cutoff(self):
        try:
            gun = max(1, int(os.getenv("MODEKS_TESLIME_HAZIR_GUN", "90")))
        except Exception:
            gun = 90
        return datetime.today().date() - timedelta(days=gun)

    def _is_teslime_hazir_row(self, row: Dict[str, Any], cutoff=None) -> bool:
        if self._has_value(row.get("RAW_SEVK")):
            return False
        paket_dt = self._to_date_obj(row.get("RAW_PAKETLEME"))
        if not paket_dt:
            return False
        cutoff = cutoff or self._teslime_hazir_cutoff()
        if paket_dt.date() < cutoff:
            return False
        sip_dt = self._to_date_obj(row.get("RAW_SIPARISTARIHI"))
        return sip_dt is None or sip_dt.date() >= cutoff

    def _stage_key_for_row(self, row: Dict[str, Any], cutoff=None) -> Optional[str]:
        iptal = row.get("IPTAL")
        if iptal and str(iptal).strip():
            return None

        has_onay    = self._is_onayli_row(row)
        has_kesim   = self._has_value(row.get("RAW_KESIM"))
        has_etiket  = self._has_value(row.get("RAW_ETIKET"))
        has_tutkal  = self._has_value(row.get("RAW_TUTKAL"))
        has_membran = self._has_value(row.get("RAW_MEMBRAN"))
        has_paket   = self._has_value(row.get("RAW_PAKETLEME"))
        has_sevk    = self._has_value(row.get("RAW_SEVK"))

        # ONAY boşsa üretim aşamasına sokma.
        if not has_onay:
            return "onay_bek"

        if has_sevk:
            return "sevk_edildi"
        if has_paket:
            return "teslime_haz"
        if has_membran:
            return "paket_bek"
        if has_tutkal:
            return "membran_bek"
        if has_etiket:
            return "tutkal_bek"
        if has_kesim:
            return "etiket_bek"
        return "kesim_bek"

    def _resolve_onay_dt(self, row: Dict[str, Any]):
        raw = row.get("RAW_ONAY_DT")
        if self._has_value(raw):
            return raw
        if not self._is_onayli_row(row):
            return None
        sip_tarihi = row.get("RAW_SIPARISTARIHI")
        if self._has_value(sip_tarihi):
            return sip_tarihi
        for key in ("RAW_KESIM", "RAW_ETIKET", "RAW_TUTKAL", "RAW_MEMBRAN", "RAW_PAKETLEME", "RAW_SEVK"):
            val = row.get(key)
            if self._has_value(val):
                return val
        return None

    def _build_m2_expr(self) -> str:
        col_toplamm2 = self._actual_col("TOPLAMM2")
        col_m2 = self._actual_col("M2")
        if col_toplamm2 and col_m2:
            return f"CAST(COALESCE(NULLIF(s.{col_toplamm2}, 0), s.{col_m2}, 0) AS FLOAT) AS RAW_M2"
        elif col_toplamm2:
            return f"CAST(ISNULL(s.{col_toplamm2}, 0) AS FLOAT) AS RAW_M2"
        elif col_m2:
            return f"CAST(ISNULL(s.{col_m2}, 0) AS FLOAT) AS RAW_M2"
        return "CAST(0 AS FLOAT) AS RAW_M2"

    def _build_select_parts(self) -> List[str]:
        return [
            self._col_expr("SIPARISNO", "SIPARISNO"),
            self._col_expr("MUSTERI", "MUSTERI", "MUSTERIADI"),
            self._col_expr("MODEL", "MODEL", "MODELADI"),
            self._col_expr("RENK", "RENK", "RENKADI"),
            self._col_expr("RENK2", "RENK2"),
            self._col_expr("ACIKLAMA", "ACIKLAMA"),
            self._col_expr("BID", "BID"),
            self._col_expr("ONAY", "ONAY"),
            self._coalesced_text_expr("SIPARISTURU", "SIPARISTURU", "SIPARIS_TURU", "SIPARISTIPI", "SIPARIS_TIPI", "SIPTURU", "SIP_TURU", "SEVKTURU", "SEVK_TURU", "TESLIMTURU", "TESLIM_TURU", "TESLIMSEKLI", "KARGO"),
            self._col_expr("RAW_KARGO", "KARGO", "TESLIMSEKLI"),
            self._col_expr("RAW_PKADET", "PKADET"),
            self._col_expr("PALET", "PALET"),
            self._col_expr("IPTAL", "IPTAL"),
            self._build_m2_expr(),
            self._build_try_datetime_expr("RAW_SIPARISTARIHI", "SIPARISTARIHI_Tarih", "SIPARISTARIHI_TARIH", "SIPARISTARIHI", "SIPARIS_TARIHI"),
            self._build_try_datetime_expr("RAW_ONAY_DT", "ONAY_DT", "ONAYTARIHI", "ONAY_TARIH", "ONAYTARIHI_Tarih", "ONAYTARIHI_TARIH"),
            self._build_try_datetime_expr("RAW_KESIM", "KESIM_Tarih", "KESIM_TARIH", "KESIM", "KESIMTARIHI", "KESIM_TARIHI"),
            self._build_try_datetime_expr("RAW_ETIKET", "ETIKETTARIH_Tarih", "ETIKETTARIH_TARIH", "ETIKETTARIH", "ETIKET", "ETIKET_TARIHI"),
            self._build_try_datetime_expr("RAW_TUTKAL", "TUTKAL_Tarih", "TUTKAL1_Tarih", "TUTKAL2_Tarih", "TUTKAL_TARIH", "TUTKAL", "TUTKALTARIHI", "TUTKAL_TARIHI"),
            self._build_try_datetime_expr("RAW_MEMBRAN", "MEMBRAN_Tarih", "MEMBRAN_TARIH", "MEMBRAN", "MEMBRANTARIHI", "MEMBRAN_TARIHI"),
            self._build_try_datetime_expr("RAW_PAKETLEME", "PAKETLEME_Tarih", "PAKETLEME_TARIH", "PAKETLEME", "PAKETTARIHI", "PAKET_TARIHI"),
            self._build_try_datetime_expr("RAW_TESLIM", "TESLIMTARIHI_Tarih", "TESLIMTARIHI_TARIH", "TESLIMTARIHI", "TESLIM_TARIHI"),
            self._build_try_datetime_expr("RAW_SEVK", "SEVKTARIHI_Tarih", "SEVKTARIHI_TARIH", "SEVKTARIHI", "SEVK", "SEVK_TARIHI"),
        ]

    def _fetch_ordered_siparis_ids(self, limit_text: str, search_text: str) -> List[str]:
        sip_col = self._actual_col("SIPARISNO") or "SIPARISNO"
        top_clause = ""
        if limit_text != "TÜMÜ":
            try:
                top_n = max(1, int(limit_text))
                top_clause = f"TOP {top_n}"
            except Exception:
                top_clause = "TOP 2000"

        where_sipno = self._build_where_expr("SIPARISNO")
        where_musteri = self._build_where_expr("MUSTERI", "MUSTERIADI")
        where_model = self._build_where_expr("MODEL", "MODELADI")
        where_renk = self._build_where_expr("RENK", "RENKADI", "RENK2")
        where_renk2 = self._build_where_expr("RENK2")
        where_aciklama = self._build_where_expr("ACIKLAMA")

        sql = f"""
            SELECT {top_clause} CAST(s.{sip_col} AS NVARCHAR(255)) AS SIPARISNO
            FROM SIPARISLER s
            WHERE 1=1
        """
        params: List[Any] = []

        # Tarih aralığı filtresi: ana liste, aşama şeridi ile aynı güvenli tarih
        # ifadesini kullanır. Böylece *_Tarih kolonu boşsa eski metin tarih alanları
        # da dikkate alınır.
        sip_tarih_expr = self._stage_date_sql_expr(
            "SIPARISTARIHI_Tarih",
            "SIPARISTARIHI_TARIH",
            "SIPARISTARIHI",
            "SIPARIS_TARIHI",
        )
        tarih_bas_raw = (self.var_tarih_bas.get() or "").strip()
        tarih_bit_raw = (self.var_tarih_bit.get() or "").strip()
        if tarih_bas_raw and tarih_bas_raw != "gg.aa.yyyy":
            try:
                from datetime import datetime as _dt
                dt_bas = _dt.strptime(tarih_bas_raw, "%d.%m.%Y")
                sql += f" AND {sip_tarih_expr} >= ? "
                params.append(dt_bas)
            except ValueError:
                pass
        if tarih_bit_raw and tarih_bit_raw != "gg.aa.yyyy":
            try:
                from datetime import datetime as _dt
                dt_bit = _dt.strptime(tarih_bit_raw, "%d.%m.%Y")
                dt_bit = dt_bit.replace(hour=23, minute=59, second=59)
                sql += f" AND {sip_tarih_expr} <= ? "
                params.append(dt_bit)
            except ValueError:
                pass

        if self._actual_col("IPTAL") and not self.var_show_cancelled.get():
            sql += f" AND (s.{self._actual_col('IPTAL')} IS NULL OR LTRIM(RTRIM(CAST(s.{self._actual_col('IPTAL')} AS NVARCHAR(50)))) = '') "

        q = (search_text or '').strip()
        if q:
            if q.isdigit():
                sql += f" AND {where_sipno} LIKE ? "
                params.append(f"{q}%")
            else:
                like_q = f"%{q}%"
                sql += f"""
                    AND (
                        {where_musteri} LIKE ?
                        OR {where_model} LIKE ?
                        OR {where_renk} LIKE ?
                        OR {where_renk2} LIKE ?
                        OR {where_aciklama} LIKE ?
                    )
                """
                params.extend([like_q, like_q, like_q, like_q, like_q])

        sql += f"""
            ORDER BY
                CASE WHEN {sip_tarih_expr} IS NULL THEN 1 ELSE 0 END,
                {sip_tarih_expr} DESC,
                CASE WHEN TRY_CONVERT(BIGINT, s.{sip_col}) IS NOT NULL THEN 0 ELSE 1 END,
                TRY_CONVERT(BIGINT, s.{sip_col}) DESC,
                s.{sip_col} DESC
        """

        with self.db.sql_cursor() as cur:
            cur.execute(sql, tuple(params))
            rows = cur.fetchall()
        ordered: List[str] = []
        seen = set()
        for row in rows:
            sipno = self._nz(row[0])
            norm = self._normalize_sipno(sipno)
            if sipno and norm not in seen:
                ordered.append(sipno)
                seen.add(norm)
        return ordered

    def _fetch_rows_by_siparisnos(self, siparisnos: List[str]) -> List[Dict[str, Any]]:
        if not siparisnos:
            return []
        sip_col = self._actual_col("SIPARISNO") or "SIPARISNO"
        placeholders = ", ".join("?" for _ in siparisnos)
        sql = f"""
            SELECT
                {", ".join(self._build_select_parts())}
            FROM SIPARISLER s
            WHERE s.{sip_col} IN ({placeholders})
        """
        with self.db.sql_cursor() as cur:
            cur.execute(sql, tuple(siparisnos))
            rows = cur.fetchall()
            cols = [c[0] for c in cur.description]
        data = [dict(zip(cols, row)) for row in rows]
        order_index = {self._normalize_sipno(v) or str(v): i for i, v in enumerate(siparisnos)}
        data.sort(key=lambda r: order_index.get(self._normalize_sipno(r.get("SIPARISNO")) or self._nz(r.get("SIPARISNO")), 10**9))
        return data

    def _chunked(self, items: List[str], size: int):
        step = max(1, int(size))
        for i in range(0, len(items), step):
            yield items[i:i + step]

    def _prepare_rows(self, rows: List[Dict[str, Any]]) -> List[tuple]:
        return [(row, self._row_to_values(row), self._row_tags(row)) for row in rows]

    def _row_tags(self, row: Dict[str, Any]):
        # YENİ: Önce iptal kontrolü yap
        iptal = row.get("IPTAL")
        if iptal is not None and str(iptal).strip():
            return ("iptal",)
        
        # Diğer kontroller devam eder...
        sevk = row.get("RAW_SEVK")
        paket = row.get("RAW_PAKETLEME")
        membran = row.get("RAW_MEMBRAN")
        etiket = row.get("RAW_ETIKET")

        if sevk is not None and str(sevk).strip():
            return ("sevk_edildi",)
        elif paket is not None and str(paket).strip():
            return ("paketlendi",)
        elif membran is not None and str(membran).strip():
            return ("membranda",)
        elif etiket is not None and str(etiket).strip():
            return ("etiketlendi",)
        return ("normal",)

    def _row_to_values(self, row: Dict[str, Any]):
        onay_dt = self._resolve_onay_dt(row)
        return (
            self._nz(row.get("SIPARISNO")),
            self._nz(row.get("MUSTERI")),
            self._nz(row.get("MODEL")),
            self._nz(row.get("RENK")),
            self._fmt_datetime(row.get("RAW_SIPARISTARIHI")),
            self._fmt_onay(row.get("ONAY")),
            self._fmt_datetime(onay_dt),
            self._fmt_datetime(row.get("RAW_KESIM")),
            self._fmt_datetime(row.get("RAW_ETIKET")),
            self._fmt_datetime(row.get("RAW_TUTKAL")),
            self._fmt_datetime(row.get("RAW_MEMBRAN")),
            self._fmt_datetime(row.get("RAW_PAKETLEME")),
            self._fmt_datetime(row.get("RAW_TESLIM")),
            self._fmt_datetime(row.get("RAW_SEVK")),
            self._fmt_siparis_turu(row.get("SIPARISTURU")),
            self._fmt_kargo(row.get("RAW_KARGO")),
            self._nz(row.get("RENK2")),
            self._nz(row.get("ACIKLAMA")),
            self._nz(row.get("BID")),
        )

    # ------------------------------------------------------------
    # DATA LOAD (OPTIMIZE EDİLMİŞ)
    # ------------------------------------------------------------
    def _load_data_async(self):
        if self._is_closed:
            return

        self._load_token += 1
        token = self._load_token
        self.is_loading = True
        self._load_started_at = time.perf_counter()
        self._start_load_timer()
        self._full_data_ready = False
        self.displayed_rows = 0
        self.all_rows = []
        self._prepared_rows = []
        self._rows_by_sipno = {}
        self._ordered_siparis_ids = []
        self._loaded_cancelled_count = 0

        self.after(0, lambda: self.lbl_status.config(text=self._tr("siparis_ozet.loading_list", default="⏳ Liste hazırlanıyor..."), fg="#3498db"))
        self.after(0, lambda: self.lbl_siparis_sayisi.config(text=self._tr("siparis_ozet.loading", default="Yükleniyor..."), fg="#2c3e50"))
        self.after(0, lambda: self.tree.delete(*self.tree.get_children()))
        self.after(0, lambda: self._set_progress_state(text=self._tr("siparis_ozet.preparing_list", default="Liste hazırlanıyor..."), fg="#3498db", mode="indeterminate"))

        try:
            q = (self.var_arama.get() or "").strip()
            limit = (self.var_limit.get() or "TÜMÜ").strip()
        except Exception:
            q = ""
            limit = "2000"

        def _worker():
            try:
                if not self._siparisler_columns_map:
                    self._load_siparisler_columns()

                ordered_ids = self._fetch_ordered_siparis_ids(limit, q)
                if token != self._load_token:
                    return

                total_count = len(ordered_ids)
                self.after(
                    0,
                    lambda total_=total_count, tk_=token: (
                        None if tk_ != self._load_token else self._set_loading_progress(
                            0,
                            total_,
                            text=self._tr(
                                "siparis_ozet.progress_waiting_first_batch",
                                default="Hazırlanıyor (0/{total})",
                                total=total_,
                            ) if total_ else self._tr("siparis_ozet.progress_empty", default="Kayıt yok"),
                            fg="#3498db" if total_ else "#7f8c8d",
                        )
                    )
                )

                first_count = min(total_count, self.INITIAL_FETCH_SIZE)
                first_ids = ordered_ids[:first_count]
                first_rows = self._fetch_rows_by_siparisnos(first_ids)
                first_prepared = self._prepare_rows(first_rows)
                self.after(0, lambda rows_=first_rows, prep_=first_prepared, ids_=ordered_ids, tk_=token: self._load_initial_done(rows_, prep_, ids_, tk_))

                if total_count <= first_count:
                    self.after(0, lambda tk_=token: self._finish_background_loading(tk_))
                    return

                for id_chunk in self._chunked(ordered_ids[first_count:], self.DETAIL_FETCH_CHUNK):
                    if token != self._load_token:
                        return
                    rows_chunk = self._fetch_rows_by_siparisnos(id_chunk)
                    prep_chunk = self._prepare_rows(rows_chunk)
                    self.after(0, lambda rows_=rows_chunk, prep_=prep_chunk, tk_=token, total_=len(ordered_ids): self._append_loaded_rows(rows_, prep_, tk_, total_))

                self.after(0, lambda tk_=token: self._finish_background_loading(tk_))
            except Exception as e:
                logger.exception("Sipariş özet yükleme hatası")
                err_msg = str(e)
                self.after(0, lambda m=err_msg, tk_=token: self._load_error(m, tk_))

        Thread(target=_worker, daemon=True).start()

    def _load_initial_done(self, rows_as_dict: List[Dict[str, Any]], prepared_rows: List[tuple], ordered_ids: List[str], token: int):
        if token != self._load_token or self._is_closed:
            return

        self.all_rows = list(rows_as_dict)
        self._prepared_rows = list(prepared_rows)
        self._ordered_siparis_ids = list(ordered_ids)
        self._rows_by_sipno = {self._normalize_sipno(r.get("SIPARISNO")): r for r in rows_as_dict if self._normalize_sipno(r.get("SIPARISNO"))}
        self._loaded_cancelled_count = sum(1 for row in rows_as_dict if row.get("IPTAL") and str(row.get("IPTAL")).strip())
        self.displayed_rows = 0

        total = len(ordered_ids)
        ready = len(prepared_rows)
        self._load_more_rows()

        if total == 0:
            self.lbl_siparis_sayisi.config(text="0 kayıt", fg="#2c3e50")
            self.lbl_status.config(text=self._tr("siparis_ozet.not_found", default="Kayıt bulunamadı"), fg="#7f8c8d")
            self._set_progress_state(text=self._tr("siparis_ozet.progress_empty", default="Kayıt yok"), fg="#7f8c8d", mode="determinate", value=0, maximum=1)
        else:
            self._set_loading_progress(
                ready,
                total,
                text=self._tr(
                    "siparis_ozet.progress_loading",
                    default="%{percent} ({ready}/{total})",
                    percent=int((ready / total) * 100) if total else 0,
                    ready=ready,
                    total=total,
                ),
                fg="#f39c12" if ready < total else "#27ae60",
            )
            self.lbl_siparis_sayisi.config(text=self._tr("siparis_ozet.initial_ready", default="İlk {ready} kayıt hazır | Toplam {total}", ready=ready, total=total), fg="#2c3e50")
            if ready >= total:
                self.lbl_status.config(text=self._tr("siparis_ozet.initial_done", default="✓ {total} kayıt hazır", total=total), fg="#27ae60")
            else:
                self.lbl_status.config(text=self._tr("siparis_ozet.initial_loading_remaining", default="⚡ İlk {ready} kayıt hazır, kalanlar yükleniyor...", ready=ready), fg="#f39c12")

    def _append_loaded_rows(self, rows_chunk: List[Dict[str, Any]], prepared_chunk: List[tuple], token: int, total_count: int):
        if token != self._load_token or self._is_closed:
            return

        before = len(self.all_rows)
        for row, prepared in zip(rows_chunk, prepared_chunk):
            norm = self._normalize_sipno(row.get("SIPARISNO"))
            if norm and norm in self._rows_by_sipno:
                continue
            self.all_rows.append(row)
            self._prepared_rows.append(prepared)
            if row.get("IPTAL") and str(row.get("IPTAL")).strip():
                self._loaded_cancelled_count += 1
            if norm:
                self._rows_by_sipno[norm] = row

        ready = len(self.all_rows)
        if ready > before and self.displayed_rows < min(ready, self.BATCH_SIZE * 2):
            self.after_idle(self._load_more_rows)

        if total_count:
            self._set_loading_progress(
                ready,
                total_count,
                text=self._tr(
                    "siparis_ozet.progress_loading",
                    default="%{percent} ({ready}/{total})",
                    percent=int((ready / total_count) * 100) if total_count else 0,
                    ready=ready,
                    total=total_count,
                ),
                fg="#f39c12",
            )
            self.lbl_status.config(text=self._tr("siparis_ozet.ready_partial", default="⚡ {ready}/{total} kayıt hazır...", ready=ready, total=total_count), fg="#f39c12")
            if self.var_show_cancelled.get():
                self.lbl_siparis_sayisi.config(text=self._tr("siparis_ozet.ready_partial_with_cancelled", default="Toplam: {ready}/{total}  |  Aktif: {active}  |  🚫 İptal: {cancelled}", ready=ready, total=total_count, active=ready-self._loaded_cancelled_count, cancelled=self._loaded_cancelled_count))
            else:
                self.lbl_siparis_sayisi.config(text=self._tr("siparis_ozet.ready_partial_excluding", default="{ready}/{total} kayıt hazır (İptal edilenler hariç)", ready=ready, total=total_count))

    def _finish_background_loading(self, token: int):
        if token != self._load_token or self._is_closed:
            return
        self._full_data_ready = True
        self.is_loading = False
        self._update_stage_strip()

        # Arama kutusunda tam sipariş no varsa otomatik popup aç
        text = self.var_arama.get().strip()
        if text.isdigit() and len(text) >= 5:
            found = self._rows_by_sipno.get(self._normalize_sipno(text))
            if found:
                self._detay_popup_ac(found)

        total = len(self._ordered_siparis_ids) if self._ordered_siparis_ids else len(self.all_rows)
        ready = len(self.all_rows)
        iptal_sayisi = self._loaded_cancelled_count

        if ready or total:
            self._set_loading_progress(
                ready,
                total,
                text=self._tr(
                    "siparis_ozet.progress_done",
                    default="Tamamlandı %{percent} ({ready}/{total})",
                    percent=int((ready / max(total, 1)) * 100) if total else 100,
                    ready=ready,
                    total=total,
                ),
                fg="#27ae60",
            )
        else:
            self._set_progress_state(text=self._tr("siparis_ozet.progress_empty", default="Kayıt yok"), fg="#7f8c8d", mode="determinate", value=0, maximum=1)

        if self.var_show_cancelled.get():
            self.lbl_siparis_sayisi.config(
                text=self._tr("siparis_ozet.count_with_cancelled", default="Toplam: {ready} kayıt  |  Aktif: {active}  |  🚫 İptal: {cancelled}", ready=ready, active=ready-iptal_sayisi, cancelled=iptal_sayisi),
                fg="#c0392b" if iptal_sayisi > 0 else "#2c3e50"
            )
            self.lbl_status.config(text=self._tr("siparis_ozet.done_with_cancelled", default="✓ {ready} kayıt yüklendi (İptaller dahil)", ready=ready), fg="#27ae60")
        else:
            self.lbl_siparis_sayisi.config(text=self._tr("siparis_ozet.count_without_cancelled", default="{ready} kayıt (İptal edilenler hariç)", ready=ready), fg="#2c3e50")
            self.lbl_status.config(text=self._tr("siparis_ozet.done_without_cancelled", default="✓ {ready}/{total} kayıt yüklendi", ready=ready, total=total), fg="#27ae60")

        elapsed = self._stop_load_timer()
        try:
            if self.lbl_progress is not None:
                self.lbl_progress.config(text=f"Tamamlandı ✓ ({elapsed:.1f} sn)", fg="#27ae60")
        except Exception:
            pass

    def _load_error(self, msg: str, token: Optional[int] = None):
        if token is not None and token != self._load_token:
            return
        self.is_loading = False
        self._stop_load_timer()
        self.lbl_status.config(text=self._tr("siparis_ozet.load_error", default="❌ Yükleme hatası"), fg="#c0392b")
        self._set_progress_state(text=self._tr("siparis_ozet.progress_error", default="Yükleme hatası"), fg="#c0392b", mode="determinate", value=0, maximum=1)
        messagebox.showerror(self._tr("common.error_title", default="Hata"), self._tr("siparis_ozet.load_error_detail", default="Liste yüklenemedi:\n{error}", error=msg), parent=self)

    def _populate_tree(self):
        if self._is_closed:
            return
        try:
            self.tree.delete(*self.tree.get_children())
            self.displayed_rows = 0
            self._load_more_rows()
        except Exception:
            logger.exception("Tree populate hatası")

    def _load_more_rows(self):
        if self._is_closed or self._loading_batch:
            return

        self._loading_batch = True
        try:
            start = self.displayed_rows
            end = min(start + self.BATCH_SIZE, len(self._prepared_rows))
            for i in range(start, end):
                _row, vals, tags = self._prepared_rows[i]
                self.tree.insert("", "end", values=vals, tags=tags)
            self.displayed_rows = end

            total_ready = len(self._prepared_rows)
            if total_ready:
                if self._full_data_ready and self.displayed_rows >= total_ready:
                    self.lbl_status.config(text=self._tr("siparis_ozet.all_on_screen", default="✓ {total} kayıt - tümü ekranda", total=total_ready), fg="#27ae60")
                elif self.displayed_rows < total_ready:
                    self.lbl_status.config(text=self._tr("siparis_ozet.screen_partial", default="⚡ Ekranda {shown} / Hazır {ready}", shown=self.displayed_rows, ready=total_ready), fg="#f39c12")
        finally:
            self._loading_batch = False

    def _tree_scroll_proxy(self, first, last):
        try:
            if self._vsb is not None:
                self._vsb.set(first, last)
            if float(last) >= 0.90 and self.displayed_rows < len(self.all_rows):
                self._load_more_rows()
        except Exception:
            pass

    def _on_vscroll(self, *args):
        try:
            self.tree.yview(*args)
            y = self.tree.yview()
            if y and y[1] >= 0.90 and self.displayed_rows < len(self.all_rows):
                self._load_more_rows()
        except Exception:
            pass

    def _on_mousewheel(self, event=None):
        if self._is_closed:
            return
        try:
            if self.displayed_rows < len(self.all_rows):
                children = self.tree.get_children()
                if children:
                    last = children[-1]
                    bbox = self.tree.bbox(last)
                    if not bbox:
                        self._load_more_rows()
                        return
                    if bbox[1] < self.tree.winfo_height() + 80:
                        self._load_more_rows()
        except Exception:
            pass

    # ------------------------------------------------------------
    # ── Timeline durum paneli ─────────────────────────────────────────────
    def _durum_temizle(self):
        for w in self._durum_rows:
            try: w.destroy()
            except Exception: pass
        self._durum_rows.clear()

    def _goster_durum_timeline(self, data: Dict[str, Any]):
        """Seçili siparişin aşama geçmişini timeline olarak göster."""
        try:
            self._durum_temizle()
            self._goster_durum_timeline_impl(data)
        except Exception as e:
            logger.exception("Timeline render hatası")
            try:
                self.lbl_durum.config(text=f"  Hata: {e}")
            except Exception:
                pass

    def _goster_durum_timeline_impl(self, data: Dict[str, Any]):
        """İç implementasyon — exception dışarı çıkar."""
        # ── Renkler ──────────────────────────────────────────────────────
        BG_DONE = "#0f3d26"
        BG_WAIT = "#3d1212"
        BG_PEND = "#1a2640"
        HDR_BG  = "#0a141f"
        WHITE   = "#ffffff"
        YELLOW  = "#fbbf24"
        GREEN   = "#4ade80"
        RED     = "#f87171"
        ORANGE  = "#fb923c"
        DIM     = "#94a3b8"
        CYAN    = "#22d3ee"

        # Sabit karakter genişlikleri
        W_DURUM = 4
        W_AD    = 32
        W_TARIH = 13

        def nz(k):   return self._nz(data.get(k))
        def has(k):  return self._has_value(data.get(k))
        def to_dt(k): return self._to_date_obj(data.get(k))

        def safe_dt(raw):
            """Raw değeri datetime'a çevir; zaten datetime ise direkt döndür."""
            if raw is None:
                return None
            if isinstance(raw, datetime):
                return raw
            return self._to_date_obj(raw)

        def fmt_dt(dt_obj):
            """datetime → 'dd.mm.yyyy' string."""
            if dt_obj is None:
                return "-"
            try:
                return dt_obj.strftime("%d.%m.%Y")
            except Exception:
                return str(dt_obj)[:10]

        sip_no  = nz("SIPARISNO")
        musteri = nz("MUSTERI")
        model   = nz("MODEL")
        renk    = nz("RENK")
        palet   = nz("PALET")
        pkadet  = nz("RAW_PKADET")
        kargo   = nz("RAW_KARGO")

        # Onay bilgisi
        onay_dt_raw = self._resolve_onay_dt(data)   # ham değer (datetime veya string)
        onay_dt     = safe_dt(onay_dt_raw)           # güvenli datetime
        onay_str    = nz("ONAY").upper()
        onay_var    = has("RAW_ONAY_DT") or onay_str in {"ONAYLANDI", "TAMAM", "EVET", "1"}

        teslim_dt = safe_dt(data.get("RAW_TESLIM"))

        # Başlık
        baslik = f"  #{sip_no}  |  {musteri}  |  {model}  |  {renk}"
        self.lbl_durum.config(text=baslik)

        # Aşama listesi: (key, görünen_ad, tamamlandi_bool, bitis_datetime_or_None)
        ASAMALAR = [
            ("onay",    "Onaylandi",                 onay_var,              onay_dt),
            ("kesim",   "CNC'de kesildi",             has("RAW_KESIM"),      to_dt("RAW_KESIM")),
            ("etiket",  "Etiket / Palet yapildi",     has("RAW_ETIKET"),     to_dt("RAW_ETIKET")),
            ("tutkal",  "Tutkal / Membran preslendi", has("RAW_TUTKAL"),     to_dt("RAW_TUTKAL")),
            ("paket",   "Paketlendi",                 has("RAW_PAKETLEME"),  to_dt("RAW_PAKETLEME")),
            ("sevk",    "Teslim edildi",              has("RAW_SEVK"),       to_dt("RAW_SEVK")),
        ]

        # Başlık satırı
        hdr = tk.Frame(self._durum_frame, bg=HDR_BG, pady=3)
        hdr.pack(fill="x")
        self._durum_rows.append(hdr)
        tk.Label(hdr, text="", bg=HDR_BG, width=1).pack(side="left", padx=(6, 6))
        tk.Label(hdr, text="DURUM", font=("Segoe UI", 8, "bold"),
                 bg=HDR_BG, fg=DIM, width=W_DURUM, anchor="center").pack(side="left")
        tk.Label(hdr, text="ASAMA", font=("Segoe UI", 8, "bold"),
                 bg=HDR_BG, fg=DIM, width=W_AD, anchor="w").pack(side="left")
        tk.Label(hdr, text="TARIH", font=("Segoe UI", 8, "bold"),
                 bg=HDR_BG, fg=DIM, width=W_TARIH, anchor="center").pack(side="left")
        tk.Label(hdr, text="ACIKLAMA", font=("Segoe UI", 8, "bold"),
                 bg=HDR_BG, fg=DIM, anchor="w").pack(side="left", fill="x", expand=True)

        sep = tk.Frame(self._durum_frame, bg="#1abc9c", height=1)
        sep.pack(fill="x")
        self._durum_rows.append(sep)

        for idx, (key, ad, tamam, bitis_dt) in enumerate(ASAMALAR):
            # Önceki aşama tamamlandı mı?
            onceki_tamam = True if idx == 0 else ASAMALAR[idx - 1][2]
            bekl  = onceki_tamam and not tamam

            row_bg = BG_DONE if tamam else (BG_WAIT if bekl else BG_PEND)
            bar_c  = GREEN   if tamam else (ORANGE  if False else RED)

            row = tk.Frame(self._durum_frame, bg=row_bg)
            row.pack(fill="x", pady=1)
            self._durum_rows.append(row)

            # Renkli bar
            tk.Frame(row, bg=bar_c, width=6).pack(side="left", fill="y", padx=(0, 6))

            # Durum ikonu
            d_txt = " OK " if tamam else "  -- "
            d_fg  = GREEN  if tamam else DIM
            tk.Label(row, text=d_txt, font=("Segoe UI", 9, "bold"),
                     bg=row_bg, fg=d_fg, width=W_DURUM, anchor="center",
                     pady=5).pack(side="left")

            # Aşama adı
            tk.Label(row, text=ad, font=("Segoe UI", 10, "bold"),
                     bg=row_bg, fg=WHITE, width=W_AD, anchor="w",
                     pady=5).pack(side="left")

            # Tarih — bitis_dt her zaman datetime veya None
            if tamam and bitis_dt:
                tarih_txt = fmt_dt(bitis_dt)
                tarih_fg  = "#86efac"
            else:
                tarih_txt = "-"
                tarih_fg  = DIM
            tk.Label(row, text=tarih_txt, font=("Segoe UI", 10),
                     bg=row_bg, fg=tarih_fg, width=W_TARIH, anchor="center",
                     pady=5).pack(side="left")

            # Açıklama
            acik_txt = ""
            acik_fg  = DIM

            if tamam:
                extras = []
                acik_fg = GREEN
                if key == "etiket" and palet:
                    extras.append(f"Palet: {palet}")
                if key == "paket" and pkadet:
                    extras.append(f"{pkadet} paket")
                    acik_fg = CYAN
                if key == "sevk" and teslim_dt and bitis_dt:
                    bitis_d  = bitis_dt.date()  if isinstance(bitis_dt,  datetime) else bitis_dt
                    teslim_d = teslim_dt.date() if isinstance(teslim_dt, datetime) else teslim_dt
                    fark = (bitis_d - teslim_d).days
                    if fark < 0:
                        extras.append(f"Teslim tarihinden {abs(fark)} gun ERKEN")
                        acik_fg = GREEN
                    elif fark > 0:
                        extras.append(f"Teslim tarihinden {fark} gun GEC")
                        acik_fg = RED
                    else:
                        extras.append("Tam zamaninda teslim")
                        acik_fg = GREEN
                    if kargo:
                        extras.append(f"({kargo})")
                # Tamamlanan aşama → bir sonraki kaç gündür bekliyor?
                if idx < len(ASAMALAR) - 1:
                    sonraki_tamam = ASAMALAR[idx + 1][2]
                    if not sonraki_tamam and bitis_dt:
                        try:
                            bitis_dt_obj = bitis_dt if isinstance(bitis_dt, datetime) \
                                else datetime.combine(bitis_dt, datetime.min.time())
                            gun_bek = max(0, (datetime.now() - bitis_dt_obj).days)
                            sonraki_ad = ASAMALAR[idx + 1][1]
                            if gun_bek > 0:
                                extras.append(f"⚠ {gun_bek} gundur {sonraki_ad} bekliyor")
                            else:
                                extras.append(f"⚠ {sonraki_ad} bekliyor")
                            acik_fg = YELLOW
                        except Exception:
                            pass
                acik_txt = "   ".join(extras) if extras else "Tamamlandi"
            else:
                if bekl:
                    # Kaç gündür bekliyor?
                    onceki_bitis = ASAMALAR[idx - 1][3] if idx > 0 else None
                    gun_bek = 0
                    if onceki_bitis:
                        try:
                            bitis_dt_obj = onceki_bitis if isinstance(onceki_bitis, datetime) \
                                else datetime.combine(onceki_bitis, datetime.min.time())
                            gun_bek = max(0, (datetime.now() - bitis_dt_obj).days)
                        except Exception:
                            gun_bek = 0
                    if gun_bek > 0:
                        acik_txt = f"{gun_bek} gundur bekliyor"
                    else:
                        acik_txt = "Bu asamada bekliyor"
                    acik_fg = YELLOW
                else:
                    acik_txt = "Henuz bu asamaya gelmedi"
                    acik_fg  = DIM

            tk.Label(row, text=acik_txt, font=("Segoe UI", 9),
                     bg=row_bg, fg=acik_fg, anchor="w",
                     pady=5).pack(side="left", fill="x", expand=True, padx=(4, 10))

            # Ayraç
            div = tk.Frame(self._durum_frame, bg="#1a2a3a", height=1)
            div.pack(fill="x")
            self._durum_rows.append(div)

    # ── stage message (eski — yedek olarak tutuluyor) ────────────────────
    # ------------------------------------------------------------
    def _compute_stage_message(self, data: Dict[str, Any]) -> str:
        from datetime import date as _date

        def non_empty(name: str) -> bool:
            return self._has_value(data.get(name))

        def gun_fark(val: Any) -> int:
            dt = self._to_date_obj(val)
            if not dt:
                return 0
            return (_date.today() - dt.date()).days

        def gun_arasi(val1: Any, val2: Any) -> int:
            d1 = self._to_date_obj(val1)
            d2 = self._to_date_obj(val2)
            if not d1 or not d2:
                return 0
            return abs((d2.date() - d1.date()).days)

        sip_tarihi_raw = data.get("RAW_SIPARISTARIHI")
        onay_dt_raw = self._resolve_onay_dt(data)
        kesim_raw = data.get("RAW_KESIM")
        etiket_raw = data.get("RAW_ETIKET")
        tutkal_raw = data.get("RAW_TUTKAL")
        membran_raw = data.get("RAW_MEMBRAN")
        paket_raw = data.get("RAW_PAKETLEME")
        sevk_raw = data.get("RAW_SEVK")
        teslim_raw = data.get("RAW_TESLIM")

        sip_no = self._nz(data.get("SIPARISNO"))
        musteri = self._nz(data.get("MUSTERI"))
        model = self._nz(data.get("MODEL"))
        renk = self._nz(data.get("RENK"))

        baslik_parts = []
        if sip_no:
            baslik_parts.append(f"Sipariş No: {sip_no}")
        if musteri:
            baslik_parts.append(f"Müşteri: {musteri}")
        if model:
            baslik_parts.append(f"Model: {model}")
        if renk:
            baslik_parts.append(f"Renk: {renk}")

        baslik = "  |  ".join(baslik_parts)
        if baslik:
            baslik += "\n"

        sip_t = self._fmt_date(sip_tarihi_raw)
        onay_t = self._fmt_date(onay_dt_raw)
        kesim_t = self._fmt_date(kesim_raw)
        etiket_t = self._fmt_date(etiket_raw)
        tutkal_t = self._fmt_date(tutkal_raw)
        membran_t = self._fmt_date(membran_raw)
        paket_t = self._fmt_date(paket_raw)
        sevk_t = self._fmt_date(sevk_raw)

        palet_no = self._nz(data.get("PALET"))
        paket_adet = self._nz(data.get("RAW_PKADET"))
        kargo = self._nz(data.get("RAW_KARGO"))
        onay_str = self._nz(data.get("ONAY")).upper()
        
        # YENİ: İptal kontrolü
        iptal = self._nz(data.get("IPTAL"))
        if iptal:
            return f"{baslik}🚫 BU SİPARİŞ İPTAL EDİLMİŞTİR\nİptal Tarihi/Bilgisi: {iptal}"

        satirlar: List[str] = []

        if non_empty("RAW_SIPARISTARIHI"):
            satirlar.append(f"{sip_t} TARİHİNDE YAZILDI")

        if non_empty("RAW_ONAY_DT") or onay_str in {"ONAYLANDI", "TAMAM"}:
            gun_o = gun_arasi(sip_tarihi_raw, onay_dt_raw or sip_tarihi_raw)
            sure = f" ({gun_o} GÜN SONRA)" if gun_o > 0 else ""
            satirlar.append(f"{onay_t or sip_t or '—'} TARİHİNDE ONAYLANDI{sure}")

        if non_empty("RAW_KESIM"):
            gun_k = gun_arasi(onay_dt_raw or sip_tarihi_raw, kesim_raw)
            sure = f" (ONAYDAN SONRA {gun_k} GÜN İÇİNDE)" if gun_k > 0 else ""
            satirlar.append(f"{kesim_t} TARİHİNDE KESİLDİ{sure}")

        if non_empty("RAW_ETIKET"):
            gun_e = gun_arasi(kesim_raw or onay_dt_raw, etiket_raw)
            palet_yazi = f" {palet_no} NOLU PALET" if palet_no else ""
            sure = f" ({gun_e} GÜN SONRA)" if gun_e > 0 else ""
            satirlar.append(f"{etiket_t} TARİHİNDE ETİKETLENDİ VE PALETLENDİ{palet_yazi}{sure}")

        if non_empty("RAW_TUTKAL"):
            gun_t = gun_arasi(etiket_raw or kesim_raw, tutkal_raw)
            palet_yazi = f" {palet_no} NOLU PALET İLE" if palet_no else ""
            sure = f" ({gun_t} GÜN SONRA)" if gun_t > 0 else ""
            satirlar.append(f"{tutkal_t} TARİHİNDE{palet_yazi} TUTKAL ATILARAK PRESE GÖNDERİLDİ{sure}")

        if non_empty("RAW_MEMBRAN"):
            gun_m = gun_arasi(tutkal_raw or etiket_raw, membran_raw)
            sure = f" ({gun_m} GÜN SONRA)" if gun_m > 0 else ""
            satirlar.append(f"{membran_t} TARİHİNDE MEMBRANDA BASILDI{sure}")

        if non_empty("RAW_PAKETLEME"):
            gun_p = gun_arasi(membran_raw or tutkal_raw, paket_raw)
            sure = f" ({gun_p} GÜN SONRA)" if gun_p > 0 else ""
            satirlar.append(f"{paket_t} TARİHİNDE {paket_adet or '?'} PAKET OLARAK PAKETLENDİ{sure}")

        if non_empty("RAW_SEVK"):
            gun_s = gun_arasi(paket_raw or membran_raw, sevk_raw)
            sure = f" ({gun_s} GÜN SONRA)" if gun_s > 0 else ""
            teslim_tur = "KARGO" if ("KARGO" in str(kargo).upper()) else "FABRİKA TESLİM"
            satirlar.append(f"{sevk_t} TARİHİNDE {paket_adet or '?'} PAKET {teslim_tur} OLARAK TESLİM EDİLDİ{sure}")

        if not satirlar:
            if onay_str in {"ONAYLANDI", "TAMAM"}:
                gun = gun_fark(onay_dt_raw or sip_tarihi_raw)
                gun_y = f"{gun} GÜNDÜR" if gun > 0 else "BUGÜN"
                return baslik + f"ONAYLANDI — {gun_y} CNC KESİM İÇİN BEKLİYOR"

            gun = gun_fark(sip_tarihi_raw)
            gun_y = f"{gun} GÜNDÜR" if gun > 0 else "BUGÜN"

            if sip_t:
                return baslik + f"{sip_t} TARİHİNDE YAZILDI — ONAY BEKLİYOR ({gun_y})"
            return baslik + f"ONAY BEKLİYOR — {gun_y}"

        bekleme = ""
        if non_empty("RAW_SEVK"):
            gun = gun_fark(sevk_raw)
            bekleme = f" — {gun} GÜN ÖNCE TESLİM EDİLDİ" if gun > 0 else " — BUGÜN TESLİM EDİLDİ"
            if non_empty("RAW_TESLIM"):
                d_sevk = self._to_date_obj(sevk_raw)
                d_teslim = self._to_date_obj(teslim_raw)
                if d_sevk and d_teslim:
                    fark = (d_teslim.date() - d_sevk.date()).days
                    if fark > 0:
                        bekleme += f" (Normal teslim tarihinden {fark} gün önce)"
                    elif fark < 0:
                        bekleme += f" (Normal teslim tarihinden {abs(fark)} gün sonra)"
                    else:
                        bekleme += " (Normal teslim tarihinde)"
        elif non_empty("RAW_PAKETLEME"):
            gun = gun_fark(paket_raw)
            teslim_tur = "KARGO" if ("KARGO" in str(kargo).upper()) else "FABRİKA TESLİM"
            gun_y = f"{gun} GÜNDÜR" if gun > 0 else "BUGÜN"
            bekleme = f" — {gun_y} {teslim_tur} TESLİM EDİLMEYİ BEKLİYOR"
        elif non_empty("RAW_MEMBRAN"):
            gun = gun_fark(membran_raw)
            gun_y = f"{gun} GÜNDÜR" if gun > 0 else "BUGÜN"
            bekleme = f" — {gun_y} PAKETLENMEYİ BEKLİYOR"
        elif non_empty("RAW_TUTKAL"):
            gun = gun_fark(tutkal_raw)
            gun_y = f"{gun} GÜNDÜR" if gun > 0 else "BUGÜN"
            bekleme = f" — {gun_y} MEMBRANDA BASILMAYI BEKLİYOR"
        elif non_empty("RAW_ETIKET"):
            gun = gun_fark(etiket_raw)
            gun_y = f"{gun} GÜNDÜR" if gun > 0 else "BUGÜN"
            bekleme = f" — {gun_y} PRES İÇİN BEKLİYOR"
        elif non_empty("RAW_KESIM"):
            gun = gun_fark(kesim_raw)
            gun_y = f"{gun} GÜNDÜR" if gun > 0 else "BUGÜN"
            bekleme = f" — {gun_y} ETİKET VE PALET İÇİN BEKLİYOR"
        elif non_empty("RAW_ONAY_DT") or onay_str in {"ONAYLANDI", "TAMAM"}:
            gun = gun_fark(onay_dt_raw or sip_tarihi_raw)
            gun_y = f"{gun} GÜNDÜR" if gun > 0 else "BUGÜN"
            bekleme = f" — {gun_y} CNC KESİM İÇİN BEKLİYOR"
        else:
            gun = gun_fark(sip_tarihi_raw)
            gun_y = f"{gun} GÜNDÜR" if gun > 0 else "BUGÜN"
            bekleme = f" — ONAY BEKLİYOR ({gun_y})"

        satirlar[-1] += bekleme
        return baslik + "\n".join(satirlar)

    # ------------------------------------------------------------
    # SELECTION
    # ------------------------------------------------------------
    def _on_select(self, event=None):
        # Tek tıkla popup açılmıyor — çift tıkla sipariş detayına gidiliyor,
        # arama kutusundan tam sipariş no girilince popup açılıyor.
        pass

    def _detay_popup_ac(self, data: dict):
        """Aşama detaylarını ayrı popup pencerede göster."""
        popup = tk.Toplevel(self)
        sip_no = self._nz(data.get("SIPARISNO"))
        musteri = self._nz(data.get("MUSTERI"))
        model   = self._nz(data.get("MODEL"))
        popup.title(f"Sipariş #{sip_no} — Üretim Aşama Detayı")
        popup.configure(bg="#0d1b2a")
        popup.resizable(True, True)

        popup.update_idletasks()
        w, h = 860, 500
        sw = popup.winfo_screenwidth()
        sh = popup.winfo_screenheight()
        popup.geometry(f"{w}x{h}+{(sw - w) // 2}+{(sh - h) // 2}")

        # Başlık
        hdr_bar = tk.Frame(popup, bg="#1b2838", height=36)
        hdr_bar.pack(fill="x")
        hdr_bar.pack_propagate(False)
        lbl_pop = tk.Label(
            hdr_bar,
            text=f"  #{sip_no}  |  {musteri}  |  {model}",
            font=("Segoe UI", 10, "bold"),
            bg="#1b2838", fg="#1abc9c", anchor="w"
        )
        lbl_pop.pack(side="left", padx=12, pady=6)
        tk.Frame(popup, bg="#1abc9c", height=2).pack(fill="x")

        # Timeline alanı
        pop_frame = tk.Frame(popup, bg="#0d1b2a")
        pop_frame.pack(fill="both", expand=True)

        # Geçici olarak self._durum_frame'i popup frame'e yönlendir
        _orig_frame = self._durum_frame
        _orig_rows  = self._durum_rows
        _orig_lbl   = self.lbl_durum
        self._durum_frame = pop_frame
        self._durum_rows  = []
        self.lbl_durum    = lbl_pop
        try:
            self._goster_durum_timeline(data)
        finally:
            self._durum_frame = _orig_frame
            self._durum_rows  = _orig_rows
            self.lbl_durum    = _orig_lbl

        def _kapat():
            popup.destroy()
            try:
                self.tree.selection_remove(self.tree.selection())
            except Exception:
                pass
            self._apply_filter()

        tk.Button(
            popup, text="✖  Kapat", command=_kapat,
            bg="#c0392b", fg="white", font=("Segoe UI", 9, "bold"),
            relief="flat", padx=16, pady=6
        ).pack(pady=(4, 10))
        popup.protocol("WM_DELETE_WINDOW", _kapat)

    def _on_double_click(self, event=None):
        """
        Treeview çift tıklama düzeltmesi.

        Eski kod self.tree.selection() kullanıyordu. Tkinter'da Double-1 olayı
        bazen seçim güncellenmeden çalıştığı için, daha önce seçili kalan satır
        açılabiliyordu. Bu yüzden tıklanan satırı doğrudan mouse koordinatından
        identify_row(event.y) ile buluyoruz.
        """
        try:
            if self.tree is None:
                return

            # 1) Öncelik: gerçekten çift tıklanan satır
            row_id = ""
            if event is not None:
                try:
                    row_id = self.tree.identify_row(event.y)
                except Exception:
                    row_id = ""

            # 2) Event yoksa veya boş alana tıklandıysa mevcut seçimi kullan
            if not row_id:
                sel = self.tree.selection()
                if not sel:
                    return
                row_id = sel[0]

            vals = list(self.tree.item(row_id, "values") or [])
            if not vals:
                return

            # Görsel seçimi de tıklanan satıra sabitle
            try:
                self.tree.selection_set(row_id)
                self.tree.focus(row_id)
                self.tree.see(row_id)
            except Exception:
                pass

            cols = list(self.tree["columns"] or [])

            def _value(col_name: str, fallback_index: int = 0):
                try:
                    if col_name in cols:
                        idx = cols.index(col_name)
                        if 0 <= idx < len(vals):
                            return vals[idx]
                except Exception:
                    pass
                return vals[fallback_index] if len(vals) > fallback_index else ""

            sipno = str(_value("sipno", 0) or "").strip()
            onay_raw = _value("onay", 5)

            if not sipno:
                return

            logger.info("Sipariş özet çift tık: row_id=%s sipno=%s", row_id, sipno)
            self._siparis_ac(sipno, onay_raw)

        except Exception as e:
            logger.exception("Sipariş özet çift tıklama hatası")
            messagebox.showerror("Hata", f"Sipariş açılamadı:\n{e}", parent=self)

    # ------------------------------------------------------------
    # FORM OPENERS
    # ------------------------------------------------------------
    def _yeni_siparis(self):
        try:
            from ui.siparis_form import SiparisForm

            if self._siparis_form_instance and self._siparis_form_instance.winfo_exists():
                form = self._siparis_form_instance
                if getattr(form, "is_saved", True) is False and getattr(form, "detay_rows", []):
                    if not messagebox.askyesno(
                        self._tr("siparis_ozet.unsaved_warning_title", default="Uyarı"),
                        self._tr("siparis_ozet.unsaved_warning", default="Kaydedilmemiş değişiklikler var. Yine de yeni sipariş açılsın mı?"),
                        parent=self
                    ):
                        form.deiconify()
                        form.lift()
                        form.focus_force()
                        return

                if hasattr(form, "_temizle_form"):
                    form._temizle_form()
                if hasattr(form, "_generate_siparis_no_ui"):
                    form._generate_siparis_no_ui()
            else:
                form = SiparisForm(self.master, self.db, ozet_form=self)
                self._siparis_form_instance = form

            form.deiconify()
            form.lift()
            form.focus_force()

        except Exception as e:
            logger.exception("Yeni sipariş açma hatası")
            messagebox.showerror(self._tr("common.error_title", default="Hata"), self._tr("siparis_ozet.open_error", default="Form açılamadı:\n{error}", error=e), parent=self)

    def _siparis_ac(self, sipno, onay):
        try:
            from ui.siparis_form import SiparisForm

            sipno = str(sipno or "").strip()
            if not sipno:
                return

            # Her çift tıklamada temiz bir SiparisForm aç.
            # Böylece önceki açık formdaki current_siparis_no / kilit / seçim kalıntısı
            # yeni tıklanan siparişi etkilemez.
            old_form = None
            try:
                if self._siparis_form_instance and self._siparis_form_instance.winfo_exists():
                    old_form = self._siparis_form_instance
            except Exception:
                old_form = None

            if old_form is not None:
                try:
                    unsaved = (getattr(old_form, "is_saved", True) is False and bool(getattr(old_form, "detay_rows", [])))
                except Exception:
                    unsaved = False
                if unsaved:
                    if not messagebox.askyesno(
                        self._tr("siparis_ozet.unsaved_warning_title", default="Uyarı"),
                        self._tr("siparis_ozet.unsaved_warning", default="Kaydedilmemiş değişiklikler var. Yine de seçili sipariş açılsın mı?"),
                        parent=self
                    ):
                        old_form.deiconify()
                        old_form.lift()
                        old_form.focus_force()
                        return
                try:
                    old_form.destroy()
                except Exception:
                    pass

            form = SiparisForm(self.master, self.db, ozet_form=self)
            # SiparisForm açılışta otomatik yeni sipariş no üretir.
            # Mevcut sipariş yükleneceği için o otomatik üretimi tek seferlik kapatıyoruz.
            try:
                form._skip_auto_new_sipno_once = True
            except Exception:
                pass
            self._siparis_form_instance = form

            form.deiconify()
            try:
                self.lbl_status.config(text=f"✓ {sipno} siparişi açılıyor...", fg="#27ae60")
            except Exception:
                pass

            if hasattr(form, "siparis_yukle"):
                form.siparis_yukle(sipno)

            form.lift()
            form.focus_force()

        except Exception as e:
            logger.exception("Sipariş açma hatası")
            messagebox.showerror(self._tr("common.error_title", default="Hata"), self._tr("siparis_ozet.order_open_error", default="Sipariş açılamadı:\n{error}", error=e), parent=self)

    def _get_app_instance(self):
        try:
            w = self.master
            while w:
                if hasattr(w, "form_manager"):
                    return w
                w = w.master
            return None
        except Exception:
            return None

    # ------------------------------------------------------------
    # DATE SYNC
    # ------------------------------------------------------------
    def _indexleri_ac(self):
        """Sipariş özet ekranı için gerekli SQL indexlerini güvenli şekilde oluşturur."""
        if self._is_closed:
            return
        if not messagebox.askyesno(
            "Index Aç",
            "SIPARISLER tablosunda Sipariş Özet ekranını hızlandıracak indexler oluşturulacak.\n\n"
            "Bu işlem bir defa yapılır; ilk çalışmada birkaç dakika sürebilir.\n"
            "Devam edilsin mi?",
            parent=self,
        ):
            return

        self.lbl_status.config(text="⚡ Indexler hazırlanıyor...", fg="#16a085")
        self._set_progress_state(text="Indexler hazırlanıyor...", fg="#16a085", mode="indeterminate")

        def _worker():
            try:
                sonuc = self._create_speed_indexes_bg()
                self.after(0, lambda s=sonuc: self._indexleri_ac_bitti(s))
            except Exception as exc:
                logger.exception("Sipariş özet index oluşturma hatası")
                msg = str(exc)
                self.after(0, lambda m=msg: self._indexleri_ac_hata(m))

        Thread(target=_worker, daemon=True).start()

    def _indexleri_ac_bitti(self, sonuc: str):
        if self._is_closed:
            return
        self._set_progress_ready("Index tamamlandı ✓")
        self.lbl_status.config(text="✓ Indexler hazır", fg="#27ae60")
        messagebox.showinfo("Index Aç", sonuc, parent=self)
        self._apply_filter()

    def _indexleri_ac_hata(self, msg: str):
        if self._is_closed:
            return
        self._set_progress_ready("Index hatası")
        self.lbl_status.config(text="❌ Index hatası", fg="#c0392b")
        messagebox.showerror("Index Aç", f"Index oluşturulamadı:\n{msg}", parent=self)

    def _sql_ident(self, name: str) -> str:
        return "[" + str(name).replace("]", "]]") + "]"

    def _create_speed_indexes_bg(self) -> str:
        if not self._siparisler_columns_map:
            self._load_siparisler_columns()

        def has_col(name: str) -> str:
            return self._actual_col(name)

        index_specs = []
        sip_col = has_col("SIPARISNO")
        if sip_col:
            index_specs.append(("IX_MDS_OZET_SIPARISNO", [sip_col], []))

        include_candidates = [
            "SIPARISNO", "MUSTERI", "MUSTERIADI", "MODEL", "MODELADI", "RENK", "RENKADI", "RENK2",
            "ACIKLAMA", "BID", "ONAY", "SIPARISTURU", "KARGO", "TESLIMSEKLI", "PKADET", "PALET",
            "TOPLAMM2", "M2", "ONAY_DT", "KESIM_Tarih", "ETIKETTARIH_Tarih", "TUTKAL_Tarih",
            "MEMBRAN_Tarih", "PAKETLEME_Tarih", "TESLIMTARIHI_Tarih", "SEVKTARIHI_Tarih",
        ]

        for tarih in (
            "SIPARISTARIHI_Tarih", "SIPARISTARIHI_TARIH", "ONAY_DT", "ONAYTARIHI_Tarih",
            "KESIM_Tarih", "ETIKETTARIH_Tarih", "TUTKAL_Tarih", "MEMBRAN_Tarih",
            "PAKETLEME_Tarih", "TESLIMTARIHI_Tarih", "SEVKTARIHI_Tarih",
        ):
            col = has_col(tarih)
            if not col:
                continue
            includes = []
            for inc in include_candidates:
                actual = has_col(inc)
                if actual and actual != col and actual not in includes:
                    includes.append(actual)
            safe_suffix = col.upper().replace("_TARIH", "").replace("_TARIHI", "").replace("_DT", "")[:22]
            index_specs.append((f"IX_MDS_OZET_{safe_suffix}_FAST", [col], includes[:16]))

        created = []
        skipped = []
        errors = []
        conn = None
        cur = None
        conn_ctx = None
        try:
            if hasattr(self.db, "sql_conn"):
                conn_ctx = self.db.sql_conn(autocommit=True)
                conn = conn_ctx.__enter__()
            else:
                conn = self.db.get_sql_conn()
            try:
                conn.timeout = 600
            except Exception:
                pass
            cur = conn.cursor()

            for idx_name, key_cols, include_cols in index_specs:
                try:
                    cur.execute("SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'dbo.SIPARISLER') AND name = ?", (idx_name,))
                    if cur.fetchone():
                        skipped.append(idx_name)
                        continue
                    key_sql = ", ".join(self._sql_ident(c) for c in key_cols)
                    include_cols = [c for c in include_cols if c not in key_cols]
                    include_sql = ""
                    if include_cols:
                        include_sql = " INCLUDE (" + ", ".join(self._sql_ident(c) for c in include_cols) + ")"
                    cur.execute(f"CREATE NONCLUSTERED INDEX {self._sql_ident(idx_name)} ON dbo.SIPARISLER ({key_sql}){include_sql}")
                    created.append(idx_name)
                except Exception as exc:
                    errors.append(f"{idx_name}: {exc}")

            try:
                cur.execute("UPDATE STATISTICS dbo.SIPARISLER")
            except Exception:
                pass
            try:
                if hasattr(conn, "commit"):
                    conn.commit()
            except Exception:
                pass
        finally:
            try:
                if cur is not None:
                    cur.close()
            except Exception:
                pass
            try:
                if conn_ctx is not None:
                    conn_ctx.__exit__(None, None, None)
            except Exception:
                pass

        parts = [
            f"Oluşturulan index: {len(created)}",
            f"Zaten var: {len(skipped)}",
        ]
        if errors:
            parts.append("\nBazı indexler oluşturulamadı:")
            parts.extend(errors[:8])
        if created:
            parts.append("\nYeni indexler:")
            parts.extend(created[:12])
        return "\n".join(parts)

    def _tarihleri_guncelle(self):
        """
        Tarih sync butonu güvenli mod.
        date_sync yoksa hata fırlatmaz.
        """
        if not messagebox.askyesno(
            self._tr("siparis_ozet.sync_title", default="Tarihleri Güncelle"),
            self._tr(
                "siparis_ozet.sync_confirm",
                default="Tarih sync güvenli moda alındı. Açılışta ağır toplu SQL güncellemesi yapılmaz. Devam edilsin mi?"
            ),
            parent=self
        ):
            return

        try:
            if self.lbl_siparis_sayisi is not None and self.lbl_siparis_sayisi.winfo_exists():
                self.lbl_siparis_sayisi.config(text=self._tr("siparis_ozet.sync_wait", default="⏳ Tarih sync kontrol ediliyor..."))
        except Exception:
            pass

        def _safe_result_dict(result):
            if not isinstance(result, dict):
                return {"dt_updates": 0, "varchar_updates": 0, "skipped": True}
            return {
                "dt_updates": int(result.get("dt_updates", 0) or 0),
                "varchar_updates": int(result.get("varchar_updates", 0) or 0),
                "skipped": bool(result.get("skipped", False)),
            }

        def _worker():
            try:
                fn = run_safe_date_sync or _date_sync_disabled_result
                result = _safe_result_dict(fn(self.db))

                def _done():
                    try:
                        if self._is_closed or not self.winfo_exists():
                            return
                    except Exception:
                        return
                    try:
                        if self.lbl_siparis_sayisi is not None and self.lbl_siparis_sayisi.winfo_exists():
                            if result.get("skipped"):
                                self.lbl_siparis_sayisi.config(text="✓ Tarih sync atlandı | güvenli mod")
                            else:
                                self.lbl_siparis_sayisi.config(
                                    text=self._tr(
                                        "siparis_ozet.sync_done",
                                        default="✓ Tarih sync tamamlandı | dt={dt} | varchar={varchar}",
                                        dt=result["dt_updates"],
                                        varchar=result["varchar_updates"],
                                    )
                                )
                    except Exception:
                        pass
                    try:
                        self._apply_filter()
                    except Exception:
                        logger.debug("Tarih sync sonrası yenileme atlandı", exc_info=True)

                try:
                    self.after(0, _done)
                except Exception:
                    pass
            except Exception as e:
                logger.exception("Tarih sync hatası")
                try:
                    self.after(0, lambda e=e: messagebox.showerror("Hata", f"Tarih sync yapılamadı:\\n{e}", parent=self))
                except Exception:
                    pass

        Thread(target=_worker, daemon=True).start()

    # ------------------------------------------------------------
    # EXTERNAL UPDATE
    # ------------------------------------------------------------
    def update_siparis_onay(self, sipno: str, onay_tarih):

        sipno = str(sipno).strip()
        onay_str = "✅ ONAYLANDI"
        onay_tar_str = (
            fmt_date(onay_tarih)
            if onay_tarih
            else ""
        )

        bulundu = False
        for i, row in enumerate(self.all_rows):
            if str(row.get("SIPARISNO", "")).strip() == sipno:
                self.all_rows[i]["ONAY"] = "ONAYLANDI"
                self.all_rows[i]["RAW_ONAY_DT"] = onay_tarih
                bulundu = True
                break

        tree_guncellendi = False
        for iid in self.tree.get_children():
            vals = list(self.tree.item(iid, "values"))
            if str(vals[0]).strip() == sipno:
                vals[5] = onay_str
                vals[6] = self._fmt_datetime(onay_tarih)
                self.tree.item(iid, values=vals, tags=self._row_tags(self.all_rows[i] if bulundu else {}))
                sel = self.tree.selection()
                if sel and sel[0] == iid:
                    self._on_select()
                self.tree.see(iid)
                self.tree.selection_set(iid)
                tree_guncellendi = True
                break

        if bulundu and not tree_guncellendi:
            self._apply_filter()

    # ------------------------------------------------------------
    # FILTER / LAZY LOAD
    # ------------------------------------------------------------
    def _on_search_debounced(self, event=None):
        if self._search_timer:
            self.after_cancel(self._search_timer)
        self._search_timer = self.after(self.SEARCH_DELAY_MS, self._apply_filter)


    def _stage_m2_sql_expr(self) -> str:
        top_col = self._actual_col("TOPLAMM2")
        m2_col = self._actual_col("M2")
        def _num(c):
            return f"TRY_CONVERT(FLOAT, REPLACE(CONVERT(NVARCHAR(80), s.{c}), ',', '.'))"
        if top_col and m2_col:
            return f"ISNULL(COALESCE(NULLIF({_num(top_col)}, 0), {_num(m2_col)}), 0)"
        if top_col:
            return f"ISNULL({_num(top_col)}, 0)"
        if m2_col:
            return f"ISNULL({_num(m2_col)}, 0)"
        return "0"

    def _stage_date_sql_expr(self, *candidates: str) -> str:
        actuals = [self._actual_col(c) for c in candidates]
        actuals = [c for c in actuals if c]
        if not actuals:
            return "CAST(NULL AS DATETIME)"

        fast = [c for c in actuals if self._is_fast_datetime_col(c)]
        slow = [c for c in actuals if c not in fast]
        ordered = []
        seen = set()
        for c in fast + slow:
            key = c.upper()
            if key not in seen:
                ordered.append(c)
                seen.add(key)

        parts = []
        for c in ordered:
            if self._is_fast_datetime_col(c):
                parts.append(
                    f"CASE WHEN s.{c} IS NULL THEN NULL "
                    f"WHEN TRY_CONVERT(DATE, s.{c}) = '1900-01-01' THEN NULL "
                    f"ELSE TRY_CONVERT(DATETIME, s.{c}) END"
                )
            else:
                raw = f"NULLIF(LTRIM(RTRIM(ISNULL(TRY_CAST(s.{c} AS NVARCHAR(100)), N''))), N'')"
                parts.append(
                    "COALESCE("
                    f"TRY_CONVERT(DATETIME, {raw}, 104), "
                    f"TRY_CONVERT(DATETIME, {raw}, 103), "
                    f"TRY_CONVERT(DATETIME, {raw}, 105), "
                    f"TRY_CONVERT(DATETIME, {raw}, 120), "
                    f"TRY_CONVERT(DATETIME, {raw}, 121), "
                    f"TRY_CONVERT(DATETIME, {raw}, 126), "
                    f"TRY_CONVERT(DATETIME, {raw}, 112), "
                    f"TRY_CONVERT(DATETIME, {raw})"
                    ")"
                )
        if len(parts) == 1:
            return parts[0]
        return "COALESCE(" + ", ".join(parts) + ")"

    def _stage_base_where_sql(self):
        parts = []
        params = []

        if self._actual_col("IPTAL"):
            parts.append(f"(s.{self._actual_col('IPTAL')} IS NULL OR LTRIM(RTRIM(TRY_CAST(s.{self._actual_col('IPTAL')} AS NVARCHAR(100)))) = N'')")

        # Tarih filtresi:
        # 2026 öncesi siparişler artık arşiv/tamamlanmış kabul edilir.
        # Bu yüzden üst aşama şeridi varsayılan olarak 01.01.2026 ve sonrasını sayar.
        # Kullanıcı başlangıç tarihi girerse onun tarihi esas alınır.
        sip_dt = self._stage_date_sql_expr("SIPARISTARIHI_Tarih", "SIPARISTARIHI_TARIH", "SIPARISTARIHI", "SIPARIS_TARIHI")
        tarih_bas_raw = (self.var_tarih_bas.get() or "").strip()
        tarih_bit_raw = (self.var_tarih_bit.get() or "").strip()

        if tarih_bas_raw and tarih_bas_raw != "gg.aa.yyyy":
            try:
                dt_bas = datetime.strptime(tarih_bas_raw, "%d.%m.%Y")
            except Exception:
                dt_bas = datetime(2026, 1, 1)
        else:
            dt_bas = datetime(2026, 1, 1)

        parts.append(f"{sip_dt} >= ?")
        params.append(dt_bas)

        if tarih_bit_raw and tarih_bit_raw != "gg.aa.yyyy":
            try:
                dt_bit = datetime.strptime(tarih_bit_raw, "%d.%m.%Y").replace(hour=23, minute=59, second=59)
                parts.append(f"{sip_dt} <= ?")
                params.append(dt_bit)
            except Exception:
                pass

        q = (self.var_arama.get() or "").strip()
        if q:
            where_sipno = self._build_where_expr("SIPARISNO")
            where_musteri = self._build_where_expr("MUSTERI", "MUSTERIADI")
            where_model = self._build_where_expr("MODEL", "MODELADI")
            where_renk = self._build_where_expr("RENK", "RENKADI", "RENK2")
            where_renk2 = self._build_where_expr("RENK2")
            where_aciklama = self._build_where_expr("ACIKLAMA")
            if q.isdigit():
                parts.append(f"{where_sipno} LIKE ?")
                params.append(f"{q}%")
            else:
                like_q = f"%{q}%"
                parts.append(f"({where_musteri} LIKE ? OR {where_model} LIKE ? OR {where_renk} LIKE ? OR {where_renk2} LIKE ? OR {where_aciklama} LIKE ?)")
                params.extend([like_q, like_q, like_q, like_q, like_q])

        return (" AND ".join(parts) if parts else "1=1"), params

    def _stage_sql_cte(self):
        onay_col = self._actual_col("ONAY")
        onay_expr = f"UPPER(LTRIM(RTRIM(ISNULL(TRY_CAST(s.{onay_col} AS NVARCHAR(100)), N''))))" if onay_col else "N''"
        m2_expr = self._stage_m2_sql_expr()
        kesim_dt = self._stage_date_sql_expr("KESIM_Tarih", "KESIM_TARIH", "KESIM", "KESIMTARIHI", "KESIM_TARIHI")
        etiket_dt = self._stage_date_sql_expr("ETIKETTARIH_Tarih", "ETIKETTARIH_TARIH", "ETIKETTARIH", "ETIKET", "ETIKET_TARIHI")
        tutkal_dt = self._stage_date_sql_expr("TUTKAL_Tarih", "TUTKAL1_Tarih", "TUTKAL2_Tarih", "TUTKAL_TARIH", "TUTKAL", "TUTKALTARIHI", "TUTKAL_TARIHI")
        membran_dt = self._stage_date_sql_expr("MEMBRAN_Tarih", "MEMBRAN_TARIH", "MEMBRAN", "MEMBRANTARIHI", "MEMBRAN_TARIHI")
        paket_dt = self._stage_date_sql_expr("PAKETLEME_Tarih", "PAKETLEME_TARIH", "PAKETLEME", "PAKETTARIHI", "PAKET_TARIHI")
        sevk_dt = self._stage_date_sql_expr("SEVKTARIHI_Tarih", "SEVKTARIHI_TARIH", "SEVKTARIHI", "SEVK", "SEVK_TARIHI")
        teslim_dt = self._stage_date_sql_expr("TESLIMTARIHI_Tarih", "TESLIMTARIHI_TARIH", "TESLIMTARIHI", "TESLIM_TARIHI")
        base_where, params = self._stage_base_where_sql()

        cte = f"""
            WITH D AS
            (
                SELECT
                    SIPARISNO = TRY_CAST(s.{self._actual_col('SIPARISNO') or 'SIPARISNO'} AS NVARCHAR(255)),
                    RAW_M2 = {m2_expr},
                    ONAY_TXT = {onay_expr},
                    KESIM_DT = {kesim_dt},
                    ETIKET_DT = {etiket_dt},
                    TUTKAL_DT = {tutkal_dt},
                    MEMBRAN_DT = {membran_dt},
                    PAKET_DT = {paket_dt},
                    SEVK_DT = {sevk_dt},
                    TESLIM_DT = {teslim_dt}
                FROM dbo.SIPARISLER s WITH (NOLOCK)
                WHERE {base_where}
            )
        """
        return cte, params

    def _stage_condition_sql(self, key: str) -> str:
        approved = "(N'ONAYLANDI', N'TAMAM', N'ONAY', N'1', N'EVET', N'E', N'YES', N'Y', N'TRUE', N'OK', N'APPROVED')"
        is_onay = f"ONAY_TXT IN {approved}"
        not_onay = f"ONAY_TXT NOT IN {approved}"

        if key == "onay_bek":
            return not_onay
        if key == "kesim_bek":
            return f"{is_onay} AND KESIM_DT IS NULL"
        if key == "etiket_bek":
            return f"{is_onay} AND KESIM_DT IS NOT NULL AND ETIKET_DT IS NULL"
        if key == "tutkal_bek":
            return f"{is_onay} AND ETIKET_DT IS NOT NULL AND TUTKAL_DT IS NULL"
        if key == "membran_bek":
            return f"{is_onay} AND TUTKAL_DT IS NOT NULL AND MEMBRAN_DT IS NULL"
        if key == "paket_bek":
            return f"{is_onay} AND MEMBRAN_DT IS NOT NULL AND PAKET_DT IS NULL"
        if key == "teslime_haz":
            return f"{is_onay} AND PAKET_DT IS NOT NULL AND SEVK_DT IS NULL"
        if key == "sevk_edildi":
            return f"{is_onay} AND SEVK_DT IS NOT NULL"
        return "1=0"

    def _fetch_stage_counts_sql(self):
        cte, params = self._stage_sql_cte()
        keys = ["onay_bek", "kesim_bek", "etiket_bek", "tutkal_bek", "membran_bek", "paket_bek", "teslime_haz", "sevk_edildi"]
        selects = []
        for key in keys:
            cond = self._stage_condition_sql(key)
            selects.append(f"SUM(CASE WHEN {cond} THEN 1 ELSE 0 END) AS {key}_cnt")
            selects.append(f"SUM(CASE WHEN {cond} THEN ISNULL(RAW_M2, 0) ELSE 0 END) AS {key}_m2")
        sql = cte + "\nSELECT\n" + ",\n".join(selects) + "\nFROM D;"
        with self.db.sql_cursor() as cur:
            cur.execute(sql, tuple(params))
            row = cur.fetchone()
        counts = {k: 0 for k in keys}
        m2s = {k: 0.0 for k in keys}
        if row:
            values = list(row)
            for i, key in enumerate(keys):
                counts[key] = int(values[i * 2] or 0)
                m2s[key] = float(values[i * 2 + 1] or 0)
        return counts, m2s

    def _fetch_stage_siparisnos_sql(self, key: str, limit: int = 2000) -> List[str]:
        cte, params = self._stage_sql_cte()
        cond = self._stage_condition_sql(key)
        sql = cte + f"""
            SELECT TOP ({int(limit)}) SIPARISNO
            FROM D
            WHERE {cond}
            ORDER BY
                CASE WHEN TRY_CONVERT(BIGINT, SIPARISNO) IS NOT NULL THEN 0 ELSE 1 END,
                TRY_CONVERT(BIGINT, SIPARISNO) DESC,
                SIPARISNO DESC
        """
        with self.db.sql_cursor() as cur:
            cur.execute(sql, tuple(params))
            rows = cur.fetchall()
        return [self._nz(r[0]) for r in rows if r and self._nz(r[0])]


    def _update_stage_strip(self):
        if self._is_closed or not self._stage_labels:
            return

        _LABELS = {
            "onay_bek":    "ONAY BEKLİYOR",
            "kesim_bek":   "KESİM BEKLİYOR",
            "etiket_bek":  "ETİKET BEKLİYOR",
            "tutkal_bek":  "TUTKAL BEKLİYOR",
            "membran_bek": "MEMBRAN BEKLİYOR",
            "paket_bek":   "PAKET BEKLİYOR",
            "teslime_haz": "TESLİME HAZIR",
            "sevk_edildi": "SEVK EDİLDİ",
        }

        try:
            counts, m2s = self._fetch_stage_counts_sql()
        except Exception:
            logger.exception("Aşama şeridi SQL toplamları alınamadı; ekrandaki yüklü satırlardan hesaplanacak.")
            counts = {k: 0 for k in self._stage_labels}
            m2s = {k: 0.0 for k in self._stage_labels}

            def _m2(row):
                try:
                    v = row.get("RAW_M2")
                    if v is None:
                        return 0.0
                    if isinstance(v, (int, float)):
                        return float(v)
                    return float(str(v).replace(",", ".").strip())
                except Exception:
                    return 0.0

            cutoff = self._teslime_hazir_cutoff()
            for row in self.all_rows:
                key = self._stage_key_for_row(row, cutoff=cutoff)
                if not key:
                    continue
                counts[key] += 1
                m2s[key] += _m2(row)

        for key, lbl in self._stage_labels.items():
            n = counts.get(key, 0)
            m2 = m2s.get(key, 0.0)
            m2_str = f"{m2:,.1f} m²" if m2 > 0 else "— m²"
            lbl.config(text=f"{_LABELS[key]}\n{n} sipariş  |  {m2_str}")


    def _open_stage_list(self, key: str, title: str, clr: str, bg: str):
        """Aşama hücresine tıklanınca o aşamadaki siparişleri listele."""
        # Aşama listesini SQL'den getir: kayıt limiti 2000 olsa bile gerçek bekleyenleri göster.
        try:
            sipnos = self._fetch_stage_siparisnos_sql(key, limit=2000)
            rows_in_stage = self._fetch_rows_by_siparisnos(sipnos)
        except Exception:
            logger.exception("Aşama listesi SQL'den alınamadı; yüklü satırlardan filtrelenecek.")
            rows_in_stage = []
            cutoff = self._teslime_hazir_cutoff()
            for row in self.all_rows:
                row_key = self._stage_key_for_row(row, cutoff=cutoff)
                if row_key == key:
                    rows_in_stage.append(row)

        if not rows_in_stage:
            return

        top = tk.Toplevel(self)
        try:
            top.withdraw()
        except Exception:
            pass
        top.title(f"{title}  —  {len(rows_in_stage)} sipariş")
        top.configure(bg=bg)
        top.resizable(True, True)
        try:
            top.state("zoomed")
        except Exception:
            top.geometry("1100x650+80+80")
        top.transient(self)
        try:
            top.after(10, lambda w=top: (w.update_idletasks(), w.deiconify(), w.lift()))
        except Exception:
            pass

        # Başlık
        hdr = tk.Frame(top, bg=clr, height=48)
        hdr.pack(fill="x")
        hdr.pack_propagate(False)

        def _m2_total():
            try:
                v = row.get("RAW_M2")
                if v is None: return 0.0
                return float(v) if isinstance(v, (int, float)) else float(str(v).replace(",", "."))
            except Exception:
                return 0.0

        total_m2 = sum(_m2_total() for row in rows_in_stage)

        tk.Label(
            hdr,
            text=f"  {title}   |   {len(rows_in_stage)} sipariş   |   {total_m2:,.1f} m²",
            font=("Segoe UI", 13, "bold"),
            bg=clr, fg="white",
        ).pack(side="left", padx=16, pady=10)

        tk.Button(
            hdr, text="✖ Kapat", font=("Segoe UI", 9, "bold"),
            bg="#2c3e50", fg="white", relief="flat", padx=12, pady=4,
            cursor="hand2", command=top.destroy,
        ).pack(side="right", padx=12, pady=10)

        # Tablo
        cols = ("sipno", "musteri", "model", "renk", "sip_tarih", "teslim_tarihi", "kargo", "m2")
        col_titles = ("Sipariş No", "Müşteri", "Model", "Renk", "Sipariş Tarihi", "Teslim Tarihi", "Kargo/Fab", "m²")
        col_widths = (90, 220, 110, 160, 130, 130, 80, 80)

        frm = tk.Frame(top, bg=bg)
        frm.pack(fill="both", expand=True, padx=10, pady=8)

        tree = ttk.Treeview(frm, columns=cols, show="headings")
        vsb = ttk.Scrollbar(frm, orient="vertical", command=tree.yview)
        hsb = ttk.Scrollbar(frm, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        vsb.pack(side="right", fill="y")
        hsb.pack(side="bottom", fill="x")
        tree.pack(fill="both", expand=True)

        for col, title_txt, w in zip(cols, col_titles, col_widths):
            tree.heading(col, text=title_txt)
            tree.column(col, width=w, anchor="center")

        tree.tag_configure("odd",  background="#f8f9fa")
        tree.tag_configure("even", background="#ffffff")

        for i, row in enumerate(rows_in_stage):
            try:
                m2_val = row.get("RAW_M2")
                m2_str = f"{float(m2_val):,.2f}" if m2_val is not None else "—"
            except Exception:
                m2_str = "—"

            kargo_raw = self._nz(row.get("RAW_KARGO")).upper()
            kargo_str = "KARGO" if "KARGO" in kargo_raw else "FAB.TESLİM"

            tree.insert("", "end",
                tags=("odd" if i % 2 else "even",),
                values=(
                    self._nz(row.get("SIPARISNO")),
                    self._nz(row.get("MUSTERI")),
                    self._nz(row.get("MODEL")),
                    self._nz(row.get("RENK")),
                    self._fmt_datetime(row.get("RAW_SIPARISTARIHI")),
                    self._fmt_datetime(row.get("RAW_TESLIM")),
                    kargo_str,
                    m2_str,
                )
            )

        # Alt özet
        bot = tk.Frame(top, bg=clr, height=32)
        bot.pack(fill="x")
        bot.pack_propagate(False)
        tk.Label(
            bot,
            text=f"  Toplam: {len(rows_in_stage)} sipariş   |   {total_m2:,.1f} m²",
            font=("Segoe UI", 9, "bold"),
            bg=clr, fg="white",
        ).pack(side="left", padx=16)

    def _apply_filter(self):
        self._load_data_async()

    def _on_filter_changed(self):
        self._apply_filter()

    def _temizle_arama(self):
        self.var_arama.set("")
        self._apply_filter()

    # ------------------------------------------------------------
    # NAV
    # ------------------------------------------------------------
    def _ana_menu(self):
        try:
            app = self._get_app_instance()
            if app and hasattr(app, "form_manager"):
                if hasattr(app.form_manager, "close_form"):
                    app.form_manager.close_form("siparis_ozet")
                else:
                    self.destroy()
            else:
                self.destroy()
        except Exception:
            self.destroy()

    # ------------------------------------------------------------
    # CLOSE
    # ------------------------------------------------------------
    def destroy(self):
        self._is_closed = True
        logger.info("Sipariş özet formu kapatılıyor...")
        try:
            if self._search_timer:
                self.after_cancel(self._search_timer)
        except Exception:
            pass
        try:
            self._stop_load_timer()
        except Exception:
            pass
        try:
            if self._progress_running and self.progress is not None:
                self.progress.stop()
                self._progress_running = False
        except Exception:
            pass
        super().destroy()
