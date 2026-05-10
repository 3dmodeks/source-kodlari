# ui/user_avatar_mixin.py
# MDS CRM — Ortak Header + Avatar Mixin
#
# TÜM OPERATÖR FORMLARI için aynı dizayn:
#
#  ┌────────────────────────────────────────────────────────┐
#  │ MODEKS           ⚙ FORM BAŞLIĞI        [✖  KAPAT]     │
#  │ 21.03.2026 09:47   Alt başlık          ┌────────────┐  │
#  │                                        │  Avatar    │  │
#  │                                        │  88 x 100  │  │
#  │                                        └────────────┘  │
#  │                                        Ad Soyad        │
#  │                                        ROL             │
#  ├────────── accent çizgisi ──────────────────────────────┤
#
# Kullanım (form _build_ui içinde, self.pack()'tan hemen sonra):
#   self.build_unified_header(
#       bg="#1a252f",
#       title="⚙  CNC OPERATÖRÜ",
#       subtitle="Kesim Takip",
#       accent_color="#3498db",
#   )

import tkinter as tk
from tkinter import filedialog
import logging
import os
from ui.i18n import personal_greeting

try:
    from PIL import Image, ImageTk, ImageOps, ImageDraw, ImageFont
    PIL_OK = True
except ImportError:
    PIL_OK = False

logger = logging.getLogger(__name__)

AVATAR_W = 88
AVATAR_H = 100
LOGO_STANDARD_H = 52

_LOGO_PATHS = [
    r"C:\MDSABLON_BG\LOGO\logo.png",
    r"C:\MDSABLON_BG\LOGO\logo.jpg",
    r"C:\MDSABLON_BG\LOGO\LOGO.png",
    r"C:\MDSABLON_BG\LOGO\LOGO.ico",
]


