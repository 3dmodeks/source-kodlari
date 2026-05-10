# ui/kullanici_form.py — v3 (BUG-03 Düzeltildi)
# DÜZELTME: _hash_sifre artık login_form.py'den import ediliyor.
# login_form config'e göre pbkdf2_sha256 veya sha256 kullanır;
# kullanici_form da aynı fonksiyonu kullanarak tutarlılık sağlar.

import os
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import logging

try:
    from PIL import Image, ImageTk, ImageOps, ImageDraw
    PIL_OK = True
except Exception:
    PIL_OK = False

logger = logging.getLogger(__name__)

# BUG-03 FIX: login_form ile aynı hash fonksiyonu — config'e göre pbkdf2 veya sha256
try:
    from core.security import hash_password as _hash_sifre
except ImportError:
    # Fallback: güvenlik modülü import edilemezse sha256 kullan (eski davranış)
    import hashlib
    def _hash_sifre(sifre: str) -> str:
        return hashlib.sha256((sifre or "").strip().encode("utf-8")).hexdigest()

ROLLER = ["admin", "ofis", "cnc", "etiket", "membran", "paketleme"]
ROL_RENK = {
    "admin":     "#c0392b", "ofis":      "#2980b9", "cnc":       "#27ae60",
    "etiket":    "#8e44ad", "membran":   "#d35400", "paketleme": "#16a085",
}


