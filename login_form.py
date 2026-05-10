from __future__ import annotations
from typing import Optional
# ui/login_form.py — v6.0 Professional Design
# Modern, profesyonel giriş formu tasarımı

import tkinter as tk
from tkinter import messagebox, filedialog, ttk
import logging
import math
import os
from pathlib import Path
import secrets
import string
import smtplib
import json
import pathlib
import traceback
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

try:
    import pywhatkit
    PYWHATKIT_OK = True
except ImportError:
    PYWHATKIT_OK = False

try:
    from PIL import Image, ImageTk, ImageOps, ImageDraw, ImageFont
    PIL_OK = True
except ImportError:
    PIL_OK = False

logger = logging.getLogger(__name__)

from ui.debug_tools import log_debug_step
from ui.login_constants import COLORS, ROL_BILGI, ROL_RENK, _AV_SIZE, _CLK_SIZE, _LOGIN_TOP_BAR_HEIGHT
from core.security import (
    hash_password as _hash_sifre,
    migrate_password_if_needed as _migrate_sifre_if_needed,
    verify_password as _verify_sifre,
)

def _debug_print(msg: str):
    log_debug_step(logger, msg)


from ui.i18n import get_language, language_name, role_label, set_language, tr, weekday_name

def _get_config_attr(attr_name, default=None):
    try:
        from config import Config
        return getattr(Config, attr_name, default)
    except Exception:
        return default


_TABLO_CREATE_SQL = """
IF NOT EXISTS (
    SELECT 1 FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_NAME = 'KULLANICILAR'
)
BEGIN
    CREATE TABLE KULLANICILAR (
        ID         INT IDENTITY(1,1) PRIMARY KEY,
        KULLANICI  NVARCHAR(50)  NOT NULL UNIQUE,
        SIFRE      NVARCHAR(128) NOT NULL,
        AD_SOYAD   NVARCHAR(100),
        ROL        NVARCHAR(30)  DEFAULT 'ofis',
        AKTIF      BIT           DEFAULT 1,
        SON_GIRIS  DATETIME
    );
    INSERT INTO KULLANICILAR (KULLANICI, SIFRE, AD_SOYAD, ROL, AKTIF)
    VALUES ('admin', '8c6976e5b5410415bde908bd4dee15dfb167a9c873fc4bb8a81f6f2ab448a918', 'Sistem Yöneticisi', 'admin', 1);
END
"""


