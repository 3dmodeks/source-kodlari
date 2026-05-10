from __future__ import annotations

# ui/fiyat_renk_excel_import.py
# MDS — Kapak Fiyatı & Renk Excel Şablon + Toplu Yükleme
#
# Kullanım (model_renk_form.py içinden):
#   from ui.fiyat_renk_excel_import import excel_sablon_indir, FiyatRenkExcelImportDialog
#
# Şablon yapısı:
#   Sheet "Kapak Fiyatları" — MODELLER tablosu (Alan1…Alan13)
#   Sheet "Renkler"         — RENKLER tablosu  (RENKADI)

import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import logging
import os

logger = logging.getLogger(__name__)

# ── Kolon tanımları (model_renk_form.py ile senkron) ──────────────────────────
FIYAT_KOLONLARI = [
    ("Alan3",  "Normal Fiyat"),
    ("Alan4",  "RSM Fiyat"),
    ("Alan5",  "Soft Fiyat"),
    ("Alan6",  "UltraSoft Fiyat"),
    ("Alan7",  "HG Fiyat"),
    ("Alan8",  "CAM %"),
    ("Alan9",  "CAM2 %"),
    ("Alan10", "CAM4 %"),
    ("Alan11", "CAM6 %"),
    ("Alan12", "CAM8 %"),
    ("Alan13", "CAM10 %"),
]

# ─────────────────────────────────────────────────────────────────────────────
#  ŞABLON OLUŞTURMA
# ─────────────────────────────────────────────────────────────────────────────

