"""
ui/asama_yonetimi.py

Aşama yönetim arayüzü - tkinter versiyonu
Sütun başlığını sürükle-bırak ile taşıma destekli
"""

from __future__ import annotations

import logging
import tkinter as tk
from tkinter import ttk, messagebox, colorchooser
from typing import Optional, List, Dict
from datetime import date

try:
    from tkcalendar import DateEntry
    HAS_TKCALENDAR = True
except ImportError:
    HAS_TKCALENDAR = False

from models.project_model import (
    Asama, Proje, AsamaKategorisi, ASAMA_KATEGORI_ETIKET,
    ASAMA_KATEGORI_SIRASI, DEFAULT_PROJE_ASAMALARI
)

logger = logging.getLogger(__name__)


# ============================================================
# SÜTUN TAŞIMA DESTEKLİ TABLO (TREEVIEW)
# ============================================================

class MovableColumnTreeview(ttk.Treeview):
    """Sütun başlığını sürükle-bırak ile taşıyabilen Treeview"""

    def __init__(self, parent, columns, headers, column_widths=None, **kwargs):
        super().__init__(parent, columns=columns, show="headings", **kwargs)

        self._columns = list(columns)
        self._headers = list(headers)
        self._column_order = list(range(len(columns)))
        self._drag_source = None

        # Sütun başlıkları ve genişlikleri
        widths = column_widths or [100] * len(columns)
        for i, (col, hdr) in enumerate(zip(columns, headers)):
            self.heading(col, text=hdr, command=lambda c=col, idx=i: self._on_header_click(c, idx))
            self.column(col, width=widths[i], minwidth=50)

        # Drag & drop için event bağla
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_drag)
        self.bind("<ButtonRelease-1>", self._on_release)

    def _on_header_click(self, column, index):
        if hasattr(self, "_sort_callback"):
            self._sort_callback(index)

    def set_sort_callback(self, callback):
        self._sort_callback = callback

    def _on_press(self, event):
        region = self.identify_region(event.x, event.y)
        if region == "heading":
            col = self.identify_column(event.x)
            if col:
                self._drag_source = int(col.replace("#", "")) - 1

    def _on_drag(self, event):
        pass

    def _on_release(self, event):
        if self._drag_source is None:
            return
        region = self.identify_region(event.x, event.y)
        if region == "heading":
            target_col = self.identify_column(event.x)
            if target_col:
                target_idx = int(target_col.replace("#", "")) - 1
                if target_idx != self._drag_source:
                    self._move_column(self._drag_source, target_idx)
                    if hasattr(self, "_column_move_callback"):
                        self._column_move_callback(self._drag_source, target_idx)
        self._drag_source = None

    def _move_column(self, from_idx, to_idx):
        order = self._column_order
        col_to_move = order[from_idx]
        order.pop(from_idx)
        order.insert(to_idx, col_to_move)
        new_columns = [self._columns[i] for i in order]
        self["displaycolumns"] = new_columns

    def reset_columns(self):
        self._column_order = list(range(len(self._columns)))
        self["displaycolumns"] = self._columns
        widths = [60, 200, 130, 110, 100, 100, 80]
        for i, col in enumerate(self._columns):
            self.column(col, width=widths[i] if i < len(widths) else 100)

    def set_column_move_callback(self, callback):
        self._column_move_callback = callback


# ============================================================
# AŞAMA DÜZENLEME DİYALOG
# ============================================================