class KullaniciForm(tk.Toplevel):
    # FormManager'ın ekstra kapat düğmesi eklemesini engelle
    _mds_has_own_close = True

    def __init__(self, parent, db_manager):
        super().__init__(parent)
        try:
            self.withdraw()
        except Exception:
            pass
        self.db = db_manager
        self.title("Kullanıcı Yönetimi — Admin")
        self.resizable(True, True)
        try:
            self.state("zoomed")
        except Exception as e:
            logger.debug("Zoomed state hatası: %s", e)
            self.geometry(f"{self.winfo_screenwidth()}x{self.winfo_screenheight()}+0+0")
        self.minsize(800, 500)
        self.configure(bg="#1e2a35")
        self.grab_set()
        self._secili_id = None
        self._avatar_path = ""
        self._avatar_img = None
        self._avatar_column_checked = False
        self._build()
        self.after(60, self._listele)

    def _build(self):
        hdr = tk.Frame(self, bg="#17202a", pady=10)
        hdr.pack(fill="x")
        tk.Label(hdr, text="👥  KULLANICI YÖNETİMİ", font=("Segoe UI", 14, "bold"),
                 fg="#3498db", bg="#17202a").pack(side="left", padx=16)
        # Tek kapat butonu — header sağında
        tk.Button(hdr, text="✕ Kapat", font=("Segoe UI", 9, "bold"),
                  bg="#7f8c8d", fg="white", relief="flat", padx=12, pady=4,
                  cursor="hand2", command=self.destroy).pack(side="right", padx=10)
        tk.Button(hdr, text="＋ Yeni Kullanıcı", font=("Segoe UI", 9, "bold"),
                  bg="#27ae60", fg="white", relief="flat", padx=12, pady=4,
                  cursor="hand2", command=self._yeni).pack(side="right", padx=(0, 4))

        body = tk.Frame(self, bg="#1e2a35")
        body.pack(fill="both", expand=True, padx=12, pady=8)

        # Liste
        left = tk.Frame(body, bg="#1e2a35")
        left.pack(side="left", fill="both", expand=True)

        cols = ("ID", "Kullanıcı", "Ad Soyad", "Rol", "Durum", "Son Giriş")
        self.tree = ttk.Treeview(left, columns=cols, show="headings",
                                  selectmode="browse", height=18)
        widths = [40, 110, 160, 90, 70, 130]
        for col, w in zip(cols, widths):
            self.tree.heading(col, text=col)
            self.tree.column(col, width=w, anchor="center" if col in ("ID", "Durum") else "w")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)

        style = ttk.Style()
        style.configure("Treeview", background="#2c3e50", foreground="white",
                         fieldbackground="#2c3e50", rowheight=26)
        style.configure("Treeview.Heading", background="#17202a", foreground="#3498db",
                         font=("Segoe UI", 9, "bold"))
        style.map("Treeview", background=[("selected", "#1a6fa0")])

        # Form
        right = tk.Frame(body, bg="#2c3e50", width=270, padx=16, pady=16)
        right.pack(side="right", fill="y", padx=(10, 0))
        right.pack_propagate(False)

        # Avatar göstergesi (üstte ortalanmış)
        av_frame = tk.Frame(right, bg="#2c3e50")
        av_frame.pack(fill="x", pady=(0, 8))
        self._av_canvas = tk.Canvas(av_frame, width=64, height=64,
                                     bg="#34495e", highlightthickness=2,
                                     highlightbackground="#3498db")
        self._av_canvas.pack(pady=(0, 4))
        self._draw_avatar_placeholder()
        self.lbl_rol_badge = tk.Label(av_frame, text="", font=("Segoe UI", 9, "bold"),
                                       bg="#2c3e50", fg="#bdc3c7")
        self.lbl_rol_badge.pack()

        av_btn_row = tk.Frame(av_frame, bg="#2c3e50")
        av_btn_row.pack(pady=(6, 0))
        tk.Button(av_btn_row, text="Resim Seç", font=("Segoe UI", 8, "bold"),
                  bg="#2980b9", fg="white", relief="flat", padx=8, pady=3,
                  cursor="hand2", command=self._pick_avatar).pack(side="left", padx=(0, 4))
        tk.Button(av_btn_row, text="Kaldır", font=("Segoe UI", 8, "bold"),
                  bg="#7f8c8d", fg="white", relief="flat", padx=8, pady=3,
                  cursor="hand2", command=self._remove_avatar).pack(side="left")

        tk.Label(right, text="Kullanıcı Bilgileri", font=("Segoe UI", 11, "bold"),
                 fg="#3498db", bg="#2c3e50").pack(anchor="w", pady=(0, 10))

        def lbl(t):
            tk.Label(right, text=t, font=("Segoe UI", 9), fg="#bdc3c7",
                     bg="#2c3e50", anchor="w").pack(fill="x")

        def ent(var, show=None):
            kw = {"show": show} if show else {}
            e = tk.Entry(right, textvariable=var, font=("Segoe UI", 10),
                         bg="#34495e", fg="white", insertbackground="white",
                         relief="flat", bd=0, **kw)
            e.pack(fill="x", ipady=5, pady=(2, 10))
            tk.Frame(right, bg="#3498db", height=1).pack(fill="x", pady=(0, 6))
            return e

        self.var_kullanici = tk.StringVar()
        self.var_ad_soyad  = tk.StringVar()
        self.var_sifre     = tk.StringVar()
        self.var_rol       = tk.StringVar(value="ofis")
        self.var_aktif     = tk.BooleanVar(value=True)

        lbl("Kullanıcı Adı:")
        ent(self.var_kullanici)
        lbl("Ad Soyad:")
        ent(self.var_ad_soyad)
        lbl("Şifre (boş = değiştirme):")
        ent(self.var_sifre, show="●")

        lbl("Rol:")
        ttk.Combobox(right, textvariable=self.var_rol, values=ROLLER,
                     state="readonly", font=("Segoe UI", 10)
                     ).pack(fill="x", pady=(2, 10))

        tk.Checkbutton(right, text="Aktif", variable=self.var_aktif,
                       bg="#2c3e50", fg="white", selectcolor="#34495e",
                       activebackground="#2c3e50", font=("Segoe UI", 9)
                       ).pack(anchor="w", pady=(0, 14))

        # Kaydet ve Sil yan yana
        btn_row = tk.Frame(right, bg="#2c3e50")
        btn_row.pack(fill="x", pady=(0, 6))
        tk.Button(btn_row, text="💾 Kaydet", font=("Segoe UI", 10, "bold"),
                  bg="#27ae60", fg="white", relief="flat", pady=8,
                  cursor="hand2", command=self._kaydet).pack(side="left", fill="x", expand=True, padx=(0, 4))
        tk.Button(btn_row, text="🗑 Sil", font=("Segoe UI", 10, "bold"),
                  bg="#c0392b", fg="white", relief="flat", pady=8,
                  cursor="hand2", command=self._sil).pack(side="left", fill="x", expand=True)

        self.lbl_rol_renk = tk.Label(right, text="", bg="#2c3e50",
                                      font=("Segoe UI", 9, "bold"))
        self.lbl_rol_renk.pack(pady=(8, 0))
        self.var_rol.trace_add("write", self._rol_renk_guncelle)

        # Güvenlik notu
        tk.Label(right, text="🔒 Şifreler login_form ile aynı yöntemle saklanır",
                 font=("Segoe UI", 7), fg="#4a6741", bg="#2c3e50").pack(pady=(8, 0))

    def _listele(self):
        for row in self.tree.get_children():
            self.tree.delete(row)
        try:
            conn = self.db.get_sql_conn()
            cur = conn.cursor()
            # BUG FIX: Cursor try-finally ile kapatılıyor (cursor leak düzeltildi)
            try:
                cur.execute("""
                    SELECT ID, KULLANICI, AD_SOYAD, ROL, AKTIF,
                           CONVERT(VARCHAR(16), SON_GIRIS, 120)
                    FROM KULLANICILAR ORDER BY ROL, KULLANICI
                """)
                for row in cur.fetchall():
                    kid, kadi, adsoyad, rol, aktif, son = row
                    durum = "✅ Aktif" if aktif else "❌ Pasif"
                    tag = rol if rol in ROL_RENK else "diger"
                    self.tree.insert("", "end", iid=str(kid),
                                      values=(kid, kadi, adsoyad, rol, durum, son or "-"),
                                      tags=(tag,))
            finally:
                cur.close()
            for rol, renk in ROL_RENK.items():
                self.tree.tag_configure(rol, foreground=renk)
        except Exception as e:
            messagebox.showerror("Hata", f"Kullanıcılar yüklenemedi:\n{e}", parent=self)

    def _on_select(self, event):
        sel = self.tree.selection()
        if not sel:
            return
        vals = self.tree.item(sel[0])["values"]
        self._secili_id = int(sel[0])
        self.var_kullanici.set(vals[1])
        self.var_ad_soyad.set(vals[2])
        self.var_rol.set(vals[3])
        self.var_sifre.set("")          # Şifreyi asla gösterme
        self.var_aktif.set("Aktif" in vals[4])
        self._load_selected_avatar()

    def _kaydet(self):
        kadi    = self.var_kullanici.get().strip()
        adsoyad = self.var_ad_soyad.get().strip()
        sifre   = self.var_sifre.get().strip()
        rol     = self.var_rol.get()
        aktif   = 1 if self.var_aktif.get() else 0

        if not kadi or not adsoyad or not rol:
            messagebox.showwarning("Uyarı", "Kullanıcı adı, ad soyad ve rol zorunlu.", parent=self)
            return

        try:
            conn = self.db.get_sql_conn()
            cur = conn.cursor()
            # BUG FIX: Cursor try-finally ile kapatılıyor (cursor leak düzeltildi)
            try:
                self._ensure_avatar_column(cur, conn)
                if self._secili_id is None:
                    # ── YENİ KULLANICI ───────────────────────────────────────
                    if not sifre:
                        messagebox.showwarning("Uyarı", "Yeni kullanıcı için şifre giriniz.", parent=self)
                        return
                    # DÜZELTME: SHA-256 hash ile kaydet
                    sifre_hash = _hash_sifre(sifre)
                    cur.execute("""
                        INSERT INTO KULLANICILAR (KULLANICI, SIFRE, AD_SOYAD, ROL, AKTIF, PROFIL_RESIM_YOLU)
                        VALUES (?, ?, ?, ?, ?, ?)
                    """, (kadi, sifre_hash, adsoyad, rol, aktif, self._avatar_path or None))
                    messagebox.showinfo("✅", f"'{kadi}' kullanıcısı oluşturuldu.", parent=self)
                else:
                    # ── GÜNCELLE ─────────────────────────────────────────────
                    if sifre:
                        # DÜZELTME: Şifre değiştiriliyorsa hash'le
                        sifre_hash = _hash_sifre(sifre)
                        cur.execute("""
                            UPDATE KULLANICILAR
                            SET KULLANICI=?, SIFRE=?, AD_SOYAD=?, ROL=?, AKTIF=?, PROFIL_RESIM_YOLU=?
                            WHERE ID=?
                        """, (kadi, sifre_hash, adsoyad, rol, aktif, self._avatar_path or None, self._secili_id))
                    else:
                        cur.execute("""
                            UPDATE KULLANICILAR
                            SET KULLANICI=?, AD_SOYAD=?, ROL=?, AKTIF=?, PROFIL_RESIM_YOLU=?
                            WHERE ID=?
                        """, (kadi, adsoyad, rol, aktif, self._avatar_path or None, self._secili_id))
                    messagebox.showinfo("✅", f"'{kadi}' güncellendi.", parent=self)
                conn.commit()
            finally:
                cur.close()
            self._temizle()
            self._listele()
        except Exception as e:
            messagebox.showerror("Hata", f"Kayıt hatası:\n{e}", parent=self)

    def _sil(self):
        if self._secili_id is None:
            messagebox.showwarning("Uyarı", "Önce bir kullanıcı seçin.", parent=self)
            return
        kadi = self.var_kullanici.get()
        if kadi == "admin":
            messagebox.showwarning("Uyarı", "Admin kullanıcısı silinemez.", parent=self)
            return
        if not messagebox.askyesno("Sil", f"'{kadi}' silinsin mi?", parent=self):
            return
        try:
            conn = self.db.get_sql_conn()
            # BUG FIX: Cursor oluşturulup try-finally ile kapatılıyor (cursor leak düzeltildi)
            cur = conn.cursor()
            try:
                cur.execute("DELETE FROM KULLANICILAR WHERE ID=?", (self._secili_id,))
                conn.commit()
            finally:
                cur.close()
            self._temizle()
            self._listele()
        except Exception as e:
            messagebox.showerror("Hata", str(e), parent=self)

    def _yeni(self):
        self._temizle()

    def _temizle(self):
        self._secili_id = None
        self.var_kullanici.set("")
        self.var_ad_soyad.set("")
        self.var_sifre.set("")
        self.var_rol.set("ofis")
        self.var_aktif.set(True)
        self._avatar_path = ""
        self._avatar_img = None
        self._draw_avatar_placeholder()
        self.tree.selection_remove(*self.tree.selection())

    def _rol_renk_guncelle(self, *args):
        rol = self.var_rol.get()
        renk = ROL_RENK.get(rol, "#bdc3c7")
        etiket = {"admin": "👑 YÖNETİCİ", "ofis": "🖥 OFİS", "cnc": "⚙ CNC",
                  "etiket": "🏷 ETİKET", "membran": "🔧 MEMBRAN", "paketleme": "📦 PAKETLEME"}
        self.lbl_rol_renk.config(text=etiket.get(rol, rol), fg=renk)
        # Avatar çerçeve rengini de güncelle
        try:
            self._av_canvas.config(highlightbackground=renk)
            self.lbl_rol_badge.config(text=etiket.get(rol, rol), fg=renk)
        except Exception:
            pass

    def _ensure_avatar_column(self, cur, conn):
        if self._avatar_column_checked:
            return
        cur.execute(
            "SELECT COUNT(*) FROM INFORMATION_SCHEMA.COLUMNS "
            "WHERE TABLE_NAME='KULLANICILAR' AND COLUMN_NAME='PROFIL_RESIM_YOLU'"
        )
        if not cur.fetchone()[0]:
            cur.execute("ALTER TABLE KULLANICILAR ADD PROFIL_RESIM_YOLU NVARCHAR(255) NULL")
            conn.commit()
        self._avatar_column_checked = True

    def _draw_avatar_placeholder(self):
        self._av_canvas.delete("all")
        self._av_canvas.create_rectangle(0, 0, 64, 64, fill="#34495e", outline="")
        self._av_canvas.create_text(32, 26, text="👤", font=("Segoe UI", 24), fill="#bdc3c7")
        self._av_canvas.create_text(32, 50, text="Foto", font=("Segoe UI", 8, "bold"), fill="#7f8c8d")

    def _render_avatar_preview(self, path: str):
        if not path or not os.path.isfile(path):
            self._avatar_img = None
            self._draw_avatar_placeholder()
            return
        if not PIL_OK:
            self._draw_avatar_placeholder()
            return
        try:
            img = Image.open(path).convert("RGBA")
            img = ImageOps.fit(img, (64, 64), method=Image.LANCZOS)
            mask = Image.new("L", (64, 64), 0)
            mask_draw = ImageDraw.Draw(mask)
            mask_draw.ellipse([1, 1, 63, 63], fill=255)
            img.putalpha(mask)

            framed = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
            framed.paste(img, (0, 0), img)
            self._avatar_img = ImageTk.PhotoImage(framed)
            self._av_canvas.delete("all")
            self._av_canvas.create_image(32, 32, image=self._avatar_img)
        except Exception as e:
            logger.debug("Avatar önizleme hatası: %s", e)
            self._avatar_img = None
            self._draw_avatar_placeholder()

    def _pick_avatar(self):
        path = filedialog.askopenfilename(
            parent=self,
            title="Profil Resmi Seç",
            filetypes=[("Resim", "*.png *.jpg *.jpeg *.bmp *.gif *.webp"), ("Tümü", "*.*")],
        )
        if not path or not os.path.isfile(path):
            return
        self._avatar_path = path
        self._render_avatar_preview(path)

    def _remove_avatar(self):
        self._avatar_path = ""
        self._avatar_img = None
        self._draw_avatar_placeholder()

    def _load_selected_avatar(self):
        if self._secili_id is None:
            self._remove_avatar()
            return
        cur = None
        try:
            conn = self.db.get_sql_conn()
            cur = conn.cursor()
            self._ensure_avatar_column(cur, conn)
            cur.execute(
                "SELECT ISNULL(PROFIL_RESIM_YOLU,'') FROM KULLANICILAR WHERE ID=?",
                (self._secili_id,),
            )
            row = cur.fetchone()
            self._avatar_path = str(row[0] or "").strip() if row else ""
            self._render_avatar_preview(self._avatar_path)
        except Exception as e:
            logger.debug("Kullanıcı avatar yükleme hatası: %s", e)
            self._avatar_path = ""
            self._draw_avatar_placeholder()
        finally:
            if cur:
                try:
                    cur.close()
                except Exception:
                    pass