class LoginForm:
    def __init__(self, root: tk.Tk, db_manager, on_login_callback):
        self.root     = root
        self.db       = db_manager
        self.on_login = on_login_callback
        self._current_view = "roles"
        self._secilen_rol = None
        self._language_var = tk.StringVar(value=language_name(get_language()))
        self._clock_logo_cache = {}
        self._role_hover_entries = []
        self._active_role_hover_entry = None
        self.root.report_callback_exception = self._report_callback_exception
        _debug_print("LOGIN STEP A - LoginForm __init__ basladi")
        try:
            self.root.bind("<Motion>", self._on_role_hover_motion)
            _debug_print("LOGIN STEP B - root.bind tamam")
            self._ensure_table()
            _debug_print("LOGIN STEP C - _ensure_table tamam")
            self._build_rol_secim()
            _debug_print("LOGIN STEP D - _build_rol_secim tamam")
        except Exception as e:
            logger.exception("LoginForm baslatma hatasi: %s", e)
            _debug_print(f"LOGIN INIT ERROR - {e}")
            trace_text = traceback.format_exc()
            _debug_print(trace_text)
            try:
                messagebox.showerror("LoginForm Başlatma Hatası", trace_text[:3500])
            except Exception:
                pass
            raise


    def _report_callback_exception(self, exc, val, tb):
        try:
            trace_text = "".join(traceback.format_exception(exc, val, tb))
        except Exception:
            trace_text = f"{exc}: {val}"
        logger.exception("Tk callback hatasi: %s", val)
        _debug_print("LOGIN CALLBACK ERROR")
        _debug_print(trace_text)
        try:
            messagebox.showerror("Tkinter Callback Hatası", trace_text[:3500])
        except Exception:
            pass

    def _tr(self, key: str, default: Optional[str] = None, **kwargs):
        return tr(key, default=default, **kwargs)

    def _role_label(self, role_key: str) -> str:
        return role_label(role_key)

    def _language_map(self):
        return {language_name(code): code for code in ("tr", "en", "bg")}


    def _root_begin_no_flash(self):
        """Root yeniden çizilirken eski ekranın çakmasını azaltır."""
        try:
            self.root.withdraw()
        except Exception:
            pass

    def _root_show_no_flash(self):
        """Root ekranı hazırlandıktan sonra tek seferde gösterir."""
        try:
            self.root.update_idletasks()
        except Exception:
            pass
        try:
            self.root.deiconify()
        except Exception:
            pass
        try:
            self.root.lift()
        except Exception:
            pass
        try:
            self.root.focus_force()
        except Exception:
            try:
                self.root.focus()
            except Exception:
                pass

    def _iter_logo_paths(self):
        logo_paths = []
        logo_cfg = _get_config_attr("LOGO_PATH")
        if logo_cfg:
            logo_paths.append(logo_cfg)
        logo_paths.extend([
            os.path.join(os.path.dirname(__file__), "..", "assets", "modeks_logo.png"),
            os.path.join(os.path.dirname(__file__), "..", "assets", "logo.png"),
            r"C:\MDSABLON_BG\LOGO\logo.png",
            r"C:\MDSABLON_BG\LOGO\LOGO.png",
            os.path.join(os.path.dirname(__file__), "..", "modeks_logo.png"),
            os.path.join(os.path.dirname(__file__), "..", "logo.png"),
            os.path.join(os.path.dirname(__file__), "modeks_logo.png"),
            os.path.join(os.path.dirname(__file__), "logo.png"),
            "modeks_logo.png",
            "logo.png",
        ])
        seen = set()
        for path in logo_paths:
            if path and path not in seen:
                seen.add(path)
                yield path

    def _get_clock_logo_image(self, max_width: int, max_height: int):
        if not PIL_OK:
            return None
        key = (int(max_width), int(max_height))
        if key in self._clock_logo_cache:
            return self._clock_logo_cache[key]
        for path in self._iter_logo_paths():
            if not os.path.isfile(path):
                continue
            try:
                img = Image.open(path).convert("RGBA")
                img.thumbnail((max(20, int(max_width)), max(12, int(max_height))), Image.LANCZOS)
                self._clock_logo_cache[key] = ImageTk.PhotoImage(img)
                return self._clock_logo_cache[key]
            except Exception:
                continue
        self._clock_logo_cache[key] = None
        return None

    def _format_upper_tr_date(self, now):
        """Tarihi '08 MAYIS 2026 CUMA' formatında verir."""
        month_names = (
            "OCAK", "ŞUBAT", "MART", "NİSAN", "MAYIS", "HAZİRAN",
            "TEMMUZ", "AĞUSTOS", "EYLÜL", "EKİM", "KASIM", "ARALIK",
        )
        gun_adi = weekday_name(now.weekday()).upper()
        return f"{now.day:02d} {month_names[now.month - 1]} {now.year} {gun_adi}"

    def _build_language_selector(self, parent, *, bg, fg):
        holder = tk.Frame(parent, bg=bg)
        holder.pack(anchor="e", pady=(0, 6))
        tk.Label(holder, text=f"{self._tr('common.language')}:",
                 font=("Segoe UI", 9, "bold"),
                 fg=fg, bg=bg).pack(side="left", padx=(0, 6))
        combo = ttk.Combobox(
            holder,
            state="readonly",
            width=12,
            font=("Segoe UI", 9),
            textvariable=self._language_var,
            values=list(self._language_map().keys()),
        )
        combo.pack(side="left")
        combo.bind("<<ComboboxSelected>>", self._on_language_change)
        return combo

    def _on_language_change(self, event=None):
        code = self._language_map().get(self._language_var.get(), get_language())
        set_language(code)
        self._language_var.set(language_name(code))
        if self._current_view == "login" and self._secilen_rol:
            self._build_login_form(self._secilen_rol)
        elif self._current_view == "fallback":
            self._fallback_rol_sec()
        else:
            self._build_rol_secim()

    def _ensure_table(self):
        cur = None
        try:
            conn = self.db.get_sql_conn()
            cur = conn.cursor()
            cur.execute(_TABLO_CREATE_SQL)
            conn.commit()
        except Exception as e:
            logger.warning("KULLANICILAR tablo kontrol hatası: %s", e)
        finally:
            if cur:
                try:
                    cur.close()
                except Exception:
                    pass

    def _get_greeting_period(self, now=None) -> str:
        now = now or __import__("datetime").datetime.now()
        hour = now.hour
        if 5 <= hour < 12:
            return "morning"
        if 12 <= hour < 18:
            return "afternoon"
        if 18 <= hour < 23:
            return "evening"
        return "night"

    def _get_time_based_greeting(self, now=None) -> str:
        return self._tr(f"login.greeting_{self._get_greeting_period(now)}")

    def _normalize_greeting_name(self, value: str) -> str:
        raw = str(value or "").strip()
        if not raw:
            return ""
        cleaned = " ".join(raw.replace("_", " ").replace(".", " ").replace("-", " ").split())
        if not cleaned:
            return ""
        if any(sep in raw for sep in "_.-") or cleaned.islower() or cleaned.isupper():
            return cleaned.title()
        return cleaned

    def _get_personal_greeting(self, name: str, now=None) -> str:
        display_name = self._normalize_greeting_name(name)
        if not display_name:
            return ""
        period = self._get_greeting_period(now)
        return self._tr(
            f"common.personal_greeting_{period}",
            default=f"{self._get_time_based_greeting(now)} {display_name}",
            name=display_name,
        )

    def _update_user_greeting(self, name: str = "", now=None):
        if not getattr(self, "lbl_user_greeting", None):
            return
        self.lbl_user_greeting.config(
            text=self._get_personal_greeting(name or self.ent_kullanici.get().strip(), now=now)
        )

    def _apply_role_card_state(self, card, icon_label, title_label, accent_bar,
                               accent_color, hover_color, state="idle"):
        bg = COLORS['card_bg']
        bar_color = accent_color
        border_color = COLORS['dark_bg']
        border_width = 2

        if state == "hover":
            bg = COLORS['input_bg']
            bar_color = hover_color
            border_color = accent_color
        elif state == "selected":
            bg = COLORS['input_bg']
            bar_color = accent_color
            border_color = accent_color

        card.config(
            bg=bg,
            highlightbackground=border_color,
            highlightcolor=border_color,
            highlightthickness=border_width,
        )
        icon_label.config(bg=bg)
        title_label.config(bg=bg)
        accent_bar.config(bg=bar_color)

    def _clear_role_hover_entries(self):
        self._set_active_role_hover_entry(None)
        self._role_hover_entries = []

    def _register_role_hover_entry(self, widget, set_state, *, is_selected=None):
        entry = {
            "widget": widget,
            "set_state": set_state,
            "is_selected": is_selected or (lambda: False),
        }
        self._role_hover_entries.append(entry)
        return entry

    def _find_role_hover_entry(self, widget):
        current = widget
        while current:
            for entry in self._role_hover_entries:
                if entry["widget"] == current:
                    return entry
            current = getattr(current, "master", None)
        return None

    def _set_active_role_hover_entry(self, entry):
        if entry is self._active_role_hover_entry:
            return

        previous = self._active_role_hover_entry
        self._active_role_hover_entry = entry

        if previous and not previous["is_selected"]():
            try:
                previous["set_state"]("idle")
            except Exception:
                pass

        if entry and not entry["is_selected"]():
            try:
                entry["set_state"]("hover")
            except Exception:
                pass

    def _on_role_hover_motion(self, event=None):
        if self._current_view not in ("roles", "fallback") or not self._role_hover_entries:
            self._set_active_role_hover_entry(None)
            return

        try:
            widget = self.root.winfo_containing(
                self.root.winfo_pointerx(),
                self.root.winfo_pointery(),
            )
        except Exception:
            widget = None

        entry = self._find_role_hover_entry(widget) if widget else None
        self._set_active_role_hover_entry(entry)

    # ──────────────────────────────────────────────────────────────
    #  MODERN ROL SEÇİM EKRANI
    # ──────────────────────────────────────────────────────────────
    def _build_rol_secim(self):
        _debug_print("LOGIN STEP R1 - _build_rol_secim giris")
        self._root_begin_no_flash()
        self._current_view = "roles"
        self._clear_role_hover_entries()
        self.root.title(self._tr("login.window_title"))
        self.root.configure(bg=COLORS['dark_bg'])
        self.root.resizable(True, True)

        # Tam ekran ayarı
        try:
            self.root.state("zoomed")
        except Exception:
            sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
            self.root.geometry(f"{sw}x{sh}+0+0")

        # MODEKS_FLASH_FIX: Ekran tamamen kurulmadan root gösterilmez.

        for child in list(self.root.winfo_children()):
            try:
                child.destroy()
            except Exception:
                pass

        # Ana container
        main_container = tk.Frame(self.root, bg=COLORS['dark_bg'])
        main_container.pack(fill="both", expand=True)

        # Üst bar (LOGO + ANALOG SAAT ORTADA + DİL)
        top_bar = tk.Frame(main_container, bg=COLORS['card_bg'], height=340)
        top_bar.pack(fill="x")
        top_bar.pack_propagate(False)

        # Sol: Logo
        logo_frame = tk.Frame(top_bar, bg=COLORS['card_bg'])
        logo_frame.pack(side="left", padx=24, pady=(4, 0), anchor="n")

        self._logo_img = None
        logo_paths = []
        logo_cfg = _get_config_attr("LOGO_PATH")
        if logo_cfg:
            logo_paths.append(logo_cfg)
        logo_paths.extend([
            os.path.join(os.path.dirname(__file__), "..", "assets", "modeks_logo.png"),
            os.path.join(os.path.dirname(__file__), "..", "assets", "logo.png"),
            r"C:\MDSABLON_BG\LOGO\logo.png",
            r"C:\MDSABLON_BG\LOGO\LOGO.png",
            os.path.join(os.path.dirname(__file__), "..", "modeks_logo.png"),
            os.path.join(os.path.dirname(__file__), "..", "logo.png"),
            os.path.join(os.path.dirname(__file__), "modeks_logo.png"),
            os.path.join(os.path.dirname(__file__), "logo.png"),
            "modeks_logo.png",
            "logo.png"
        ])

        for lp in logo_paths:
            if lp and os.path.isfile(lp):
                try:
                    from PIL import Image, ImageTk
                    img = Image.open(lp).convert("RGBA")
                    img.thumbnail((340, 110), Image.LANCZOS)
                    self._logo_img = ImageTk.PhotoImage(img)
                    tk.Label(logo_frame, image=self._logo_img, bg=COLORS['card_bg']).pack()
                    break
                except Exception:
                    pass
        else:
            tk.Label(logo_frame, text="MODEKS", font=("Segoe UI", 28, "bold"),
                     fg=COLORS['accent'], bg=COLORS['card_bg']).pack()

        # Orta: dijital saat + tarih (ortalı)
        center_frame = tk.Frame(top_bar, bg=COLORS['card_bg'])
        center_frame.pack(side="left", expand=True, fill="both")

        center_inner = tk.Frame(center_frame, bg=COLORS['card_bg'])
        center_inner.place(relx=0.5, rely=0.5, anchor="center")

        self.lbl_role_clock_time = tk.Label(
            center_inner,
            text="00:00:00",
            font=("Consolas", 36, "bold"),
            bg=COLORS['card_bg'],
            fg=COLORS['accent'],
        )
        self.lbl_role_clock_time.pack()
        self.lbl_role_clock_date = tk.Label(
            center_inner,
            text="",
            font=("Segoe UI", 15, "bold"),
            bg=COLORS['card_bg'],
            fg=COLORS['text_secondary'],
        )
        self.lbl_role_clock_date.pack(pady=(4, 0))

        # Sağ: Dil seçici (üst şeritte sağda kalır)
        lang_frame = tk.Frame(top_bar, bg=COLORS['card_bg'], width=190)
        lang_frame.pack(side="right", padx=(0, 330), pady=(16, 0), anchor="ne")
        lang_frame.pack_propagate(False)
        self._build_language_selector(lang_frame, bg=COLORS['card_bg'], fg=COLORS['text_secondary'])

        # Analog saat — main_container'a bağlı, üst şeridin dışına taşar
        self.role_clock_size = 300
        clock_overlay = tk.Frame(main_container, bg=COLORS['card_bg'],
                                 highlightbackground=COLORS['card_bg'], highlightthickness=0)
        self._role_clock_overlay = clock_overlay
        self.role_clock_canvas = tk.Canvas(
            clock_overlay,
            width=self.role_clock_size,
            height=self.role_clock_size,
            bg=COLORS['card_bg'],
            highlightthickness=0,
        )
        self.role_clock_canvas.pack()
        # Sağ üstten içeride, üst şeridin içinde tam görünecek şekilde yerleşir.
        clock_overlay.place(relx=1.0, x=-24, y=12, anchor="ne")
        try:
            clock_overlay.lift()
        except Exception:
            pass

        # Alt bar önce rezerve edilir; içerik alanı altına taşamaz.
        bottom_bar = tk.Frame(main_container, bg=COLORS['card_bg'], height=50)
        bottom_bar.pack(fill="x", side="bottom")
        bottom_bar.pack_propagate(False)

        tk.Button(bottom_bar, text=self._tr("common.exit"), font=("Segoe UI", 10, "bold"),
                  bg=COLORS['dark_bg'], fg=COLORS['text_muted'],
                  activebackground=COLORS['error'],
                  relief="flat", padx=20, pady=8, cursor="hand2",
                  command=self._cikis).pack(side="right", padx=20, pady=8)

        tk.Label(bottom_bar, text=self._tr("login.footer"),
                 font=("Segoe UI", 9),
                 bg=COLORS['card_bg'], fg=COLORS['text_muted']).pack(side="left", padx=20, pady=13)

        # Ortalanmış içerik container
        content_outer = tk.Frame(main_container, bg=COLORS['dark_bg'])
        content_outer.pack(fill="both", expand=True)

        # Hoşgeldiniz başlığı
        header_frame = tk.Frame(content_outer, bg=COLORS['dark_bg'])
        header_frame.pack(pady=(4, 4))

        tk.Label(header_frame, text=self._tr("login.welcome"),
                 font=("Segoe UI", 22, "bold"),
                 fg=COLORS['text_primary'], bg=COLORS['dark_bg']).pack()

        self.lbl_greeting_rs = tk.Label(
            header_frame,
            text=self._get_time_based_greeting(),
            font=("Segoe UI", 13, "italic"),
            fg=COLORS['accent'],
            bg=COLORS['dark_bg'],
        )
        self.lbl_greeting_rs.pack(pady=(4, 0))

        tk.Label(header_frame, text=self._tr("login.select_role"),
                 font=("Segoe UI", 12),
                 fg=COLORS['text_secondary'], bg=COLORS['dark_bg']).pack(pady=(4, 8))

        # ── Membran Kapak Üretim Banner ──────────────────────────
        self._build_membran_banner(content_outer)

        # Rol kartları container (ORTA ALANDA)
        cards_container = tk.Frame(content_outer, bg=COLORS['dark_bg'])
        cards_container.pack(pady=(4, 8))

        # 3x2 grid layout
        for i, rol in enumerate(ROL_BILGI):
            row = i // 3
            col = i % 3

            # Kart frame
            card = tk.Frame(cards_container, bg=COLORS['card_bg'],
                           relief="flat", bd=0, cursor="hand2", width=200, height=110,
                           highlightthickness=2,
                           highlightbackground=COLORS['dark_bg'],
                           highlightcolor=COLORS['dark_bg'])
            card.grid(row=row, column=col, padx=12, pady=8, sticky="nsew")
            card.grid_propagate(False)
            cards_container.grid_columnconfigure(col, weight=1, minsize=200)

            # Kart içeriği
            icon_label = tk.Label(card, text=rol["icon"], font=("Segoe UI", 28),
                                  bg=COLORS['card_bg'], fg=rol["bg"])
            icon_label.pack(pady=(10, 4))

            title_label = tk.Label(card, text=self._role_label(rol["key"]), font=("Segoe UI", 12, "bold"),
                                   bg=COLORS['card_bg'], fg=COLORS['text_primary'])
            title_label.pack(pady=(0, 8))

            # Alt accent bar
            accent_bar = tk.Frame(card, bg=rol["bg"], height=5)
            accent_bar.pack(fill="x", side="bottom")

            card._selected = False
            set_card_state = lambda state, c=card, il=icon_label, tl=title_label, ab=accent_bar, accent=rol["bg"], hover=rol["hover"]: self._apply_role_card_state(
                c, il, tl, ab, accent, hover, state=state
            )
            self._register_role_hover_entry(
                card,
                set_card_state,
                is_selected=lambda c=card: getattr(c, "_selected", False),
            )
            set_card_state("idle")

            def _on_click(e, key=rol["key"], c=card, il=icon_label,
                          tl=title_label, ab=accent_bar,
                          accent=rol["bg"], hover=rol["hover"]):
                if getattr(c, "_selected", False):
                    return
                c._selected = True
                self._set_active_role_hover_entry(None)
                self._apply_role_card_state(c, il, tl, ab, accent, hover, state="selected")
                self.root.after(90, lambda k=key: self._build_login_form(k))

            for widget in [card, icon_label, title_label, accent_bar]:
                widget.bind("<Button-1>", _on_click)

        try:
            self._role_clock_overlay.lift()
        except Exception:
            pass

        self._tick_rs()
        self.root.after(10, self._root_show_no_flash)
        _debug_print("LOGIN STEP R2 - rol secim ekrani hazir")

    def _build_membran_banner(self, parent):
        """
        FINAL premium üretim paneli.

        Sol:
          - CNC işleyen kapak mini animasyonu
          - Membran pres mini animasyonu
        Orta:
          - Günlük değerli üretim akış kutuları
        Sağ:
          - Bitmiş membran kapak dekoratif görseli
        """
        banner = tk.Frame(
            parent,
            bg="#0b1220",
            highlightbackground="#1e3a5f",
            highlightthickness=1,
            bd=0,
        )
        banner.pack(fill="x", padx=60, pady=(0, 8))

        self._banner_flow_phase = 0
        self._banner_flow_after_id = None
        self._finished_door_photo_cache = {}

        # Giriş ekranında DB sorgusu ile yük bindirmemek için hafif günlük özet.
        # İstersen sonraki adımda burayı dashboard gerçek "bugün" verilerine bağlarız.
        self._banner_daily_values = {
            "SİPARİŞ": "Bugün",
            "ONAY": "Kontrol",
            "CNC": "Kesim",
            "ETİKET": "Hazır",
            "MEMBRAN": "Pres",
            "PAKETLEME": "Paket",
            "SEVK": "Teslim",
        }

        self._banner_step_keys = [
            ("login.step_order", "SİPARİŞ", "#58a6ff", "🧾"),
            ("login.step_approve", "ONAY", "#3fb950", "✓"),
            ("login.step_cnc", "CNC", "#f0883e", "⚙"),
            ("login.step_label", "ETİKET", "#a371f7", "🏷"),
            ("login.step_membrane", "MEMBRAN", "#f59e0b", "▰"),
            ("login.step_pack", "PAKETLEME", "#56d4dd", "▣"),
            ("login.step_ship", "SEVK", "#d29922", "➜"),
        ]

        self._banner_canvas = tk.Canvas(
            banner,
            height=156,
            bg="#0b1220",
            highlightthickness=0,
            bd=0,
        )
        self._banner_canvas.pack(fill="x", expand=True)

        self._banner_canvas.bind("<Configure>", lambda _e: self._draw_membran_flow_banner())

        try:
            self.root.after(80, self._draw_membran_flow_banner)
            self.root.after(180, self._animate_membran_flow_banner)
        except Exception:
            pass

    def _banner_round_rect(self, canvas, x1, y1, x2, y2, r=12, **kwargs):
        """Canvas üzerinde yumuşak köşeli kutu çizer."""
        try:
            points = [
                x1 + r, y1,
                x2 - r, y1,
                x2, y1,
                x2, y1 + r,
                x2, y2 - r,
                x2, y2,
                x2 - r, y2,
                x1 + r, y2,
                x1, y2,
                x1, y2 - r,
                x1, y1 + r,
                x1, y1,
            ]
            return canvas.create_polygon(points, smooth=True, **kwargs)
        except Exception:
            return canvas.create_rectangle(x1, y1, x2, y2, **kwargs)

    def _draw_cnc_mini_animation(self, canvas, x, y, w, h, phase):
        """Sol üst: CNC kapak işleme çizgisel animasyonu."""
        try:
            self._banner_round_rect(canvas, x, y, x + w, y + h, 12, fill="#0f1d32", outline="#1e3a5f", width=1)

            canvas.create_text(
                x + 12,
                y + 10,
                text="CNC İŞLEME",
                fill="#60a5fa",
                font=("Segoe UI", 8, "bold"),
                anchor="w",
            )

            # Ham kapak/panel — sahte 3D perspektif
            px = x + 18
            py = y + 25
            pw = w - 36
            ph = h - 38
            skew = 12

            canvas.create_polygon(
                px + skew, py,
                px + pw, py + 4,
                px + pw - skew, py + ph,
                px, py + ph - 4,
                fill="#142033",
                outline="#24496a",
                width=1,
            )
            canvas.create_polygon(
                px + skew + 12, py + 10,
                px + pw - 12, py + 13,
                px + pw - skew - 12, py + ph - 10,
                px + 12, py + ph - 13,
                fill="",
                outline="#2b5f8a",
                width=1,
            )
            canvas.create_line(px + 2, py + ph + 2, px + pw - 12, py + ph + 6, fill="#020617", width=3)

            # CNC takım ucu soldan sağa hareket etsin
            travel = max(1, pw - 24)
            tool_x = px + 12 + int((phase % 120) / 120 * travel)
            tool_y = py + 11 + int(((phase // 8) % 3) * (ph - 22) / 2)

            # Kesim izleri
            for i in range(3):
                ly = py + 14 + i * ((ph - 26) / 2)
                end_x = min(px + pw - 12, tool_x if i <= ((phase // 8) % 3) else px + 12)
                canvas.create_line(px + 12, ly, end_x, ly, fill="#38bdf8", width=2)

            # Takım ucu
            canvas.create_line(tool_x, y + 23, tool_x, tool_y, fill="#f8fafc", width=1)
            canvas.create_oval(tool_x - 5, tool_y - 5, tool_x + 5, tool_y + 5, fill="#f0883e", outline="#fed7aa", width=1)
            canvas.create_text(tool_x + 10, tool_y - 8, text="⚙", fill="#f0883e", font=("Segoe UI", 8, "bold"))

        except Exception:
            pass

    def _draw_membrane_press_animation(self, canvas, x, y, w, h, phase):
        """Sol alt: Membran pres mini animasyonu."""
        try:
            self._banner_round_rect(canvas, x, y, x + w, y + h, 12, fill="#0f1d32", outline="#1e3a5f", width=1)

            canvas.create_text(
                x + 12,
                y + 10,
                text="MEMBRAN PRES",
                fill="#f59e0b",
                font=("Segoe UI", 8, "bold"),
                anchor="w",
            )

            # Pres gövdesi
            px = x + 24
            py = y + 26
            pw = w - 48
            ph = h - 40

            canvas.create_rectangle(px, py + ph - 12, px + pw, py + ph, fill="#1f2937", outline="#475569", width=1)

            # Alt kapak
            canvas.create_rectangle(px + 12, py + ph - 28, px + pw - 12, py + ph - 14, fill="#123b2b", outline="#22c55e", width=1)

            # Üst pres hareketi — sahte 3D gövdeli
            press_drop = int(abs(((phase % 100) - 50) / 50) * 18)
            press_y = py + 4 + press_drop
            canvas.create_polygon(
                px + 10, press_y,
                px + pw - 8, press_y,
                px + pw - 18, press_y + 15,
                px + 2, press_y + 15,
                fill="#3b2412",
                outline="#f59e0b",
                width=1,
            )
            canvas.create_line(px + 12, press_y + 15, px + pw - 20, press_y + 15, fill="#fbbf24", width=1)
            canvas.create_line(px + pw // 2, y + 23, px + pw // 2, press_y, fill="#f59e0b", width=2)

            # Parlama
            if 22 < (phase % 100) < 55:
                canvas.create_line(px + 16, py + ph - 38, px + pw - 16, py + ph - 16, fill="#fde68a", width=2)
                canvas.create_text(px + pw - 18, py + ph - 39, text="✓", fill="#22c55e", font=("Segoe UI", 11, "bold"))

        except Exception:
            pass

    def _iter_banner_side_image_paths(self, side="right"):
        """
        Yan paneller için görsel adayları.
        side='left'  -> assets/sol_kapak_1.png
        side='right' -> assets/sag_kapak_2.png
        """
        side = (side or "right").lower().strip()
        if side == "left":
            names = (
                "sol_kapak_1.png",
                "sol_kapak_1.jpg",
                "sol_kapak_1.jpeg",
                "premium_membrane_cabinet_door_showcase.png",
            )
        else:
            names = (
                "sag_kapak_2.png",
                "sag_kapak_2.jpg",
                "sag_kapak_2.jpeg",
                "premium_membrane_cabinet_door_showcase.png",
            )

        bases = []
        try:
            bases.append(Path(__file__).resolve().parents[1])
        except Exception:
            pass
        try:
            bases.append(Path.cwd())
        except Exception:
            pass
        try:
            import sys
            if getattr(sys, "frozen", False):
                bases.append(Path(sys.executable).resolve().parent)
                bases.append(Path(getattr(sys, "_MEIPASS", "")).resolve())
                bases.append(Path(sys.executable).resolve().parent / "_internal")
        except Exception:
            pass

        seen = set()
        for base in bases:
            for name in names:
                for rel in (Path("assets") / name, Path(name)):
                    try:
                        p = (base / rel).resolve()
                        s = str(p)
                        if s in seen:
                            continue
                        seen.add(s)
                        if p.exists():
                            yield p
                    except Exception:
                        continue

    def _get_banner_side_photo_image(self, side="right", max_width=100, max_height=60):
        """Sol/sağ panel için side bazlı PhotoImage döndürür."""
        side = (side or "right").lower().strip()
        key = (side, int(max_width), int(max_height))
        cache = getattr(self, "_finished_door_photo_cache", None)
        if cache is None:
            self._finished_door_photo_cache = {}
            cache = self._finished_door_photo_cache

        if key in cache:
            return cache[key]

        for path in self._iter_banner_side_image_paths(side=side):
            try:
                img = Image.open(path).convert("RGBA")
                img.thumbnail((max_width, max_height), Image.LANCZOS)
                cache[key] = ImageTk.PhotoImage(img)
                return cache[key]
            except Exception:
                continue

        cache[key] = None
        return None

    def _iter_finished_door_image_paths(self):
        """Sağ panelde kullanılacak gerçek kapak görseli için aday yollar."""
        names = (
            "premium_membrane_cabinet_door_showcase.png",
            "bitmis_membran_kapak.png",
            "membran_kapak_showcase.png",
        )

        bases = []
        try:
            bases.append(Path(__file__).resolve().parents[1])
        except Exception:
            pass
        try:
            bases.append(Path.cwd())
        except Exception:
            pass
        try:
            import sys
            if getattr(sys, "frozen", False):
                bases.append(Path(sys.executable).resolve().parent)
                bases.append(Path(getattr(sys, "_MEIPASS", "")).resolve())
                bases.append(Path(sys.executable).resolve().parent / "_internal")
        except Exception:
            pass

        seen = set()
        for base in bases:
            for name in names:
                for rel in (Path("assets") / name, Path(name)):
                    try:
                        p = (base / rel).resolve()
                        s = str(p)
                        if s in seen:
                            continue
                        seen.add(s)
                        if p.exists():
                            yield p
                    except Exception:
                        continue

    def _get_finished_door_photo_image(self, max_width: int, max_height: int):
        """Gerçek kapak görselini canvas için ölçekleyip PhotoImage döndürür."""
        key = (int(max_width), int(max_height))
        cache = getattr(self, "_finished_door_photo_cache", None)
        if cache is None:
            self._finished_door_photo_cache = {}
            cache = self._finished_door_photo_cache

        if key in cache:
            return cache[key]

        for path in self._iter_finished_door_image_paths():
            try:
                img = Image.open(path).convert("RGBA")
                img.thumbnail((max_width, max_height), Image.LANCZOS)
                cache[key] = ImageTk.PhotoImage(img)
                return cache[key]
            except Exception:
                continue

        cache[key] = None
        return None

    def _draw_left_photo_panel(self, canvas, x, y, w, h, phase, title="MEMBRAN KAPAK"):
        """Sol tarafta dekoratif gerçek kapak foto paneli."""
        try:
            self._banner_round_rect(canvas, x, y, x + w, y + h, 12, fill="#0f1d32", outline="#1e3a5f", width=1)

            canvas.create_text(
                x + w // 2,
                y + 11,
                text=title,
                fill="#93c5fd",
                font=("Segoe UI", 8, "bold"),
                anchor="center",
            )

            # Görseli al ve panel içine ortala
            photo = self._get_banner_side_photo_image(side="left", max_width=max(70, w - 20), max_height=max(40, h - 24))
            if photo is not None:
                canvas.create_image(x + w // 2, y + (h // 2) + 2, image=photo, anchor="center")
                canvas._left_photo_panel_ref = photo

                # Üstüne ince çerçeve
                self._banner_round_rect(canvas, x + 2, y + 2, x + w - 2, y + h - 2, 11, fill="", outline="#1d4ed8", width=1)
            else:
                # Fallback basit placeholder
                canvas.create_text(
                    x + w // 2,
                    y + h // 2,
                    text="Kapak görseli",
                    fill="#64748b",
                    font=("Segoe UI", 9, "italic"),
                    anchor="center",
                )

        except Exception:
            pass

    def _draw_finished_door_visual(self, canvas, x, y, w, h, phase):
        """Sağ taraf: gerçek foto / render kapak görseli."""
        try:
            self._banner_round_rect(canvas, x, y, x + w, y + h, 14, fill="#0f1d32", outline="#1e3a5f", width=1)

            # Önce gerçek görseli dene.
            photo = self._get_banner_side_photo_image(side="right", max_width=max(80, w - 14), max_height=max(70, h - 14))
            if photo is not None:
                canvas.create_image(x + w // 2, y + h // 2, image=photo, anchor="center")
                canvas._finished_door_photo_ref = photo

                # Dış çerçeve görsel üzerine premium border.
                self._banner_round_rect(canvas, x + 2, y + 2, x + w - 2, y + h - 2, 13, fill="", outline="#1d4ed8", width=1)
                return

            # Görsel bulunamazsa eski çizim fallback çalışsın.
            canvas.create_text(
                x + w // 2,
                y + 13,
                text="SAĞ KAPAK 2",
                fill="#93c5fd",
                font=("Segoe UI", 8, "bold"),
                anchor="center",
            )

            cx = x + w // 2
            top = y + 33
            door_w = int(w * 0.56)
            door_h = int(h * 0.50)
            skew = 18

            x1 = cx - door_w // 2
            y1 = top
            pts = [
                x1 + skew, y1,
                x1 + door_w, y1 + 8,
                x1 + door_w - skew, y1 + door_h,
                x1, y1 + door_h - 8,
            ]
            canvas.create_polygon(*pts, fill="#1f2937", outline="#60a5fa", width=2)

            inner = [
                x1 + skew + 16, y1 + 12,
                x1 + door_w - 20, y1 + 18,
                x1 + door_w - skew - 18, y1 + door_h - 14,
                x1 + 18, y1 + door_h - 20,
            ]
            canvas.create_polygon(*inner, fill="#111827", outline="#38bdf8", width=1)

            light_shift = int((phase % 120) / 120 * (door_w - 30))
            lx = x1 + 12 + light_shift
            canvas.create_line(lx, y1 + 4, lx - 30, y1 + door_h - 8, fill="#67e8f9", width=1)

            canvas.create_text(
                x + w // 2,
                y + h - 16,
                text="Kaliteli üretim • kontrollü süreç",
                fill="#64748b",
                font=("Segoe UI", 8),
                anchor="center",
            )

        except Exception:
            pass

    def _draw_flow_steps_with_daily(self, canvas, x, y, w, h, phase):
        """Orta: günlük değerli üretim akış kutuları."""
        try:
            title = self._tr("login.banner_title", default="MODEKS MEMBRAN KAPAK ÜRETİM AKIŞI")
            if title == "MODEKS MEMBRAN KAPAK ÜRETİM SİSTEMİ":
                title = "MODEKS MEMBRAN KAPAK ÜRETİM AKIŞI"

            canvas.create_text(
                x + w // 2,
                y + 16,
                text=title,
                fill="#60a5fa",
                font=("Segoe UI", 13, "bold"),
                anchor="center",
            )
            canvas.create_text(
                x + w // 2,
                y + 34,
                text="Bugünün üretim özeti ve canlı proses akışı",
                fill="#8fb8e8",
                font=("Segoe UI", 8, "italic"),
                anchor="center",
            )

            steps = getattr(self, "_banner_step_keys", [])
            n = len(steps)
            if not n:
                return

            box_w = 86
            box_h = 48
            gap = 12
            total_w = n * box_w + (n - 1) * gap
            if total_w > w - 20:
                box_w = max(70, int((w - 20 - (n - 1) * gap) / n))
                total_w = n * box_w + (n - 1) * gap

            sx = x + (w - total_w) // 2
            by = y + 54
            line_y = by + 19

            # Bağlantı çizgileri
            for i in range(n - 1):
                lx1 = sx + i * (box_w + gap) + box_w + 3
                lx2 = sx + (i + 1) * (box_w + gap) - 3
                canvas.create_line(lx1, line_y, lx2, line_y, fill="#243b63", width=3, capstyle="round")
                canvas.create_text((lx1 + lx2) // 2, line_y - 1, text="›", fill="#60a5fa", font=("Segoe UI", 12, "bold"))

            # Akan ışık
            track_start = sx + box_w
            track_end = sx + total_w - box_w
            light_x = track_start + int((phase % 160) / 160 * max(1, (track_end - track_start)))
            canvas.create_oval(light_x - 4, line_y - 4, light_x + 4, line_y + 4, fill="#67e8f9", outline="")

            active_idx = (phase // 22) % n

            for i, (key, default, color, icon) in enumerate(steps):
                label = self._tr(key, default=default)
                x1 = sx + i * (box_w + gap)
                y1 = by
                x2 = x1 + box_w
                y2 = y1 + box_h

                is_active = i == active_idx
                fill = "#162236" if not is_active else "#1d2b45"

                if is_active:
                    self._banner_round_rect(canvas, x1 - 4, y1 - 4, x2 + 4, y2 + 4, 12, fill="#102033", outline=color, width=2)

                self._banner_round_rect(canvas, x1, y1, x2, y2, 10, fill=fill, outline=color, width=2)

                canvas.create_text(x1 + 15, y1 + 16, text=icon, fill=color, font=("Segoe UI", 9, "bold"), anchor="center")
                canvas.create_text(
                    x1 + box_w // 2 + 8,
                    y1 + 15,
                    text=label,
                    fill="#f8fafc" if is_active else color,
                    font=("Segoe UI", 7, "bold"),
                    anchor="center",
                )

                daily_text = getattr(self, "_banner_daily_values", {}).get(default, "Bugün")
                canvas.create_text(
                    x1 + box_w // 2,
                    y1 + 33,
                    text=daily_text,
                    fill="#94a3b8",
                    font=("Segoe UI", 7),
                    anchor="center",
                )

            canvas.create_text(
                x + w // 2,
                y + h - 13,
                text="Akış: Sipariş → Onay → CNC → Etiket → Membran → Paketleme → Sevk",
                fill="#64748b",
                font=("Segoe UI", 8),
                anchor="center",
            )
        except Exception:
            pass

    def _draw_membran_flow_banner(self):
        try:
            canvas = getattr(self, "_banner_canvas", None)
            if canvas is None or not canvas.winfo_exists():
                return

            width = max(900, int(canvas.winfo_width() or 1200))
            height = max(150, int(canvas.winfo_height() or 156))
            canvas.delete("all")

            phase = int(getattr(self, "_banner_flow_phase", 0) or 0)

            # Ana arka plan
            canvas.create_rectangle(0, 0, width, height, fill="#0b1220", outline="")
            canvas.create_rectangle(1, 1, width - 2, height - 2, outline="#1e3a5f", width=1)
            canvas.create_line(28, 12, width - 28, 12, fill="#14365a", width=1)
            canvas.create_line(28, height - 14, width - 28, height - 14, fill="#102a43", width=1)

            # 3 kolon yerleşim
            margin = 28
            side_w = 265
            gap = 18

            if width < 1200:
                side_w = 225
                gap = 12

            left_w = side_w
            right_w = side_w

            center_x = margin + left_w + gap
            center_w = width - (margin * 2) - left_w - right_w - (gap * 2)
            right_x = center_x + center_w + gap

            # Sol tek kapak paneli
            self._draw_left_photo_panel(canvas, margin, 32, left_w, 92, phase, title="SOL KAPAK 1")

            # Orta akış
            self._draw_flow_steps_with_daily(canvas, center_x, 18, center_w, height - 30, phase)

            # Sağ final kapak
            self._draw_finished_door_visual(canvas, right_x, 32, right_w, 92, phase)


        except Exception:
            pass

    def _animate_membran_flow_banner(self):
        try:
            canvas = getattr(self, "_banner_canvas", None)
            if canvas is None or not canvas.winfo_exists():
                return

            self._banner_flow_phase = (int(getattr(self, "_banner_flow_phase", 0) or 0) + 3) % 10000
            self._draw_membran_flow_banner()
            self._banner_flow_after_id = self.root.after(90, self._animate_membran_flow_banner)
        except Exception:
            pass

    def _update_banner_language(self):
        """Dil değiştiğinde final banner'ı yeniden çizer."""
        try:
            self._draw_membran_flow_banner()
        except Exception:
            pass

    def _animate_card_click(self, card, color, callback):
        """Kart tıklama animasyonu"""
        try:
            card.config(bg=COLORS['input_bg'])
        except Exception:
            pass
        card.after(90, callback)

    def _draw_role_selection_clock(self, now):
        try:
            c = self.role_clock_canvas
            if not c.winfo_exists():
                return
        except Exception:
            return

        S = int(getattr(self, "role_clock_size", 220))
        CX = CY = S // 2
        R = S // 2 - 12
        c.delete("all")

        c.create_oval(CX - R - 6, CY - R - 6, CX + R + 6, CY + R + 6,
                      fill="#0b1220", outline="#243b63", width=2)
        c.create_oval(CX - R, CY - R, CX + R, CY + R,
                      fill="#101820", outline=COLORS['accent'], width=3)
        c.create_oval(CX - R + 14, CY - R + 14, CX + R - 14, CY + R - 14,
                      outline="#23344f", width=1)

        for i in range(60):
            ang = math.radians(i * 6 - 90)
            major = i % 5 == 0
            r1 = R - (14 if major else 7)
            r2 = R - 2
            c.create_line(
                CX + r1 * math.cos(ang), CY + r1 * math.sin(ang),
                CX + r2 * math.cos(ang), CY + r2 * math.sin(ang),
                fill=COLORS['accent'] if major else "#314761",
                width=3 if major else 1,
                capstyle="round",
            )

        for hour in range(1, 13):
            ang = math.radians(hour * 30 - 90)
            c.create_text(
                CX + (R - 30) * math.cos(ang),
                CY + (R - 30) * math.sin(ang),
                text=str(hour),
                font=("Segoe UI", 11, "bold"),
                fill="#9fb4cc",
            )

        h = now.hour % 12
        m = now.minute
        s = now.second

        def hand(angle, length, width, color):
            ca = math.cos(angle)
            sa = math.sin(angle)
            c.create_line(
                CX - 10 * ca, CY - 10 * sa,
                CX + length * ca, CY + length * sa,
                fill=color,
                width=width,
                capstyle="round",
            )

        # Logo önce çizilir; akrep, yelkovan ve saniye onun üstünde kalır.
        logo_w = int(R * 0.85)
        logo_h = int(R * 0.30)
        logo_img = self._get_clock_logo_image(logo_w, logo_h)
        if logo_img is not None:
            c.create_image(CX, CY - int(R * 0.34), image=logo_img, anchor="center")
            c._modeks_logo_ref = logo_img

        hand(math.radians((h + m / 60) * 30 - 90), int(R * 0.45), 7, "#f0f6fc")
        hand(math.radians((m + s / 60) * 6 - 90), int(R * 0.66), 4, "#94a3b8")
        hand(math.radians(s * 6 - 90), int(R * 0.76), 2, "#f85149")

        c.create_oval(CX - 6, CY - 6, CX + 6, CY + 6, fill=COLORS['accent'], outline="")

    def _tick_rs(self):
        try:
            now = __import__("datetime").datetime.now()
            tarih_text = self._format_upper_tr_date(now)

            lbl_tarih = getattr(self, "lbl_tarih_rs", None)
            if lbl_tarih is not None and lbl_tarih.winfo_exists():
                lbl_tarih.config(text=tarih_text)

            lbl_dijital = getattr(self, "lbl_dijital_rs", None)
            if lbl_dijital is not None and lbl_dijital.winfo_exists():
                lbl_dijital.config(text=now.strftime("%H:%M"))

            lbl_role_time = getattr(self, "lbl_role_clock_time", None)
            if lbl_role_time is not None and lbl_role_time.winfo_exists():
                lbl_role_time.config(text=now.strftime("%H:%M:%S"))

            lbl_role_date = getattr(self, "lbl_role_clock_date", None)
            if lbl_role_date is not None and lbl_role_date.winfo_exists():
                lbl_role_date.config(text=tarih_text)

            self._draw_role_selection_clock(now)

            if getattr(self, "lbl_greeting_rs", None) and self.lbl_greeting_rs.winfo_exists():
                self.lbl_greeting_rs.config(text=self._get_time_based_greeting(now))
        except Exception:
            pass

        try:
            self.root.after(1000, self._tick_rs)
        except Exception:
            pass

    # ──────────────────────────────────────────────────────────────
    #  PROFESYONEL GİRİŞ FORMU
    # ──────────────────────────────────────────────────────────────
    def _build_login_form(self, secilen_rol: str):
        self._root_begin_no_flash()
        self._current_view = "login"
        self._clear_role_hover_entries()
        ACCENT = ROL_RENK.get(secilen_rol, "#58a6ff")
        BG = COLORS['dark_bg']
        CARD_BG = COLORS['card_bg']

        rol_bilgi = next((r for r in ROL_BILGI if r["key"] == secilen_rol), None)
        rol_label = self._role_label(rol_bilgi["key"]) if rol_bilgi else self._role_label(secilen_rol)

        self.root.title(self._tr("login.role_login_title", role=rol_label))
        self.root.configure(bg=BG)
        self.root.resizable(True, True)

        # Tam ekran ayarı
        try:
            self.root.state("zoomed")
        except Exception:
            sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
            self.root.geometry(f"{sw}x{sh}+0+0")

        for child in list(self.root.winfo_children()):
            try:
                child.destroy()
            except Exception:
                pass

        self._secilen_rol = secilen_rol

        # Ana container
        main = tk.Frame(self.root, bg=BG)
        main.pack(fill="both", expand=True)

        # Üst bar (BÜYÜK)
        top_bar = tk.Frame(main, bg=CARD_BG, height=_LOGIN_TOP_BAR_HEIGHT)
        top_bar.pack(fill="x")
        top_bar.pack_propagate(False)

        # Sol: Logo ve başlık (BÜYÜK)
        left_top = tk.Frame(top_bar, bg=CARD_BG)
        left_top.pack(side="left", padx=24, pady=12, anchor="center")

        self._logo_img2 = None
        logo_paths = []
        logo_cfg = _get_config_attr("LOGO_PATH")
        if logo_cfg:
            logo_paths.append(logo_cfg)
        logo_paths.extend([
            os.path.join(os.path.dirname(__file__), "..", "assets", "modeks_logo.png"),
            os.path.join(os.path.dirname(__file__), "..", "assets", "logo.png"),
            r"C:\MDSABLON_BG\LOGO\logo.png",
            r"C:\MDSABLON_BG\LOGO\LOGO.png",
            os.path.join(os.path.dirname(__file__), "..", "modeks_logo.png"),
            os.path.join(os.path.dirname(__file__), "..", "logo.png"),
            os.path.join(os.path.dirname(__file__), "modeks_logo.png"),
            os.path.join(os.path.dirname(__file__), "logo.png"),
            "modeks_logo.png",
            "logo.png"
        ])

        for lp in logo_paths:
            if lp and os.path.isfile(lp):
                try:
                    img = Image.open(lp).convert("RGBA") if PIL_OK else None
                    if img:
                        # BÜYÜK LOGO - 260x90
                        img.thumbnail((260, 90), Image.LANCZOS)
                        self._logo_img2 = ImageTk.PhotoImage(img)
                        tk.Label(left_top, image=self._logo_img2, bg=CARD_BG).pack(anchor="w")
                        break
                except Exception:
                    pass
        else:
            tk.Label(left_top, text="MODEKS", font=("Segoe UI", 24, "bold"),
                     fg=ACCENT, bg=CARD_BG).pack(anchor="w")

        tk.Label(left_top, text=rol_label,
                 font=("Segoe UI", 12, "bold"), fg=ACCENT, bg=CARD_BG).pack(anchor="w", pady=(4, 0))
        self.lbl_tarih = tk.Label(left_top, text="",
                                  font=("Segoe UI", 10), fg=COLORS['text_secondary'], bg=CARD_BG)
        self.lbl_tarih.pack(anchor="w")

        # Orta: büyük dijital tarih / saat
        login_clock_box = tk.Frame(top_bar, bg=CARD_BG)
        login_clock_box.pack(side="left", expand=True, fill="both", padx=(30, 20))
        self.login_clock_date_lbl = tk.Label(
            login_clock_box,
            text="",
            font=("Segoe UI", 28, "bold"),
            fg=COLORS['text_primary'],
            bg=CARD_BG,
            anchor="center",
        )
        self.login_clock_date_lbl.pack(anchor="center", pady=(42, 0))
        self.login_clock_time_lbl = tk.Label(
            login_clock_box,
            text="00:00:00.000.000",
            font=("Consolas", 24, "bold"),
            fg=ACCENT,
            bg=CARD_BG,
            anchor="center",
        )
        self.login_clock_time_lbl.pack(anchor="center", pady=(10, 0))

        # Sağ: Dil seçici
        right_top = tk.Frame(top_bar, bg=CARD_BG)
        right_top.pack(side="right", padx=(20, 28), pady=8, anchor="n")
        self._build_language_selector(right_top, bg=CARD_BG, fg=COLORS['text_secondary'])
        self.clock_canvas = None

        # Rol accent bar
        accent_top = tk.Frame(main, bg=ACCENT, height=4)
        accent_top.pack(fill="x")

        # ORTA ALANDA - İçerik container
        body = tk.Frame(main, bg=BG)
        body.pack(fill="both", expand=True)

        # Ortalanmış içerik
        center_wrapper = tk.Frame(body, bg=BG)
        center_wrapper.pack(expand=True)

        # Sol kolon - Avatar (avatar + boşluk)
        av_col = tk.Frame(center_wrapper, bg=BG)
        av_col.pack(side="left", padx=(0, 40), anchor="center")

        # Avatar container
        av_container = tk.Frame(av_col, bg=COLORS['input_bg'], relief="flat")
        av_container.pack(padx=10, pady=10)

        self._av_canvas = tk.Canvas(av_container, width=_AV_SIZE, height=_AV_SIZE,
                                     bg=COLORS['input_bg'], highlightthickness=0, cursor="hand2")
        self._av_canvas.pack(pady=15)
        self._av_img_ref = None
        self._av_img_path = ""

        self._av_name_lbl = tk.Label(av_col, text="",
                                      font=("Segoe UI", 10, "bold"),
                                      fg=COLORS['text_primary'], bg=BG, justify="center")
        self._av_name_lbl.pack(pady=(8, 2))

        self._av_hint_lbl = tk.Label(av_col, text="Profil fotoğrafı seçin",
                                      font=("Segoe UI", 8),
                                      fg=COLORS['text_muted'], bg=BG)
        self._av_hint_lbl.pack(pady=(0, 10))
        self._av_hint_lbl.config(text=self._tr("login.profile_photo_hint"))

        self._draw_avatar_placeholder(ACCENT)
        self._av_canvas.bind("<Button-1>", lambda e: self._avatar_sec(ACCENT))

        # Sağ kolon - Form (ORTA ALANDA)
        form_col = tk.Frame(center_wrapper, bg=BG)
        form_col.pack(side="left", fill="both", expand=True, anchor="center", padx=40)

        # Hoşgeldiniz
        tk.Label(form_col, text=self._tr("login.sign_in"),
                 font=("Segoe UI", 24, "bold"),
                 fg=COLORS['text_primary'], bg=BG, anchor="w").pack(anchor="w", pady=(0, 8))

        tk.Label(form_col, text=self._tr("login.credentials_prompt"),
                 font=("Segoe UI", 12),
                 fg=COLORS['text_secondary'], bg=BG, anchor="w").pack(anchor="w", pady=(0, 24))

        # Form kartı
        form_card = tk.Frame(form_col, bg=CARD_BG, relief="flat", bd=0)
        form_card.pack(fill="x", pady=(0, 20))

        # Kullanıcı adı
        user_head = tk.Frame(form_card, bg=CARD_BG)
        user_head.pack(fill="x", padx=20, pady=(16, 4))

        lbl_user = tk.Label(user_head, text=self._tr("login.username"),
                            font=("Segoe UI", 10, "bold"),
                            fg=COLORS['text_secondary'], bg=CARD_BG, anchor="w")
        lbl_user.pack(side="left")

        self.lbl_user_greeting = tk.Label(
            user_head,
            text="",
            font=("Segoe UI", 14, "bold"),
            fg=ACCENT,
            bg=CARD_BG,
            anchor="e",
        )
        self.lbl_user_greeting.pack(side="right")

        self.ent_kullanici = tk.Entry(form_card, font=("Segoe UI", 13),
                                       bg=COLORS['input_bg'], fg=COLORS['text_primary'],
                                       insertbackground=COLORS['text_primary'],
                                       relief="flat", bd=0, highlightthickness=0)
        self.ent_kullanici.pack(fill="x", ipady=12, padx=20)
        self._apply_input_style(self.ent_kullanici, ACCENT)

        self._av_after_id = None
        def _on_kul_change(event=None):
            self._update_user_greeting()
            if self._av_after_id:
                try:
                    self.root.after_cancel(self._av_after_id)
                except Exception as e:
                    logger.debug("after_cancel hatası: %s", e)
            self._av_after_id = self.root.after(
                500, lambda: self._yukle_kullanici_avatar(ACCENT))
        self.ent_kullanici.bind("<KeyRelease>", _on_kul_change)

        # Şifre
        lbl_pass = tk.Label(form_card, text=self._tr("login.password"),
                            font=("Segoe UI", 10, "bold"),
                            fg=COLORS['text_secondary'], bg=CARD_BG, anchor="w")
        lbl_pass.pack(fill="x", padx=20, pady=(16, 4))

        pass_frame = tk.Frame(form_card, bg=COLORS['input_bg'])
        pass_frame.pack(fill="x", padx=20)

        self.ent_sifre = tk.Entry(pass_frame, font=("Segoe UI", 13),
                                   bg=COLORS['input_bg'], fg=COLORS['text_primary'],
                                   insertbackground=COLORS['text_primary'],
                                   relief="flat", bd=0, show="●")
        self.ent_sifre.pack(side="left", fill="x", expand=True, ipady=12)
        self._sifre_goster = False

        def _toggle():
            self._sifre_goster = not self._sifre_goster
            self.ent_sifre.config(show="" if self._sifre_goster else "●")
            btn_eye.config(text="👁" if self._sifre_goster else "🔒")

        btn_eye = tk.Button(pass_frame, text="🔒", font=("Segoe UI", 12),
                            bg=COLORS['input_bg'], fg=COLORS['text_secondary'],
                            relief="flat", bd=0, command=_toggle, cursor="hand2",
                            activebackground=COLORS['input_bg'])
        btn_eye.pack(side="right", padx=(8, 0), ipady=8)

        self._apply_input_style(self.ent_sifre, ACCENT)

        # Beni hatırla ve linkler
        options_row = tk.Frame(form_card, bg=CARD_BG)
        options_row.pack(fill="x", padx=20, pady=(16, 0))

        self._beni_hatirla = tk.BooleanVar(value=True)
        tk.Checkbutton(options_row, text=self._tr("login.remember_me"), variable=self._beni_hatirla,
                       bg=CARD_BG, fg=COLORS['text_secondary'], selectcolor=COLORS['input_bg'],
                       activebackground=CARD_BG, font=("Segoe UI", 9),
                       activeforeground=COLORS['text_primary'],
                       command=self._cikis).pack(side="left")

        links_frame = tk.Frame(options_row, bg=CARD_BG)
        links_frame.pack(side="right")

        tk.Button(links_frame, text=self._tr("login.change_password"), fg=ACCENT, bg=CARD_BG,
                  font=("Segoe UI", 9), relief="flat", bd=0, cursor="hand2",
                  command=self._sifre_degistir_dialog,
                  activebackground=CARD_BG, activeforeground=ACCENT).pack(side="left", padx=8)

        tk.Label(links_frame, text="|", fg=COLORS['border'], bg=CARD_BG,
                 font=("Segoe UI", 9)).pack(side="left")

        tk.Button(links_frame, text=self._tr("login.forgot_password"), fg=ACCENT, bg=CARD_BG,
                  font=("Segoe UI", 9), relief="flat", bd=0, cursor="hand2",
                  command=self._mail_sifirla_dialog,
                  activebackground=CARD_BG, activeforeground=ACCENT).pack(side="left", padx=8)

        # Hata mesajı
        self.lbl_hata = tk.Label(form_card, text="", font=("Segoe UI", 10),
                                  fg=COLORS['error'], bg=CARD_BG, anchor="w")
        self.lbl_hata.pack(fill="x", padx=20, pady=(10, 0))

        # Şifre güvenliği
        tk.Label(form_card, text=self._tr("login.password_security"),
                 font=("Segoe UI", 8), fg=COLORS['text_muted'], bg=CARD_BG).pack(pady=(4, 12))

        # Giriş butonu (form_col içinde)
        self.btn_giris = tk.Button(
            form_col, text=self._tr("login.login_button"),
            font=("Segoe UI", 14, "bold"),
            bg=ACCENT, fg="white",
            activebackground=COLORS['accent_hover'],
            relief="flat", padx=30, pady=14, cursor="hand2",
            command=self._giris_yap
        )
        self.btn_giris.pack(fill="x", pady=(10, 15))

        # Alt navigasyon
        nav_frame = tk.Frame(form_col, bg=BG)
        nav_frame.pack(fill="x")

        tk.Button(nav_frame, text=self._tr("login.back_role"),
                  font=("Segoe UI", 10),
                  bg=BG, fg=COLORS['text_secondary'],
                  activebackground=COLORS['card_bg'],
                  relief="flat", padx=15, pady=8, cursor="hand2",
                  command=self._build_rol_secim).pack(side="left")

        tk.Button(nav_frame, text=self._tr("common.exit"),
                  font=("Segoe UI", 10),
                  bg=BG, fg=COLORS['text_muted'],
                  activebackground=COLORS['error'],
                  relief="flat", padx=15, pady=8, cursor="hand2",
                  command=self._cikis).pack(side="right")

        self.root.bind("<Return>", lambda e: self._giris_yap())
        self.root.after_idle(self._beni_hatirla_yukle)
        self._tick()
        self.root.after(10, self._root_show_no_flash)

    def _apply_input_style(self, entry, accent_color):
        """Giriş alanlarına modern stil uygula"""
        base_border = entry.cget("bg")
        entry.config(
            highlightthickness=1,
            highlightbackground=base_border,
            highlightcolor=accent_color,
            bd=0,
            relief="flat",
        )

        def _on_focus(e, entry=entry):
            entry.config(highlightbackground=accent_color, highlightcolor=accent_color)
        def _on_blur(e, entry=entry):
            entry.config(highlightbackground=base_border, highlightcolor=accent_color)
        entry.bind("<FocusIn>", _on_focus)
        entry.bind("<FocusOut>", _on_blur)

    def _tick(self):
        try:
            now = __import__("datetime").datetime.now()
            tarih_str = self._format_upper_tr_date(now)
            try:
                if self.lbl_tarih and self.lbl_tarih.winfo_exists():
                    self.lbl_tarih.config(text=tarih_str)
            except Exception:
                pass
            try:
                login_date = getattr(self, "login_clock_date_lbl", None)
                if login_date is not None and login_date.winfo_exists():
                    login_date.config(text=tarih_str)
                login_time = getattr(self, "login_clock_time_lbl", None)
                if login_time is not None and login_time.winfo_exists():
                    time_prefix = now.strftime("%H:%M:%S")
                    micros = now.microsecond
                    login_time.config(text=f"{time_prefix}.{micros // 1000:03d}.{micros % 1000:03d}")
            except Exception:
                pass
            clock_canvas = getattr(self, "clock_canvas", None)
            try:
                if clock_canvas is not None and clock_canvas.winfo_exists():
                    self._draw_pocket_watch(now)
            except Exception:
                pass
        except Exception:
            pass
        try:
            self.root.after(20, self._tick)
        except Exception:
            pass

    def _draw_pocket_watch(self, now):
        try:
            c = self.clock_canvas
        except AttributeError:
            return
        c.delete("all")
        S = _CLK_SIZE
        CX = CY = S // 2
        R = S // 2 - 10
        ACCENT = ROL_RENK.get(getattr(self, "_secilen_rol", "ofis"), "#58a6ff")
        TOP_BG = COLORS['card_bg']
        number_font_size = max(9, S // 12)
        digital_font_size = max(10, S // 11)

        # Dış halka
        c.create_oval(CX-R-3, CY-R-3, CX+R+3, CY+R+3,
                      fill="#1a1a2a", outline=ACCENT, width=3)
        c.create_oval(CX-R, CY-R, CX+R, CY+R,
                      fill="#0d1117", outline="#1e3a5f", width=1)

        # Dakika çizgileri
        for i in range(60):
            ang = math.radians(i * 6 - 90)
            main = (i % 5 == 0)
            r1 = R - (11 if main else 5)
            r2 = R - 2
            c.create_line(CX + r1*math.cos(ang), CY + r1*math.sin(ang),
                          CX + r2*math.cos(ang), CY + r2*math.sin(ang),
                          fill=ACCENT if main else "#1e3a5f",
                          width=3 if main else 1)

        # Rakamlar
        for i, lbl in [(0,"12"),(3,"3"),(6,"6"),(9,"9")]:
            ang = math.radians(i * 30 - 90)
            nr = R - 22
            c.create_text(CX + nr*math.cos(ang), CY + nr*math.sin(ang),
                          text=lbl, font=("Segoe UI", number_font_size, "bold"), fill="#6e7681")

        logo_img = self._get_clock_logo_image(int(R * 1.30), int(R * 0.42))
        logo_y = CY - int(R * 0.12)
        if logo_img:
            c.create_image(CX, logo_y, image=logo_img)
        else:
            c.create_text(CX, logo_y, text="MODEKS",
                          font=("Segoe UI", max(8, S // 18), "bold"),
                          fill=ACCENT)

        h = now.hour % 12
        m = now.minute
        s = now.second

        def hand(angle, length, width, color):
            ca = math.cos(angle); sa = math.sin(angle)
            px = -sa*(width/2); py = ca*(width/2)
            tx = CX+length*ca; ty = CY+length*sa
            bx = CX-10*ca; by = CY-10*sa
            c.create_polygon([bx+px, by+py,
                               CX+length*0.55*ca+px*0.3, CY+length*0.55*sa+py*0.3,
                               tx, ty,
                               CX+length*0.55*ca-px*0.3, CY+length*0.55*sa-py*0.3,
                               bx-px, by-py],
                              fill=color, outline="", smooth=True)

        hand(math.radians((h + m/60)*30 - 90), int(R*0.50), max(7, S // 18), "#e2e8f0")
        hand(math.radians((m + s/60)*6 - 90), int(R*0.68), max(4, S // 30), "#94a3b8")

        sa = math.radians(s*6 - 90)
        c.create_line(CX - 13*math.cos(sa), CY - 13*math.sin(sa),
                      CX + int(R*0.75)*math.cos(sa), CY + int(R*0.75)*math.sin(sa),
                      fill="#ef4444", width=2, capstyle="round")

        c.create_oval(CX-5, CY-5, CX+5, CY+5, fill=ACCENT, outline="")
        c.create_oval(CX-3, CY-3, CX+3, CY+3, fill="#ef4444", outline="")

        # Dijital saat
        c.create_text(CX, CY + int(R*0.52),
                      text=now.strftime("%H:%M"),
                      font=("Consolas", digital_font_size, "bold"),
                      fill="#60a5fa")

    # ──────────────────────────────────────────────────────────────
    #  AVATAR
    # ──────────────────────────────────────────────────────────────
    def _draw_avatar_placeholder(self, accent: str = "#58a6ff", initials: str = "?"):
        c = self._av_canvas
        S = _AV_SIZE
        c.delete("all")
        if PIL_OK:
            try:
                img = Image.new("RGBA", (S, S), (33, 38, 45, 255))
                draw = ImageDraw.Draw(img)
                r_hex = int(accent.lstrip("#")[0:2], 16)
                g_hex = int(accent.lstrip("#")[2:4], 16)
                b_hex = int(accent.lstrip("#")[4:6], 16)
                draw.rounded_rectangle([2, 2, S-2, S-2], radius=20,
                                        outline=(r_hex, g_hex, b_hex, 255), width=3)
                font = None
                for fp in ["C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/arial.ttf"]:
                    try:
                        font = ImageFont.truetype(fp, 32)
                        break
                    except Exception:
                        pass
                clr = (240, 246, 252, 255)
                bb = draw.textbbox((0, 0), initials, font=font) if font else (0, 0, 20, 20)
                tw, th = bb[2]-bb[0], bb[3]-bb[1]
                draw.text(((S-tw)//2, (S-th)//2 - 6), initials, fill=clr, font=font)
                draw.ellipse([6, S-22, 22, S-6],
                             fill=(33, 38, 45, 255),
                             outline=(r_hex, g_hex, b_hex, 220))
                draw.text((9, S-20), "📷", fill=(180, 180, 180, 200))
                self._av_img_ref = ImageTk.PhotoImage(img)
                c.create_image(0, 0, anchor="nw", image=self._av_img_ref)
                return
            except Exception:
                pass
        c.create_oval(0, 0, S, S, fill="#21262d", outline=accent, width=2)
        c.create_text(S//2, S//2 - 4, text=initials,
                      font=("Segoe UI", 20, "bold"), fill="#f0f6fc")
        c.create_text(S//2, S-10, text="📷", font=("Segoe UI", 8), fill="#6e7681")

    def _render_avatar_image(self, path: str, accent: str = "#58a6ff"):
        if not path or not os.path.isfile(path):
            return False
        S = _AV_SIZE
        try:
            if PIL_OK:
                img = Image.open(path).convert("RGBA")
                img = ImageOps.fit(img, (S, S), method=Image.LANCZOS)
                draw = ImageDraw.Draw(img)
                r_hex = int(accent.lstrip("#")[0:2], 16)
                g_hex = int(accent.lstrip("#")[2:4], 16)
                b_hex = int(accent.lstrip("#")[4:6], 16)
                draw.rounded_rectangle([1, 1, S-2, S-2], radius=20,
                                        outline=(r_hex, g_hex, b_hex, 255), width=3)
                self._av_img_ref = ImageTk.PhotoImage(img)
            else:
                self._av_img_ref = tk.PhotoImage(file=path)
            c = self._av_canvas
            c.delete("all")
            c.create_image(0, 0, anchor="nw", image=self._av_img_ref)
            return True
        except Exception as e:
            logger.warning("Avatar render hatası: %s", e)
            return False

    def _yukle_kullanici_avatar(self, accent: str = "#58a6ff"):
        kul = self.ent_kullanici.get().strip()
        if not kul:
            self._draw_avatar_placeholder(accent)
            self._av_name_lbl.config(text="")
            self._update_user_greeting("")
            return
        try:
            conn = self.db.get_sql_conn()
            cur = conn.cursor()
            cur.execute(
                "SELECT COUNT(*) FROM INFORMATION_SCHEMA.COLUMNS "
                "WHERE TABLE_NAME='KULLANICILAR' AND COLUMN_NAME='PROFIL_RESIM_YOLU'"
            )
            has_col = cur.fetchone()[0]
            if has_col:
                cur.execute(
                    "SELECT ISNULL(PROFIL_RESIM_YOLU,''), ISNULL(AD_SOYAD,'') "
                    "FROM KULLANICILAR WHERE KULLANICI=? AND AKTIF=1", (kul,)
                )
            else:
                cur.execute(
                    "SELECT '', ISNULL(AD_SOYAD,'') "
                    "FROM KULLANICILAR WHERE KULLANICI=? AND AKTIF=1", (kul,)
                )
            row = cur.fetchone()
            cur.close()
            if not row:
                self._draw_avatar_placeholder(accent, "?")
                self._av_name_lbl.config(text="")
                self._update_user_greeting(kul)
                return
            img_path = (row[0] or "").strip()
            ad_soyad = (row[1] or kul).strip()
            parts = ad_soyad.split()
            initials = (parts[0][0] + parts[-1][0]).upper() if len(parts) >= 2 else ad_soyad[:2].upper()
            if img_path and os.path.isfile(img_path):
                ok = self._render_avatar_image(img_path, accent)
                if not ok:
                    self._draw_avatar_placeholder(accent, initials)
            else:
                self._draw_avatar_placeholder(accent, initials)
            self._av_name_lbl.config(text=ad_soyad)
            self._update_user_greeting(ad_soyad)
        except Exception as e:
            logger.debug("Avatar yükleme: %s", e)
            self._update_user_greeting(kul)

    def _avatar_sec(self, accent: str = "#58a6ff"):
        kul = self.ent_kullanici.get().strip()
        if not kul:
            messagebox.showinfo("Bilgi", "Önce kullanıcı adını girin.", parent=self.root)
            return
        path = filedialog.askopenfilename(
            parent=self.root,
            title="Profil Fotoğrafı Seç",
            filetypes=[("Resim", "*.png *.jpg *.jpeg *.bmp *.webp"), ("Tümü", "*.*")],
        )
        if not path or not os.path.isfile(path):
            return
        self._av_img_path = path
        self._render_avatar_image(path, accent)
        try:
            conn = self.db.get_sql_conn()
            cur = conn.cursor()
            cur.execute(
                "SELECT COUNT(*) FROM INFORMATION_SCHEMA.COLUMNS "
                "WHERE TABLE_NAME='KULLANICILAR' AND COLUMN_NAME='PROFIL_RESIM_YOLU'"
            )
            if not cur.fetchone()[0]:
                cur.execute("ALTER TABLE KULLANICILAR ADD PROFIL_RESIM_YOLU NVARCHAR(255) NULL")
                conn.commit()
            cur.execute(
                "UPDATE KULLANICILAR SET PROFIL_RESIM_YOLU=? WHERE KULLANICI=?",
                (path, kul)
            )
            conn.commit()
            cur.close()
            logger.info("Profil fotoğrafı güncellendi: %s → %s", kul, path)
        except Exception as e:
            logger.warning("Avatar DB kayıt hatası: %s", e)

    # ──────────────────────────────────────────────────────────────
    #  ŞİFRE DEĞİŞTİRME DİYALOGLARI
    # ──────────────────────────────────────────────────────────────
    def _sifre_degistir_dialog(self):
        kullanici = self.ent_kullanici.get().strip()
        if not kullanici:
            messagebox.showwarning("Uyarı", "Önce kullanıcı adını girin.", parent=self.root)
            return

        ACCENT = ROL_RENK.get(getattr(self, "_secilen_rol", "ofis"), "#58a6ff")
        dlg = tk.Toplevel(self.root)
        dlg.title("Şifre Değiştir")
        dlg.configure(bg=COLORS['dark_bg'])
        dlg.resizable(False, False)
        w, h = 420, 400
        sw, sh = dlg.winfo_screenwidth(), dlg.winfo_screenheight()
        dlg.geometry(f"{w}x{h}+{(sw-w)//2}+{(sh-h)//2}")
        dlg.grab_set()
        dlg.transient(self.root)

        tk.Label(dlg, text="Şifre Değiştir", font=("Segoe UI", 16, "bold"),
                 bg=COLORS['dark_bg'], fg=COLORS['text_primary']).pack(pady=(24, 8))
        tk.Label(dlg, text=f"Kullanıcı: {kullanici}", font=("Segoe UI", 10),
                 bg=COLORS['dark_bg'], fg=COLORS['text_secondary']).pack(pady=(0, 16))

        form = tk.Frame(dlg, bg=COLORS['card_bg'], padx=28, pady=20)
        form.pack(fill="x", padx=28)

        def _row(lbl):
            tk.Label(form, text=lbl, font=("Segoe UI", 10, "bold"),
                     fg=COLORS['text_secondary'], bg=COLORS['card_bg'], anchor="w").pack(fill="x")
            e = tk.Entry(form, font=("Segoe UI", 12), bg=COLORS['input_bg'], fg=COLORS['text_primary'],
                         insertbackground=COLORS['text_primary'], relief="flat", show="●")
            e.pack(fill="x", ipady=10, pady=(4, 10))
            return e

        ent_eski = _row("Mevcut Şifre:")
        ent_yeni = _row("Yeni Şifre:")
        ent_tekrar = _row("Yeni Şifre (Tekrar):")

        lbl_hata = tk.Label(dlg, text="", font=("Segoe UI", 10), fg=COLORS['error'], bg=COLORS['dark_bg'])
        lbl_hata.pack()

        def _kaydet():
            eski = ent_eski.get().strip()
            yeni = ent_yeni.get().strip()
            tekrar = ent_tekrar.get().strip()
            if not eski or not yeni:
                lbl_hata.config(text="Tüm alanları doldurun.")
                return
            if len(yeni) < 4:
                lbl_hata.config(text="Yeni şifre en az 4 karakter olmalı.")
                return
            if yeni != tekrar:
                lbl_hata.config(text="Yeni şifreler eşleşmiyor.")
                return
            conn = None
            cur = None
            try:
                conn = self.db.get_sql_conn()
                cur = conn.cursor()
                cur.execute("SELECT SIFRE FROM KULLANICILAR WHERE KULLANICI=?", (kullanici,))
                row = cur.fetchone()
                if not row:
                    lbl_hata.config(text="Kullanıcı bulunamadı.")
                    return
                if not _verify_sifre(row[0], eski):
                    lbl_hata.config(text="Mevcut şifre hatalı.")
                    return
                cur.execute("UPDATE KULLANICILAR SET SIFRE=? WHERE KULLANICI=?",
                            (_hash_sifre(yeni), kullanici))
                conn.commit()
                messagebox.showinfo("Başarılı", "Şifre başarıyla değiştirildi.", parent=dlg)
                dlg.destroy()
            except Exception as e:
                logger.error("Şifre değiştirme hatası: %s", e)
                lbl_hata.config(text=f"Hata: {str(e)}")
                if conn:
                    try:
                        conn.rollback()
                    except Exception:
                        pass
            finally:
                if cur:
                    try:
                        cur.close()
                    except Exception:
                        pass

        tk.Button(dlg, text="🔑  ŞİFREYİ DEĞİŞTİR", font=("Segoe UI", 12, "bold"),
                  bg=ACCENT, fg="white", relief="flat", pady=12, cursor="hand2",
                  command=_kaydet, activebackground=COLORS['accent_hover']).pack(fill="x", padx=28, pady=(12, 6))
        tk.Button(dlg, text="İptal", font=("Segoe UI", 10), bg=COLORS['card_bg'], fg=COLORS['text_secondary'],
                  relief="flat", command=dlg.destroy, cursor="hand2").pack(pady=(0, 12))
        dlg.bind("<Return>", lambda e: _kaydet())
        ent_eski.focus_set()

    def _mail_sifirla_dialog(self):
        ACCENT = ROL_RENK.get(getattr(self, "_secilen_rol", "ofis"), "#58a6ff")
        dlg = tk.Toplevel(self.root)
        dlg.title("Şifre Sıfırlama")
        dlg.configure(bg=COLORS['dark_bg'])
        dlg.resizable(False, False)
        w, h = 400, 280
        sw, sh = dlg.winfo_screenwidth(), dlg.winfo_screenheight()
        dlg.geometry(f"{w}x{h}+{(sw-w)//2}+{(sh-h)//2}")
        dlg.grab_set()
        dlg.transient(self.root)

        tk.Label(dlg, text="Şifre Sıfırlama", font=("Segoe UI", 16, "bold"),
                 bg=COLORS['dark_bg'], fg=COLORS['text_primary']).pack(pady=(20, 8))
        tk.Label(dlg, text="Kullanıcı adınızı girin, şifreniz sıfırlanacaktır.",
                 font=("Segoe UI", 10), bg=COLORS['dark_bg'], fg=COLORS['text_secondary'],
                 justify="center").pack(pady=(0, 16))

        form = tk.Frame(dlg, bg=COLORS['card_bg'], padx=28, pady=16)
        form.pack(fill="x", padx=28)
        tk.Label(form, text="Kullanıcı Adı:", font=("Segoe UI", 10, "bold"),
                 fg=COLORS['text_secondary'], bg=COLORS['card_bg'], anchor="w").pack(fill="x")
        ent = tk.Entry(form, font=("Segoe UI", 12), bg=COLORS['input_bg'], fg=COLORS['text_primary'],
                       insertbackground=COLORS['text_primary'], relief="flat")
        ent.insert(0, self.ent_kullanici.get().strip())
        ent.pack(fill="x", ipady=10, pady=(4, 0))

        lbl_hata = tk.Label(dlg, text="", font=("Segoe UI", 10), fg=COLORS['error'], bg=COLORS['dark_bg'])
        lbl_hata.pack(pady=(8, 0))

        def _gonder():
            logger.info("Mail gönderme başladı")
            try:
                from config import Config
            except ImportError:
                lbl_hata.config(text="❌ config.py dosyası eksik!")
                return

            SMTP_HOST = getattr(Config, "SMTP_HOST", "smtp.gmail.com")
            SMTP_PORT = int(getattr(Config, "SMTP_PORT", 587) or 587)
            GONDEREN = str(getattr(Config, "SMTP_USER", "") or "").strip()
            SIFRE_APP = str(getattr(Config, "SMTP_APP_PASSWORD", "") or "").strip()
            ADMIN_MAIL = str(getattr(Config, "ADMIN_MAIL", "") or "").strip()
            SMTP_USE_TLS = bool(getattr(Config, "SMTP_USE_TLS", True))

            kul = ent.get().strip()
            if not kul:
                lbl_hata.config(text="Kullanıcı adı boş olamaz.")
                return
            if not all([GONDEREN, SIFRE_APP, ADMIN_MAIL]):
                lbl_hata.config(text="❌ Mail ayarları eksik! Config.py kontrol edin.")
                return

            btn_gonder.config(state="disabled", text="Gönderiliyor...")
            dlg.update()

            conn = cur = None
            try:
                conn = self.db.get_sql_conn()
                cur = conn.cursor()
                cur.execute("SELECT AD_SOYAD, ROL FROM KULLANICILAR WHERE KULLANICI=? AND AKTIF=1", (kul,))
                row = cur.fetchone()
                if not row:
                    lbl_hata.config(text="Kullanıcı bulunamadı veya pasif.")
                    btn_gonder.config(state="normal", text="📧  Gönder")
                    return

                ad_soyad = str(row[0] or kul).strip()
                rol = str(row[1] or "ofis").strip()
                alphabet = string.ascii_letters + string.digits
                yeni_sifre = "".join(secrets.choice(alphabet) for _ in range(10))
                cur.execute("UPDATE KULLANICILAR SET SIFRE=? WHERE KULLANICI=?",
                            (_hash_sifre(yeni_sifre), kul))
                conn.commit()

                try:
                    msg = MIMEMultipart("alternative")
                    msg["Subject"] = f"MODEKS — Şifre Sıfırlama: {kul}"
                    msg["From"] = GONDEREN
                    msg["To"] = ADMIN_MAIL
                    icerik = (
                        f"MODEKS Sipariş Yönetim Sistemi\nŞifre Sıfırlama Bildirimi\n{'='*40}\n\n"
                        f"  Kullanıcı Adı : {kul}\n"
                        f"  Ad Soyad      : {ad_soyad}\n"
                        f"  Rol           : {rol}\n"
                        f"  Geçici Şifre  : {yeni_sifre}\n\n"
                        "Bu geçici şifreyi ilgili kullanıcıya iletiniz.\n"
                        "MODEKS Sistem Otomatik Bildirimi\n"
                    )
                    msg.attach(MIMEText(icerik, "plain", "utf-8"))
                    try:
                        with smtplib.SMTP_SSL(SMTP_HOST, 465, timeout=15) as server:
                            server.ehlo()
                            server.login(GONDEREN, SIFRE_APP)
                            server.sendmail(GONDEREN, ADMIN_MAIL, msg.as_string())
                    except Exception:
                        with smtplib.SMTP(SMTP_HOST, 587, timeout=15) as server:
                            server.ehlo()
                            server.starttls()
                            server.ehlo()
                            server.login(GONDEREN, SIFRE_APP)
                            server.sendmail(GONDEREN, ADMIN_MAIL, msg.as_string())

                    # Telegram bildirimi
                    tg_durum = ""
                    try:
                        tg_token = str(getattr(Config, "TELEGRAM_BOT_TOKEN", "") or "").strip()
                        tg_chat_id = str(getattr(Config, "TELEGRAM_CHAT_ID", "") or "").strip()
                        if tg_token and tg_chat_id:
                            tg_mesaj = (
                                f"🔐 *MODEKS Şifre Sıfırlama*\n"
                                f"{'─'*30}\n"
                                f"👤 Kullanıcı : `{kul}`\n"
                                f"📛 Ad Soyad  : {ad_soyad}\n"
                                f"🔑 Geçici Şifre: `{yeni_sifre}`\n"
                                f"{'─'*30}\n"
                                f"Bu şifreyi ilgili kullanıcıya iletiniz."
                            )
                            import urllib.request
                            import urllib.parse
                            tg_url = f"https://api.telegram.org/bot{tg_token}/sendMessage"
                            tg_data = urllib.parse.urlencode({
                                "chat_id": tg_chat_id,
                                "text": tg_mesaj,
                                "parse_mode": "Markdown"
                            }).encode()
                            urllib.request.urlopen(tg_url, tg_data, timeout=10)
                            tg_durum = "\n📱 Telegram bildirimi gönderildi."
                        else:
                            tg_durum = "\n⚠️ Telegram token/chat_id ayarlanmamış."
                    except Exception as tg_err:
                        tg_durum = f"\n⚠️ Telegram gönderilemedi: {tg_err}"

                    messagebox.showinfo("Gönderildi ✓",
                        f"Şifre sıfırlama bildirimi gönderildi.\n\n"
                        f"Kullanıcı: {kul}\nAlıcı: {ADMIN_MAIL}\n\n"
                        f"Geçici şifre: {yeni_sifre}{tg_durum}", parent=dlg)
                    dlg.destroy()

                except smtplib.SMTPAuthenticationError:
                    lbl_hata.config(text="❌ Gmail giriş hatası! App Password kontrol edin.")
                    btn_gonder.config(state="normal", text="📧  Gönder")
                except smtplib.SMTPException as smtp_err:
                    lbl_hata.config(text=f"❌ Mail sunucu hatası: {smtp_err}")
                    btn_gonder.config(state="normal", text="📧  Gönder")
                except Exception as mail_err:
                    traceback.print_exc()
                    lbl_hata.config(text=f"❌ Mail gönderim hatası: {mail_err}")
                    btn_gonder.config(state="normal", text="📧  Gönder")

            except Exception as e:
                logger.error("Şifre sıfırlama hatası: %s", e)
                lbl_hata.config(text=f"❌ Hata: {e}")
                btn_gonder.config(state="normal", text="📧  Gönder")
                if conn:
                    try: conn.rollback()
                    except Exception as rb_e: logger.debug("Rollback hatası: %s", rb_e)
            finally:
                if cur:
                    try: cur.close()
                    except Exception as cl_e: logger.debug("Cursor kapatma hatası: %s", cl_e)

        btn_gonder = tk.Button(dlg, text="📧  Gönder", font=("Segoe UI", 12, "bold"),
                               bg=ACCENT, fg="white", relief="flat", pady=12, cursor="hand2",
                               command=_gonder, activebackground=COLORS['accent_hover'])
        btn_gonder.pack(fill="x", padx=28, pady=(8, 6))
        tk.Button(dlg, text="İptal", font=("Segoe UI", 10), bg=COLORS['card_bg'], fg=COLORS['text_secondary'],
                  relief="flat", command=dlg.destroy, cursor="hand2").pack(pady=(0, 10))
        dlg.bind("<Return>", lambda e: _gonder())
        ent.focus_set()

    def _beni_hatirla_kaydet(self, kullanici: str):
        try:
            p = pathlib.Path(os.path.dirname(__file__)) / ".." / f".remember_{getattr(self, '_secilen_rol', 'genel')}"
            if self._beni_hatirla.get():
                p.write_text(json.dumps({"kullanici": kullanici}), encoding="utf-8")
            else:
                if p.exists():
                    p.unlink()
        except Exception as e:
            logger.warning("Beni hatırla kayıt hatası: %s", e)

    def _beni_hatirla_yukle(self):
        accent = ROL_RENK.get(getattr(self, "_secilen_rol", "ofis"), "#58a6ff")
        try:
            p = pathlib.Path(os.path.dirname(__file__)) / ".." / f".remember_{getattr(self, '_secilen_rol', 'genel')}"
            if p.exists():
                data = json.loads(p.read_text(encoding="utf-8"))
                kul = data.get("kullanici", "")
                if kul:
                    self.ent_kullanici.delete(0, tk.END)
                    self.ent_kullanici.insert(0, kul)
                    self._beni_hatirla.set(True)
                    self._yukle_kullanici_avatar(accent)
                    self.ent_sifre.focus_set()
                    return
        except Exception as e:
            logger.warning("Beni hatırla yükleme hatası: %s", e)
        try:
            self.ent_kullanici.focus_set()
        except Exception as e:
            logger.debug("Focus set hatası: %s", e)

    def _cikis(self):
        """
        Login ekranindan guvenli program cikisi.
        Kullanici Cikis butonuna basarsa onay sorar ve temiz kapatir.
        """
        try:
            import tkinter.messagebox as mb

            cevap = mb.askyesno(
                "Programdan Cikis",
                "MODEKS CRM kapatilsin mi?",
                parent=self.root,
            )

            if not cevap:
                return

        except Exception:
            # Mesaj kutusu acilamazsa guvenlik icin kapatma yapma
            return

        try:
            self.root._modeks_confirmed_exit = True
            self.root._modeks_allow_exit = True
        except Exception:
            pass

        try:
            request_exit = getattr(self.root, "request_modeks_exit", None)
            if callable(request_exit):
                # MODEKS FIX: reason belirtilmediği için 'unknown' logu düşüyordu
                request_exit("exit_button")
                return
        except Exception:
            pass

        try:
            original_destroy = getattr(self.root, "_modeks_original_destroy", None)
            if callable(original_destroy):
                original_destroy()
                return
        except Exception:
            pass

        try:
            self.root.destroy()
        except Exception:
            pass

    def _giris_yap(self):
        kullanici = self.ent_kullanici.get().strip()
        sifre = self.ent_sifre.get().strip()

        if not kullanici or not sifre:
            self.lbl_hata.config(text=self._tr("login.error_empty_credentials"))
            return

        self.btn_giris.config(state="disabled", text=self._tr("login.validating"))
        self.root.update()

        conn = cur = None
        try:
            conn = self.db.get_sql_conn()
            cur = conn.cursor()
            _migrate_sifre_if_needed(conn, kullanici, sifre)

            cur.execute(
                "SELECT SIFRE, ROL, AD_SOYAD, AKTIF FROM KULLANICILAR WHERE KULLANICI = ?",
                (kullanici,)
            )
            row = cur.fetchone()

            if not row or not _verify_sifre(row[0], sifre):
                self.lbl_hata.config(text=self._tr("login.error_invalid_credentials"))
                logger.warning("Başarısız giriş denemesi: %s", kullanici)
                self.btn_giris.config(state="normal", text=self._tr("login.login_button"))
                return

            stored_hash, rol, ad_soyad, aktif = row

            if not aktif:
                self.lbl_hata.config(text=self._tr("login.error_account_disabled"))
                self.btn_giris.config(state="normal", text=self._tr("login.login_button"))
                return

            if rol != self._secilen_rol:
                self.lbl_hata.config(
                    text=self._tr("login.error_role_mismatch", role=self._role_label(rol))
                )
                self.btn_giris.config(state="normal", text=self._tr("login.login_button"))
                return

            try:
                if not str(stored_hash or "").startswith("pbkdf2_sha256$"):
                    cur.execute("UPDATE KULLANICILAR SET SIFRE=? WHERE KULLANICI=?",
                                (_hash_sifre(sifre), kullanici))
                    conn.commit()
            except Exception as upgrade_err:
                logger.warning("Şifre hash upgrade başarısız: %s", upgrade_err)

            try:
                cur.execute("UPDATE KULLANICILAR SET SON_GIRIS=GETDATE() WHERE KULLANICI=?",
                            (kullanici,))
                conn.commit()
            except Exception as upd_err:
                logger.warning("SON_GIRIS güncellenemedi: %s", upd_err)

            logger.info("Giriş başarılı: %s → %s (%s)", kullanici, rol, ad_soyad)
            self._beni_hatirla_kaydet(kullanici)
            self.root.unbind("<Return>")

            self.on_login(rol, kullanici, ad_soyad if ad_soyad else kullanici)

        except Exception as e:
            logger.error("Giriş DB hatası: %s", e)
            self.lbl_hata.config(text=f"{self._tr('login.db_error_prefix')}: {str(e)}")
            self.btn_giris.config(state="normal", text=self._tr("login.login_button"))
            self._fallback_rol_sec()
        finally:
            if cur:
                try: cur.close()
                except Exception as e: logger.debug("Cursor kapatma hatası: %s", e)

    def _fallback_rol_sec(self):
        self._root_begin_no_flash()
        self._current_view = "fallback"
        self._clear_role_hover_entries()
        for w in self.root.winfo_children():
            w.destroy()
        self.root.configure(bg=COLORS['dark_bg'])
        try:
            self.root.state("zoomed")
        except Exception:
            self.root.geometry("900x600")

        outer = tk.Frame(self.root, bg=COLORS['dark_bg'])
        outer.place(relx=0.5, rely=0.5, anchor="center")

        tk.Label(outer, text=self._tr("login.fast_login_title"),
                 font=("Segoe UI", 22, "bold"), fg=COLORS['text_primary'],
                 bg=COLORS['dark_bg']).pack(pady=(0, 8))
        tk.Label(outer, text=self._tr("login.fast_login_subtitle"),
                 font=("Segoe UI", 11), fg=COLORS['error'],
                 bg=COLORS['dark_bg']).pack(pady=(0, 30))

        grid = tk.Frame(outer, bg=COLORS['dark_bg'])
        grid.pack()

        for i, role in enumerate(ROL_BILGI):
            f = tk.Frame(grid, bg=role["bg"], cursor="hand2")
            f.grid(row=i // 3, column=i % 3, padx=16, pady=16, ipadx=24, ipady=18)
            tk.Label(f, text=self._role_label(role["key"]), font=("Segoe UI", 12, "bold"),
                     fg="white", bg=role["bg"]).pack(pady=(12, 12))
            self._register_role_hover_entry(
                f,
                lambda state, fr=f, base=role["bg"], hover=role["hover"]: self._set_fallback_role_state(
                    fr, hover if state == "hover" else base
                ),
            )

            def on_click(e, key=role["key"]):
                self._set_active_role_hover_entry(None)
                self.on_login(key, key, key)

            for widget in [f] + list(f.winfo_children()):
                widget.bind("<Button-1>", on_click)

        self.root.after(10, self._root_show_no_flash)

    def _set_fallback_role_state(self, frame, bg_color):
        frame.config(bg=bg_color)
        for child in frame.winfo_children():
            child.config(bg=bg_color)