class AsamaDuzenleDialog:
    """Aşama ekleme/düzenleme dialogu (tkinter)"""

    def __init__(self, parent, asama: Optional[Asama] = None):
        self.result = None
        self.asama = asama or Asama()

        self.dialog = tk.Toplevel(parent)
        self.dialog.title("Aşama Düzenle" if asama else "Yeni Aşama")
        self.dialog.geometry("480x520")
        self.dialog.resizable(False, False)
        self.dialog.transient(parent)
        self.dialog.grab_set()

        self._setup_ui()
        self._load_data()

        self.dialog.protocol("WM_DELETE_WINDOW", self._on_cancel)
        self.dialog.wait_window()

    def _setup_ui(self):
        pad = {"padx": 10, "pady": 4}
        frame = ttk.Frame(self.dialog, padding=10)
        frame.pack(fill="both", expand=True)

        ttk.Label(frame, text="Aşama Adı:").pack(anchor="w", **pad)
        self.ent_ad = ttk.Entry(frame)
        self.ent_ad.pack(fill="x", **pad)

        ttk.Label(frame, text="Açıklama:").pack(anchor="w", **pad)
        self.txt_aciklama = tk.Text(frame, height=3, width=40)
        self.txt_aciklama.pack(fill="x", **pad)

        row1 = ttk.Frame(frame)
        row1.pack(fill="x", **pad)

        ttk.Label(row1, text="Kategori:").pack(side="left")
        self.cmb_kategori = ttk.Combobox(row1, state="readonly", width=18)
        kategori_items = [(ASAMA_KATEGORI_ETIKET[k], k) for k in AsamaKategorisi]
        self.cmb_kategori["values"] = [item[0] for item in kategori_items]
        self._kategori_map = {item[0]: item[1] for item in kategori_items}
        self.cmb_kategori.pack(side="left", padx=(5, 15))

        ttk.Label(row1, text="Sıra No:").pack(side="left")
        self.spn_sira = ttk.Spinbox(row1, from_=1, to=999, increment=10, width=6)
        self.spn_sira.pack(side="left", padx=5)

        ttk.Label(frame, text="Durum:").pack(anchor="w", **pad)
        self.cmb_durum = ttk.Combobox(frame, state="readonly")
        durum_items = [
            ("⏳ Beklemede", "beklemede"),
            ("🔵 Devam Ediyor", "devam_ediyor"),
            ("✅ Tamamlandı", "tamamlandi"),
            ("❌ İptal", "iptal"),
        ]
        self.cmb_durum["values"] = [item[0] for item in durum_items]
        self._durum_map = {item[0]: item[1] for item in durum_items}
        self._durum_reverse = {item[1]: item[0] for item in durum_items}
        self.cmb_durum.pack(fill="x", **pad)

        row2 = ttk.Frame(frame)
        row2.pack(fill="x", **pad)

        ttk.Label(row2, text="Planlanan Başlangıç:").pack(side="left")
        if HAS_TKCALENDAR:
            self.date_baslangic = DateEntry(row2, date_pattern="dd.MM.yyyy", locale="tr_TR", width=12)
        else:
            self.ent_baslangic = ttk.Entry(row2, width=12)
            self.date_baslangic = self.ent_baslangic
        self.date_baslangic.pack(side="left", padx=(5, 15))

        ttk.Label(row2, text="Planlanan Bitiş:").pack(side="left")
        if HAS_TKCALENDAR:
            self.date_bitis = DateEntry(row2, date_pattern="dd.MM.yyyy", locale="tr_TR", width=12)
        else:
            self.ent_bitis = ttk.Entry(row2, width=12)
            self.date_bitis = self.ent_bitis
        self.date_bitis.pack(side="left", padx=5)

        row3 = ttk.Frame(frame)
        row3.pack(fill="x", **pad)

        ttk.Label(row3, text="İlerleme (%):").pack(side="left")
        self.spn_yuzde = ttk.Spinbox(row3, from_=0, to=100, width=5)
        self.spn_yuzde.pack(side="left", padx=(5, 15))

        ttk.Label(row3, text="Tahmini Saat:").pack(side="left")
        self.spn_saat = ttk.Spinbox(row3, from_=0, to=9999, width=7)
        self.spn_saat.pack(side="left", padx=5)

        ttk.Label(frame, text="Sorumlu Kişi:").pack(anchor="w", **pad)
        self.ent_sorumlu = ttk.Entry(frame)
        self.ent_sorumlu.pack(fill="x", **pad)

        row4 = ttk.Frame(frame)
        row4.pack(fill="x", **pad)

        ttk.Label(row4, text="Renk Kodu:").pack(side="left")
        self.ent_renk = ttk.Entry(row4, width=10)
        self.ent_renk.insert(0, "#3498db")
        self.ent_renk.pack(side="left", padx=5)

        self._renk_preview = tk.Label(row4, width=3, bg="#3498db", relief="sunken")
        self._renk_preview.pack(side="left", padx=2)

        ttk.Button(row4, text="🎨 Seç", command=self._sec_renk).pack(side="left", padx=5)

        btn_frame = ttk.Frame(frame)
        btn_frame.pack(fill="x", pady=(15, 0))

        ttk.Button(btn_frame, text="💾 Kaydet", command=self._on_ok).pack(side="right", padx=5)
        ttk.Button(btn_frame, text="❌ İptal", command=self._on_cancel).pack(side="right", padx=5)

    def _sec_renk(self):
        color = colorchooser.askcolor(color=self.ent_renk.get(), title="Renk Seç")
        if color[1]:
            self.ent_renk.delete(0, "end")
            self.ent_renk.insert(0, color[1])
            self._renk_preview.config(bg=color[1])

    def _load_data(self):
        self.ent_ad.insert(0, self.asama.ad)
        self.txt_aciklama.insert("1.0", self.asama.aciklama)

        for label, val in self._kategori_map.items():
            if val == self.asama.kategori:
                self.cmb_kategori.set(label)
                break

        self.spn_sira.delete(0, "end")
        self.spn_sira.insert(0, str(self.asama.sira_no))

        durum_label = self._durum_reverse.get(self.asama.durum, "⏳ Beklemede")
        self.cmb_durum.set(durum_label)

        if self.asama.planlanan_baslangic and HAS_TKCALENDAR:
            self.date_baslangic.set_date(self.asama.planlanan_baslangic)
        elif self.asama.planlanan_baslangic:
            self.date_baslangic.insert(0, self.asama.planlanan_baslangic.strftime("%d.%m.%Y"))

        if self.asama.planlanan_bitis and HAS_TKCALENDAR:
            self.date_bitis.set_date(self.asama.planlanan_bitis)
        elif self.asama.planlanan_bitis:
            self.date_bitis.insert(0, self.asama.planlanan_bitis.strftime("%d.%m.%Y"))

        self.spn_yuzde.delete(0, "end")
        self.spn_yuzde.insert(0, str(self.asama.yuzde_tamamlama))

        self.spn_saat.delete(0, "end")
        self.spn_saat.insert(0, str(self.asama.tahmini_saat))

        self.ent_sorumlu.insert(0, self.asama.sorumlu)
        self.ent_renk.delete(0, "end")
        self.ent_renk.insert(0, self.asama.renk_kodu)
        self._renk_preview.config(bg=self.asama.renk_kodu)

    def _on_ok(self):
        self.asama.ad = self.ent_ad.get().strip()
        self.asama.aciklama = self.txt_aciklama.get("1.0", "end").strip()
        self.asama.kategori = self._kategori_map.get(self.cmb_kategori.get(), AsamaKategorisi.URETIM)
        try:
            self.asama.sira_no = int(self.spn_sira.get())
        except ValueError:
            self.asama.sira_no = 10
        self.asama.durum = self._durum_map.get(self.cmb_durum.get(), "beklemede")

        if HAS_TKCALENDAR:
            try:
                self.asama.planlanan_baslangic = self.date_baslangic.get_date()
            except Exception:
                pass
            try:
                self.asama.planlanan_bitis = self.date_bitis.get_date()
            except Exception:
                pass

        try:
            self.asama.yuzde_tamamlama = int(self.spn_yuzde.get())
        except ValueError:
            self.asama.yuzde_tamamlama = 0
        try:
            self.asama.tahmini_saat = float(self.spn_saat.get())
        except ValueError:
            self.asama.tahmini_saat = 0.0

        self.asama.sorumlu = self.ent_sorumlu.get().strip()
        self.asama.renk_kodu = self.ent_renk.get().strip()

        self.result = self.asama
        self.dialog.destroy()

    def _on_cancel(self):
        self.result = None
        self.dialog.destroy()

    def get_asama(self) -> Optional[Asama]:
        return self.result


