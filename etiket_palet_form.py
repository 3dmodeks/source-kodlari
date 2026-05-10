# MODEKS_FIX: YAZILAR_10_BUYUK - Etiket PDF/önizleme yazıları yaklaşık %10 büyütüldü, BG tarih kodu korunur.
# ui/etiket_palet_form.py
# MDS CRM — Etiket / Palet Formu (Tarih formatı dd.mm.yy, palet gönderme düzeltmesi)

import tkinter as tk
from tkinter import ttk, messagebox
import logging
import os
import re
import threading
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation
from datetime import datetime, date, timedelta
from ui.i18n import personal_greeting, tr
from ui.ui_helpers import bind_operator_status_labels, fmt_date, format_modeks_header_center_date

try:
    from config import Config
except Exception:
    Config = None

try:
    from ui.user_avatar_mixin import UserAvatarMixin
    _MIXIN_BASE_ET = UserAvatarMixin
except ImportError:
    _MIXIN_BASE_ET = object

try:
    from _shared_utils import (
        is_acil,
        uyari_metinleri,
        _ACIL_KEYS,
        format_delivery_eta,
        renk_grup_anahtari,
        sort_rows_by_color_delivery_group,
    )
except ImportError:
    def is_acil(row): return False
    def uyari_metinleri(m): return [], []
    _ACIL_KEYS = ("acil", "speshno", "spesno", "urgent", "express")
    def format_delivery_eta(*args, **kwargs): return "Teslim tarihi yok"
    def renk_grup_anahtari(*parts, fallback=""):
        for part in parts:
            text = str(part or "").strip().upper()
            if text:
                return text
        return str(fallback or "").strip().upper()
    def sort_rows_by_color_delivery_group(
        rows,
        *,
        color_key_getter,
        delivery_getter,
        urgent_getter=None,
        row_priority_getter=None,
        row_tiebreaker_getter=None,
    ):
        return list(rows), {}

try:
    from reportlab.pdfgen import canvas as rl_canvas
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.lib.utils import ImageReader
    try:
        pdfmetrics.registerFont(TTFont("EF",  "C:/Windows/Fonts/arial.ttf"))
        pdfmetrics.registerFont(TTFont("EFB", "C:/Windows/Fonts/arialbd.ttf"))
        FONT = "EF"; FONTB = "EFB"
    except Exception:
        FONT = "Helvetica"; FONTB = "Helvetica-Bold"
    HAS_PDF = True
except ImportError:
    HAS_PDF = False

logger = logging.getLogger(__name__)


def _set_cur_timeout(cur, secs=300):
    try:
        cur.timeout = int(secs)
    except Exception:
        pass
SIP_MIN = 145000
DEFAULT_SQL_QUERY_TIMEOUT = 120
PALET_PLACEHOLDERS = {"PALET NUMARASI VERİNİZ", "PALET NUMARASI VERİN"}

# Renkler
BG       = "#111b27"
BG_HDR   = "#1d2a3f"
BG_STAT  = "#183f70"
BG_PANEL = "#202d3e"
BG_CARD  = "#243446"
WHITE    = "#f3f7fb"
TEXT_DIM = "#91a4b8"
ACCENT   = "#4a96f0"
GREEN    = "#34c46a"
RED      = "#ff5d4f"
ORANGE   = "#f39b2f"
YELLOW   = "#d8aa2b"
PURPLE   = "#9d63e8"
CYAN     = "#22c7c7"
BLUE     = "#4a96f0"
INPUT_BG = "#12202f"
BORDER   = "#30445d"
TABLE_BG = "#0f3315"
TABLE_ALT = "#123e1b"
TABLE_HDR = "#23346a"
TABLE_TEXT = "#b9f5c6"
YAKLASAN_GUN = 5  # Teslim tarihi yaklaşan uyarı gün sayısı


