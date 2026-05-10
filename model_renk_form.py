# ui/model_renk_form.py
# MDS CRM — Kapak Fiyatları ve Renk Yönetimi
# MODELLER tablosu: model adı + 10 fiyat sütunu
# RENKLER  tablosu: renk adları

import tkinter as tk
from tkinter import ttk, messagebox, simpledialog, filedialog
import logging

logger = logging.getLogger(__name__)


# ── Fiyat sütun tanımları (MODELLER tablosu) ────────────────────────────────
FIYAT_KOLONLARI = [
    # (DB kolon, Ekran adı,            genişlik)
    ("Alan3",  "Normal Fiyat",          110),
    ("Alan4",  "RSM Fiyat",             110),
    ("Alan5",  "Soft Fiyat",            110),
    ("Alan6",  "UltraSoft Fiyat",       120),
    ("Alan7",  "HG Fiyat",              110),
    ("Alan8",  "CAM %",                  80),
    ("Alan9",  "CAM2 %",                 80),
    ("Alan10", "CAM4 %",                 80),
    ("Alan11", "CAM6 %",                 80),
    ("Alan12", "CAM8 %",                 80),
    ("Alan13", "CAM10 %",                80),
]

MODEL_COLS = [("Alan1", "Model Adı", 160)] + FIYAT_KOLONLARI