def excel_sablon_indir(parent_widget=None, db_manager=None):
    """
    Excel şablonu oluşturur ve kaydet diyaloğu açar.
    db_manager verilirse mevcut veriyi şablona doldurur.
    """
    try:
        import openpyxl
        from openpyxl.styles import (Font, PatternFill, Alignment,
                                      Border, Side, Protection)
        from openpyxl.utils import get_column_letter
        from openpyxl.worksheet.datavalidation import DataValidation
    except ImportError:
        messagebox.showerror("Hata",
            "openpyxl kütüphanesi bulunamadı.\n"
            "Kurmak için: pip install openpyxl",
            parent=parent_widget)
        return

    path = filedialog.asksaveasfilename(
        parent=parent_widget,
        title="Şablonu Kaydet",
        defaultextension=".xlsx",
        initialfile="MDS_FiyatRenk_Sablon.xlsx",
        filetypes=[("Excel Çalışma Kitabı", "*.xlsx"), ("Tümü", "*.*")],
    )
    if not path:
        return

    # Stil sabitleri
    HDR_FILL  = PatternFill("solid", fgColor="1F3864")
    HDR_FONT  = Font(color="FFFFFF", bold=True, size=10, name="Segoe UI")
    SUB_FILL  = PatternFill("solid", fgColor="2E75B6")
    SUB_FONT  = Font(color="FFFFFF", bold=True, size=9, name="Segoe UI")
    NOTE_FILL = PatternFill("solid", fgColor="FFF2CC")
    NOTE_FONT = Font(color="7F4C00", size=9, italic=True, name="Segoe UI")
    DATA_FONT = Font(size=9, name="Segoe UI")
    EVEN_FILL = PatternFill("solid", fgColor="EBF3FF")
    ODD_FILL  = PatternFill("solid", fgColor="FFFFFF")
    THIN      = Side(style="thin", color="AAAAAA")
    BORDER    = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
    CENTER    = Alignment(horizontal="center", vertical="center", wrap_text=True)
    LEFT      = Alignment(horizontal="left",   vertical="center")
    RIGHT     = Alignment(horizontal="right",  vertical="center")

    wb = openpyxl.Workbook()

    # ── Sheet 1: Kapak Fiyatları ──────────────────────────────────────────────
    ws_fiyat = wb.active
    ws_fiyat.title = "Kapak Fiyatları"

    # Bilgi satırı (1. satır)
    ws_fiyat.merge_cells("A1:L1")
    c = ws_fiyat["A1"]
    c.value = (
        "⚠  KULLANIM KILAVUZU:  "
        "Model Adı sütunu zorunludur. Fiyat sütunları boş bırakılabilir (silinmez, güncellenmez). "
        "Mevcut kayıtlar GÜNCELLENIR, yeni kayıtlar EKLENİR.  "
        "Alan8-Alan13 yüzde (%) değer girin — örn: CAM için 5 yazın (%5 anlamına gelir)."
    )
    c.fill      = NOTE_FILL
    c.font      = NOTE_FONT
    c.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
    ws_fiyat.row_dimensions[1].height = 36

    # Grup başlığı (2. satır)
    ws_fiyat.merge_cells("A2:A2")
    ws_fiyat.merge_cells("B2:F2")
    ws_fiyat.merge_cells("G2:L2")
    for rng, txt, clr in [
        ("A2", "MODEL",          "1F3864"),
        ("B2", "KAPAK FİYATLARI",       "1D6336"),
        ("G2", "CAM EK ORANI (%)",        "833C00"),
    ]:
        c = ws_fiyat[rng]
        c.value = txt
        c.fill  = PatternFill("solid", fgColor=clr)
        c.font  = Font(color="FFFFFF", bold=True, size=10, name="Segoe UI")
        c.alignment = CENTER
    ws_fiyat.row_dimensions[2].height = 22

    # Kolon başlıkları (3. satır)
    all_headers = ["Model Adı"] + [h for _, h in FIYAT_KOLONLARI]
    for ci, hdr in enumerate(all_headers, start=1):
        c = ws_fiyat.cell(row=3, column=ci, value=hdr)
        c.fill      = HDR_FILL if ci == 1 else (
                      PatternFill("solid", fgColor="1D6336") if ci <= 6
                      else PatternFill("solid", fgColor="833C00"))
        c.font      = HDR_FONT
        c.alignment = CENTER
        c.border    = BORDER
    ws_fiyat.row_dimensions[3].height = 24

    # Kolon genişlikleri
    col_widths = [24, 16, 16, 16, 18, 16, 10, 10, 10, 10, 10, 10]
    for i, w in enumerate(col_widths, start=1):
        ws_fiyat.column_dimensions[get_column_letter(i)].width = w

    # Mevcut veri varsa doldur
    existing_rows = []
    if db_manager:
        try:
            conn = db_manager.get_sql_conn()
            cur  = conn.cursor()
            cur.execute(
                "SELECT Alan1,Alan3,Alan4,Alan5,Alan6,Alan7,"
                "Alan8,Alan9,Alan10,Alan11,Alan12,Alan13 FROM MODELLER ORDER BY Alan1"
            )
            existing_rows = cur.fetchall()
            cur.close()
        except Exception as e:
            logger.warning("Şablon veri yükleme hatası: %s", e)

    data_start = 4
    if existing_rows:
        for ri, row in enumerate(existing_rows, start=data_start):
            fill = EVEN_FILL if ri % 2 == 0 else ODD_FILL
            for ci, val in enumerate(row, start=1):
                c = ws_fiyat.cell(row=ri, column=ci,
                                   value=val if val is not None else "")
                c.fill      = fill
                c.font      = DATA_FONT
                c.border    = BORDER
                c.alignment = LEFT if ci == 1 else RIGHT
            ws_fiyat.row_dimensions[ri].height = 17
        data_start = data_start + len(existing_rows)

    # Boş örnek satırlar (en az 50 satır)
    empty_needed = max(0, data_start + 50 - data_start)
    for ri in range(data_start, data_start + empty_needed):
        fill = EVEN_FILL if ri % 2 == 0 else ODD_FILL
        for ci in range(1, 13):
            c = ws_fiyat.cell(row=ri, column=ci, value="")
            c.fill   = fill
            c.font   = DATA_FONT
            c.border = BORDER
            c.alignment = LEFT if ci == 1 else RIGHT
        ws_fiyat.row_dimensions[ri].height = 17

    # Dondur + otomatik filtre
    ws_fiyat.freeze_panes = "A4"
    ws_fiyat.auto_filter.ref = f"A3:L{data_start + 49}"

    # ── Sheet 2: Renkler ─────────────────────────────────────────────────────
    ws_renk = wb.create_sheet("Renkler")

    # Bilgi satırı
    ws_renk.merge_cells("A1:C1")
    c = ws_renk["A1"]
    c.value = (
        "⚠  KULLANIM KILAVUZU:  "
        "Her satıra bir renk adı girin. "
        "Mevcut renkler korunur, yeni satırlar EKLENİR. "
        "Silmek için satırı silmek yetmez — formdan manuel silinmeli."
    )
    c.fill      = NOTE_FILL
    c.font      = NOTE_FONT
    c.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
    ws_renk.row_dimensions[1].height = 36

    # Başlık satırı
    for ci, (hdr, w) in enumerate([
        ("Renk Adı",  28),
        ("Kategori (Otomatik)", 22),
        ("Açıklama (Opsiyonel)", 30),
    ], start=1):
        c = ws_renk.cell(row=2, column=ci, value=hdr)
        c.fill      = HDR_FILL
        c.font      = HDR_FONT
        c.alignment = CENTER
        c.border    = BORDER
        ws_renk.column_dimensions[get_column_letter(ci)].width = w
    ws_renk.row_dimensions[2].height = 22

    # Mevcut renkler
    existing_renkler = []
    if db_manager:
        try:
            conn = db_manager.get_sql_conn()
            cur  = conn.cursor()
            cur.execute("SELECT RENKADI FROM RENKLER ORDER BY RENKADI")
            existing_renkler = [r[0] for r in cur.fetchall() if r[0]]
            cur.close()
        except Exception as e:
            logger.warning("Şablon renk yükleme hatası: %s", e)

    renk_data_start = 3
    for ri, renk in enumerate(existing_renkler, start=renk_data_start):
        fill = EVEN_FILL if ri % 2 == 0 else ODD_FILL
        # Renk adı
        c = ws_renk.cell(row=ri, column=1, value=renk)
        c.fill = fill; c.font = DATA_FONT; c.border = BORDER
        c.alignment = LEFT
        # Kategori (otomatik hesaplanmış — bilgi amaçlı)
        kat = _renk_kategori(renk)
        c2 = ws_renk.cell(row=ri, column=2, value=kat)
        c2.fill = _kategori_fill(kat)
        c2.font = Font(size=9, bold=True, name="Segoe UI")
        c2.border = BORDER; c2.alignment = CENTER
        # Boş açıklama
        c3 = ws_renk.cell(row=ri, column=3, value="")
        c3.fill = fill; c3.font = DATA_FONT; c3.border = BORDER
        ws_renk.row_dimensions[ri].height = 17

    renk_data_start += len(existing_renkler)
    for ri in range(renk_data_start, renk_data_start + 100):
        fill = EVEN_FILL if ri % 2 == 0 else ODD_FILL
        for ci in range(1, 4):
            c = ws_renk.cell(row=ri, column=ci, value="")
            c.fill = fill; c.font = DATA_FONT; c.border = BORDER
        ws_renk.row_dimensions[ri].height = 17

    ws_renk.freeze_panes = "A3"
    ws_renk.auto_filter.ref = f"A2:C{renk_data_start + 99}"

    # ── Sheet 3: Kılavuz ─────────────────────────────────────────────────────
    ws_kv = wb.create_sheet("📋 Kılavuz")
    _build_kilavuz_sheet(ws_kv)

    wb.save(path)
    logger.info("Şablon kaydedildi: %s", path)

    if messagebox.askyesno("Şablon Hazır",
                            f"Şablon kaydedildi:\n{path}\n\nŞimdi açmak ister misiniz?",
                            parent=parent_widget):
        try:
            os.startfile(path)
        except Exception as e:
            logger.debug("Dosya açılamadı: %s", e)