class EtiketPaletForm(tk.Frame, _MIXIN_BASE_ET):
    REFRESH_MS = 60_000
    _mds_has_own_close = True

    def __init__(self, parent, db_manager=None,
                 on_logout=None, kullanici="", ad_soyad="", rol="etiket", host_app=None):
        super().__init__(parent, bg=BG)
        self.db_manager  = db_manager
        self.db          = db_manager
        self._db         = db_manager
        self.on_logout   = on_logout
        self.kullanici   = kullanici
        self.ad_soyad    = ad_soyad
        self.rol         = rol
        self.host_app    = host_app
        self._conn       = None
        self._renk       = None
        self._print_mode = tk.StringVar(value="dikey_logolu")
        self._loading    = False
        self._pending_refresh = False
        self._active_ops = set()
        self._refresh_job = None
        self._scroll_job  = None
        self._scroll_x    = 0
        self._alert_text  = ""
        self._all_rows_data = []
        self._metric_detail_rows = {}
        self._mem_palet_preview_job = None
        self._preview_logo_cache = {}
        self._sipno_load_job = None
        self._renk_grup_dialog = None
        self._last_key_time = 0.0  # barkod hızı algılama

        self._connect()
        self._build_ui()
        self.after(100, self._yukle_tum)
        self._schedule_refresh()

    def _tr(self, key: str, default: str | None = None, **kwargs):
        return tr(key, default=default, **kwargs)

    def _dialog_parent(self):
        try:
            top = self.winfo_toplevel()
            return top if top and top.winfo_exists() else self
        except Exception:
            return self

    def _update_header_clock(self):
        try:
            if not self.winfo_exists():
                return
            now = datetime.now()
            if getattr(self, "lbl_header_date", None) and self.lbl_header_date.winfo_exists():
                self.lbl_header_date.config(text=format_modeks_header_center_date(now))
            if getattr(self, "lbl_header_time", None) and self.lbl_header_time.winfo_exists():
                self.lbl_header_time.config(text=now.strftime("%H:%M:%S"))
            self.after(1000, self._update_header_clock)
        except Exception:
            pass

    def _focus_sipno(self):
        try:
            top = self._dialog_parent()
            if hasattr(top, "lift"):
                top.lift()
            if hasattr(top, "focus_force"):
                top.focus_force()
        except Exception:
            pass
        try:
            if self.txt_sipno.winfo_exists():
                self.txt_sipno.focus_set()
                self.txt_sipno.selection_range(0, "end")
                self.txt_sipno.icursor("end")
        except Exception:
            pass

    def _connect(self):
        if self._db is not None:
            try:
                self._conn = self._db.get_sql_conn()
                return
            except Exception as e:
                logger.warning("db_manager bağlantı: %s", e)
        try:
            import pyodbc
            sql_driver = getattr(Config, "SQL_DRIVER", "{ODBC Driver 17 for SQL Server}") if Config else "{ODBC Driver 17 for SQL Server}"
            sql_server = getattr(Config, "SQL_SERVER", r".\SQLEXPRESS") if Config else r".\SQLEXPRESS"
            sql_database = getattr(Config, "SQL_DATABASE", "movedb") if Config else "movedb"
            sql_user = str(getattr(Config, "SQL_USER", "") or "").strip() if Config else ""
            sql_password = str(getattr(Config, "SQL_PASSWORD", "") or "") if Config else ""
            use_windows_auth = bool(getattr(Config, "SQL_USE_WINDOWS_AUTH", not sql_user)) if Config else not sql_user

            conn_parts = [
                f"DRIVER={sql_driver}",
                f"SERVER={sql_server}",
                f"DATABASE={sql_database}",
            ]
            if use_windows_auth or not sql_user:
                conn_parts.append("Trusted_Connection=yes")
            else:
                conn_parts.append(f"UID={sql_user}")
                conn_parts.append(f"PWD={sql_password}")

            self._conn = pyodbc.connect(
                ";".join(conn_parts) + ";",
                autocommit=False)
            try:
                self._conn.timeout = int(
                    getattr(Config, "SQL_QUERY_TIMEOUT", DEFAULT_SQL_QUERY_TIMEOUT)
                ) if Config else DEFAULT_SQL_QUERY_TIMEOUT
            except Exception:
                pass
        except Exception as e:
            messagebox.showerror("Bağlantı Hatası", str(e))

    def _ensure_conn(self):
        if self._db is not None:
            self._conn = self._db.get_sql_conn()
            return self._conn
        try:
            is_closed = bool(getattr(self._conn, "closed", False))
        except Exception:
            is_closed = True
        if self._conn is None or is_closed:
            self._connect()
        return self._conn

    @contextmanager
    def _sql_cursor(self, *, commit: bool = False):
        if self._db is not None and hasattr(self._db, "sql_cursor"):
            with self._db.sql_cursor() as cur:
                _set_cur_timeout(cur)
                yield cur
            return

        conn = self._ensure_conn()
        cur = conn.cursor()
        _set_cur_timeout(cur)
        try:
            yield cur
            if commit:
                conn.commit()
        except Exception:
            if commit:
                try:
                    conn.rollback()
                except Exception:
                    pass
            raise
        finally:
            try:
                cur.close()
            except Exception:
                pass

    # ---------- UI KURULUMU ----------
    def _build_ui(self):
        self.pack(fill="both", expand=True)
        self._build_header()
        self._build_stat_bar()
        self._build_toolbar()
        self._build_middle()
        self._build_alert_bar()
        self._build_list()
        self._build_status_bar()

    def _make_action_button(self, parent, text, cmd, bg, *, fg=WHITE, padx=14, pady=6, font=None, width=None):
        btn = tk.Button(
            parent,
            text=text,
            font=font or ("Segoe UI", 9, "bold"),
            bg=bg,
            fg=fg,
            relief="flat",
            activebackground=bg,
            activeforeground=fg,
            bd=0,
            padx=padx,
            pady=pady,
            cursor="hand2",
            command=cmd,
        )
        if width is not None:
            btn.configure(width=width)
        return btn

    def _make_dark_entry(self, parent, width, *, font=None, validate=None, validatecommand=None, justify="center"):
        entry = tk.Entry(
            parent,
            width=width,
            font=font or ("Segoe UI", 12, "bold"),
            bg=INPUT_BG,
            fg=WHITE,
            insertbackground=WHITE,
            justify=justify,
            relief="flat",
            bd=0,
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=ACCENT,
            validate=validate or "none",
            validatecommand=validatecommand,
        )
        return entry

    def _make_metric_card(self, parent, label, init, fg, width=170):
        card = tk.Frame(parent, bg=BG_STAT, bd=0, highlightthickness=1, highlightbackground="#204e84")
        card.pack(side="left", padx=6, pady=4)
        card.configure(width=width, height=54)
        card.pack_propagate(False)
        tk.Label(card, text=label, font=("Segoe UI", 7, "bold"),
                 fg=TEXT_DIM, bg=BG_STAT, justify="center").pack(anchor="center", padx=10, pady=(6, 0))
        lbl = tk.Label(card, text=init, font=("Segoe UI", 13, "bold"),
                       fg=fg, bg=BG_STAT, justify="center")
        lbl.pack(anchor="center", padx=10, pady=(2, 0))
        lbl._metric_card = card
        return lbl

    def _bind_metric_card(self, value_label, key, title):
        card = getattr(value_label, "_metric_card", None)
        targets = [w for w in (card, value_label) if w is not None]
        if card is not None:
            targets.extend(card.winfo_children())
        for widget in targets:
            try:
                widget.configure(cursor="hand2")
                widget.bind("<Button-1>", lambda _e, k=key, t=title: self._show_metric_detail(k, t))
            except Exception:
                pass

    def _show_metric_detail(self, key, title):
        rows = list(getattr(self, "_metric_detail_rows", {}).get(key, []))
        if not rows:
            messagebox.showinfo(title, "Bu başlık için gösterilecek satır yok.", parent=self._dialog_parent())
            return

        top = tk.Toplevel(self._dialog_parent())
        top.title(title)
        top.configure(bg=BG)
        top.geometry("1180x620")
        try:
            top.transient(self.winfo_toplevel())
            top.grab_set()
        except Exception:
            pass

        total_m2 = 0.0
        for values in rows:
            try:
                total_m2 += float(str(values[8]).replace(",", ".") or 0)
            except Exception:
                pass

        header = tk.Frame(top, bg=BG_HDR, pady=12)
        header.pack(fill="x")
        tk.Label(
            header,
            text=f"{title}  |  {len(rows)} sipariş  |  {total_m2:.2f} m²",
            font=("Segoe UI", 15, "bold"),
            fg=WHITE,
            bg=BG_HDR,
        ).pack(side="left", padx=14)
        tk.Button(
            header,
            text="✕ Kapat",
            font=("Segoe UI", 10, "bold"),
            bg=RED,
            fg=WHITE,
            relief="flat",
            padx=14,
            pady=5,
            command=top.destroy,
        ).pack(side="right", padx=14)

        body = tk.Frame(top, bg=BG)
        body.pack(fill="both", expand=True, padx=10, pady=10)

        cols = ("sipno", "musteri", "model", "renk", "onay", "kesim", "etiket", "palet", "m2", "durum")
        tree = ttk.Treeview(body, columns=cols, show="headings", style="ET.Treeview")
        ysb = ttk.Scrollbar(body, orient="vertical", command=tree.yview)
        xsb = ttk.Scrollbar(body, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=ysb.set, xscrollcommand=xsb.set)
        ysb.pack(side="right", fill="y")
        xsb.pack(side="bottom", fill="x")
        tree.pack(fill="both", expand=True)

        headers = [
            ("sipno", "SipNo", 90),
            ("musteri", "Müşteri", 190),
            ("model", "Model", 140),
            ("renk", "Renk", 240),
            ("onay", "Onay", 90),
            ("kesim", "Kesim", 130),
            ("etiket", "Etiket", 130),
            ("palet", "Palet", 80),
            ("m2", "M²", 80),
            ("durum", "Durum", 300),
        ]
        for col, text, width in headers:
            tree.heading(col, text=text)
            tree.column(col, width=width, anchor="center" if col in ("sipno", "onay", "palet", "m2") else "w")

        for values in rows:
            tree.insert("", "end", values=values)

        def _load_selected(_event=None):
            sel = tree.selection()
            if not sel:
                return
            vals = tree.item(sel[0]).get("values", ())
            if vals:
                try:
                    self._siparis_yukle(str(vals[0]))
                    top.destroy()
                except Exception:
                    pass

        tree.bind("<Double-1>", _load_selected)
        tk.Label(
            top,
            text="Satıra çift tıklayınca sipariş ana forma alınır.",
            font=("Segoe UI", 9),
            fg=TEXT_DIM,
            bg=BG,
        ).pack(anchor="w", padx=12, pady=(0, 8))

    def _logo_candidates(self):
        base = os.path.dirname(__file__)
        root = os.path.dirname(base)
        return [
            os.path.join(root, "assets", "modeks_logo.png"),
            os.path.join(root, "assets", "logo.png"),
            r"C:\MDSABLON_BG\LOGO\logo.png",
            r"C:\MDSABLON_BG\LOGO\logo.jpg",
            r"C:\MDSABLON_BG\LOGO\LOGO.png",
            os.path.join(root, "modeks_logo.png"),
            os.path.join(base, "modeks_logo.png"),
            os.path.join(base, "logo.png"),
        ]

    def _find_logo_path(self):
        for path in self._logo_candidates():
            if os.path.exists(path):
                return path
        return None

    def _get_preview_logo_image(self, width: int, height: int, *, rotate: bool = False):
        key = (width, height, rotate)
        if key in self._preview_logo_cache:
            return self._preview_logo_cache[key]

        logo_path = self._find_logo_path()
        if not logo_path:
            return None

        try:
            from PIL import Image as _I, ImageTk as _IT

            img = _I.open(logo_path).convert("RGBA")
            if rotate:
                img = img.rotate(90, expand=True)
            img = img.resize((max(1, width), max(1, height)), _I.LANCZOS)
            tk_img = _IT.PhotoImage(img)
            self._preview_logo_cache[key] = tk_img
            return tk_img
        except Exception:
            return None

    def _build_header(self):
        hdr = tk.Frame(self, bg=BG_HDR, height=112)
        hdr.pack(fill="x")
        hdr.pack_propagate(False)

        sol = tk.Frame(hdr, bg=BG_HDR)
        sol.pack(side="left", anchor="nw", padx=12, pady=(4, 8))

        logo_col = tk.Frame(sol, bg=BG_HDR)
        logo_col.pack(side="left", anchor="n", padx=(0, 12))

        self._logo_ref = None
        try:
            from PIL import Image as _I, ImageTk as _IT
            for _lp in self._logo_candidates():
                if os.path.exists(_lp):
                    _img = _I.open(_lp)
                    _h = 52; _w = int(_img.width * _h / _img.height)
                    self._logo_ref = _IT.PhotoImage(_img.resize((_w, _h), _I.LANCZOS))
                    tk.Label(logo_col, image=self._logo_ref, bg=BG_HDR, bd=0).pack(anchor="w")
                    break
        except Exception:
            pass
        if not self._logo_ref:
            tk.Label(logo_col, text="MODEKS", font=("Segoe UI", 16, "bold"),
                     fg=ACCENT, bg=BG_HDR).pack(anchor="w")

        mid = tk.Frame(sol, bg=BG_HDR)
        mid.pack(side="left", anchor="n", pady=(4, 0))
        tk.Label(mid, text=self._tr("etiket.title", default="BUGÜN ETİKET PALET YAPILAN"),
                 font=("Segoe UI", 17, "bold"), fg=GREEN, bg=BG_HDR, anchor="w").pack(anchor="w")
        tk.Label(mid, text=self._tr("etiket.subtitle", default="Etiket / Palet Yönetimi"),
                 font=("Segoe UI", 9), fg="#d4dde7", bg=BG_HDR, anchor="w").pack(anchor="w")
        self._greeting_lbl = tk.Label(
            mid,
            text=personal_greeting(self.ad_soyad or self.kullanici or "Kullanıcı"),
            font=("Segoe UI", 14, "bold"),
            fg="#60a5fa",
            bg=BG_HDR,
            anchor="w",
        )
        self._greeting_lbl.pack(anchor="w", pady=(4, 0))

        center_col = tk.Frame(hdr, bg=BG_HDR)
        center_col.pack(side="left", expand=True, fill="both", pady=(10, 4))
        self.lbl_header_date = tk.Label(
            center_col,
            text="",
            font=("Segoe UI", 25, "bold"),
            fg=WHITE,
            bg=BG_HDR,
            anchor="center",
            justify="center",
        )
        self.lbl_header_date.pack(anchor="center")
        self.lbl_header_time = tk.Label(
            center_col,
            text="",
            font=("Segoe UI", 25, "bold"),
            fg=WHITE,
            bg=BG_HDR,
            anchor="center",
            justify="center",
        )
        self.lbl_header_time.pack(anchor="center")

        sag = tk.Frame(hdr, bg=BG_HDR)
        sag.pack(side="right", anchor="ne", padx=12, pady=(6, 8))

        top_row = tk.Frame(sag, bg=BG_HDR)
        top_row.pack(anchor="e")

        status_host = tk.Frame(top_row, bg=BG_HDR)
        status_host.pack(side="left", padx=(0, 12))

        avatar_host = tk.Frame(top_row, bg=BG_HDR)
        avatar_host.pack(side="left", padx=(0, 10))

        if self.on_logout:
            self._make_action_button(
                top_row,
                self._tr("etiket.exit", default="✖ ÇIKIŞ"),
                self.on_logout,
                RED,
                padx=12,
                pady=5,
            ).pack(side="left", anchor="e")

        if self.host_app is not None:
            status_row = tk.Frame(status_host, bg=BG_HDR)
            status_row.pack(anchor="e", pady=(10, 0))
            self.lbl_status_firebird_header = tk.Label(
                status_row,
                text="FB: ...",
                font=("Segoe UI", 9, "bold"),
                fg="#d29922",
                bg=BG_HDR,
            )
            self.lbl_status_firebird_header.pack(side="left", padx=(0, 8))
            self.lbl_status_sql_header = tk.Label(
                status_row,
                text="SQL: ...",
                font=("Segoe UI", 9, "bold"),
                fg="#d29922",
                bg=BG_HDR,
            )
            self.lbl_status_sql_header.pack(side="left")
            bind_operator_status_labels(
                self.host_app,
                sql_label=self.lbl_status_sql_header,
                firebird_label=self.lbl_status_firebird_header,
            )

        try:
            av = self.build_user_avatar_widget(avatar_host, bg=BG_HDR, size=40)
            av.pack(anchor="e")
        except Exception:
            tk.Label(avatar_host, text=self.ad_soyad or "Kullanıcı",
                     font=("Segoe UI", 9, "bold"), fg=WHITE, bg=BG_HDR).pack(anchor="e")

        self._update_header_clock()

        tk.Frame(self, bg=ACCENT, height=2).pack(fill="x")

    def _build_stat_bar(self):
        stat_bar = tk.Frame(self, bg=BG_STAT)
        stat_bar.pack(fill="x", padx=10, pady=(6, 0))
        stat_bar.grid_columnconfigure(0, weight=1)
        stat_bar.grid_columnconfigure(1, weight=0)
        stat_bar.grid_columnconfigure(2, weight=1)

        left_mirror = tk.Frame(stat_bar, bg=BG_STAT, width=220)
        left_mirror.grid(row=0, column=0, sticky="w")
        left_mirror.grid_propagate(False)

        left = tk.Frame(stat_bar, bg=BG_STAT)
        left.grid(row=0, column=1)

        self.lbl_kesilecek_m2 = self._make_metric_card(
            left, self._tr("etiket.stat.to_cut", default="KESİLECEK m²"), "0.00 m²", ORANGE, width=170
        )
        self.lbl_etiketlenecek_m2 = self._make_metric_card(
            left, self._tr("etiket.stat.to_label", default="KESİLMİŞ / ETİKET"), "0.00 m²", YELLOW, width=170
        )
        self.lbl_onay_bekleyen_m2 = self._make_metric_card(
            left, self._tr("etiket.stat.awaiting_approval", default="ONAY BEKLEYEN m²"), "0.00 m²", RED, width=170
        )
        self.lbl_membrana_hazir_m2 = self._make_metric_card(
            left, "MEMBRANA HAZIR", "0.00 m²", GREEN, width=170
        )
        self.lbl_bugun = self._make_metric_card(
            left, self._tr("etiket.stat.today", default="BUGÜN ETİKETLENEN"), "0.00 m²", GREEN, width=170
        )
        self.lbl_bugun_adet = self._make_metric_card(
            left, self._tr("etiket.stat.today_qty", default="BUGÜN ETİKET ADET"), "0", GREEN, width=155
        )
        self.lbl_bugun_oran = self._make_metric_card(
            left, "BUGÜN ETİKET / m²", "—", CYAN, width=155
        )

        self._bind_metric_card(self.lbl_kesilecek_m2, "kesilecek", "Kesilecek m² İçeriği")
        self._bind_metric_card(self.lbl_etiketlenecek_m2, "etiketlenecek", "Kesilmiş / Etiket İçeriği")
        self._bind_metric_card(self.lbl_onay_bekleyen_m2, "onay_bekleyen", "Onay Bekleyen İçeriği")
        self._bind_metric_card(self.lbl_membrana_hazir_m2, "membrana_hazir", "Membrana Hazır İçeriği")
        self._bind_metric_card(self.lbl_bugun, "bugun_etiketlenen", "Bugün Etiketlenen İçeriği")
        self._bind_metric_card(self.lbl_bugun_adet, "bugun_etiketlenen", "Bugün Etiketlenen İçeriği")
        self._bind_metric_card(self.lbl_bugun_oran, "bugun_etiketlenen", "Bugün Etiketlenen İçeriği")

        # Son Okutulan
        son_fr = tk.Frame(stat_bar, bg=BG_STAT, width=220, padx=14, pady=8)
        son_fr.grid(row=0, column=2, sticky="e")
        son_fr.grid_propagate(False)
        son_inner = tk.Frame(son_fr, bg=BG_STAT)
        son_inner.pack(side="right")
        tk.Label(son_inner, text=self._tr("etiket.last_scanned", default="SON OKUTULAN"),
                 font=("Segoe UI", 8), fg=TEXT_DIM, bg=BG_STAT).pack(anchor="e")
        self.lbl_son_okutulan = tk.Label(son_inner, text="—",
                                         font=("Segoe UI", 13, "bold"),
                                         fg="#d9e6f2", bg=BG_STAT)
        self.lbl_son_okutulan.pack(anchor="e")


    def _build_toolbar(self):
        bar = tk.Frame(self, bg=BG_PANEL, pady=8)
        bar.pack(fill="x", padx=0)

        form_row = tk.Frame(bar, bg=BG_PANEL)
        form_row.pack(side="left", padx=14, pady=(0, 2))

        tk.Label(form_row, text=self._tr("etiket.order_no", default="Sipariş No:"), font=("Segoe UI", 11, "bold"),
                 fg=WHITE, bg=BG_PANEL).pack(side="left", padx=(4, 6))
        vcmd = (self.register(lambda v: len(v) <= 6), "%P")
        self.txt_sipno = self._make_dark_entry(form_row, 12, font=("Segoe UI", 15, "bold"),
                                               validate="key", validatecommand=vcmd)
        self.txt_sipno.pack(side="left", padx=(0, 18), ipady=7)
        self.txt_sipno.bind("<KeyPress>",   self._on_sipno_keypress)
        self.txt_sipno.bind("<Return>",     self._on_sipno_return)
        self.txt_sipno.bind("<KeyRelease>", self._on_sipno_key)
        self.txt_sipno.bind("<KeyRelease>", lambda e: self.after(10, self._preview_guncelle), add="+")
        self.txt_sipno.focus_set()

        tk.Label(form_row, text=self._tr("etiket.pallet_no", default="Palet No:"), font=("Segoe UI", 11, "bold"),
                 fg=WHITE, bg=BG_PANEL).pack(side="left", padx=(0, 6))
        self.txt_palet = self._make_dark_entry(form_row, 13, font=("Segoe UI", 15, "bold"), justify="center")
        self.txt_palet.pack(side="left", padx=(0, 18), ipady=7)
        self.txt_palet.bind("<FocusIn>", self._clear_placeholder)
        self.txt_palet.bind("<KeyRelease>", lambda e: self.after(10, self._preview_guncelle))

        btn_row = tk.Frame(bar, bg=BG_PANEL)
        btn_row.pack(side="left", padx=(8, 0), pady=(1, 0))

        self._make_action_button(
            btn_row, self._tr("etiket.print_label", default="🖨 ETİKET YAZDIR"), self._yazdir_secilenle, PURPLE
        ).pack(side="left", padx=4)
        self._make_action_button(
            btn_row, self._tr("etiket.pdf_preview", default="📄 PDF GÖSTER"), self._pdf_preview, "#1fa87a"
        ).pack(side="left", padx=4)
        self._make_action_button(
            btn_row, self._tr("etiket.update_pallet", default="💾 PALET GÜNCELLE"), self._palet_guncelle, GREEN
        ).pack(side="left", padx=4)
        self._make_action_button(
            btn_row, self._tr("etiket.clear", default="🗑 TEMİZLE"), self._temizle_tam, RED
        ).pack(side="left", padx=4)
        self._make_action_button(
            btn_row, "📋 Membrana Hazır Olanlar", self._goster_membrana_hazir_ozet, "#2ea36e"
        ).pack(side="left", padx=(10, 6))

        self._filtre_mod = tk.StringVar(value="TUMU")
        for txt, val, bg in [("🔆 PARLAK", "PARLAK", "#d4a017"),
                             ("🔅 MAT",    "MAT",    "#5d6d7e"),
                             ("⬜ TÜMÜ",   "TUMU",   "#27ae60")]:
            rb = tk.Radiobutton(
                btn_row,
                text=txt,
                variable=self._filtre_mod,
                value=val,
                bg=bg,
                fg=WHITE,
                selectcolor=bg,
                activebackground=bg,
                activeforeground=WHITE,
                font=("Segoe UI", 9, "bold"),
                padx=10,
                pady=4,
                relief="flat",
                cursor="hand2",
                indicatoron=False,
                command=self._filtrele,
            )
            rb.pack(side="left", padx=2)


    def _build_middle(self):
        outer = tk.Frame(self, bg=BG)
        outer.pack(fill="x", padx=8, pady=(4, 0))

        # DURUMLAR paneli kaldırıldı; eski sayaç kodları hata vermesin diye boş bırakıldı.
        self._stat_lbls = {}

        left_cols = tk.Frame(outer, bg=BG)
        left_cols.pack(side="left", fill="both", expand=True)

        # Görsel bozulma fix:
        # - MEMBRANA / TUTKAL paneli tekrar genişletildi; Gönder/Al butonları kesilmez.
        # - PALET TAŞI orta alanda dengeli kalır.
        # - YAZDIRMA MODU sağa genişler ama formu ezmez.
        left_cols.grid_columnconfigure(0, weight=6, uniform="etiket_mid")
        left_cols.grid_columnconfigure(1, weight=4, uniform="etiket_mid")
        left_cols.grid_columnconfigure(2, weight=6, uniform="etiket_mid")
        left_cols.grid_rowconfigure(0, weight=1)

        mem_wrap = tk.Frame(left_cols, bg=BG)
        mem_wrap.grid(row=0, column=0, sticky="nsew", padx=(0, 6), pady=3)

        tasi_wrap = tk.Frame(left_cols, bg=BG)
        tasi_wrap.grid(row=0, column=1, sticky="nsew", padx=3, pady=3)

        print_wrap = tk.Frame(left_cols, bg=BG)
        print_wrap.grid(row=0, column=2, sticky="nsew", padx=(6, 0), pady=3)

        self._build_membrana_panel(mem_wrap)
        self._build_tasi_panel(tasi_wrap)
        self._build_print_panel(print_wrap)

    def _build_membrana_panel(self, parent):
        fr = tk.LabelFrame(
            parent,
            text=self._tr("etiket.panel.glue", default=" MEMBRANA / TUTKAL "),
            font=("Segoe UI", 10, "bold"),
            fg=ACCENT,
            bg=BG_CARD,
            bd=1,
            relief="groove",
            highlightthickness=1,
            highlightbackground=BORDER,
            padx=12,
            pady=12,
        )
        fr.pack(fill="both", expand=True)

        body = tk.Frame(fr, bg=BG_CARD)
        body.pack(fill="both", expand=True)
        body.grid_columnconfigure(0, weight=1)
        body.grid_columnconfigure(1, weight=1)

        def make_row(host, label, btn_text, btn_cmd, btn_color, *, label_fg=TEXT_DIM):
            row = tk.Frame(host, bg=BG_CARD)
            row.pack(fill="x", padx=4, pady=8)

            tk.Label(
                row,
                text=label,
                font=("Segoe UI", 9, "bold"),
                fg=label_fg,
                bg=BG_CARD,
                width=11,
                anchor="w",
            ).pack(side="left", padx=(0, 6))

            ent = tk.Entry(
                row,
                font=("Courier New", 12, "bold"),
                width=10,
                bg=INPUT_BG,
                fg=WHITE,
                relief="flat",
                insertbackground=WHITE,
                justify="center",
            )
            ent.pack(side="left", fill="x", expand=True, padx=(0, 8), ipady=6)

            # Butonlar artık kesilmez: sabit piksel genişliğine yakın, tam yazı görünür.
            btn = tk.Button(
                row,
                text=btn_text,
                font=("Segoe UI", 9, "bold"),
                bg=btn_color,
                fg=WHITE,
                relief="flat",
                activebackground=btn_color,
                activeforeground=WHITE,
                bd=0,
                padx=10,
                pady=6,
                cursor="hand2",
                command=btn_cmd,
                width=8,
            )
            btn.pack(side="left")
            return ent

        left = tk.Frame(body, bg=BG_CARD)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        right = tk.Frame(body, bg=BG_CARD)
        right.grid(row=0, column=1, sticky="nsew", padx=(8, 0))

        self.ent_mem_palet = make_row(left, "Palet No ile:", "Gönder", self._membrana_palet, CYAN)
        self.ent_mem_geri = make_row(left, "← Geri Al:", "Al", self._membrana_geri_al, RED, label_fg=RED)

        self.ent_mem_sip = make_row(right, "Sipariş No ile:", "Gönder", self._membrana_siparis, ACCENT)
        self.ent_mem_geri_sip = make_row(right, "Sip Geri:", "Sip Al", self._membrana_geri_sip, "#e67e22", label_fg=RED)

        self.lbl_mem_msg = tk.Label(
            fr,
            text="",
            font=("Segoe UI", 9),
            fg=GREEN,
            bg=BG_CARD,
            anchor="w",
        )
        self.lbl_mem_msg.pack(fill="x", pady=(2, 0))

        self.ent_mem_palet.bind("<Return>", lambda e: self._membrana_palet())
        self.ent_mem_palet.bind("<KeyRelease>", self._schedule_mem_palet_preview, add="+")
        self.ent_mem_palet.bind("<FocusOut>", self._schedule_mem_palet_preview, add="+")
        self.ent_mem_sip.bind("<Return>", lambda e: self._membrana_siparis())
        self.ent_mem_geri.bind("<Return>", lambda e: self._membrana_geri_al())
        self.ent_mem_geri_sip.bind("<Return>", lambda e: self._membrana_geri_sip())

    def _build_tasi_panel(self, parent):
        fr = tk.LabelFrame(
            parent,
            text=self._tr("etiket.panel.move", default=" PALET TAŞI "),
            font=("Segoe UI", 10, "bold"),
            fg=PURPLE,
            bg=BG_CARD,
            bd=1,
            relief="groove",
            highlightthickness=1,
            highlightbackground=BORDER,
            padx=14,
            pady=12,
        )
        fr.pack(fill="both", expand=True)

        body = tk.Frame(fr, bg=BG_CARD)
        body.pack(fill="both", expand=True)
        body.grid_columnconfigure(0, weight=1)
        body.grid_columnconfigure(1, weight=1)

        def lbl_ent(parent_host, label, bg_c):
            r = tk.Frame(parent_host, bg=BG_CARD)
            tk.Label(
                r,
                text=label,
                font=("Segoe UI", 10, "bold"),
                fg=TEXT_DIM,
                bg=BG_CARD,
                width=7,
                anchor="e",
            ).pack(side="left", padx=(0, 6))
            e = tk.Entry(
                r,
                font=("Courier New", 13, "bold"),
                width=10,
                bg=bg_c,
                fg=WHITE,
                relief="flat",
                insertbackground=WHITE,
                justify="center",
            )
            e.pack(side="left", ipady=7)
            return r, e

        row_top = tk.Frame(body, bg=BG_CARD)
        row_top.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(6, 10))
        row_top.grid_columnconfigure(0, weight=1)
        row_top.grid_columnconfigure(1, weight=1)

        src_host = tk.Frame(row_top, bg=BG_CARD)
        src_host.grid(row=0, column=0, sticky="w", padx=(4, 10))
        dst_host = tk.Frame(row_top, bg=BG_CARD)
        dst_host.grid(row=0, column=1, sticky="e", padx=(10, 4))

        src_block, self.ent_tasi_a = lbl_ent(src_host, "Kaynak:", "#3a1a00")
        src_block.pack(anchor="w")
        dst_block, self.ent_tasi_b = lbl_ent(dst_host, "Hedef:", "#0a2a0a")
        dst_block.pack(anchor="e")

        self._make_action_button(
            body,
            "🔄 TAŞI",
            self._palet_tasi,
            PURPLE,
            font=("Segoe UI", 12, "bold"),
            padx=26,
            pady=10,
            width=10,
        ).grid(row=1, column=0, columnspan=2, pady=(8, 6))

        self.lbl_tasi_msg = tk.Label(
            body,
            text="",
            font=("Segoe UI", 9),
            fg=PURPLE,
            bg=BG_CARD,
        )
        self.lbl_tasi_msg.grid(row=2, column=0, columnspan=2, pady=(2, 0))

    def _build_print_panel(self, parent):
        fr = tk.Frame(
            parent,
            bg=BG_CARD,
            padx=10,
            pady=8,
            highlightthickness=1,
            highlightbackground=BORDER
        )
        fr.pack(fill="both", expand=True)

        tk.Label(
            fr,
            text=self._tr("etiket.print_mode", default="Yazdırma Modu:"),
            font=("Segoe UI", 10, "bold"),
            fg=WHITE,
            bg=BG_CARD
        ).pack(anchor="w", pady=(0, 6))

        body = tk.Frame(fr, bg=BG_CARD)
        body.pack(fill="both", expand=True)

        # Sol seçim alanı sabit, sağ 80x50 önizleme dengeli.
        body.grid_columnconfigure(0, weight=0)
        body.grid_columnconfigure(1, weight=1)
        body.grid_rowconfigure(0, weight=1)

        rf = tk.Frame(body, bg=BG_CARD)
        rf.grid(row=0, column=0, sticky="nw", padx=(0, 12))

        for i, (txt, val) in enumerate([
            ("D.Logolu",  "dikey_logolu"),
            ("D.Logosuz", "dikey_logosuz"),
            ("Y.Logolu",  "yatay_logolu"),
            ("Y.Logosuz", "yatay_logosuz")
        ]):
            tk.Radiobutton(
                rf,
                text=txt,
                variable=self._print_mode,
                value=val,
                bg=BG_CARD,
                fg=WHITE,
                selectcolor="#34495e",
                activebackground=BG_CARD,
                activeforeground=WHITE,
                font=("Segoe UI", 8, "bold"),
                command=self._preview_guncelle,
                cursor="hand2"
            ).grid(row=i // 2, column=i % 2, sticky="w", padx=4, pady=4)

        prev_wrap = tk.Frame(body, bg=BG_CARD)
        prev_wrap.grid(row=0, column=1, sticky="nsew")
        prev_wrap.grid_columnconfigure(0, weight=1)
        prev_wrap.grid_rowconfigure(0, weight=1)

        # 80x50 oran: 1.60 — formu bozmayan dengeli boy.
        self._prev_canvas = tk.Canvas(
            prev_wrap,
            width=360,
            height=225,
            bg="#2c3e50",
            highlightthickness=1,
            highlightbackground="#3f5870"
        )
        self._prev_canvas.grid(row=0, column=0, sticky="e", padx=(0, 0), pady=(0, 0))

        self.after(50, self._preview_guncelle)

    def _build_durumlar(self, parent):
        fr = tk.Frame(parent, bg=BG_PANEL, width=186, highlightthickness=1, highlightbackground=BORDER)
        fr.pack(side="right", fill="y", padx=(6, 0), pady=3)
        fr.pack_propagate(False)

        tk.Label(
            fr,
            text=self._tr("etiket.panel.statuses", default="DURUMLAR"),
            font=("Segoe UI", 9, "bold"),
            fg=WHITE,
            bg=BG_PANEL,
        ).pack(pady=(10, 6))

        self._stat_lbls = {}
        for baslik, renk in [
            ("PRESS HAZIR", "#4CAF50"),
            ("ONAY BEKLİYOR", "#F44336"),
            ("CNC KESİMDE", "#2196F3"),
            ("ETİKET HAZIR", "#FF9800"),
            ("TOPLAM", "#607D8B"),
        ]:
            row = tk.Frame(fr, bg=BG_PANEL)
            row.pack(fill="x", padx=6, pady=3)
            tk.Label(
                row,
                text=baslik,
                font=("Segoe UI", 8, "bold"),
                fg=WHITE,
                bg=renk,
                anchor="w",
                padx=5,
                pady=3,
            ).pack(side="left", fill="x", expand=True)
            lbl = tk.Label(
                row,
                text="0.00",
                font=("Segoe UI", 8, "bold"),
                fg=WHITE,
                bg="#2b3d52",
                width=8,
                anchor="e",
                padx=4,
                pady=3,
            )
            lbl.pack(side="right")
            self._stat_lbls[baslik] = lbl

    def _build_alert_bar(self):
        # Kayan yazı bandı (ticker) - tam şerit
        self._ticker_frame = tk.Frame(self, bg="#1a0a00", height=36)
        self._ticker_frame.pack(fill="x", padx=0, pady=(0, 0))
        self._ticker_frame.pack_propagate(False)

        # Sol ikon
        tk.Label(self._ticker_frame, text="!",
                 font=("Segoe UI", 16, "bold"),
                 fg=YELLOW, bg="#1a0a00", width=2
                 ).pack(side="left", padx=(8, 0))

        # Kayan yazı canvas
        self._ticker_canvas = tk.Canvas(self._ticker_frame,
                                        bg="#1a0a00", bd=0,
                                        highlightthickness=0,
                                        height=36)
        self._ticker_canvas.pack(side="left", fill="both", expand=True)

        # Ticker değişkenleri
        self._ticker_text = self._tr("etiket.ticker_default", default="ETİKET / PALET İŞLEMLERİ İÇİN BARKOD OKUTUNUZ.")
        self._ticker_pos = 1500
        self._ticker_speed = 1
        self._ticker_running = False

        # Canvas text item oluştur
        self._ticker_label = self._ticker_canvas.create_text(
            1500, 18, text=self._ticker_text, fill=YELLOW,
            font=("Segoe UI", 11, "bold"), anchor="w"
        )

        # Başlangıçtaki default mesajla ticker'ı başlat
        self.after(200, lambda: self._start_ticker_internal([self._tr("etiket.ticker_default", default="ETİKET / PALET İŞLEMLERİ İÇİN BARKOD OKUTUNUZ.")]))

        self._alert_bar = self._ticker_frame  # Geriye uyumlu referans

    # ---------- KAYAN UYARI BANDI (TICKER) ----------
    def _start_ticker_internal(self, messages):
        """Ticker'ı dahili olarak başlatır"""
        try:
            if not hasattr(self, '_ticker_canvas'):
                return
            if not self._ticker_canvas.winfo_exists():
                return

            if not messages:
                messages = [self._tr("etiket.ticker_default", default="ETİKET / PALET İŞLEMLERİ İÇİN BARKOD OKUTUNUZ.")]

            # Mesajları | ile ayır ve döngü için tekrar
            full_text = "   |   ".join(messages)
            self._ticker_text = full_text + "     " + full_text

            # Canvas'daki eski metni sil
            self._ticker_canvas.delete("all")

            # Yeni metni oluştur - sağdan başla
            self._ticker_label = self._ticker_canvas.create_text(
                1500, 18, text=self._ticker_text, fill=YELLOW,
                font=("Segoe UI", 11, "bold"), anchor="w"
            )

            # Başlangıç pozisyonu
            self._ticker_pos = 1500
            self._ticker_running = True
            self._animate_ticker()
        except Exception:
            pass

    def _start_ticker(self, messages):
        """Ticker'ı başlatır ve verilen mesajlarla günceller - thread-safe"""
        self.after(10, lambda: self._start_ticker_internal(messages))

    def _animate_ticker(self):
        """Ticker animasyonu"""
        if not self._ticker_running:
            return

        try:
            if not hasattr(self, '_ticker_canvas'):
                return
            if not self._ticker_canvas.winfo_exists():
                return

            # Pozisyonu güncelle
            self._ticker_pos -= self._ticker_speed

            # Metin genişliğini hesapla (yaklaşık)
            text_width = len(self._ticker_text) * 7

            # Sona gelince başa dön
            if self._ticker_pos < -text_width:
                self._ticker_pos = 1500

            # Canvas'i güncelle
            self._ticker_canvas.delete("all")
            self._ticker_label = self._ticker_canvas.create_text(
                self._ticker_pos, 18, text=self._ticker_text, fill=YELLOW,
                font=("Segoe UI", 11, "bold"), anchor="w"
            )

            # Sonraki animasyon
            self.after(45, self._animate_ticker)
        except Exception:
            pass

    def _stop_ticker(self):
        """Ticker'ı durdurur"""
        self._ticker_running = False

    def _update_ticker_messages(self, messages):
        """Ticker mesajlarını günceller"""
        if not messages:
            messages = [self._tr("etiket.ticker_default", default="ETİKET / PALET İŞLEMLERİ İÇİN BARKOD OKUTUNUZ.")]
        self._start_ticker(messages)

    def _load_ticker_messages(self, rows, today):
        """Ticker için acil sipariş mesajlarını oluşturur"""
        mesajlar = []

        def _chk_acil_str(s):
            if not s:
                return False
            sl = str(s).lower().strip().replace("ı", "i").replace("ş", "s")
            return any(k in sl for k in _ACIL_KEYS)

        for r in rows:
            if len(r) >= 13:
                sno, mus, model, renk, onay, kesim_t, palet, m2, sip_t, onay_dt, renk2, tes_t, turu = r[:13]
            elif len(r) >= 12:
                sno, mus, renk, onay, kesim_t, palet, m2, sip_t, onay_dt, renk2, tes_t, turu = r[:12]
            else:
                continue

            if not tes_t:
                continue

            try:
                tes_date = tes_t.date() if hasattr(tes_t, 'date') else tes_t
                kalan = (tes_date - today).days
            except Exception:
                continue

            # Geciken siparişler
            if kalan < 0:
                mesajlar.append(f"#{sno} -> {-kalan} gun GECIKTI")
            # Yaklaşan acil siparişler
            elif kalan <= YAKLASAN_GUN:
                if _chk_acil_str(turu) or _chk_acil_str(renk2):
                    mesajlar.append(f"#{sno} -> {kalan} gun KALDI (ACIL)")

        if not mesajlar:
            mesajlar = [self._tr("etiket.ticker_default", default="ETİKET / PALET İŞLEMLERİ İÇİN BARKOD OKUTUNUZ.")]

        self._update_ticker_messages(mesajlar)

    # Not: Eski _start_scroll ve _do_scroll metodları kaldırıldı
    # Ticker sistemi artık _animate_ticker ile canvas tabanlı çalışıyor


    def _build_list(self):
        bar = tk.Frame(self, bg=BG_PANEL)
        bar.pack(fill="x", padx=8, pady=(4, 0))

        tk.Label(bar, text="🔍", font=("Segoe UI", 11), bg=BG_PANEL, fg=WHITE
                 ).pack(side="left", padx=(8, 2))
        self._ara_var = tk.StringVar()
        ara_ent = tk.Entry(bar, textvariable=self._ara_var, width=28,
                           font=("Segoe UI", 11), bg=INPUT_BG, fg=WHITE,
                           insertbackground=WHITE, relief="flat")
        ara_ent.pack(side="left", ipady=4, padx=(0, 8))
        ara_ent.bind("<KeyRelease>", self._filtrele)

        tk.Button(bar, text=self._tr("etiket.refresh", default="↻ YENİLE"), font=("Segoe UI", 9, "bold"),
                  bg=ACCENT, fg=WHITE, relief="flat", padx=10, pady=4,
                  cursor="hand2", command=self._yukle_tum).pack(side="right", padx=8)

        lf = tk.Frame(self, bg=BG)
        lf.pack(fill="both", expand=True, padx=8, pady=(2, 0))

        cols = ("SipNo", "Müşteri", "Model", "Renk", "Onay", "Kesim", "Etiket", "Palet", "M²", "Durum")
        widths = [80, 180, 90, 190, 80, 120, 90, 60, 60, 270]
        self._tree_cols = cols
        self._tree_col_widths = widths
        self._tree_base_widths = list(widths)
        self._tree_base_total_width = sum(widths)

        content_wrap = tk.Frame(lf, bg=BG)
        content_wrap.pack(fill="both", expand=True)

        filter_canvas = tk.Canvas(
            content_wrap,
            bg=BG_PANEL,
            height=30,
            highlightthickness=0,
            bd=0,
        )
        filter_canvas.pack(fill="x", side="top")

        filter_inner = tk.Frame(filter_canvas, bg=BG_PANEL)
        filter_window = filter_canvas.create_window((0, 0), window=filter_inner, anchor="nw")

        self._filter_canvas = filter_canvas
        self._filter_inner = filter_inner
        self._filter_window = filter_window
        self._filter_holders = {}
        self._column_filter_vars = {}
        self._column_filter_entries = {}

        for col, w in zip(cols, widths):
            holder = tk.Frame(
                filter_inner,
                bg=BG_PANEL,
                width=w,
                height=30,
                highlightthickness=1,
                highlightbackground="#29435c",
                highlightcolor="#29435c",
                bd=0,
            )
            holder.pack(side="left", fill="y")
            holder.pack_propagate(False)

            var = tk.StringVar()
            self._column_filter_vars[col] = var
            self._filter_holders[col] = holder

            ent = tk.Entry(
                holder,
                textvariable=var,
                font=("Segoe UI", 9),
                bg="white",
                fg="black",
                insertbackground="black",
                relief="flat",
                justify="left",
                bd=0,
            )
            ent.pack(fill="both", expand=True, padx=1, pady=1)
            ent.bind("<KeyRelease>", self._filtrele)
            self._column_filter_entries[col] = ent

        filter_inner.update_idletasks()
        filter_canvas.configure(scrollregion=(0, 0, self._tree_base_total_width, 30))

        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("ET.Treeview",
                        background=TABLE_BG, foreground=TABLE_TEXT,
                        fieldbackground=TABLE_BG, font=("Segoe UI", 10),
                        rowheight=27, borderwidth=0)
        style.configure("ET.Treeview.Heading",
                        background=TABLE_HDR, foreground="#8ec3ff",
                        font=("Segoe UI", 9, "bold"), relief="flat")
        style.map("ET.Treeview", background=[("selected", "#2862d1")], foreground=[("selected", "white")])

        table_body = tk.Frame(content_wrap, bg=BG)
        table_body.pack(fill="both", expand=True)

        vsb = ttk.Scrollbar(table_body, orient="vertical")
        hsb = ttk.Scrollbar(content_wrap, orient="horizontal")

        self.tree = ttk.Treeview(
            table_body,
            columns=cols,
            show="headings",
            style="ET.Treeview",
            yscrollcommand=vsb.set,
        )
        vsb.config(command=self.tree.yview)

        for col, w in zip(cols, widths):
            self.tree.heading(col, text=col, anchor="center")
            self.tree.column(col, width=w, anchor="center", minwidth=max(50, int(w * 0.75)), stretch=False)

        def _xscroll(*args):
            try:
                self.tree.xview(*args)
            except Exception:
                pass
            try:
                filter_canvas.xview(*args)
            except Exception:
                pass

        def _on_tree_x(first, last):
            try:
                hsb.set(first, last)
            except Exception:
                pass
            try:
                filter_canvas.xview_moveto(first)
            except Exception:
                pass

        self.tree.configure(xscrollcommand=_on_tree_x)
        hsb.config(command=_xscroll)
        hsb.pack(fill="x", side="bottom")

        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        self.tree.tag_configure("press",       background=TABLE_BG, foreground="#90ffb0")
        self.tree.tag_configure("press_acil",  background="#b71c1c", foreground="white")
        self.tree.tag_configure("etiket",      background="#234a1e", foreground="#d8ffc8")
        self.tree.tag_configure("etiket_acil", background="#b71c1c", foreground="white")
        self.tree.tag_configure("cnc",         background="#1a4f22", foreground="#bde8c4")
        self.tree.tag_configure("cnc_acil",    background="#b71c1c", foreground="white")
        self.tree.tag_configure("bekliyor",    background=TABLE_ALT, foreground="#ffe3a6")
        self.tree.tag_configure("bekliyor_acil", background="#b71c1c", foreground="white")

        self._list_resize_job = None

        def _fit_columns_to_width():
            try:
                if not getattr(self, "tree", None) or not self.tree.winfo_exists():
                    return

                visible_width = self.tree.winfo_width()
                if visible_width <= 1:
                    return

                base_widths = list(self._tree_base_widths)
                base_total = sum(base_widths)

                if visible_width <= base_total:
                    effective_widths = list(base_widths)
                else:
                    scale = visible_width / base_total
                    effective_widths = [max(50, int(round(w * scale))) for w in base_widths]
                    fark = visible_width - sum(effective_widths)
                    effective_widths[-1] += fark

                total_width = sum(effective_widths)

                for col, w, base_w in zip(self._tree_cols, effective_widths, base_widths):
                    self.tree.column(col, width=w, minwidth=max(50, int(base_w * 0.75)), stretch=False)
                    holder = self._filter_holders.get(col)
                    if holder and holder.winfo_exists():
                        holder.configure(width=w)

                try:
                    self._filter_inner.update_idletasks()
                except Exception:
                    pass

                try:
                    self._filter_canvas.itemconfigure(self._filter_window, width=total_width)
                except Exception:
                    pass

                try:
                    self._filter_canvas.configure(scrollregion=(0, 0, total_width, 30))
                except Exception:
                    pass
            except Exception:
                pass

        def _schedule_fit_columns(_event=None):
            try:
                if self._list_resize_job:
                    self.after_cancel(self._list_resize_job)
            except Exception:
                pass
            self._list_resize_job = self.after(30, _fit_columns_to_width)

        self.tree.bind("<Configure>", _schedule_fit_columns, add="+")
        content_wrap.bind("<Configure>", _schedule_fit_columns, add="+")
        self.after(120, _fit_columns_to_width)

        self.tree.bind("<<TreeviewSelect>>", self._liste_secildi)
        self.tree.bind("<Double-1>",          self._siparis_detay)

    def _build_status_bar(self):
        sb = tk.Frame(self, bg=BG_HDR, height=26)
        sb.pack(fill="x")
        sb.pack_propagate(False)
        self.lbl_durum = tk.Label(sb, text=self._tr("etiket.status.ready", default="Hazır"), font=("Segoe UI", 9),
                                   fg=WHITE, bg=BG_HDR, anchor="w")
        self.lbl_durum.pack(side="left", padx=12)

    # ---------- YARDIMCI FONKSİYONLAR ----------
    def _durum(self, msg, color=WHITE):
        try: self.lbl_durum.config(text=msg, fg=color)
        except Exception: pass

    def _clear_placeholder(self, event=None):
        if self.txt_palet.get() in ("PALET NUMARASI VERİNİZ", "PALET NUMARASI VERİN"):
            self.txt_palet.delete(0, "end")

    def _schedule_mem_palet_preview(self, event=None):
        try:
            if self._mem_palet_preview_job:
                self.after_cancel(self._mem_palet_preview_job)
        except Exception:
            pass
        self._mem_palet_preview_job = self.after(180, self._preview_mem_palet_listele)

    def _preview_mem_palet_listele(self):
        self._mem_palet_preview_job = None
        palet = self.ent_mem_palet.get().strip()
        if palet and palet.isdigit():
            self._listele_palet(palet)

    def _is_onayli(self, onay, onay_dt):
        if onay_dt is not None and str(onay_dt).strip() != "":
            return True
        return str(onay or "").strip().upper() in {"ONAYLANDI", "TAMAM", "ONAY", "1", "EVET"}

    def _business_day_age(self, sip_t):
        try:
            start_date = sip_t.date() if sip_t and hasattr(sip_t, "date") else None
        except Exception:
            start_date = None
        if not start_date:
            return 0

        today = date.today()
        if start_date >= today:
            return 0

        gun = 0
        cur = start_date
        while cur < today:
            cur += timedelta(days=1)
            if cur.weekday() < 5:
                gun += 1
        return gun

    def _classify_row(self, onay, onay_dt, kesim_t, palet, sip_t, same_color_mode=False):
        onaylandi = self._is_onayli(onay, onay_dt)
        palet_dolu = bool(palet and str(palet).strip() not in ("", "-"))
        is_gunu = self._business_day_age(sip_t)

        if palet_dolu:
            return "MEMBRANA HAZIR", "press", "PRESS HAZIR", 0
        if kesim_t and onaylandi:
            return "ETİKET BEKLİYOR", "etiket", "ETİKET HAZIR", 1
        if onaylandi and not kesim_t:
            return "CNC KESİMDE", "cnc", "CNC KESİMDE", 2
        if kesim_t and not onaylandi:
            return "ETİKET BEKLİYOR / ONAY EKSİK", "etiket", "ETİKET HAZIR", 3

        try:
            gun = (date.today() - sip_t.date()).days if sip_t else 0
        except Exception:
            gun = 0

        if is_gunu > 10:
            return None
        return f"ONAY BEKLİYOR ({gun} GÜN)", "bekliyor", "ONAY BEKLİYOR", 4

    def _format_delivery_eta(self, teslim_tarih):
        return format_delivery_eta(teslim_tarih)

    def _format_waiting_age(self, base_tag, sip_t=None, onay_dt=None, kesim_t=None, etk_t=None):
        ref = None
        if base_tag == "press":
            ref = etk_t or kesim_t or onay_dt or sip_t
        elif base_tag == "etiket":
            ref = kesim_t or onay_dt or sip_t
        elif base_tag == "cnc":
            ref = onay_dt or sip_t
        elif base_tag == "bekliyor":
            ref = sip_t
        else:
            ref = sip_t
        if not ref:
            return "Bekleme günü yok"
        try:
            ref_date = ref.date() if hasattr(ref, "date") else ref
            days = max(0, (date.today() - ref_date).days)
            return f"{days} gündür bekliyor"
        except Exception:
            return "Bekleme günü yok"

    def _format_status_text(self, durum, base_tag, tes_t, *, sip_t=None, onay_dt=None, kesim_t=None, etk_t=None):
        return (
            f"{durum} | "
            f"{self._format_waiting_age(base_tag, sip_t=sip_t, onay_dt=onay_dt, kesim_t=kesim_t, etk_t=etk_t)} | "
            f"{self._format_delivery_eta(tes_t)}"
        )

    def _parse_tree_row(self, row):
        if len(row) >= 14:
            sno, mus, model, renk, onay, kesim_t, palet, m2, sip_t, onay_dt, renk2, tes_t, turu, etk_t = row[:14]
        elif len(row) == 13:
            sno, mus, model, renk, onay, kesim_t, palet, m2, sip_t, onay_dt, renk2, tes_t, turu = row
            etk_t = None
        elif len(row) == 12:
            sno, mus, renk, onay, kesim_t, palet, m2, sip_t, onay_dt, renk2, tes_t, turu = row
            model = ""
            etk_t = None
        else:
            sno, mus, renk, onay, kesim_t, palet, m2, sip_t, onay_dt = row[:9]
            model, renk2, tes_t, turu, etk_t = "", "", None, "", None

        try:
            m2_f = float(m2 or 0)
        except Exception:
            m2_f = 0.0

        return {
            "sno": sno,
            "mus": mus,
            "model": model,
            "renk": renk,
            "onay": onay,
            "kesim_t": kesim_t,
            "palet": palet,
            "m2": m2_f,
            "sip_t": sip_t,
            "onay_dt": onay_dt,
            "renk2": renk2,
            "tes_t": tes_t,
            "turu": turu,
            "etk_t": etk_t,
        }

    def _compute_header_metrics(self, rows):
        metrics = {
            "kesilecek_m2": 0.0,
            "etiketlenecek_m2": 0.0,
            "onay_bekleyen_m2": 0.0,
            "membrana_hazir_m2": 0.0,
            "bugun_etiketlenen_m2": 0.0,
            "bugun_etiketlenen_adet": 0,
            "bugun_etiket_m2_oran": 0.0,
        }
        today = datetime.now().date()
        waiting_cutoff = date(2026, 1, 1)

        for row in rows:
            parsed = self._parse_tree_row(row)
            cls = self._classify_row(
                parsed["onay"],
                parsed["onay_dt"],
                parsed["kesim_t"],
                parsed["palet"],
                parsed["sip_t"],
            )
            if cls:
                _, base_tag, _, _ = cls
                if base_tag == "press":
                    metrics["membrana_hazir_m2"] += parsed["m2"]
                    continue
                try:
                    sip_date = parsed["sip_t"].date() if hasattr(parsed["sip_t"], "date") else parsed["sip_t"]
                except Exception:
                    sip_date = None
                if not sip_date or sip_date < waiting_cutoff:
                    base_tag = None
                if base_tag == "cnc":
                    metrics["kesilecek_m2"] += parsed["m2"]
                elif base_tag == "etiket" and not parsed["etk_t"]:
                    metrics["etiketlenecek_m2"] += parsed["m2"]
                elif base_tag == "bekliyor":
                    metrics["onay_bekleyen_m2"] += parsed["m2"]

            etk_t = parsed["etk_t"]
            if etk_t:
                try:
                    etk_date = etk_t.date() if hasattr(etk_t, "date") else etk_t
                    if etk_date == today:
                        metrics["bugun_etiketlenen_m2"] += parsed["m2"]
                        metrics["bugun_etiketlenen_adet"] += 1
                except Exception:
                    pass

        bugun_m2 = float(metrics.get("bugun_etiketlenen_m2", 0.0) or 0.0)
        bugun_adet = int(metrics.get("bugun_etiketlenen_adet", 0) or 0)
        metrics["bugun_etiket_m2_oran"] = (bugun_adet / bugun_m2) if bugun_m2 > 0 else 0.0
        return metrics

    def _apply_header_metrics(self, metrics):
        try:
            if hasattr(self, "lbl_kesilecek_m2") and self.lbl_kesilecek_m2.winfo_exists():
                self.lbl_kesilecek_m2.config(text=f"{metrics.get('kesilecek_m2', 0.0):.2f} m²")
            if hasattr(self, "lbl_etiketlenecek_m2") and self.lbl_etiketlenecek_m2.winfo_exists():
                self.lbl_etiketlenecek_m2.config(text=f"{metrics.get('etiketlenecek_m2', 0.0):.2f} m²")
            if hasattr(self, "lbl_onay_bekleyen_m2") and self.lbl_onay_bekleyen_m2.winfo_exists():
                self.lbl_onay_bekleyen_m2.config(text=f"{metrics.get('onay_bekleyen_m2', 0.0):.2f} m²")
            if hasattr(self, "lbl_membrana_hazir_m2") and self.lbl_membrana_hazir_m2.winfo_exists():
                self.lbl_membrana_hazir_m2.config(text=f"{metrics.get('membrana_hazir_m2', 0.0):.2f} m²")
            if hasattr(self, "lbl_bugun") and self.lbl_bugun.winfo_exists():
                self.lbl_bugun.config(text=f"{metrics.get('bugun_etiketlenen_m2', 0.0):.2f} m²")
            if hasattr(self, "lbl_bugun_adet") and self.lbl_bugun_adet.winfo_exists():
                self.lbl_bugun_adet.config(text=str(metrics.get("bugun_etiketlenen_adet", 0)))
            if hasattr(self, "lbl_bugun_oran") and self.lbl_bugun_oran.winfo_exists():
                oran = float(metrics.get("bugun_etiket_m2_oran", 0.0) or 0.0)
                self.lbl_bugun_oran.config(text=f"{oran:.1f}" if oran > 0 else "—")
        except Exception:
            pass

    def _renk_norm(self, value):
        try:
            return str(value or "").strip().upper()
        except Exception:
            return ""

    def _format_same_color_wait_item(self, sipno, sip_t):
        try:
            gun = (date.today() - sip_t.date()).days if sip_t and hasattr(sip_t, "date") else 0
        except Exception:
            gun = 0
        tarih = fmt_date(sip_t) if sip_t else "-"
        return f"{sipno} ({tarih} / {gun} GÜN)"

    def _sql_stage_datetime_expr(self, dt_col: str, text_col: str) -> str:
        parsed_104 = (
            f"TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL({text_col},'') AS NVARCHAR(50)))), ''), 104)"
        )
        parsed_120 = (
            f"TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL({text_col},'') AS NVARCHAR(50)))), ''), 120)"
        )
        return (
            "COALESCE("
            f"CASE WHEN TRY_CONVERT(DATE, {dt_col}) = '1900-01-01' THEN NULL ELSE {dt_col} END, "
            f"CASE WHEN TRY_CONVERT(DATE, {parsed_104}) = '1900-01-01' THEN NULL ELSE {parsed_104} END, "
            f"CASE WHEN TRY_CONVERT(DATE, {parsed_120}) = '1900-01-01' THEN NULL ELSE {parsed_120} END"
            ")"
        )

    def _sql_effective_onay_expr(self, alias: str = "") -> str:
        prefix = f"{alias}." if alias else ""
        onay_dt = self._sql_stage_datetime_expr(f"{prefix}ONAY_DT", f"{prefix}ONAYTARIHI")
        sip_dt = self._sql_stage_datetime_expr(f"{prefix}SIPARISTARIHI_Tarih", f"{prefix}SIPARISTARIHI")
        return (
            "COALESCE("
            f"{onay_dt}, "
            "CASE "
            f"WHEN UPPER(LTRIM(RTRIM(CAST(ISNULL({prefix}ONAY,'') AS NVARCHAR(50))))) IN ('ONAYLANDI', 'TAMAM', 'ONAY', '1', 'EVET') "
            f"THEN {sip_dt} "
            "END"
            ")"
        )

    def _build_etiket_kod(self, tar: str) -> str:
        """
        Etiket tarih kodu.
        İstenen format:
            BG + ters tarih + EU + saat
        Örnek:
            BG20260503EU15:43
        """
        parsed = None
        raw = str(tar or "").strip()
        for fmt in (
            "%d.%m.%Y %H:%M",
            "%d.%m.%y %H:%M",
            "%d.%m.%Y %H:%M:%S",
            "%d.%m.%y %H:%M:%S",
            "%d.%m.%Y",
            "%d.%m.%y",
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%d %H:%M",
            "%Y-%m-%d",
        ):
            try:
                parsed = datetime.strptime(raw, fmt)
                break
            except Exception:
                continue
        if not parsed:
            parsed = datetime.now()
        return f"BG{parsed.strftime('%Y%m%d')}EU{parsed.strftime('%H:%M')}"

    def _draw_fit_pdf_text(self, canvas_obj, x, y, text, font_name, font_size, max_width, *, min_size=4.5, right=False):
        txt = str(text or "")
        size = float(font_size)
        while size > min_size and pdfmetrics.stringWidth(txt, font_name, size) > max_width:
            size -= 0.3
        while txt and pdfmetrics.stringWidth(txt, font_name, size) > max_width:
            txt = txt[:-1]
        if txt != str(text or "") and len(txt) >= 3:
            txt = txt[:-3].rstrip() + "..."
        canvas_obj.setFont(font_name, size)
        if right:
            canvas_obj.drawRightString(x, y, txt)
        else:
            canvas_obj.drawString(x, y, txt)

    def _format_olcu(self, value) -> str:
        txt = str(value or "").strip()
        if not txt:
            return "0"
        txt = txt.replace(",", ".")
        try:
            dec = Decimal(txt)
            txt = format(dec.normalize(), "f")
        except (InvalidOperation, ValueError):
            pass
        if "." in txt:
            txt = txt.rstrip("0").rstrip(".")
        return txt.replace(".", ",")

    def _etiket_active_palette_filter_sql(self, *, include_etiket_done: bool = True) -> str:
        """
        Aktif Etiket/Palet filtresi.

        MODEKS kuralı:
        - Palet numarası Etiket/Palet aşamasında verilir.
        - Tutkal/Membran tarafına geçen palet artık Etiket/Palet aktif paleti değildir.
        - Bu yüzden aktif palet saymak için Etiket yapılmış, palet dolu, Tutkal/Membran/Sevk boş olmalı.
        """
        etiket_expr = self._sql_stage_datetime_expr("ETIKETTARIH_Tarih", "ETIKETTARIH")
        tutkal_expr = self._sql_stage_datetime_expr("TUTKAL_Tarih", "TUTKAL")
        membran_expr = self._sql_stage_datetime_expr("MEMBRAN_Tarih", "MEMBRAN")
        sevk_expr = self._sql_stage_datetime_expr("SEVKTARIHI_Tarih", "SEVKTARIHI")

        parts = [
            "LTRIM(RTRIM(CAST(ISNULL(PALET,'') AS NVARCHAR(50)))) <> ''",
            "TRY_CAST(PALET AS INT) > 0",
            "(IPTAL IS NULL OR LTRIM(RTRIM(CAST(IPTAL AS NVARCHAR(50)))) = '')",
            f"{tutkal_expr} IS NULL",
            f"{membran_expr} IS NULL",
            f"{sevk_expr} IS NULL",
        ]
        if include_etiket_done:
            parts.insert(3, f"{etiket_expr} IS NOT NULL")
        return "\n                  AND ".join(parts)

    def _get_palette_color_keys(self, palet: str):
        if not self._conn or not palet:
            return []
        cur = self._ensure_conn().cursor()
        _set_cur_timeout(cur)
        try:
            active_filter = self._etiket_active_palette_filter_sql(include_etiket_done=True)
            cur.execute(
                f"""
                SELECT RENK, ISNULL(RENK2,'')
                FROM SIPARISLER
                WHERE LTRIM(RTRIM(ISNULL(CAST(PALET AS NVARCHAR(50)),'') )) = ?
                  AND {active_filter}
                  AND TRY_CAST(SIPARISNO AS INT) > ?
                """,
                (palet, SIP_MIN),
            )
            keys = []
            for renk, renk2 in cur.fetchall():
                for raw in (renk, renk2):
                    norm = self._renk_norm(raw)
                    if norm and norm not in keys:
                        keys.append(norm)
            return keys
        except Exception:
            logger.exception("_get_palette_color_keys")
            return []
        finally:
            try:
                cur.close()
            except Exception:
                pass

    def _get_palette_foreign_color(self, palet: str, current_color: str, exclude_sipno: str = "") -> str:
        if not self._conn or not palet:
            return ""
        current_key = self._renk_norm(current_color)
        cur = self._ensure_conn().cursor()
        _set_cur_timeout(cur)
        try:
            active_filter = self._etiket_active_palette_filter_sql(include_etiket_done=True)
            sql = f"""
                SELECT RENK, ISNULL(RENK2,''), SIPARISNO
                FROM SIPARISLER
                WHERE LTRIM(RTRIM(CAST(ISNULL(PALET,'') AS NVARCHAR(50)))) = ?
                  AND TRY_CAST(SIPARISNO AS INT) > ?
                  AND {active_filter}
            """
            params = [palet, SIP_MIN]
            if exclude_sipno:
                sql += " AND LTRIM(RTRIM(CAST(ISNULL(SIPARISNO,'') AS NVARCHAR(50)))) <> ?"
                params.append(exclude_sipno)
            sql += " ORDER BY TRY_CAST(SIPARISNO AS INT) DESC"
            cur.execute(sql, tuple(params))
            for renk, renk2, _sip_no in cur.fetchall():
                renk_text = str(renk or "").strip()
                renk2_text = str(renk2 or "").strip()
                palette_key = self._renk_norm(renk_text) or self._renk_norm(renk2_text)
                if current_key and palette_key == current_key:
                    continue
                if palette_key:
                    return renk_text or renk2_text or palette_key
            return ""
        except Exception:
            logger.exception("_get_palette_foreign_color")
            return ""
        finally:
            try:
                cur.close()
            except Exception:
                pass

    def _validate_palette_assignment(self, sip_no: str, palet: str, renk: str, *, parent=None) -> bool:
        """
        Palet verme kuralı:
        - Palet numarası Etiket/Palet aşamasında verilir.
        - Aynı renk Etiket/Palet aşamasında aktif bir palette duruyorsa o palet kullanılmalı.
        - Tutkal/Membran/Sevk tarafına geçen satırlar aktif palet sayılmaz; palet boşa çıkmış kabul edilir.
        """
        if not self._conn or not palet or not str(palet).isdigit() or int(palet) <= 0:
            return True

        parent = parent or self._dialog_parent()
        sip_no = str(sip_no or "").strip()
        palet = str(palet or "").strip()
        renk_key = self._renk_norm(renk)
        if not renk_key:
            return True

        conflict_color = self._get_palette_foreign_color(palet, renk, exclude_sipno=sip_no)
        if conflict_color:
            messagebox.showerror(
                "Palet Hatası",
                "\n\n".join([
                    f"Vermek istediğiniz {palet} numara {conflict_color} rengine aittir.",
                    "Başka numara veriniz.",
                ]),
                parent=parent,
            )
            return False

        cur = self._ensure_conn().cursor()
        _set_cur_timeout(cur)
        try:
            active_filter = self._etiket_active_palette_filter_sql(include_etiket_done=True)
            cur.execute(
                f"""
                SELECT DISTINCT LTRIM(RTRIM(CAST(ISNULL(PALET,'') AS NVARCHAR(50))))
                FROM SIPARISLER
                WHERE (
                    UPPER(LTRIM(RTRIM(CAST(ISNULL(RENK,'') AS NVARCHAR(255))))) = ?
                    OR UPPER(LTRIM(RTRIM(CAST(ISNULL(RENK2,'') AS NVARCHAR(255))))) = ?
                  )
                  AND {active_filter}
                  AND TRY_CAST(SIPARISNO AS INT) > ?
                """,
                (renk_key, renk_key, SIP_MIN),
            )
            mevcut = {str(r[0]).strip() for r in cur.fetchall() if r and r[0]}
        except Exception:
            logger.exception("_validate_palette_assignment")
            return True
        finally:
            try:
                cur.close()
            except Exception:
                pass

        if mevcut and palet not in mevcut:
            mevcut_str = ", ".join(sorted(mevcut))
            messagebox.showerror(
                "Palet Hatası",
                "\n\n".join([
                    f"Bu numara ({palet}) verilemez!",
                    f"'{renk}' renginin Etiket/Palet tarafındaki aktif paleti: {mevcut_str}",
                    "Tutkal/Membran/Sevk tarafına gönderilmiş paletler artık boşa çıkar.",
                ]),
                parent=parent,
            )
            return False
        return True

    def _build_press_group_summary(self, rows):
        groups = {}
        for r in rows or []:
            try:
                if len(r) >= 8:
                    palet = str(r[6] or "").strip()
                    m2_raw = r[7]
                else:
                    continue
                if not palet or palet == "-":
                    continue
                try:
                    m2 = float(m2_raw or 0)
                except Exception:
                    m2 = 0.0
                g = groups.setdefault(palet, {"count": 0, "m2": 0.0})
                g["count"] += 1
                g["m2"] += m2
            except Exception:
                continue
        if not groups:
            return ""
        sirali = sorted(groups.items(), key=lambda kv: (0 if str(kv[0]).isdigit() else 1, int(kv[0]) if str(kv[0]).isdigit() else str(kv[0])))
        parcali = [f"Palet {palet}: {info['count']} sip / {info['m2']:.2f} m²" for palet, info in sirali]
        return "MEMBRANA HAZIR GRUPLAR → " + "  |  ".join(parcali)

    def _listele_palet(self, palet: str):
        if not self._conn or not palet:
            return
        color_keys = self._get_palette_color_keys(palet)
        if not color_keys:
            self._durum(f"⚠ Palet {palet} için aktif sipariş bulunamadı", ORANGE)
            return
        cur = self._ensure_conn().cursor()
        _set_cur_timeout(cur)
        try:
            yer_tut = ",".join("?" for _ in color_keys)
            onay_expr = self._sql_effective_onay_expr()
            kesim_expr = self._sql_stage_datetime_expr("KESIM_Tarih", "KESIM")
            etiket_expr = self._sql_stage_datetime_expr("ETIKETTARIH_Tarih", "ETIKETTARIH")
            sip_expr = self._sql_stage_datetime_expr("SIPARISTARIHI_Tarih", "SIPARISTARIHI")
            tutkal_expr = self._sql_stage_datetime_expr("TUTKAL_Tarih", "TUTKAL")
            membran_expr = self._sql_stage_datetime_expr("MEMBRAN_Tarih", "MEMBRAN")
            sevk_expr = self._sql_stage_datetime_expr("SEVKTARIHI_Tarih", "SEVKTARIHI")
            tutkal_expr = self._sql_stage_datetime_expr("TUTKAL_Tarih", "TUTKAL")
            membran_expr = self._sql_stage_datetime_expr("MEMBRAN_Tarih", "MEMBRAN")
            sevk_expr = self._sql_stage_datetime_expr("SEVKTARIHI_Tarih", "SEVKTARIHI")
            sql = f"""
                SELECT SIPARISNO, MUSTERI, ISNULL(MODEL,'') AS MODEL, RENK, ONAY, {kesim_expr} AS KESIM_DT, PALET,
                       ISNULL(TOPLAMM2, ISNULL(M2, 0)), {sip_expr} AS SIP_T,
                       {onay_expr} AS ONAY_DT,
                       ISNULL(RENK2,''), TESLIMTARIHI_Tarih, ISNULL(SIPARISTURU,''),
                       {etiket_expr} AS ETIKET_DT
                FROM SIPARISLER
                WHERE (UPPER(LTRIM(RTRIM(ISNULL(RENK,'')))) IN ({yer_tut})
                       OR UPPER(LTRIM(RTRIM(ISNULL(RENK2,'')))) IN ({yer_tut}))
                  AND {tutkal_expr} IS NULL
                  AND {membran_expr} IS NULL
                  AND {sevk_expr} IS NULL
                  AND TRY_CAST(SIPARISNO AS INT) > ?
                ORDER BY CASE WHEN PALET=? THEN 0 ELSE 1 END,
                         CASE WHEN ISNULL(PALET,'') <> '' THEN 0 ELSE 1 END,
                         CASE WHEN {kesim_expr} IS NOT NULL THEN 0 ELSE 1 END,
                         CASE WHEN {onay_expr} IS NOT NULL THEN 0 ELSE 1 END,
                         CASE WHEN {etiket_expr} IS NOT NULL THEN 0 ELSE 1 END,
                         TESLIMTARIHI_Tarih ASC,
                         TRY_CAST(SIPARISNO AS INT) DESC
            """
            params = tuple(color_keys) + tuple(color_keys) + (SIP_MIN, palet)
            cur.execute(sql, params)
            rows = cur.fetchall()
        except Exception:
            logger.exception("_listele_palet")
            return
        finally:
            cur.close()

        self._renk = None
        self._doldur_tree(rows, same_color_mode=True, hedef_palet=palet)
        renk_text = ", ".join(color_keys[:3]) + (" ..." if len(color_keys) > 3 else "")
        grup_ozet = self._build_press_group_summary(rows)
        if grup_ozet:
            mevcut_alert = (self._alert_text or "").strip()
            self._alert_text = f"{grup_ozet}  |  {mevcut_alert}" if mevcut_alert else grup_ozet
            # Ticker canvas rengini güncelle
            try:
                if hasattr(self, '_ticker_canvas') and self._ticker_canvas.winfo_exists():
                    self._ticker_canvas.config(bg="#102018")
            except Exception:
                pass
            try:
                self.lbl_mem_msg.config(text=grup_ozet, fg=CYAN)
            except Exception:
                pass
        self._durum(f"Palet {palet} — üstte membrana hazır, altta bekleyenler | Renk: {renk_text}", ACCENT)

    def _build_same_color_warning(self, palet: str):
        if not self._conn or not palet:
            return None

        cur = self._ensure_conn().cursor()
        _set_cur_timeout(cur)
        try:
            onay_expr = self._sql_effective_onay_expr()
            kesim_expr = self._sql_stage_datetime_expr("KESIM_Tarih", "KESIM")
            etiket_expr = self._sql_stage_datetime_expr("ETIKETTARIH_Tarih", "ETIKETTARIH")
            sip_expr = self._sql_stage_datetime_expr("SIPARISTARIHI_Tarih", "SIPARISTARIHI")
            #once paletteki siparisleri kontrol et - etiketlenmemis olan var mi?
            cur.execute(f"""
                SELECT SIPARISNO, MUSTERI, RENK, ONAY, {kesim_expr} AS KESIM_DT, PALET,
                       {sip_expr} AS SIP_T,
                       {onay_expr} AS ONAY_DT,
                       ISNULL(RENK2,'') AS RENK2,
                       {etiket_expr} AS ETIKET_TARIH
                FROM SIPARISLER
                WHERE LTRIM(RTRIM(PALET)) = ?
                  AND {tutkal_expr} IS NULL
                  AND {membran_expr} IS NULL
                  AND {sevk_expr} IS NULL
                  AND TRY_CAST(SIPARISNO AS INT) > ?
            """, (str(palet).strip(), SIP_MIN))
            palet_rows = cur.fetchall()

            # Paletteki etiketlenmemis siparisleri bul
            etiketlenmemis = []
            for row in palet_rows:
                sipno, musteri, renk, onay_v, kesim_t, palet_v, sip_t, onay_dt, renk2, et_tarih = row
                # Etiket Tarihi bos ise etiketlenmemis demektir
                if not et_tarih or str(et_tarih).strip() == '':
                    etiketlenmemis.append(str(sipno))

            # Simdi ayni renkte baska paletlerde bekleyen siparisleri bul
            color_keys = self._get_palette_color_keys(palet)
            if not color_keys:
                return None

            yer_tut = ",".join("?" for _ in color_keys)
            sql = f"""
                SELECT SIPARISNO, MUSTERI, RENK, ONAY, {kesim_expr} AS KESIM_DT, PALET,
                       {sip_expr} AS SIP_T,
                       {onay_expr} AS ONAY_DT,
                       ISNULL(RENK2,'')
                FROM SIPARISLER
                WHERE (UPPER(LTRIM(RTRIM(ISNULL(RENK,'')))) IN ({yer_tut})
                       OR UPPER(LTRIM(RTRIM(ISNULL(RENK2,'')))) IN ({yer_tut}))
                  AND {tutkal_expr} IS NULL
                  AND {membran_expr} IS NULL
                  AND {sevk_expr} IS NULL
                  AND TRY_CAST(SIPARISNO AS INT) > ?
                  AND ISNULL(LTRIM(RTRIM(PALET)), '') <> ?
            """
            params = tuple(color_keys) + tuple(color_keys) + (SIP_MIN, str(palet).strip())
            cur.execute(sql, params)
            rows = cur.fetchall()
        except Exception:
            logger.exception("_build_same_color_warning")
            return None
        finally:
            cur.close()

        etiket, kesim, onay = [], [], []
        for sipno, musteri, renk, onay_v, kesim_t, palet_v, sip_t, onay_dt, renk2 in rows:
            cls = self._classify_row(onay_v, onay_dt, kesim_t, palet_v, sip_t, same_color_mode=True)
            if not cls:
                continue
            _, base_tag, _, _ = cls
            item = f"{sipno}"
            if base_tag == "etiket":
                etiket.append(item)
            elif base_tag == "cnc":
                kesim.append(item)
            elif base_tag == "bekliyor":
                onay.append(self._format_same_color_wait_item(sipno, sip_t))

        # Eger palette etiketlenmemis siparis varsa HER ZAMAN uyar
        if etiketlenmemis:
            parcali = [
                f"DİKKAT: Bu palette ({palet}) etiketlenmemis siparisler var!",
                f"ETIKETLENMEMIS: {len(etiketlenmemis)} adet ({', '.join(etiketlenmemis[:10])}{' ...' if len(etiketlenmemis) > 10 else ''})",
            ]
            if etiket or kesim or onay:
                parcali.append("")
                parcali.append("AYNI RENKTE DIGER PALETLERDE:")
                if etiket:
                    parcali.append(f"ETIKETTE: {len(etiket)} adet ({', '.join(etiket[:5])}{' ...' if len(etiket) > 5 else ''})")
                if kesim:
                    parcali.append(f"KESIMDE: {len(kesim)} adet ({', '.join(kesim[:5])}{' ...' if len(kesim) > 5 else ''})")
                if onay:
                    parcali.append(f"ONAY BEKLIYOR: {len(onay)} adet ({', '.join(onay[:5])}{' ...' if len(onay) > 5 else ''})")
            parcali.append("")
            parcali.append("Yine de prese gondermek istiyor musunuz?")
            return "\n".join(parcali)

        # Sadece diger paletlerde ayni renk varsa uyar
        if not etiket and not kesim and not onay:
            return None

        parcali = [
            "ETİKET VE KESİMDE AYNI RENKTEN SİPARİŞLER VAR.",
        ]
        if etiket:
            parcali.append(f"ETIKETTE: {len(etiket)} adet ({', '.join(etiket[:8])}{' ...' if len(etiket) > 8 else ''})")
        if kesim:
            parcali.append(f"KESIMDE: {len(kesim)} adet ({', '.join(kesim[:8])}{' ...' if len(kesim) > 8 else ''})")
        if onay:
            parcali.append(f"ONAY BEKLIYOR: {len(onay)} adet ({', '.join(onay[:8])}{' ...' if len(onay) > 8 else ''})")
        parcali.append("")
        parcali.append("Yine de gondermek istiyor musunuz?")
        return "\n".join(parcali)

    def _goster_membrana_hazir_ozet(self):
        if not self._conn:
            return

        def _f(v):
            try:
                return float(v or 0)
            except Exception:
                return 0.0

        def _sort_palet_key(v):
            s = str(v or '').strip()
            if s.isdigit():
                return (0, int(s), s)
            return (1, s.upper(), s)

        cur = self._ensure_conn().cursor()
        _set_cur_timeout(cur)
        try:
            onay_expr = self._sql_effective_onay_expr()
            kesim_expr = self._sql_stage_datetime_expr("KESIM_Tarih", "KESIM")
            sip_expr = self._sql_stage_datetime_expr("SIPARISTARIHI_Tarih", "SIPARISTARIHI")
            tutkal_expr = self._sql_stage_datetime_expr("TUTKAL_Tarih", "TUTKAL")
            membran_expr = self._sql_stage_datetime_expr("MEMBRAN_Tarih", "MEMBRAN")
            sevk_expr = self._sql_stage_datetime_expr("SEVKTARIHI_Tarih", "SEVKTARIHI")
            cur.execute(
                f"""
                SELECT
                    PALET,
                    CASE
                        WHEN LTRIM(RTRIM(ISNULL(RENK,''))) <> '' THEN LTRIM(RTRIM(RENK))
                        WHEN LTRIM(RTRIM(ISNULL(RENK2,''))) <> '' THEN LTRIM(RTRIM(RENK2))
                        ELSE '-'
                    END AS RENK_GOSTER,
                    COUNT(*),
                    SUM(ISNULL(TOPLAMM2, ISNULL(M2,0)))
                FROM SIPARISLER
                WHERE ISNULL(LTRIM(RTRIM(PALET)), '') <> ''
                  AND {tutkal_expr} IS NULL
                  AND {membran_expr} IS NULL
                  AND {sevk_expr} IS NULL
                  AND TRY_CAST(SIPARISNO AS INT) > ?
                GROUP BY
                    PALET,
                    CASE
                        WHEN LTRIM(RTRIM(ISNULL(RENK,''))) <> '' THEN LTRIM(RTRIM(RENK))
                        WHEN LTRIM(RTRIM(ISNULL(RENK2,''))) <> '' THEN LTRIM(RTRIM(RENK2))
                        ELSE '-'
                    END
                """,
                (SIP_MIN,),
            )
            hazir_rows = cur.fetchall()

            cur.execute(
                f"""
                SELECT SIPARISNO, MUSTERI, RENK, ONAY, {kesim_expr} AS KESIM_DT, PALET,
                       ISNULL(TOPLAMM2, ISNULL(M2,0)), {sip_expr} AS SIP_T,
                       {onay_expr} AS ONAY_DT,
                       ISNULL(RENK2,'')
                FROM SIPARISLER
                WHERE {tutkal_expr} IS NULL
                  AND {membran_expr} IS NULL
                  AND {sevk_expr} IS NULL
                  AND (IPTAL IS NULL OR LTRIM(RTRIM(CAST(IPTAL AS NVARCHAR(50)))) = '')
                  AND TRY_CAST(SIPARISNO AS INT) > ?
                """,
                (SIP_MIN,),
            )
            durum_rows = cur.fetchall()
        except Exception:
            logger.exception("_goster_membrana_hazir_ozet")
            messagebox.showerror("Hata", "Membrana hazır gruplar alınamadı.", parent=self.winfo_toplevel())
            return
        finally:
            cur.close()

        if not hazir_rows:
            self.lbl_mem_msg.config(text="Membrana hazır palet bulunamadı.", fg=ORANGE)
            return

        toplam_palet = len({str(r[0]).strip() for r in hazir_rows if str(r[0]).strip()})
        toplam_sip = 0
        toplam_m2 = 0.0
        palet_ozet = {}
        hazir_group_rows = []

        for palet, renk, adet, m2 in hazir_rows:
            adet_i = int(adet or 0)
            m2f = _f(m2)
            palet_s = str(palet or '').strip() or '-'
            renk_s = str(renk or '-').strip() or '-'
            renk_key = self._renk_norm(renk_s)
            toplam_sip += adet_i
            toplam_m2 += m2f
            hazir_group_rows.append({
                'palet': palet_s,
                'renk': renk_s,
                'renk_key': renk_key,
                'adet': adet_i,
                'm2': m2f,
            })
            g = palet_ozet.setdefault(palet_s, {'sip': 0, 'm2': 0.0})
            g['sip'] += adet_i
            g['m2'] += m2f

        ozet_satirlari = [
            f"Palet {palet_s}: {info['sip']} sip / {info['m2']:.2f} m²"
            for palet_s, info in sorted(palet_ozet.items(), key=lambda kv: _sort_palet_key(kv[0]))
        ]

        etiket_adet = 0
        etiket_m2 = 0.0
        onay_adet = 0
        onay_m2 = 0.0
        etiket_by_color = {}
        onay_by_color = {}

        for sipno, musteri, renk, onay, kesim_t, palet, m2, sip_t, onay_dt, renk2 in durum_rows:
            cls = self._classify_row(onay, onay_dt, kesim_t, palet, sip_t, same_color_mode=True)
            if not cls:
                continue
            _, base_tag, _, _ = cls
            m2f = _f(m2)
            renk_key = self._renk_norm(renk) or self._renk_norm(renk2)
            if base_tag == 'etiket':
                etiket_adet += 1
                etiket_m2 += m2f
                g = etiket_by_color.setdefault(renk_key, {'adet': 0, 'm2': 0.0})
                g['adet'] += 1
                g['m2'] += m2f
            elif base_tag == 'bekliyor':
                onay_adet += 1
                onay_m2 += m2f
                g = onay_by_color.setdefault(renk_key, {'adet': 0, 'm2': 0.0})
                g['adet'] += 1
                g['m2'] += m2f

        hazir_group_rows.sort(key=lambda r: (-r['m2'], _sort_palet_key(r['palet']), r['renk'].upper()))

        ozet = f"MEMBRANA HAZIR → {toplam_palet} palet / {toplam_sip} sip / {toplam_m2:.2f} m²"
        ek_ozet = (
            f"Etiket için bekleyen: {etiket_adet} sip / {etiket_m2:.2f} m²    |    "
            f"Onay bekleyen: {onay_adet} sip / {onay_m2:.2f} m²"
        )

        self._alert_text = "  |  ".join(ozet_satirlari[:8])
        # Ticker canvas rengini güncelle
        try:
            if hasattr(self, '_ticker_canvas') and self._ticker_canvas.winfo_exists():
                self._ticker_canvas.config(bg="#102018")
        except Exception:
            pass
        self.lbl_mem_msg.config(text=f"{ozet}   |   {ek_ozet}", fg=CYAN)

        top = tk.Toplevel(self.winfo_toplevel())
        top.title("Membrana Hazır Olanlar")
        top.configure(bg="#f4f6f8")
        top.state("zoomed")
        try:
            top.transient(self.winfo_toplevel())
            top.grab_set()
        except Exception:
            pass

        hdr = tk.Frame(top, bg="#f4f6f8")
        hdr.pack(fill="x", padx=12, pady=(12, 6))
        tk.Label(hdr, text=ozet, bg="#f4f6f8", fg="#0f4c81", font=("Segoe UI", 11, "bold"), anchor="w").pack(fill="x")
        tk.Label(hdr, text=ek_ozet, bg="#f4f6f8", fg="#374151", font=("Segoe UI", 10), anchor="w").pack(fill="x", pady=(4, 0))
        tk.Label(
            hdr,
            text="Membrana hazır satırlar büyük m²'den küçüğe sıralıdır. Her satırın altında aynı renkten bekleyen toplamlar gösterilir.",
            bg="#f4f6f8",
            fg="#6b7280",
            font=("Segoe UI", 9),
            anchor="w",
        ).pack(fill="x", pady=(4, 0))

        frm = tk.Frame(top, bg="#f4f6f8")
        frm.pack(fill="both", expand=True, padx=12, pady=8)

        cols = ("durum", "renk", "adet", "m2", "palet")
        tree = ttk.Treeview(frm, columns=cols, show="headings", height=20)
        tree.heading("durum", text="Durum")
        tree.heading("renk", text="Renk")
        tree.heading("adet", text="Sipariş")
        tree.heading("m2", text="Toplam m²")
        tree.heading("palet", text="Palet No")
        tree.column("durum", width=180, anchor="w")
        tree.column("renk", width=330, anchor="w")
        tree.column("adet", width=90, anchor="center")
        tree.column("m2", width=120, anchor="e")
        tree.column("palet", width=90, anchor="center")

        ys = ttk.Scrollbar(frm, orient="vertical", command=tree.yview)
        xs = ttk.Scrollbar(frm, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        tree.grid(row=0, column=0, sticky="nsew")
        ys.grid(row=0, column=1, sticky="ns")
        xs.grid(row=1, column=0, sticky="ew")
        frm.rowconfigure(0, weight=1)
        frm.columnconfigure(0, weight=1)

        tree.tag_configure('hazir', font=("Segoe UI", 9, "bold"))
        tree.tag_configure('alt_etiket', foreground="#9a6700")
        tree.tag_configure('alt_onay', foreground="#9f1239")

        for row in hazir_group_rows:
            renk_key = row['renk_key']
            et = etiket_by_color.get(renk_key, {'adet': 0, 'm2': 0.0})
            on = onay_by_color.get(renk_key, {'adet': 0, 'm2': 0.0})
            tree.insert(
                "",
                "end",
                values=("MEMBRANA HAZIR", row['renk'], row['adet'], f"{row['m2']:.2f}", row['palet']),
                tags=('hazir',),
            )
            tree.insert(
                "",
                "end",
                values=("A-ETİKET İÇİN BEKLEYENLER", row['renk'], et['adet'], f"{et['m2']:.2f}", ""),
                tags=('alt_etiket',),
            )
            tree.insert(
                "",
                "end",
                values=("B-ONAY BEKLEYENLER", row['renk'], on['adet'], f"{on['m2']:.2f}", ""),
                tags=('alt_onay',),
            )

        alt = tk.Frame(top, bg="#f4f6f8")
        alt.pack(fill="x", padx=12, pady=(0, 12))
        preview = "  |  ".join(ozet_satirlari[:6])
        if len(ozet_satirlari) > 6:
            preview += f"  |  ... (+{len(ozet_satirlari)-6} palet)"
        tk.Label(alt, text=preview, bg="#f4f6f8", fg="#6b7280", font=("Segoe UI", 9), anchor="w", justify="left", wraplength=820).pack(fill="x", pady=(0, 8))
        tk.Button(alt, text="Tamam", command=top.destroy, bg=ACCENT, fg="white", relief="flat", padx=18, pady=6).pack(anchor="e")

    def _schedule_refresh(self):
        if self._refresh_job:
            try: self.after_cancel(self._refresh_job)
            except Exception: pass
        self._refresh_job = self.after(self.REFRESH_MS, self._auto_refresh)

    def _auto_refresh(self):
        self._yukle_tum()
        self._schedule_refresh()

    # ---------- VERİ İŞLEMLERİ ----------
    def _on_sipno_keypress(self, event=None):
        import time
        self._last_key_time = time.monotonic()

    def _on_sipno_return(self, event=None):
        """Enter tuşu: sipariş yükle + palet doluysa anında yazdır."""
        self._tetikle_sipno(force=True)
        return "break"

    def _on_sipno_key(self, event=None):
        import time
        keysym = str(getattr(event, "keysym", "") or "")
        if keysym in {"Return", "Tab", "Escape", "Up", "Down", "Left", "Right"}:
            return

        if self._sipno_load_job:
            try:
                self.after_cancel(self._sipno_load_job)
            except Exception:
                pass
            self._sipno_load_job = None

        v = self.txt_sipno.get().strip()
        if len(v) >= 6 and v.isdigit():
            elapsed_ms = (time.monotonic() - self._last_key_time) * 1000
            # Barkod ise anında (0ms), klavye ise 80ms bekle
            delay = 0 if elapsed_ms < 60 else 80
            self._sipno_load_job = self.after(delay, self._tetikle_sipno)
        elif len(v) == 0:
            self.txt_palet.delete(0, "end")
            self.after(50, self._yukle_tum)

    def _tetikle_sipno(self, force: bool = False):
        """Sipariş no alanından tetikleme — barkod veya Enter."""
        self._sipno_load_job = None
        try:
            if not self.winfo_exists():
                return
        except Exception:
            return

        v = self.txt_sipno.get().strip()
        if not (len(v) >= 6 and v.isdigit()):
            return

        palet_v = self.txt_palet.get().strip()
        palet_dolu = palet_v.isdigit() and len(palet_v) > 0

        self._siparis_yukle(v)

        if palet_dolu and self.txt_sipno.get().strip() == v and self.txt_palet.get().strip().isdigit():
            # Palet doluysa: belirli gecikme sonra yazdır ve alanları temizle
            def _yazdir_ve_temizle():
                try:
                    if not self.winfo_exists():
                        return
                    self._yazdir_secilenle()
                    # Yazdırma başlatıldı — alanları temizle ve odağı sıfırla
                    self.after(200, self._temizle_sipno_palet)
                except Exception:
                    pass
            self.after(300, _yazdir_ve_temizle)

    def _temizle_sipno_palet(self):
        """Yazdırma sonrası sipariş ve palet alanlarını temizle, odağı geri ver."""
        try:
            if not self.winfo_exists():
                return
            self.txt_sipno.delete(0, "end")
            self.txt_palet.delete(0, "end")
            self.txt_sipno.focus_set()
        except Exception:
            pass


    def _filtrele(self, event=None):
        if not self._all_rows_data:
            return

        ara = self._ara_var.get().strip().lower() if hasattr(self, "_ara_var") else ""
        mod = self._filtre_mod.get() if hasattr(self, "_filtre_mod") else "TUMU"
        column_filters = {
            col: var.get().strip().lower()
            for col, var in getattr(self, "_column_filter_vars", {}).items()
        }

        self.tree.delete(*self.tree.get_children())
        sayac = 0

        for values, tags in self._all_rows_data:
            renk = str(values[3]).strip().lower() if len(values) > 3 and values[3] is not None else ""

            tum_kolonlar = " ".join(
                str(v).strip().lower()
                for v in values
                if v is not None
            )

            if ara and ara not in tum_kolonlar:
                continue

            hg = renk.startswith("hg")
            if mod == "PARLAK" and not hg:
                continue
            if mod == "MAT" and hg:
                continue

            kolon_uygun = True
            for idx, col in enumerate(getattr(self, "_tree_cols", ())):
                filtre_text = column_filters.get(col, "")
                if not filtre_text:
                    continue

                ham_deger = ""
                if len(values) > idx and values[idx] is not None:
                    ham_deger = str(values[idx]).strip().lower()

                if filtre_text not in ham_deger:
                    kolon_uygun = False
                    break

            if not kolon_uygun:
                continue

            self.tree.insert("", "end", values=values, tags=tags)
            sayac += 1

        filtre_aktif = bool(ara) or mod != "TUMU" or any(column_filters.values())
        self._durum(
            f"Filtrelendi: {sayac} sipariş" if filtre_aktif else f"✅ {sayac} sipariş — teslim öncelikli renk gruplu",
            "#f39c12" if filtre_aktif else WHITE
        )

    def _yukle_tum(self):
        if not self._conn:
            return
        if self._loading:
            self._pending_refresh = True
            return
        self._loading = True
        self._durum("Yükleniyor...", ACCENT)

        def _fetch():
            try:
                cur = self._ensure_conn().cursor()
                _set_cur_timeout(cur)
                try:
                    if self.db_manager and hasattr(self.db_manager, "configure_cursor_timeout"):
                        self.db_manager.configure_cursor_timeout(cur)
                    else:
                        cur.timeout = int(getattr(Config, "SQL_QUERY_TIMEOUT", DEFAULT_SQL_QUERY_TIMEOUT)) if Config else DEFAULT_SQL_QUERY_TIMEOUT
                except Exception:
                    pass
                onay_expr = self._sql_effective_onay_expr()
                kesim_expr = self._sql_stage_datetime_expr("KESIM_Tarih", "KESIM")
                sip_expr = self._sql_stage_datetime_expr("SIPARISTARIHI_Tarih", "SIPARISTARIHI")
                etiket_expr = self._sql_stage_datetime_expr("ETIKETTARIH_Tarih", "ETIKETTARIH")
                tutkal_expr = self._sql_stage_datetime_expr("TUTKAL_Tarih", "TUTKAL")
                membran_expr = self._sql_stage_datetime_expr("MEMBRAN_Tarih", "MEMBRAN")
                sevk_expr = self._sql_stage_datetime_expr("SEVKTARIHI_Tarih", "SEVKTARIHI")
                cur.execute("""
                    SELECT SIPARISNO, MUSTERI, ISNULL(MODEL,'') AS MODEL, RENK, ONAY, {kesim_expr} AS KESIM_DT,
                           PALET, ISNULL(TOPLAMM2, ISNULL(M2, 0)) AS M2_GERCEK,
                           {sip_expr} AS SIP_T,
                           {onay_expr} AS ONAY_DT,
                           ISNULL(RENK2,'') AS RENK2,
                           TESLIMTARIHI_Tarih, ISNULL(SIPARISTURU,'') AS SIPARISTURU,
                           {etiket_expr} AS ETIKET_DT
                    FROM SIPARISLER WITH (NOLOCK)
                    WHERE {tutkal_expr} IS NULL AND {membran_expr} IS NULL
                      AND {sevk_expr} IS NULL
                      AND (IPTAL IS NULL OR IPTAL = '')
                      AND TRY_CAST(SIPARISNO AS INT) > ?
                    ORDER BY CASE WHEN ISNULL(RENK2,'') LIKE '%speshno%' THEN 0 ELSE 1 END,
                             CASE WHEN TESLIMTARIHI_Tarih IS NULL THEN 1 ELSE 0 END,
                             TESLIMTARIHI_Tarih ASC,
                             CASE WHEN PALET IS NOT NULL AND PALET<>'' THEN 0 ELSE 1 END,
                             CASE WHEN {kesim_expr} IS NOT NULL THEN 0 ELSE 1 END,
                             CASE WHEN {onay_expr} IS NOT NULL THEN 0 ELSE 1 END,
                             TRY_CAST(SIPARISNO AS INT) DESC
                """.format(
                    sip_expr=sip_expr,
                    onay_expr=onay_expr,
                    etiket_expr=etiket_expr,
                    kesim_expr=kesim_expr,
                    tutkal_expr=tutkal_expr,
                    membran_expr=membran_expr,
                    sevk_expr=sevk_expr,
                ), (SIP_MIN,))
                rows = cur.fetchall()
                bekleyen_say = len(rows)
                self.after(0, lambda r=rows, bk=bekleyen_say: self._doldur_tree(r, bk, 0, 0.0, keep_loading=True))

                # Istatistikleri hesapla
                from datetime import datetime
                bugun = datetime.now().date()
                bugun_etiketlenen_say = 0
                bugun_etiketlenen_m2 = 0.0

                for r in rows:
                    if len(r) > 13:
                        etiket_tarih = r[13]  # ETIKETTARIH_Tarih (indeks 13, toplam 14 kolon)
                    else:
                        etiket_tarih = None
                    m2 = float(r[7] or 0)  # M2_GERCEK
                    if etiket_tarih:
                        try:
                            et_date = etiket_tarih.date() if hasattr(etiket_tarih, 'date') else etiket_tarih
                            if et_date == bugun:
                                bugun_etiketlenen_say += 1
                                bugun_etiketlenen_m2 += m2
                        except Exception:
                            pass

                cur.close()
                self.after(0, lambda r=rows, bk=bekleyen_say, bs=bugun_etiketlenen_say, bm=bugun_etiketlenen_m2:
                           self._apply_fast_load_stats(r, bk, bs, bm))
            except Exception as err:
                logger.exception("_yukle_tum")
                self.after(0, lambda err_msg=str(err): self._durum(f"❌ {err_msg}", RED))
            finally:
                self._loading = False
                if self._pending_refresh:
                    self._pending_refresh = False
                    try:
                        self.after(100, self._yukle_tum)
                    except Exception:
                        pass

        threading.Thread(target=_fetch, daemon=True).start()

    def _siparis_yukle(self, sip_no: str):
        if not self._conn: return
        cur = self._ensure_conn().cursor()
        _set_cur_timeout(cur)
        parent = self._dialog_parent()
        try:
            cur.execute(
                "SELECT ETIKETTARIH_Tarih, MUSTERI, PALET, RENK, "
                "COALESCE(ONAY_DT, TRY_CAST(NULLIF(LTRIM(RTRIM(ISNULL(ONAYTARIHI,''))), '') AS DATETIME)) AS ONAY_DT, "
                "ONAY, "
                "SIPARISTARIHI_Tarih FROM SIPARISLER WHERE SIPARISNO=?", (sip_no,))
            kontrol = cur.fetchone()
            if not kontrol:
                messagebox.showinfo("Bilgi", "Sipariş bulunamadı!", parent=parent)
                self._temizle(); return

            et, musteri, palet_db, renk, onay_dt, onay, sip_t = kontrol

            if onay_dt is None:
                try: gun = (date.today() - sip_t.date()).days if sip_t else 0
                except Exception as e: logger.debug("Gün hesaplama hatası: %s", e); gun = 0
                if gun > 10:
                    messagebox.showinfo("Bilgi", "10 günden eski ve onaysız sipariş!", parent=parent)
                    self._temizle(); return

            self._renk = str(renk or "").strip()
            self._listele(sip_no)
            self._durum(f"Renk: {self._renk} — {len(self.tree.get_children())} adet")

            if et:
                et_str = fmt_date(et) if et else "-"
                if not messagebox.askyesno(
                    "Etiket Tekrarı",
                    f"Bu siparişe {et_str} tarihinde etiket çıkartıldı.\nTekrar çıkaracak mısınız?",
                    parent=parent,
                ):
                    # SON OKUTULAN guncelle - iptal edildi ama bilgi gosterilsin
                    try:
                        if hasattr(self, 'lbl_son_okutulan') and self.lbl_son_okutulan.winfo_exists():
                            palet = self.txt_palet.get().strip() or ""
                            if palet:
                                self.lbl_son_okutulan.config(text=f"#{sip_no} | {et_str} | Palet: {palet} (Iptal)")
                            else:
                                self.lbl_son_okutulan.config(text=f"#{sip_no} | {et_str} (Iptal)")
                    except Exception:
                        pass
                    self._temizle()
                    return
        except Exception as e:
            messagebox.showerror("Hata", str(e), parent=parent)
            logger.exception("Sipariş yükleme")
        finally:
            cur.close()

    def _fetch_color_orders(self, renk: str):
        if not self._conn or not renk:
            return []
        cur = self._ensure_conn().cursor()
        _set_cur_timeout(cur)
        try:
            onay_expr = self._sql_effective_onay_expr()
            kesim_expr = self._sql_stage_datetime_expr("KESIM_Tarih", "KESIM")
            sip_expr = self._sql_stage_datetime_expr("SIPARISTARIHI_Tarih", "SIPARISTARIHI")
            etiket_expr = self._sql_stage_datetime_expr("ETIKETTARIH_Tarih", "ETIKETTARIH")
            tutkal_expr = self._sql_stage_datetime_expr("TUTKAL_Tarih", "TUTKAL")
            membran_expr = self._sql_stage_datetime_expr("MEMBRAN_Tarih", "MEMBRAN")
            sevk_expr = self._sql_stage_datetime_expr("SEVKTARIHI_Tarih", "SEVKTARIHI")
            cur.execute(f"""
                SELECT SIPARISNO, MUSTERI, ISNULL(MODEL,'') AS MODEL, RENK, ONAY, {kesim_expr} AS KESIM_DT, PALET,
                       ISNULL(TOPLAMM2, ISNULL(M2, 0)), {sip_expr} AS SIP_T, {onay_expr} AS ONAY_DT,
                       ISNULL(RENK2,''), TESLIMTARIHI_Tarih, ISNULL(SIPARISTURU,''),
                       {etiket_expr} AS ETIKET_DT
                FROM SIPARISLER
                WHERE RENK=? AND {tutkal_expr} IS NULL AND {membran_expr} IS NULL
                  AND {sevk_expr} IS NULL AND TRY_CAST(SIPARISNO AS INT) > ?
                ORDER BY CASE WHEN ISNULL(PALET,'') <> '' THEN 0 ELSE 1 END,
                         CASE WHEN ISNULL(RENK2,'') LIKE '%speshno%' THEN 0 ELSE 1 END,
                         TESLIMTARIHI_Tarih ASC,
                         TRY_CAST(SIPARISNO AS INT) DESC
            """, (renk, SIP_MIN))
            return cur.fetchall()
        finally:
            cur.close()

    def _fetch_order_detail_rows(self, sip_no: str):
        if not self._conn or not sip_no:
            return []
        cur = self._ensure_conn().cursor()
        _set_cur_timeout(cur)
        try:
            cur.execute("SELECT * FROM SIPAYRINTI WHERE SIPARISNO = ? ORDER BY ID", (sip_no,))
            rows = cur.fetchall()
            col_names = [c[0].upper() for c in cur.description]
        finally:
            cur.close()

        detaylar = []
        for row in rows:
            data = dict(zip(col_names, row))
            try:
                boy = float(data.get("BOY") or 0)
            except Exception:
                boy = 0.0
            try:
                en = float(data.get("EN") or 0)
            except Exception:
                en = 0.0
            try:
                adet = int(float(data.get("ADET") or 0))
            except Exception:
                adet = 0
            try:
                m2 = float(data.get("M2") or 0)
            except Exception:
                m2 = 0.0
            if m2 <= 0 and boy > 0 and en > 0 and adet > 0:
                m2 = round((boy * en * adet) / 10000.0, 3)
            try:
                birim_fiyat = float(data.get("M2FIYATI") or 0)
            except Exception:
                birim_fiyat = 0.0
            try:
                toplam = float(data.get("TUTARI") or 0)
            except Exception:
                toplam = 0.0

            detaylar.append(
                {
                    "id": data.get("ID"),
                    "model": str(data.get("MODEL") or "").strip(),
                    "renk": str(data.get("RENK") or "").strip(),
                    "ozellik": str(data.get("OZELLIK") or "").strip(),
                    "boy": boy,
                    "en": en,
                    "adet": adet,
                    "m2": m2,
                    "birim_fiyat": birim_fiyat,
                    "toplam": toplam,
                }
            )
        return detaylar

    def _listele(self, sip_no: str):
        rows = self._fetch_color_orders(self._renk)
        self._doldur_tree(rows, secili_sip_no=sip_no, same_color_mode=True)

    def _close_renk_grup_dialog(self):
        dlg = getattr(self, "_renk_grup_dialog", None)
        self._renk_grup_dialog = None
        if dlg is None:
            return
        try:
            if dlg.winfo_exists():
                dlg.destroy()
        except Exception:
            pass

    def _load_order_from_color_dialog(self, sip_no: str, palet: str = "", dialog=None):
        sip_no = str(sip_no or "").strip()
        if len(sip_no) != 6 or not sip_no.isdigit():
            return

        try:
            self.txt_sipno.delete(0, "end")
            self.txt_sipno.insert(0, sip_no)
            self.txt_sipno.selection_range(0, "end")
            self.txt_sipno.icursor("end")
        except Exception:
            pass

        try:
            self.txt_palet.delete(0, "end")
            palet_text = str(palet or "").strip()
            if palet_text and palet_text != "-":
                self.txt_palet.insert(0, palet_text)
            else:
                self.txt_palet.insert(0, "PALET NUMARASI VERİNİZ")
        except Exception:
            pass

        if dialog is not None:
            try:
                if dialog.winfo_exists():
                    dialog.destroy()
            except Exception:
                pass
            if dialog == getattr(self, "_renk_grup_dialog", None):
                self._renk_grup_dialog = None

        self._siparis_yukle(sip_no)
        self.after(50, self._preview_guncelle)
        try:
            if self.txt_palet.get().strip() in PALET_PLACEHOLDERS:
                self.txt_palet.focus_set()
                self.txt_palet.selection_range(0, "end")
            else:
                self.txt_sipno.focus_set()
        except Exception:
            pass

    def _open_renk_grup_dialog(self, renk: str, secili_sip_no: str = ""):
        renk = str(renk or "").strip()
        if not renk:
            return

        rows = self._fetch_color_orders(renk)
        if not rows:
            messagebox.showinfo("Bilgi", f"{renk} rengine ait aktif sipariş bulunamadı.", parent=self._dialog_parent())
            return

        self._close_renk_grup_dialog()

        dlg = tk.Toplevel(self._dialog_parent())
        self._renk_grup_dialog = dlg
        dlg.title(f"Renk Grubu - {renk}")
        dlg.configure(bg="#f4f6f8")
        dlg.geometry(f"{max(dlg.winfo_screenwidth(), 1280)}x{max(dlg.winfo_screenheight(), 780)}+0+0")
        dlg.minsize(1100, 700)
        try:
            dlg.transient(self._dialog_parent())
            dlg.grab_set()
        except Exception:
            pass
        def _maximize_dialog():
            try:
                if dlg.winfo_exists():
                    dlg.state("zoomed")
            except Exception:
                try:
                    if dlg.winfo_exists():
                        dlg.geometry(f"{dlg.winfo_screenwidth()}x{dlg.winfo_screenheight()}+0+0")
                except Exception:
                    pass
        dlg.after(20, _maximize_dialog)

        def _cleanup():
            if dlg == getattr(self, "_renk_grup_dialog", None):
                self._renk_grup_dialog = None
            try:
                dlg.destroy()
            except Exception:
                pass

        dlg.protocol("WM_DELETE_WINDOW", _cleanup)

        toplam_m2 = 0.0
        en_yakin_teslim = None
        satirlar = []
        for row in rows:
            parsed = self._parse_tree_row(row)
            toplam_m2 += parsed["m2"]
            tes_t = parsed["tes_t"]
            if tes_t:
                try:
                    td = tes_t.date() if hasattr(tes_t, "date") else tes_t
                    if en_yakin_teslim is None or td < en_yakin_teslim:
                        en_yakin_teslim = td
                except Exception:
                    pass
            satirlar.append(parsed)

        top_bar = tk.Frame(dlg, bg="#f4f6f8")
        top_bar.pack(fill="x", padx=14, pady=(14, 6))
        left_hdr = tk.Frame(top_bar, bg="#f4f6f8")
        left_hdr.pack(side="left", fill="x", expand=True)
        tk.Label(
            left_hdr,
            text=f"RENK GRUBU: {renk}",
            bg="#f4f6f8",
            fg="#0f4c81",
            font=("Segoe UI", 15, "bold"),
            anchor="w",
        ).pack(fill="x")
        tk.Label(
            left_hdr,
            text=(
                f"{len(satirlar)} sipariş  |  Toplam {toplam_m2:.2f} m²"
                + (f"  |  En yakın teslim: {fmt_date(en_yakin_teslim)}" if en_yakin_teslim else "")
            ),
            bg="#f4f6f8",
            fg="#374151",
            font=("Segoe UI", 10),
            anchor="w",
        ).pack(fill="x", pady=(4, 0))
        tk.Label(
            left_hdr,
            text="Üst listede siparişe çift tıklayınca içerik altta açılır. 'Seçileni Getir' ana Etiket/Palet ekranına yükler.",
            bg="#f4f6f8",
            fg="#6b7280",
            font=("Segoe UI", 9),
            anchor="w",
        ).pack(fill="x", pady=(4, 0))
        tk.Button(
            top_bar,
            text="✖ Kapat",
            font=("Segoe UI", 10, "bold"),
            bg=RED,
            fg=WHITE,
            relief="flat",
            padx=16,
            pady=5,
            cursor="hand2",
            command=_cleanup,
        ).pack(side="right", padx=(12, 0))

        paned = tk.PanedWindow(
            dlg,
            orient="vertical",
            sashwidth=8,
            sashrelief="flat",
            bd=0,
            bg="#cbd5e1",
        )
        paned.pack(fill="both", expand=True, padx=14, pady=(0, 10))

        frm = tk.Frame(paned, bg="#f4f6f8")
        det_frm = tk.Frame(paned, bg="#f4f6f8")
        paned.add(frm, minsize=260, stretch="always")
        paned.add(det_frm, minsize=220, stretch="always")

        cols = ("sipno", "musteri", "model", "renk2", "teslim", "onay", "kesim", "etiket", "palet", "m2", "durum")
        widths = [90, 220, 120, 160, 110, 100, 110, 110, 80, 90, 170]
        tree = ttk.Treeview(frm, columns=cols, show="headings", height=20)
        for col, width, text in zip(
            cols,
            widths,
            ("Sipariş No", "Müşteri", "Model", "Renk 2", "Teslim", "Onay", "Kesim", "Etiket", "Palet", "M²", "Durum"),
        ):
            tree.heading(col, text=text, anchor="center")
            tree.column(col, width=width, anchor="center", minwidth=50)
        tree.column("musteri", anchor="w")
        tree.column("durum", anchor="w")
        tree.column("renk2", anchor="w")

        tree.tag_configure("press", background=TABLE_BG, foreground="#90ffb0")
        tree.tag_configure("press_acil", background="#b71c1c", foreground="white")
        tree.tag_configure("etiket", background="#234a1e", foreground="#d8ffc8")
        tree.tag_configure("etiket_acil", background="#b71c1c", foreground="white")
        tree.tag_configure("cnc", background="#1a4f22", foreground="#bde8c4")
        tree.tag_configure("cnc_acil", background="#b71c1c", foreground="white")
        tree.tag_configure("bekliyor", background=TABLE_ALT, foreground="#ffe3a6")
        tree.tag_configure("bekliyor_acil", background="#b71c1c", foreground="white")

        ys = ttk.Scrollbar(frm, orient="vertical", command=tree.yview)
        xs = ttk.Scrollbar(frm, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        tree.grid(row=0, column=0, sticky="nsew")
        ys.grid(row=0, column=1, sticky="ns")
        xs.grid(row=1, column=0, sticky="ew")
        frm.rowconfigure(0, weight=1)
        frm.columnconfigure(0, weight=1)

        det_hdr = tk.Frame(det_frm, bg="#eef2f7")
        det_hdr.pack(fill="x", pady=(0, 6))
        detail_title_var = tk.StringVar(value="SİPARİŞ İÇERİĞİ")
        detail_info_var = tk.StringVar(value="Üst listede bir siparişe çift tıklayın.")
        tk.Label(
            det_hdr,
            textvariable=detail_title_var,
            bg="#eef2f7",
            fg="#0f4c81",
            font=("Segoe UI", 12, "bold"),
            anchor="w",
        ).pack(fill="x", padx=10, pady=(8, 0))
        tk.Label(
            det_hdr,
            textvariable=detail_info_var,
            bg="#eef2f7",
            fg="#475569",
            font=("Segoe UI", 9),
            anchor="w",
        ).pack(fill="x", padx=10, pady=(2, 8))

        det_cols = ("id", "model", "renk", "ozellik", "boy", "en", "adet", "m2")
        det_widths = [70, 140, 220, 260, 90, 90, 90, 100]
        detail_tree = ttk.Treeview(det_frm, columns=det_cols, show="headings", height=10)
        for col, width, text in zip(
            det_cols,
            det_widths,
            ("ID", "Model", "Renk", "Özellik", "Boy", "En", "Adet", "M²"),
        ):
            detail_tree.heading(col, text=text, anchor="center")
            detail_tree.column(col, width=width, anchor="center", minwidth=50)
        detail_tree.column("ozellik", anchor="w")
        detail_tree.column("renk", anchor="w")
        detail_tree.column("model", anchor="w")

        det_ys = ttk.Scrollbar(det_frm, orient="vertical", command=detail_tree.yview)
        det_xs = ttk.Scrollbar(det_frm, orient="horizontal", command=detail_tree.xview)
        detail_tree.configure(yscrollcommand=det_ys.set, xscrollcommand=det_xs.set)
        detail_tree.pack(fill="both", expand=True, side="left")
        det_ys.pack(fill="y", side="right")
        det_xs.pack(fill="x", side="bottom")

        secili_iid = None
        for parsed in satirlar:
            cls = self._classify_row(
                parsed["onay"],
                parsed["onay_dt"],
                parsed["kesim_t"],
                parsed["palet"],
                parsed["sip_t"],
                same_color_mode=True,
            )
            if not cls:
                continue
            durum, base_tag, _, _ = cls
            acil = is_acil({"renk2": parsed["renk2"], "siparisturu": parsed["turu"]})
            tag = f"{base_tag}_acil" if acil else base_tag
            palet_str = str(parsed["palet"]).strip() if str(parsed["palet"] or "").strip() else "-"
            durum_goster = self._format_status_text(
                durum,
                base_tag,
                parsed["tes_t"],
                sip_t=parsed["sip_t"],
                onay_dt=parsed["onay_dt"],
                kesim_t=parsed["kesim_t"],
                etk_t=parsed["etk_t"],
            )
            iid = tree.insert(
                "",
                "end",
                tags=(tag,),
                values=(
                    parsed["sno"],
                    parsed["mus"] or "",
                    parsed["model"] or "",
                    parsed["renk2"] or "",
                    fmt_date(parsed["tes_t"]),
                    str(parsed["onay"] or "-").strip(),
                    fmt_date(parsed["kesim_t"]),
                    fmt_date(parsed["etk_t"]),
                    palet_str,
                    f"{parsed['m2']:.2f}",
                    durum_goster,
                ),
            )
            if str(parsed["sno"]) == str(secili_sip_no):
                secili_iid = iid

        def _fmt_num(value, decimals=2):
            try:
                return f"{float(value or 0):.{decimals}f}"
            except Exception:
                return f"{0:.{decimals}f}"

        def _show_selected_detail(_event=None):
            sel = tree.selection()
            if not sel:
                return
            values = tree.item(sel[0], "values")
            sip_no = str(values[0]) if values else ""
            if not sip_no:
                return
            detail_tree.delete(*detail_tree.get_children())
            detaylar = self._fetch_order_detail_rows(sip_no)
            detail_title_var.set(f"SİPARİŞ İÇERİĞİ - #{sip_no}")
            detail_info_var.set(
                f"{values[1] if len(values) > 1 else ''}  |  Model: {values[2] if len(values) > 2 else ''}  |  Teslim: {values[4] if len(values) > 4 else '-'}"
            )
            if not detaylar:
                detail_tree.insert("", "end", values=("-", "Detay bulunamadı", "", "", "", "", "", ""))
                return
            for det in detaylar:
                detail_tree.insert(
                    "",
                    "end",
                    values=(
                        det["id"] or "",
                        det["model"],
                        det["renk"],
                        det["ozellik"] or "-",
                        _fmt_num(det["boy"], 1),
                        _fmt_num(det["en"], 1),
                        det["adet"],
                        _fmt_num(det["m2"], 2),
                    ),
                )

        def _send_selected_to_main(_event=None):
            sel = tree.selection()
            if not sel:
                return
            values = tree.item(sel[0], "values")
            sip_no = str(values[0]) if values else ""
            palet = str(values[8]) if len(values) > 8 else ""
            self._load_order_from_color_dialog(sip_no, palet, dialog=dlg)

        tree.bind("<Double-1>", _show_selected_detail)

        alt = tk.Frame(dlg, bg="#f4f6f8")
        alt.pack(fill="x", padx=14, pady=(0, 14))
        tk.Button(
            alt,
            text="SEÇİLENİ GETİR",
            font=("Segoe UI", 10, "bold"),
            bg=ACCENT,
            fg=WHITE,
            relief="flat",
            padx=18,
            pady=6,
            cursor="hand2",
            command=_send_selected_to_main,
        ).pack(side="left")
        tk.Button(
            alt,
            text="KAPAT",
            font=("Segoe UI", 10, "bold"),
            bg=RED,
            fg=WHITE,
            relief="flat",
            padx=18,
            pady=6,
            cursor="hand2",
            command=_cleanup,
        ).pack(side="right")

        if secili_iid:
            tree.selection_set(secili_iid)
            tree.focus(secili_iid)
            tree.see(secili_iid)
        else:
            first = tree.get_children()
            if first:
                tree.selection_set(first[0])
                tree.focus(first[0])
                tree.see(first[0])
        dlg.after(50, _show_selected_detail)

        try:
            dlg.lift()
            dlg.focus_force()
        except Exception:
            pass

    def _doldur_tree(self, rows, bekleyen_say=0, bugun_etiketlenen_say=0, bugun_etiketlenen_m2=0.0, secili_sip_no=None, same_color_mode=False, hedef_palet=None, keep_loading=False):
        self.tree.delete(*self.tree.get_children())
        palet_ilk = None
        sel_iid = None
        meta = []
        stats = {"PRESS HAZIR": 0.0, "ONAY BEKLİYOR": 0.0,
                 "CNC KESİMDE": 0.0, "ETİKET HAZIR": 0.0, "TOPLAM": 0.0}
        row_infos = []
        metric_details = {
            "kesilecek": [],
            "etiketlenecek": [],
            "onay_bekleyen": [],
            "membrana_hazir": [],
            "bugun_etiketlenen": [],
        }
        today = datetime.now().date()
        waiting_cutoff = date(2026, 1, 1)

        for r in rows:
            parsed = self._parse_tree_row(r)
            sno = parsed["sno"]
            mus = parsed["mus"]
            model = parsed["model"]
            renk = parsed["renk"]
            onay = parsed["onay"]
            kesim_t = parsed["kesim_t"]
            palet = parsed["palet"]
            m2_f = parsed["m2"]
            sip_t = parsed["sip_t"]
            onay_dt = parsed["onay_dt"]
            renk2 = parsed["renk2"]
            tes_t = parsed["tes_t"]
            turu = parsed["turu"]
            etk_t = parsed["etk_t"]

            cls = self._classify_row(onay, onay_dt, kesim_t, palet, sip_t, same_color_mode=same_color_mode)
            if not cls:
                continue
            durum, base_tag, stat_key, priority = cls

            acil = is_acil({"renk2": renk2, "siparisturu": turu})
            tag = f"{base_tag}_acil" if acil else base_tag
            palet_dolu = bool(palet and str(palet).strip() not in ("", "-"))
            kesim_str = fmt_date(kesim_t) if kesim_t else "-"
            palet_str = str(palet).strip() if palet_dolu else "-"
            etk_str = fmt_date(etk_t) if etk_t else "-"

            stats[stat_key] += m2_f
            stats["TOPLAM"] += m2_f
            if palet_ilk is None and palet_dolu:
                palet_ilk = palet_str

            try:
                if tes_t:
                    if hasattr(tes_t, "toordinal"):
                        tes_sort = tes_t.toordinal()
                    else:
                        tes_sort = 999999999
                else:
                    tes_sort = 999999999
            except Exception:
                tes_sort = 999999999
            try:
                sno_sort = -int(str(sno))
            except Exception:
                sno_sort = 0

            hedef_once = 0
            if hedef_palet:
                hedef_once = 0 if palet_str == str(hedef_palet).strip() else 1

            durum_goster = self._format_status_text(
                durum,
                base_tag,
                tes_t,
                sip_t=sip_t,
                onay_dt=onay_dt,
                kesim_t=kesim_t,
                etk_t=etk_t,
            )
            values = (sno, mus or "", model or "", renk or "",
                      str(onay or "-").strip(), kesim_str, etk_str, palet_str,
                      f"{m2_f:.2f}", durum_goster)

            try:
                sip_date = sip_t.date() if hasattr(sip_t, "date") else sip_t
            except Exception:
                sip_date = None
            current_waiting_row = bool(sip_date and sip_date >= waiting_cutoff)

            if base_tag == "press":
                metric_details["membrana_hazir"].append(values)
            elif base_tag == "cnc" and current_waiting_row:
                metric_details["kesilecek"].append(values)
            elif base_tag == "etiket" and not etk_t and current_waiting_row:
                metric_details["etiketlenecek"].append(values)
            elif base_tag == "bekliyor" and current_waiting_row:
                metric_details["onay_bekleyen"].append(values)

            try:
                etk_date = etk_t.date() if hasattr(etk_t, "date") else etk_t
                if etk_date == today:
                    metric_details["bugun_etiketlenen"].append(values)
            except Exception:
                pass

            row_infos.append({
                "values": values,
                "tags": (tag,),
                "sno": sno,
                "priority": priority,
                "hedef_once": hedef_once,
                "palet_dolu": palet_dolu,
                "acil": acil,
                "meta": {"sipno": sno, "musteri": mus or "", "renk2": renk2, "tes_t": tes_t},
                "legacy_sort": (hedef_once, priority, tes_sort, sno_sort),
            })

        if same_color_mode or hedef_palet:
            row_infos.sort(key=lambda x: x["legacy_sort"])
        else:
            def _row_color_key(info):
                return renk_grup_anahtari(
                    info["values"][3],
                    info["meta"].get("renk2"),
                    fallback=f"SIP-{info['sno']}",
                )

            def _row_priority(info):
                return (
                    info.get("priority", 0),
                    0 if info.get("palet_dolu") else 1,
                )

            def _row_tiebreaker(info):
                try:
                    return -int(str(info["sno"]).strip())
                except Exception:
                    return 0

            row_infos, _ = sort_rows_by_color_delivery_group(
                row_infos,
                color_key_getter=_row_color_key,
                delivery_getter=lambda info: info["meta"].get("tes_t"),
                urgent_getter=lambda info: info.get("acil", False),
                row_priority_getter=_row_priority,
                row_tiebreaker_getter=_row_tiebreaker,
            )

        for info in row_infos:
            iid = self.tree.insert("", "end", tags=info["tags"], values=info["values"])
            if secili_sip_no and str(info["sno"]) == str(secili_sip_no):
                sel_iid = iid
            meta.append(info["meta"])

        for k, lbl in self._stat_lbls.items():
            lbl.config(text=f"{stats.get(k, 0):.1f}")

        if not same_color_mode and not hedef_palet:
            self._apply_header_metrics(self._compute_header_metrics(rows))

        # Ticker mesajlarini guncelle
        from datetime import datetime as _dt
        self._load_ticker_messages(rows, _dt.now().date())

        acil_list, yaklasan_list = uyari_metinleri(meta)
        all_warnings = acil_list + yaklasan_list
        mevcut_alert = (self._alert_text or "").strip()
        if all_warnings:
            warning_text = "  |  ".join(all_warnings)
            self._alert_text = f"{mevcut_alert}  |  {warning_text}" if mevcut_alert else warning_text
            # Ticker zaten güncellendi, ek olarak ticker frame rengini ayarla
            try:
                if hasattr(self, '_ticker_canvas') and self._ticker_canvas.winfo_exists():
                    self._ticker_canvas.config(bg="#1a0000")
            except Exception:
                pass
        else:
            if mevcut_alert:
                pass  # Ticker zaten güncellendi
            else:
                self._alert_text = ""
                # Ticker varsayılan mesaja döndü (ticker zaten _load_ticker_messages'te ayarlandı)
                try:
                    if hasattr(self, '_ticker_canvas') and self._ticker_canvas.winfo_exists():
                        self._ticker_canvas.config(bg="#1a0a00")
                except Exception:
                    pass

        if secili_sip_no and palet_ilk:
            self.txt_palet.delete(0, "end")
            self.txt_palet.insert(0, palet_ilk)
        elif secili_sip_no:
            self.txt_palet.delete(0, "end")
            self.txt_palet.insert(0, "PALET NUMARASI VERİNİZ")

        if sel_iid:
            self.tree.selection_set(sel_iid)
            self.tree.focus(sel_iid)
            self.tree.see(sel_iid)

        self._all_rows_data = [
            (self.tree.item(iid)["values"], self.tree.item(iid)["tags"])
            for iid in self.tree.get_children()
        ]
        self._metric_detail_rows = metric_details
        total = len(self._all_rows_data)

        # BUGUN ETIKETLENEN GOSTER
        if hasattr(self, "lbl_bugun") and self.lbl_bugun.winfo_exists():
            self.lbl_bugun.config(text=f"{bugun_etiketlenen_m2:.2f} m²")
        if hasattr(self, "lbl_bugun_adet") and self.lbl_bugun_adet.winfo_exists():
            self.lbl_bugun_adet.config(text=str(bugun_etiketlenen_say))
        if hasattr(self, "lbl_bugun_oran") and self.lbl_bugun_oran.winfo_exists():
            oran = (float(bugun_etiketlenen_say or 0) / float(bugun_etiketlenen_m2 or 0.0)) if bugun_etiketlenen_m2 else 0.0
            self.lbl_bugun_oran.config(text=f"{oran:.1f}" if oran > 0 else "—")

        self._durum(
            "⏳ İstatistikler hazırlanıyor..."
            if keep_loading else
            f"✅ {total} sipariş yüklendi — teslim öncelikli renk gruplu",
            ACCENT if keep_loading else GREEN,
        )
        self.after(1, self._filtrele)

    def _apply_fast_load_stats(self, rows, bekleyen_say, bugun_etiketlenen_say, bugun_etiketlenen_m2):
        metrics = self._compute_header_metrics(rows)
        metrics["bugun_etiketlenen_m2"] = bugun_etiketlenen_m2
        metrics["bugun_etiketlenen_adet"] = bugun_etiketlenen_say
        metrics["bugun_etiket_m2_oran"] = (
            float(bugun_etiketlenen_say or 0) / float(bugun_etiketlenen_m2 or 0.0)
            if bugun_etiketlenen_m2 else 0.0
        )
        self._apply_header_metrics(metrics)
        self._loading = False
        self._durum(f"✅ {len(rows)} sipariş yüklendi — teslim öncelikli renk gruplu", GREEN)

    def _liste_secildi(self, event=None):
        sel = self.tree.selection()
        if not sel: return
        v = self.tree.item(sel[0])["values"]
        self.txt_sipno.delete(0, "end")
        self.txt_sipno.insert(0, str(v[0]))
        if len(v) > 7 and v[7] and v[7] != "-":
            self.txt_palet.delete(0, "end")
            self.txt_palet.insert(0, str(v[7]))
        self.after(30, self._preview_guncelle)

    def _siparis_detay(self, event=None):
        sel = self.tree.selection()
        if not sel: return
        v = self.tree.item(sel[0])["values"]
        sip_no = str(v[0])
        renk   = str(v[3]) if len(v) > 3 else ""

        self.txt_sipno.delete(0, "end")
        self.txt_sipno.insert(0, sip_no)

        if renk:
            self._open_renk_grup_dialog(renk, secili_sip_no=sip_no)
            self._durum(f"Renk grubu penceresi açıldı: {renk}", "#f39c12")
        else:
            self._siparis_yukle(sip_no)
        self.after(50, self._preview_guncelle)

    def _temizle(self):
        self._close_renk_grup_dialog()
        if self._sipno_load_job:
            try:
                self.after_cancel(self._sipno_load_job)
            except Exception:
                pass
            self._sipno_load_job = None
        try:
            if self.txt_sipno.winfo_exists():
                self.txt_sipno.delete(0, "end")
            if self.txt_palet.winfo_exists():
                self.txt_palet.delete(0, "end")
            if self.tree.winfo_exists():
                self.tree.delete(*self.tree.get_children())
        except Exception:
            pass
        self._renk = None
        self._focus_sipno()


    def _temizle_tam(self):
        self._temizle()
        if hasattr(self, "_ara_var"):
            self._ara_var.set("")
        if hasattr(self, "_filtre_mod"):
            self._filtre_mod.set("TUMU")
        for var in getattr(self, "_column_filter_vars", {}).values():
            try:
                var.set("")
            except Exception:
                pass
        self._yukle_tum()

    # ---------- İŞLEM FONKSİYONLARI ----------

    def _palet_guncelle(self):
        _op_key = "_palet_guncelle"
        if _op_key in self._active_ops:
            self._durum("⏳ İşlem sürüyor...", ORANGE)
            return
        self._active_ops.add(_op_key)
        sip_no = self.txt_sipno.get().strip()
        palet  = self.txt_palet.get().strip()
        if palet in ("PALET NUMARASI VERİNİZ", "PALET NUMARASI VERİN"):
            messagebox.showerror("Hata", "Palet numarası giriniz!"); self._active_ops.discard(_op_key); return
        if len(sip_no) != 6:
            messagebox.showerror("Hata", "Sipariş numarası 6 haneli olmalı!"); self._active_ops.discard(_op_key); return
        if not palet.isdigit():
            messagebox.showerror("Hata", "Palet numarası sayısal olmalı!"); self._active_ops.discard(_op_key); return
        if not self._renk:
            messagebox.showerror("Hata", "Önce sipariş no giriniz."); self._active_ops.discard(_op_key); return
        if not self._validate_palette_assignment(
            sip_no,
            palet,
            self._renk,
            parent=self._dialog_parent(),
        ):
            self._active_ops.discard(_op_key)
            return

        cur = self._ensure_conn().cursor()
        _set_cur_timeout(cur)
        try:
            cur.execute("UPDATE SIPARISLER SET PALET=? WHERE SIPARISNO=?", (palet, sip_no))
            self._conn.commit()
            self._durum(f"Palet güncellendi → {sip_no} = {palet}", GREEN)
        except Exception as e:
            messagebox.showerror("Hata", str(e))
        finally:
            cur.close()
            self._active_ops.discard(_op_key)
        self._listele(sip_no)

    # ---- DÜZELTİLMİŞ PALET GÖNDERME FONKSİYONU ----
    def _membrana_palet(self):
        _op_key = "_membrana_palet"
        if _op_key in self._active_ops:
            self.lbl_mem_msg.config(text="⏳ İşlem sürüyor...", fg=ORANGE)
            return
        self._active_ops.add(_op_key)

        palet = self.ent_mem_palet.get().strip()
        if not palet:
            self.lbl_mem_msg.config(text="⚠ Lütfen palet numarası girin!", fg=ORANGE)
            self._active_ops.discard(_op_key)
            return

        # Bağlantıyı yenile (kopmuşsa)
        try:
            if not self._conn or self._conn.closed:
                self._connect()
        except Exception:
            self._connect()

        try:
            # Aynı renk uyarısı
            uyari = self._build_same_color_warning(palet)
            if uyari and not messagebox.askyesno("Aynı Renkte Bekleyen Siparişler Var", uyari, parent=self.winfo_toplevel()):
                self.lbl_mem_msg.config(text="⏸ Gönderme iptal edildi.", fg=ORANGE)
                return

            cur = self._ensure_conn().cursor()
            _set_cur_timeout(cur)
            now_str = datetime.now().strftime("%d.%m.%Y %H:%M")
            onay_expr  = self._sql_effective_onay_expr()
            kesim_expr = self._sql_stage_datetime_expr("KESIM_Tarih", "KESIM")
            etiket_expr = self._sql_stage_datetime_expr("ETIKETTARIH_Tarih", "ETIKETTARIH")
            tutkal_expr = self._sql_stage_datetime_expr("TUTKAL_Tarih", "TUTKAL")
            membran_expr = self._sql_stage_datetime_expr("MEMBRAN_Tarih", "MEMBRAN")
            sevk_expr = self._sql_stage_datetime_expr("SEVKTARIHI_Tarih", "SEVKTARIHI")

            cur.execute(f"""
                SELECT SIPARISNO,
                       {onay_expr}   AS ONAY_DT,
                       {kesim_expr}  AS KESIM_DT,
                       {etiket_expr} AS ETIKET_DT
                FROM SIPARISLER
                WHERE LTRIM(RTRIM(ISNULL(CAST(PALET AS NVARCHAR(50)),'') )) = ?
                  AND {tutkal_expr} IS NULL
                  AND {membran_expr} IS NULL
                  AND {sevk_expr} IS NULL
                  AND TRY_CAST(SIPARISNO AS INT) > ?
            """, (palet, SIP_MIN))
            kontrol_rows = cur.fetchall()
            count = len(kontrol_rows)
            if count == 0:
                self.lbl_mem_msg.config(
                    text=f"⚠ Palet {palet} için gönderilecek sipariş yok! (Zaten gönderilmiş veya palet yok)",
                    fg=ORANGE)
                cur.close()
                return

            eksik = []
            for siparis_no, onay_dt, kesim_dt, etiket_dt in kontrol_rows:
                hatalar = []
                if not onay_dt:
                    hatalar.append("onay tarihi")
                if not kesim_dt:
                    hatalar.append("kesim tarihi")
                if not etiket_dt:
                    hatalar.append("etiket tarihi")
                if hatalar:
                    eksik.append(f"#{siparis_no} ({', '.join(hatalar)})")
            if eksik:
                self.lbl_mem_msg.config(
                    text=f"🚫 Palet {palet} membrana gidemez. Eksik: {' | '.join(eksik[:5])}",
                    fg=RED)
                cur.close()
                return

            cur.execute(
                "UPDATE SIPARISLER "
                "SET TUTKAL_Tarih = GETDATE(), "
                "    TUTKAL       = ?, "
                "    PALET        = NULL "
                "WHERE LTRIM(RTRIM(ISNULL(CAST(PALET AS NVARCHAR(50)),'') )) = ? "
                f"  AND {tutkal_expr} IS NULL "
                f"  AND {membran_expr} IS NULL "
                f"  AND {sevk_expr} IS NULL "
                "  AND TRY_CAST(SIPARISNO AS INT) > ?",
                (now_str, palet, SIP_MIN)
            )
            self._conn.commit()
            etkilenen = cur.rowcount
            cur.close()

            self.lbl_mem_msg.config(text=f"✅ {etkilenen} sipariş membrana gönderildi (Palet {palet}).", fg=GREEN)
            self._yukle_tum()  # listeyi yenile

            # İsteğe bağlı: ilgili paleti temizle
            self.ent_mem_palet.delete(0, tk.END)

        except Exception as e:
            logger.exception("Palet membrana gönderme hatası")
            self.lbl_mem_msg.config(text=f"❌ Hata: {str(e)}", fg=RED)
            try:
                self._conn.rollback()
            except Exception:
                pass
        finally:
            self._active_ops.discard(_op_key)

    def _membrana_siparis(self):
        _op_key = "_membrana_siparis"
        if _op_key in self._active_ops:
            self.lbl_mem_msg.config(text="⏳ İşlem sürüyor...", fg=ORANGE)
            return
        self._active_ops.add(_op_key)
        sip = self.ent_mem_sip.get().strip()
        if not sip:
            self._active_ops.discard(_op_key)
            return
        cur = self._ensure_conn().cursor()
        _set_cur_timeout(cur)
        try:
            now_str = datetime.now().strftime("%d.%m.%Y %H:%M")
            onay_expr  = self._sql_effective_onay_expr()
            kesim_expr = self._sql_stage_datetime_expr("KESIM_Tarih", "KESIM")
            etiket_expr = self._sql_stage_datetime_expr("ETIKETTARIH_Tarih", "ETIKETTARIH")
            tutkal_expr = self._sql_stage_datetime_expr("TUTKAL_Tarih", "TUTKAL")
            membran_expr = self._sql_stage_datetime_expr("MEMBRAN_Tarih", "MEMBRAN")
            sevk_expr = self._sql_stage_datetime_expr("SEVKTARIHI_Tarih", "SEVKTARIHI")
            cur.execute(f"""
                SELECT {onay_expr}   AS ONAY_DT,
                       {kesim_expr}  AS KESIM_DT,
                       {etiket_expr} AS ETIKET_DT,
                       {tutkal_expr} AS TUTKAL_DT,
                       {membran_expr} AS MEMBRAN_DT,
                       {sevk_expr} AS SEVK_DT
                FROM SIPARISLER
                WHERE SIPARISNO=?
            """, (sip,))
            kontrol = cur.fetchone()
            if not kontrol:
                self.lbl_mem_msg.config(text=f"❌ Sipariş bulunamadı: {sip}", fg=RED)
                return
            onay_dt, kesim_dt, etiket_dt, tutkal_dt, membran_dt, sevk_dt = kontrol
            if not onay_dt:
                self.lbl_mem_msg.config(text=f"🚫 {sip} için onay tarihi yok.", fg=RED)
                return
            if not kesim_dt:
                self.lbl_mem_msg.config(text=f"🚫 {sip} için kesim tarihi yok.", fg=RED)
                return
            if not etiket_dt:
                self.lbl_mem_msg.config(text=f"🚫 {sip} için etiket tarihi yok.", fg=RED)
                return
            if tutkal_dt:
                self.lbl_mem_msg.config(text=f"ℹ {sip} zaten membrana gönderilmiş.", fg=ORANGE)
                return
            if membran_dt or sevk_dt:
                self.lbl_mem_msg.config(text=f"ℹ {sip} sonraki aşamada; tekrar gönderilemez.", fg=ORANGE)
                return

            cur.execute(
                "UPDATE SIPARISLER "
                "SET TUTKAL_Tarih      = GETDATE(), "
                "    TUTKAL            = ?, "
                "    PALET             = NULL "
                f"WHERE SIPARISNO=? AND {tutkal_expr} IS NULL AND {membran_expr} IS NULL AND {sevk_expr} IS NULL",
                (now_str, sip))
            self._conn.commit()
            self.lbl_mem_msg.config(text=f"✅ Sipariş {sip} membrana gönderildi.", fg=GREEN)
        except Exception as e:
            self.lbl_mem_msg.config(text=f"❌ {e}", fg=RED)
        finally:
            cur.close()
            self._active_ops.discard(_op_key)
        self._yukle_tum()

    def _membrana_geri_al(self):
        _op_key = "_membrana_geri_al"
        if _op_key in self._active_ops:
            self.lbl_mem_msg.config(text="⏳ İşlem sürüyor...", fg=ORANGE)
            return
        self._active_ops.add(_op_key)
        sip = self.ent_mem_geri.get().strip()
        if not sip:
            self._active_ops.discard(_op_key)
            return
        cur = self._ensure_conn().cursor()
        _set_cur_timeout(cur)
        try:
            membran_expr = self._sql_stage_datetime_expr("MEMBRAN_Tarih", "MEMBRAN")
            sevk_expr = self._sql_stage_datetime_expr("SEVKTARIHI_Tarih", "SEVKTARIHI")
            cur.execute(
                f"""
                UPDATE SIPARISLER
                SET TUTKAL_Tarih=NULL, TUTKAL=NULL
                WHERE SIPARISNO=? AND {membran_expr} IS NULL AND {sevk_expr} IS NULL
                """,
                (sip,))
            self._conn.commit()
            if cur.rowcount:
                self.lbl_mem_msg.config(text=f"⬅ Sipariş {sip} geri alındı.", fg=ORANGE)
            else:
                self.lbl_mem_msg.config(text=f"⚠ {sip} geri alınamadı; sonraki aşamada olabilir.", fg=ORANGE)
        except Exception as e:
            self.lbl_mem_msg.config(text=f"❌ {e}", fg=RED)
        finally:
            cur.close()
            self._active_ops.discard(_op_key)
        self._yukle_tum()

    def _membrana_geri_sip(self):
        _op_key = "_membrana_geri_sip"
        if _op_key in self._active_ops:
            self.lbl_mem_msg.config(text="⏳ İşlem sürüyor...", fg=ORANGE)
            return
        self._active_ops.add(_op_key)
        sip = self.ent_mem_geri_sip.get().strip()
        if not sip:
            self.lbl_mem_msg.config(text="⚠ Sipariş no giriniz!", fg=ORANGE)
            self._active_ops.discard(_op_key)
            return
        cur = self._ensure_conn().cursor()
        _set_cur_timeout(cur)
        try:
            tutkal_expr = self._sql_stage_datetime_expr("TUTKAL_Tarih", "TUTKAL")
            membran_expr = self._sql_stage_datetime_expr("MEMBRAN_Tarih", "MEMBRAN")
            sevk_expr = self._sql_stage_datetime_expr("SEVKTARIHI_Tarih", "SEVKTARIHI")
            cur.execute(
                f"SELECT {tutkal_expr}, {membran_expr}, {sevk_expr} FROM SIPARISLER WHERE SIPARISNO=?",
                (sip,))
            row = cur.fetchone()
            if not row:
                self.lbl_mem_msg.config(text=f"❌ Sipariş bulunamadı: {sip}", fg=RED)
                return
            if row[0] is None:
                self.lbl_mem_msg.config(text=f"⚠ {sip} membranada değil.", fg=ORANGE)
                return
            if row[1] or row[2]:
                self.lbl_mem_msg.config(text=f"🚫 {sip} sonraki aşamada; geri alınamaz.", fg=RED)
                return
            cur.execute(
                f"""
                UPDATE SIPARISLER
                SET TUTKAL_Tarih=NULL, TUTKAL=NULL
                WHERE SIPARISNO=? AND {membran_expr} IS NULL AND {sevk_expr} IS NULL
                """,
                (sip,))
            self._conn.commit()
            self.lbl_mem_msg.config(
                text=f"↩ Sipariş {sip} membranadan geri alındı.", fg=GREEN)
            self.ent_mem_geri_sip.delete(0, "end")
        except Exception as e:
            self.lbl_mem_msg.config(text=f"❌ {e}", fg=RED)
            logger.exception("membrana_geri_sip")
        finally:
            cur.close()
            self._active_ops.discard(_op_key)
        self._yukle_tum()

    def _palet_tasi(self):
        _op_key = "_palet_tasi"
        if _op_key in self._active_ops:
            self.lbl_tasi_msg.config(text="⏳ İşlem sürüyor...", fg=ORANGE)
            return
        self._active_ops.add(_op_key)
        a = self.ent_tasi_a.get().strip()
        b = self.ent_tasi_b.get().strip()
        if not a or not b:
            self.lbl_tasi_msg.config(text="Kaynak ve Hedef gerekli!", fg=RED); self._active_ops.discard(_op_key); return
        cur = self._ensure_conn().cursor()
        _set_cur_timeout(cur)
        try:
            active_filter = self._etiket_active_palette_filter_sql(include_etiket_done=False)
            cur.execute(
                f"""
                UPDATE SIPARISLER
                SET PALET=?
                WHERE LTRIM(RTRIM(CAST(ISNULL(PALET,'') AS NVARCHAR(50)))) = ?
                  AND {active_filter}
                """,
                (b, a))
            self._conn.commit()
            self.lbl_tasi_msg.config(text=f"✅ Palet {a} → {b} taşındı.", fg=GREEN)
        except Exception as e:
            self.lbl_tasi_msg.config(text=f"❌ {e}", fg=RED)
        finally:
            cur.close()
            self._active_ops.discard(_op_key)
        self._yukle_tum()

    def _get_effective_palet(self, fallback=""):
        palet = ""
        try:
            palet = self.txt_palet.get().strip()
        except Exception:
            palet = ""
        if palet in PALET_PLACEHOLDERS:
            palet = ""
        if palet:
            return palet
        palet = str(fallback or "").strip()
        return "" if palet in ("", "-") else palet

    # ---------- YAZDIRMA ----------
    def _etiket_olustur(self, logolu: bool = True, yatay: bool = False, preview: bool = False):
        if not HAS_PDF:
            messagebox.showerror("Hata", "ReportLab yüklü değil."); return False
        sip_no = self.txt_sipno.get().strip()
        if len(sip_no) != 6:
            messagebox.showerror("Hata", "Sipariş no 6 hane olmalı!"); return False

        try:
            onay_expr = self._sql_effective_onay_expr("s")
            kesim_expr = self._sql_stage_datetime_expr("s.KESIM_Tarih", "s.KESIM")
            with self._sql_cursor() as cur:
                cur.execute(f"""
                    SELECT s.MUSTERI, s.SIPARISNO, s.MODEL, s.RENK,
                           ISNULL(d.OZELLIK,'') AS OZELLIK,
                           d.BOY, d.EN, d.ADET, s.PALET,
                           s.ONAY, s.ONAY_DT, s.KESIM_Tarih,
                           ISNULL(s.SIPARISTURU,'NORMALNO') AS TURU,
                           ISNULL(s.TESLIMAT,'') AS TESLIMAT,
                           ISNULL(s.RENK2,'') AS FIRMA,
                           ISNULL(s.KARGO,'') AS KARGO,
                           ISNULL(s.FARK, 0) AS FARK,
                           {onay_expr} AS ONAY_DT_N,
                           {kesim_expr} AS KESIM_DT_N
                    FROM SIPARISLER s
                    INNER JOIN SIPAYRINTI d ON s.SIPARISNO=d.SIPARISNO
                    WHERE s.SIPARISNO=? ORDER BY d.ID
                """, (sip_no,))
                rows = cur.fetchall()
            if not rows:
                messagebox.showinfo("Bilgi", "Sipariş bulunamadı."); return False
            if not preview:
                if not rows[0][17]:
                    messagebox.showerror("Hata", "ONAYSIZ SİPARİŞ!"); return False
                if not rows[0][18]:
                    messagebox.showerror("Hata", "ÖNCE CNC'DE OKUTUNUZ!"); return False
                palet_yazdir = self.txt_palet.get().strip()
                if palet_yazdir and palet_yazdir.isdigit():
                    renk_text = self._renk or str(rows[0][3] or "").strip()
                    if not self._validate_palette_assignment(
                        sip_no,
                        palet_yazdir,
                        renk_text,
                        parent=self._dialog_parent(),
                    ):
                        return False

            total = sum(int(r[7] or 0) for r in rows)

            logo_img = None
            # "Logolu" secenegi baskili/hazir logolu etiket anlamina gelir;
            # bu durumda yazici tekrar logo basmaz. "Logosuz" etikette ise
            # fiziksel etikete bizim logo basmamiz gerekir.
            if not logolu:
                try:
                    for _lp in self._logo_candidates():
                        if os.path.exists(_lp):
                            logo_img = ImageReader(_lp); break
                except Exception:
                    pass

            from reportlab.pdfgen import canvas as rl_c
            from reportlab.lib.units import mm as _mm
            # Tüm modlar gerçek etiket alanı: 80 x 50 mm
            W = 80*_mm; H = 50*_mm

            gun_klas = datetime.now().strftime("%d.%m.%y")
            klas = os.path.join(r"C:\Etiketler", gun_klas)
            os.makedirs(klas, exist_ok=True)
            masaustu = os.path.join(os.path.expanduser("~"), "Desktop")
            klas_desk = os.path.join(masaustu, "Olusturulan Etiketler", gun_klas)
            os.makedirs(klas_desk, exist_ok=True)

            safe_mus = re.sub(r'[\\/*?:"<>|]', "", str(rows[0][0] or ""))
            fname = f"{sip_no}_{safe_mus}_{'yatay' if yatay else 'dikey'}{'_preview' if preview else ''}.pdf"
            pdf  = os.path.join(klas, fname)
            pdf2 = os.path.join(klas_desk, fname)

            c = rl_c.Canvas(pdf, pagesize=(W, H))
            cur_lbl = 0
            global_idx = 0
            for r in rows:
                mus          = str(r[0] or "")
                sno_r        = str(r[1])
                model        = str(r[2] or "")
                renk         = str(r[3] or "")
                ozellik      = str(r[4] or "")
                boy_f        = r[5] if r[5] is not None else 0
                en_f         = r[6] if r[6] is not None else 0
                adet         = int(r[7] or 0)
                palet_r      = self._get_effective_palet(str(r[8] or ""))
                tar          = datetime.now().strftime("%d.%m.%Y %H:%M")
                kesim_dt     = r[18] or r[11]
                kesim_tar    = fmt_date(kesim_dt) if kesim_dt else "-"
                siparisturu  = str(r[12] if len(r) > 12 else '')
                firma        = str(r[14] if len(r) > 14 else '')
                kargo        = str(r[15] if len(r) > 15 else '').strip()
                fark         = int(r[16] if len(r) > 16 else 0) if len(r) > 16 else 0

                if kargo or fark == 1:
                    teslim_turu = "KARGO"
                else:
                    teslim_turu = "FAB.TESLİM"

                if siparisturu.upper() in ("NORMAL", ""):
                    siparisturu = "NORMALNO"

                for idx in range(1, adet + 1):
                    global_idx += 1
                    cur_lbl += 1
                    if yatay:
                        self._draw_yatay(c, W, H, logolu, logo_img,
                                         sno_r, mus, firma, renk, model, boy_f, en_f,
                                         palet_r, tar, global_idx, total, 7.5,
                                         ozellik=ozellik, liste_kapak=total,
                                         teslim_turu=teslim_turu,
                                         siparisturu=siparisturu,
                                         trh_eu=teslim_turu)
                    else:
                        self._draw_dikey(c, W, H, logolu, logo_img,
                                         sno_r, mus, firma, renk, model, boy_f, en_f,
                                         palet_r, tar, global_idx, adet, 7.5,
                                         ozellik=ozellik, liste_kapak=total,
                                         etk_tarih=kesim_tar,
                                         teslim_turu=teslim_turu,
                                         siparisturu=siparisturu,
                                         trh_eu=teslim_turu,
                                         idx_satir=idx,
                                         satir_adet=adet)
                    if cur_lbl < total: c.showPage()

            c.save()

            try:
                import shutil
                shutil.copy2(pdf, pdf2)
            except Exception as _e:
                logger.warning("Desktop kopya: %s", _e)

            msg = f"C:\\Etiketler\\{gun_klas}\\{fname}"
            self._durum(f"✅ {msg}", ACCENT)
            if preview:
                os.startfile(pdf)
            else:
                try:
                    os.startfile(pdf, "print")
                except Exception:
                    os.startfile(pdf)

            if not preview:
                palet_yazdir = self.txt_palet.get().strip()
                tarih_text = datetime.now().strftime("%d.%m.%Y %H:%M")
                with self._sql_cursor(commit=True) as cur2:
                    if palet_yazdir and palet_yazdir.isdigit():
                        cur2.execute(
                            "UPDATE SIPARISLER SET ETIKETTARIH_Tarih=GETDATE(), ETIKETTARIH=?, PALET=? WHERE SIPARISNO=?",
                            (tarih_text, palet_yazdir, sip_no))
                    else:
                        cur2.execute(
                            "UPDATE SIPARISLER SET ETIKETTARIH_Tarih=GETDATE(), ETIKETTARIH=? WHERE SIPARISNO=?",
                            (tarih_text, sip_no))
                if self._renk:
                    self._listele(sip_no)
                else:
                    self._siparis_yukle(sip_no)
            return True

        except Exception as e:
            logger.exception("PDF Hatası")
            messagebox.showerror("PDF Hatası", str(e))
            return False

    def _yazdir_palet_cift_etiket(self):
        if not HAS_PDF:
            messagebox.showerror("Hata", "ReportLab yüklü değil."); return
        palet = self.ent_mem_palet.get().strip()
        if not palet or not palet.isdigit():
            messagebox.showerror("Hata", "Önce palet numarasını giriniz!"); return

        cur = self._ensure_conn().cursor()
        _set_cur_timeout(cur)
        try:
            cur.execute("""
                SELECT SIPARISNO, MUSTERI, ISNULL(MODEL,''), RENK, ISNULL(RENK2,'')
                FROM SIPARISLER
                WHERE LTRIM(RTRIM(PALET)) = ? AND (IPTAL IS NULL OR IPTAL='')
                  AND TRY_CAST(SIPARISNO AS INT) > ?
                ORDER BY SIPARISNO
            """, (palet, SIP_MIN))
            rows = cur.fetchall()
        finally:
            cur.close()

        if not rows:
            messagebox.showinfo("Bilgi", f"Palet {palet} için sipariş bulunamadı."); return

        from reportlab.pdfgen import canvas as rl_c
        from reportlab.lib.units import mm as _mm
        W = H = 100 * _mm

        gun_klas = datetime.now().strftime("%d.%m.%y")
        klas = os.path.join(r"C:\Etiketler", gun_klas)
        os.makedirs(klas, exist_ok=True)

        fname = f"PALET_{palet}_{datetime.now().strftime('%H%M%S')}.pdf"
        pdf = os.path.join(klas, fname)

        c = rl_c.Canvas(pdf, pagesize=(W, H))
        total_pages = len(rows) * 2
        page_no = 0
        for sipno, musteri, model, renk, firma in rows:
            for _ in range(2):
                self._draw_palet_etiketi(c, W, H, palet, str(sipno), musteri, model, renk)
                page_no += 1
                if page_no < total_pages:
                    c.showPage()
        c.save()
        try:
            os.startfile(pdf)
        except Exception:
            pass
        self._durum(f"✅ Palet {palet} — {len(rows)} sipariş × 2 = {len(rows)*2} etiket → {fname}", ORANGE)

    def _draw_palet_etiketi(self, c, W, H, palet_no, sip_no, musteri, model, renk):
        from reportlab.lib.units import mm as _mm
        MARG = 4 * _mm

        c.setFillColorRGB(0.96, 0.96, 0.96)
        c.rect(0, 0, W, H, fill=1, stroke=0)

        hdr_h = 22 * _mm
        c.setFillColorRGB(0.10, 0.15, 0.25)
        c.rect(0, H - hdr_h, W, hdr_h, fill=1, stroke=0)

        c.setFillColorRGB(0.85, 0.85, 0.85)
        c.setFont(FONTB, 8)
        c.drawCentredString(W / 2, H - 7 * _mm, "PALET NO")

        c.setFillColorRGB(1.0, 0.85, 0.1)
        c.setFont(FONTB, 30)
        c.drawCentredString(W / 2, H - 18 * _mm, palet_no)

        c.setStrokeColorRGB(0.3, 0.4, 0.5)
        c.setLineWidth(0.8)
        c.line(MARG, H - 25 * _mm, W - MARG, H - 25 * _mm)

        c.setFillColorRGB(0.3, 0.35, 0.5)
        c.setFont(FONTB, 7)
        c.drawCentredString(W / 2, H - 31 * _mm, "SİPARİŞ NO")

        c.setFillColorRGB(0.08, 0.12, 0.25)
        c.setFont(FONTB, 26)
        c.drawCentredString(W / 2, H - 40 * _mm, sip_no)

        c.line(MARG, H - 44 * _mm, W - MARG, H - 44 * _mm)

        c.setFillColorRGB(0.15, 0.15, 0.15)
        c.setFont(FONTB, 9)
        mus_text = str(musteri or "")[:30]
        c.drawCentredString(W / 2, H - 51 * _mm, mus_text)

        c.setFont(FONT, 8)
        c.setFillColorRGB(0.25, 0.25, 0.25)
        model_text = str(model or "")[:18]
        renk_text  = str(renk or "")[:18]
        c.drawCentredString(W / 2, H - 57 * _mm, f"{model_text}  |  {renk_text}")

        tar = datetime.now().strftime("%d.%m.%Y  %H:%M")
        c.setFont(FONT, 7)
        c.setFillColorRGB(0.5, 0.5, 0.5)
        c.drawCentredString(W / 2, MARG + 2 * _mm, tar)

        c.setStrokeColorRGB(0.10, 0.15, 0.25)
        c.setLineWidth(2)
        c.rect(1, 1, W - 2, H - 2, fill=0)

    def _yazdir_secilenle(self):
        mod = self._print_mode.get()
        sip_no = self.txt_sipno.get().strip()
        palet  = self.txt_palet.get().strip() or ""
        ok = self._etiket_olustur(logolu=("logosuz" not in mod), yatay=("yatay" in mod), preview=False)
        if not ok:
            return
        # SON OKUTULAN guncelle
        try:
            tarih = datetime.now().strftime("%d.%m.%Y %H:%M")
            if hasattr(self, 'lbl_son_okutulan') and self.lbl_son_okutulan.winfo_exists():
                if palet:
                    self.lbl_son_okutulan.config(text=f"#{sip_no} | {tarih} | Palet: {palet}")
                else:
                    self.lbl_son_okutulan.config(text=f"#{sip_no} | {tarih}")
        except Exception:
            pass
        # Yazdırma sonrası sipariş no ve palet alanlarını temizle
        try:
            self.txt_sipno.delete(0, "end")
            self.txt_palet.delete(0, "end")
            self.txt_palet.insert(0, "PALET NUMARASI VERİNİZ")
            self._renk = None
            self._yukle_tum()
        except Exception:
            pass

    def _pdf_preview(self):
        mod = self._print_mode.get()
        self._etiket_olustur(logolu=("logosuz" not in mod), yatay=("yatay" in mod), preview=True)



    def _etiket_qr_caption(self, sipno="", tar=None):
        sip = str(sipno or "").strip()
        dt_text = ""
        try:
            dt_text = str(tar or "").strip() or datetime.now().strftime("%d.%m.%Y %H:%M")
        except Exception:
            dt_text = ""
        return f"{sip}  {dt_text}"


    def _etiket_code39_value(self, sipno="", idx="", tot="", etk_kod=""):
        """
        Etiket alt barkod değeri.
        Code39 çok uzun metinde etikete sığmadığı için ana değer olarak
        sipariş + liste sıra bilgisi kullanılır.
        Örnek: 148899-35-2
        """
        base = str(sipno or "").strip()
        idx_s = str(idx or "").strip()
        tot_s = str(tot or "").strip()
        if base and idx_s and tot_s:
            val = f"{base}-{idx_s}-{tot_s}"
        elif base:
            val = base
        else:
            val = str(etk_kod or "").strip().upper().replace(" ", "").replace(":", "")
        val = val.upper()
        # Code39 izinli karakter seti: 0-9 A-Z - . space $ / + %
        val = re.sub(r"[^0-9A-Z\-\.\ \$\/\+\%]", "", val)
        return val or "000000"

    def _draw_preview_code39(self, cv, x1, y1, x2, y2, value, human_text=""):
        """
        Tkinter önizleme için Code39 benzeri büyük barkod çizimi.
        Bu görsel amaçlıdır; gerçek PDF çıktıda ReportLab Code39 üretilir.
        """
        value = self._etiket_code39_value(value)
        x1, y1, x2, y2 = int(x1), int(y1), int(x2), int(y2)
        if x2 <= x1 or y2 <= y1:
            return

        try:
            cv.create_rectangle(x1, y1, x2, y2, fill="#ffffff", outline="")
        except Exception:
            return

        # Deterministik çizgi dizisi — Code39 hissi verir.
        pattern = ""
        for ch in f"*{value}*":
            n = ord(ch)
            bits = bin((n * 37) & 0x1FF)[2:].zfill(9)
            pattern += bits + "0"

        bw = max(1, int((x2 - x1) / max(1, len(pattern))))
        x = x1 + 2
        top = y1 + 2
        bottom = max(top + 4, y2 - 12)
        for bit in pattern:
            if x >= x2 - 2:
                break
            if bit == "1":
                cv.create_rectangle(x, top, min(x + bw, x2 - 2), bottom, fill="#111111", outline="")
            x += bw

        try:
            cv.create_text(
                (x1 + x2) // 2,
                y2 - 5,
                text=str(human_text or value),
                fill="#111111",
                font=("Arial", 6, "bold"),
                anchor="center",
            )
        except Exception:
            pass

    def _draw_pdf_code39(self, c, x, y, width, height, value, human_text=""):
        """
        PDF çıktıya gerçek Code39 barkod basar.
        Sığmazsa barkod genişliği otomatik küçülür.
        """
        value = self._etiket_code39_value(value)
        human_text = str(human_text or value)
        try:
            from reportlab.graphics.barcode import code39

            # İlk deneme okunabilir barWidth ile başlar, etikete sığana kadar küçülür.
            bar_width = 0.22 * mm
            min_bar_width = 0.085 * mm
            bc = None
            while bar_width >= min_bar_width:
                candidate = code39.Standard39(
                    value,
                    barWidth=bar_width,
                    barHeight=max(2.5 * mm, height - 2.6 * mm),
                    checksum=False,
                    stop=1,
                    quiet=0,
                    humanReadable=False,
                )
                if candidate.width <= width:
                    bc = candidate
                    break
                bar_width -= 0.015 * mm

            if bc is None:
                bc = code39.Standard39(
                    value,
                    barWidth=min_bar_width,
                    barHeight=max(2.5 * mm, height - 2.6 * mm),
                    checksum=False,
                    stop=1,
                    quiet=0,
                    humanReadable=False,
                )

            bx = x + max(0, (width - bc.width) / 2.0)
            by = y + 1.4 * mm
            bc.drawOn(c, bx, by)

            self._draw_fit_pdf_text(
                c,
                x + width / 2.0,
                y + 0.25 * mm,
                human_text,
                FONTB,
                4.0,
                width,
                min_size=2.8,
                right=False,
            )
        except Exception:
            # Barkod üretilemezse en azından büyük okunabilir yazı bas.
            self._draw_fit_pdf_text(c, x + width, y + 1.0 * mm, human_text, FONTB, 5.2, width, min_size=3.2, right=True)


    def _preview_guncelle(self, event=None):
        """
        Dengeli ekran önizleme:
        - Canvas'ın tamamı 80x50 etiket alanıdır.
        - Formu bozmayacak 360x225 boyunda çizilir.
        - Sağdaki boş alan gerçek üretim bilgi kolonu olarak kullanılır.
        """
        cv = self._prev_canvas
        try:
            cv.configure(width=360, height=225)
            cv.delete("all")
        except Exception:
            return

        W, H = 360, 225
        mod = self._print_mode.get()
        yatay = "yatay" in mod
        logolu = "logosuz" not in mod

        sno = self.txt_sipno.get().strip() or "148321"
        typed_palet = self._get_effective_palet("")
        palet = typed_palet or ""
        renk = "3D WHITE 3R 5233-A"
        mus = "ANGEL DİCHEV"
        firma = "RSMZ CASHMERE"
        boy = "77,9"
        en_d = "59,7"
        model = "MD-1100"
        sip_tur = "NORMALNO"
        sip_sekli = "KARGO"

        try:
            sel = self.tree.selection()
            if sel:
                _v = self.tree.item(sel[0]).get("values", ())
                if len(_v) > 0 and _v[0]: sno = str(_v[0])
                if len(_v) > 1 and _v[1]: mus = str(_v[1])
                if len(_v) > 2 and _v[2]: model = str(_v[2])
                if len(_v) > 3 and _v[3]: renk = str(_v[3])
                if not typed_palet and len(_v) > 7 and _v[7] and _v[7] != "-":
                    palet = str(_v[7])
        except Exception:
            pass

        try:
            if self._conn and sno and sno != "148321":
                _cur = self._ensure_conn().cursor()
                _set_cur_timeout(_cur)
                _cur.execute(
                    "SELECT TOP 1 d.BOY, d.EN, ISNULL(s.RENK2,''), ISNULL(s.SIPARISTURU,''), "
                    "ISNULL(s.TESLIMAT,''), ISNULL(s.KARGO,'') "
                    "FROM SIPARISLER s "
                    "JOIN SIPAYRINTI d ON s.SIPARISNO=d.SIPARISNO "
                    "WHERE s.SIPARISNO=? AND d.BOY IS NOT NULL",
                    (sno,)
                )
                _row = _cur.fetchone()
                _cur.close()
                if _row:
                    if _row[0] is not None: boy = self._format_olcu(_row[0])
                    if _row[1] is not None: en_d = self._format_olcu(_row[1])
                    if _row[2]: firma = str(_row[2])
                    sip_tur_raw = str(_row[3] or "").strip()
                    sip_tur = sip_tur_raw if sip_tur_raw and sip_tur_raw.upper() not in ("NORMAL",) else "NORMALNO"
                    teslim_raw = str(_row[4] or "").strip()
                    kargo_raw = str(_row[5] or "").strip()
                    sip_sekli = "KARGO" if teslim_raw or kargo_raw else "FAB.TESLİM"
        except Exception:
            pass

        palet_display = palet if palet and palet != "-" else "GELECEK"
        etk_kod = self._build_etiket_kod(datetime.now().strftime("%d.%m.%Y %H:%M"))

        def _short(s, n):
            s = str(s or "")
            return s if len(s) <= n else s[:max(1, n - 1)].rstrip() + "…"

        def _txt(x, y, s, size=10, bold=False, anchor="w", fill="#111111", width_chars=None):
            if width_chars:
                s = _short(s, width_chars)
            cv.create_text(
                x, y,
                text=str(s or ""),
                anchor=anchor,
                fill=fill,
                font=("Arial", int(size), "bold" if bold else "normal"),
            )

        cv.create_rectangle(0, 0, W - 1, H - 1, fill="#ffffff", outline="#6b7280", width=1)

        if yatay:
            top_h = 40
            left_x = 10
            right_x = W - 10
            right_w = 62
            logo_w = 110

            if logolu:
                cv.create_rectangle(left_x, 6, left_x + logo_w, top_h - 6, fill="#fff3f3", outline="#efcaca")
                _txt(left_x + logo_w / 2, top_h / 2, "BASKILI LOGO", 7.7, True, anchor="center", fill="#b85b5b")
            else:
                logo_img = self._get_preview_logo_image(logo_w, max(26, top_h - 10), rotate=False)
                if logo_img:
                    cv.create_image(left_x, 5, image=logo_img, anchor="nw")
                else:
                    cv.create_rectangle(left_x, 6, left_x + logo_w, top_h - 6, fill="#d71920", outline="")
                    _txt(left_x + logo_w / 2, top_h / 2, "modeks", 19.8, True, anchor="center", fill="white")

            _txt(W - 10, 20, model, 15.4, True, anchor="e", width_chars=14)
            cv.create_line(0, top_h, W, top_h, fill="#e5e7eb")

            y = top_h + 17
            _txt(left_x, y, sno, 13.2, True, width_chars=10)
            y += 22
            _txt(left_x, y, mus, 13.2, True, width_chars=27)
            y += 18
            if firma and firma.upper() != str(mus).upper():
                _txt(left_x, y, firma, 11, False, fill="#333333", width_chars=31)
                y += 16
            _txt(left_x, y, renk, 11, False, fill="#333333", width_chars=34)

            y += 28
            _txt(left_x, y, f"ВИСОЧИНА: {boy} cm", 19.8, True, width_chars=30)
            y += 31
            _txt(left_x, y, f"ШИРОЧИНА: {en_d} cm", 19.8, True, width_chars=30)

            _txt(left_x, H - 33, f"{sip_tur[:13]}   {sip_sekli[:13]}", 11, True, width_chars=34)
            _txt(left_x, H - 13, "2 ГОДИНИ ГАРАНЦИЈА", 11, True, fill="#222222", width_chars=32)

            ry = top_h + 14
            _txt(right_x, ry, "Liste:", 8.8, False, anchor="e", fill="#777777")
            _txt(right_x, ry + 21, "1/1", 18.7, True, anchor="e")
            _txt(right_x, ry + 54, "Satır:", 8.8, False, anchor="e", fill="#777777")
            _txt(right_x, ry + 75, "1/1", 18.7, True, anchor="e")
            _txt(right_x, ry + 108, "PALET", 8.8, False, anchor="e", fill="#777777")
            _txt(right_x, ry + 127, palet_display, 12.1, True, anchor="e",
                 fill="#1f5faa" if palet_display != "GELECEK" else "#666666", width_chars=10)
            tarih_kod = self._build_etiket_kod(datetime.now().strftime("%d.%m.%Y %H:%M"))
            _txt(right_x, H - 13, tarih_kod, 8.8, True, anchor="e", fill="#111111", width_chars=22)

        else:
            logo_w = 44
            right_w = 62
            left_x = logo_w + 10
            right_x = W - 10
            main_right = W - right_w - 10

            if logolu:
                cv.create_rectangle(0, 0, logo_w, H, fill="#fff3f3", outline="#efcaca")
                _txt(logo_w / 2, H / 2, "LOGO", 9.9, True, anchor="center", fill="#b85b5b")
            else:
                logo_img = self._get_preview_logo_image(logo_w, H, rotate=True)
                if logo_img:
                    cv.create_image(0, 0, image=logo_img, anchor="nw")
                else:
                    cv.create_rectangle(0, 0, logo_w, H, fill="#d71920", outline="")
                    _txt(logo_w / 2, H / 2, "modeks", 11, True, anchor="center", fill="white")

            y = 19
            _txt(left_x, y, sno, 13.2, True, width_chars=10)
            _txt(main_right, y, model, 14.3, True, anchor="e", width_chars=12)
            y += 24
            _txt(left_x, y, mus, 13.2, True, width_chars=23)
            y += 20
            _txt(left_x, y, renk, 11, False, fill="#333333", width_chars=29)
            y += 20
            _txt(left_x, y, "KAPAK", 9.9, False, fill="#333333", width_chars=16)

            y += 33
            _txt(left_x, y, f"ВИСОЧИНА: {boy} cm", 18.7, True, width_chars=28)
            y += 31
            _txt(left_x, y, f"ШИРОЧИНА: {en_d} cm", 18.7, True, width_chars=28)

            _txt(left_x, H - 33, f"{sip_tur[:13]}   {sip_sekli[:13]}", 11, True, width_chars=32)
            _txt(left_x, H - 13, "2 ГОДИНИ ГАРАНЦИЈА", 9.9, True, fill="#222222", width_chars=30)

            ry = 19
            _txt(right_x, ry, "Liste:", 8.8, False, anchor="e", fill="#777777")
            _txt(right_x, ry + 21, "1/1", 17.6, True, anchor="e")
            _txt(right_x, ry + 56, "Satır:", 8.8, False, anchor="e", fill="#777777")
            _txt(right_x, ry + 77, "1/1", 17.6, True, anchor="e")
            _txt(right_x, ry + 114, "PALET", 8.8, False, anchor="e", fill="#777777")
            _txt(right_x, ry + 134, palet_display, 12.1, True, anchor="e",
                 fill="#1f5faa" if palet_display != "GELECEK" else "#666666", width_chars=10)
            tarih_kod = self._build_etiket_kod(datetime.now().strftime("%d.%m.%Y %H:%M"))
            _txt(right_x, H - 13, tarih_kod, 8.8, True, anchor="e", fill="#111111", width_chars=22)

    def _draw_dikey(self, c, W, H, logolu, logo_img, sno, mus, firma, renk, model,
                     boy, en, palet, tar, idx, tot, FS,
                     ozellik="", liste_kapak=0, etk_tarih="", teslim_turu="",
                     siparisturu="", trh_eu="", idx_satir=1, satir_adet=1):
        """
        PDF: 80x50 mm dikey logolu/logosuz tam alan yerleşim.
        """
        from reportlab.lib.units import mm as _mm
        from reportlab.lib.colors import HexColor as HC

        boy_txt = self._format_olcu(boy)
        en_txt = self._format_olcu(en)

        logo_w = 10.0 * _mm
        right_w = 10.3 * _mm
        left_x = logo_w + 1.7 * _mm
        right_x = W - 1.0 * _mm
        main_right = W - right_w - 1.2 * _mm
        main_w = max(42 * _mm, main_right - left_x)

        if (not logolu) and logo_img:
            c.saveState()
            p = c.beginPath()
            p.rect(0, 0, logo_w, H)
            c.clipPath(p, stroke=0, fill=0)
            c.rotate(90)
            c.drawImage(logo_img, 0, -logo_w, width=H, height=logo_w,
                        preserveAspectRatio=False, mask="auto")
            c.restoreState()
        elif not logolu:
            c.setFillColor(HC("#d71920"))
            c.rect(0, 0, logo_w, H, fill=1, stroke=0)
            c.setFillColor(HC("#ffffff"))
            c.setFont(FONTB, 8.5)
            for i, ch in enumerate("modeks"):
                yy = H - 4.0 * _mm - i * 5.4 * _mm
                if yy > 2.0 * _mm:
                    c.drawCentredString(logo_w / 2, yy, ch)
            c.setFillGray(0)

        c.setFillGray(0)

        y = H - 3.0 * _mm
        self._draw_fit_pdf_text(c, left_x, y, str(sno or ""), FONTB, 10.3, 18 * _mm, min_size=7.1)
        self._draw_fit_pdf_text(c, main_right, y, str(model or ""), FONTB, 9.7, 20 * _mm, min_size=6.1, right=True)

        y -= 5.2 * _mm
        self._draw_fit_pdf_text(c, left_x, y, str(mus or ""), FONTB, 9.7, main_w, min_size=6.1)

        y -= 4.6 * _mm
        self._draw_fit_pdf_text(c, left_x, y, str(renk or ""), FONT, 7.9, main_w, min_size=5.1)

        oz_clean = str(ozellik or "").strip()
        if not oz_clean or oz_clean == "-":
            oz_clean = "KAPAK"
        y -= 4.2 * _mm
        self._draw_fit_pdf_text(c, left_x, y, oz_clean, FONT, 7.2, main_w, min_size=4.7)

        y -= 6.2 * _mm
        self._draw_fit_pdf_text(c, left_x, y, f"ВИСОЧИНА: {boy_txt} cm", FONTB, 13.8, main_w, min_size=8.6)
        y -= 6.9 * _mm
        self._draw_fit_pdf_text(c, left_x, y, f"ШИРОЧИНА: {en_txt} cm", FONTB, 13.8, main_w, min_size=8.6)

        teslim = str(teslim_turu or "").strip()
        sip_tur = str(siparisturu or "").strip()
        if not sip_tur or sip_tur.upper() in ("NORMALNO", "NORMAL"):
            sip_tur = "NORMALNO"

        alt_satir = sip_tur[:18]
        if teslim and teslim not in ("-",):
            alt_satir = f"{sip_tur[:11]}   {teslim[:11]}"

        self._draw_fit_pdf_text(c, left_x, 7.0 * _mm, alt_satir, FONTB, 8.6, main_w, min_size=5.7)
        self._draw_fit_pdf_text(c, left_x, 2.3 * _mm, "2 ГОДИНИ ГАРАНЦИЈА", FONTB, 7.8, main_w, min_size=5.0)

        right_col_w = right_w - 1.2 * _mm
        toplam = str(liste_kapak) if liste_kapak else str(tot)
        palet_s = str(palet).strip() if palet and str(palet).strip() not in ("", "-") else ""
        etk_kod = self._build_etiket_kod(tar)

        def _right_label(label, value, y0, size=10.7, min_size=4.4, color=None):
            c.setFont(FONT, 5.8)
            c.setFillGray(0.45)
            c.drawRightString(right_x, y0, label)
            if color is not None:
                c.setFillColor(color)
            else:
                c.setFillGray(0)
            self._draw_fit_pdf_text(c, right_x, y0 - 3.1 * _mm, value, FONTB, size,
                                    right_col_w, min_size=min_size, right=True)
            c.setFillGray(0)

        _right_label("Liste:", f"{toplam}/{idx}", H - 8.0 * _mm, 10.6)
        _right_label("Satır:", f"{idx_satir}/{satir_adet}", H - 20.4 * _mm, 10.6)
        _right_label("PALET", palet_s if palet_s else "GELECEK", H - 32.8 * _mm, 6.6, 3.8,
                     HC("#2f5d95") if palet_s else HC("#6b7280"))
        tarih_kod = self._build_etiket_kod(tar)
        self._draw_fit_pdf_text(c, right_x, 1.8 * _mm, tarih_kod, FONTB, 5.4, right_col_w + 14.0 * _mm, min_size=3.2, right=True)

    def _draw_yatay(self, c, W, H, logolu, logo_img, sno, mus, firma, renk, model,
                     boy, en, palet, tar, idx, tot, FS,
                     ozellik="", liste_kapak=0, teslim_turu="", trh_eu="",
                     siparisturu=""):
        """
        PDF: 80x50 mm yatay logolu/logosuz tam alan yerleşim.
        """
        from reportlab.lib.units import mm as _mm
        from reportlab.lib.colors import HexColor as HC

        boy_txt = self._format_olcu(boy)
        en_txt = self._format_olcu(en)

        left_x = 2.0 * _mm
        logo_h = 9.5 * _mm
        logo_w = 31.0 * _mm
        right_w = 10.3 * _mm
        right_x = W - 1.0 * _mm
        main_right = W - right_w - 1.2 * _mm
        main_w = max(54 * _mm, main_right - left_x)

        if (not logolu) and logo_img:
            c.saveState()
            p = c.beginPath()
            p.rect(0, H - logo_h - 0.5 * _mm, logo_w + 1.0 * _mm, logo_h + 0.5 * _mm)
            c.clipPath(p, stroke=0, fill=0)
            c.drawImage(logo_img, 1.0 * _mm, H - logo_h, width=logo_w,
                        height=logo_h - 0.8 * _mm, preserveAspectRatio=True, mask="auto")
            c.restoreState()
        elif not logolu:
            c.setFillColor(HC("#d71920"))
            c.rect(0, H - logo_h - 0.5 * _mm, logo_w + 1.0 * _mm, logo_h + 0.5 * _mm, fill=1, stroke=0)
            c.setFillColor(HC("#ffffff"))
            c.setFont(FONTB, 11.9)
            c.drawString(2.0 * _mm, H - 6.7 * _mm, "modeks")
            c.setFillGray(0)

        self._draw_fit_pdf_text(c, W - 1.6 * _mm, H - 6.1 * _mm, str(model or ""),
                                FONTB, 9.9, 21 * _mm, min_size=5.9, right=True)
        c.setFillGray(0)

        y = H - logo_h - 4.0 * _mm
        self._draw_fit_pdf_text(c, left_x, y, str(sno or ""), FONTB, 10.5, 20 * _mm, min_size=7.0)

        y -= 5.2 * _mm
        self._draw_fit_pdf_text(c, left_x, y, str(mus or ""), FONTB, 9.7, main_w, min_size=5.9)

        firma_s = str(firma or "").strip()
        mus_s = str(mus or "").strip()
        if firma_s and firma_s.upper() != mus_s.upper():
            y -= 3.9 * _mm
            self._draw_fit_pdf_text(c, left_x, y, firma_s, FONT, 7.4, main_w, min_size=4.8)

        y -= 3.9 * _mm
        self._draw_fit_pdf_text(c, left_x, y, str(renk or ""), FONT, 7.5, main_w, min_size=4.9)

        oz_clean = str(ozellik or "").strip()
        if oz_clean and oz_clean != "-":
            y -= 3.2 * _mm
            self._draw_fit_pdf_text(c, left_x, y, oz_clean, FONT, 6.4, main_w, min_size=4.4)

        y -= 5.2 * _mm
        if y < 19.8 * _mm:
            y = 19.8 * _mm
        self._draw_fit_pdf_text(c, left_x, y, f"ВИСОЧИНА: {boy_txt} cm", FONTB, 13.3, main_w, min_size=8.4)
        y -= 6.6 * _mm
        self._draw_fit_pdf_text(c, left_x, y, f"ШИРОЧИНА: {en_txt} cm", FONTB, 13.3, main_w, min_size=8.4)

        sip_tur = str(siparisturu or "").strip()
        if not sip_tur or sip_tur.upper() in ("NORMALNO", "NORMAL"):
            sip_tur = "NORMALNO"
        teslim = str(teslim_turu or "").strip()

        alt_satir = sip_tur[:18]
        if teslim and teslim not in ("-",):
            alt_satir = f"{sip_tur[:11]}   {teslim[:11]}"

        self._draw_fit_pdf_text(c, left_x, 6.8 * _mm, alt_satir, FONTB, 8.6, main_w, min_size=5.5)
        self._draw_fit_pdf_text(c, left_x, 2.2 * _mm, "2 ГОДИНИ ГАРАНЦИЈА", FONTB, 7.7, main_w, min_size=4.9)

        right_col_w = right_w - 1.2 * _mm
        toplam = str(liste_kapak) if liste_kapak else str(tot)
        palet_s = str(palet).strip() if palet and str(palet).strip() not in ("", "-") else ""
        etk_kod = self._build_etiket_kod(tar)

        def _right_label(label, value, y0, size=10.7, min_size=4.4, color=None):
            c.setFont(FONT, 5.8)
            c.setFillGray(0.45)
            c.drawRightString(right_x, y0, label)
            if color is not None:
                c.setFillColor(color)
            else:
                c.setFillGray(0)
            self._draw_fit_pdf_text(c, right_x, y0 - 3.1 * _mm, value, FONTB, size,
                                    right_col_w, min_size=min_size, right=True)
            c.setFillGray(0)

        _right_label("Liste:", f"{toplam}/{idx}", H - 10.0 * _mm, 10.6)
        _right_label("Satır:", f"1/{tot}", H - 22.6 * _mm, 10.6)
        _right_label("PALET", palet_s if palet_s else "GELECEK", H - 34.2 * _mm, 6.6, 3.8,
                     HC("#2f5d95") if palet_s else HC("#6b7280"))
        tarih_kod = self._build_etiket_kod(tar)
        self._draw_fit_pdf_text(c, right_x, 1.8 * _mm, tarih_kod, FONTB, 5.4, right_col_w + 14.0 * _mm, min_size=3.2, right=True)