class UserAvatarMixin:
    _av_img_ref  = None
    _av_lbl      = None
    _av_name_lbl = None
    _av_role_lbl = None
    _greeting_lbl = None
    _av_img_path = ""
    _logo_ref    = None

    # ════════════════════════════════════════════════════════
    # ANA API
    # ════════════════════════════════════════════════════════
    def build_unified_header(
        self,
        bg: str           = "#1a252f",
        title: str        = "Form",
        subtitle: str     = "",
        accent_color: str = "#3498db",
        logout_bg: str    = "#c0392b",
    ):
        """
        Formu sol-logo / orta-başlık / sağ-kapat+avatar şeklinde kurar.
        Döndürür: hdr frame
        """
        hdr = tk.Frame(self, bg=bg)
        hdr.pack(fill="x")

        # ── SOL: Logo ────────────────────────────────────────
        left = tk.Frame(hdr, bg=bg)
        left.pack(side="left", padx=(14, 0), pady=8)

        self._logo_ref = None
        self._load_logo_into(left, bg)

        # ── ORTA: Form başlığı ───────────────────────────────
        mid = tk.Frame(hdr, bg=bg)
        mid.pack(side="left", padx=(20, 0))
        tk.Label(
            mid, text=title,
            font=("Segoe UI", 17, "bold"), fg="white", bg=bg, anchor="w"
        ).pack(anchor="w")
        if subtitle:
            tk.Label(
                mid, text=subtitle,
                font=("Segoe UI", 9), fg="#95a5a6", bg=bg, anchor="w"
            ).pack(anchor="w")
        self._greeting_lbl = tk.Label(
            mid,
            text=self._get_personal_greeting(),
            font=("Segoe UI", 14, "bold"),
            fg="#60a5fa",
            bg=bg,
            anchor="w",
        )
        self._greeting_lbl.pack(anchor="w", pady=(3, 0))

        # ── SAĞ: Kapat butonu + Avatar bloğu ────────────────
        right = tk.Frame(hdr, bg=bg)
        right.pack(side="right", padx=(0, 14), pady=(8, 8))

        # KAPAT — sağ üst
        if getattr(self, "on_logout", None):
            tk.Button(
                right,
                text="✖  Kapat",
                font=("Segoe UI", 9, "bold"),
                bg=logout_bg, fg="white",
                activebackground="#922b21",
                relief="flat", padx=14, pady=5,
                cursor="hand2",
                command=self._logout_safe,
            ).pack(anchor="e")

        # Avatar bloğu — kapat butonunun hemen altı
        self._build_avatar_block(right, bg)

        # ── Alt accent çizgisi ───────────────────────────────
        tk.Frame(self, bg=accent_color, height=2).pack(fill="x")

        return hdr

    # ════════════════════════════════════════════════════════
    # Avatar bloğu (sağ sütun içi)
    # ════════════════════════════════════════════════════════
    def _build_avatar_block(self, parent: tk.Frame, bg: str):
        """Kapat butonunun altına dikdörtgen avatar + isim + rol ekler."""

        # İnce ayraç
        tk.Frame(parent, bg="#4a4a4a", height=1).pack(fill="x", pady=(6, 3))

        # Avatar label
        self._av_lbl = tk.Label(
            parent,
            width=AVATAR_W, height=AVATAR_H,
            bg="#2c3e50",
            cursor="hand2", relief="flat",
        )
        self._av_lbl.pack(anchor="e")

        # İsim
        self._av_name_lbl = tk.Label(
            parent,
            text=self._get_display_name(),
            font=("Segoe UI", 8, "bold"),
            fg="#ecf0f1", bg=bg,
            wraplength=AVATAR_W + 10,
            justify="right",
        )
        self._av_name_lbl.pack(anchor="e", pady=(3, 0))

        # Rol
        self._av_role_lbl = tk.Label(
            parent,
            text=(getattr(self, "rol", "") or "").upper(),
            font=("Segoe UI", 7),
            fg="#60a5fa", bg=bg,
            justify="right",
        )
        self._av_role_lbl.pack(anchor="e", pady=(1, 0))

        # Tıklama olayları
        for ev in ("<Button-1>", "<Button-3>"):
            self._av_lbl.bind(ev, lambda e: self._avatar_menu(e))
        self._av_lbl.bind("<Enter>", lambda e: self._av_lbl.config(relief="groove"))
        self._av_lbl.bind("<Leave>", lambda e: self._av_lbl.config(relief="flat"))

        self._draw_placeholder()
        try:
            parent.after(150, self._load_avatar_from_db)
        except Exception:
            pass

    # Geriye dönük uyumluluk — build_logo_avatar_block ve build_user_avatar_widget
    def build_logo_avatar_block(self, parent: tk.Frame, bg: str = "#1a252f") -> tk.Frame:
        outer = tk.Frame(parent, bg=bg)
        outer.pack(fill="x")
        self._build_avatar_block(outer, bg)
        return outer

    def build_user_avatar_widget(self, parent: tk.Frame, bg: str = "#1a252f", size: int = 56) -> tk.Frame:
        return self.build_logo_avatar_block(parent, bg=bg)

    # ════════════════════════════════════════════════════════
    # Logo yükleme
    # ════════════════════════════════════════════════════════
    def _load_logo_into(self, parent: tk.Frame, bg: str):
        from pathlib import Path
        search = list(_LOGO_PATHS) + [
            str(Path(__file__).parent.parent / "assets" / "modeks_logo.png"),
            str(Path(__file__).parent.parent / "assets" / "logo.png"),
            str(Path(__file__).parent / "assets" / "modeks_logo.png"),
            str(Path(__file__).parent / "assets" / "logo.png"),
            str(Path(__file__).parent.parent / "modeks_logo.png"),
            str(Path(__file__).parent.parent / "logo.png"),
        ]
        for p in search:
            if os.path.isfile(p):
                try:
                    if PIL_OK:
                        img = Image.open(p).convert("RGBA")
                        h = LOGO_STANDARD_H; w = int(img.width * h / img.height)
                        img = img.resize((w, h), Image.LANCZOS)
                        self._logo_ref = ImageTk.PhotoImage(img)
                    else:
                        self._logo_ref = tk.PhotoImage(file=p)
                    tk.Label(parent, image=self._logo_ref, bg=bg, bd=0).pack(anchor="w")
                    return
                except Exception as e:
                    logger.debug("Logo yüklenemedi (%s): %s", p, e)
        tk.Label(parent, text="MODEKS",
                 font=("Segoe UI", 18, "bold"), fg="#3498db", bg=bg).pack(anchor="w")

    # ════════════════════════════════════════════════════════
    # Avatar menüsü
    # ════════════════════════════════════════════════════════
    def _avatar_menu(self, event):
        menu = tk.Menu(self, tearoff=0)
        menu.add_command(label="📷  Fotoğraf Seç / Değiştir", command=self._pick_avatar)
        if self._av_img_path:
            menu.add_command(label="🗑  Fotoğrafı Kaldır", command=self._remove_avatar)
        menu.add_separator()
        menu.add_command(label="✖  İptal", command=menu.destroy)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _pick_avatar(self):
        path = filedialog.askopenfilename(
            parent=self, title="Profil Fotoğrafı Seç",
            filetypes=[("Resim", "*.png *.jpg *.jpeg *.bmp *.gif *.webp"), ("Tümü", "*.*")],
        )
        if not path or not os.path.isfile(path):
            return
        self._av_img_path = path
        self._render_avatar(path)
        self._save_avatar_to_db(path)

    def _remove_avatar(self):
        self._av_img_path = ""
        self._av_img_ref  = None
        self._draw_placeholder()
        self._save_avatar_to_db("")

    # ════════════════════════════════════════════════════════
    # Render
    # ════════════════════════════════════════════════════════
    def _render_avatar(self, path: str, w: int = AVATAR_W, h: int = AVATAR_H):
        if not PIL_OK or not path or not os.path.isfile(path):
            self._draw_placeholder(); return
        try:
            img = Image.open(path).convert("RGBA")
            img = ImageOps.fit(img, (w, h), method=Image.LANCZOS)
            bordered = Image.new("RGBA", (w + 4, h + 4), (0, 0, 0, 0))
            bordered.paste(img, (2, 2))
            draw = ImageDraw.Draw(bordered)
            draw.rectangle([0, 0, w + 3, h + 3], outline=(52, 152, 219, 255), width=2)
            self._av_img_ref = ImageTk.PhotoImage(bordered)
            if self._av_lbl and self._av_lbl.winfo_exists():
                self._av_lbl.config(
                    image=self._av_img_ref, text="",
                    bg="#2c3e50", width=w + 4, height=h + 4,
                )
        except Exception as e:
            logger.warning("Avatar render: %s", e)
            self._draw_placeholder()

    def _draw_placeholder(self, w: int = AVATAR_W, h: int = AVATAR_H):
        if not self._av_lbl:
            return
        try:
            if not self._av_lbl.winfo_exists():
                return
        except Exception:
            return
        if PIL_OK:
            img  = Image.new("RGBA", (w, h), (44, 62, 80, 255))
            draw = ImageDraw.Draw(img)
            draw.rectangle([0, 0, w-1, h-1], outline=(52, 152, 219, 255), width=2)
            initials = self._get_initials()
            font = None
            for fp in ["C:/Windows/Fonts/arialbd.ttf",
                       "C:/Windows/Fonts/arial.ttf",
                       "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]:
                try:
                    font = ImageFont.truetype(fp, 28); break
                except Exception:
                    pass
            clr = (236, 240, 241, 255)
            if font:
                bb = draw.textbbox((0, 0), initials, font=font)
                tw, th = bb[2]-bb[0], bb[3]-bb[1]
                draw.text(((w-tw)//2, (h-th)//2-4), initials, fill=clr, font=font)
            else:
                draw.text((w//2-10, h//2-14), initials, fill=clr)
            # kamera ikonu sol alt
            draw.ellipse([4, h-22, 22, h-4], fill=(52,73,94,255), outline=(52,152,219,255))
            self._av_img_ref = ImageTk.PhotoImage(img)
            self._av_lbl.config(image=self._av_img_ref, text="",
                                 bg="#2c3e50", width=w, height=h)
        else:
            self._av_img_ref = None
            self._av_lbl.config(image="", text=self._get_initials()+"\n📷",
                                 font=("Segoe UI", 14, "bold"),
                                 fg="#7f8c8d", bg="#2c3e50", width=10, height=4)

    # ════════════════════════════════════════════════════════
    # DB
    # ════════════════════════════════════════════════════════
    def _get_db(self):
        return getattr(self, "db", None) or getattr(self, "db_manager", None)

    def _load_avatar_from_db(self):
        db = self._get_db(); kul = getattr(self, "kullanici", "")
        if not db or not kul: return
        try:
            conn = db.get_sql_conn(); cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM INFORMATION_SCHEMA.COLUMNS"
                        " WHERE TABLE_NAME='KULLANICILAR' AND COLUMN_NAME='PROFIL_RESIM_YOLU'")
            if not cur.fetchone()[0]: cur.close(); return
            cur.execute("SELECT ISNULL(PROFIL_RESIM_YOLU,''), ISNULL(AD_SOYAD,''), ISNULL(ROL,'')"
                        " FROM KULLANICILAR WHERE KULLANICI=?", (kul,))
            row = cur.fetchone(); cur.close()
            if not row: return
            path = (row[0] or "").strip()
            if not getattr(self, "ad_soyad", ""):
                try:
                    self.ad_soyad = row[1].strip()
                except Exception as e:
                    logger.debug("ad_soyad atama hatası: %s", e)
            try:
                if self._av_name_lbl and self._av_name_lbl.winfo_exists():
                    self._av_name_lbl.config(text=self._get_display_name())
                if self._av_role_lbl and self._av_role_lbl.winfo_exists():
                    self._av_role_lbl.config(
                        text=(getattr(self, "rol","") or row[2] or "").upper())
                if self._greeting_lbl and self._greeting_lbl.winfo_exists():
                    self._greeting_lbl.config(text=self._get_personal_greeting())
            except Exception as e:
                logger.debug("Avatar etiket güncelleme hatası: %s", e)
            if path and os.path.isfile(path):
                self._av_img_path = path
                self._render_avatar(path)
        except Exception as e:
            logger.debug("Avatar DB okuma: %s", e)

    def _save_avatar_to_db(self, path: str):
        db = self._get_db(); kul = getattr(self, "kullanici", "")
        if not db or not kul: return
        try:
            conn = db.get_sql_conn(); cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM INFORMATION_SCHEMA.COLUMNS"
                        " WHERE TABLE_NAME='KULLANICILAR' AND COLUMN_NAME='PROFIL_RESIM_YOLU'")
            if not cur.fetchone()[0]:
                cur.execute("ALTER TABLE KULLANICILAR ADD PROFIL_RESIM_YOLU NVARCHAR(255) NULL")
                conn.commit()
            cur.execute("UPDATE KULLANICILAR SET PROFIL_RESIM_YOLU=? WHERE KULLANICI=?",
                        (path or None, kul))
            conn.commit(); cur.close()
        except Exception as e:
            logger.warning("Avatar DB yazma: %s", e)

    # ════════════════════════════════════════════════════════
    # Yardımcılar
    # ════════════════════════════════════════════════════════
    def _logout_safe(self):
        for attr in ("on_logout", "_logout"):
            cb = getattr(self, attr, None)
            if cb:
                try:
                    cb()
                except Exception as e:
                    logger.debug("Logout callback hatası: %s", e)
                return

    def _get_display_name(self) -> str:
        return ((getattr(self,"ad_soyad","") or "").strip()
                or (getattr(self,"kullanici","") or "").strip()
                or "Kullanıcı")

    def _get_personal_greeting(self, now=None) -> str:
        return personal_greeting(self._get_display_name(), now=now, default_name="Kullanıcı")

    def _get_initials(self) -> str:
        name = self._get_display_name()
        parts = name.split()
        if len(parts) >= 2: return (parts[0][0]+parts[-1][0]).upper()
        return name[:2].upper() if name else "??"

    def refresh_avatar(self):
        try:
            self._load_avatar_from_db()
        except Exception as e:
            logger.debug("Avatar yenileme hatası: %s", e)