def _renk_kategori(renk: str) -> str:
    r = (renk or "").upper()
    if r.startswith("HG"):        return "HG"
    if r.startswith("RSM"):       return "RSM"
    if r.startswith("SOFT"):      return "SOFT"
    if r.startswith("ULTRASOFT"): return "ULTRASOFT"
    return "Normal"


def _kategori_fill(kat: str):
    from openpyxl.styles import PatternFill

    m = {
        "HG": "FFFACD",
        "RSM": "D5E8D4",
        "SOFT": "DAE8FC",
        "ULTRASOFT": "E1D5E7",
        "Normal": "F5F5F5",
    }
    return PatternFill("solid", fgColor=m.get(kat, "F5F5F5"))


def _build_kilavuz_sheet(ws):
    from openpyxl.styles import Font, PatternFill, Alignment
    ws.column_dimensions["A"].width = 26
    ws.column_dimensions["B"].width = 60

    rows = [
        ("BÖLÜM",                 "AÇIKLAMA",                                   True),
        ("",                      "",                                            False),
        ("Kapak Fiyatları Sayfası","",                                           True),
        ("Model Adı (Alan1)",     "Zorunlu. Büyük/küçük harf ve tire fark etmez.", False),
        ("Normal Fiyat (Alan3)",  "Standart (HG/RSM/SOFT olmayan) renkler için fiyat.", False),
        ("RSM Fiyat (Alan4)",     "RSM ile başlayan renkler için uygulanır.",   False),
        ("Soft Fiyat (Alan5)",    "SOFT ile başlayan renkler için uygulanır.",  False),
        ("UltraSoft Fiyat (Alan6)","ULTRASOFT ile başlayan renkler için.",      False),
        ("HG Fiyat (Alan7)",      "HG ile başlayan renkler için uygulanır.",    False),
        ("CAM % (Alan8)",         "CAM özelliği seçilince fiyata eklenir: Fiyat × (1 + CAM%/100).", False),
        ("CAM2-CAM10 %",          "Aynı mantık. Boş = 0 kabul edilir.",         False),
        ("",                      "",                                            False),
        ("Renkler Sayfası",       "",                                            True),
        ("Renk Adı",              "Zorunlu. Büyük harfle yazın (örn: HG-123, RSM WHITE).", False),
        ("Kategori",              "Otomatik doldurulur — değiştirmeyin. İçe aktarmada yok sayılır.", False),
        ("Açıklama",              "Opsiyonel. Veritabanına alınmaz.",            False),
        ("",                      "",                                            False),
        ("İçe Aktarma Davranışı", "",                                           True),
        ("Model Adı eşleşirse",   "Fiyatlar güncellenir (boş hücreler atlanır).", False),
        ("Model Adı yeni ise",    "Yeni satır eklenir.",                         False),
        ("Renk yeni ise",         "RENKLER tablosuna eklenir.",                  False),
        ("Renk zaten varsa",      "Atlanır, değiştirilmez.",                     False),
        ("Satır silmek için",     "Formdan manuel silme yapın. Excel'den satır silmek etkisizdir.", False),
    ]

    HDR_FILL = PatternFill("solid", fgColor="1F3864")
    HDR_FONT = Font(color="FFFFFF", bold=True, size=10, name="Segoe UI")
    SEC_FILL = PatternFill("solid", fgColor="2E75B6")
    SEC_FONT = Font(color="FFFFFF", bold=True, size=9, name="Segoe UI")

    for ri, (a, b, is_hdr) in enumerate(rows, start=1):
        ca = ws.cell(row=ri, column=1, value=a)
        cb = ws.cell(row=ri, column=2, value=b)
        if is_hdr and a:
            ca.fill = SEC_FILL; ca.font = SEC_FONT
            cb.fill = SEC_FILL; cb.font = SEC_FONT
        else:
            ca.font = Font(bold=True, size=9, name="Segoe UI")
            cb.font = Font(size=9, name="Segoe UI")
        ca.alignment = Alignment(vertical="center")
        cb.alignment = Alignment(vertical="center", wrap_text=True)
        ws.row_dimensions[ri].height = 18 if not is_hdr else 22

    # Başlık satırı özel
    ws["A1"].fill = HDR_FILL; ws["A1"].font = HDR_FONT
    ws["B1"].fill = HDR_FILL; ws["B1"].font = HDR_FONT


