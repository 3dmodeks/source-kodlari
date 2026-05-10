# ui/yetki_form.py
# ============================================================
# MDS CRM — Kullanıcı Yetki Yönetimi (Admin)
# Ofis kullanıcılarına hangi form/bölüm görünsün seçimi
# ============================================================

import tkinter as tk
from tkinter import ttk, messagebox
import logging

logger = logging.getLogger(__name__)

BG  = "white"
FG  = "black"
HDR = "#1e2a35"

# ── Ofis kullanıcısının görebileceği tüm menü öğeleri ───────
# (anahtar, grup, ekran adı)
FORM_IZINLERI = [
    # --- SİPARİŞ GRUBU ---
    ("siparis_takip",  "📄 SİPARİŞ",  "📊  Sipariş Durum Takibi"),
    ("yeni_siparis",   "📄 SİPARİŞ",  "📄  Yeni Sipariş"),
    ("siparis_ozet",   "📄 SİPARİŞ",  "📊  Sipariş Özeti"),
    ("teklif",         "📄 SİPARİŞ",  "📋  Teklif"),
    ("siparis_durum",  "📄 SİPARİŞ",  "🔄  Sipariş Durum"),
    ("teslime_hazir",  "📄 SİPARİŞ",  "🚚  Teslime Hazır"),
    ("stok",           "📄 SİPARİŞ",  "📦  Stok Takip"),
    # --- ÜRETİM GRUBU ---
    ("cnc",            "⚙ ÜRETİM",   "⚙   CNC Kesim"),
    ("etiket",         "⚙ ÜRETİM",   "🏷   Etiket / Palet"),
    ("membran",        "⚙ ÜRETİM",   "🔧   Membran"),
    ("paketleme",      "⚙ ÜRETİM",   "📦   Paketleme"),
    # --- RAPORLAR ---
    ("gunluk",         "📈 RAPORLAR", "📅  Günlük Rapor"),
    ("smart_dash",     "📈 RAPORLAR", "📈  Smart Dashboard"),
    ("grafik_dash",    "📈 RAPORLAR", "📊  Grafik Dashboard"),
]

# Admin her şeyi görür; bu set ofis için varsayılan (tümü açık)
VARSAYILAN_YETKI = {f[0] for f in FORM_IZINLERI}