class ModelRenkForm(tk.Toplevel):
    """
    İki sekmeli form:
      • Kapak Fiyatları  — MODELLER tablosu (Alan1…Alan13)
      • Renkler          — RENKLER tablosu (RENKADI)
    """

    def __init__(self, parent, db_manager):
        super().__init__(parent)
        try:
            self.withdraw()
        except Exception:
            pass
        self.db = db_manager
        self.title("Kapak Fiyatları ve Renk Yönetimi")
        self.configure(bg="#1e2a35")
        self.resizable(True, True)
        try:
            self.state("zoomed")
        except Exception as e:
            logger.debug("Zoomed state hatası: %s", e)
            self.geometry(f"{self.winfo_screenwidth()}x{self.winfo_screenheight()}+0+0")
        self.minsize(1000, 600)

        self._mds_close_button_installed = True  # Kendi Kapat butonu var
        self._build_ui()
        self.after(80, self._load_modeller)
        self.after(140, self._load_renkler)
        logger.info("ModelRenkForm açıldı")

    # ════════════════════════════════════════════════════════════════
    # ANA UI
    # ════════════════════════════════════════════════════════════════
    def _build_ui(self):
        # ── Başlık ──────────────────────────────────────────────────
        hdr = tk.Frame(self, bg="#17202a", height=56)
        hdr.pack(fill="x")
        hdr.pack_propagate(False)
        tk.Label(
            hdr,
            text="💎  KAPAK FİYATLARI VE RENK YÖNETİMİ",
            font=("Segoe UI", 14, "bold"),
            fg="#3498db", bg="#17202a"
        ).pack(side="left", padx=18, pady=12)
        tk.Button(
            hdr, text="✖ Kapat",
            font=("Segoe UI", 9, "bold"), bg="#c0392b", fg="white",
            relief="flat", padx=14, pady=5, cursor="hand2",
            command=self.destroy
        ).pack(side="right", padx=14, pady=10)

        # ── Notebook ────────────────────────────────────────────────
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("Dark.TNotebook",
                         background="#1e2a35", tabmargins=[2, 4, 0, 0])
        style.configure("Dark.TNotebook.Tab",
                         background="#2c3e50", foreground="#bdc3c7",
                         font=("Segoe UI", 10, "bold"),
                         padding=[20, 8])
        style.map("Dark.TNotebook.Tab",
                  background=[("selected", "#3498db")],
                  foreground=[("selected", "white")])

        self._nb = ttk.Notebook(self, style="Dark.TNotebook")
        self._nb.pack(fill="both", expand=True, padx=10, pady=(6, 10))
        nb = self._nb

        self.tab_model  = ttk.Frame(nb)
        self.tab_renk   = ttk.Frame(nb)
        self.tab_excel  = ttk.Frame(nb)
        nb.add(self.tab_model, text="🏷  Kapak Fiyatları (MODELLER)")
        nb.add(self.tab_renk,  text="🎨  Renk Listesi (RENKLER)")
        nb.add(self.tab_excel, text="📥  Excel Yükle")

        self._build_model_tab(self.tab_model)
        self._build_renk_tab(self.tab_renk)
        self._build_excel_tab(self.tab_excel)

    # ════════════════════════════════════════════════════════════════
    # SEKME 1 — MODELLER / KAPAK FİYATLARI
    # ════════════════════════════════════════════════════════════════
    def _build_model_tab(self, tab):
        tab.configure(style="TFrame")

        # Araç çubuğu
        toolbar = tk.Frame(tab, bg="#2c3e50", pady=6)
        toolbar.pack(fill="x")

        tk.Label(
            toolbar, text="🔍 Ara:",
            font=("Segoe UI", 9), fg="#bdc3c7", bg="#2c3e50"
        ).pack(side="left", padx=(12, 4))
        self.var_model_ara = tk.StringVar()
        ara_ent = tk.Entry(toolbar, textvariable=self.var_model_ara,
                           font=("Segoe UI", 10), width=24,
                           bg="#34495e", fg="white", insertbackground="white",
                           relief="flat", bd=0)
        ara_ent.pack(side="left", ipady=4, padx=(0, 10))
        self.var_model_ara.trace_add("write", lambda *_: self._filtrele_modeller())

        for text, bg, cmd in [
            ("➕ Yeni Model",      "#27ae60", self._yeni_model),
            ("✏ Düzenle",         "#2980b9", self._duzenle_model),
            ("🗑 Sil",             "#c0392b", self._sil_model),
            ("🔄 Yenile",          "#7f8c8d", self._load_modeller),
        ]:
            tk.Button(
                toolbar, text=text,
                font=("Segoe UI", 9, "bold"), bg=bg, fg="white",
                relief="flat", padx=12, pady=4, cursor="hand2",
                command=cmd
            ).pack(side="left", padx=4)

        # Excel butonları
        tk.Frame(toolbar, bg="#3d5166", width=2).pack(side="left", fill="y", padx=8, pady=4)
        tk.Button(
            toolbar, text="📥 Excel'den Yükle",
            font=("Segoe UI", 9, "bold"), bg="#8e44ad", fg="white",
            relief="flat", padx=12, pady=4, cursor="hand2",
            command=self._excel_yukle
        ).pack(side="left", padx=2)
        tk.Button(
            toolbar, text="📋 Şablon İndir",
            font=("Segoe UI", 9, "bold"), bg="#16a085", fg="white",
            relief="flat", padx=12, pady=4, cursor="hand2",
            command=self._sablon_indir
        ).pack(side="left", padx=2)
        tk.Button(
            toolbar, text="📊 Excel'e Aktar",
            font=("Segoe UI", 9, "bold"), bg="#d35400", fg="white",
            relief="flat", padx=12, pady=4, cursor="hand2",
            command=self._excel_aktar_modeller
        ).pack(side="left", padx=2)

        self.lbl_model_sayac = tk.Label(
            toolbar, text="",
            font=("Segoe UI", 9), fg="#bdc3c7", bg="#2c3e50"
        )
        self.lbl_model_sayac.pack(side="right", padx=14)

        # Treeview
        tree_fr = tk.Frame(tab, bg="#1e2a35")
        tree_fr.pack(fill="both", expand=True, padx=8, pady=(4, 8))

        cols = [c[0] for c in MODEL_COLS]
        self.tree_model = ttk.Treeview(tree_fr, columns=cols,
                                        show="headings", height=22)

        vsb = ttk.Scrollbar(tree_fr, orient="vertical",
                             command=self.tree_model.yview)
        hsb = ttk.Scrollbar(tree_fr, orient="horizontal",
                             command=self.tree_model.xview)
        self.tree_model.configure(yscrollcommand=vsb.set,
                                   xscrollcommand=hsb.set)
        vsb.pack(side="right", fill="y")
        hsb.pack(side="bottom", fill="x")
        self.tree_model.pack(fill="both", expand=True)

        # Stil
        style2 = ttk.Style()
        style2.configure("Treeview",
                          background="#2c3e50", foreground="white",
                          fieldbackground="#2c3e50", rowheight=26)
        style2.configure("Treeview.Heading",
                          background="#17202a", foreground="#3498db",
                          font=("Segoe UI", 9, "bold"))
        style2.map("Treeview",
                   background=[("selected", "#1a6fa0")])

        for db_col, label, w in MODEL_COLS:
            self.tree_model.heading(db_col, text=label,
                                     command=lambda c=db_col: self._sort_model(c))
            self.tree_model.column(db_col, width=w, anchor="w" if db_col == "Alan1" else "e",
                                    minwidth=50)

        self.tree_model.tag_configure("tek",  background="#2c3e50")
        self.tree_model.tag_configure("cift", background="#253545")

        self.tree_model.bind("<Double-1>", lambda e: self._duzenle_model())

        self._model_tum_satirlar = []   # filtre için önbellek

    def _load_modeller(self):
        for item in self.tree_model.get_children():
            self.tree_model.delete(item)
        try:
            conn = self.db.get_sql_conn()
            cur  = conn.cursor()
            cur.execute("""
                SELECT Alan1, Alan3, Alan4, Alan5, Alan6, Alan7,
                       Alan8, Alan9, Alan10, Alan11, Alan12, Alan13
                FROM MODELLER
                ORDER BY Alan1
            """)
            rows = cur.fetchall()
            cur.close()
            self._model_tum_satirlar = rows
            self._modeller_tree_doldur(rows)
            logger.info("ModelRenkForm: %d model yüklendi", len(rows))
        except Exception as e:
            logger.exception("Modeller yüklenemedi")
            messagebox.showerror("Hata", f"Modeller yüklenemedi:\n{e}", parent=self)

    def _modeller_tree_doldur(self, rows):
        for item in self.tree_model.get_children():
            self.tree_model.delete(item)
        for i, row in enumerate(rows):
            vals = []
            for j, (db_col, _, _) in enumerate(MODEL_COLS):
                v = row[j]
                if j == 0:
                    vals.append(str(v or ""))
                else:
                    try:
                        vals.append(f"{float(v):.2f}" if v is not None else "")
                    except Exception:
                        vals.append(str(v or ""))
            tag = "tek" if i % 2 == 0 else "cift"
            self.tree_model.insert("", "end", iid=str(row[0]),
                                    values=vals, tags=(tag,))
        self.lbl_model_sayac.config(text=f"{len(rows)} model")

    def _filtrele_modeller(self):
        ara = self.var_model_ara.get().strip().lower()
        if not ara:
            self._modeller_tree_doldur(self._model_tum_satirlar)
            return
        filtre = [r for r in self._model_tum_satirlar
                  if ara in str(r[0] or "").lower()]
        self._modeller_tree_doldur(filtre)

    def _sort_model(self, col):
        """Sütun başlığına tıklayınca sırala."""
        idx = [c[0] for c in MODEL_COLS].index(col)
        try:
            self._model_tum_satirlar.sort(
                key=lambda r: float(r[idx] or 0) if idx > 0 else str(r[idx] or "").lower()
            )
        except Exception as e:
            logger.debug("Model sıralama hatası: %s", e)
        self._modeller_tree_doldur(self._model_tum_satirlar)

    # ── Model Düzenleme Diyaloğu ────────────────────────────────────
    def _duzenle_model(self, event=None):
        sel = self.tree_model.selection()
        if not sel:
            messagebox.showwarning("Uyarı", "Düzenlenecek bir model seçin.", parent=self)
            return
        model_adi = sel[0]
        vals = self.tree_model.item(model_adi, "values")
        self._model_dialog(model_adi, vals)

    def _yeni_model(self):
        self._model_dialog(None, [""] * len(MODEL_COLS))

    def _model_dialog(self, model_adi_eski, vals):
        """Model ekle / düzenle diyaloğu."""
        dlg = tk.Toplevel(self)
        dlg.title("Model Düzenle" if model_adi_eski else "Yeni Model Ekle")
        dlg.configure(bg="#1e2a35")
        dlg.resizable(False, False)
        dlg.grab_set()
        dlg.geometry("480x620")
        dlg.geometry(f"+{self.winfo_x()+80}+{self.winfo_y()+40}")

        tk.Label(
            dlg,
            text="MODEL ADI VE FİYATLARI",
            font=("Segoe UI", 11, "bold"), fg="#3498db", bg="#1e2a35"
        ).pack(pady=(16, 8))

        form_fr = tk.Frame(dlg, bg="#2c3e50", padx=20, pady=16)
        form_fr.pack(fill="x", padx=16)

        entries = {}
        for i, (db_col, label, _) in enumerate(MODEL_COLS):
            row_fr = tk.Frame(form_fr, bg="#2c3e50")
            row_fr.pack(fill="x", pady=3)
            tk.Label(
                row_fr, text=label + ":",
                font=("Segoe UI", 9), fg="#bdc3c7", bg="#2c3e50",
                width=16, anchor="e"
            ).pack(side="left")
            ent = tk.Entry(
                row_fr, font=("Segoe UI", 10),
                bg="#34495e", fg="white", insertbackground="white",
                relief="flat", bd=0, width=18
            )
            ent.pack(side="left", ipady=4, padx=(8, 0))
            ent.insert(0, vals[i] if vals[i] is not None else "")
            entries[db_col] = ent

            # Model adı → readonly ise eski düzenleme
            if db_col == "Alan1":
                tk.Frame(row_fr, bg="#3498db", height=1).pack(
                    fill="x", side="bottom")

            # Küçük ayraç başlıkları
            if db_col == "Alan8":
                tk.Label(
                    form_fr,
                    text="── CAM ÖZELLİK YÜZDELERİ (%) ──",
                    font=("Segoe UI", 8, "bold"), fg="#f39c12", bg="#2c3e50"
                ).pack(anchor="w", pady=(6, 0))

        # Butonlar
        btn_fr = tk.Frame(dlg, bg="#1e2a35")
        btn_fr.pack(pady=16)

        def _kaydet():
            model_yeni = entries["Alan1"].get().strip()
            if not model_yeni:
                messagebox.showwarning("Uyarı", "Model adı boş olamaz.", parent=dlg)
                return

            fiyatlar = {}
            for db_col, _, _ in FIYAT_KOLONLARI:
                v = entries[db_col].get().strip()
                if v == "":
                    fiyatlar[db_col] = None
                else:
                    try:
                        fiyatlar[db_col] = float(v.replace(",", "."))
                    except ValueError:
                        messagebox.showerror(
                            "Hata",
                            f"'{db_col}' için geçersiz değer: {v}",
                            parent=dlg
                        )
                        return

            try:
                conn = self.db.get_sql_conn()
                cur  = None
                cur  = conn.cursor()
                try:
                    if model_adi_eski:
                        # Güncelle
                        set_parts = ["Alan1 = ?"] + [f"[{c}] = ?" for c in fiyatlar]
                        params = [model_yeni] + list(fiyatlar.values()) + [model_adi_eski]
                        cur.execute(
                            f"UPDATE MODELLER SET {', '.join(set_parts)} WHERE Alan1 = ?",
                            params
                        )
                        msg = f"'{model_yeni}' güncellendi."
                    else:
                        # Ekle
                        all_cols = ["Alan1"] + list(fiyatlar.keys())
                        all_vals = [model_yeni] + list(fiyatlar.values())
                        ph = ",".join(["?"] * len(all_vals))
                        cur.execute(
                            f"INSERT INTO MODELLER ({','.join(all_cols)}) VALUES ({ph})",
                            all_vals
                        )
                        msg = f"'{model_yeni}' eklendi."
                    conn.commit()
                finally:
                    cur.close()
                messagebox.showinfo("✅", msg, parent=dlg)
                logger.info("Model kaydedildi: %s", model_yeni)
                dlg.destroy()
                self._load_modeller()

                # PriceCalculator önbelleğini yenile
                self._reload_price_cache()

            except Exception as e:
                logger.exception("Model kaydetme hatası")
                messagebox.showerror("Hata", f"Kaydedilemedi:\n{e}", parent=dlg)

        tk.Button(
            btn_fr, text="💾 Kaydet",
            font=("Segoe UI", 10, "bold"), bg="#27ae60", fg="white",
            relief="flat", padx=20, pady=6, cursor="hand2",
            command=_kaydet
        ).pack(side="left", padx=8)
        tk.Button(
            btn_fr, text="İptal",
            font=("Segoe UI", 9), bg="#7f8c8d", fg="white",
            relief="flat", padx=16, pady=6, cursor="hand2",
            command=dlg.destroy
        ).pack(side="left", padx=8)

    def _sil_model(self):
        sel = self.tree_model.selection()
        if not sel:
            messagebox.showwarning("Uyarı", "Silinecek bir model seçin.", parent=self)
            return
        model_adi = sel[0]
        if not messagebox.askyesno(
            "Onay",
            f"'{model_adi}' modeli silinsin mi?\nBu işlem geri alınamaz.",
            parent=self
        ):
            return
        try:
            conn = self.db.get_sql_conn()
            cur  = None
            cur  = conn.cursor()
            try:
                cur.execute("DELETE FROM MODELLER WHERE Alan1 = ?", (model_adi,))
                conn.commit()
            finally:
                cur.close()
            messagebox.showinfo("✅", f"'{model_adi}' silindi.", parent=self)
            logger.info("Model silindi: %s", model_adi)
            self._load_modeller()
            self._reload_price_cache()
        except Exception as e:
            logger.exception("Model silinemedi")
            messagebox.showerror("Hata", f"Silinemedi:\n{e}", parent=self)

    def _reload_price_cache(self):
        """Açık sipariş formlarındaki PriceCalculator önbelleğini yenile."""
        try:
            w = self.master
            while w:
                if hasattr(w, "form_manager"):
                    sf = w.form_manager.active_forms.get("siparis")
                    if sf and hasattr(sf, "price_calculator"):
                        sf.price_calculator.reload_cache()
                        logger.info("PriceCalculator önbelleği yenilendi.")
                    break
                w = getattr(w, "master", None)
        except Exception as e:
            logger.debug("PriceCalculator yenilenemedi: %s", e)

    # ════════════════════════════════════════════════════════════════
    # SEKME 2 — RENKLER
    # ════════════════════════════════════════════════════════════════
    def _build_renk_tab(self, tab):
        # Araç çubuğu
        toolbar = tk.Frame(tab, bg="#2c3e50", pady=6)
        toolbar.pack(fill="x")

        tk.Label(
            toolbar, text="🔍 Ara:",
            font=("Segoe UI", 9), fg="#bdc3c7", bg="#2c3e50"
        ).pack(side="left", padx=(12, 4))
        self.var_renk_ara = tk.StringVar()
        ara_ent = tk.Entry(
            toolbar, textvariable=self.var_renk_ara,
            font=("Segoe UI", 10), width=24,
            bg="#34495e", fg="white", insertbackground="white",
            relief="flat", bd=0
        )
        ara_ent.pack(side="left", ipady=4, padx=(0, 10))
        self.var_renk_ara.trace_add("write", lambda *_: self._filtrele_renkler())

        for text, bg, cmd in [
            ("➕ Yeni Renk",  "#27ae60", self._yeni_renk),
            ("✏ Yeniden Adlandır", "#2980b9", self._yeniden_adlandir_renk),
            ("🗑 Sil",        "#c0392b", self._sil_renk),
            ("🔄 Yenile",     "#7f8c8d", self._load_renkler),
        ]:
            tk.Button(
                toolbar, text=text,
                font=("Segoe UI", 9, "bold"), bg=bg, fg="white",
                relief="flat", padx=12, pady=4, cursor="hand2",
                command=cmd
            ).pack(side="left", padx=4)

        # Excel butonları
        tk.Frame(toolbar, bg="#3d5166", width=2).pack(side="left", fill="y", padx=8, pady=4)
        tk.Button(
            toolbar, text="📥 Excel'den Yükle",
            font=("Segoe UI", 9, "bold"), bg="#8e44ad", fg="white",
            relief="flat", padx=12, pady=4, cursor="hand2",
            command=self._excel_yukle
        ).pack(side="left", padx=2)
        tk.Button(
            toolbar, text="📋 Şablon İndir",
            font=("Segoe UI", 9, "bold"), bg="#16a085", fg="white",
            relief="flat", padx=12, pady=4, cursor="hand2",
            command=self._sablon_indir
        ).pack(side="left", padx=2)

        self.lbl_renk_sayac = tk.Label(
            toolbar, text="",
            font=("Segoe UI", 9), fg="#bdc3c7", bg="#2c3e50"
        )
        self.lbl_renk_sayac.pack(side="right", padx=14)

        # İki panel: sol liste, sağ bilgi
        body = tk.Frame(tab, bg="#1e2a35")
        body.pack(fill="both", expand=True, padx=8, pady=(4, 8))

        # Listbox + scrollbar
        list_fr = tk.Frame(body, bg="#1e2a35")
        list_fr.pack(side="left", fill="both", expand=True)

        vsb = tk.Scrollbar(list_fr, orient="vertical")
        vsb.pack(side="right", fill="y")

        self.lb_renk = tk.Listbox(
            list_fr,
            font=("Segoe UI", 10),
            bg="#2c3e50", fg="white",
            selectbackground="#1a6fa0", selectforeground="white",
            activestyle="none", bd=0, highlightthickness=0,
            yscrollcommand=vsb.set
        )
        self.lb_renk.pack(fill="both", expand=True)
        vsb.config(command=self.lb_renk.yview)

        self.lb_renk.bind("<Double-1>", lambda e: self._yeniden_adlandir_renk())

        # Sağ bilgi paneli
        info_fr = tk.Frame(body, bg="#2c3e50", width=240, padx=16, pady=16)
        info_fr.pack(side="right", fill="y", padx=(8, 0))
        info_fr.pack_propagate(False)

        tk.Label(
            info_fr,
            text="Renk Bilgisi",
            font=("Segoe UI", 11, "bold"), fg="#3498db", bg="#2c3e50"
        ).pack(anchor="w", pady=(0, 12))

        tk.Label(
            info_fr,
            text=(
                "Renkler sipariş formunda\n"
                "ve stok takipte kullanılır.\n\n"
                "HG ile başlayanlar:\n  High Gloss PVC\n\n"
                "RSM ile başlayanlar:\n  RSM serisi\n\n"
                "SOFT ile başlayanlar:\n  Soft serisi\n\n"
                "Yeni renk eklenince\nstok kartı otomatik\noluşturulabilir."
            ),
            font=("Segoe UI", 9), fg="#bdc3c7", bg="#2c3e50",
            justify="left"
        ).pack(anchor="w")

        # Stok kartı oluştur butonu
        tk.Button(
            info_fr,
            text="📦 Stok Kartı Oluştur",
            font=("Segoe UI", 9, "bold"), bg="#16a085", fg="white",
            relief="flat", padx=10, pady=5, cursor="hand2",
            command=self._stok_karti_olustur
        ).pack(fill="x", pady=(16, 4))

        self._renk_tum_liste = []

    def _load_renkler(self):
        self.lb_renk.delete(0, tk.END)
        try:
            conn = self.db.get_sql_conn()
            cur  = conn.cursor()
            cur.execute("SELECT RENKADI FROM RENKLER ORDER BY RENKADI")
            rows = cur.fetchall()
            cur.close()
            self._renk_tum_liste = [r[0] for r in rows if r[0]]
            for renk in self._renk_tum_liste:
                self.lb_renk.insert(tk.END, renk)
            self.lbl_renk_sayac.config(text=f"{len(self._renk_tum_liste)} renk")
            logger.info("ModelRenkForm: %d renk yüklendi", len(self._renk_tum_liste))
        except Exception as e:
            logger.exception("Renkler yüklenemedi")
            messagebox.showerror("Hata", f"Renkler yüklenemedi:\n{e}", parent=self)

    def _filtrele_renkler(self):
        ara = self.var_renk_ara.get().strip().lower()
        self.lb_renk.delete(0, tk.END)
        for renk in self._renk_tum_liste:
            if ara in renk.lower():
                self.lb_renk.insert(tk.END, renk)

    def _secili_renk(self):
        sel = self.lb_renk.curselection()
        if not sel:
            return None
        return self.lb_renk.get(sel[0])

    def _yeni_renk(self):
        renk = simpledialog.askstring(
            "Yeni Renk",
            "Renk adını girin (örn: HG-123, SOFT-456):",
            parent=self
        )
        if not renk:
            return
        renk = renk.strip()
        if not renk:
            return
        try:
            conn = self.db.get_sql_conn()
            cur  = conn.cursor()
            try:
                # Zaten var mı?
                cur.execute("SELECT COUNT(*) FROM RENKLER WHERE UPPER(RENKADI) = UPPER(?)", (renk,))
                if cur.fetchone()[0] > 0:
                    cur.close()
                    messagebox.showwarning("Uyarı", f"'{renk}' zaten mevcut.", parent=self)
                    return
                cur.execute("INSERT INTO RENKLER (RENKADI) VALUES (?)", (renk,))
                conn.commit()
            finally:
                cur.close()
            messagebox.showinfo("✅", f"'{renk}' eklendi.", parent=self)
            logger.info("Renk eklendi: %s", renk)
            self._load_renkler()
        except Exception as e:
            logger.exception("Renk eklenemedi")
            messagebox.showerror("Hata", f"Eklenemedi:\n{e}", parent=self)

    def _yeniden_adlandir_renk(self):
        renk_eski = self._secili_renk()
        if not renk_eski:
            messagebox.showwarning("Uyarı", "Yeniden adlandırılacak bir renk seçin.", parent=self)
            return
        renk_yeni = simpledialog.askstring(
            "Yeniden Adlandır",
            "Yeni renk adını girin:",
            initialvalue=renk_eski,
            parent=self
        )
        if not renk_yeni or renk_yeni.strip() == renk_eski:
            return
        renk_yeni = renk_yeni.strip()
        try:
            conn = self.db.get_sql_conn()
            cur  = None
            cur  = conn.cursor()
            try:
                cur.execute(
                    "UPDATE RENKLER SET RENKADI = ? WHERE RENKADI = ?",
                    (renk_yeni, renk_eski)
                )
                conn.commit()
            finally:
                cur.close()
            messagebox.showinfo("✅", f"'{renk_eski}' → '{renk_yeni}' olarak güncellendi.", parent=self)
            logger.info("Renk yeniden adlandırıldı: %s → %s", renk_eski, renk_yeni)
            self._load_renkler()
        except Exception as e:
            logger.exception("Renk güncellenemedi")
            messagebox.showerror("Hata", f"Güncellenemedi:\n{e}", parent=self)

    def _sil_renk(self):
        renk = self._secili_renk()
        if not renk:
            messagebox.showwarning("Uyarı", "Silinecek bir renk seçin.", parent=self)
            return
        if not messagebox.askyesno(
            "Onay",
            f"'{renk}' rengi silinsin mi?\nBu işlem geri alınamaz.",
            parent=self
        ):
            return
        try:
            conn = self.db.get_sql_conn()
            cur  = None
            cur  = conn.cursor()
            try:
                cur.execute("DELETE FROM RENKLER WHERE RENKADI = ?", (renk,))
                conn.commit()
            finally:
                cur.close()
            messagebox.showinfo("✅", f"'{renk}' silindi.", parent=self)
            logger.info("Renk silindi: %s", renk)
            self._load_renkler()
        except Exception as e:
            logger.exception("Renk silinemedi")
            messagebox.showerror("Hata", f"Silinemedi:\n{e}", parent=self)

    def _stok_karti_olustur(self):
        """RENKLER tablosundaki renkleri STOK_KART'a senkronize et."""
        try:
            from core.stock_manager import StockManager
            sm = StockManager(self.db)
            eklenen = sm.sync_renk_to_stok_kart()
            if eklenen == 0:
                messagebox.showinfo(
                    "Bilgi",
                    "Tüm renkler zaten stok kartında mevcut.\nEklenecek yeni kayıt bulunamadı.",
                    parent=self
                )
            else:
                messagebox.showinfo(
                    "✅",
                    f"{eklenen} yeni stok kartı oluşturuldu.",
                    parent=self
                )
            logger.info("Stok kartı sync: %d yeni", eklenen)
        except Exception as e:
            logger.exception("Stok kartı oluşturulamadı")
            messagebox.showerror("Hata", f"Stok kartı oluşturulamadı:\n{e}", parent=self)

    # ════════════════════════════════════════════════════════════════
    # SEKME 3 — EXCEL YÜKLE
    # ════════════════════════════════════════════════════════════════

    def _build_excel_tab(self, tab):
        """3. sekme: FiyatRenkExcelImportFrame gömülü."""
        try:
            from ui.fiyat_renk_excel_import import FiyatRenkExcelImportFrame
            def _done():
                self._load_modeller()
                self._load_renkler()
                self._price_cache_yenile()
            self._excel_import_frame = FiyatRenkExcelImportFrame(
                tab, self.db, on_done_callback=_done
            )
            self._excel_import_frame.pack(fill="both", expand=True)
        except Exception as e:
            logger.exception("Excel sekme oluşturulamadı")
            tk.Label(tab, text=f"Excel modülü yüklenemedi:\n{e}",
                     fg="red", bg="#1e2a35", font=("Segoe UI", 10)).pack(pady=40)

    # ════════════════════════════════════════════════════════════════
    # EXCEL ENTEGRASYONU
    # ════════════════════════════════════════════════════════════════

    def _sablon_indir(self):
        """Mevcut veriyle dolu Excel şablonu indir."""
        try:
            from ui.fiyat_renk_excel_import import excel_sablon_indir
            excel_sablon_indir(parent_widget=self, db_manager=self.db)
        except Exception as e:
            logger.exception("Şablon indirme hatası")
            messagebox.showerror("Hata", f"Şablon oluşturulamadı:\n{e}", parent=self)

    def _excel_yukle(self):
        """Excel Yükle sekmesine geç."""
        try:
            self._nb.select(self.tab_excel)
        except Exception as e:
            logger.exception("Excel sekmeye geçiş hatası")
            messagebox.showerror("Hata", f"Excel sekmesi açılamadı:\n{e}", parent=self)

    def _excel_aktar_modeller(self):
        """Mevcut MODELLER tablosunu Excel'e aktar."""
        try:
            import openpyxl
            from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
            from openpyxl.utils import get_column_letter
        except ImportError:
            messagebox.showerror("Hata", "openpyxl kurulu değil.\npip install openpyxl", parent=self)
            return

        path = filedialog.asksaveasfilename(
            parent=self,
            title="Modelleri Dışa Aktar",
            defaultextension=".xlsx",
            initialfile="MODELLER_export.xlsx",
            filetypes=[("Excel", "*.xlsx"), ("Tümü", "*.*")],
        )
        if not path:
            return

        import os
        wb  = openpyxl.Workbook()
        ws  = wb.active
        ws.title = "Kapak Fiyatları"

        HDR_FILL = PatternFill("solid", fgColor="1F3864")
        HDR_FONT = Font(color="FFFFFF", bold=True, size=10)
        THIN     = Side(style="thin", color="AAAAAA")
        BORDER   = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
        CENTER   = Alignment(horizontal="center", vertical="center")
        EVEN     = PatternFill("solid", fgColor="EBF3FF")
        ODD      = PatternFill("solid", fgColor="FFFFFF")

        headers = [h for _, h, _ in MODEL_COLS]
        widths  = [w for _, _, w in MODEL_COLS]
        for ci, (hdr, w) in enumerate(zip(headers, widths), start=1):
            c = ws.cell(row=1, column=ci, value=hdr)
            c.fill = HDR_FILL; c.font = HDR_FONT
            c.alignment = CENTER; c.border = BORDER
            ws.column_dimensions[get_column_letter(ci)].width = max(w // 7, 10)
        ws.row_dimensions[1].height = 22
        ws.freeze_panes = "A2"

        for ri, row_vals in enumerate(self._model_tum_satirlar, start=2):
            fill = EVEN if ri % 2 == 0 else ODD
            for ci, val in enumerate(row_vals, start=1):
                c = ws.cell(row=ri, column=ci,
                             value=val if val is not None else "")
                c.fill = fill; c.border = BORDER
                c.alignment = Alignment(
                    horizontal="left" if ci == 1 else "right",
                    vertical="center"
                )
            ws.row_dimensions[ri].height = 17

        ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{len(self._model_tum_satirlar)+1}"
        wb.save(path)

        if messagebox.askyesno("Başarılı",
                                f"Dışa aktarıldı:\n{path}\n\nAçmak ister misiniz?",
                                parent=self):
            try:
                os.startfile(path)
            except Exception as e:
                logger.debug("Dosya açılamadı: %s", e)

    def _price_cache_yenile(self):
        """PriceCalculator önbelleğini sıfırla."""
        try:
            from core.price_calculator import PriceCalculator
            PriceCalculator._instance_cache = None
        except Exception as e:
            logger.debug("PriceCalculator önbellek sıfırlama hatası: %s", e)

