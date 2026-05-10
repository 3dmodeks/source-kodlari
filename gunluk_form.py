# ui/gunluk_form.py  — Tüm üretim aşamaları: 4×2 panel grid

import tkinter as tk
from tkinter import ttk, messagebox
import logging
import re
from datetime import date, timedelta
from typing import Optional

from core.db_manager import DatabaseManager
from ui.date_widgets import create_tr_date_widget, open_date_dropdown
from ui.report_exporter import export_report_excel, export_report_pdf, print_report_pdf, treeview_to_section
from ui.ui_helpers import fmt_date

logger = logging.getLogger(__name__)


class GunlukForm(tk.Toplevel):
    ROUNDING_TOL_M2 = 0.011
    ROUNDING_TOL_TUTAR = 0.011

    # ── Renk paleti ─────────────────────────────────────────────────────────
    C_BG     = "#0F1923"
    C_PANEL  = "#16232E"
    C_CARD   = "#1C2E3E"
    C_BORDER = "#243447"
    C_TEXT   = "#D8E6EE"
    C_MUTED  = "#6A8899"
    C_ROW_A  = "#1C2E3E"
    C_ROW_B  = "#17283A"
    C_SEL    = "#1A4A6A"
    C_FOOT   = "#0C1520"

    # Aşama renkleri (header_bg, accent)
    S_ONAY    = ("#1A5F7A", "#2AA8D0")   # Mavi
    S_CNC     = ("#1A4A2E", "#2ECC71")   # Yeşil
    S_ETIKET  = ("#4A1A6B", "#A855F7")   # Mor
    S_TUTKAL  = ("#6B1A4A", "#EC4899")   # Pembe
    S_MEMBRAN = ("#1A3A6B", "#60A5FA")   # Lacivert
    S_PAKET   = ("#4A3A1A", "#FBBF24")   # Sarı
    S_SEVK    = ("#065f46", "#34D399")   # Koyu yeşil
    S_EKUCR   = ("#1A6B3A", "#2ED88A")   # Yeşil
    S_FIREB   = ("#6B3D0F", "#D8892E")   # Turuncu

    def __init__(self, parent, db_manager: DatabaseManager):
        super().__init__(parent)
        try:
            self.withdraw()
        except Exception:
            pass
        self.parent = parent
        self.db = db_manager
        self.var_baslangic = tk.StringVar()
        self.var_bitis     = tk.StringVar()

        # Treeview referansları
        self.onay_tree:     Optional[ttk.Treeview] = None
        self.cnc_tree:      Optional[ttk.Treeview] = None
        self.etiket_tree:   Optional[ttk.Treeview] = None
        self.tutkal_tree:   Optional[ttk.Treeview] = None
        self.membran_tree:  Optional[ttk.Treeview] = None
        self.paket_tree:    Optional[ttk.Treeview] = None
        self.sevk_tree:     Optional[ttk.Treeview] = None
        self.extras_tree:   Optional[ttk.Treeview] = None
        self.firebird_tree: Optional[ttk.Treeview] = None

        # Footer etiketleri
        self.lbl_onay_m2 = self.lbl_onay_tutar = self.lbl_onay_adet = None
        self.lbl_cnc_adet = self.lbl_cnc_m2 = None
        self.lbl_etiket_adet = self.lbl_etiket_m2 = None
        self.lbl_tutkal_adet = self.lbl_tutkal_m2 = None
        self.lbl_membran_adet = self.lbl_membran_m2 = None
        self.lbl_paket_adet = self.lbl_paket_m2 = None
        self.lbl_paket_kargo_m2 = self.lbl_paket_kargo_paket = None
        self.lbl_paket_fab_m2   = self.lbl_paket_fab_paket   = None
        self.lbl_sevk_adet = self.lbl_sevk_m2 = None
        self.lbl_ext_m2 = self.lbl_ext_acil = self.lbl_ext_kargo = None
        self.lbl_ext_kapak = self.lbl_ext_genel = None
        self.lbl_fb_m2 = self.lbl_fb_tutar = None

        self._mds_close_button_installed = True
        self._configure_window()
        self._build_layout()
        self._set_default_dates()
        # Açılışta otomatik veri yükle
        self.after(500, self._listele)
        logger.info("✓ Günlük rapor formu açıldı")

    # ────────────────────────────────────────────────────────────────────────
    def _configure_window(self):
        self.title("MDS – Günlük Rapor")
        self.configure(bg=self.C_BG)
        self.resizable(True, True)
        try:
            self.state("zoomed")
        except Exception:
            self.geometry(f"{self.winfo_screenwidth()}x{self.winfo_screenheight()}+0+0")

    # ────────────────────────────────────────────────────────────────────────
    def _build_layout(self):
        C = self

        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure("Dark.Treeview",
            background=C.C_ROW_A, foreground=C.C_TEXT,
            fieldbackground=C.C_ROW_A, rowheight=22,
            font=("Consolas", 8), borderwidth=0)
        style.configure("Dark.Treeview.Heading",
            background=C.C_BORDER, foreground=C.C_MUTED,
            font=("Segoe UI", 8, "bold"), relief="flat", borderwidth=0)
        style.map("Dark.Treeview",
            background=[("selected", C.C_SEL)],
            foreground=[("selected", "white")])

        # ── Topbar ──────────────────────────────────────────────────────────
        topbar = tk.Frame(self, bg=C.C_FOOT, height=48)
        topbar.pack(fill="x")
        topbar.pack_propagate(False)

        tk.Label(topbar, text="◈ GÜNLÜK RAPOR",
                 font=("Segoe UI", 12, "bold"),
                 fg=C.C_TEXT, bg=C.C_FOOT).pack(side="left", padx=14, pady=8)

        report_bar = tk.Frame(topbar, bg=C.C_FOOT)
        report_bar.pack(side="left", padx=(4, 0))
        for txt, bg, cmd in [
            ("📊 Excel", "#16a34a", self._export_report_excel),
            ("📄 PDF", "#dc2626", self._export_report_pdf),
            ("🖨 Yazdır", "#334155", self._print_report),
        ]:
            tk.Button(report_bar, text=txt, font=("Segoe UI", 8, "bold"),
                      bg=bg, fg="white", activebackground=bg,
                      activeforeground="white", relief="flat", bd=0,
                      padx=7, pady=4, cursor="hand2",
                      command=cmd).pack(side="left", padx=(0, 3))

        filtre = tk.Frame(topbar, bg=C.C_FOOT)
        filtre.pack(side="right", padx=8)

        def lbl(t):
            return tk.Label(filtre, text=t, font=("Segoe UI", 9),
                            fg=C.C_MUTED, bg=C.C_FOOT)

        def _make_dw(var):
            return create_tr_date_widget(
                filtre, textvariable=var, width=10,
                font=("Consolas", 9, "bold"),
                entry_bg=C.C_CARD, entry_fg=C.C_TEXT,
                entry_border="#2AA8D0", focus_border="#67E8F9",
                calendar_bg=C.C_PANEL, calendar_fg=C.C_TEXT,
                header_bg="#0D3349", header_fg="#AED6F1",
                select_bg="#2E86C1", select_fg="#FFFFFF",
                weekend_fg="#AED6F1", other_bg=C.C_BORDER,
                other_fg=C.C_MUTED, fallback_bg=C.C_CARD,
                fallback_fg=C.C_TEXT, fallback_border=C.C_BORDER,
            )

        BTN = dict(font=("Segoe UI", 8, "bold"), relief="flat", bd=0,
                   padx=6, pady=4, cursor="hand2")

        lbl("Başlangıç:").pack(side="left", padx=(0, 2))
        self._w_bas = _make_dw(self.var_baslangic)
        self._w_bas.pack(side="left", padx=(0, 2))
        b_bas = tk.Button(filtre, text="📅", bg="#1A5276", fg="white",
                          activebackground="#2E86C1", activeforeground="white",
                          **BTN)
        b_bas.configure(command=lambda: open_date_dropdown(self._w_bas, anchor_widget=b_bas))
        b_bas.pack(side="left", padx=(0, 8))

        lbl("Bitiş:").pack(side="left", padx=(0, 2))
        self._w_bit = _make_dw(self.var_bitis)
        self._w_bit.pack(side="left", padx=(0, 2))
        b_bit = tk.Button(filtre, text="📅", bg="#1A5276", fg="white",
                          activebackground="#2E86C1", activeforeground="white",
                          **BTN)
        b_bit.configure(command=lambda: open_date_dropdown(self._w_bit, anchor_widget=b_bit))
        b_bit.pack(side="left", padx=(0, 8))

        # Takvimden tarih seçilince veya elle yazılınca otomatik listele
        def _on_date_changed(event=None):
            _auto_listele()

        # _w_bas ve _w_bit içindeki Entry widget'larını bul ve bağla
        for _w in (self._w_bas, self._w_bit):
            try:
                # Eğer doğrudan Entry ise
                if isinstance(_w, tk.Entry):
                    _w.bind("<KeyRelease>", _on_date_changed)
                    _w.bind("<<ModeksDateChanged>>", _on_date_changed)
                else:
                    # Frame/Container içindeki Entry'yi bul
                    for child in _w.winfo_children():
                        if isinstance(child, tk.Entry):
                            child.bind("<KeyRelease>", _on_date_changed)
                            child.bind("<<ModeksDateChanged>>", _on_date_changed)
                            break
                    _w.bind("<<ModeksDateChanged>>", _on_date_changed)
            except Exception:
                pass

        self._listele_job = None  # debounce timer id

        def _auto_listele():
            """Debounce: 300ms bekle, sonra listele"""
            if len(self.var_baslangic.get().strip()) != 10 or len(self.var_bitis.get().strip()) != 10:
                return
            if self._listele_job is not None:
                self.after_cancel(self._listele_job)
            self._listele_job = self.after(300, self._listele)

        def _set_bugun():
            t = date.today()
            self.var_baslangic.set(t.strftime("%d.%m.%Y"))
            self.var_bitis.set(t.strftime("%d.%m.%Y"))
            _auto_listele()

        def _set_hafta():
            today = date.today()
            pzt = today - timedelta(days=today.weekday())
            self.var_baslangic.set(pzt.strftime("%d.%m.%Y"))
            self.var_bitis.set(today.strftime("%d.%m.%Y"))
            _auto_listele()

        def _set_ay():
            today = date.today()
            self.var_baslangic.set(today.replace(day=1).strftime("%d.%m.%Y"))
            self.var_bitis.set(today.strftime("%d.%m.%Y"))
            _auto_listele()

        def _set_son30():
            today = date.today()
            self.var_baslangic.set((today - timedelta(days=29)).strftime("%d.%m.%Y"))
            self.var_bitis.set(today.strftime("%d.%m.%Y"))
            _auto_listele()

        for txt, cmd, bg, fg in [
            ("BUGÜN",    _set_bugun, "#1A3A6B", "#93C5FD"),
            ("BU HAFTA", _set_hafta, "#1A3A4B", "#67E8F9"),
            ("BU AY",    _set_ay,    "#1A4A3B", "#6EE7B7"),
            ("SON 30",   _set_son30, "#4D3A00", "#FAD7A0"),
        ]:
            tk.Button(filtre, text=txt, bg=bg, fg=fg,
                      activebackground=bg, activeforeground="white",
                      command=cmd, **BTN).pack(side="left", padx=(0, 3))

        tk.Button(filtre, text="  ▶  LİSTELE  ",
                  font=("Segoe UI", 9, "bold"),
                  bg="#2AA8D0", fg=C.C_FOOT,
                  activebackground="#1A8BB8", activeforeground="white",
                  relief="flat", bd=0, padx=6, pady=5,
                  cursor="hand2", command=self._listele).pack(side="left", padx=(4, 0))

        tk.Button(filtre, text="🏠 ANA MENÜ",
                  font=("Segoe UI", 9, "bold"),
                  bg="#243447", fg=C.C_TEXT,
                  activebackground="#1A2B3A", activeforeground="white",
                  relief="flat", bd=0, padx=10, pady=5,
                  cursor="hand2", command=self._ana_menu).pack(side="left", padx=(6, 0))

        # ── 4×2 Panel Grid ──────────────────────────────────────────────────
        panels = tk.Frame(self, bg=C.C_BG)
        panels.pack(fill="both", expand=True, padx=4, pady=4)
        for c in range(4):
            panels.columnconfigure(c, weight=1)
        panels.rowconfigure(0, weight=1)
        panels.rowconfigure(1, weight=1)

        # Sütun genişlikleri (küçük tablo için kısa sütunlar)
        _STD_COLS = [
            ("sipno","Sip.No",65), ("musteri","Müşteri",130),
            ("renk","Renk",110),   ("m2","M²",52),
        ]

        # ── Satır 0 ─────────────────────────────────────────────────────────

        # 0,0 — Onaylananlar
        p, tf = self._panel(panels, 0, 0, *C.S_ONAY,
                            "✓", "ONAYLANANLAR", "Onay tarihi aralığında")
        self.onay_tree = self._tree(tf, C.S_ONAY[1],
            ("sipno","musteri","renk","m2","tutar","tarih"),
            _STD_COLS + [("tutar","Tutar",85), ("tarih","Onay Tarihi",105)])
        self._footer(p, C.S_ONAY[1], [
            ("lbl_onay_adet", "Adet: –"),
            ("lbl_onay_m2",   "M²: –"),
            ("lbl_onay_tutar","Tutar: –"),
        ])

        # 0,1 — CNC Kesim
        p, tf = self._panel(panels, 0, 1, *C.S_CNC,
                            "⚙", "CNC KESİM", "Kesim tarihi aralığında")
        self.cnc_tree = self._tree(tf, C.S_CNC[1],
            ("sipno","musteri","renk","model","m2","tarih"),
            _STD_COLS + [("model","Model",80), ("tarih","Kesim Saati",105)])
        self._footer(p, C.S_CNC[1], [
            ("lbl_cnc_adet","Adet: –"),
            ("lbl_cnc_m2",  "M²: –"),
        ])

        # 0,2 — Etiket/Palet
        p, tf = self._panel(panels, 0, 2, *C.S_ETIKET,
                            "🏷", "ETİKET / PALET", "Etiket tarihi aralığında")
        self.etiket_tree = self._tree(tf, C.S_ETIKET[1],
            ("sipno","musteri","renk","m2","palet","tarih"),
            _STD_COLS + [("palet","Palet",55), ("tarih","Etiket Tarihi",105)])
        self._footer(p, C.S_ETIKET[1], [
            ("lbl_etiket_adet","Adet: –"),
            ("lbl_etiket_m2",  "M²: –"),
        ])

        # 0,3 — Tutkal
        p, tf = self._panel(panels, 0, 3, *C.S_TUTKAL,
                            "🧴", "TUTKAL", "Tutkal tarihi aralığında")
        self.tutkal_tree = self._tree(tf, C.S_TUTKAL[1],
            ("sipno","musteri","renk","m2","tarih"),
            _STD_COLS + [("tarih","Tutkal Tarihi",105)])
        self._footer(p, C.S_TUTKAL[1], [
            ("lbl_tutkal_adet","Adet: –"),
            ("lbl_tutkal_m2",  "M²: –"),
        ])

        # ── Satır 1 ─────────────────────────────────────────────────────────

        # 1,0 — Membran
        p, tf = self._panel(panels, 1, 0, *C.S_MEMBRAN,
                            "🔧", "MEMBRAN", "Membran tarihi aralığında")
        self.membran_tree = self._tree(tf, C.S_MEMBRAN[1],
            ("sipno","musteri","renk","m2","tarih"),
            _STD_COLS + [("tarih","Membran Tarihi",105)])
        self._footer(p, C.S_MEMBRAN[1], [
            ("lbl_membran_adet","Adet: –"),
            ("lbl_membran_m2",  "M²: –"),
        ])

        # 1,1 — Paketleme
        p, tf = self._panel(panels, 1, 1, *C.S_PAKET,
                            "📦", "PAKETLEME", "Paketleme tarihi aralığında")
        self.paket_tree = self._tree(tf, C.S_PAKET[1],
            ("sipno","musteri","renk","m2","pkadet","kargo","tarih"),
            _STD_COLS + [("pkadet","Paket",40), ("kargo","Kargo/Fab",75), ("tarih","Paket Tarihi",105)])
        self._footer(p, C.S_PAKET[1], [
            ("lbl_paket_kargo_m2",    "KARGO: – m²"),
            ("lbl_paket_kargo_paket", "– paket"),
            ("lbl_paket_fab_m2",      "FAB: – m²"),
            ("lbl_paket_fab_paket",   "– paket"),
        ])

        # 1,2 — Sevk / Teslim
        p, tf = self._panel(panels, 1, 2, *C.S_SEVK,
                            "🚚", "SEVK / TESLİM", "Sevk tarihi aralığında")
        self.sevk_tree = self._tree(tf, C.S_SEVK[1],
            ("sipno","musteri","renk","m2","kargo","tarih"),
            _STD_COLS + [("kargo","Kargo/Fab",75), ("tarih","Sevk Tarihi",105)])
        self._footer(p, C.S_SEVK[1], [
            ("lbl_sevk_adet","Adet: –"),
            ("lbl_sevk_m2",  "M²: –"),
        ])

        # 1,3 — Ek Ücretler + Firebird (sekmeli)
        p, tf = self._panel(panels, 1, 3, *C.S_EKUCR,
                            "💰", "EK ÜCRETLER", "Onay tarihi · Ek fiyatlar")
        self.extras_tree = self._tree(tf, C.S_EKUCR[1],
            ("sipno","musteri","m2","acil","kargo","kapak","genel"),
            [("sipno","Sip.No",60), ("musteri","Müşteri",115),
             ("m2","M²",45), ("acil","Acil",70),
             ("kargo","Kargo",70), ("kapak","Kpk Farkı",70),
             ("genel","Genel",80)])
        self._footer(p, C.S_EKUCR[1], [
            ("lbl_ext_m2",    "M²: –"),
            ("lbl_ext_acil",  "Acil: –"),
            ("lbl_ext_kargo", "Kargo: –"),
            ("lbl_ext_kapak", "Kpk: –"),
            ("lbl_ext_genel", "Genel: –"),
        ])

        # Firebird — ayrı alt pencere (küçük, kayan)
        self._build_firebird_panel()

    # ────────────────────────────────────────────────────────────────────────
    def _build_firebird_panel(self):
        C = self
        fb_frame = tk.Frame(self, bg=C.S_FIREB[0])
        fb_frame.pack(fill="x", padx=4, pady=(0, 4))

        self._fb_expanded = False

        hdr = tk.Frame(fb_frame, bg=C.S_FIREB[0], height=28)
        hdr.pack(fill="x")
        hdr.pack_propagate(False)

        tk.Label(hdr, text="🔥  SATIŞLAR (Firebird)",
                 font=("Segoe UI", 9, "bold"),
                 fg=C.S_FIREB[1], bg=C.S_FIREB[0]).pack(side="left", padx=10, pady=4)

        self.lbl_fb_m2    = tk.Label(hdr, text="M²: –", font=("Segoe UI", 8),
                                     fg=C.S_FIREB[1], bg=C.S_FIREB[0])
        self.lbl_fb_tutar = tk.Label(hdr, text="Tutar: –", font=("Segoe UI", 8),
                                     fg=C.S_FIREB[1], bg=C.S_FIREB[0])
        self.lbl_fb_m2.pack(side="left", padx=(20, 6))
        self.lbl_fb_tutar.pack(side="left")

        btn_toggle = tk.Button(hdr, text="▼ Göster",
                               font=("Segoe UI", 8, "bold"),
                               bg=C.S_FIREB[0], fg=C.S_FIREB[1],
                               relief="flat", bd=0, cursor="hand2")
        btn_toggle.pack(side="right", padx=8)

        tk.Button(hdr, text="=== Karsilastir ===",
                  font=("Segoe UI", 8, "bold"),
                  bg="#1A4A2E", fg="#2ECC71",
                  activebackground="#0D3320", activeforeground="#2ECC71",
                  relief="flat", bd=0, padx=6, pady=3, cursor="hand2",
                  command=self._open_karsilastirma).pack(side="right", padx=(0, 4))

        # Tree baştan oluştur (gizli), veri geldiğinde dolu olsun
        fb_container = tk.Frame(fb_frame, bg=C.C_CARD, height=180)
        self.firebird_tree = self._tree(
            fb_container, C.S_FIREB[1],
            ("satis_no","musteri","m2","tutar","tarih"),
            [("satis_no","Satış No",70), ("musteri","Müşteri",160),
             ("m2","M²",60), ("tutar","Toplam",90), ("tarih","Tarih",110)])

        def _toggle():
            if not self._fb_expanded:
                fb_container.pack(fill="x", expand=False)
                btn_toggle.config(text="▲ Gizle")
                self._fb_expanded = True
            else:
                fb_container.pack_forget()
                btn_toggle.config(text="▼ Göster")
                self._fb_expanded = False

        btn_toggle.configure(command=_toggle)


    # ── Karşılaştırma Penceresi ─────────────────────────────────────────────
    def _open_karsilastirma(self):
        d1 = self._parse_tr_date(self.var_baslangic.get())
        d2 = self._parse_tr_date(self.var_bitis.get())
        if not d1 or not d2:
            from tkinter import messagebox
            messagebox.showwarning("Uyarı", "Önce tarih aralığı seçin.", parent=self)
            return
        from datetime import timedelta
        d2_open = d2 + timedelta(days=1)

        win = tk.Toplevel(self)
        win.title("SQL Server ↔ Firebird Karşılaştırma")
        win.configure(bg=self.C_BG)
        try:
            win.state("zoomed")
        except Exception:
            win.geometry("1200x700+60+60")

        hdr = tk.Frame(win, bg=self.C_FOOT, height=44)
        hdr.pack(fill="x")
        hdr.pack_propagate(False)
        tk.Label(hdr, text="⚖  SQL SERVER ↔ FİREBİRD — SİPARİŞ BAZLI KARŞILAŞTIRMA",
                 font=("Segoe UI", 11, "bold"),
                 fg=self.C_TEXT, bg=self.C_FOOT).pack(side="left", padx=14, pady=8)

        self._kar_lbl_esles      = tk.Label(hdr, text="Eşleşen: –",    font=("Segoe UI", 8), fg="#2ECC71", bg=self.C_FOOT)
        self._kar_lbl_sadece_sql = tk.Label(hdr, text="Sadece SQL: –", font=("Segoe UI", 8), fg="#FBBF24", bg=self.C_FOOT)
        self._kar_lbl_sadece_fb  = tk.Label(hdr, text="Sadece FB: –",  font=("Segoe UI", 8), fg="#F87171", bg=self.C_FOOT)
        self._kar_lbl_fark_m2    = tk.Label(hdr, text="M² Fark: –",    font=("Segoe UI", 8), fg="#60A5FA", bg=self.C_FOOT)
        self._kar_lbl_fark_tutar = tk.Label(hdr, text="Tutar Fark: –", font=("Segoe UI", 8), fg="#60A5FA", bg=self.C_FOOT)
        for lbl in (self._kar_lbl_esles, self._kar_lbl_sadece_sql,
                    self._kar_lbl_sadece_fb, self._kar_lbl_fark_m2, self._kar_lbl_fark_tutar):
            lbl.pack(side="left", padx=(12, 0))

        flt = tk.Frame(win, bg=self.C_PANEL, height=32)
        flt.pack(fill="x")
        flt.pack_propagate(False)
        BTN2 = dict(font=("Segoe UI", 8, "bold"), relief="flat", bd=0, padx=8, pady=4, cursor="hand2")
        for txt, val, bg, fg in [
            ("TÜMÜ",         "TÜMÜ",      "#243447", "#D8E6EE"),
            ("✓ Eşleşen",   "EŞLEŞEN",   "#1A4A2E", "#2ECC71"),
            ("⚠ Sadece SQL", "SADECE_SQL", "#4A3A1A", "#FBBF24"),
            ("✗ Sadece FB",  "SADECE_FB",  "#4A1A1A", "#F87171"),
            ("≠ Fark Var",   "FARK_VAR",  "#1A3A6B", "#60A5FA"),
        ]:
            tk.Button(flt, text=txt, bg=bg, fg=fg, activebackground=bg,
                      command=lambda v=val: self._kar_apply_filter(v),
                      **BTN2).pack(side="left", padx=(4, 0), pady=3)

        cols = ("sipno","musteri","sql_m2","sql_tutar","fb_m2","fb_tutar","fark_m2","fark_tutar","durum")
        hdrs = [("sipno","Sip.No",80),("musteri","Müşteri",160),
                ("sql_m2","SQL M²",70),("sql_tutar","SQL Tutar",95),
                ("fb_m2","FB M²",70),("fb_tutar","FB Tutar",95),
                ("fark_m2","M² Fark",70),("fark_tutar","Tutar Fark",95),
                ("durum","Durum",95)]

        style = ttk.Style(win)
        style.configure("Kar.Treeview",
            background=self.C_ROW_A, foreground=self.C_TEXT,
            fieldbackground=self.C_ROW_A, rowheight=22,
            font=("Consolas", 8), borderwidth=0)
        style.configure("Kar.Treeview.Heading",
            background=self.C_BORDER, foreground=self.C_MUTED,
            font=("Segoe UI", 8, "bold"), relief="flat")
        style.map("Kar.Treeview",
            background=[("selected", self.C_SEL)],
            foreground=[("selected", "white")])

        wrap = tk.Frame(win, bg=self.C_CARD)
        wrap.pack(fill="both", expand=True, padx=4, pady=4)
        vsb = tk.Scrollbar(wrap, orient="vertical", bg=self.C_BORDER, troughcolor=self.C_CARD, relief="flat", bd=0)
        hsb = tk.Scrollbar(wrap, orient="horizontal", bg=self.C_BORDER, troughcolor=self.C_CARD, relief="flat", bd=0)
        self._kar_tree = ttk.Treeview(wrap, columns=cols, show="headings",
                                      style="Kar.Treeview",
                                      yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        vsb.configure(command=self._kar_tree.yview)
        hsb.configure(command=self._kar_tree.xview)
        vsb.pack(side="right", fill="y")
        hsb.pack(side="bottom", fill="x")
        self._kar_tree.pack(fill="both", expand=True)

        for cid, ctxt, cw in hdrs:
            self._kar_tree.heading(cid, text=ctxt)
            anchor = "w" if cid in ("sipno","musteri","durum") else "e"
            self._kar_tree.column(cid, width=cw, minwidth=40, anchor=anchor)

        self._kar_tree.tag_configure("esles",      background="#0D2B1A", foreground="#A7F3D0")
        self._kar_tree.tag_configure("sadece_sql", background="#2D2000", foreground="#FDE68A")
        self._kar_tree.tag_configure("sadece_fb",  background="#2D0000", foreground="#FCA5A5")
        self._kar_tree.tag_configure("fark_var",   background="#0D1A2D", foreground="#BFDBFE")

        self._kar_all_rows = []
        self._kar_current_filter = "TÜMÜ"

        foot = tk.Frame(win, bg=self.C_FOOT, height=28)
        foot.pack(fill="x")
        foot.pack_propagate(False)
        tk.Label(foot,
                 text="🟢 Eşleşen  🟡 Sadece SQL Server  🔴 Sadece Firebird  🔵 Eşleşen ama tutar/m² farklı",
                 font=("Segoe UI", 7), fg=self.C_MUTED, bg=self.C_FOOT).pack(side="left", padx=10, pady=6)

        from threading import Thread
        Thread(target=self._listele_karsilastirma, args=(d1, d2_open), daemon=True).start()

    def _kar_apply_filter(self, filtre):
        self._kar_current_filter = filtre
        tree = self._kar_tree
        for item in tree.get_children():
            tree.delete(item)
        for row in self._kar_all_rows:
            tag = row[0]
            show = (filtre == "TÜMÜ" or
                    (filtre == "EŞLEŞEN"   and tag == "esles") or
                    (filtre == "SADECE_SQL" and tag == "sadece_sql") or
                    (filtre == "SADECE_FB"  and tag == "sadece_fb") or
                    (filtre == "FARK_VAR"   and tag == "fark_var"))
            if show:
                tree.insert("", "end", tags=(tag,), values=row[1:])

    def _listele_karsilastirma(self, d1, d2_open):
        # Tarih stringleri (Firebird icin)
        s1 = f"{d1.year:04d}-{d1.month:02d}-{d1.day:02d} 00:00:00"
        s2 = f"{d2_open.year:04d}-{d2_open.month:02d}-{d2_open.day:02d} 00:00:00"

        # SQL Server: Onaylananlar paneli ile ayni tarih filtresi
        onay_expr = self._onay_date_expr()
        sql_srv = (
            "SELECT SIPARISNO, ISNULL(MUSTERI,''), "
            "ISNULL(TOPLAMM2,ISNULL(M2,0)), ISNULL(DDSDAHILTOPLAM,ISNULL(TOPFIYAT,0)) "
            "FROM SIPARISLER "
            "WHERE (ONAY IS NOT NULL AND LTRIM(RTRIM(ONAY)) <> '') "
            "  AND " + onay_expr + " >= ? AND " + onay_expr + " < ? "
            "  AND (IPTAL IS NULL OR IPTAL = '')"
        )
        sql_hata = None
        sql_rows = []
        try:
            conn = self.db.get_sql_conn()
            cur = conn.cursor()
            cur.execute(sql_srv, (d1, d2_open))
            sql_rows = cur.fetchall()
            cur.close()
        except Exception as e:
            sql_hata = str(e)
            logger.error("Karsilastirma SQL hatasi: %s", e)

        def _norm_sipno(raw):
            """SIPARISNO / SATIS_NO → tutarlı string anahtar.
            pyodbc bazı INT kolonları float (148260.0) veya Decimal olarak döndürür.
            int(float(...)) her iki durumu da normalize eder."""
            if raw is None:
                return ""
            s = str(raw).strip()
            if not s:
                return ""
            try:
                return str(int(float(s)))
            except (ValueError, TypeError):
                return s

        sql_dict = {}
        for r in sql_rows:
            sipno = _norm_sipno(r[0])
            if sipno:
                sql_dict[sipno] = (str(r[1] or ""), float(r[2] or 0), float(r[3] or 0))

        # DEBUG — ilk 5 SQL kaydını logla (eşleşme sorunu varsa görünür)
        for i, (k, v) in enumerate(list(sql_dict.items())[:5]):
            logger.debug("SQL sipno[%d]: key=%r musteri=%r", i, k, v[0])

        # Firebird'de SATIS_NO satış fişi numarası olabiliyor; sipariş no
        # genelde ACIKLAMA başında duruyor. ALINANLAR bu projede ürün/renk
        # olarak yazıldığı için sadece sayısal olduğunda yedek anahtar sayılır.
        fb_dict = {}
        fb_hata = None
        fb_conn = self.db.firebird_conn
        fb_raw_rows = []
        if fb_conn:
            fb_cols = self._firebird_satis_columns(fb_conn)
            fb_key_fields = [c for c in ("ACIKLAMA", "SATIS_NO", "ALINANLAR") if c in fb_cols]
            if not fb_key_fields:
                fb_key_fields = ["ALINANLAR"]
            fb_select = ", ".join(f"S.{c}" for c in fb_key_fields)
            fb_group = fb_select
            alinanlar_filter = (
                "  AND S.ALINANLAR <> 'AKTARILAN HESAP' "
                if "ALINANLAR" in fb_cols else ""
            )
            fb_sql = (
                f"SELECT FIRST 50000 {fb_select}, "
                "MAX(COALESCE(M.ADI_SOYADI,'')), "
                "SUM(S.ADET), SUM(S.TOPLAM) "
                "FROM SATISLAR S LEFT JOIN MUSTERILER M ON M.ID = S.MUSTERI_ID "
                "WHERE S.TUR = 'SATIS' "
                f"{alinanlar_filter}"
                "  AND S.TARIH >= ? AND S.TARIH < ? "
                f"GROUP BY {fb_group}"
            )
            try:
                cur2 = fb_conn.cursor()
                cur2.execute(fb_sql, (s1, s2))
                fb_raw_rows = cur2.fetchall()
                cur2.close()
                for r in fb_raw_rows:
                    raw_values = {col: r[i] for i, col in enumerate(fb_key_fields)}
                    sipno = self._extract_fb_sipno(raw_values)
                    if sipno:
                        offset = len(fb_key_fields)
                        musteri = str(r[offset] or "")
                        m2 = float(r[offset + 1] or 0)
                        tutar = float(r[offset + 2] or 0)
                        old_musteri, old_m2, old_tutar = fb_dict.get(sipno, ("", 0.0, 0.0))
                        fb_dict[sipno] = (
                            old_musteri or musteri,
                            old_m2 + m2,
                            old_tutar + tutar,
                        )
            except Exception as e:
                fb_hata = str(e)
                logger.error("Karsilastirma FB hatasi: %s", e)
        else:
            fb_hata = "Firebird baglantisi yok"

        # Eslestirme
        all_keys = sorted(set(sql_dict) | set(fb_dict))
        prep = []
        n_esles = n_sql = n_fb = n_fark = 0
        total_fark_m2 = total_fark_tutar = 0.0

        for sipno in all_keys:
            in_sql = sipno in sql_dict
            in_fb  = sipno in fb_dict
            sql_musteri, sql_m2, sql_tutar = sql_dict.get(sipno, ("", 0.0, 0.0))
            fb_musteri,  fb_m2,  fb_tutar  = fb_dict.get(sipno,  ("", 0.0, 0.0))
            musteri = sql_musteri or fb_musteri
            fark_m2    = sql_m2    - fb_m2
            fark_tutar = sql_tutar - fb_tutar

            if in_sql and in_fb:
                if abs(fark_m2) <= self.ROUNDING_TOL_M2 and abs(fark_tutar) <= self.ROUNDING_TOL_TUTAR:
                    tag = "esles"; n_esles += 1
                else:
                    tag = "fark_var"; n_fark += 1
            elif in_sql:
                tag = "sadece_sql"; n_sql += 1
            else:
                tag = "sadece_fb"; n_fb += 1

            if tag == "fark_var":
                total_fark_m2    += abs(fark_m2)
                total_fark_tutar += abs(fark_tutar)

            if tag == "esles":
                fark_m2_str = "0.00"
                fark_tutar_str = "0.00"
            else:
                fark_m2_str    = f"{fark_m2:+.2f}"     if (in_sql and in_fb) else "-"
                fark_tutar_str = f"{fark_tutar:+.2f}" if (in_sql and in_fb) else "-"

            prep.append((
                tag, sipno, musteri,
                f"{sql_m2:.2f}" if in_sql else "-",
                self._fmt_money(sql_tutar) if in_sql else "-",
                f"{fb_m2:.2f}" if in_fb else "-",
                self._fmt_money(fb_tutar) if in_fb else "-",
                fark_m2_str, fark_tutar_str,
                "OK Eslesti"    if tag == "esles"      else
                "!= Fark Var"   if tag == "fark_var"   else
                ">> Sadece SQL" if tag == "sadece_sql" else
                "<< Sadece FB"
            ))

        _ne=n_esles; _ns=n_sql; _nf=n_fb; _nfark=n_fark
        _tfm2=total_fark_m2; _tft=total_fark_tutar

        def _u():
            try:
                if not self.winfo_exists():
                    return
            except Exception:
                return
            self._kar_all_rows = prep
            self._kar_apply_filter("TÜMÜ")
            if hasattr(self, "_kar_lbl_esles"):
                try:
                    self._kar_lbl_esles.config(text=f"Eslesen: {_ne}")
                    self._kar_lbl_sadece_sql.config(text=f"Sadece SQL: {_ns}")
                    self._kar_lbl_sadece_fb.config(text=f"Sadece FB: {_nf}")
                    self._kar_lbl_fark_m2.config(text=f"Fark: {_nfark} kayit | dM2: {_tfm2:.2f}")
                    self._kar_lbl_fark_tutar.config(text=f"dTutar: {self._fmt_money(_tft)}")
                except Exception:
                    pass
            hatalar = []
            if sql_hata:
                hatalar.append(f"SQL Server hatasi:\n{sql_hata}")
            if fb_hata:
                hatalar.append(f"Firebird hatasi:\n{fb_hata}")
            if hatalar:
                import tkinter.messagebox as mb
                mb.showerror("Sorgu Hatasi", "\n\n".join(hatalar), parent=self)
        self.after(0, _u)
    # ────────────────────────────────────────────────────────────────────────
    def _panel(self, parent, row, col, hdr_bg, accent, icon, title, subtitle):
        """4×2 grid paneli; (frame, tablo_frame) döndürür."""
        pad_l = 0 if col == 0 else 2
        pad_r = 0 if col == 3 else 2
        pad_t = 0 if row == 0 else 2
        pad_b = 0
        frame = tk.Frame(parent, bg=self.C_PANEL, bd=0)
        frame.grid(row=row, column=col, sticky="nsew",
                   padx=(pad_l, pad_r), pady=(pad_t, pad_b))

        hdr = tk.Frame(frame, bg=hdr_bg, height=38)
        hdr.pack(fill="x")
        hdr.pack_propagate(False)
        tk.Label(hdr, text=icon, font=("Segoe UI", 12),
                 fg="white", bg=hdr_bg).pack(side="left", padx=(8, 2))
        inner = tk.Frame(hdr, bg=hdr_bg)
        inner.pack(side="left", fill="y", pady=2)
        tk.Label(inner, text=title, font=("Segoe UI", 9, "bold"),
                 fg="white", bg=hdr_bg).pack(anchor="w")
        tk.Label(inner, text=subtitle, font=("Segoe UI", 6),
                 fg="#BBDDEE", bg=hdr_bg).pack(anchor="w")

        tbl = tk.Frame(frame, bg=self.C_CARD)
        tbl.pack(fill="both", expand=True)
        return frame, tbl

    # ────────────────────────────────────────────────────────────────────────
    def _tree(self, parent, accent, columns, headers):
        C = self
        wrap = tk.Frame(parent, bg=C.C_CARD)
        wrap.pack(fill="both", expand=True)

        vsb = tk.Scrollbar(wrap, orient="vertical",
                           bg=C.C_BORDER, troughcolor=C.C_CARD,
                           activebackground=accent, relief="flat", bd=0)
        hsb = tk.Scrollbar(wrap, orient="horizontal",
                           bg=C.C_BORDER, troughcolor=C.C_CARD,
                           activebackground=accent, relief="flat", bd=0)
        tree = ttk.Treeview(wrap, columns=columns, show="headings",
                            style="Dark.Treeview",
                            yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        vsb.configure(command=tree.yview)
        hsb.configure(command=tree.xview)
        vsb.pack(side="right", fill="y")
        hsb.pack(side="bottom", fill="x")
        tree.pack(fill="both", expand=True)

        for col, title, w in headers:
            tree.heading(col, text=title)
            tree.column(col, width=w, anchor="center", minwidth=w)

        tree.tag_configure("row_a",    background=C.C_ROW_A, foreground=C.C_TEXT)
        tree.tag_configure("row_b",    background=C.C_ROW_B, foreground=C.C_TEXT)
        tree.tag_configure("acil_row", background="#3D1616",  foreground="#FCA5A5")
        tree.tag_configure("kargo_row",background="#0E2030",  foreground="#93C5FD")
        return tree

    # ────────────────────────────────────────────────────────────────────────
    def _footer(self, parent, accent, labels: list):
        C = self
        foot = tk.Frame(parent, bg=C.C_FOOT, height=22)
        foot.pack(fill="x", side="bottom")
        foot.pack_propagate(False)
        for attr, default_text in labels:
            lbl = tk.Label(foot, text=default_text,
                           font=("Segoe UI", 8, "bold"),
                           bg=C.C_FOOT, fg=accent, anchor="w")
            lbl.pack(side="left", padx=(8, 12))
            setattr(self, attr, lbl)

    # ────────────────────────────────────────────────────────────────────────
    def _ana_menu(self):
        try:
            w = self.master
            while w:
                if hasattr(w, "form_manager"):
                    w.form_manager.close_form("gunluk")
                    return
                w = getattr(w, "master", None)
        except Exception:
            pass
        self.destroy()

    def _set_default_dates(self):
        today = date.today()
        self.var_baslangic.set(today.strftime("%d.%m.%Y"))
        self.var_bitis.set(today.strftime("%d.%m.%Y"))

    def _report_title(self):
        return f"MODEKS Günlük Rapor - {self.var_baslangic.get()} / {self.var_bitis.get()}"

    def _report_summary(self):
        return {
            "Başlangıç": self.var_baslangic.get(),
            "Bitiş": self.var_bitis.get(),
        }

    def _report_sections(self):
        pairs = [
            ("ONAYLANANLAR", self.onay_tree),
            ("CNC KESİM", self.cnc_tree),
            ("ETİKET / PALET", self.etiket_tree),
            ("TUTKAL", self.tutkal_tree),
            ("MEMBRAN", self.membran_tree),
            ("PAKETLEME", self.paket_tree),
            ("SEVK / TESLİM", self.sevk_tree),
            ("EK ÜCRETLER", self.extras_tree),
            ("SATIŞLAR (Firebird)", self.firebird_tree),
        ]
        sections = []
        for title, tree in pairs:
            if tree is not None:
                sections.append(treeview_to_section(tree, title))
        return sections

    def _export_report_excel(self):
        export_report_excel(self, self._report_title(), self._report_sections(), summary=self._report_summary())

    def _export_report_pdf(self):
        export_report_pdf(self, self._report_title(), self._report_sections(), summary=self._report_summary())

    def _print_report(self):
        print_report_pdf(self, self._report_title(), self._report_sections(), summary=self._report_summary())

    def _onay_date_expr(self) -> str:
        return """COALESCE(
            ONAY_DT,
            ONAYTARIHI_Tarih,
            TRY_CONVERT(DATETIME, NULLIF(LEFT(LTRIM(RTRIM(ISNULL(ONAYTARIHI,''))),10),''), 104),
            SIPARISTARIHI_Tarih,
            TRY_CONVERT(DATETIME, NULLIF(LEFT(LTRIM(RTRIM(ISNULL(SIPARISTARIHI,''))),10),''), 104)
        )"""

    def _firebird_satis_columns(self, fb_conn) -> set:
        try:
            cur = fb_conn.cursor()
            cur.execute(
                """
                SELECT TRIM(RDB$FIELD_NAME)
                FROM RDB$RELATION_FIELDS
                WHERE TRIM(RDB$RELATION_NAME) = 'SATISLAR'
                """
            )
            cols = {str(row[0] or "").strip().upper() for row in cur.fetchall() or []}
            cur.close()
            return cols
        except Exception as e:
            logger.debug("Firebird SATISLAR kolonları okunamadı: %s", e)
            return set()

    def _firebird_satis_key_col(self, fb_conn) -> str:
        cols = self._firebird_satis_columns(fb_conn)
        if "SATIS_NO" in cols:
            return "SATIS_NO"
        return "ALINANLAR"

    def _extract_fb_sipno(self, values: dict) -> str:
        def _digits(raw) -> str:
            s = str(raw or "").strip()
            if not s:
                return ""
            try:
                return str(int(float(s)))
            except (ValueError, TypeError):
                return s if s.isdigit() else ""

        aciklama = str(values.get("ACIKLAMA") or "")
        match = re.search(r"\b\d{4,}\b", aciklama)
        if match:
            return match.group(0)

        sipno = _digits(values.get("SATIS_NO"))
        if sipno:
            return sipno

        return _digits(values.get("ALINANLAR"))

    # ────────────────────────────────────────────────────────────────────────
    def _listele(self):
        d1 = self._parse_tr_date(self.var_baslangic.get())
        d2 = self._parse_tr_date(self.var_bitis.get())
        if not d1 or not d2:
            messagebox.showwarning("Uyarı", "Tarih formatı gg.aa.yyyy olmalı.", parent=self)
            return
        if (d2 - d1).days < 0:
            messagebox.showwarning("Uyarı", "Başlangıç tarihi bitiş tarihinden büyük olamaz.", parent=self)
            return
        if (d2 - d1).days > 366:
            messagebox.showwarning("Uyarı", "Maksimum 366 gün seçebilirsiniz.", parent=self)
            return
        d2_open = d2 + timedelta(days=1)
        from threading import Thread
        Thread(target=self._listele_onay,     args=(d1, d2_open), daemon=True).start()
        Thread(target=self._listele_kesim,    args=(d1, d2_open), daemon=True).start()
        Thread(target=self._listele_etiket,   args=(d1, d2_open), daemon=True).start()
        Thread(target=self._listele_tutkal,   args=(d1, d2_open), daemon=True).start()
        Thread(target=self._listele_membran,  args=(d1, d2_open), daemon=True).start()
        Thread(target=self._listele_paket,    args=(d1, d2_open), daemon=True).start()
        Thread(target=self._listele_sevk,     args=(d1, d2_open), daemon=True).start()
        Thread(target=self._listele_extras,   args=(d1, d2_open), daemon=True).start()
        Thread(target=self._listele_firebird, args=(d1, d2_open), daemon=True).start()

    # ── Yardımcı: genel aşama sorgusu ──────────────────────────────────────
    def _stage_query(self, date_col_expr: str, extra_cols: str, extra_where: str,
                     order_expr: str, d1, d2_open):
        sql = f"""
            SELECT TOP 2000
                SIPARISNO, MUSTERI, RENK, ISNULL(TOPLAMM2, ISNULL(M2, 0)) AS M2
                {extra_cols}
            FROM SIPARISLER
            WHERE {date_col_expr} >= ?
              AND {date_col_expr} < ?
              AND (IPTAL IS NULL OR IPTAL = '')
              {extra_where}
            ORDER BY {order_expr} DESC
        """
        conn = self.db.get_sql_conn()
        cur  = conn.cursor()
        cur.execute(sql, (d1, d2_open))
        rows = cur.fetchall()
        cur.close()
        return rows

    def _fill_tree(self, tree, rows_prepared):
        if tree is None:
            return
        # Form kapanmış olabilir — widget hâlâ geçerli mi kontrol et
        try:
            if not self.winfo_exists():
                return
            tree.winfo_exists()  # widget kontrol
        except Exception:
            return
        try:
            for item in tree.get_children():
                tree.delete(item)
            for p in rows_prepared:
                tree.insert("", "end", tags=(p[0],), values=p[1:])
        except Exception:
            pass  # Form kapandıysa sessizce geç

    # ── Onaylananlar ────────────────────────────────────────────────────────
    def _listele_onay(self, d1, d2_open):
        # Tüm tarih kolonları NULL → son çare SIPARISTARIHI metin alanını çevir
        # ONAY='TAMAM' koşulu onaylanmamışları zaten filtreler; fallback güvenli.
        onay_expr = self._onay_date_expr()
        sql = f"""
            SELECT TOP 2000
                SIPARISNO, MUSTERI, RENK,
                ISNULL(TOPLAMM2, ISNULL(M2, 0)) AS M2,
                ISNULL(DDSDAHILTOPLAM, ISNULL(TOPFIYAT, 0)) AS TUTAR,
                {onay_expr} AS TARIH
            FROM SIPARISLER
            WHERE (ONAY IS NOT NULL AND LTRIM(RTRIM(ONAY)) <> '')
              AND {onay_expr} >= ?
              AND {onay_expr} < ?
              AND (IPTAL IS NULL OR IPTAL = '')
            ORDER BY {onay_expr} DESC
        """
        try:
            conn = self.db.get_sql_conn()
            cur = conn.cursor()
            cur.execute(sql, (d1, d2_open))
            rows = cur.fetchall()
            cur.close()
        except Exception as e:
            logger.error("Onay sorgu hatası: %s", e)
            err_msg = str(e)
            def _show_err():
                if self.lbl_onay_adet:
                    self.lbl_onay_adet.config(text="HATA!")
                if self.lbl_onay_m2:
                    self.lbl_onay_m2.config(text=err_msg[:60])
            self.after(0, _show_err)
            return
        prep = []; tm2 = ttl = 0.0
        for i, r in enumerate(rows):
            m2 = float(r[3] or 0)
            try:
                tutar = float(r[4] or 0)
            except (ValueError, TypeError, IndexError):
                tutar = 0.0
            tm2 += m2; ttl += tutar
            tag = "row_a" if i % 2 == 0 else "row_b"
            prep.append((tag, self._nz(r[0]), self._nz(r[1]), self._nz(r[2]),
                         f"{m2:.2f}", self._fmt_money(tutar), fmt_date(r[5])))
        n = len(prep); _tm2 = tm2; _ttl = ttl
        def _u():
            self._fill_tree(self.onay_tree, prep)
            if self.lbl_onay_adet:  self.lbl_onay_adet.config(text=f"Adet: {n}")
            if self.lbl_onay_m2:    self.lbl_onay_m2.config(text=f"M²: {_tm2:.2f}")
            if self.lbl_onay_tutar: self.lbl_onay_tutar.config(text=f"Tutar: {self._fmt_money(_ttl)}")
        self.after(0, _u)

    # ── CNC Kesim ───────────────────────────────────────────────────────────
    def _listele_kesim(self, d1, d2_open):
        expr = """COALESCE(KESIM_Tarih,
            TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(ISNULL(KESIM,''))), ''), 104))"""
        try:
            rows = self._stage_query(expr,
                f", ISNULL(MODEL,'') AS MODEL, {expr} AS TARIH",
                "", expr, d1, d2_open)
        except Exception as e:
            logger.error("CNC sorgu hatası: %s", e); return
        prep = []; tm2 = 0.0
        for i, r in enumerate(rows):
            m2 = float(r[3] or 0); tm2 += m2
            tag = "row_a" if i % 2 == 0 else "row_b"
            prep.append((tag, self._nz(r[0]), self._nz(r[1]), self._nz(r[2]),
                         self._nz(r[4]), f"{m2:.2f}", fmt_date(r[5])))
        n = len(prep); _tm2 = tm2
        def _u():
            self._fill_tree(self.cnc_tree, prep)
            if self.lbl_cnc_adet: self.lbl_cnc_adet.config(text=f"Adet: {n}")
            if self.lbl_cnc_m2:   self.lbl_cnc_m2.config(text=f"M²: {_tm2:.2f}")
        self.after(0, _u)

    # ── Etiket/Palet ────────────────────────────────────────────────────────
    def _listele_etiket(self, d1, d2_open):
        expr = """COALESCE(ETIKETTARIH_Tarih,
            TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(ISNULL(ETIKETTARIH,''))), ''), 104))"""
        try:
            rows = self._stage_query(expr,
                f", ISNULL(PALET,'') AS PALET, {expr} AS TARIH",
                "", expr, d1, d2_open)
        except Exception as e:
            logger.error("Etiket sorgu hatası: %s", e); return
        prep = []; tm2 = 0.0
        for i, r in enumerate(rows):
            m2 = float(r[3] or 0); tm2 += m2
            tag = "row_a" if i % 2 == 0 else "row_b"
            prep.append((tag, self._nz(r[0]), self._nz(r[1]), self._nz(r[2]),
                         f"{m2:.2f}", self._nz(r[4]), fmt_date(r[5])))
        n = len(prep); _tm2 = tm2
        def _u():
            self._fill_tree(self.etiket_tree, prep)
            if self.lbl_etiket_adet: self.lbl_etiket_adet.config(text=f"Adet: {n}")
            if self.lbl_etiket_m2:   self.lbl_etiket_m2.config(text=f"M²: {_tm2:.2f}")
        self.after(0, _u)

    # ── Tutkal ──────────────────────────────────────────────────────────────
    def _listele_tutkal(self, d1, d2_open):
        expr = """COALESCE(TUTKAL_Tarih, TUTKAL1_Tarih,
            TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(ISNULL(TUTKAL,''))), ''), 104))"""
        try:
            rows = self._stage_query(expr,
                f", {expr} AS TARIH",
                "", expr, d1, d2_open)
        except Exception as e:
            logger.error("Tutkal sorgu hatası: %s", e); return
        prep = []; tm2 = 0.0
        for i, r in enumerate(rows):
            m2 = float(r[3] or 0); tm2 += m2
            tag = "row_a" if i % 2 == 0 else "row_b"
            prep.append((tag, self._nz(r[0]), self._nz(r[1]), self._nz(r[2]),
                         f"{m2:.2f}", fmt_date(r[4])))
        n = len(prep); _tm2 = tm2
        def _u():
            self._fill_tree(self.tutkal_tree, prep)
            if self.lbl_tutkal_adet: self.lbl_tutkal_adet.config(text=f"Adet: {n}")
            if self.lbl_tutkal_m2:   self.lbl_tutkal_m2.config(text=f"M²: {_tm2:.2f}")
        self.after(0, _u)

    # ── Membran ─────────────────────────────────────────────────────────────
    def _listele_membran(self, d1, d2_open):
        expr = """COALESCE(MEMBRAN_Tarih,
            TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(ISNULL(MEMBRAN,''))), ''), 104))"""
        try:
            rows = self._stage_query(expr,
                f", {expr} AS TARIH",
                "", expr, d1, d2_open)
        except Exception as e:
            logger.error("Membran sorgu hatası: %s", e); return
        prep = []; tm2 = 0.0
        for i, r in enumerate(rows):
            m2 = float(r[3] or 0); tm2 += m2
            tag = "row_a" if i % 2 == 0 else "row_b"
            prep.append((tag, self._nz(r[0]), self._nz(r[1]), self._nz(r[2]),
                         f"{m2:.2f}", fmt_date(r[4])))
        n = len(prep); _tm2 = tm2
        def _u():
            self._fill_tree(self.membran_tree, prep)
            if self.lbl_membran_adet: self.lbl_membran_adet.config(text=f"Adet: {n}")
            if self.lbl_membran_m2:   self.lbl_membran_m2.config(text=f"M²: {_tm2:.2f}")
        self.after(0, _u)

    # ── Paketleme ───────────────────────────────────────────────────────────
    def _listele_paket(self, d1, d2_open):
        expr = """COALESCE(PAKETLEME_Tarih,
            TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(ISNULL(PAKETLEME,''))), ''), 104))"""
        sql = f"""
            SELECT TOP 2000
                SIPARISNO, MUSTERI, RENK,
                ISNULL(TOPLAMM2, ISNULL(M2, 0)) AS M2,
                ISNULL(PKADET, 0) AS PKADET,
                ISNULL(KARGO, ISNULL(TESLIMSEKLI, '')) AS KARGO,
                {expr} AS TARIH
            FROM SIPARISLER
            WHERE {expr} >= ?
              AND {expr} < ?
              AND (IPTAL IS NULL OR IPTAL = '')
            ORDER BY {expr} DESC
        """
        try:
            conn = self.db.get_sql_conn()
            cur = conn.cursor()
            cur.execute(sql, (d1, d2_open))
            rows = cur.fetchall()
            cur.close()
        except Exception as e:
            logger.error("Paket sorgu hatası: %s", e); return

        prep = []
        kargo_m2 = kargo_paket = fab_m2 = fab_paket = 0.0
        for i, r in enumerate(rows):
            m2    = float(r[3] or 0)
            pkadet = int(float(r[4] or 0))
            kargo_raw = str(r[5] or "").upper()
            is_kargo = "KARGO" in kargo_raw
            if is_kargo:
                kargo_m2    += m2
                kargo_paket += pkadet
                tag = "kargo_row"
            else:
                fab_m2    += m2
                fab_paket += pkadet
                tag = "row_a" if i % 2 == 0 else "row_b"
            kargo_str = "KARGO" if is_kargo else "FAB.TESLİM"
            prep.append((tag, self._nz(r[0]), self._nz(r[1]), self._nz(r[2]),
                         f"{m2:.2f}", str(pkadet) if pkadet else "–",
                         kargo_str, fmt_date(r[6])))

        _km2=kargo_m2; _kp=int(kargo_paket)
        _fm2=fab_m2;   _fp=int(fab_paket)
        def _u():
            self._fill_tree(self.paket_tree, prep)
            if self.lbl_paket_kargo_m2:    self.lbl_paket_kargo_m2.config(text=f"KARGO: {_km2:.2f} m²")
            if self.lbl_paket_kargo_paket: self.lbl_paket_kargo_paket.config(text=f"{_kp} paket")
            if self.lbl_paket_fab_m2:      self.lbl_paket_fab_m2.config(text=f"FAB: {_fm2:.2f} m²")
            if self.lbl_paket_fab_paket:   self.lbl_paket_fab_paket.config(text=f"{_fp} paket")
        self.after(0, _u)

    # ── Sevk / Teslim ───────────────────────────────────────────────────────
    def _listele_sevk(self, d1, d2_open):
        expr = """COALESCE(SEVKTARIHI_Tarih,
            TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(ISNULL(SEVKTARIHI,''))), ''), 104))"""
        try:
            rows = self._stage_query(expr,
                f", ISNULL(KARGO, ISNULL(TESLIMSEKLI,'')) AS KARGO, {expr} AS TARIH",
                "", expr, d1, d2_open)
        except Exception as e:
            logger.error("Sevk sorgu hatası: %s", e); return
        prep = []; tm2 = 0.0
        for i, r in enumerate(rows):
            m2 = float(r[3] or 0); tm2 += m2
            kargo_raw = str(r[4] or "").upper()
            kargo_str = "KARGO" if "KARGO" in kargo_raw else ("FAB.TESLİM" if kargo_raw else "–")
            tag = "kargo_row" if "KARGO" in kargo_raw else ("row_a" if i % 2 == 0 else "row_b")
            prep.append((tag, self._nz(r[0]), self._nz(r[1]), self._nz(r[2]),
                         f"{m2:.2f}", kargo_str, fmt_date(r[5])))
        n = len(prep); _tm2 = tm2
        def _u():
            self._fill_tree(self.sevk_tree, prep)
            if self.lbl_sevk_adet: self.lbl_sevk_adet.config(text=f"Adet: {n}")
            if self.lbl_sevk_m2:   self.lbl_sevk_m2.config(text=f"M²: {_tm2:.2f}")
        self.after(0, _u)

    # ── Ek Ücretler ─────────────────────────────────────────────────────────
    def _listele_extras(self, d1, d2_open):
        onay_expr = """COALESCE(ONAY_DT,
            TRY_CONVERT(DATETIME, NULLIF(LEFT(LTRIM(RTRIM(ISNULL(ONAYTARIHI,''))),10),''), 104))"""
        sql = f"""
            SELECT TOP 2000 SIPARISNO, MUSTERI,
                   ISNULL(TOPLAMM2, ISNULL(M2, 0)),
                   ISNULL(ACILFIYATI, 0), ISNULL(KARGOFIYATI, 0),
                   ISNULL(M2KAPAKFARKI, 0),
                   ISNULL(DDSDAHILTOPLAM, ISNULL(TOPFIYAT, 0))
            FROM SIPARISLER
            WHERE (ONAY_DT IS NOT NULL OR NULLIF(LTRIM(RTRIM(ISNULL(ONAYTARIHI,''))), '') IS NOT NULL)
              AND (IPTAL IS NULL OR IPTAL = '')
              AND (ISNULL(ACILFIYATI,0) > 0 OR ISNULL(KARGOFIYATI,0) > 0
                   OR ISNULL(M2KAPAKFARKI,0) > 0)
              AND {onay_expr} >= ?
              AND {onay_expr} < ?
            ORDER BY {onay_expr} DESC
        """
        try:
            conn = self.db.get_sql_conn()
            cur = conn.cursor()
            cur.execute(sql, (d1, d2_open))
            raw = cur.fetchall()
            cur.close()
        except Exception as e:
            logger.error("Ek ücretler hatası: %s", e); return

        prep = []; tm2 = ta = tk = tkap = tg = 0.0
        for r in raw:
            m2 = float(r[2] or 0); acil = float(r[3] or 0)
            kargo = float(r[4] or 0); kap = float(r[5] or 0)
            genel = float(r[6] or 0)
            tm2 += m2; ta += acil; tk += kargo; tkap += kap; tg += genel
            tag = "acil_row" if acil > 0 else ("kargo_row" if kargo > 0 else "row_a")
            prep.append((tag, self._nz(r[0]), self._nz(r[1]), f"{m2:.2f}",
                         self._fmt_money(acil) if acil > 0 else "–",
                         self._fmt_money(kargo) if kargo > 0 else "–",
                         self._fmt_money(kap) if kap > 0 else "–",
                         self._fmt_money(genel)))
        _ta=ta; _tk=tk; _tkap=tkap; _tg=tg; _tm2=tm2
        def _u():
            self._fill_tree(self.extras_tree, prep)
            if self.lbl_ext_m2:    self.lbl_ext_m2.config(text=f"M²: {_tm2:.2f}")
            if self.lbl_ext_acil:  self.lbl_ext_acil.config(text=f"Acil: {self._fmt_money(_ta)}")
            if self.lbl_ext_kargo: self.lbl_ext_kargo.config(text=f"Kargo: {self._fmt_money(_tk)}")
            if self.lbl_ext_kapak: self.lbl_ext_kapak.config(text=f"Kpk: {self._fmt_money(_tkap)}")
            if self.lbl_ext_genel: self.lbl_ext_genel.config(text=f"Genel: {self._fmt_money(_tg)}")
        self.after(0, _u)

    # ── Firebird ────────────────────────────────────────────────────────────
    def _listele_firebird(self, d1, d2_open):
        conn = self.db.firebird_conn
        if not conn:
            def _nofb():
                if self.lbl_fb_m2:    self.lbl_fb_m2.config(text="Bağlantı Yok")
                if self.lbl_fb_tutar: self.lbl_fb_tutar.config(text="–")
            self.after(0, _nofb)
            return
        s1 = f"{d1.year:04d}-{d1.month:02d}-{d1.day:02d} 00:00:00"
        s2 = f"{d2_open.year:04d}-{d2_open.month:02d}-{d2_open.day:02d} 00:00:00"
        fb_key_col = self._firebird_satis_key_col(conn)
        sql = f"""SELECT FIRST 2000 S.{fb_key_col},
                        MAX(COALESCE(M.ADI_SOYADI,'')) AS MUSTERI,
                        SUM(S.ADET) AS ADET, SUM(S.TOPLAM) AS TOPLAM,
                        MAX(S.TARIH) AS TARIH
                 FROM SATISLAR S LEFT JOIN MUSTERILER M ON M.ID = S.MUSTERI_ID
                 WHERE S.TUR = 'SATIS'
                   AND S.{fb_key_col} IS NOT NULL
                   AND S.TARIH >= ? AND S.TARIH < ?
                 GROUP BY S.{fb_key_col}
                 ORDER BY MAX(S.TARIH), S.{fb_key_col}"""
        try:
            cur = conn.cursor()
            cur.execute(sql, (s1, s2))
            raw = cur.fetchall()
            cur.close()
        except Exception as e:
            logger.error("Firebird hatası: %s", e); return

        prep = []; tm2 = ttl = 0.0
        for i, r in enumerate(raw):
            m2 = float(r[2] or 0); tutar = float(r[3] or 0)
            tm2 += m2; ttl += tutar
            tag = "row_a" if i % 2 == 0 else "row_b"
            prep.append((tag, self._nz(r[0]), self._nz(r[1]),
                         f"{m2:.2f}", self._fmt_money(tutar), fmt_date(r[4])))
        _tm2=tm2; _ttl=ttl
        def _u():
            self._fill_tree(self.firebird_tree, prep)
            if self.lbl_fb_m2:    self.lbl_fb_m2.config(text=f"M²: {_tm2:.2f}")
            if self.lbl_fb_tutar: self.lbl_fb_tutar.config(text=f"Tutar: {self._fmt_money(_ttl)}")
        self.after(0, _u)

    # ── Yardımcılar ─────────────────────────────────────────────────────────
    def _parse_tr_date(self, s: str) -> Optional[date]:
        s = (s or "").strip()
        if not s:
            return None
        try:
            part = s.split(" ")[0]
            d, m, y = part.split(".")
            return date(int(y), int(m), int(d))
        except Exception:
            return None

    def _fmt_money(self, val: float) -> str:
        try:
            s = f"{val:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
            return s
        except Exception:
            return f"{val:.2f}"

    def _nz(self, val) -> str:
        return "" if val is None else str(val)