# ============================================================
# ANA AŞAMA YÖNETİM PANELİ
# ============================================================

class AsamaYonetimWidget(tk.Frame):
    """
    Aşama yönetim ana paneli (tkinter)
    - Sütun başlığını sürükle-bırak ile taşıma
    - Kategori gruplama (tree view)
    - Detaylı tablo view
    """

    def __init__(self, parent, db_manager=None, **kwargs):
        super().__init__(parent, **kwargs)
        self.db_manager = db_manager
        self.proje: Optional[Proje] = None
        self.asamalar: List[Asama] = []

        self._sort_column = 0
        self._sort_reverse = False

        self._setup_ui()

    def _setup_ui(self):
        main_pane = tk.PanedWindow(self, orient="horizontal", sashwidth=4)
        main_pane.pack(fill="both", expand=True)

        # === SOL PANEL: Kategori Tree ===
        left_frame = ttk.Frame(main_pane, width=250)
        main_pane.add(left_frame, minsize=200)

        ttk.Label(left_frame, text="📁 Kategoriler", font=("Segoe UI", 10, "bold")).pack(anchor="w", padx=5, pady=5)

        self.tree_kategori = ttk.Treeview(left_frame, show="tree", height=15)
        self.tree_kategori.pack(fill="both", expand=True, padx=5)
        self.tree_kategori.bind("<<TreeviewSelect>>", self._on_kategori_secildi)

        grp_hizli = ttk.LabelFrame(left_frame, text="⚡ Hızlı Ekle", padding=5)
        grp_hizli.pack(fill="x", padx=5, pady=5)

        for asama_data in DEFAULT_PROJE_ASAMALARI[:6]:
            btn = ttk.Button(
                grp_hizli,
                text=f"{asama_data['sira_no']}. {asama_data['ad']}",
                command=lambda d=asama_data: self._hizli_ekle(d)
            )
            btn.pack(fill="x", pady=1)

        # === SAĞ PANEL: Aşama Tablosu ===
        right_frame = ttk.Frame(main_pane)
        main_pane.add(right_frame, minsize=400)

        toolbar = ttk.Frame(right_frame)
        toolbar.pack(fill="x", padx=5, pady=5)

        ttk.Button(toolbar, text="➕ Yeni Aşama", command=self._yeni_asama).pack(side="left", padx=2)
        ttk.Button(toolbar, text="✏️ Düzenle", command=self._duzenle_asama).pack(side="left", padx=2)
        ttk.Button(toolbar, text="🗑️ Sil", command=self._sil_asama).pack(side="left", padx=2)

        ttk.Button(toolbar, text="🔢 Yeniden Sırala", command=self._yeniden_sirala).pack(side="right", padx=2)
        ttk.Button(toolbar, text="📋 Varsayılanları Yükle", command=self._varsayilan_yukle).pack(side="right", padx=2)
        ttk.Button(toolbar, text="🔄 Sütunları Sıfırla", command=self._sutunlari_sifirla).pack(side="right", padx=2)

        columns = ("sira", "ad", "kategori", "durum", "baslangic", "bitis", "ilerleme")
        headers = ["Sıra", "Aşama Adı", "Kategori", "Durum", "Başlangıç", "Bitiş", "İlerleme"]
        widths = [60, 200, 130, 110, 100, 100, 80]

        self.tbl_asamalar = MovableColumnTreeview(
            right_frame, columns, headers, column_widths=widths, height=15
        )
        self.tbl_asamalar.pack(fill="both", expand=True, padx=5, pady=5)
        self.tbl_asamalar.set_sort_callback(self._on_sort)
        self.tbl_asamalar.set_column_move_callback(self._on_column_moved)

        self._context_menu = tk.Menu(self, tearoff=0)
        self._context_menu.add_command(label="⏳ Beklemede", command=lambda: self._durum_degistir("beklemede"))
        self._context_menu.add_command(label="🔵 Devam Ediyor", command=lambda: self._durum_degistir("devam_ediyor"))
        self._context_menu.add_command(label="✅ Tamamlandı", command=lambda: self._durum_degistir("tamamlandi"))
        self._context_menu.add_command(label="❌ İptal", command=lambda: self._durum_degistir("iptal"))
        self._context_menu.add_separator()
        self._context_menu.add_command(label="▶️ Başlat", command=lambda: self._durum_degistir("devam_ediyor"))
        self._context_menu.add_command(label="✔️ Tamamla", command=lambda: self._durum_degistir("tamamlandi"))

        self.tbl_asamalar.bind("<Button-3>", self._show_context_menu)
        self.tbl_asamalar.bind("<Double-1>", lambda e: self._duzenle_asama())

        self.lbl_detay = ttk.Label(
            right_frame, text="Aşama seçin...", wraplength=600,
            background="#f8f9fa", relief="sunken", padding=10,
            justify="left"
        )
        self.lbl_detay.pack(fill="x", padx=5, pady=(0, 5))

    # ── Public API ──────────────────────────────────────────

    def set_proje(self, proje: Proje):
        self.proje = proje
        self.asamalar = proje.asamalar if proje else []
        self._refresh_tree()
        self._refresh_table()

    # ── Callbacks ───────────────────────────────────────────

    def _on_sort(self, column_index):
        if self._sort_column == column_index:
            self._sort_reverse = not self._sort_reverse
        else:
            self._sort_column = column_index
            self._sort_reverse = False
        self._refresh_table()

    def _on_column_moved(self, from_idx, to_idx):
        logger.info("Sütun taşındı: %s -> %s", from_idx, to_idx)

    def _sutunlari_sifirla(self):
        self.tbl_asamalar.reset_columns()
        messagebox.showinfo("Sütunlar", "Sütunlar varsayılan sıraya döndürüldü!", parent=self)

    def _on_kategori_secildi(self, event):
        sel = self.tree_kategori.selection()
        if not sel:
            self._refresh_table()
            return
        item = self.tree_kategori.item(sel[0])
        kategori = item.get("values", [None])[0] if item.get("values") else None
        if kategori and isinstance(kategori, str):
            try:
                kat = AsamaKategorisi(kategori)
                self._refresh_table(kat)
            except ValueError:
                self._refresh_table()
        else:
            self._refresh_table()

    # ── Refresh ─────────────────────────────────────────────

    def _refresh_tree(self):
        self.tree_kategori.delete(*self.tree_kategori.get_children())

        kategori_gruplar: Dict[AsamaKategorisi, List[Asama]] = {k: [] for k in AsamaKategorisi}
        for asama in self.asamalar:
            kategori_gruplar[asama.kategori].append(asama)

        for kategori in sorted(AsamaKategorisi, key=lambda k: ASAMA_KATEGORI_SIRASI[k]):
            asama_list = kategori_gruplar[kategori]
            label = f"{ASAMA_KATEGORI_ETIKET[kategori]} ({len(asama_list)})"
            parent = self.tree_kategori.insert("", "end", text=label, values=(kategori.value,))

            for asama in sorted(asama_list, key=lambda a: a.sira_no):
                self.tree_kategori.insert(parent, "end", text=f"{asama.sira_no}. {asama.ad}", values=(asama.id,))

    def _refresh_table(self, filtre_kategori: Optional[AsamaKategorisi] = None):
        self.tbl_asamalar.delete(*self.tbl_asamalar.get_children())

        gosterilecek = self.asamalar
        if filtre_kategori:
            gosterilecek = [a for a in self.asamalar if a.kategori == filtre_kategori]

        sirali = self._sirali_asamalar(gosterilecek)

        for asama in sirali:
            baslangic_str = asama.planlanan_baslangic.strftime("%d.%m.%Y") if asama.planlanan_baslangic else "-"
            bitis_str = asama.planlanan_bitis.strftime("%d.%m.%Y") if asama.planlanan_bitis else "-"

            tags = ()
            if asama.durum == "tamamlandi":
                tags = ("tamamlandi",)
            elif asama.durum == "devam_ediyor":
                tags = ("devam_ediyor",)
            elif asama.gecikme_gun > 0:
                tags = ("gecikti",)

            self.tbl_asamalar.insert("", "end", iid=str(asama.id), values=(
                asama.sira_no,
                asama.ad,
                ASAMA_KATEGORI_ETIKET[asama.kategori],
                asama.durum_etiket,
                baslangic_str,
                bitis_str,
                f"{asama.yuzde_tamamlama}%",
            ), tags=tags)

        self.tbl_asamalar.tag_configure("tamamlandi", background="#d4edda")
        self.tbl_asamalar.tag_configure("devam_ediyor", background="#cce5ff")
        self.tbl_asamalar.tag_configure("gecikti", background="#f8d7da")

        self._update_detay()

    def _sirali_asamalar(self, liste: List[Asama]) -> List[Asama]:
        column_map = {
            0: lambda a: a.sira_no,
            1: lambda a: a.ad.lower(),
            2: lambda a: ASAMA_KATEGORI_SIRASI.get(a.kategori, 99),
            3: lambda a: a.durum,
            4: lambda a: a.planlanan_baslangic or date.min,
            5: lambda a: a.planlanan_bitis or date.max,
            6: lambda a: a.yuzde_tamamlama,
        }
        key_func = column_map.get(self._sort_column, lambda a: a.sira_no)
        return sorted(liste, key=key_func, reverse=self._sort_reverse)

    # ── Seçim ───────────────────────────────────────────────

    def _secili_asama(self) -> Optional[Asama]:
        sel = self.tbl_asamalar.selection()
        if not sel:
            return None
        try:
            asama_id = int(sel[0])
        except (ValueError, TypeError):
            return None
        return next((a for a in self.asamalar if a.id == asama_id), None)

    def _update_detay(self):
        asama = self._secili_asama()
        if not asama:
            self.lbl_detay.config(text="Aşama seçin...")
            return

        text = f"{asama.tam_ad}\n{asama.aciklama or 'Açıklama yok'}\n\n"
        text += f"Sorumlu: {asama.sorumlu or 'Belirtilmemiş'}\n"
        text += f"Tahmini Süre: {asama.tahmini_saat} saat"

        if asama.gecikme_gun > 0:
            text += f"\n⚠️ {asama.gecikme_gun} gün gecikme!"

        self.lbl_detay.config(text=text)

    # ── Buton Aksiyonları ───────────────────────────────────

    def _yeni_asama(self):
        dialog = AsamaDuzenleDialog(self.winfo_toplevel())
        yeni_asama = dialog.get_asama()
        if not yeni_asama:
            return

        if self.asamalar:
            max_sira = max(a.sira_no for a in self.asamalar)
            yeni_asama.sira_no = max_sira + 10
        else:
            yeni_asama.sira_no = 10
        yeni_asama.id = max([a.id for a in self.asamalar], default=0) + 1

        self.asamalar.append(yeni_asama)
        if self.proje:
            self.proje.asamalar = self.asamalar
        self._refresh_tree()
        self._refresh_table()
        self._kaydet_veritabani()

    def _duzenle_asama(self):
        asama = self._secili_asama()
        if not asama:
            messagebox.showwarning("Uyarı", "Lütfen bir aşama seçin!", parent=self)
            return

        dialog = AsamaDuzenleDialog(self.winfo_toplevel(), asama)
        guncel = dialog.get_asama()
        if not guncel:
            return

        for i, a in enumerate(self.asamalar):
            if a.id == guncel.id:
                self.asamalar[i] = guncel
                break

        self._refresh_tree()
        self._refresh_table()
        self._kaydet_veritabani()

    def _sil_asama(self):
        asama = self._secili_asama()
        if not asama:
            return

        cevap = messagebox.askyesno("Onay", f"'{asama.ad}' aşamasını silmek istediğinize emin misiniz?", parent=self)
        if not cevap:
            return

        self.asamalar = [a for a in self.asamalar if a.id != asama.id]
        if self.proje:
            self.proje.asamalar = self.asamalar
        self._refresh_tree()
        self._refresh_table()
        self._kaydet_veritabani()

    def _hizli_ekle(self, asama_data):
        yeni = Asama(
            ad=asama_data["ad"],
            kategori=asama_data["kategori"],
            sira_no=asama_data["sira_no"],
        )
        yeni.id = max([a.id for a in self.asamalar], default=0) + 1
        self.asamalar.append(yeni)
        if self.proje:
            self.proje.asamalar = self.asamalar
        self._refresh_tree()
        self._refresh_table()
        self._kaydet_veritabani()

    def _varsayilan_yukle(self):
        cevap = messagebox.askyesno(
            "Varsayılan Aşamalar",
            "Mevcut aşamalar silinecek ve varsayılan aşamalar yüklenecek. Emin misiniz?",
            parent=self,
        )
        if not cevap:
            return

        self.asamalar = []
        for i, data in enumerate(DEFAULT_PROJE_ASAMALARI):
            self.asamalar.append(Asama(
                id=i + 1,
                ad=data["ad"],
                kategori=data["kategori"],
                sira_no=data["sira_no"],
            ))
        if self.proje:
            self.proje.asamalar = self.asamalar
        self._refresh_tree()
        self._refresh_table()
        self._kaydet_veritabani()

    def _yeniden_sirala(self):
        sirali = sorted(self.asamalar, key=lambda a: (a.kategori_sirasi, a.sira_no))
        for i, asama in enumerate(sirali):
            asama.sira_no = (i + 1) * 10
        self.asamalar = sirali
        if self.proje:
            self.proje.asamalar = self.asamalar
        self._refresh_tree()
        self._refresh_table()
        self._kaydet_veritabani()

    def _durum_degistir(self, yeni_durum: str):
        asama = self._secili_asama()
        if not asama:
            return

        asama.durum = yeni_durum
        if yeni_durum == "tamamlandi":
            asama.yuzde_tamamlama = 100
            asama.gercek_bitis = date.today()
        elif yeni_durum == "devam_ediyor":
            asama.gercek_baslangic = date.today()
            asama.yuzde_tamamlama = max(1, asama.yuzde_tamamlama)

        self._refresh_table()
        self._kaydet_veritabani()

    def _show_context_menu(self, event):
        row = self.tbl_asamalar.identify_row(event.y)
        if row:
            self.tbl_asamalar.selection_set(row)
            self._context_menu.post(event.x_root, event.y_root)

    def _kaydet_veritabani(self):
        """Veritabanına kaydet.
        DUS-02: Bu ekran şu an görsel/demo modda çalışmaktadır.
        Gerçek kaydetme için her aşamanın ilgili üretim formundan
        (cnc_form, membran_form, paketleme_form vb.) işlenmesi gerekir.
        Buradan kaydetme eklenmek istenirse OrderWorkflowService kullanılmalıdır.
        """
        if self.db_manager:
            try:
                logger.info(
                    "Aşama yönetimi: kaydetme bu ekrandan desteklenmiyor. "
                    "İlgili üretim formunu kullanın. Proje: %s",
                    self.proje.id if self.proje else "Yok"
                )
            except Exception as e:
                logger.error("Kaydetme hatası: %s", e)
                messagebox.showerror("Hata", f"Kaydedilemedi: {e}", parent=self)


# ============================================================
# STANDALONE TEST
# ============================================================

if __name__ == "__main__":
    root = tk.Tk()
    root.title("Aşama Yönetimi - Test")
    root.geometry("1000x600")

    test_proje = Proje(
        id=1,
        proje_kodu="TEST-001",
        proje_adi="Test Projesi",
        musteri_adi="Test Müşteri",
    )

    for i, data in enumerate(DEFAULT_PROJE_ASAMALARI[:8]):
        test_proje.asamalar.append(Asama(
            id=i + 1,
            ad=data["ad"],
            kategori=data["kategori"],
            sira_no=data["sira_no"],
            durum="beklemede",
        ))

    widget = AsamaYonetimWidget(root)
    widget.pack(fill="both", expand=True)
    widget.set_proje(test_proje)

    root.mainloop()