# ─────────────────────────────────────────────────────────────────────────────
#  İÇE AKTARMA — SEKME FRAME'İ  (ModelRenkForm'a gömülü açılır)
# ─────────────────────────────────────────────────────────────────────────────

class FiyatRenkExcelImportFrame(ttk.Frame):
    """
    ModelRenkForm'un notebook'una 3. sekme olarak gömülür.
    Dosya seç → önizleme → Aktar butonu ile DB'ye yazar.
    """

    BG    = "#1e2a35"
    CARD  = "#243040"
    ACCENT = "#8e44ad"
    WHITE = "#ecf0f1"
    LBLFG = "#bdc3c7"

    def __init__(self, parent, db_manager, on_done_callback=None):
        super().__init__(parent)
        self.db       = db_manager
        self._on_done = on_done_callback
        self._dosya   = None
        self._fiyat_satirlar = []
        self._renk_satirlar  = []
        self._build_ui()

    def _build_ui(self):
        BG = self.BG; CARD = self.CARD; ACCENT = self.ACCENT
        WHITE = self.WHITE; LBLFG = self.LBLFG

        # ── 1. Üst araç çubuğu ──────────────────────────────────────────────
        toolbar = tk.Frame(self, bg="#2c3e50", pady=6)
        toolbar.pack(fill="x")

        tk.Label(toolbar, text="📥  Excel'den Yükle",
                 font=("Segoe UI", 11, "bold"), fg=WHITE, bg="#2c3e50"
                 ).pack(side="left", padx=14)

        # Dosya bilgisi
        self.lbl_dosya = tk.Label(toolbar, text="— dosya seçilmedi —",
                                   font=("Segoe UI", 9), fg="#7f8c8d",
                                   bg="#2c3e50", anchor="w")
        self.lbl_dosya.pack(side="left", padx=8, fill="x", expand=True)

        for txt, bg, cmd in [
            ("📂 Dosya Seç",   "#2980b9", self._dosya_sec),
            ("📋 Şablon İndir","#16a085", lambda: excel_sablon_indir(
                                                    self.winfo_toplevel(), self.db)),
        ]:
            tk.Button(toolbar, text=txt, font=("Segoe UI", 9, "bold"),
                      bg=bg, fg="white", relief="flat", padx=10, pady=4,
                      cursor="hand2", command=cmd
                      ).pack(side="left", padx=3)

        # ── 2. Alt buton çubuğu (notebook'tan ÖNCE pack edilir!) ────────────
        bot = tk.Frame(self, bg=BG, pady=6)
        bot.pack(side="bottom", fill="x", padx=12, pady=(0, 6))

        tk.Frame(bot, bg="#3d5166", height=1).pack(fill="x", pady=(0, 6))

        self.lbl_durum = tk.Label(bot, text="Dosya seçin, önizlemeyi kontrol edin, ardından aktarın.",
                                   font=("Segoe UI", 9), fg="#7f8c8d", bg=BG, anchor="w")
        self.lbl_durum.pack(side="left", fill="x", expand=True)

        self.btn_aktar = tk.Button(
            bot, text="⬆  VERİTABANINA AKTAR",
            font=("Segoe UI", 11, "bold"), bg="#27ae60", fg="white",
            activebackground="#1e8449",
            relief="flat", padx=24, pady=8, cursor="hand2",
            state="disabled", command=self._aktar
        )
        self.btn_aktar.pack(side="right", padx=4)

        tk.Button(bot, text="🔄 Önizlemeyi Yenile",
                  font=("Segoe UI", 9, "bold"), bg="#7f8c8d", fg="white",
                  relief="flat", padx=10, pady=8, cursor="hand2",
                  command=self._onizleme_yenile
                  ).pack(side="right", padx=4)

        # ── 3. Önizleme notebook (ortada, kalan alanı kaplar) ────────────────
        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=8, pady=(4, 0))

        self.tab_fiyat = ttk.Frame(nb)
        self.tab_renk  = ttk.Frame(nb)
        nb.add(self.tab_fiyat, text="🏷  Kapak Fiyatları Önizleme")
        nb.add(self.tab_renk,  text="🎨  Renkler Önizleme")

        self._build_fiyat_preview(self.tab_fiyat)
        self._build_renk_preview(self.tab_renk)

    def _onizleme_yenile(self):
        if self._dosya:
            self._excel_oku(self._dosya)
        else:
            self._onizleme_guncelle()

    def _build_fiyat_preview(self, parent):
        cols = ["Alan1"] + [k for k, _ in FIYAT_KOLONLARI]
        hdrs = ["Model Adı"] + [h for _, h in FIYAT_KOLONLARI]
        widths = [160] + [95]*len(FIYAT_KOLONLARI)

        fr = tk.Frame(parent)
        fr.pack(fill="both", expand=True)

        self.tree_fiyat = ttk.Treeview(fr, columns=cols,
                                        show="headings", height=18)
        vsb = ttk.Scrollbar(fr, orient="vertical",   command=self.tree_fiyat.yview)
        hsb = ttk.Scrollbar(fr, orient="horizontal",  command=self.tree_fiyat.xview)
        self.tree_fiyat.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        vsb.pack(side="right", fill="y")
        hsb.pack(side="bottom", fill="x")
        self.tree_fiyat.pack(fill="both", expand=True)

        for col, hdr, w in zip(cols, hdrs, widths):
            self.tree_fiyat.heading(col, text=hdr)
            self.tree_fiyat.column(col, width=w, anchor="w" if col == "Alan1" else "e",
                                    minwidth=60)

        self.tree_fiyat.tag_configure("yeni",  background="#d4edda")  # yeşil — yeni kayıt
        self.tree_fiyat.tag_configure("guncelle", background="#fff3cd")  # sarı — güncelleme
        self.lbl_fiyat_ozet = tk.Label(parent, text="",
                                        font=("Segoe UI", 8), fg="#7f8c8d",
                                        anchor="w")
        self.lbl_fiyat_ozet.pack(fill="x", padx=4, pady=2)

    def _build_renk_preview(self, parent):
        fr = tk.Frame(parent)
        fr.pack(fill="both", expand=True)

        self.tree_renk = ttk.Treeview(fr, columns=["renk", "kategori", "durum"],
                                       show="headings", height=18)
        vsb = ttk.Scrollbar(fr, orient="vertical",  command=self.tree_renk.yview)
        self.tree_renk.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        self.tree_renk.pack(fill="both", expand=True)

        self.tree_renk.heading("renk",     text="Renk Adı")
        self.tree_renk.heading("kategori", text="Kategori")
        self.tree_renk.heading("durum",    text="Durum")
        self.tree_renk.column("renk",     width=260, anchor="w")
        self.tree_renk.column("kategori", width=120, anchor="center")
        self.tree_renk.column("durum",    width=160, anchor="center")

        self.tree_renk.tag_configure("yeni",    background="#d4edda")
        self.tree_renk.tag_configure("mevcut",  background="#e8e8e8")

        self.lbl_renk_ozet = tk.Label(parent, text="",
                                       font=("Segoe UI", 8), fg="#7f8c8d",
                                       anchor="w")
        self.lbl_renk_ozet.pack(fill="x", padx=4, pady=2)

    # ── Dosya Seçim ───────────────────────────────────────────────────────────
    def _dosya_sec(self):
        path = filedialog.askopenfilename(
            parent=self.winfo_toplevel(),
            title="Excel Dosyası Seç",
            filetypes=[("Excel", "*.xlsx *.xls"), ("Tümü", "*.*")],
        )
        if not path:
            return
        self._dosya = path
        self.lbl_dosya.config(
            text=f"✅  {os.path.basename(path)}", fg="#2ecc71")
        self._excel_oku(path)

    # ── Excel Okuma ───────────────────────────────────────────────────────────
    def _excel_oku(self, path: str):
        try:
            import openpyxl
        except ImportError:
            messagebox.showerror("Hata", "openpyxl kurulu değil.",
                                  parent=self.winfo_toplevel())
            return

        try:
            wb = openpyxl.load_workbook(path, data_only=True)
        except Exception as e:
            messagebox.showerror("Hata", f"Dosya açılamadı:\n{e}",
                                 parent=self.winfo_toplevel())
            return

        self._fiyat_satirlar = []
        self._renk_satirlar  = []

        # ── Kapak Fiyatları sayfası ──────────────────────────────────────────
        ws_fiyat = None
        for name in wb.sheetnames:
            if "fiyat" in name.lower() or "model" in name.lower() or "kapak" in name.lower():
                ws_fiyat = wb[name]
                break
        if ws_fiyat is None and wb.sheetnames:
            ws_fiyat = wb.worksheets[0]

        if ws_fiyat:
            self._fiyat_satirlar = _parse_fiyat_sheet(ws_fiyat)

        # ── Renkler sayfası ──────────────────────────────────────────────────
        ws_renk = None
        for name in wb.sheetnames:
            if "renk" in name.lower() or "color" in name.lower():
                ws_renk = wb[name]
                break

        if ws_renk:
            self._renk_satirlar = _parse_renk_sheet(ws_renk)

        self._onizleme_guncelle()

    def _onizleme_guncelle(self):
        """Okunan veriyi önizleme tablolarına yaz; mevcut DB verileriyle karşılaştır."""
        # Mevcut MODELLER kayıtları
        mevcut_modeller = set()
        try:
            conn = self.db.get_sql_conn()
            cur  = conn.cursor()
            cur.execute("SELECT UPPER(LTRIM(RTRIM(Alan1))) FROM MODELLER WHERE Alan1 IS NOT NULL")
            mevcut_modeller = {r[0] for r in cur.fetchall()}
            cur.close()
        except Exception as e:
            logger.warning("Mevcut modeller okunamadı: %s", e)

        # Mevcut RENKLER kayıtları
        mevcut_renkler = set()
        try:
            conn = self.db.get_sql_conn()
            cur  = conn.cursor()
            cur.execute("SELECT UPPER(LTRIM(RTRIM(RENKADI))) FROM RENKLER WHERE RENKADI IS NOT NULL")
            mevcut_renkler = {r[0] for r in cur.fetchall()}
            cur.close()
        except Exception as e:
            logger.warning("Mevcut renkler okunamadı: %s", e)

        # ── Fiyat önizleme ──────────────────────────────────────────────────
        for item in self.tree_fiyat.get_children():
            self.tree_fiyat.delete(item)

        yeni_model = guncelle_model = 0
        for row in self._fiyat_satirlar:
            model_adi = str(row[0] or "").strip()
            if not model_adi:
                continue
            is_yeni = model_adi.upper() not in mevcut_modeller
            tag = "yeni" if is_yeni else "guncelle"
            values = [model_adi] + [
                "" if v is None else (f"{float(v):.2f}" if isinstance(v, (int, float)) else str(v))
                for v in row[1:]
            ]
            self.tree_fiyat.insert("", "end", values=values, tags=(tag,))
            if is_yeni: yeni_model += 1
            else:       guncelle_model += 1

        self.lbl_fiyat_ozet.config(
            text=f"Toplam: {len(self._fiyat_satirlar)} model  |  "
                 f"🟢 Yeni eklenecek: {yeni_model}  |  "
                 f"🟡 Güncellenecek: {guncelle_model}"
        )

        # ── Renk önizleme ───────────────────────────────────────────────────
        for item in self.tree_renk.get_children():
            self.tree_renk.delete(item)

        yeni_renk = mevcut_renk = 0
        for renk in self._renk_satirlar:
            renk = str(renk or "").strip()
            if not renk:
                continue
            is_yeni = renk.upper() not in mevcut_renkler
            kat     = _renk_kategori(renk)
            durum   = "🟢 Eklenecek" if is_yeni else "⚪ Zaten mevcut (atlanır)"
            tag     = "yeni" if is_yeni else "mevcut"
            self.tree_renk.insert("", "end",
                                   values=(renk, kat, durum), tags=(tag,))
            if is_yeni: yeni_renk  += 1
            else:       mevcut_renk += 1

        self.lbl_renk_ozet.config(
            text=f"Toplam: {len(self._renk_satirlar)} renk  |  "
                 f"🟢 Yeni eklenecek: {yeni_renk}  |  "
                 f"⚪ Mevcut (atlanır): {mevcut_renk}"
        )

        # Aktar butonunu aktif et
        if self._fiyat_satirlar or self._renk_satirlar:
            self.btn_aktar.config(state="normal")
            self.lbl_durum.config(
                text=f"✅ {len(self._fiyat_satirlar)} model + {len(self._renk_satirlar)} renk okundu — aktarmaya hazır."
            )
        else:
            self.btn_aktar.config(state="disabled")
            self.lbl_durum.config(text="⚠ Okunacak veri bulunamadı. Sayfa adlarını kontrol edin.")

    # ── Aktarma ───────────────────────────────────────────────────────────────
    def _aktar(self):
        toplam_model = toplam_renk = hata = 0
        mesajlar = []

        try:
            conn = self.db.get_sql_conn()
            cur  = conn.cursor()

            # Mevcut model adları
            cur.execute("SELECT UPPER(LTRIM(RTRIM(Alan1))) FROM MODELLER WHERE Alan1 IS NOT NULL")
            mevcut_modeller = {r[0] for r in cur.fetchall()}

            # Mevcut renk adları
            cur.execute("SELECT UPPER(LTRIM(RTRIM(RENKADI))) FROM RENKLER WHERE RENKADI IS NOT NULL")
            mevcut_renkler = {r[0] for r in cur.fetchall()}

            # ── MODELLER ────────────────────────────────────────────────────
            for row in self._fiyat_satirlar:
                model_adi = str(row[0] or "").strip()
                if not model_adi:
                    continue
                vals = [_safe_decimal(v) for v in row[1:]]  # Alan3..Alan13
                try:
                    if model_adi.upper() in mevcut_modeller:
                        # Güncelle — sadece dolu olan alanları güncelle
                        set_parts = []
                        set_vals  = []
                        alan_keys = ["Alan3","Alan4","Alan5","Alan6","Alan7",
                                     "Alan8","Alan9","Alan10","Alan11","Alan12","Alan13"]
                        for ak, v in zip(alan_keys, vals):
                            if v is not None:
                                set_parts.append(f"{ak}=?")
                                set_vals.append(v)
                        if set_parts:
                            cur.execute(
                                f"UPDATE MODELLER SET {', '.join(set_parts)} "
                                f"WHERE UPPER(LTRIM(RTRIM(Alan1)))=?",
                                set_vals + [model_adi.upper()]
                            )
                    else:
                        # Yeni kayıt ekle
                        cur.execute(
                            "INSERT INTO MODELLER "
                            "(Alan1,Alan3,Alan4,Alan5,Alan6,Alan7,"
                            "Alan8,Alan9,Alan10,Alan11,Alan12,Alan13) "
                            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                            [model_adi] + vals
                        )
                        mevcut_modeller.add(model_adi.upper())
                    toplam_model += 1
                except Exception as e:
                    hata += 1
                    mesajlar.append(f"Model '{model_adi}': {e}")
                    logger.warning("Model aktarma hatası (%s): %s", model_adi, e)

            # ── RENKLER ─────────────────────────────────────────────────────
            for renk in self._renk_satirlar:
                renk = str(renk or "").strip()
                if not renk or renk.upper() in mevcut_renkler:
                    continue
                try:
                    cur.execute("INSERT INTO RENKLER (RENKADI) VALUES (?)", (renk,))
                    mevcut_renkler.add(renk.upper())
                    toplam_renk += 1
                except Exception as e:
                    hata += 1
                    mesajlar.append(f"Renk '{renk}': {e}")
                    logger.warning("Renk aktarma hatası (%s): %s", renk, e)

            conn.commit()
            cur.close()

        except Exception as e:
            logger.exception("Aktarma hatası")
            messagebox.showerror("Hata", f"Aktarma sırasında hata:\n{e}",
                                     parent=self.winfo_toplevel())
            return

        # PriceCalculator önbelleğini yenile
        try:
            from core.price_calculator import PriceCalculator
            PriceCalculator._instance_cache = None
            logger.info("PriceCalculator önbelleği sıfırlandı")
        except Exception as e:
            logger.debug("PriceCalculator önbellek sıfırlama hatası: %s", e)

        # Sonuç
        ozet = (
            f"✅ Aktarma tamamlandı!\n\n"
            f"  • Model işlendi  : {toplam_model}\n"
            f"  • Renk eklendi   : {toplam_renk}\n"
            f"  • Hata           : {hata}"
        )
        if mesajlar:
            ozet += "\n\nHatalar:\n" + "\n".join(mesajlar[:10])
        messagebox.showinfo("Aktarma Sonucu", ozet, parent=self)

        if self._on_done:
            try:
                self._on_done()
            except Exception as e:
                logger.debug("on_done callback hatası: %s", e)

        if hata == 0:
            self.destroy()