class YetkiForm(tk.Toplevel):
    """
    Admin paneli — ofis kullanıcıları için form yetkilendirme.
    Sol: kullanıcı listesi | Sağ: checkbox matrisi
    """

    def __init__(self, parent, db_manager):
        super().__init__(parent)
        try:
            self.withdraw()
            self._mds_flash_hidden = True
        except Exception:
            self._mds_flash_hidden = False
        self.db = db_manager
        self.title("🔒  Kullanıcı Yetki Yönetimi")
        self.configure(bg=BG)
        self.resizable(True, True)
        try:
            self.state("zoomed")
        except Exception:
            self.geometry("1100x700+0+0")
        self.minsize(900, 550)

        self._kullanicilar = []   # [(id, kullanici, ad_soyad, rol, yetki_str), ...]
        self._secili_id    = None
        self._chk_vars     = {}   # form_key → BooleanVar

        self._mds_close_button_installed = True  # Kendi Kapat butonu var
        self._build_ui()
        self.after(60, self._load_kullanicilar)
        self.after(120, self._yetki_paneli_guncelle)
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


    # ──────────────────────────────────────────────────────────
    # UI
    # ──────────────────────────────────────────────────────────
    def _build_ui(self):
        # Başlık
        hdr = tk.Frame(self, bg=HDR, height=56)
        hdr.pack(fill="x")
        hdr.pack_propagate(False)
        tk.Label(hdr, text="🔒  KULLANICI YETKİ YÖNETİMİ",
                 font=("Segoe UI", 14, "bold"), fg="white", bg=HDR
                 ).pack(side="left", padx=18, pady=12)
        tk.Button(hdr, text="✖ Kapat",
                  font=("Segoe UI", 9, "bold"), bg="#c62828", fg="white",
                  relief="flat", padx=14, pady=5, cursor="hand2",
                  command=self.destroy
                  ).pack(side="right", padx=14, pady=10)

        # Bilgi
        info = tk.Frame(self, bg="#e8f5e9", pady=4)
        info.pack(fill="x", padx=10, pady=(4, 0))
        tk.Label(info,
                 text="Sol listeden kullanıcı seçin → sağda hangi menüleri göreceğini işaretleyin → 💾 Kaydet.",
                 font=("Segoe UI", 9), fg="#1b5e20", bg="#e8f5e9", anchor="w"
                 ).pack(side="left", padx=10)

        # Ana gövde — 2 panel
        body = tk.Frame(self, bg=BG)
        body.pack(fill="both", expand=True, padx=10, pady=8)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)

        # ── Sol: kullanıcı listesi ──────────────────────────
        left = tk.Frame(body, bg=BG, relief="solid", bd=1)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 6))

        tk.Label(left, text="👥  KULLANICILAR", font=("Segoe UI", 10, "bold"),
                 bg="#e0e0e0", fg=FG, anchor="w"
                 ).pack(fill="x", ipady=6, padx=4)

        self.lst_frame = tk.Frame(left, bg=BG)
        self.lst_frame.pack(fill="both", expand=True)

        cols = ("kullanici", "ad_soyad", "rol")
        self.tree_usr = ttk.Treeview(self.lst_frame, columns=cols,
                                      show="headings", height=20,
                                      selectmode="browse")
        self.tree_usr.heading("kullanici", text="Kullanıcı")
        self.tree_usr.heading("ad_soyad",  text="Ad Soyad")
        self.tree_usr.heading("rol",       text="Rol")
        self.tree_usr.column("kullanici", width=100, anchor="w")
        self.tree_usr.column("ad_soyad",  width=130, anchor="w")
        self.tree_usr.column("rol",       width=80,  anchor="center")

        vsb = ttk.Scrollbar(self.lst_frame, orient="vertical",
                             command=self.tree_usr.yview)
        self.tree_usr.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        self.tree_usr.pack(fill="both", expand=True)

        # Renk etiketleri
        ROL_RENKLER = {
            "admin":     ("#fce4ec", "#c62828"),
            "ofis":      ("#e3f2fd", "#1565c0"),
            "cnc":       ("#e8f5e9", "#2e7d32"),
            "etiket":    ("#f3e5f5", "#6a1b9a"),
            "membran":   ("#fff3e0", "#e65100"),
            "paketleme": ("#e0f2f1", "#004d40"),
        }
        for rol, (bg_c, fg_c) in ROL_RENKLER.items():
            self.tree_usr.tag_configure(rol, background=bg_c, foreground=fg_c)

        self.tree_usr.bind("<<TreeviewSelect>>", self._on_usr_sec)

        # ── Sağ: yetki paneli ──────────────────────────────
        right = tk.Frame(body, bg=BG, relief="solid", bd=1)
        right.grid(row=0, column=1, sticky="nsew")

        self.lbl_usr_baslik = tk.Label(
            right, text="← Soldan bir kullanıcı seçin",
            font=("Segoe UI", 11, "bold"), bg="#e0e0e0", fg="#546e7a",
            anchor="w"
        )
        self.lbl_usr_baslik.pack(fill="x", ipady=6, padx=4)

        # Araç çubuğu
        toolbar = tk.Frame(right, bg="#f5f5f5", pady=4)
        toolbar.pack(fill="x")

        def _btn(t, bg, cmd):
            return tk.Button(toolbar, text=t, font=("Segoe UI", 9, "bold"),
                             bg=bg, fg="white", relief="flat",
                             padx=10, pady=4, cursor="hand2", command=cmd)

        _btn("✅  Tümüne İzin Ver",  "#2e7d32", self._tumu_ac  ).pack(side="left", padx=4)
        _btn("🚫  Tümünü Kapat",    "#c62828", self._tumu_kapat).pack(side="left", padx=4)

        self.lbl_durum = tk.Label(toolbar, text="", font=("Segoe UI", 9),
                                   fg="#1565c0", bg="#f5f5f5")
        self.lbl_durum.pack(side="right", padx=10)

        # Checkbox bölgesi — kaydırılabilir canvas
        chk_outer = tk.Frame(right, bg=BG)
        chk_outer.pack(fill="both", expand=True, padx=8, pady=6)

        canvas = tk.Canvas(chk_outer, bg=BG, highlightthickness=0)
        vsb2   = ttk.Scrollbar(chk_outer, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=vsb2.set)
        vsb2.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)

        self.chk_inner = tk.Frame(canvas, bg=BG)
        cwin = canvas.create_window((0, 0), window=self.chk_inner, anchor="nw")
        canvas.bind("<Configure>", lambda e: canvas.itemconfig(cwin, width=e.width))
        self.chk_inner.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        def _on_mousewheel(e):
            try:
                if canvas.winfo_exists():
                    canvas.yview_scroll(-1 * (e.delta // 120), "units")
            except Exception:
                pass

        canvas.bind_all("<MouseWheel>", _on_mousewheel)

        def _unbind_mousewheel(event=None):
            try:
                canvas.unbind_all("<MouseWheel>")
            except Exception:
                pass

        self.bind("<Destroy>", _unbind_mousewheel)

        # Checkboxları oluştur (gruplar halinde)
        self._chk_vars = {}
        current_grup = None
        row = 0
        for key, grup, ad in FORM_IZINLERI:
            if grup != current_grup:
                current_grup = grup
                tk.Label(self.chk_inner, text=f"  {grup}",
                         font=("Segoe UI", 10, "bold"), fg="#1565c0",
                         bg="#e3f2fd", anchor="w"
                         ).grid(row=row, column=0, columnspan=2,
                                sticky="ew", pady=(10, 2), padx=4, ipady=4)
                row += 1

            var = tk.BooleanVar(value=False)
            self._chk_vars[key] = var
            chk = tk.Checkbutton(
                self.chk_inner, text=ad,
                variable=var,
                font=("Segoe UI", 10), fg=FG, bg=BG,
                activebackground="#f0f0f0",
                selectcolor=BG,
                anchor="w",
            )
            chk.grid(row=row, column=0, sticky="w", padx=20, pady=2)
            # Açıklama etiketi — sağ sütun
            aciklama = self._aciklama(key)
            tk.Label(self.chk_inner, text=aciklama,
                     font=("Segoe UI", 8), fg="#757575", bg=BG, anchor="w"
                     ).grid(row=row, column=1, sticky="w", padx=8)
            row += 1

        # Alt butonlar
        alt = tk.Frame(right, bg="#f5f5f5", pady=6)
        alt.pack(fill="x")
        tk.Button(alt, text="💾  Kaydet",
                  font=("Segoe UI", 11, "bold"), bg="#1565c0", fg="white",
                  relief="flat", padx=20, pady=6, cursor="hand2",
                  command=self._kaydet
                  ).pack(side="left", padx=10)
        tk.Button(alt, text="↩  Sıfırla",
                  font=("Segoe UI", 9), bg="#546e7a", fg="white",
                  relief="flat", padx=12, pady=6, cursor="hand2",
                  command=self._yetki_paneli_guncelle
                  ).pack(side="left", padx=4)

    @staticmethod
    def _aciklama(key: str) -> str:
        aciklamalar = {
            "siparis_takip":  "Tüm siparişlerin aşama/durum takibi",
            "yeni_siparis":   "Yeni sipariş girişi ve düzenleme",
            "siparis_ozet":   "Sipariş özet tablosu ve raporlama",
            "teklif":         "Müşteriye teklif oluşturma",
            "siparis_durum":  "Sipariş durum güncelleme",
            "teslime_hazir":  "Teslime hazır sipariş listesi",
            "stok":           "Stok takip ve ürün listesi",
            "cnc":            "CNC kesim operasyon formu",
            "etiket":         "Etiket / Palet operasyon formu",
            "membran":        "Membran baskı operasyon formu",
            "paketleme":      "Paketleme operasyon formu",
            "gunluk":         "Günlük üretim / sevkiyat raporu",
            "smart_dash":     "Yönetim analitik panosu",
            "grafik_dash":    "Üretim akışı bar grafik paneli",
        }
        return aciklamalar.get(key, "")

    # ──────────────────────────────────────────────────────────
    # VERİ
    # ──────────────────────────────────────────────────────────
    def _load_kullanicilar(self):
        for item in self.tree_usr.get_children():
            self.tree_usr.delete(item)
        self._kullanicilar = []

        try:
            conn = self.db.get_sql_conn()
            cur  = conn.cursor()
            # YETKI kolonu yoksa boş string döner
            try:
                cur.execute("""
                    SELECT ID, KULLANICI, ISNULL(AD_SOYAD,''), ROL,
                           ISNULL(YETKI,'')
                    FROM KULLANICILAR
                    ORDER BY ROL, KULLANICI
                """)
            except Exception as e:
                logger.debug("YETKI kolonu sorgusu hatası (fallback): %s", e)
                # YETKI kolonu henüz eklenmemişse
                cur.execute("""
                    SELECT ID, KULLANICI, ISNULL(AD_SOYAD,''), ROL,
                           '' AS YETKI
                    FROM KULLANICILAR
                    ORDER BY ROL, KULLANICI
                """)
            rows = cur.fetchall()
            cur.close()

            for (uid, kul, ad, rol, yetki) in rows:
                self._kullanicilar.append((uid, kul, ad, rol, yetki or ""))
                self.tree_usr.insert(
                    "", "end", iid=str(uid),
                    values=(kul, ad, rol),
                    tags=(rol,)
                )
        except Exception as e:
            logger.exception("Kullanıcı listesi yüklenemedi")
            messagebox.showerror("Hata", f"Kullanıcılar yüklenemedi:\n{e}", parent=self)

    def _on_usr_sec(self, event=None):
        sel = self.tree_usr.selection()
        if not sel:
            return
        uid = int(sel[0])
        self._secili_id = uid
        row = next((r for r in self._kullanicilar if r[0] == uid), None)
        if row:
            _, kul, ad, rol, yetki = row
            self.lbl_usr_baslik.config(
                text=f"  👤  {ad or kul}  —  {kul}  |  ROL: {rol.upper()}",
                bg="#e3f2fd", fg="#1565c0"
            )
            self._yetki_paneli_guncelle(yetki, rol)

    def _yetki_paneli_guncelle(self, yetki_str: str = None, rol: str = None):
        """Checkbox'ları mevcut yetki durumuna göre güncelle."""
        if yetki_str is None and self._secili_id:
            row = next((r for r in self._kullanicilar if r[0] == self._secili_id), None)
            yetki_str = row[4] if row else ""
            rol       = row[3] if row else None

        if rol == "admin":
            # Admin her şeyi görür — tümü işaretli, devre dışı
            for key, var in self._chk_vars.items():
                var.set(True)
            self.lbl_durum.config(
                text="Admin kullanıcısı — tüm yetkiler otomatik açık",
                fg="#c62828"
            )
            return

        if not yetki_str or yetki_str.strip() == "":
            # Boş = varsayılan (tümü açık)
            izinler = VARSAYILAN_YETKI
        else:
            izinler = {k.strip() for k in yetki_str.split(",") if k.strip()}

        for key, var in self._chk_vars.items():
            var.set(key in izinler)

        self.lbl_durum.config(
            text=f"{len(izinler)} alan yetkili",
            fg="#1565c0"
        )

    def _tumu_ac(self):
        for var in self._chk_vars.values():
            var.set(True)

    def _tumu_kapat(self):
        for var in self._chk_vars.values():
            var.set(False)

    # ──────────────────────────────────────────────────────────
    # KAYDET
    # ──────────────────────────────────────────────────────────
    def _kaydet(self):
        if not self._secili_id:
            messagebox.showwarning("Uyarı", "Lütfen önce bir kullanıcı seçin.", parent=self)
            return

        row = next((r for r in self._kullanicilar if r[0] == self._secili_id), None)
        if row and row[3] == "admin":
            messagebox.showinfo("Bilgi",
                "Admin kullanıcısının yetkileri değiştirilemez — her zaman tam erişimi vardır.",
                parent=self)
            return

        secili = [key for key, var in self._chk_vars.items() if var.get()]
        yetki_str = ",".join(secili)

        try:
            conn = self.db.get_sql_conn()
            cur  = None
            cur  = conn.cursor()
            try:
                # YETKI kolonu yoksa ekle
                try:
                    cur.execute(
                        "UPDATE KULLANICILAR SET YETKI=? WHERE ID=?",
                        (yetki_str, self._secili_id)
                    )
                except Exception as e:
                    logger.debug("YETKI güncelleme hatası (sütun ekleniyor): %s", e)
                    # Kolon eksikse oluştur, sonra tekrar dene
                    conn2 = self.db.get_sql_conn()
                    cur2  = None
                    cur2  = conn2.cursor()
                    try:
                        cur2.execute(
                            "ALTER TABLE KULLANICILAR ADD YETKI NVARCHAR(500) NULL"
                        )
                        conn2.commit()
                    finally:
                        cur2.close()
                    cur.execute(
                        "UPDATE KULLANICILAR SET YETKI=? WHERE ID=?",
                        (yetki_str, self._secili_id)
                    )

                conn.commit()
            finally:
                cur.close()

            # Bellekteki listeyi güncelle
            self._kullanicilar = [
                (r[0], r[1], r[2], r[3], yetki_str) if r[0] == self._secili_id else r
                for r in self._kullanicilar
            ]

            ad = row[2] or row[1]
            self.lbl_durum.config(
                text=f"✅ {ad} — {len(secili)} yetki kaydedildi",
                fg="#2e7d32"
            )
            logger.info("Yetki kaydedildi: id=%s yetki=%s", self._secili_id, yetki_str)

        except Exception as e:
            logger.exception("Yetki kaydetme hatası")
            messagebox.showerror("Hata", f"Kaydedilemedi:\n{e}", parent=self)