# ─────────────────────────────────────────────────────────────────────────────
#  YARDIMCI FONKSİYONLAR
# ─────────────────────────────────────────────────────────────────────────────

def _parse_fiyat_sheet(ws) -> list:
    """
    Kapak fiyatları sayfasını okur.
    Başlık satırını otomatik tespit eder (Model Adı / Alan1 içeren satır).
    Döndürür: [(model_adi, alan3, alan4, ..., alan13), ...]
    """
    rows = list(ws.iter_rows(values_only=True))
    header_row = None
    model_col  = None

    # Başlık satırını bul
    for ri, row in enumerate(rows):
        for ci, cell in enumerate(row):
            if cell and "model" in str(cell).lower():
                header_row = ri
                model_col  = ci
                break
        if header_row is not None:
            break

    if header_row is None:
        # Başlık bulunamazsa ilk sütunu model olarak kabul et, ilk 3 satırı atla
        header_row = 2
        model_col  = 0

    data_start = header_row + 1
    result = []

    for row in rows[data_start:]:
        if not row or all(c is None or str(c).strip() == "" for c in row):
            continue
        model_adi = str(row[model_col] or "").strip() if model_col < len(row) else ""
        if not model_adi or model_adi.startswith("⚠") or model_adi.lower() in ("model adı", "model"):
            continue

        # Alan3..Alan13 → sütun 2..12 (model sonrasındaki 11 sütun)
        vals = []
        for offset in range(1, 12):
            ci = model_col + offset
            vals.append(row[ci] if ci < len(row) else None)

        result.append([model_adi] + vals)

    return result


def _parse_renk_sheet(ws) -> list:
    """
    Renkler sayfasını okur; ilk sütundaki renk adlarını döndürür.
    """
    rows = list(ws.iter_rows(values_only=True))
    data_start = 0

    # Başlık satırını bul
    for ri, row in enumerate(rows):
        if row and row[0] and "renk" in str(row[0]).lower():
            data_start = ri + 1
            break
    else:
        # İlk 2 satırı atla (bilgi + başlık)
        data_start = 2

    result = []
    for row in rows[data_start:]:
        if not row or not row[0]:
            continue
        renk = str(row[0]).strip()
        if renk and not renk.startswith("⚠") and renk.lower() not in ("renk adı", "renk"):
            result.append(renk)

    return result


def _safe_decimal(val):
    """Hücre değerini Decimal-uyumlu float'a çevirir; boşsa None döner."""
    if val is None or str(val).strip() == "":
        return None
    try:
        return float(str(val).replace(",", "."))
    except (ValueError, TypeError):
        return None
