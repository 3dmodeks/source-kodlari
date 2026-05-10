from __future__ import annotations
"""
ui/siparis_form.py
Modeks Sipariş Yönetim Sistemi - Yeni Sipariş Formu
"""

import tkinter as tk
from tkinter import ttk, messagebox, filedialog, simpledialog
import logging
import queue
import time
import threading
from datetime import datetime, timedelta
from typing import Dict, List, Any, Optional
import os
import re
import unicodedata
from collections import defaultdict

from ui.i18n import tr
from core.cnc_csv import build_cnc_csv_lines

try:
    from PIL import Image, ImageTk
except ImportError:
    Image = None
    ImageTk = None

try:
    from core.db_manager import DatabaseManager
    from core.model_loader import ModelLoader
    from core.price_calculator import PriceCalculator
    from core.validators import SiparisValidator
    from core.order_status_manager import OrderStatusManager
    from core.user_tracker import UserTracker
except ImportError:
    logging.basicConfig(level=logging.INFO)
    DatabaseManager = None
    ModelLoader = None
    PriceCalculator = None
    SiparisValidator = None
    OrderStatusManager = None
    UserTracker = None

try:
    from utils import (
        format_currency, format_date, parse_tr_number,
        format_number, format_m2, format_adet,
    )
except ImportError:
    logging.basicConfig(level=logging.INFO)

    def format_number(v, decimals=2):
        try: val = float(v)
        except (ValueError, TypeError): val = 0.0
        return f"{val:,.{decimals}f}".replace(",","X").replace(".",",").replace("X",".")
    def format_m2(v): return f"{format_number(v)} m²"
    def format_adet(v):
        try: val = int(round(float(v)))
        except (ValueError, TypeError): val = 0
        return f"{val:,}".replace(",",".")

    def format_currency(val, no_symbol: bool = False):
        if val is None:
            val = 0.0
        s = f"{float(val):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
        return s

    def format_date(val):
        if not val:
            return ""
        if isinstance(val, datetime):
            return val.strftime("%d.%m.%Y %H:%M")
        s = str(val).strip()
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d",
                    "%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M", "%d.%m.%Y"):
            try:
                return datetime.strptime(s[:len(fmt)], fmt).strftime("%d.%m.%Y %H:%M")
            except Exception:
                pass
        return s

    def parse_tr_number(s):
        try:
            return float(str(s).replace(".", "").replace(",", "."))
        except Exception:
            return 0.0

try:
    from constants import (
        BAYI_MUSTERI_NAME, BAYI_ISKONTO_PCT,
        DEFAULT_KDV_ORAN, ACIL_SIPARIS_GUN, NORMAL_SIPARIS_GUN,
    )
except ImportError:
    BAYI_ISKONTO_PCT = 10.0
    DEFAULT_KDV_ORAN = 0.20
    ACIL_SIPARIS_GUN = 5
    NORMAL_SIPARIS_GUN = 20
    BAYI_MUSTERI_NAME = "Angel Dichev"
    def format_m2(v): return f"{format_number(v)} m²"
    def format_adet(v):
        try: val = int(round(float(v)))
        except (ValueError, TypeError): val = 0
        return f"{val:,}".replace(",",".")

    def format_currency(val, no_symbol: bool = False):
        if val is None:
            val = 0.0
        s = f"{float(val):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
        return s

    def format_date(val):
        if not val:
            return ""
        if isinstance(val, datetime):
            return val.strftime("%d.%m.%Y %H:%M")
        s = str(val).strip()
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d",
                    "%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M", "%d.%m.%Y"):
            try:
                return datetime.strptime(s[:len(fmt)], fmt).strftime("%d.%m.%Y %H:%M")
            except Exception:
                pass
        return s[:16]

    def parse_tr_number(val):
        if not val:
            return 0.0
        if isinstance(val, (int, float)):
            return float(val)
        val = str(val).strip()
        val = val.replace(".", "")
        val = val.replace(",", ".")
        try:
            return float(val)
        except ValueError:
            return 0.0

MIN_BOY_MM = 6.0
MAX_BOY_MM = 250.0
MIN_EN_MM = 6.0
MAX_EN_MM = 120.0

logger = logging.getLogger(__name__)


def _register_code39_pdf_font() -> str:
    """
    IDAHC39M Code 39 barkod fontunu ReportLab PDF motoru için kaydeder.
    Başarılıysa font adını döndürür; yoksa None döndürür.
    """
    try:
        from reportlab.pdfbase.ttfonts import TTFont
        from reportlab.pdfbase import pdfmetrics
        font_name = "Code39Barcode"
        # Olası font dosyası konumları
        _font_paths = [
            r"C:\Users\Administrator\AppData\Local\Microsoft\Windows\Fonts\idautomationhc39m.ttf",
            r"C:\Windows\Fonts\idautomationhc39m.ttf",
            r"C:\Windows\Fonts\IDAHC39M.ttf",
            os.path.join(os.path.dirname(__file__), "..", "fonts", "idautomationhc39m.ttf"),
        ]
        for fp in _font_paths:
            if os.path.exists(fp):
                pdfmetrics.registerFont(TTFont(font_name, fp))
                return font_name
    except Exception:
        pass
    return None


def open_siparis_form(parent, db_manager: "DatabaseManager"):
    try:
        form = SiparisForm(parent, db_manager)
        form.lift()
        form.focus()
        return form
    except Exception as e:
        logger.exception("Sipariş formu açılırken hata: %s", e)
        messagebox.showerror("Hata", f"Sipariş formu açılamadı:\n{e}", parent=parent)
        return None


def _normalize_key(s: str) -> str:
    if not s:
        return ""
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return s.replace(" ", "").casefold()


def _is_acil(siparis_turu: str) -> bool:
    if not siparis_turu:
        return False
    try:
        from _shared_utils import is_acil_text
        return is_acil_text(siparis_turu)
    except ImportError:
        pass
    t = siparis_turu.lower()
    t_ascii = t.replace("\u0131", "i").replace("\u0069", "i")
    return "acil" in t_ascii or "speshno" in t_ascii or "spesno" in t_ascii


class SiparisForm(tk.Toplevel):
    _FAST_CACHE = {
        "ayar": None,
        "ayar_ts": 0.0,
        "musteriler": None,
        "musteriler_ts": 0.0,
        "combo": None,
        "combo_ts": 0.0,
        "modeller": None,
        "modeller_ts": 0.0,
        "renkler": None,
        "renkler_ts": 0.0,
    }
    _CACHE_TTL_SEC = 300.0
    _SQL_COL_CACHE = {}
    _SQL_COL_CACHE_TS = {}
    _SQL_COL_CACHE_TTL_SEC = 600.0

    def __init__(self, parent, db_manager, ozet_form=None, kullanici="", ad_soyad="", rol="ofis"):
        super().__init__(parent)
        try:
            self.withdraw()
            self._mds_flash_hidden = True
        except Exception:
            self._mds_flash_hidden = False
        self.parent = parent
        self.db = db_manager
        self.ozet_form = ozet_form
        self.kullanici = (kullanici or "").strip()
        self.ad_soyad = (ad_soyad or "").strip()
        self.rol = (rol or "ofis").strip()

        self.is_loading = False
        self.is_saving = False
        self.is_saved = True
        self.degisiklik_var = False
        self.filling_customer = False
        self.fiyat_elle_degisti = False
        self.form_locked = False
        self._pdf_fonts_registered = False
        self.updating_discount = False

        self.current_musteri_id = None
        self.current_siparis_no = None
        self.last_saved_siparis_nos: List[str] = []
        self.detay_rows: List[Dict[str, Any]] = []
        self.musteri_data: Dict[str, Dict[str, Any]] = {}
        self._musteri_all_names: List[str] = []

        self.auto_discount_by_customer = False
        self.current_manual_discount_pct = 0.0
        self._ui_queue = queue.SimpleQueue()
        self._ui_drain_job = self.after(50, self._drain_ui_queue)
        self._form_loading_after_id = None
        self._form_loading_started = 0.0
        self._form_loading_steps_total = 0
        self._form_loading_steps_done = 0

        try:
            self.model_loader = ModelLoader(self.db)
        except Exception as e:
            logger.warning("ModelLoader başlatılamadı: %s", e)
            self.model_loader = None

        try:
            self.price_calculator = PriceCalculator(self.db)
        except Exception as e:
            logger.warning("PriceCalculator başlatılamadı: %s", e)
            self.price_calculator = None

        try:
            self.validator = SiparisValidator()
        except Exception as e:
            logger.warning("SiparisValidator başlatılamadı: %s", e)
            self.validator = None

        try:
            from core.stock_manager import StockManager
            self.stock_manager = StockManager(self.db)
            self.order_status_mgr = OrderStatusManager(
                self.db,
                stock_manager=self.stock_manager
            )
        except Exception as e:
            logger.warning("StockManager/OrderStatusManager başlatılamadı: %s", e)
            self.stock_manager  = None
            self.order_status_mgr = None

        try:
            self.user_tracker = UserTracker(self.db)
        except Exception:
            self.user_tracker = None

        self.ayar_cache = {}
        self._configure_window()
        self._build_layout()
        self._apply_fast_cached_data()
        # Özet ekranından mevcut sipariş açılırken otomatik yeni sipariş no üretimi
        # seçili siparişi ezmesin diye _skip_auto_new_sipno_once bayrağı desteklenir.
        self._skip_auto_new_sipno_once = False
        self._safe_after(self._post_open_bootstrap, 10)

        self.protocol("WM_DELETE_WINDOW", self._on_closing)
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


    @classmethod
    def _cache_valid(cls, key: str) -> bool:
        ts = float(cls._FAST_CACHE.get(f"{key}_ts", 0.0) or 0.0)
        return bool(cls._FAST_CACHE.get(key) is not None and (time.monotonic() - ts) < cls._CACHE_TTL_SEC)

    @classmethod
    def _cache_get(cls, key: str):
        return cls._FAST_CACHE.get(key) if cls._cache_valid(key) else None

    @classmethod
    def _cache_set(cls, key: str, value):
        cls._FAST_CACHE[key] = value
        cls._FAST_CACHE[f"{key}_ts"] = time.monotonic()

    def _apply_fast_cached_data(self):
        try:
            cached_ayar = self._cache_get("ayar")
            if cached_ayar:
                self.ayar_cache = dict(cached_ayar)

            cached_musteriler = self._cache_get("musteriler")
            if cached_musteriler:
                self._populate_musteri_combo(list(cached_musteriler))

            cached_combo = self._cache_get("combo")
            if cached_combo:
                self._apply_combo_metadata(cached_combo)

            cached_modeller = self._cache_get("modeller")
            if cached_modeller:
                self._safe_widget_config(self.cmb_model, values=list(cached_modeller))

            cached_renkler = self._cache_get("renkler")
            if cached_renkler:
                self._safe_widget_config(self.cmb_renk, values=list(cached_renkler))
        except Exception:
            logger.exception("Sipariş hızlı cache uygulama hatası")

    def _post_open_bootstrap(self):
        try:
            # Mevcut sipariş yüklenirken yeni numara üretme.
            # Aksi halde özet ekranından açılan 148909 gibi sipariş, birkaç ms sonra
            # otomatik üretilen yeni/başka numara ile karışabiliyordu.
            if getattr(self, "_skip_auto_new_sipno_once", False):
                self._skip_auto_new_sipno_once = False
            else:
                self._safe_after(self._generate_siparis_no_ui, 1)
            self._load_initial_data_async()
            threading.Thread(target=self._load_ayar_cache_safe, daemon=True).start()
        except Exception:
            logger.exception("Sipariş post-open bootstrap hatası")

    def _load_ayar_cache_safe(self):
        try:
            self._load_ayar_cache()
        except Exception:
            logger.exception("AYAR cache arka plan yükleme hatası")

    def _tr(self, key: str, default: Optional[str] = None, **kwargs):
        return tr(key, default=default, **kwargs)

    def _safe_after(self, callback, delay=0):
        if not callable(callback):
            return None
        try:
            if not self.winfo_exists():
                return None
        except Exception:
            return None

        if threading.current_thread() is threading.main_thread():
            try:
                return self.after(delay, callback)
            except Exception:
                return None

        if delay and delay > 0:
            self._ui_queue.put(lambda cb=callback, d=delay: self._safe_after(cb, d))
        else:
            self._ui_queue.put(callback)
        return None

    @staticmethod
    def _widget_exists(widget) -> bool:
        if widget is None:
            return False
        try:
            return bool(widget.winfo_exists())
        except Exception:
            return False

    def _safe_widget_config(self, widget, **kwargs):
        if not self._widget_exists(widget):
            return
        try:
            widget.config(**kwargs)
        except tk.TclError as e:
            if "invalid command name" in str(e).lower():
                return
            raise

    def _drain_ui_queue(self):
        self._ui_drain_job = None
        try:
            if not self.winfo_exists():
                return
        except Exception:
            return

        while True:
            try:
                callback = self._ui_queue.get_nowait()
            except queue.Empty:
                break
            try:
                callback()
            except tk.TclError as e:
                msg = str(e).lower()
                if "invalid command name" in msg or "application has been destroyed" in msg:
                    logger.debug("Sipariş formu UI callback atlandı: %s", e)
                else:
                    logger.exception("Sipariş formu UI callback hatası")
            except Exception:
                logger.exception("Sipariş formu UI callback hatası")

        try:
            self._ui_drain_job = self.after(50, self._drain_ui_queue)
        except Exception:
            self._ui_drain_job = None

    def _configure_window(self):
        self.title(self._tr("form.title.new_order", default="Yeni Sipariş - Modeks Sipariş Yönetim Sistemi"))
        self.geometry("1800x1000")
        self.minsize(1400, 800)
        self.resizable(True, True)
        try:
            self.state("zoomed")
        except Exception as e:
            logger.debug("Pencere zoomed ayarlanamadı: %s", e)

    def _build_layout(self):
        main = tk.Frame(self, bg="#ecf0f1")
        main.pack(fill="both", expand=True)
        self._create_header(main)
        body = tk.Frame(main, bg="#ecf0f1")
        body.pack(fill="both", expand=True, padx=10, pady=5)
        columns_frame = tk.Frame(body, bg="#ecf0f1")
        columns_frame.pack(fill="both", expand=False, pady=(0, 10))

        left_col = tk.Frame(columns_frame, bg="white", width=350)
        left_col.pack(side="left", fill="y", padx=5, pady=5)
        self._create_left_column(left_col)

        middle_col = tk.Frame(columns_frame, bg="white")
        middle_col.pack(side="left", fill="both", expand=True, padx=5, pady=5)
        self._create_middle_column(middle_col)

        right_col = tk.Frame(columns_frame, bg="white", width=460)
        right_col.pack(side="right", fill="y", padx=5, pady=5)
        right_col.pack_propagate(False)

        self._create_right_column(right_col)

        table_frame = tk.Frame(body, bg="white")
        table_frame.pack(fill="both", expand=True, padx=5, pady=5)
        self._create_table(table_frame)
        self._create_footer(main)

    def _resolve_header_logo_path(self):
        base = os.path.dirname(__file__)
        root = os.path.dirname(base)
        for path in (
            os.path.join(root, "assets", "modeks_logo.png"),
            os.path.join(root, "assets", "logo.png"),
            r"C:\MDSABLON_BG\LOGO\LOGO.png",
            r"C:\MDSABLON_BG\LOGO\logo.png",
            r"C:\MDSABLON_BG\LOGO\logo.jpg",
            os.path.join(root, "modeks_logo.png"),
            os.path.join(root, "logo.png"),
            os.path.join(base, "modeks_logo.png"),
            os.path.join(base, "logo.png"),
        ):
            if path and os.path.exists(path):
                return path
        return None

    def _create_header(self, parent):
        super_header = tk.Frame(parent, bg="#2c3e50")
        super_header.pack(side="top", fill="x", padx=10, pady=(10, 0))

        row1 = tk.Frame(super_header, bg="#2c3e50")
        row1.pack(fill="x")

        left = tk.Frame(row1, bg="#2c3e50")
        left.pack(side="left", fill="both", expand=True)

        logo_path = self._resolve_header_logo_path()
        if Image and logo_path and os.path.exists(logo_path):
            try:
                pil_img = Image.open(logo_path)
                h_ratio = 52 / float(pil_img.size[1])
                w_size = int(float(pil_img.size[0]) * float(h_ratio))
                pil_img = pil_img.resize((w_size, 52), Image.Resampling.LANCZOS)
                self.logo_img_ref = ImageTk.PhotoImage(pil_img)
                lbl_logo = tk.Label(left, image=self.logo_img_ref, bg="#2c3e50", bd=0)
                lbl_logo.pack(side="left", padx=(10, 0))
            except Exception as e:
                logger.error("Logo yükleme hatası: %s", e)
                tk.Label(left, text="LOGO", fg="red", bg="#2c3e50").pack(side="left", padx=10)
        else:
            tk.Label(left, text="MODEKS", font=("Arial", 24, "bold"), fg="#e74c3c", bg="#2c3e50").pack(side="left", padx=10)

        sip_frame = tk.Frame(left, bg="#2c3e50")
        sip_frame.pack(side="left", anchor="c", padx=30)

        tk.Label(sip_frame, text=self._tr("siparis.header.order_no", default="SİPARİŞ NO:"), font=("Arial", 11, "bold"), fg="white", bg="#2c3e50").pack(side="left")
        self.lbl_siparis_no = tk.Label(sip_frame, text="000000", font=("Arial", 15, "bold"), fg="#f39c12", bg="#2c3e50")
        self.lbl_siparis_no.pack(side="left", padx=5)

        self.lbl_barcode = tk.Label(
            sip_frame, text="",
            font=("IDAHC39M Code 39 Barcode", 26),
            fg="black", bg="white", padx=8, pady=2
        )
        self.lbl_barcode.pack(side="left", padx=(10, 5))

        self.lbl_onay_bilgi = tk.Label(left, text="", font=("Arial", 11, "bold"), fg="#2ecc71", bg="#2c3e50")
        self.lbl_onay_bilgi.pack(side="left", padx=10)

        right = tk.Frame(row1, bg="#2c3e50")
        right.pack(side="right", padx=8)

        buttons = [
            ("siparis.header.load_template", "📂 ŞABLONDAN YÜKLE", "#7f8c8d", self._sablon_yukle, "btn_sablondan_yukle"),
            ("siparis.header.save", "💾 KAYDET", "#27ae60", self._kaydet, "btn_kaydet"),
            ("siparis.header.approve", "✅ SİPARİŞ ONAYLAMA", "#e67e22", self._siparis_onayla, "btn_siparis_onay"),
            ("siparis.header.quote_form", "📄 TEKLİF FORMU", "#3498db", self._teklif_olustur, "btn_teklif"),
            ("siparis.header.production_form", "🏭 ÜRETİM FORMU", "#9b59b6", self._uretim_formu, "btn_uretim"),
            ("siparis.header.speed_index", "⚡ INDEX", "#0f766e", self._install_speed_indexes, "btn_index"),
            ("siparis.header.main_menu", "↩ ANA MENÜ", "#34495e", self._ana_menu, "btn_ana_menu"),
        ]
        for key, default_text, col, cmd, attr in buttons:
            btn = tk.Button(right, text=self._tr(key, default=default_text), bg=col, fg="white", font=("Arial", 9, "bold"),
                            relief="flat", padx=8, pady=4, command=cmd)
            btn.pack(side="left", padx=2)
            setattr(self, attr, btn)

        # Durum satırı — butonların altında, tam genişlikte
        row1b = tk.Frame(super_header, bg="#2c3e50")
        row1b.pack(fill="x", padx=10, pady=(2, 0))
        self.lbl_onay_bilgi_durum = tk.Label(
            row1b, text="", font=("Arial", 10, "bold"),
            fg="#2ecc71", bg="#2c3e50", anchor="w", justify="left", wraplength=1400
        )
        self.lbl_onay_bilgi_durum.pack(side="left", fill="x", expand=True)

        row2 = tk.Frame(super_header, bg="#17202a", height=28)
        row2.pack(fill="x")
        row2.pack_propagate(False)

        self.lbl_stok_renk = tk.Label(row2, text="", font=("Arial", 11, "bold"), fg="#f39c12", bg="#17202a")
        self.lbl_stok_renk.pack(side="right", padx=(0, 14))
        self.lbl_stok_tutkal = tk.Label(row2, text="", font=("Arial", 11), fg="#2ecc71", bg="#17202a")
        self.lbl_stok_tutkal.pack(side="right", padx=(0, 14))
        self.lbl_stok_mdf = tk.Label(row2, text="", font=("Arial", 11), fg="#3498db", bg="#17202a")
        self.lbl_stok_mdf.pack(side="right", padx=(0, 14))

        row3 = tk.Frame(super_header, bg="#1a2535", height=22)
        row3.pack(fill="x")
        row3.pack_propagate(False)
        self.lbl_db_toplam_m2 = tk.Label(
            row3, text="", font=("Arial", 9), fg="#ecf0f1", bg="#1a2535", anchor="w"
        )
        self.lbl_db_toplam_m2.pack(side="left", padx=10, fill="x", expand=True)

    def _create_left_column(self, parent):
        tk.Label(parent, text=self._tr("siparis.section.customer", default="MÜŞTERİ BİLGİLERİ"), font=("Arial", 13, "bold"),
                 bg="white", fg="#2c3e50").pack(anchor="w", padx=15, pady=15)
        self._add_form_row(parent, self._tr("siparis.field.bid", default="B.I.D:"), "ent_bid", entry=True)

        row = tk.Frame(parent, bg="white")
        row.pack(fill="x", padx=15, pady=5)
        tk.Label(row, text=self._tr("siparis.field.customer", default="Müşteri:"), font=("Arial", 9), bg="white", width=12, anchor="w").pack(side="left")
        self.cmb_musteri = ttk.Combobox(row, width=33, font=("Arial", 9))
        self.cmb_musteri.pack(side="left", fill="x", expand=True)
        try:
            self.cmb_musteri.configure(state="normal")
        except Exception:
            pass
        self.cmb_musteri.bind("<<ComboboxSelected>>", self._on_musteri_selected)
        self.cmb_musteri.bind("<KeyRelease>", self._on_musteri_search)
        self.cmb_musteri.bind("<Down>", self._on_musteri_dropdown_request)
        self.cmb_musteri.bind("<Alt-Down>", self._on_musteri_dropdown_request)

        # ÖNEMLİ:
        # <Button-1> binding'i kaldırıldı. Çünkü return "break" mouse tıklamasını kesip
        # combobox içine yazı yazmayı engelliyordu.
        # Listeyi açmak için Aşağı Ok veya Alt+Aşağı kullanılacak.
        self.cmb_musteri.bind("<Return>", self._on_musteri_text_commit)
        self.cmb_musteri.bind("<FocusOut>", self._on_musteri_text_commit)

        row = tk.Frame(parent, bg="white")
        row.pack(fill="x", padx=15, pady=5)
        tk.Label(row, text=self._tr("siparis.field.address", default="Adres:"), font=("Arial", 9), bg="white", width=12, anchor="w").pack(side="top", anchor="w")
        self.txt_adres = tk.Text(row, width=30, height=3, font=("Arial", 9), wrap="word")
        self.txt_adres.pack(fill="x", pady=(2, 0))
        self.txt_adres.bind("<KeyRelease>", self._mark_form_dirty)
        self.txt_adres.bind("<FocusOut>", self._mark_form_dirty)

        self._add_form_row(parent, self._tr("siparis.field.phone", default="Telefon:"), "ent_telefon", entry=True)
        self._add_form_row(parent, self._tr("siparis.field.email", default="E-posta:"), "ent_eposta", entry=True)
        self._add_form_row(parent, self._tr("siparis.field.description", default="Açıklama:"), "ent_aciklama", entry=True)

        fr = tk.Frame(parent, bg="#ecf0f1", relief="ridge", bd=1)
        fr.pack(fill="x", padx=15, pady=10)
        self.lbl_limit = tk.Label(fr, text=f"{self._tr('siparis.limit', default='Limit:')} 0,00", font=("Arial", 9, "bold"),
                                   bg="#ecf0f1", fg="#27ae60")
        self.lbl_limit.pack(anchor="w", padx=10, pady=5)
        self.lbl_bakiye = tk.Label(fr, text=f"{self._tr('siparis.balance', default='Bakiye:')} 0,00", font=("Arial", 9, "bold"),
                                    bg="#ecf0f1", fg="#e74c3c")
        self.lbl_bakiye.pack(anchor="w", padx=10, pady=5)

        tk.Button(parent, text=self._tr("siparis.button.customer_save", default="Müşteri Ekle/Güncelle"), bg="#16a085", fg="white",
                  font=("Arial", 9, "bold"), relief="flat",
                  command=self._musteri_ekle_guncelle).pack(fill="x", padx=15, pady=10)

    def _create_middle_column(self, parent):
        _hdr = tk.Frame(parent, bg="white")
        _hdr.pack(fill="x", padx=15, pady=10)
        tk.Label(_hdr, text=self._tr("siparis.section.order", default="SİPARİŞ BİLGİLERİ"), font=("Arial", 14, "bold"),
                 bg="white", fg="#2c3e50").pack(side="left")
        self.lbl_renk_gecmis = tk.Label(_hdr, text="", font=("Arial", 10, "bold"),
                                         bg="white", anchor="e")
        self.lbl_renk_gecmis.pack(side="right", padx=5)
        split = tk.Frame(parent, bg="white")
        split.pack(fill="x", padx=15, pady=5)

        inputs = tk.Frame(split, bg="white")
        inputs.pack(side="left", fill="both", expand=True)
        dates = tk.Frame(split, bg="white")
        dates.pack(side="right", fill="y", padx=(20, 0), anchor="n")

        lbl_font = ("Arial", 12)
        input_font = ("Arial", 13)

        r1 = tk.Frame(inputs, bg="white")
        r1.pack(fill="x", pady=3)
        tk.Label(r1, text=self._tr("siparis.field.model", default="Model:"), font=lbl_font, bg="white", width=8, anchor="w").pack(side="left")
        self.cmb_model = ttk.Combobox(r1, width=16, font=input_font)
        self.cmb_model.pack(side="left", padx=(0, 10), ipady=4)
        self.cmb_model.bind("<<ComboboxSelected>>", self._on_model_changed)

        tk.Label(r1, text=self._tr("siparis.field.unit_price", default="Fiyat:"), font=lbl_font, bg="white", width=5, anchor="w").pack(side="left")
        self.ent_birim_fiyat = tk.Entry(r1, width=8, font=input_font)
        self.ent_birim_fiyat.pack(side="left", ipady=4)

        def birim_fiyat_changed(ev=None):
            self.fiyat_elle_degisti = True
            if self._is_edit_mode():
                self._guncelle_detay_live()

        self.ent_birim_fiyat.bind("<KeyRelease>", birim_fiyat_changed)
        self.ent_birim_fiyat.bind("<FocusOut>", birim_fiyat_changed)

        r2 = tk.Frame(inputs, bg="white")
        r2.pack(fill="x", pady=3)
        tk.Label(r2, text=self._tr("siparis.field.color", default="Renk:"), font=lbl_font, bg="white", width=8, anchor="w").pack(side="left")
        self.cmb_renk = ttk.Combobox(r2, width=30, font=input_font)
        self.cmb_renk.pack(side="left", ipady=4)
        self.cmb_renk.bind("<<ComboboxSelected>>", self._on_renk_changed)

        r3 = tk.Frame(inputs, bg="white")
        r3.pack(fill="x", pady=3)
        tk.Label(r3, text=self._tr("siparis.field.feature", default="Özellik:"), font=lbl_font, bg="white", width=8, anchor="w").pack(side="left")
        self.cmb_ozellik = ttk.Combobox(r3, width=24, font=input_font)
        self.cmb_ozellik.pack(side="left", fill="x", expand=True, ipady=4)
        self.cmb_ozellik.bind("<<ComboboxSelected>>", self._on_ozellik_changed)
        self.cmb_ozellik.bind("<KeyRelease>", self._on_ozellik_changed)

        r4 = tk.Frame(inputs, bg="white")
        r4.pack(fill="x", pady=3)
        tk.Label(r4, text=self._tr("siparis.field.order_type", default="Sip. Türü:"), font=lbl_font, bg="white", width=8, anchor="w").pack(side="left")
        self.cmb_siparis_turu = ttk.Combobox(r4, width=24, font=input_font)
        self.cmb_siparis_turu.pack(side="left", fill="x", expand=True, ipady=4)
        self.cmb_siparis_turu.bind("<<ComboboxSelected>>", self._on_siparis_turu_changed)
        self.cmb_siparis_turu.bind("<KeyRelease>", self._on_siparis_turu_changed)
        self.cmb_siparis_turu.bind("<FocusOut>", self._on_siparis_turu_changed)

        r5 = tk.Frame(inputs, bg="white")
        r5.pack(fill="x", pady=3)
        tk.Label(r5, text=self._tr("siparis.field.delivery", default="Teslim:"), font=lbl_font, bg="white", width=8, anchor="w").pack(side="left")
        self.cmb_teslim = ttk.Combobox(r5, width=24, font=input_font)
        self.cmb_teslim.pack(side="left", fill="x", expand=True, ipady=4)
        self.cmb_teslim.bind("<<ComboboxSelected>>", self._on_teslim_changed)
        self.cmb_teslim.bind("<KeyRelease>", self._on_teslim_changed)
        self.cmb_teslim.bind("<FocusOut>", self._on_teslim_changed)

        tk.Label(dates, text=self._tr("siparis.field.order_date", default="Sipariş Tarihi:"), font=("Arial", 10, "bold"), bg="white", anchor="w").pack(fill="x")
        self.ent_sip_tarih = tk.Entry(dates, width=18, font=("Arial", 11))
        self.ent_sip_tarih.pack(fill="x", pady=(0, 10))
        self.ent_sip_tarih.insert(0, datetime.now().strftime("%d.%m.%Y %H:%M"))

        tk.Label(dates, text=self._tr("siparis.field.delivery_date", default="Teslim Tarihi:"), font=("Arial", 10, "bold"), bg="white", anchor="w").pack(fill="x")
        self.ent_teslim_tarih = tk.Entry(dates, width=18, font=("Arial", 11))
        self.ent_teslim_tarih.pack(fill="x", pady=(0, 10))

        tk.Label(dates, text=self._tr("siparis.field.approval_date", default="Onay Tarihi:"), font=("Arial", 10, "bold"), bg="white", anchor="w").pack(fill="x")
        self.ent_onay_tarih = tk.Entry(dates, width=18, font=("Arial", 11), state="readonly")
        self.ent_onay_tarih.pack(fill="x")

        ttk.Separator(parent, orient="horizontal").pack(fill="x", padx=15, pady=15)

        tk.Label(parent, text=self._tr("siparis.section.product", default="ÜRÜN DETAYLARI"), font=("Arial", 14, "bold"),
                 bg="white", fg="#2c3e50").pack(anchor="w", padx=15, pady=(0, 10))

        r6 = tk.Frame(parent, bg="white")
        r6.pack(fill="x", padx=15, pady=5)

        fields = [
            (self._tr("siparis.field.height_cm", default="Boy (cm):"), "ent_boy", 8),
            (self._tr("siparis.field.width_cm", default="En (cm):"), "ent_en", 8),
            (self._tr("siparis.field.quantity", default="Adet:"), "ent_adet", 6),
            (self._tr("siparis.field.area_m2", default="M²:"), "ent_m2", 8),
        ]
        for lt, attr, w in fields:
            tk.Label(r6, text=lt, font=("Arial", 14, "bold"), bg="white", fg="#34495e").pack(side="left", padx=(0, 5))
            e = tk.Entry(r6, width=w, font=("Arial", 18, "bold"), justify="center",
                         bg="#fdfefe", relief="solid", bd=1)
            e.pack(side="left", padx=(0, 25), ipady=6)
            setattr(self, attr, e)

            if attr in ["ent_boy", "ent_en", "ent_adet"]:
                e.bind("<KeyRelease>", self._on_dimension_change)

        r7 = tk.Frame(parent, bg="white")
        r7.pack(fill="x", padx=15, pady=20)

        self.btn_ekle = tk.Button(r7, text=self._tr("siparis.button.add", default="➕ EKLE"), bg="#27ae60", fg="white",
                                   font=("Arial", 12, "bold"), relief="flat",
                                   padx=25, pady=10, command=self._ekle_detay)
        self.btn_ekle.pack(side="left", padx=5)

        self.btn_duzenle = tk.Button(r7, text=self._tr("siparis.button.edit", default="✏ DÜZENLE"), bg="#3498db", fg="white",
                                      font=("Arial", 12, "bold"), relief="flat",
                                      padx=15, pady=10, command=self._duzenle_detay, state="disabled")
        self.btn_duzenle.pack(side="left", padx=5)

        self.btn_sil = tk.Button(r7, text=self._tr("siparis.button.delete", default="🗑 SİL"), bg="#e74c3c", fg="white",
                                  font=("Arial", 11, "bold"), relief="flat",
                                  padx=20, pady=10, command=self._sil_detay, state="disabled")
        self.btn_sil.pack(side="left", padx=5)

    def _create_right_column(self, parent):
        # ── Başlık ──────────────────────────────────────────────
        tk.Label(parent, text=self._tr("siparis.section.calculations", default="HESAPLAMALAR"), font=("Arial", 11, "bold"),
                 bg="white", fg="#2c3e50").pack(anchor="w", padx=10, pady=(6, 2))

        # ── Grid tabanlı hesap alanı ─────────────────────────────
        gf = tk.Frame(parent, bg="white")
        gf.pack(fill="x", padx=10, pady=0)
        gf.columnconfigure(0, weight=1)
        gf.columnconfigure(1, weight=0)

        calc_fields = [
            (self._tr("siparis.calc.total_m2", default="Toplam M²:"), "lbl_toplam_m2",      "0,00",    True,  False),
            (self._tr("siparis.calc.panel_count", default="Kapak Adet:"), "lbl_kapak_adet",      "0",       False, False),
            (self._tr("siparis.calc.m2_per_panel", default="M²/Kapak Sayısı:"), "lbl_m2_kapak_sayi",  "0,00",    False, False),
            (None, None, None, False, True),   # ayraç
            (self._tr("siparis.calc.panel_total", default="Kapak Toplamı:"), "lbl_kapak_toplam",   "0,00", False, False),
            (self._tr("siparis.calc.urgent_price", default="Acil Fiyatı:"), "lbl_acil_fiyat",     "0,00", False, False),
            (self._tr("siparis.calc.cargo_price", default="Kargo Fiyatı:"), "lbl_kargo_fiyat",    "0,00", False, False),
            (self._tr("siparis.calc.m2_panel_diff", default="M² Kapak Farkı:"), "lbl_m2_kapak_farki", "0,00", False, False),
            (None, None, None, False, True),   # ayraç
            (self._tr("siparis.calc.grand_total", default="Genel Toplam:"), "lbl_genel_toplam",   "0,00", True,  False),
        ]

        row_idx = 0
        for text, attr, default, bold, is_sep in calc_fields:
            if is_sep:
                ttk.Separator(gf, orient="horizontal").grid(
                    row=row_idx, column=0, columnspan=2, sticky="ew", pady=3)
                row_idx += 1
                continue
            lbl_font = ("Arial", 10, "bold") if bold else ("Arial", 9)
            val_font = ("Arial", 10, "bold") if bold else ("Arial", 9)
            lbl_fg   = "#e74c3c" if bold else "#2c3e50"
            tk.Label(gf, text=text, font=lbl_font, bg="white", anchor="w").grid(
                row=row_idx, column=0, sticky="w", pady=1)
            lbl = tk.Label(gf, text=default, font=val_font,
                           bg="white", fg=lbl_fg, anchor="e")
            lbl.grid(row=row_idx, column=1, sticky="e", padx=(4, 0), pady=1)
            setattr(self, attr, lbl)
            row_idx += 1

        ttk.Separator(parent, orient="horizontal").pack(fill="x", padx=10, pady=4)

        # ── İskonto ─────────────────────────────────────────────
        isk_hdr = tk.Frame(parent, bg="white")
        isk_hdr.pack(fill="x", padx=10, pady=(0, 2))
        tk.Label(isk_hdr, text=self._tr("siparis.discount.title", default="İSKONTO"), font=("Arial", 10, "bold"),
                 bg="white", fg="#2c3e50").pack(side="left")
        tk.Label(isk_hdr, text=self._tr("siparis.discount.amount", default="İskonto:"), font=("Arial", 9),
                 bg="white").pack(side="left", padx=(12, 4))
        self.ent_iskonto = tk.Entry(isk_hdr, width=10, font=("Arial", 10))
        self.ent_iskonto.pack(side="left")
        self.ent_iskonto.insert(0, "0,00")
        self.ent_iskonto.bind("<KeyRelease>", self._on_iskonto_changed)

        bf = tk.Frame(parent, bg="white")
        bf.pack(fill="x", padx=10, pady=(2, 0))
        bf.columnconfigure(0, weight=1)
        bf.columnconfigure(1, weight=1)
        bf.columnconfigure(2, weight=1)
        self.btn_bayi_iskonto = tk.Button(
            bf, text=self._tr("siparis.discount.dealer", default="Bayi %{pct}", pct=int(BAYI_ISKONTO_PCT)),
            bg="#95a5a6", fg="white", font=("Arial", 9, "bold"),
            relief="flat", command=self._bayi_iskonto_uygula)
        self.btn_bayi_iskonto.grid(row=0, column=0, sticky="ew", padx=(0, 2), ipady=3)
        tk.Button(bf, text=self._tr("siparis.discount.apply_percent", default="% Uygula"), bg="#3498db", fg="white", font=("Arial", 9, "bold"),
                  relief="flat", command=self._manuel_iskonto_uygula).grid(
                  row=0, column=1, sticky="ew", padx=2, ipady=3)
        tk.Button(bf, text=self._tr("siparis.discount.cancel", default="İptal"), bg="#e74c3c", fg="white", font=("Arial", 9, "bold"),
                  relief="flat", command=self._iskonto_iptal).grid(
                  row=0, column=2, sticky="ew", padx=(2, 0), ipady=3)

        ttk.Separator(parent, orient="horizontal").pack(fill="x", padx=10, pady=4)

        # ── Ara Toplam / DDS / Genel ─────────────────────────────
        ff = tk.Frame(parent, bg="white")
        ff.pack(fill="x", padx=10, pady=0)
        ff.columnconfigure(0, weight=1)
        ff.columnconfigure(1, weight=0)

        fiyat_fields = [
            (self._tr("siparis.calc.subtotal", default="Ara Toplam:"), "lbl_ara_toplam",      "0,00", False),
            (self._tr("siparis.calc.dds", default="DDS (%{pct}):", pct=int(DEFAULT_KDV_ORAN * 100)), "lbl_dds", "0,00", False),
            (self._tr("siparis.calc.dds_included_total", default="DDS Dahil Genel Toplam:"), "lbl_dds_dahil_toplam","0,00", True),
        ]
        for fi, (text, attr, default, bold) in enumerate(fiyat_fields):
            lbl_font = ("Arial", 10, "bold") if bold else ("Arial", 9)
            val_font = ("Arial", 10, "bold") if bold else ("Arial", 9)
            lbl_fg   = "#27ae60" if bold else "#2c3e50"
            tk.Label(ff, text=text, font=lbl_font, bg="white", anchor="w").grid(
                row=fi, column=0, sticky="w", pady=2)
            lbl = tk.Label(ff, text=default, font=val_font,
                           bg="white", fg=lbl_fg, anchor="e")
            lbl.grid(row=fi, column=1, sticky="e", padx=(4, 0), pady=2)
            setattr(self, attr, lbl)

    def _create_table(self, parent):
        tf = tk.Frame(parent, bg="white")
        tf.pack(fill="both", expand=True, padx=10, pady=5)
        sy = ttk.Scrollbar(tf, orient="vertical")
        sy.pack(side="right", fill="y")
        sx = ttk.Scrollbar(tf, orient="horizontal")
        sx.pack(side="bottom", fill="x")

        cols = ("id", "sipno", "model", "renk", "ozellik", "boy", "en", "adet",
                "m2", "birim_fiyat", "toplam_fiyat", "teslim_sekli", "siparis_turu", "aciklama", "bid")
        self.tree = ttk.Treeview(tf, columns=cols, show="headings", height=10,
                                  yscrollcommand=sy.set, xscrollcommand=sx.set)
        sy.config(command=self.tree.yview)
        sx.config(command=self.tree.xview)

        headers = [
            ("id", "ID", 0),
            ("sipno", self._tr("siparis.table.order_no", default="Sip No"), 70),
            ("model", self._tr("siparis.table.model", default="Model"), 120),
            ("renk", self._tr("siparis.table.color", default="Renk"), 150),
            ("ozellik", self._tr("siparis.table.feature", default="Özellik"), 100),
            ("boy", self._tr("siparis.table.height", default="Boy"), 70),
            ("en", self._tr("siparis.table.width", default="En"), 70),
            ("adet", self._tr("siparis.table.quantity", default="Adet"), 60),
            ("m2", self._tr("siparis.table.area_m2", default="M²"), 70),
            ("birim_fiyat", self._tr("siparis.table.unit_price", default="Birim Fiyat"), 90),
            ("toplam_fiyat", self._tr("siparis.table.total", default="Toplam"), 90),
            ("teslim_sekli", self._tr("siparis.table.delivery", default="Teslim"), 100),
            ("siparis_turu", self._tr("siparis.table.type", default="Tür"), 100),
            ("aciklama", self._tr("siparis.table.description", default="Açıklama"), 200),
            ("bid", self._tr("siparis.field.bid", default="B.I.D"), 100),
        ]
        for c, t, w in headers:
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor="center" if c != "aciklama" else "w")
        self.tree.column("id", width=0, stretch=False)
        self.tree.pack(fill="both", expand=True)

        self.tree.tag_configure('tek_satir', background="white")
        self.tree.tag_configure('cift_satir', background="#e8f6f3")

        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)
        self.tree.bind("<Double-Button-1>", self._on_tree_double_click)

    def _create_footer(self, parent):
        f = tk.Frame(parent, bg="#34495e", height=34)
        f.pack(side="bottom", fill="x", padx=10, pady=(0, 10))
        f.pack_propagate(False)

        self.lbl_status = tk.Label(
            f,
            text=self._tr("common.system_ready", default="Sistem Hazır"),
            font=("Arial", 12),
            bg="#34495e", fg="white", anchor="w",
        )
        self.lbl_status.pack(side="left", padx=10, fill="both", expand=True)

        self._form_progress = ttk.Progressbar(f, mode="indeterminate", length=150)
        self._form_progress.pack(side="right", padx=(6, 8), pady=7)
        self._form_progress.pack_forget()

        self.lbl_form_elapsed = tk.Label(
            f, text="", font=("Arial", 10, "bold"),
            bg="#34495e", fg="#fbbf24", anchor="e", width=14,
        )
        self.lbl_form_elapsed.pack(side="right", padx=(4, 4), fill="y")
        self.lbl_form_elapsed.pack_forget()

        tk.Label(
            f,
            text=f"SQL Server: {self._tr('common.connected', default='BAĞLI')}",
            font=("Arial", 12), bg="#34495e", fg="lightgreen",
        ).pack(side="right", padx=10)

    def _start_form_loading(self, message: str = "Form verileri yükleniyor", total_steps: int = 1):
        self._form_loading_started = time.perf_counter()
        self._form_loading_steps_total = max(1, int(total_steps or 1))
        self._form_loading_steps_done = 0
        try:
            self._form_progress.configure(mode="indeterminate", maximum=100)
            self._form_progress.pack(side="right", padx=(6, 8), pady=7)
            self._form_progress.start(12)
            self.lbl_form_elapsed.pack(side="right", padx=(4, 4), fill="y")
            self._set_status(f"⏳ {message}... 0.0 sn")
        except Exception:
            pass
        self._tick_form_loading(message)

    def _tick_form_loading(self, message: str = "Form verileri yükleniyor"):
        if not self.is_loading:
            return
        elapsed = max(0.0, time.perf_counter() - (self._form_loading_started or time.perf_counter()))
        try:
            done = getattr(self, "_form_loading_steps_done", 0)
            total = max(1, getattr(self, "_form_loading_steps_total", 1))
            self.lbl_form_elapsed.config(text=f"⏱ {elapsed:.1f} sn")
            self._set_status(f"⏳ {message}... {done}/{total}  ({elapsed:.1f} sn)")
        except Exception:
            pass
        try:
            self._form_loading_after_id = self.after(300, lambda: self._tick_form_loading(message))
        except Exception:
            self._form_loading_after_id = None

    def _mark_form_loading_step(self, label: str = ""):
        self._form_loading_steps_done = min(
            max(1, getattr(self, "_form_loading_steps_done", 0) + 1),
            max(1, getattr(self, "_form_loading_steps_total", 1)),
        )
        elapsed = max(0.0, time.perf_counter() - (self._form_loading_started or time.perf_counter()))
        try:
            self.lbl_form_elapsed.config(text=f"⏱ {elapsed:.1f} sn")
            if label:
                self._set_status(f"✓ {label} hazır ({elapsed:.1f} sn)")
        except Exception:
            pass

    def _stop_form_loading(self, message: str = "Veriler yüklendi"):
        elapsed = max(0.0, time.perf_counter() - (self._form_loading_started or time.perf_counter()))
        if self._form_loading_after_id:
            try:
                self.after_cancel(self._form_loading_after_id)
            except Exception:
                pass
            self._form_loading_after_id = None
        try:
            self._form_progress.stop()
            self._form_progress.pack_forget()
            self.lbl_form_elapsed.config(text=f"⏱ {elapsed:.1f} sn")
        except Exception:
            pass
        self._set_status(f"✓ {message} ({elapsed:.1f} sn)")

    def _add_form_row(self, parent, label_text, attr_name, entry=False):
        r = tk.Frame(parent, bg="white")
        r.pack(fill="x", padx=15, pady=5)
        tk.Label(r, text=label_text, font=("Arial", 12), bg="white", width=12, anchor="w").pack(side="left")
        if entry:
            w = tk.Entry(r, width=30, font=("Arial", 12))
            w.bind("<KeyRelease>", self._mark_form_dirty)
            w.bind("<FocusOut>", self._mark_form_dirty)
        else:
            w = tk.Label(r, text="", font=("Arial", 12), bg="white", anchor="w")
        w.pack(side="left", fill="x", expand=True)
        setattr(self, attr_name, w)

    # ============================================================
    # VERİ YÜKLEME (Thread)
    # ============================================================
    def _load_initial_data_async(self):
        if self.is_loading:
            return

        tasks = []
        if not self._cache_valid("musteriler"):
            tasks.append(("Müşteriler", self._load_musteriler))
        if not self._cache_valid("combo"):
            tasks.append(("Ayar/renk listeleri", self._load_combo_metadata))
        if not self._cache_valid("modeller"):
            tasks.append(("Modeller", self._load_modeller))

        if not tasks:
            self._set_status("✓ Veriler cache'den hazır")
            return

        self.is_loading = True
        self._safe_after(lambda n=len(tasks): self._start_form_loading("Sipariş formu hazırlanıyor", n))

        def run_step(label, func):
            started = time.perf_counter()
            try:
                func()
                logger.info("Sipariş formu başlangıç yükü: %s %.1f ms", label, (time.perf_counter() - started) * 1000.0)
            except Exception:
                logger.exception("Sipariş formu veri yükleme adımı hata: %s", label)
            finally:
                self._safe_after(lambda l=label: self._mark_form_loading_step(l))

        def loader():
            try:
                workers = [threading.Thread(target=run_step, args=(label, fn), daemon=True) for label, fn in tasks]
                for t in workers:
                    t.start()
                for t in workers:
                    t.join()
            except Exception:
                logger.exception("Veri yükleme hatası")
            finally:
                self.is_loading = False
                self._safe_after(lambda: self._stop_form_loading(self._tr("siparis.status.loaded", default="Veriler yüklendi")))

        threading.Thread(target=loader, daemon=True).start()


    def _sql_table_columns(self, table_name: str):
        table_key = str(table_name or "").upper().strip()
        now = time.monotonic()
        cached = self._SQL_COL_CACHE.get(table_key)
        cached_ts = float(self._SQL_COL_CACHE_TS.get(table_key, 0.0) or 0.0)
        if cached is not None and (now - cached_ts) < self._SQL_COL_CACHE_TTL_SEC:
            return set(cached)

        cur = None
        try:
            conn = self.db.get_sql_conn()
            if not conn:
                return set()
            cur = conn.cursor()
            cur.execute(
                """
                SELECT COLUMN_NAME
                FROM INFORMATION_SCHEMA.COLUMNS
                WHERE TABLE_NAME = ?
                """,
                (table_name,)
            )
            cols = {str(r[0]).upper() for r in cur.fetchall()}
            self._SQL_COL_CACHE[table_key] = set(cols)
            self._SQL_COL_CACHE_TS[table_key] = now
            return cols
        except Exception:
            logger.exception("SQL kolon çözme hatası: %s", table_name)
            return set()
        finally:
            try:
                if cur:
                    cur.close()
            except Exception:
                pass


    def _sql_first_existing_col(self, table_name: str, candidates):
        cols = self._sql_table_columns(table_name)
        for c in candidates:
            if c and c.upper() in cols:
                return c
        return None


    def _load_musteriler_firebird_mainthread(self):
        cur = None
        musteri_list = []
        try:
            fb_conn = self.db.get_firebird_conn()
            if fb_conn is not None:
                cur = fb_conn.cursor()
                cur.execute(
                    """
                    SELECT ID, ADI_SOYADI, TELEFON1, EPOSTA, ADRES, LIMIT, SATIS, ODEMELER
                    FROM MUSTERILER
                    ORDER BY ADI_SOYADI
                    """
                )
                rows = cur.fetchall()
                for r in rows:
                    musteri_list.append({
                        "id": r[0],
                        "adi_soyadi": r[1] or "",
                        "telefon": r[2] or "",
                        "eposta": r[3] or "",
                        "adres": r[4] or "",
                        "limit": r[5] or 0,
                        "bakiye": (r[6] or 0) - (r[7] or 0),
                    })
        except Exception as e:
            logger.warning("Firebird müşteri hatası: %s", e)
        finally:
            try:
                if cur:
                    cur.close()
            except Exception:
                pass

        if musteri_list:
            self._populate_musteri_combo(musteri_list)
        else:
            logger.warning("Müşteri listesi boş - Excel'den import et")


    def _load_musteriler(self):
        musteri_list = []
        cur = None

        try:
            conn = self.db.get_sql_conn()
            if conn:
                name_col = self._sql_first_existing_col("MUSTERILER", ["MUSTERI", "MUSTERIADI", "ADI_SOYADI", "UNVAN", "CARIADI", "FIRMAADI"])
                if name_col:
                    id_col = self._sql_first_existing_col("MUSTERILER", ["ID", "MUSTERI_ID", "CARIID", "CARI_ID"])
                    tel_col = self._sql_first_existing_col("MUSTERILER", ["TEL", "TELEFON", "TELEFON1", "GSM"])
                    mail_col = self._sql_first_existing_col("MUSTERILER", ["EPOSTA", "EMAIL", "MAIL"])
                    adres_col = self._sql_first_existing_col("MUSTERILER", ["ADRES", "ADRES1"])
                    bakiye_col = self._sql_first_existing_col("MUSTERILER", ["BAKIYE", "BORC", "TOPLAM_BORC"])
                    limit_col = self._sql_first_existing_col("MUSTERILER", ["LIMIT", "KREDILIMITI", "KREDI_LIMITI"])

                    select_parts = [
                        f"[{id_col}] AS ID" if id_col else "CAST(NULL AS INT) AS ID",
                        f"[{name_col}] AS MUSTERI_ADI",
                        f"[{tel_col}] AS TELEFON" if tel_col else "CAST('' AS NVARCHAR(80)) AS TELEFON",
                        f"[{mail_col}] AS EPOSTA" if mail_col else "CAST('' AS NVARCHAR(120)) AS EPOSTA",
                        f"[{adres_col}] AS ADRES" if adres_col else "CAST('' AS NVARCHAR(250)) AS ADRES",
                        f"CAST(ISNULL([{limit_col}], 0) AS FLOAT) AS LIMITI" if limit_col else "CAST(0 AS FLOAT) AS LIMITI",
                        f"CAST(ISNULL([{bakiye_col}], 0) AS FLOAT) AS BAKIYE" if bakiye_col else "CAST(0 AS FLOAT) AS BAKIYE",
                    ]

                    sql = f"SELECT {', '.join(select_parts)} FROM MUSTERILER ORDER BY [MUSTERI_ADI]"
                    cur = conn.cursor()
                    cur.execute(sql)
                    rows = cur.fetchall()
                    for r in rows:
                        musteri_list.append({
                            "id": r[0],
                            "adi_soyadi": r[1] or "",
                            "telefon": r[2] or "",
                            "eposta": r[3] or "",
                            "adres": r[4] or "",
                            "limit": r[5] or 0,
                            "bakiye": r[6] or 0,
                        })
        except Exception as e:
            logger.warning("SQL Server müşteri hatası: %s", e)
        finally:
            try:
                if cur:
                    cur.close()
            except Exception:
                pass

        if musteri_list:
            self._safe_after(lambda ml=list(musteri_list): self._populate_musteri_combo(ml))
        else:
            self._safe_after(self._load_musteriler_firebird_mainthread)

    def _populate_musteri_combo(self, ml):
        mevcut = (self.cmb_musteri.get() or "").strip() if hasattr(self, "cmb_musteri") else ""

        # Müşteri listesini tekilleştir + alfabetik sırala.
        unique = {}
        for m in ml or []:
            try:
                name = str(m.get("adi_soyadi") or "").strip()
            except Exception:
                name = ""
            if not name:
                continue
            key = _normalize_key(name)
            if key and key not in unique:
                unique[key] = dict(m, adi_soyadi=name)

        sorted_list = sorted(unique.values(), key=lambda x: _normalize_key(x.get("adi_soyadi", "")))

        self.musteri_data = {m["adi_soyadi"]: m for m in sorted_list}
        self._musteri_all_names = [m["adi_soyadi"] for m in sorted_list]

        if hasattr(self, "cmb_musteri"):
            self.cmb_musteri["values"] = self._musteri_all_names
            if mevcut:
                self.cmb_musteri.set(mevcut)

        self._cache_set("musteriler", list(sorted_list))

    def _load_teslim_sekilleri(self):
        self._load_combo_metadata()

    def _load_siparis_turleri(self):
        self._load_combo_metadata()

    def _load_ozellikler(self):
        self._load_combo_metadata()

    def _apply_combo_metadata(self, payload):
        teslim_vals = list(payload.get("teslim_vals") or [])
        tur_vals = list(payload.get("tur_vals") or [])
        ozellik_vals = list(payload.get("ozellik_vals") or [])
        renk_vals = list(payload.get("renk_vals") or [])

        mevcut_teslim = (self.cmb_teslim.get() or "").strip()
        mevcut_tur = (self.cmb_siparis_turu.get() or "").strip()
        mevcut_ozellik = (self.cmb_ozellik.get() or "").strip()
        mevcut_renk = (self.cmb_renk.get() or "").strip() if hasattr(self, "cmb_renk") else ""

        self.cmb_teslim.configure(values=teslim_vals)
        self.cmb_siparis_turu.configure(values=tur_vals)
        self.cmb_ozellik.configure(values=ozellik_vals)

        if mevcut_teslim:
            if mevcut_teslim not in teslim_vals:
                self.cmb_teslim.configure(values=teslim_vals + [mevcut_teslim])
            self.cmb_teslim.set(mevcut_teslim)
        else:
            self.cmb_teslim.set("")

        if mevcut_tur:
            if mevcut_tur not in tur_vals:
                self.cmb_siparis_turu.configure(values=tur_vals + [mevcut_tur])
            self.cmb_siparis_turu.set(mevcut_tur)
        else:
            self.cmb_siparis_turu.set("")

        if mevcut_ozellik:
            if mevcut_ozellik not in ozellik_vals:
                self.cmb_ozellik.configure(values=ozellik_vals + [mevcut_ozellik])
            self.cmb_ozellik.set(mevcut_ozellik)
        else:
            self.cmb_ozellik.set("-")

        if renk_vals:
            self.cmb_renk.configure(values=renk_vals)
            if mevcut_renk:
                if mevcut_renk not in renk_vals:
                    self.cmb_renk.configure(values=renk_vals + [mevcut_renk])
                self.cmb_renk.set(mevcut_renk)

    def _load_combo_metadata(self):
        """AYAR ve RENKLER tablolarını tek cursor'da yükle."""
        try:
            cur = None
            cur = self.db.get_sql_conn().cursor()

            cur.execute("SELECT DISTINCT TESLIMSEKLI FROM AYAR WHERE TESLIMSEKLI IS NOT NULL")
            teslim_vals = [r[0] for r in cur.fetchall() if r[0]] or ["FABRİKA TESLİM", "KARGO"]

            cur.execute("SELECT DISTINCT SIPARISTURU FROM AYAR WHERE SIPARISTURU IS NOT NULL")
            tur_vals = [r[0] for r in cur.fetchall() if r[0]] or ["NORMALNO", "ACIL"]

            cur.execute("SELECT DISTINCT OZELLIK FROM AYAR WHERE OZELLIK IS NOT NULL")
            ozellik_vals = [r[0] for r in cur.fetchall() if r[0]] or ["-"]

            cur.execute("SELECT DISTINCT RENKADI FROM RENKLER ORDER BY RENKADI")
            renk_vals = [r[0] for r in cur.fetchall() if r[0]]

            combo_payload = {
                "teslim_vals": teslim_vals,
                "tur_vals": tur_vals,
                "ozellik_vals": ozellik_vals,
                "renk_vals": renk_vals,
            }
            self._cache_set("combo", combo_payload)
            self._cache_set("renkler", list(renk_vals))
            self._safe_after(lambda p=combo_payload: self._apply_combo_metadata(p))
        except Exception:
            logger.exception("Combo metadata yükleme hatası")
        finally:
            if cur:
                try:
                    cur.close()
                except Exception as e:
                    logger.debug("Cursor kapatma hatası: %s", e)

    def _load_modeller(self):
        try:
            models = []

            # Önce ModelLoader dene
            if self.model_loader:
                try:
                    models = self.model_loader.get_all_models()
                except Exception as e:
                    logger.warning("ModelLoader hatası, direkt sorgu deneniyor: %s", e)

            # ModelLoader başarısız veya boş döndüyse direkt sorgu
            if not models:
                try:
                    conn = self.db.get_sql_conn()
                    cur  = conn.cursor()
                    cur.execute("SELECT Alan1 FROM MODELLER WHERE Alan1 IS NOT NULL ORDER BY Alan1")
                    models = [str(r[0]).strip() for r in cur.fetchall() if r[0] and str(r[0]).strip()]
                    cur.close()
                    logger.debug("Direkt sorgu ile %d model yüklendi", len(models))
                except Exception as e:
                    if "Invalid object name" in str(e):
                        logger.error("MODELLER tablosu veritabanında bulunamadı: %s", e)
                    else:
                        logger.exception("Model direkt sorgu hatası: %s", e)

            if models:
                self._cache_set("modeller", list(models))
                self._safe_after(lambda m=models: self._safe_widget_config(self.cmb_model, values=m))
                logger.debug("cmb_model güncellendi: %d model", len(models))
            else:
                logger.warning("Model listesi boş geldi — MODELLER tablosu kontrol edilmeli")

        except Exception:
            logger.exception("Model yükleme genel hatası")

    def _load_renkler(self):
        cached = self._cache_get("renkler")
        if cached:
            self._safe_after(lambda vals=list(cached): self._safe_widget_config(self.cmb_renk, values=vals))
            return

        cur = None
        try:
            cur = self.db.get_sql_conn().cursor()
            cur.execute("SELECT DISTINCT RENKADI FROM RENKLER ORDER BY RENKADI")
            vals = [r[0] for r in cur.fetchall() if r[0]]
            self._cache_set("renkler", list(vals))
            self._safe_after(lambda vals=vals: self._safe_widget_config(self.cmb_renk, values=vals))
        except Exception:
            logger.exception("Renk yükleme hatası")
        finally:
            if cur:
                try:
                    cur.close()
                except Exception as e:
                    logger.debug("Cursor kapatma hatası: %s", e)

    # ============================================================
    # SİPARİŞ NO İŞLEMLERİ
    # ============================================================
    def _generate_siparis_no_ui(self):
        # Mevcut sipariş yüklendiyse (siparis_yukle çağrıldıysa) üzerine yazma.
        # _temizle_form() current_siparis_no'yu None'a çeker; yeni sipariş için bu
        # kontrol geçilir. Yüklü siparişte ise fonksiyon erken döner.
        if getattr(self, "current_siparis_no", None):
            return
        try:
            self.current_siparis_no = self._get_next_siparis_no_db()
            self.lbl_siparis_no.config(text=self.current_siparis_no)
            self.lbl_barcode.config(text=f"*{self.current_siparis_no}*")
        except Exception as e:
            logger.debug("Sipariş no üretilemedi: %s", e)
            self.current_siparis_no = "147001"
            self.lbl_siparis_no.config(text=self.current_siparis_no)

    def _get_next_siparis_no_db(self, cursor=None) -> str:
        try:
            local_cursor = False
            if cursor is None:
                cursor = self.db.get_sql_conn().cursor()
                local_cursor = True
            cursor.execute("""
                SELECT MAX(CAST(SIPARISNO AS BIGINT))
                FROM SIPARISLER
                WHERE SIPARISNO NOT LIKE 'F%'
                  AND SIPARISNO NOT LIKE '%[^0-9]%'
                  AND LEN(SIPARISNO) > 0
            """)
            row = cursor.fetchone()
            if local_cursor:
                cursor.close()
            max_no = row[0] if row and row[0] is not None else 147000
            return str(int(max_no) + 1)
        except Exception:
            logger.exception("Sipariş no üretilemedi")
            return "147001"

    # ============================================================
    # MÜŞTERİ EVENTLERİ
    # ============================================================
    def _blink_button(self, btn, times=2, delay=120):
        try:
            orig_bg = btn.cget("bg")
        except Exception as e:
            logger.debug("Buton blink başlatılamadı: %s", e)
            return

        def _step(count=0):
            if count >= times * 2:
                try:
                    btn.config(bg=orig_bg)
                except Exception as e:
                    logger.debug("Buton blink restore hatası: %s", e)
                return
            new_bg = "#2ecc71" if count % 2 == 0 else orig_bg
            try:
                btn.config(bg=new_bg)
            except Exception as e:
                logger.debug("Buton blink config hatası: %s", e)
                return
            btn.after(delay, lambda: _step(count + 1))

        _step(0)

    def _get_musteri_match_list(self, text: str) -> list[str]:
        """
        Müşteri aramasını hızlı ve alfabetik getirir.

        Kilitlenme önlemi:
        - Tek harfte listeyi 80 kayıtla sınırlar.
        - İki ve üzeri harfte 150 kayıt gösterir.
        - Combobox dropdown her tuşta zorla açılmaz.
        """
        names = self._musteri_all_names or list(self.musteri_data.keys())
        names = sorted(set(str(n or "").strip() for n in names if str(n or "").strip()), key=_normalize_key)

        raw = (text or "").strip()
        if not raw:
            return list(names)[:150]

        needle = _normalize_key(raw)
        if not needle:
            return list(names)[:150]

        limit = 80 if len(needle) <= 1 else 150

        starts = []
        contains = []

        for n in names:
            key = _normalize_key(n)
            if not key:
                continue
            if key.startswith(needle):
                starts.append(n)
            elif len(needle) >= 2 and needle in key:
                # Tek harfte "içinde geçen" araması çok kayıt getirdiği için kapalı.
                contains.append(n)

            if len(starts) + len(contains) >= limit:
                # Liste zaten alfabetik olduğu için yeterli sayıya ulaşınca kes.
                break

        return (starts + contains)[:limit]

    def _post_musteri_dropdown(self):
        if not self._widget_exists(getattr(self, "cmb_musteri", None)):
            return
        try:
            self.tk.call("ttk::combobox::Post", self.cmb_musteri)
        except Exception:
            pass

    def _unpost_musteri_dropdown(self):
        if not self._widget_exists(getattr(self, "cmb_musteri", None)):
            return
        try:
            self.tk.call("ttk::combobox::Unpost", self.cmb_musteri)
        except Exception:
            pass

    def _try_autocomplete_musteri(self, typed_text: str, matches: list[str], event=None):
        if not matches or not self._widget_exists(getattr(self, "cmb_musteri", None)):
            return
        if event is not None and getattr(event, "keysym", "") in {"BackSpace", "Delete"}:
            return

        raw = (typed_text or "").strip()
        if not raw:
            return

        first = matches[0]
        if len(matches) != 1:
            return
        if _normalize_key(first) == _normalize_key(raw):
            return
        if not first.casefold().startswith(raw.casefold()):
            return

        try:
            self.cmb_musteri.set(first)
            self.cmb_musteri.icursor(len(raw))
            self.cmb_musteri.selection_range(len(raw), tk.END)
        except Exception:
            pass

    def _on_musteri_dropdown_request(self, event=None):
        if self.is_loading or not hasattr(self, "musteri_data"):
            return None

        text = (self.cmb_musteri.get() or "").strip()
        vals = self._get_musteri_match_list(text)
        self.cmb_musteri["values"] = vals

        # Liste sadece kullanıcı özellikle açmak istediğinde gösterilir.
        # Yazarken dropdown zorla açılmaz.
        self.after(80, self._post_musteri_dropdown)

        # Mouse tıklamasını asla kesme; yazı alanı kilitlenmesin.
        try:
            if event is not None and str(getattr(event, "type", "")).lower().endswith("buttonpress"):
                return None
        except Exception:
            pass

        return "break"

    def _is_angel_dichev(self, name):
        if not name:
            return False
        key = _normalize_key(name)
        return "angel" in key and "dichev" in key

    def _check_bayi_customer(self, name):
        n = (name or "").strip()
        if not n:
            self.auto_discount_by_customer = False
            self.current_manual_discount_pct = 0.0
            self.btn_bayi_iskonto.config(text=f"Bayi İskontosu (%{BAYI_ISKONTO_PCT})", bg="#95a5a6")
            self._hesapla_toplamlar()
            return

        s_key = _normalize_key(n)
        bayi_key = _normalize_key(BAYI_MUSTERI_NAME or "")
        is_bayi = False
        if bayi_key and bayi_key in s_key:
            is_bayi = True
        elif self._is_angel_dichev(n):
            is_bayi = True

        if is_bayi:
            self.auto_discount_by_customer = True
            self.current_manual_discount_pct = 0.0
            self.btn_bayi_iskonto.config(text=f"✓ Bayi İskontosu (%{BAYI_ISKONTO_PCT})", bg="#27ae60")
            self._blink_button(self.btn_bayi_iskonto)
        else:
            self.auto_discount_by_customer = False
            self.current_manual_discount_pct = 0.0
            self.btn_bayi_iskonto.config(text=f"Bayi İskontosu (%{BAYI_ISKONTO_PCT})", bg="#95a5a6")
        self._hesapla_toplamlar()

    def _on_musteri_selected(self, event=None):
        if self.filling_customer or self.is_loading:
            return
        self.filling_customer = True
        try:
            sel = self.cmb_musteri.get()
            self._resolve_current_musteri(refresh_ui=True)
            self._check_bayi_customer(sel)
            self._yukle_db_toplam_m2()
            self._goster_renk_gecmis()
            self._mark_form_dirty()
        finally:
            self.filling_customer = False

    def _on_musteri_search(self, e=None):
        if self.is_loading or not hasattr(self, "musteri_data"):
            return

        if e is not None and e.keysym in ("Up", "Down", "Left", "Right", "Return", "Escape", "Tab"):
            if e.keysym == "Escape":
                self._unpost_musteri_dropdown()
            return

        text = (self.cmb_musteri.get() or "").strip()

        if not text:
            self.cmb_musteri["values"] = self._get_musteri_match_list("")
            self._unpost_musteri_dropdown()
            return

        vals = self._get_musteri_match_list(text)
        self.cmb_musteri["values"] = vals

        # ÖNEMLİ:
        # Server 2022 / Tkinter Combobox bazı makinelerde her tuşta dropdown açtırınca kilitleniyor.
        # Bu yüzden yazarken sadece listeyi filtreliyoruz; kullanıcı ok tuşu veya combobox oku ile açınca
        # alfabetik filtrelenmiş liste altta görünür.
        self._unpost_musteri_dropdown()

        # Tek net sonuç varsa otomatik tamamla.
        self._try_autocomplete_musteri(text, vals, e)

    def _on_musteri_text_commit(self, event=None):
        if self.is_loading or not hasattr(self, "musteri_data"):
            return
        name = (self.cmb_musteri.get() or "").strip()
        if not name:
            return
        if name in self.musteri_data:
            self._on_musteri_selected()
            return
        low = name.casefold()
        exact_matches = [k for k in self.musteri_data.keys() if k.casefold() == low]
        if exact_matches:
            self.cmb_musteri.set(exact_matches[0])
            self._on_musteri_selected()
            return
        contains = sorted([k for k in self.musteri_data.keys() if low in k.casefold()], key=_normalize_key)
        if len(contains) == 1:
            self.cmb_musteri.set(contains[0])
            self._on_musteri_selected()
            return
        self._check_bayi_customer(name)

    def _lookup_musteri_id_by_name(self, musteri_adi):
        name = (musteri_adi or "").strip()
        if not name:
            return None

        # 1) SQL Server
        cur = None
        try:
            conn = self.db.get_sql_conn()
            if conn:
                id_col = self._sql_first_existing_col("MUSTERILER", ["ID", "MUSTERI_ID", "CARIID", "CARI_ID"])
                name_col = self._sql_first_existing_col("MUSTERILER", ["MUSTERI", "MUSTERIADI", "ADI_SOYADI", "UNVAN", "CARIADI", "FIRMAADI"])
                if id_col and name_col:
                    cur = conn.cursor()
                    cur.execute(
                        f"SELECT TOP 1 [{id_col}] FROM MUSTERILER WHERE LTRIM(RTRIM(CAST([{name_col}] AS NVARCHAR(255)))) = ?",
                        (name,)
                    )
                    row = cur.fetchone()
                    if row and row[0] is not None:
                        return row[0]
        except Exception as e:
            logger.debug("SQL müşteri ID çözme hatası: %s", e)
        finally:
            try:
                if cur:
                    cur.close()
            except Exception:
                pass

        # 2) Firebird - sadece ana thread
        try:
            if threading.current_thread() is threading.main_thread():
                fb_conn = self.db.get_firebird_conn()
                if fb_conn is not None:
                    cur = fb_conn.cursor()
                    cur.execute(
                        """
                        SELECT FIRST 1 ID
                        FROM MUSTERILER
                        WHERE TRIM(ADI_SOYADI) = ?
                        """,
                        (name,)
                    )
                    row = cur.fetchone()
                    if row and row[0] is not None:
                        return row[0]
        except Exception as e:
            logger.debug("Firebird müşteri ID çözme hatası: %s", e)
        finally:
            try:
                if cur:
                    cur.close()
            except Exception:
                pass
        return None

    def _ensure_current_musteri_id(self, musteri_adi, d=None):
        current_id = None
        try:
            current_id = d.get("id") if isinstance(d, dict) else None
        except Exception:
            current_id = None
        if current_id:
            return current_id
        resolved = self._lookup_musteri_id_by_name(musteri_adi)
        if resolved is not None and isinstance(d, dict):
            try:
                d["id"] = resolved
            except Exception:
                pass
        return resolved

    def _apply_musteri_data(self, musteri_adi, d):
        if not d:
            return None
        try:
            self.current_musteri_id = self._ensure_current_musteri_id(musteri_adi, d)
        except Exception:
            self.current_musteri_id = None
        try:
            if musteri_adi:
                self.cmb_musteri.set(musteri_adi)
        except Exception:
            pass
        try:
            self.ent_telefon.delete(0, tk.END)
            self.ent_telefon.insert(0, d.get("telefon", ""))
        except Exception:
            pass
        try:
            self.ent_eposta.delete(0, tk.END)
            self.ent_eposta.insert(0, d.get("eposta", ""))
        except Exception:
            pass
        try:
            self.txt_adres.delete("1.0", tk.END)
            self.txt_adres.insert("1.0", d.get("adres", ""))
        except Exception:
            pass
        try:
            self.lbl_limit.config(text=f"Limit: {format_currency(d.get('limit', 0))}")
        except Exception:
            pass
        try:
            self.lbl_bakiye.config(text=f"Bakiye: {format_currency(d.get('bakiye', 0))}")
        except Exception:
            pass
        return self.current_musteri_id

    def _find_musteri_record(self, name):
        if not hasattr(self, "musteri_data") or not self.musteri_data:
            return None, None
        raw_name = (name or "").strip()
        if not raw_name:
            return None, None
        if raw_name in self.musteri_data:
            return raw_name, self.musteri_data[raw_name]

        low = raw_name.casefold()
        for key, data in self.musteri_data.items():
            if str(key).casefold() == low:
                return key, data

        contains = [(key, data) for key, data in self.musteri_data.items() if low in str(key).casefold()]
        if len(contains) == 1:
            return contains[0]
        return None, None

    def _resolve_current_musteri(self, refresh_ui=False):
        name = (self.cmb_musteri.get() or "").strip() if hasattr(self, "cmb_musteri") else ""
        found_name, data = self._find_musteri_record(name)
        if data:
            if refresh_ui or not self.current_musteri_id or self.current_musteri_id != data.get("id"):
                self._apply_musteri_data(found_name, data)
            elif found_name and hasattr(self, "cmb_musteri") and (self.cmb_musteri.get() or "").strip() != found_name:
                try:
                    self.cmb_musteri.set(found_name)
                except Exception:
                    pass
            return self.current_musteri_id, found_name

        if self.current_musteri_id:
            return self.current_musteri_id, name
        resolved = self._lookup_musteri_id_by_name(name)
        if resolved is not None:
            self.current_musteri_id = resolved
            return resolved, name
        return None, name

    # ============================================================
    # MODEL / RENK / ÖZELLİK DEĞİŞİMİ
    # ============================================================
    def _on_model_changed(self, event=None):
        if not self.is_loading:
            self.fiyat_elle_degisti = False
            self._hesapla_birim_fiyat()
            if self._is_edit_mode():
                self._guncelle_detay_live()

    def _on_renk_changed(self, event=None):
        if not self.is_loading:
            self.fiyat_elle_degisti = False
            self._hesapla_birim_fiyat()
            if self._is_edit_mode():
                self._guncelle_detay_live()
        self._goster_stok_bilgi()
        self._goster_renk_gecmis()

    def _goster_stok_bilgi(self):
        """Stok bilgisini arka thread'de sorgula, after(0) ile UI güncelle."""
        import threading as _th
        _th.Thread(target=self._stok_bilgi_fetch, daemon=True).start()

    def _stok_bilgi_fetch(self):
        try:
            renk = self.cmb_renk.get().strip() if hasattr(self, "cmb_renk") else ""
            conn = self.db.sql_conn
            cur  = conn.cursor()

            kodlar = ["MDF", "TUTKAL"] + ([renk] if renk else [])
            placeholders = ",".join("?" * len(kodlar))
            cur.execute(
                f"SELECT URUN_KODU, STOK_MIKTAR FROM STOK_KART WHERE URUN_KODU IN ({placeholders})",
                kodlar
            )
            stok_map = {r[0]: float(r[1]) if r[1] is not None else 0.0 for r in cur.fetchall()}
            cur.close()

            mdf_stok    = stok_map.get("MDF", 0.0)
            tutkal_stok = stok_map.get("TUTKAL", 0.0)
            renk_stok   = stok_map.get(renk, 0.0) if renk else None

            def stok_renk(v, esik=0):
                return "#e74c3c" if v <= esik else "#2ecc71"

            def _ui():
                try:
                    if hasattr(self, "lbl_stok_mdf"):
                        self.lbl_stok_mdf.config(
                            text=f"\U0001fab5 MDF: {format_number(mdf_stok)} m\u00b2",
                            fg=stok_renk(mdf_stok)
                        )
                    if hasattr(self, "lbl_stok_tutkal"):
                        self.lbl_stok_tutkal.config(
                            text=f"\U0001f9f4 TUTKAL: {format_number(tutkal_stok)} kg",
                            fg=stok_renk(tutkal_stok)
                        )
                    if hasattr(self, "lbl_stok_renk"):
                        if renk and renk_stok is not None:
                            self.lbl_stok_renk.config(
                                text=f"\U0001f3a8 {renk[:18]}: {format_number(renk_stok)} m",
                                fg=stok_renk(renk_stok, esik=5)
                            )
                        else:
                            self.lbl_stok_renk.config(text="", fg="#bdc3c7")
                except Exception:
                    pass
            self._safe_after(_ui)
        except Exception:
            pass

    def _yukle_db_toplam_m2(self):
        if not hasattr(self, "lbl_db_toplam_m2"): return
        mid = self.current_musteri_id; mad = self.cmb_musteri.get().strip()
        if not mid and not mad:
            self._safe_widget_config(self.lbl_db_toplam_m2, text="")
            return
        def fetch():
            try:
                cur = self.db.get_sql_conn().cursor()
                base = ("SELECT COALESCE(SUM(d.M2),0) FROM SIPAYRINTI d "
                        "INNER JOIN SIPARISLER s ON s.SIPARISNO=d.SIPARISNO")
                if mid and mad:
                    cur.execute(f"{base} WHERE s.MUSTERI_ID=? OR s.MUSTERI=?", (mid, mad))
                elif mid:
                    cur.execute(f"{base} WHERE s.MUSTERI_ID=?", (mid,))
                else:
                    cur.execute(f"{base} WHERE s.MUSTERI=?", (mad,))
                top = float((cur.fetchone() or [0])[0] or 0)
                cur.close()
                if top>0:
                    ts=f"{top:,.2f}".replace(",","X").replace(".",",").replace("X",".")
                    m=f"{mad} — Geçmiş Toplam: {ts} m²"
                else: m=f"{mad} — Yeni müşteri, geçmiş sipariş yok"
                self._safe_after(lambda v=m: self._safe_widget_config(self.lbl_db_toplam_m2, text=v))
            except Exception as e: logger.debug("DB toplam m²: %s",e)
        threading.Thread(target=fetch,daemon=True).start()

    def _goster_renk_gecmis(self):
        if not hasattr(self, "lbl_renk_gecmis"): return
        renk = self.cmb_renk.get().strip() if hasattr(self, "cmb_renk") else ""
        mid  = self.current_musteri_id
        mad  = self.cmb_musteri.get().strip() if hasattr(self, "cmb_musteri") else ""
        if not renk or (not mid and not mad):
            self._safe_widget_config(self.lbl_renk_gecmis, text="", fg="#2c3e50")
            return

        # Mevcut siparişte bu rengin toplam m²'si
        siparis_renk_m2 = sum(
            r.get("m2", 0) for r in self.detay_rows
            if str(r.get("renk", "")).strip() == renk
        )

        def fetch():
            cur = None
            try:
                cur = self.db.get_sql_conn().cursor()
                sip_tarih_expr = (
                    "COALESCE("
                    "s.SIPARISTARIHI_Tarih, "
                    "TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL(s.SIPARISTARIHI,'') AS NVARCHAR(50)))), ''), 104), "
                    "TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL(s.SIPARISTARIHI,'') AS NVARCHAR(50)))), ''), 120)"
                    ")"
                )
                base = (
                    "FROM SIPAYRINTI d "
                    "INNER JOIN SIPARISLER s ON s.SIPARISNO=d.SIPARISNO "
                    "WHERE "
                )
                if mid and mad:
                    where = "(s.MUSTERI_ID=? OR s.MUSTERI=?) AND d.RENK=?"
                    params = (mid, mad, renk)
                elif mid:
                    where = "s.MUSTERI_ID=? AND d.RENK=?"
                    params = (mid, renk)
                else:
                    where = "s.MUSTERI=? AND d.RENK=?"
                    params = (mad, renk)

                cur.execute(
                    f"SELECT COALESCE(SUM(d.M2),0), MAX({sip_tarih_expr}) "
                    f"{base}{where}",
                    params
                )
                r = cur.fetchone()
                cur.execute(
                    f"""
                    SELECT TOP 2
                        s.SIPARISNO AS SIPNO,
                        COALESCE(SUM(d.M2),0) AS SIP_M2,
                        MAX({sip_tarih_expr}) AS SIP_TARIH
                    {base}{where}
                    GROUP BY s.SIPARISNO
                    ORDER BY
                        MAX({sip_tarih_expr}) DESC,
                        TRY_CAST(CAST(s.SIPARISNO AS NVARCHAR(50)) AS INT) DESC,
                        CAST(s.SIPARISNO AS NVARCHAR(50)) DESC
                    """,
                    params
                )
                son_rows = cur.fetchall()

                gecmis_m2  = float(r[0] or 0) if r else 0.0
                son_row = son_rows[0] if son_rows else None
                onceki_row = son_rows[1] if len(son_rows) > 1 else None
                son_sipno = str(son_row[0]).strip() if son_row and son_row[0] is not None else ""
                son_m2 = float(son_row[1] or 0) if son_row else 0.0
                son_tarih = son_row[2] if son_row and son_row[2] else (r[1] if r else None)
                onceki_sipno = str(onceki_row[0]).strip() if onceki_row and onceki_row[0] is not None else ""
                onceki_m2 = float(onceki_row[1] or 0) if onceki_row else 0.0
                onceki_tarih = onceki_row[2] if onceki_row else None

                def fmt(t):
                    if not t: return ""
                    if isinstance(t, datetime): return t.strftime("%d.%m.%Y")
                    s = str(t).strip()[:10]
                    try: return datetime.strptime(s, "%Y-%m-%d").strftime("%d.%m.%Y")
                    except Exception as e: logger.debug("Tarih format hatası: %s", e); return s

                rk = renk[:28]
                son_ek = ""
                if son_row and fmt(son_tarih):
                    son_no_ek = f" #{son_sipno}" if son_sipno else ""
                    son_ek = f"   │   en son{son_no_ek} {fmt(son_tarih)} / {format_number(son_m2)} m²"
                onceki_ek = ""
                if onceki_row and fmt(onceki_tarih):
                    onceki_no_ek = f" #{onceki_sipno}" if onceki_sipno else ""
                    onceki_ek = f"   │   önceki{onceki_no_ek} {fmt(onceki_tarih)} / {format_number(onceki_m2)} m²"

                if gecmis_m2 > 0:
                    metin = f"✔  {rk}   │   geçmiş: {format_number(gecmis_m2)} m²{son_ek}{onceki_ek}"
                    fg = "#27ae60"
                else:
                    metin = f"ℹ  {rk}: ilk sipariş"
                    fg = "#e67e22"

                # Mevcut siparişte 1 m² altı varsa uyarı ekle
                if siparis_renk_m2 > 0:
                    if siparis_renk_m2 < 0.5:
                        oran = 30
                        metin += f"   │   ⚠ {siparis_renk_m2:.4f} m² → +%{oran} fark"
                        fg = "#e74c3c"
                    elif siparis_renk_m2 < 1.0:
                        oran = 15
                        metin += f"   │   ⚠ {siparis_renk_m2:.4f} m² → +%{oran} fark"
                        fg = "#e67e22"

                self._safe_after(lambda v=metin, c=fg: self._safe_widget_config(self.lbl_renk_gecmis, text=v, fg=c))
            except Exception as e:
                logger.debug("Renk geçmişi: %s", e)
                self._safe_after(lambda: self._safe_widget_config(self.lbl_renk_gecmis, text="", fg="#2c3e50"))
            finally:
                if cur:
                    try:
                        cur.close()
                    except Exception:
                        pass
        threading.Thread(target=fetch, daemon=True).start()

    def _on_ozellik_changed(self, event=None):
        if not self.is_loading:
            self._hesapla_birim_fiyat()
            if self._is_edit_mode():
                self._guncelle_detay_live()


    def _mark_form_dirty(self, event=None):
        if self.is_loading:
            return
        self.degisiklik_var = True
        self.is_saved = False


    def _on_teslim_changed(self, event=None):
        self._sync_tree_siparis_meta()
        self._hesapla_toplamlar()
        self._mark_form_dirty()

    def _on_siparis_turu_changed(self, event=None):
        try:
            gun = ACIL_SIPARIS_GUN if _is_acil(self.cmb_siparis_turu.get()) else NORMAL_SIPARIS_GUN
            tdt = (datetime.now() + timedelta(days=gun)).strftime("%d.%m.%Y 18:00")
            self.ent_teslim_tarih.delete(0, tk.END)
            self.ent_teslim_tarih.insert(0, tdt)
        except Exception as e:
            logger.debug("Teslim tarihi güncellenemedi: %s", e)
        self._sync_tree_siparis_meta()
        self._hesapla_toplamlar()
        self._mark_form_dirty()

    def _sync_tree_siparis_meta(self):
        try:
            ts = self.cmb_teslim.get()
            st = self.cmb_siparis_turu.get()
            for item in self.tree.get_children():
                vals = list(self.tree.item(item, "values"))
                if len(vals) >= 13:
                    vals[11] = ts
                    vals[12] = st
                    self.tree.item(item, values=vals)
        except Exception as e:
            logger.debug("Tree sipariş meta güncelleme hatası: %s", e)

    # ============================================================
    # FİYAT HESAPLAMA
    # ============================================================
    def _hesapla_birim_fiyat(self):
        if self.fiyat_elle_degisti:
            return
        if not self.price_calculator:
            return
        try:
            m = self.cmb_model.get()
            r = self.cmb_renk.get()
            o = self.cmb_ozellik.get()
            if m and r:
                p = self.price_calculator.calculate_unit_price(m, r, o)
                self.ent_birim_fiyat.delete(0, tk.END)
                self.ent_birim_fiyat.insert(0, format_currency(p, no_symbol=True))
        except Exception:
            logger.exception("Birim fiyat hesaplama hatası")

    # ============================================================
    # M² HESAPLAMA
    # ============================================================
    def _on_dimension_change(self, event=None):
        self._hesapla_m2()
        if self._is_edit_mode():
            self._guncelle_detay_live()

    def _hesapla_m2(self):
        try:
            b = parse_tr_number(self.ent_boy.get())
            e = parse_tr_number(self.ent_en.get())
            adet = 0
            try:
                adet = int(self.ent_adet.get() or 0)
            except Exception as e:
                logger.debug("Adet parse hatası: %s", e)
            m2 = (b * e / 10000.0) * adet
            self.ent_m2.delete(0, tk.END)
            self.ent_m2.insert(0, f"{m2:.2f}".replace(".", ","))
        except Exception:
            pass

    # ============================================================
    # SATIR İŞLEMLERİ
    # ============================================================
    def _is_edit_mode(self) -> bool:
        try:
            return self.btn_ekle.cget("text").startswith("✓")
        except Exception as e:
            logger.debug("Edit mode kontrol hatası: %s", e)
            return False

    def _guncelle_detay_live(self):
        sel = self.tree.selection()
        if not sel or not self._is_edit_mode():
            return

        try:
            item_id = sel[0]
            vals = list(self.tree.item(item_id, "values"))

            boy = parse_tr_number(self.ent_boy.get())
            en = parse_tr_number(self.ent_en.get())
            try:
                adet = int(self.ent_adet.get() or 0)
            except Exception as e:
                logger.debug("Adet parse hatası (live): %s", e)
                adet = 0

            m2 = (boy * en / 10000.0) * adet
            birim_fiyat = parse_tr_number(self.ent_birim_fiyat.get())
            toplam = m2 * birim_fiyat

            self.ent_m2.delete(0, tk.END)
            self.ent_m2.insert(0, f"{m2:.2f}".replace(".", ","))

            vals[2] = self.cmb_model.get()
            vals[3] = self.cmb_renk.get()
            vals[4] = self.cmb_ozellik.get() or "-"
            vals[5] = f"{boy:.1f}"
            vals[6] = f"{en:.1f}"
            vals[7] = adet
            vals[8] = format_number(m2)
            vals[9] = format_number(birim_fiyat)
            vals[10] = format_number(toplam)
            vals[11] = self.cmb_teslim.get()
            vals[12] = self.cmb_siparis_turu.get()
            if hasattr(self, "ent_aciklama"):
                vals[13] = self.ent_aciklama.get()

            self.tree.item(item_id, values=vals)

            rid = int(vals[0])
            for r in self.detay_rows:
                if r["id"] == rid:
                    r.update({
                        "model": vals[2],
                        "renk": vals[3],
                        "ozellik": vals[4],
                        "boy": boy,
                        "en": en,
                        "adet": adet,
                        "m2": m2,
                        "birim_fiyat": birim_fiyat,
                        "toplam": toplam,
                        "teslim_sekli": vals[11],
                        "siparis_turu": vals[12],
                        "aciklama": vals[13] if len(vals) > 13 else ""
                    })
                    break

            self._hesapla_toplamlar()

        except Exception:
            pass

    def _ekle_detay(self):
        if not self.validator:
            return
        try:
            err = self.validator.validate_detay_fields(
                self.cmb_model.get(), self.cmb_renk.get(),
                self.ent_boy.get(), self.ent_en.get(),
                self.ent_adet.get(), self.ent_birim_fiyat.get()
            )
            if err:
                messagebox.showwarning("Eksik / Hatalı", "\n".join(err), parent=self)
                return

            boy = parse_tr_number(self.ent_boy.get())
            en = parse_tr_number(self.ent_en.get())
            adet = int(self.ent_adet.get())

            if not (MIN_BOY_MM <= boy <= MAX_BOY_MM):
                messagebox.showwarning("Ölçü Hatası", f"BOY {MIN_BOY_MM:.0f}-{MAX_BOY_MM:.0f} mm olmalı.", parent=self)
                return
            if not (MIN_EN_MM <= en <= MAX_EN_MM):
                messagebox.showwarning("Ölçü Hatası", f"EN {MIN_EN_MM:.0f}-{MAX_EN_MM:.0f} mm olmalı.", parent=self)
                return

            self.ent_boy.delete(0, tk.END)
            self.ent_boy.insert(0, f"{boy:.1f}".replace(".", ","))
            self.ent_en.delete(0, tk.END)
            self.ent_en.insert(0, f"{en:.1f}".replace(".", ","))

            m2 = (boy * en / 10000.0) * adet
            self.ent_m2.delete(0, tk.END)
            self.ent_m2.insert(0, f"{m2:.2f}".replace(".", ","))

            birim_fiyat = parse_tr_number(self.ent_birim_fiyat.get())
            toplam = m2 * birim_fiyat

            if self.fiyat_elle_degisti:
                _acv = self.ent_aciklama.get().strip() if hasattr(self, "ent_aciklama") else ""
                if len(_acv) < 5:
                    messagebox.showwarning("Açıklama Zorunlu","Birim fiyat değiştirildi.\n\nNeden değiştirdiğinizi açıklama alanına yazın (en az 5 karakter).",parent=self)
                    if hasattr(self, "ent_aciklama"): self.ent_aciklama.focus_set()
                    return

            v = {
                "model": self.cmb_model.get(),
                "renk": self.cmb_renk.get(),
                "ozellik": self.cmb_ozellik.get() or "-",
                "boy": boy,
                "en": en,
                "adet": adet,
                "m2": m2,
                "birim_fiyat": birim_fiyat,
                "toplam": toplam,
                "teslim_sekli": self.cmb_teslim.get(),
                "siparis_turu": self.cmb_siparis_turu.get(),
                "aciklama": self.ent_aciklama.get() if hasattr(self, "ent_aciklama") else ""
            }

            if self._try_merge_row(v):
                self._temizle_detay_girisi()
                self._hesapla_toplamlar()
                self._set_status("✓ Satır birleştirildi")
                return

            rid = len(self.detay_rows) + 1
            v["id"] = rid
            v["sipno"] = self.current_siparis_no

            tag = 'cift_satir' if len(self.tree.get_children()) % 2 == 0 else 'tek_satir'

            self.tree.insert("", "end", tags=(tag,), values=(
                rid, self.current_siparis_no, v["model"], v["renk"], v["ozellik"],
                f"{v['boy']:.1f}", f"{v['en']:.1f}", v["adet"],
                format_number(v['m2']), format_number(v['birim_fiyat']), format_number(v['toplam']),
                v["teslim_sekli"], v["siparis_turu"], v["aciklama"],
                self.ent_bid.get().strip() if hasattr(self, "ent_bid") else ""
            ))
            self.detay_rows.append(v)
            self._temizle_detay_girisi()
            self._hesapla_toplamlar()
            self._set_status("✓ Satır eklendi")
            self.degisiklik_var = True
            self.is_saved = False
        except Exception as e:
            logger.exception("Detay ekleme hatası")
            messagebox.showerror("Hata", f"Ekleme hatası:\n{e}")

    def _try_merge_row(self, nv: Dict[str, Any]) -> bool:
        for item_id in self.tree.get_children():
            vals = list(self.tree.item(item_id, "values"))
            try:
                mevcut_model = vals[2]
                mevcut_renk = vals[3]
                mevcut_boy = float(str(vals[5]).replace(",", "."))
                mevcut_en = float(str(vals[6]).replace(",", "."))
                mevcut_birim_fiyat = float(str(vals[9]).replace(",", "."))
            except Exception as e:
                logger.debug("Satır birleştirme parse hatası: %s", e)
                continue

            if mevcut_model != nv["model"] or mevcut_renk != nv["renk"]:
                continue
            if abs(mevcut_boy - nv["boy"]) > 0.01:
                continue
            if abs(mevcut_en - nv["en"]) > 0.01:
                continue
            if abs(mevcut_birim_fiyat - nv["birim_fiyat"]) > 0.01:
                continue

            yeni_adet = int(vals[7]) + nv["adet"]
            yeni_m2 = (nv["boy"] * nv["en"] / 10000.0) * yeni_adet
            yeni_toplam = yeni_m2 * nv["birim_fiyat"]

            vals[7] = yeni_adet
            vals[8] = format_number(yeni_m2)
            vals[10] = format_number(yeni_toplam)
            self.tree.item(item_id, values=vals)

            rid = int(vals[0])
            for r in self.detay_rows:
                if r["id"] == rid:
                    r.update({"adet": yeni_adet, "m2": yeni_m2, "toplam": yeni_toplam})
                    break
            return True
        return False

    def _duzenle_detay(self):
        sel = self.tree.selection()
        if not sel:
            return
        try:
            item_id = sel[0]
            self._yukle_tree_satir_ust_alana(item_id)
            self.btn_ekle.config(text="✓ GÜNCELLE", command=lambda iid=item_id: self._guncelle_detay(iid))
            self.btn_sil.config(state="normal")
        except Exception:
            logger.exception("Düzenleme yüklenemedi")

    def _yukle_tree_satir_ust_alana(self, item_id):
        try:
            vals = self.tree.item(item_id, "values")
            if not vals:
                return
            # Model - listede olmasa bile değeri göster
            model_val = vals[2] if len(vals) > 2 else ""
            mevcut_model = list(self.cmb_model["values"] or [])
            if model_val and model_val not in mevcut_model:
                self.cmb_model.configure(values=mevcut_model + [model_val])
            self.cmb_model.set(model_val)
            # Renk - listede olmasa bile değeri göster
            renk_val = vals[3] if len(vals) > 3 else ""
            mevcut_renk = list(self.cmb_renk["values"] or [])
            if renk_val and renk_val not in mevcut_renk:
                self.cmb_renk.configure(values=mevcut_renk + [renk_val])
            self.cmb_renk.set(renk_val)
            # Özellik — listede olmasa bile elle yazılmış değeri göster
            oz_val = vals[4] if len(vals) > 4 else "-"
            mevcut_vals = list(self.cmb_ozellik["values"] or [])
            if oz_val and oz_val not in mevcut_vals:
                self.cmb_ozellik.configure(values=mevcut_vals + [oz_val])
            self.cmb_ozellik.set(oz_val)
            self.ent_boy.delete(0, tk.END)
            self.ent_boy.insert(0, str(vals[5]).replace(".", ","))
            self.ent_en.delete(0, tk.END)
            self.ent_en.insert(0, str(vals[6]).replace(".", ","))
            self.ent_adet.delete(0, tk.END)
            self.ent_adet.insert(0, str(vals[7]))
            self.ent_m2.delete(0, tk.END)
            self.ent_m2.insert(0, str(vals[8]).replace(".", ","))
            self.ent_birim_fiyat.delete(0, tk.END)
            self.ent_birim_fiyat.insert(0, str(vals[9]).replace(".", ","))
            if len(vals) > 13 and hasattr(self, "ent_aciklama"):
                self.ent_aciklama.delete(0, tk.END)
                self.ent_aciklama.insert(0, vals[13])

            # Sipariş Türü ve Teslim Şekli - listede olmasa bile değeri göster
            if len(vals) > 11:
                teslim_val = vals[11]
                mevcut_teslim = list(self.cmb_teslim["values"] or [])
                if teslim_val and teslim_val not in mevcut_teslim:
                    self.cmb_teslim.configure(values=mevcut_teslim + [teslim_val])
                self.cmb_teslim.set(teslim_val)
            if len(vals) > 12:
                tur_val = vals[12]
                mevcut_tur = list(self.cmb_siparis_turu["values"] or [])
                if tur_val and tur_val not in mevcut_tur:
                    self.cmb_siparis_turu.configure(values=mevcut_tur + [tur_val])
                self.cmb_siparis_turu.set(tur_val)

            self.fiyat_elle_degisti = True

        except Exception:
            logger.exception("Üst alana yükleme hatası")

    def _guncelle_detay(self, item_id):
        self._temizle_detay_girisi()
        self._hesapla_toplamlar()
        self._set_status("✓ Satır güncellendi")
        self.degisiklik_var = True
        self.is_saved = False
        self.btn_ekle.config(text="➕ EKLE", command=self._ekle_detay)
        self.btn_sil.config(state="disabled")

    def _sil_detay(self):
        sel = self.tree.selection()
        if not sel:
            return
        if not messagebox.askyesno("Onay", "Seçili satır silinsin mi?", parent=self):
            return
        try:
            item_id = sel[0]
            rid = int(self.tree.item(item_id, "values")[0])
            self.tree.delete(item_id)
            self.detay_rows = [r for r in self.detay_rows if r["id"] != rid]
            self._temizle_detay_girisi()
            self._hesapla_toplamlar()
            self.degisiklik_var = True
            self.is_saved = False
        except Exception:
            logger.exception("Satır silme hatası")

    def _temizle_detay_girisi(self):
        self.ent_boy.delete(0, tk.END)
        self.ent_en.delete(0, tk.END)
        self.ent_adet.delete(0, tk.END)
        self.ent_m2.delete(0, tk.END)
        if self.cmb_ozellik["values"]:
            self.cmb_ozellik.set("-")
        self.fiyat_elle_degisti = False

        if self.form_locked:
            self.btn_ekle.config(state="disabled")
            self.btn_duzenle.config(state="disabled")
        else:
            self.btn_ekle.config(text="➕ EKLE", state="normal", command=self._ekle_detay)
            self.btn_duzenle.config(state="disabled")
        self.btn_sil.config(state="disabled")

    def _on_tree_select(self, event=None):
        sel = self.tree.selection()
        if not sel:
            self.btn_duzenle.config(state="disabled")
            self.btn_sil.config(state="disabled")
            return
        if not self.form_locked:
            self.btn_duzenle.config(state="normal")
            self.btn_sil.config(state="normal")
        else:
            self.btn_duzenle.config(state="disabled")
            self.btn_sil.config(state="disabled")
        self._yukle_tree_satir_ust_alana(sel[0])

    def _on_tree_double_click(self, event=None):
        # Event'ten tıklanan satırı al (selection henüz güncellenmemiş olabilir)
        if event:
            item_id = self.tree.identify_row(event.y)
        else:
            sel = self.tree.selection()
            item_id = sel[0] if sel else None

        if not item_id:
            return

        # Seçimi güncelle
        self.tree.selection_set(item_id)
        self.tree.focus(item_id)

        if self.form_locked:
            self._yukle_tree_satir_ust_alana(item_id)
        else:
            self._duzenle_detay()

    # ============================================================
    # TOPLAM HESAPLAMALAR
    # ============================================================
    def _hesapla_toplamlar(self, event=None):
        try:
            toplam_m2 = sum(r["m2"] for r in self.detay_rows)
            toplam_adet = sum(r["adet"] for r in self.detay_rows)
            kapak_toplam = sum(r["toplam"] for r in self.detay_rows)

            m2_kapak_sayi = toplam_adet / toplam_m2 if toplam_m2 > 0 else 0
            acil_fiyat = self._calc_extra("acil", toplam_m2, kapak_toplam)
            kargo_fiyat = self._calc_extra("kargo", toplam_m2, kapak_toplam)
            kapak_farki = self._calc_extra("kapak_fark", m2_kapak_sayi, kapak_toplam)

            if 0 < toplam_m2 < 0.5:
                kapak_farki += kapak_toplam * 0.30
            elif 0.5 <= toplam_m2 < 1.0:
                kapak_farki += kapak_toplam * 0.15

            genel_toplam = kapak_toplam + acil_fiyat + kargo_fiyat + kapak_farki

            isk_tl = 0.0
            if self.auto_discount_by_customer:
                isk_tl = genel_toplam * (BAYI_ISKONTO_PCT / 100.0)
                self.ent_iskonto.delete(0, tk.END)
                self.ent_iskonto.insert(0, format_currency(isk_tl, no_symbol=True))
            elif self.current_manual_discount_pct > 0:
                isk_tl = genel_toplam * (self.current_manual_discount_pct / 100.0)
                self.ent_iskonto.delete(0, tk.END)
                self.ent_iskonto.insert(0, format_currency(isk_tl, no_symbol=True))
            else:
                try:
                    isk_tl = parse_tr_number(self.ent_iskonto.get())
                except Exception as e:
                    logger.debug("İskonto parse hatası: %s", e)
                    isk_tl = 0.0

            isk_tl = max(0.0, min(isk_tl, genel_toplam))
            ara_toplam = genel_toplam - isk_tl
            dds = ara_toplam * DEFAULT_KDV_ORAN
            dds_dahil = ara_toplam + dds

            self.lbl_toplam_m2.config(text=format_number(toplam_m2))
            self.lbl_kapak_adet.config(text=str(toplam_adet))
            self.lbl_m2_kapak_sayi.config(text=format_number(m2_kapak_sayi))
            self.lbl_kapak_toplam.config(text=format_currency(kapak_toplam))
            self.lbl_acil_fiyat.config(text=format_currency(acil_fiyat))
            self.lbl_kargo_fiyat.config(text=format_currency(kargo_fiyat))
            self.lbl_m2_kapak_farki.config(text=format_currency(kapak_farki))
            self.lbl_genel_toplam.config(text=format_currency(genel_toplam))
            self.lbl_ara_toplam.config(text=format_currency(ara_toplam))
            self.lbl_dds.config(text=format_currency(dds))
            self.lbl_dds_dahil_toplam.config(text=format_currency(dds_dahil))

            # Renk geçmişi etiketini güncelle — m² değişince 1m² altı uyarısı değişebilir
            self._goster_renk_gecmis()
        except Exception:
            logger.exception("Toplam hesaplama hatası")

    def _load_ayar_cache(self):
        """AYAR tablosunu önbelleğe al — SQL Server."""
        try:
            conn = self.db.sql_conn
            cur  = conn.cursor()
            cur.execute("SELECT TOP 1 * FROM AYAR")
            cols = [d[0].lower() for d in cur.description]
            row  = cur.fetchone()
            cur.close()
            if not row:
                self.ayar_cache = {}
                return
            row_dict = dict(zip(cols, row))
            def fv(k):
                v = row_dict.get(k)
                return float(v) if v is not None else 0.0
            self.ayar_cache = {
                "acil":  [fv("acil0_05"), fv("acil05_1"), fv("acil1_2"), fv("acil2_")],
                "kargo": [fv("kargo0_05"), fv("kargo05_090"), fv("kargo1_")],
                "kapak": [fv("kapak5_10"), fv("kapak10_15"), fv("kapak15_20"),
                          fv("kapak20_30"), fv("kapak30_")],
            }
            self._cache_set("ayar", dict(self.ayar_cache))
            logger.debug("AYAR önbelleği yüklendi: acil=%s kargo=%s kapak=%s",
                        self.ayar_cache["acil"],
                        self.ayar_cache["kargo"],
                        self.ayar_cache["kapak"])
        except Exception as e:
            logger.warning("AYAR önbelleği yüklenemedi: %s", e)
            self.ayar_cache = {}

    def reload_ayar_cache(self):
        self._load_ayar_cache()

    def _calc_extra(self, tip: str, val: float, base: float) -> float:
        """Acil, kargo ve kapak farkı — AYAR önbelleğinden hesapla."""
        try:
            if not hasattr(self, "ayar_cache") or not self.ayar_cache:
                self._load_ayar_cache()

            cache = getattr(self, "ayar_cache", {})

            if tip == "acil":
                sip_turu = (self.cmb_siparis_turu.get() or "").lower()
                sip_turu = sip_turu.replace("ı","i").replace("ğ","g").replace("ü","u").replace("ş","s").replace("ö","o").replace("ç","c")
                if "acil" not in sip_turu:
                    return 0.0
                vals_list = cache.get("acil", [])
                if not vals_list:
                    return 0.0
                if val <= 0.5:   p = vals_list[0]
                elif val <= 1.0: p = vals_list[1] if len(vals_list) > 1 else vals_list[0]
                elif val <= 2.0: p = vals_list[2] if len(vals_list) > 2 else vals_list[-1]
                else:            p = vals_list[3] if len(vals_list) > 3 else vals_list[-1]
                return base * p / 100.0

            if tip == "kargo":
                teslim = (self.cmb_teslim.get() or "").strip().upper()
                if "KARGO" not in teslim:
                    return 0.0
                kargo_vals = cache.get("kargo", [])
                if not kargo_vals:
                    return 0.0
                if val <= 0.5:   return kargo_vals[0]
                elif val <= 0.9: return kargo_vals[1] if len(kargo_vals) > 1 else kargo_vals[0]
                else:            return val * (kargo_vals[2] if len(kargo_vals) > 2 else kargo_vals[-1])

            if tip == "kapak_fark":
                if val <= 5:
                    return 0.0
                kp_vals = cache.get("kapak", [])
                if not kp_vals:
                    return 0.0
                thresholds = [10, 15, 20, 30]
                oran = kp_vals[-1] if kp_vals else 0.0
                for i, thr in enumerate(thresholds):
                    if val <= thr and i < len(kp_vals):
                        oran = kp_vals[i]
                        break
                return base * oran / 100.0

        except Exception as e:
            logger.exception("_calc_extra hatası (tip=%s): %s", tip, e)
        return 0.0

    # ============================================================
    # İSKONTO YÖNETİMİ
    # ============================================================
    def _on_iskonto_changed(self, e=None):
        if self.is_loading or getattr(self, "updating_discount", False):
            return
        self.auto_discount_by_customer = False
        self.current_manual_discount_pct = 0.0
        self.btn_bayi_iskonto.config(text=f"Bayi İskontosu (%{BAYI_ISKONTO_PCT})", bg="#95a5a6")
        self._hesapla_toplamlar()
        self.degisiklik_var = True
        self.is_saved = False

    def _bayi_iskonto_uygula(self):
        self.auto_discount_by_customer = False
        self.current_manual_discount_pct = BAYI_ISKONTO_PCT
        self.btn_bayi_iskonto.config(text=f"✓ Bayi İskontosu (%{BAYI_ISKONTO_PCT})", bg="#27ae60")
        self._blink_button(self.btn_bayi_iskonto)
        self._hesapla_toplamlar()
        self.degisiklik_var = True
        self.is_saved = False
        self._set_status(f"✓ %{BAYI_ISKONTO_PCT} bayi iskontosu uygulandı")

    def _manuel_iskonto_uygula(self):
        s = simpledialog.askstring("İskonto", "Oran girin (0-100):", parent=self)
        if s:
            try:
                v = parse_tr_number(s)
                if 0 <= v <= 100:
                    self.auto_discount_by_customer = False
                    self.current_manual_discount_pct = v
                    self.btn_bayi_iskonto.config(text=f"Bayi İskontosu (%{BAYI_ISKONTO_PCT})", bg="#95a5a6")
                    self._hesapla_toplamlar()
                    self.degisiklik_var = True
                    self.is_saved = False
                    self._set_status(f"✓ %{v:.2f} manuel iskonto uygulandı")
            except Exception as e:
                logger.debug("Manuel iskonto uygulama hatası: %s", e)

    def _iskonto_iptal(self):
        self.auto_discount_by_customer = False
        self.current_manual_discount_pct = 0.0
        self.updating_discount = True
        self.ent_iskonto.delete(0, tk.END)
        self.ent_iskonto.insert(0, "0,00")
        self.updating_discount = False
        self.btn_bayi_iskonto.config(text=f"Bayi İskontosu (%{BAYI_ISKONTO_PCT})", bg="#95a5a6")
        self._hesapla_toplamlar()
        self.degisiklik_var = True
        self.is_saved = False
        self._set_status("İskonto temizlendi")

    # ============================================================
    # KAYDETME İŞLEMLERİ
    # ============================================================
    def _kaydet(self):
        if self.is_saving:
            return

        musteri_id, musteri_ad = self._resolve_current_musteri(refresh_ui=True)
        if not musteri_id:
            messagebox.showwarning("Eksik", "Müşteri seçmeniz gerekiyor.", parent=self)
            return
        if not self.detay_rows:
            messagebox.showwarning("Eksik", "En az bir ürün ekleyin.", parent=self)
            return

        sip_tarih = self.ent_sip_tarih.get()
        tes_tarih = self.ent_teslim_tarih.get()
        if not tes_tarih:
            gun = ACIL_SIPARIS_GUN if _is_acil(self.cmb_siparis_turu.get()) else NORMAL_SIPARIS_GUN
            tes_tarih = (datetime.now() + timedelta(days=gun)).strftime("%d.%m.%Y 18:00")
            self.ent_teslim_tarih.delete(0, tk.END)
            self.ent_teslim_tarih.insert(0, tes_tarih)

        try:
            g_isk_tl = parse_tr_number(self.ent_iskonto.get())
        except Exception as e:
            logger.debug("İskonto parse hatası (kaydet): %s", e)
            g_isk_tl = 0.0
        try:
            adres = self.txt_adres.get("1.0", tk.END).strip()
        except Exception as e:
            logger.debug("Adres okuma hatası: %s", e)
            adres = ""
        aciklama = self.ent_aciklama.get() if hasattr(self, "ent_aciklama") else ""
        bid = self.ent_bid.get() if hasattr(self, "ent_bid") else ""

        payload = {
            "musteri_id": musteri_id,
            "musteri_ad": musteri_ad or self.cmb_musteri.get(),
            "siparis_turu": self.cmb_siparis_turu.get(),
            "teslim_sekli": self.cmb_teslim.get(),
            "tel": self.ent_telefon.get(),
            "eposta": self.ent_eposta.get(),
            "adres": adres,
            "aciklama": aciklama,
            "bid": bid,
            "sip_tarih": sip_tarih,
            "tes_tarih": tes_tarih,
            "global_iskonto_tl": g_isk_tl,
            "rows": list(self.detay_rows),
            "current_sip_no": self.current_siparis_no
        }
        self.is_saving = True
        self._set_status("💾 Kaydediliyor...")
        threading.Thread(target=self._save_thread_target, args=(payload,), daemon=True).start()

    def _save_thread_target(self, payload):
        try:
            ok = self._save_to_database_safe(payload)
            if ok:
                self._safe_after(self._on_save_success)
            else:
                self._safe_after(self._on_save_failure)
        except Exception as e:
            logger.exception("Kaydetme hatası")
            self._safe_after(lambda err=e: messagebox.showerror("Hata", f"Kaydetme hatası:\n{err}"))
        finally:
            self.is_saving = False

    def _to_dt(self, s):
        if not s:
            return None
        for fmt in ("%d.%m.%Y %H:%M", "%d.%m.%Y"):
            try:
                return datetime.strptime(str(s).strip()[:len(fmt)], fmt)
            except Exception:
                pass
        return None

    def _save_to_database_safe(self, data) -> bool:
        cursor = None
        try:
            conn = self.db.get_sql_conn()
            cursor = conn.cursor()
            groups = defaultdict(list)
            for r in data["rows"]:
                key = (r.get("renk") or "").strip()
                groups[key].append(r)

            self.last_saved_siparis_nos.clear()
            genel_kapak_top = sum(r.get("toplam", 0) for r in data["rows"]) or 1.0
            first_group = True

            for renk_key, rows in groups.items():
                if first_group:
                    sip_no = data["current_sip_no"]
                    if not sip_no:
                        sip_no = self._get_next_siparis_no_db(cursor)
                    first_group = False
                else:
                    sip_no = self._get_next_siparis_no_db(cursor)

                t_m2 = sum(r["m2"] for r in rows)
                t_adet = sum(r["adet"] for r in rows)
                t_fiyat = sum(r["toplam"] for r in rows)
                m2_kapak_sayi = t_adet / t_m2 if t_m2 > 0 else 0

                acil = 0.0
                kargo = 0.0
                kf = 0.0

                if _is_acil(data["siparis_turu"]):
                    cursor.execute(
                        "SELECT TOP 1 acil0_05, acil05_1, acil1_2, acil2_ FROM AYAR "
                        "WHERE SIPARISTURU = ?", (data["siparis_turu"],)
                    )
                    rr = cursor.fetchone()
                    if not rr:
                        cursor.execute("SELECT TOP 1 acil0_05, acil05_1, acil1_2, acil2_ FROM AYAR")
                        rr = cursor.fetchone()
                    if rr:
                        p0 = float(rr[0]) if rr[0] is not None else 0.0
                        p1 = float(rr[1]) if rr[1] is not None else 0.0
                        p2 = float(rr[2]) if rr[2] is not None else 0.0
                        p3 = float(rr[3]) if rr[3] is not None else 0.0
                        if t_m2 <= 0.5:
                            p = p0
                        elif t_m2 <= 1:
                            p = p1
                        elif t_m2 <= 2:
                            p = p2
                        else:
                            p = p3
                        acil = t_fiyat * p / 100.0

                if "KARGO" in (data["teslim_sekli"] or "").upper():
                    cursor.execute("SELECT TOP 1 kargo0_05, kargo05_090, kargo1_ FROM AYAR WHERE TESLIMSEKLI=?",
                                   (data["teslim_sekli"],))
                    rr = cursor.fetchone()
                    if rr:
                        k0 = float(rr[0]) if rr[0] is not None else 0.0
                        k1 = float(rr[1]) if rr[1] is not None else 0.0
                        k2 = float(rr[2]) if rr[2] is not None else 0.0
                        if t_m2 <= 0.5:
                            kargo = k0
                        elif t_m2 <= 0.9:
                            kargo = k1
                        else:
                            kargo = t_m2 * k2

                if m2_kapak_sayi > 5:
                    cursor.execute("SELECT TOP 1 kapak5_10, kapak10_15, kapak15_20, kapak20_30, kapak30_ FROM AYAR")
                    rr = cursor.fetchone()
                    if rr:
                        kp0 = float(rr[0]) if rr[0] is not None else 0.0
                        kp1 = float(rr[1]) if rr[1] is not None else 0.0
                        kp2 = float(rr[2]) if rr[2] is not None else 0.0
                        kp3 = float(rr[3]) if rr[3] is not None else 0.0
                        kp4 = float(rr[4]) if rr[4] is not None else 0.0
                        if m2_kapak_sayi <= 10:
                            oran = kp0
                        elif m2_kapak_sayi <= 15:
                            oran = kp1
                        elif m2_kapak_sayi <= 20:
                            oran = kp2
                        elif m2_kapak_sayi <= 30:
                            oran = kp3
                        else:
                            oran = kp4
                        kf = t_fiyat * oran / 100.0

                if 0 < t_m2 < 0.5:
                    kf += t_fiyat * 0.30
                elif 0.5 <= t_m2 < 1.0:
                    kf += t_fiyat * 0.15

                top_f = t_fiyat + acil + kargo + kf
                g_isk_tl = data["global_iskonto_tl"]
                i_tl = round(g_isk_tl * (t_fiyat / genel_kapak_top), 2) if g_isk_tl > 0 else 0.0
                i_pct = (i_tl / top_f * 100) if top_f > 0 else 0.0
                ara = top_f - i_tl
                dds = ara * DEFAULT_KDV_ORAN
                dds_top = ara + dds

                modeller = ", ".join(sorted(set((r.get("model") or "") for r in rows)))
                renkler = ", ".join(sorted(set((r.get("renk") or "") for r in rows)))

                cursor.execute("SELECT COUNT(*) FROM SIPARISLER WHERE SIPARISNO = ?", (sip_no,))
                exists = cursor.fetchone()[0] > 0

                if exists:
                    sip_dt = self._to_dt(data["sip_tarih"])
                    tes_dt = self._to_dt(data["tes_tarih"])

                    cursor.execute("""
                        UPDATE SIPARISLER SET
                            MUSTERI_ID=?, MUSTERI=?, MODEL=?, RENK=?,
                            SIPARISTARIHI=?, TESLIMTARIHI=?,
                            SIPARISTARIHI_Tarih=?, TESLIMTARIHI_Tarih=?,
                            SIPARISTURU=?, TESLIMSEKLI=?,
                            ADET=?, M2=?, TOPLAMM2=?, KAPAKADET=?, M2KAPAKSAYISI=?,
                            KAPAKTOPLAMI=?, ACILFIYATI=?, KARGOFIYATI=?, M2KAPAKFARKI=?,
                            TOPFIYAT=?, ISKONTO=?, ISKONTOTL=?, ISKONTO_PCT=?, ISKONTO_TL=?,
                            ARATOPLAM=?, KDV=?, DDS=?, DDSDAHILTOPLAM=?, ACIKLAMA=?, BID=?,
                            TELEFON=?, Eposta=?, ADRES=?,
                            MTUL=?, BANTFIYATI=?
                        WHERE SIPARISNO=?
                    """, (
                        data["musteri_id"], data["musteri_ad"],
                        modeller[:255], renkler[:255],
                        data["sip_tarih"], data["tes_tarih"],
                        sip_dt, tes_dt,
                        data["siparis_turu"], data["teslim_sekli"],
                        t_adet, t_m2, t_m2, t_adet, m2_kapak_sayi,
                        t_fiyat, acil, kargo, kf, top_f,
                        i_pct, i_tl, i_pct, i_tl,
                        ara, dds, dds, dds_top,
                        data["aciklama"], data["bid"],
                        data.get("tel",""), data.get("eposta",""), data.get("adres",""),
                        m2_kapak_sayi, kargo,
                        sip_no
                    ))
                    cursor.execute("DELETE FROM SIPAYRINTI WHERE SIPARISNO = ?", (sip_no,))
                else:
                    sip_dt = self._to_dt(data["sip_tarih"])
                    tes_dt = self._to_dt(data["tes_tarih"])

                    cols = [
                        "SIPARISNO", "MUSTERI_ID", "MUSTERI", "MODEL", "RENK",
                        "SIPARISTARIHI", "TESLIMTARIHI",
                        "SIPARISTARIHI_Tarih", "TESLIMTARIHI_Tarih",
                        "SIPARISTURU", "TESLIMSEKLI",
                        "ADET", "M2", "TOPLAMM2", "KAPAKADET", "M2KAPAKSAYISI",
                        "KAPAKTOPLAMI", "ACILFIYATI", "KARGOFIYATI", "M2KAPAKFARKI",
                        "TOPFIYAT", "ISKONTO", "ISKONTOTL", "ISKONTO_PCT", "ISKONTO_TL",
                        "ARATOPLAM", "KDV", "DDS", "DDSDAHILTOPLAM", "ACIKLAMA", "BID",
                        "TELEFON", "Eposta", "ADRES",
                        "MTUL", "BANTFIYATI"
                    ]
                    vals = [
                        sip_no, data["musteri_id"], data["musteri_ad"],
                        modeller[:255], renkler[:255],
                        data["sip_tarih"], data["tes_tarih"],
                        sip_dt, tes_dt,
                        data["siparis_turu"], data["teslim_sekli"],
                        t_adet, t_m2, t_m2, t_adet, m2_kapak_sayi,
                        t_fiyat, acil, kargo, kf, top_f,
                        i_pct, i_tl, i_pct, i_tl,
                        ara, dds, dds, dds_top,
                        data["aciklama"], data["bid"],
                        data.get("tel",""), data.get("eposta",""), data.get("adres",""),
                        m2_kapak_sayi, kargo
                    ]
                    placeholders = ",".join("?" * len(vals))
                    sql = f"INSERT INTO SIPARISLER ({','.join(cols)}) VALUES ({placeholders})"
                    cursor.execute(sql, vals)

                for r in rows:
                    cursor.execute("""
                        INSERT INTO SIPAYRINTI
                        (SIPARISNO, MODEL, OZELLIK, RENK, BOY, EN, ADET, M2, M2FIYATI, TUTARI)
                        VALUES (?,?,?,?,?,?,?,?,?,?)
                    """, (sip_no, r["model"], r["ozellik"], r["renk"],
                          r["boy"], r["en"], r["adet"], r["m2"],
                          r["birim_fiyat"], r["toplam"]))
                self.last_saved_siparis_nos.append(sip_no)

            self.db.get_sql_conn().commit()
            try:
                if self.user_tracker:
                    self.user_tracker.write_user_to_orders(self, self.last_saved_siparis_nos, approved=False)
            except Exception as _ue:
                logger.debug("Kaydedilen siparişe kullanıcı bilgisi yazılamadı: %s", _ue)
            return True
        except Exception as _save_err:
            logger.exception("DB Save Error: %s", _save_err)
            try:
                conn.rollback()
            except Exception as e:
                logger.debug("Rollback hatası: %s", e)
            raise
        finally:
            if cursor is not None:
                try:
                    cursor.close()
                except Exception:
                    pass

    def _on_save_success(self):
        self.is_saved = True
        self.degisiklik_var = False
        if self.last_saved_siparis_nos:
            self.current_siparis_no = self.last_saved_siparis_nos[-1]
            self.lbl_siparis_no.config(text=self.current_siparis_no)
        msg = "Başarıyla kaydedildi.\nSipariş Numaraları: " + ", ".join(self.last_saved_siparis_nos)
        messagebox.showinfo("Başarılı", msg, parent=self)
        if messagebox.askyesno("Devam", "Yeni sipariş açılsın mı?", parent=self):
            self._temizle_form()
            self._generate_siparis_no_ui()
        else:
            self.destroy()

    def _on_save_failure(self):
        self._set_status("❌ Kaydedilemedi")
        messagebox.showerror("Hata", "Sipariş kaydedilemedi.", parent=self)

    # ============================================================
    # SİPARİŞ ONAYLAMA (rowcount kontrollü, düzgün girintili)
    # ============================================================
    def _siparis_onayla(self):
        if not self.current_siparis_no:
            try:
                self._generate_siparis_no_ui()
            except Exception:
                pass
        if not self.current_siparis_no:
            messagebox.showwarning("Uyarı", "Sipariş numarası oluşturulamadı.", parent=self)
            return

        musteri_id, _musteri_ad = self._resolve_current_musteri(refresh_ui=True)
        if not musteri_id:
            messagebox.showwarning("Eksik", "Müşteri seçmeniz gerekiyor.", parent=self)
            return

        if not self.detay_rows:
            messagebox.showwarning("Uyarı", "Onaylanacak ürün satırı yok.", parent=self)
            return

        sip_turu = self.cmb_siparis_turu.get().strip()
        teslim_sekli = self.cmb_teslim.get().strip()
        if not sip_turu or not teslim_sekli:
            messagebox.showwarning(
                "Eksik Bilgi",
                "Sipariş türü ve teslim şekli boş olamaz. Lütfen doldurun.",
                parent=self
            )
            return

        if not self.is_saved:
            cevap = messagebox.askyesno(
                "Kaydedilmemiş Değişiklik",
                "Sipariş henüz kaydedilmemiş.\n\n"
                "Onaylamadan önce otomatik olarak kaydedilsin mi?",
                parent=self
            )
            if not cevap:
                return
            self._kaydet_ve_sonra_onayla()
            return

        if not messagebox.askyesno(
            "Onay",
            f"{self.current_siparis_no} nolu siparişi onaylamak istiyor musunuz?",
            parent=self
        ):
            return
        self._do_onayla()

    def _kaydet_ve_sonra_onayla(self):
        if self.is_saving:
            return

        musteri_id, musteri_ad = self._resolve_current_musteri(refresh_ui=True)
        if not musteri_id:
            messagebox.showwarning("Eksik", "Müşteri seçmeniz gerekiyor.", parent=self)
            return

        sip_tarih = self.ent_sip_tarih.get()
        tes_tarih = self.ent_teslim_tarih.get()
        if not tes_tarih:
            gun = ACIL_SIPARIS_GUN if _is_acil(self.cmb_siparis_turu.get()) else NORMAL_SIPARIS_GUN
            tes_tarih = (datetime.now() + timedelta(days=gun)).strftime("%d.%m.%Y 18:00")
            self.ent_teslim_tarih.delete(0, tk.END)
            self.ent_teslim_tarih.insert(0, tes_tarih)

        try:
            g_isk_tl = parse_tr_number(self.ent_iskonto.get())
        except Exception:
            g_isk_tl = 0.0
        try:
            adres = self.txt_adres.get("1.0", tk.END).strip()
        except Exception:
            adres = ""
        aciklama = self.ent_aciklama.get() if hasattr(self, "ent_aciklama") else ""
        bid = self.ent_bid.get() if hasattr(self, "ent_bid") else ""

        payload = {
            "musteri_id": musteri_id,
            "musteri_ad": musteri_ad or self.cmb_musteri.get(),
            "siparis_turu": self.cmb_siparis_turu.get(),
            "teslim_sekli": self.cmb_teslim.get(),
            "tel": self.ent_telefon.get(),
            "eposta": self.ent_eposta.get(),
            "adres": adres,
            "aciklama": aciklama,
            "bid": bid,
            "sip_tarih": sip_tarih,
            "tes_tarih": tes_tarih,
            "global_iskonto_tl": g_isk_tl,
            "rows": list(self.detay_rows),
            "current_sip_no": self.current_siparis_no
        }
        self.is_saving = True
        self._set_status("💾 Kaydediliyor (onay öncesi)...")

        def _thread_save_then_approve():
            try:
                ok = self._save_to_database_safe(payload)
                if ok:
                    self._safe_after(self._on_save_success_then_approve)
                else:
                    self._safe_after(self._on_save_failure)
            except Exception as e:
                logger.exception("Kaydet-sonra-onayla hatası")
                self._safe_after(lambda err=e: messagebox.showerror("Hata", f"Kaydetme hatası:\n{err}"))
            finally:
                self.is_saving = False

        threading.Thread(target=_thread_save_then_approve, daemon=True).start()

    def _on_save_success_then_approve(self):
        self.is_saved = True
        self.degisiklik_var = False
        if self.last_saved_siparis_nos:
            self.current_siparis_no = self.last_saved_siparis_nos[-1]
            self.lbl_siparis_no.config(text=self.current_siparis_no)
        self._set_status("✓ Kaydedildi — otomatik onaylanıyor")
        self._do_onayla()

    def _do_onayla(self):
        cur = None
        result = {"already_done": False, "stock_deducted": [], "errors": []}
        try:
            conn = self.db.get_sql_conn()
            cur  = conn.cursor()
            odt  = datetime.now()
            gun  = ACIL_SIPARIS_GUN if _is_acil(self.cmb_siparis_turu.get()) else NORMAL_SIPARIS_GUN
            tdt  = odt + timedelta(days=gun)

            tes_tarih_display  = tdt.strftime("%d.%m.%Y %H:%M")
            onay_tarih_display = odt.strftime("%d.%m.%Y %H:%M")
            tes_tarih_str = tdt.strftime("%d.%m.%Y %H:%M")

            cur.execute("""
                UPDATE SIPARISLER
                SET ONAY               = ?,
                    ONAYTARIHI         = ?,
                    ONAY_DT            = ?,
                    TESLIMTARIHI       = ?,
                    TESLIMTARIHI_Tarih = ?,
                    SIPARISTURU        = ?,
                    TESLIMSEKLI        = ?
                WHERE SIPARISNO = ?
            """, (
                "ONAYLANDI",
                odt, odt,
                tes_tarih_str, tdt,
                self.cmb_siparis_turu.get().strip(),
                    self.cmb_teslim.get().strip(),
                    self.current_siparis_no
            ))

            if cur.rowcount == 0:
                logger.warning("Güncellenecek sipariş bulunamadı: %s", self.current_siparis_no)
                messagebox.showerror(
                    "Hata",
                    f"Sipariş numarası {self.current_siparis_no} tabloda bulunamadı.\n"
                    "Lütfen siparişin kaydedildiğinden emin olun.",
                    parent=self
                )
                return
            logger.info("Onay güncelleme başarılı: %d satır etkilendi.", cur.rowcount)
            conn.commit()

            # ── Ek ücretleri yeniden hesapla ve DB'ye yaz ────────
            try:
                _t_m2   = sum(r.get("m2", 0)     for r in self.detay_rows)
                _t_adet = sum(r.get("adet", 0)   for r in self.detay_rows)
                _t_fiy  = sum(r.get("toplam", 0) for r in self.detay_rows)
                _m2_ks  = _t_adet / _t_m2 if _t_m2 > 0 else 0
                _acil_v  = self._calc_extra("acil",       _t_m2, _t_fiy)
                _kargo_v = self._calc_extra("kargo",      _t_m2, _t_fiy)
                _kf_v    = self._calc_extra("kapak_fark", _m2_ks, _t_fiy)
                cur.execute(
                    "UPDATE SIPARISLER SET ACILFIYATI=?, KARGOFIYATI=?, M2KAPAKFARKI=? WHERE SIPARISNO=?",
                    (_acil_v, _kargo_v, _kf_v, self.current_siparis_no)
                )
                conn.commit()
                logger.info("Ek ucretler guncellendi: acil=%.2f kargo=%.2f kf=%.2f",
                            _acil_v, _kargo_v, _kf_v)
            except Exception as _eu:
                logger.warning("Ek ucret guncelleme hatasi: %s", _eu)

            self.ent_teslim_tarih.config(state="normal")
            self.ent_teslim_tarih.delete(0, tk.END)
            self.ent_teslim_tarih.insert(0, tes_tarih_display)

            if hasattr(self, "ent_onay_tarih"):
                self.ent_onay_tarih.config(state="normal")
                self.ent_onay_tarih.delete(0, tk.END)
                self.ent_onay_tarih.insert(0, onay_tarih_display)
                self.ent_onay_tarih.config(state="readonly")

            if self.order_status_mgr:
                try:
                    result = self.order_status_mgr.process_on_approval(
                        self.current_siparis_no
                    )
                    if result.get("already_done"):
                        logger.info("Stok/aşama işlemleri daha önce yapılmıştı, atlandı (%s).",
                                    self.current_siparis_no)
                    else:
                        for urun, miktar in result.get("stock_deducted", []):
                            logger.info("  Stok düşüldü: %s → %.4f", urun, miktar)
                    if result.get("errors"):
                        messagebox.showwarning(
                            "Stok / Aşama Uyarısı",
                            "Onay kaydedildi, ancak bazı işlemler tamamlanamadı:\n\n"
                            + "\n".join(result["errors"]),
                            parent=self,
                        )
                except Exception as osm_err:
                    logger.exception("OrderStatusManager hatası (sipariş=%s)", self.current_siparis_no)
                    messagebox.showwarning(
                        "Stok Uyarısı",
                        f"Onay kaydedildi, ancak stok/aşama güncellemesi başarısız oldu:\n{osm_err}",
                        parent=self,
                    )

            try:
                self._guncelle_firebird_satis_kaydi(odt)
            except Exception as fb_err:
                logger.exception("Firebird satış kaydı hatası")
                messagebox.showwarning("Firebird Uyarısı",
                    f"Sipariş onaylandı ancak Firebird satış kaydı oluşturulamadı:\n{fb_err}", parent=self)

            self.apply_onay_lock("ONAYLANDI")
            self.lbl_onay_bilgi.config(text=f"✓ Onay: {onay_tarih_display}")

            try:
                if self.ozet_form and self.ozet_form.winfo_exists():
                    if hasattr(self.ozet_form, "update_siparis_onay"):
                        self.ozet_form.update_siparis_onay(
                            self.current_siparis_no, odt
                        )
                    elif hasattr(self.ozet_form, "_load_data_async"):
                        self.ozet_form._load_data_async()
            except Exception as ref_err:
                logger.debug("Özet form güncellenemedi: %s", ref_err)

            # Özet mesaj
            try:
                _top_m2   = sum(r.get("m2", 0)    for r in self.detay_rows)
                _top_adet = sum(r.get("adet", 0)  for r in self.detay_rows)
                _kap_top  = sum(r.get("toplam", 0) for r in self.detay_rows)
                _m2_kap   = _top_adet / _top_m2 if _top_m2 > 0 else 0
                _acil2    = self._calc_extra("acil",       _top_m2, _kap_top)
                _kargo2   = self._calc_extra("kargo",      _top_m2, _kap_top)
                _fark2    = self._calc_extra("kapak_fark", _m2_kap, _kap_top)
                _gen2     = _kap_top + _acil2 + _kargo2 + _fark2
                try:    _isk2 = parse_tr_number(self.ent_iskonto.get())
                except Exception as e: logger.debug("İskonto parse hatası (onay): %s", e); _isk2 = 0.0
                _ver = round(max(0.0, _gen2 - _isk2) * (1.0 + DEFAULT_KDV_ORAN), 2)
                def _pf(v): return f"{v:,.2f}".replace(",","X").replace(".","," ).replace("X",".")
                _stok = ""
                if self.order_status_mgr:
                    try:
                        _d = result.get("stock_deducted", [])
                        if not _d:
                            from core.order_status_manager import MDF_KATSAYI, TUTKAL_KG_PER_M2, PVC_M_PER_M2
                            from collections import defaultdict
                            _det = self.order_status_mgr._get_detay(self.current_siparis_no)
                            _tm = sum(d["M2"] for d in _det)
                            _sl = []
                            if _tm > 0:
                                _sl.append(f"  - MDF: {_tm*MDF_KATSAYI:.2f} m²")
                                _sl.append(f"  - TUTKAL: {_tm*TUTKAL_KG_PER_M2:.2f} kg")
                            _rm = defaultdict(float)
                            for _dd in _det:
                                if _dd["RENK"]: _rm[_dd["RENK"]] += _dd["M2"] * PVC_M_PER_M2
                            for _rk,_mt in _rm.items(): _sl.append(f"  - {_rk}: {_mt:.2f} m")
                            if _sl: _stok = "\nStok Düşümü:\n" + "\n".join(_sl)
                        else:
                            _stok = "\nStok Düşümü:\n" + "\n".join([f"  - {u}: {m:.2f}" for u,m in _d])
                    except Exception as e: logger.debug("Stok düşüm bilgisi hatası: %s", e)

                # CNC CSV oluştur — yolu mesaja ekle
                _csv_bilgi = ""
                try:
                    _csv_path = self._olustur_cnc_csv(self.current_siparis_no, self.detay_rows)
                    if _csv_path:
                        _csv_bilgi = f"\n\nCSV: {_csv_path}"
                    else:
                        _csv_bilgi = "\n\nCSV: oluşturulamadı"
                except Exception as _ce:
                    _csv_bilgi = f"\n\nCSV Hatası: {_ce}"

                _mesaj = (
                    f"SİPARİŞ ONAYLANDI\n"
                    f"{self.current_siparis_no} | {self.cmb_musteri.get().strip()}\n"
                    f"Toplam M²  : {format_number(_top_m2)} m²\n"
                    f"Toplam Adet: {_top_adet} kapak\n"
                    f"KDV Dahil  : {_pf(_ver)}\n"
                    f"Veresiye   : {_pf(_ver)} kaydedildi"
                    + _stok
                    + _csv_bilgi
                )
                messagebox.showinfo("Sipariş Onaylandı", _mesaj, parent=self)
            except Exception:
                messagebox.showinfo("Başarılı", f"{self.current_siparis_no} nolu sipariş onaylandı.", parent=self)

            # Teklif formu yazdırma sorusu
            try:
                if messagebox.askyesno(
                    "Teklif Formu",
                    "Müşteriye teklif formu yazdırmak ister misiniz?",
                    parent=self
                ):
                    self._teklif_yazdir()
            except Exception as te:
                logger.debug("Teklif yazdırma sorusu hatası: %s", te)

        except Exception as e:
            logger.exception("Onay hatası")
            try:
                conn.rollback()
            except Exception:
                pass
            messagebox.showerror("Hata", f"Onaylama sırasında hata oluştu:\n{e}", parent=self)
        finally:
            if cur is not None:
                try:
                    cur.close()
                except Exception:
                    pass

    def _guncelle_firebird_satis_kaydi(self, odt):
        fb = self.db.get_firebird_conn()
        if not fb:
            return
        acc = self.db.get_sql_conn().cursor()
        acc.execute("SELECT * FROM SIPARISLER WHERE SIPARISNO = ?", (self.current_siparis_no,))
        r = acc.fetchone()
        if not r:
            acc.close()
            return
        col_names = [c[0].upper() for c in acc.description]
        d = dict(zip(col_names, r))
        acc.close()

        musteri_id = d.get("MUSTERI_ID")
        musteri_adi = (d.get("MUSTERI") or "").strip()
        logger.info("Firebird MUSTERI_ID kontrol (orig): SQL'den=%s, müşteri adı='%s'", musteri_id, musteri_adi)
        if not musteri_id:
            if musteri_adi:
                try:
                    _fbc_m = fb.cursor()
                    # 1. Tam eşleşme (büyük/küçük harf duyarsız)
                    _fbc_m.execute(
                        "SELECT FIRST 1 ID FROM MUSTERILER WHERE UPPER(TRIM(ADI_SOYADI)) = UPPER(?)",
                        (musteri_adi,)
                    )
                    _mr = _fbc_m.fetchone()
                    # 2. Tam eşleşme yoksa CONTAINING ile kısmi arama
                    if not _mr:
                        _fbc_m.execute(
                            "SELECT FIRST 1 ID FROM MUSTERILER WHERE UPPER(ADI_SOYADI) CONTAINING UPPER(?)",
                            (musteri_adi[:20],)
                        )
                        _mr = _fbc_m.fetchone()
                    _fbc_m.close()
                    if _mr:
                        musteri_id = _mr[0]
                        logger.info("Firebird müşteri ID bulundu: '%s' → ID=%s", musteri_adi, musteri_id)
                    else:
                        logger.warning("Firebird müşteri bulunamadı: '%s' — cari güncellenmeyecek!", musteri_adi)
                except Exception as _me:
                    logger.warning("Firebird müşteri ID araması başarısız: %s", _me)
            else:
                logger.warning("Müşteri adı boş — MUSTERI_ID aranamıyor!")

        logger.info("Firebird MUSTERI_ID sonuç (orig): %s", musteri_id)
        tm2 = float(d.get("TOPLAMM2") or d.get("M2") or 0)
        dds_top = float(d.get("DDSDAHILTOPLAM") or 0)
        if dds_top <= 0:
            ara_toplam = float(d.get("ARATOPLAM") or 0)
            dds_tutar = float(d.get("DDS") or d.get("KDV") or 0)
            dds_top = ara_toplam + dds_tutar
        if dds_top <= 0:
            dds_top = float(d.get("TOPFIYAT") or 0)
        isk_tl = float(d.get("ISKONTO_TL") or d.get("ISKONTOTL") or 0)
        renk = (d.get("RENK") or "").strip()
        aciklama = f"{self.current_siparis_no} - {(d.get('ACIKLAMA') or '').strip()}"
        trh = odt.strftime("%Y-%m-%d %H:%M:%S")
        birim_fiyat = round((dds_top / tm2), 2) if tm2 > 0 else round(dds_top, 2)
        toplam_tutar = round(dds_top, 2)
        adet_m2 = round(tm2, 2)

        # Dinamik kolon tespiti — SATISLAR şemasına göre yaz
        from core.user_tracker import UserTracker
        cols = UserTracker.get_firebird_columns(fb, "SATISLAR")
        logger.info("Firebird SATISLAR kolonları: %s", cols)

        musteri_adi_val = (d.get("MUSTERI") or "").strip()
        alan_map = {
            "ALINANLAR":   renk,
            "MUSTERI_ADI": musteri_adi_val,
            "MUSTERI":     musteri_adi_val,
            "CARI_ADI":    musteri_adi_val,
            "TARIH":       trh,
            "MIKTAR":      birim_fiyat,
            "ADET":        adet_m2,
            "MUSTERI_ID":  musteri_id,
            "TOPLAM":      toplam_tutar,
            "TUR":         "SATIS",
            "BIRIM":       "m2",
            "TUR_ID":      1,
            "ACIKLAMA":    aciklama,
            "ISKONTO":     round(isk_tl, 2),
            "SATIS_NO":    self.current_siparis_no,
        }

        yazilacak = {k: v for k, v in alan_map.items() if k in cols} if cols else {}
        # Kritik kolon yoksa hardcoded fallback
        if not yazilacak or "TOPLAM" not in yazilacak or "SATIS_NO" not in yazilacak:
            logger.warning("Firebird dinamik kolon eşleşmesi yetersiz (%s), hardcoded INSERT kullanılıyor", list(yazilacak.keys()))
            yazilacak = None

        fbc = fb.cursor()
        fbc.execute("SELECT FIRST 1 ID FROM SATISLAR WHERE SATIS_NO = ?", (self.current_siparis_no,))
        exists = fbc.fetchone()

        if not exists:
            if yazilacak:
                logger.info("Firebird INSERT (dinamik) kolonlar: %s", list(yazilacak.keys()))
                kolonlar = ", ".join(yazilacak.keys())
                placelar = ", ".join(["?" for _ in yazilacak])
                fbc.execute(
                    f"INSERT INTO SATISLAR ({kolonlar}) VALUES ({placelar})",
                    list(yazilacak.values())
                )
            else:
                fbc.execute("""
                    INSERT INTO SATISLAR
                    (ALINANLAR, TARIH, MIKTAR, ADET, MUSTERI_ID, TOPLAM, TUR, BIRIM, TUR_ID, ACIKLAMA, ISKONTO, SATIS_NO)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                """, (renk, trh, birim_fiyat, adet_m2, musteri_id, toplam_tutar,
                      "SATIS", "m2", 1, aciklama, round(isk_tl, 2), self.current_siparis_no))
        else:
            if yazilacak:
                update_map = {k: v for k, v in yazilacak.items() if k != "SATIS_NO"}
                set_clause = ", ".join([f"{k} = ?" for k in update_map.keys()])
                fbc.execute(
                    f"UPDATE SATISLAR SET {set_clause} WHERE SATIS_NO = ?",
                    list(update_map.values()) + [self.current_siparis_no]
                )
            else:
                fbc.execute("""
                    UPDATE SATISLAR
                    SET ALINANLAR = ?, TARIH = ?, MIKTAR = ?, ADET = ?,
                        MUSTERI_ID = ?, TOPLAM = ?, TUR = 'SATIS',
                        BIRIM = 'm2', TUR_ID = 1, ACIKLAMA = ?, ISKONTO = ?
                    WHERE SATIS_NO = ?
                """, (renk, trh, birim_fiyat, adet_m2, musteri_id, toplam_tutar,
                      aciklama, round(isk_tl, 2), self.current_siparis_no))

        if musteri_id:
            fbc.execute("""
                UPDATE MUSTERILER M
                SET SATIS = COALESCE((SELECT SUM(S.TOPLAM) FROM SATISLAR S WHERE S.MUSTERI_ID = M.ID), 0)
                WHERE M.ID = ?
            """, (musteri_id,))
        fb.commit()
        if fbc:
            try:
                fbc.close()
            except Exception:
                pass

    # ============================================================
    # ŞABLON YÜKLEME
    # ============================================================
    def _sablon_yukle(self):
        try:
            file_path = filedialog.askopenfilename(
                title="Şablon Seç",
                filetypes=[("Excel", "*.xlsx *.xls *.xlsm"), ("Tümü", "*.*")],
                parent=self
            )
            if not file_path:
                return

            ext = os.path.splitext(file_path)[1].lower()
            teslim = tur = tel = mail = None
            rows = []

            if ext in (".xlsx", ".xlsm", ".xltx", ".xltm"):
                import openpyxl
                wb = openpyxl.load_workbook(file_path, data_only=True)
                ws = wb.active
                teslim = ws["D7"].value
                tur    = ws["D8"].value
                tel    = ws["B7"].value
                mail   = ws["B8"].value
                for r in range(11, ws.max_row + 1):
                    rows.append((
                        ws[f"A{r}"].value, ws[f"B{r}"].value,
                        ws[f"C{r}"].value, ws[f"D{r}"].value,
                        ws[f"E{r}"].value, ws[f"F{r}"].value
                    ))
                wb.close()
            else:
                import xlrd
                book  = xlrd.open_workbook(file_path)
                sheet = book.sheet_by_index(0)
                def c(r, col):
                    return sheet.cell_value(r, col) if r < sheet.nrows and col < sheet.ncols else None
                teslim = c(6, 3); tur  = c(7, 3)
                tel    = c(6, 1); mail = c(7, 1)
                for r in range(10, sheet.nrows):
                    rows.append((c(r,0), c(r,1), c(r,2), c(r,3), c(r,4), c(r,5)))

            if teslim: self.cmb_teslim.set(str(teslim))
            if tur:    self.cmb_siparis_turu.set(str(tur))
            if tel:
                self.ent_telefon.delete(0, tk.END)
                self.ent_telefon.insert(0, str(tel))
            if mail:
                self.ent_eposta.delete(0, tk.END)
                self.ent_eposta.insert(0, str(mail))

            def safe_num(val):
                """Excel sayısını Türkçe formata çevir (83.3 → '83,3')"""
                if val is None: return ""
                s = str(val).strip()
                if not s: return ""
                try:
                    f = float(s)
                    if f.is_integer(): return str(int(f))
                    return f"{f:.1f}".replace(".", ",")
                except Exception:
                    return s.replace(".", ",")

            cnt    = 0
            hatali = 0
            # fiyat_elle_degisti bayrağını geçici sıfırla
            _prev_fiyat_elle = getattr(self, "fiyat_elle_degisti", False)
            self.fiyat_elle_degisti = False

            for m, r, o, b, e, a in rows:
                # Önce F sütunu (adet) kontrolü — boş veya sayısal değilse atla
                a_str = safe_num(a)
                if not a_str:
                    continue  # F boşsa toplam/başlık satırı, sessizce geç
                try:
                    _adet_test = int(float(a_str.replace(",", ".")))
                    if _adet_test <= 0:
                        continue
                except Exception:
                    continue  # F sayısal değilse (örn. "ОБЩО :") atla

                m_str = str(m).strip() if m else ""
                r_str = str(r).strip() if r else ""
                o_str = str(o).strip() if o else "-"
                b_str = safe_num(b)
                e_str = safe_num(e)

                if not m_str or not r_str or not b_str or not e_str:
                    hatali += 1
                    continue

                try:
                    boy  = parse_tr_number(b_str)
                    en   = parse_tr_number(e_str)
                    adet = int(float(a_str.replace(",", ".")))
                except Exception:
                    hatali += 1
                    continue

                if not (MIN_BOY_MM <= boy <= MAX_BOY_MM):
                    hatali += 1
                    continue
                if not (MIN_EN_MM <= en <= MAX_EN_MM):
                    hatali += 1
                    continue
                if adet <= 0:
                    hatali += 1
                    continue

                # Birim fiyat: price_calculator cache üzerinden (reload YOK)
                birim_fiyat = 0.0
                if self.price_calculator:
                    try:
                        birim_fiyat = float(
                            self.price_calculator.calculate_unit_price(
                                m_str, r_str, o_str) or 0.0
                        )
                    except Exception as _ep:
                        logger.warning("Sablon fiyat hesap hatasi: %s", _ep)

                m2     = (boy * en / 10000.0) * adet
                toplam = m2 * birim_fiyat

                v = {
                    "model":        m_str,
                    "renk":         r_str,
                    "ozellik":      o_str,
                    "boy":          boy,
                    "en":           en,
                    "adet":         adet,
                    "m2":           m2,
                    "birim_fiyat":  birim_fiyat,
                    "toplam":       toplam,
                    "teslim_sekli": self.cmb_teslim.get(),
                    "siparis_turu": self.cmb_siparis_turu.get(),
                    "aciklama":     "",
                }

                # Şablondan yüklemede merge yapma — her satır ayrı eklensin
                # (birim_fiyat 0 olduğunda tüm satırlar birleşerek kaybolabilir)

                rid = len(self.detay_rows) + 1
                v["id"]    = rid
                v["sipno"] = self.current_siparis_no

                tag = "cift_satir" if len(self.tree.get_children()) % 2 == 0 else "tek_satir"
                self.tree.insert("", "end", tags=(tag,), values=(
                    rid, self.current_siparis_no,
                    m_str, r_str, o_str,
                    f"{boy:.1f}", f"{en:.1f}", adet,
                    format_number(m2),
                    format_number(birim_fiyat),
                    format_number(toplam),
                    self.cmb_teslim.get(),
                    self.cmb_siparis_turu.get(),
                    "",   # aciklama
                    self.ent_bid.get().strip() if hasattr(self, "ent_bid") else "",
                ))
                self.detay_rows.append(v)
                cnt += 1

            # Bayrak geri yükle
            self.fiyat_elle_degisti = _prev_fiyat_elle

            self._temizle_detay_girisi()
            self._hesapla_toplamlar()
            self.degisiklik_var = True
            self.is_saved = False

            messagebox.showinfo("Şablon Yüklendi", f"{cnt} satır yüklendi.", parent=self)

        except Exception as ex:
            logger.exception("Şablon hatası")
            messagebox.showerror("Hata", f"Şablon hatası:\n{ex}", parent=self)

    # ============================================================
    # TEKLİF / ÜRETİM FORMU (EXCEL)
    # ============================================================
    def _get_gunluk_klasorleri(self):
        up = os.environ.get("USERPROFILE", "")
        tarih_str = datetime.now().strftime("%Y-%m-%d")
        muhtemel = [
            os.path.join(up, "Documents"), os.path.join(up, "Belgelerim"),
            os.path.join(up, "OneDrive", "Documents"), os.path.join(up, "OneDrive", "Belgelerim"),
            os.path.join(up, "Desktop"), os.path.join(up, "Masaüstü"),
            os.path.join(up, "OneDrive", "Desktop"),
            os.path.dirname(os.path.abspath(__file__)), os.getcwd(),
        ]
        for base in muhtemel:
            if not os.path.exists(base): continue
            try:
                root = os.path.join(base, "MDS_Teklifler", tarih_str)
                td = os.path.join(root, "Teklifler"); ud = os.path.join(root, "UretimFormlari")
                os.makedirs(td, exist_ok=True); os.makedirs(ud, exist_ok=True)
                test = os.path.join(td, ".yazma_testi")
                with open(test, "w") as _f: _f.write("ok")
                os.remove(test)
                return td, ud
            except (PermissionError, OSError): continue
        import tempfile
        root = os.path.join(tempfile.gettempdir(), "MDS_Teklifler", tarih_str)
        td = os.path.join(root, "Teklifler"); ud = os.path.join(root, "UretimFormlari")
        os.makedirs(td, exist_ok=True); os.makedirs(ud, exist_ok=True)
        return td, ud

    def _olustur_cnc_csv(self, siparis_no: str, detay_rows: list) -> str:
        """
        Onaylanan sipariş için CNC kesim CSV dosyası oluşturur.
        Format: MODEL_OZELLIK,BOY,EN,ADET,SİPARİŞNO+SIRANO
        Örnek : MD 2910 MOON ,290,638,1,14817601
        Konum : DEEPSEEKCRM/CSV/<siparis_no>.csv
        """
        try:
            # Ana dizini bul — birden fazla yöntem dene
            csv_dir = None
            try:
                # Yöntem 1: __file__ üzerinden (ui/siparis_form.py → üst dizin)
                this_file = os.path.abspath(__file__)
                parent = os.path.dirname(os.path.dirname(this_file))
                candidate = os.path.join(parent, "CSV")
                os.makedirs(candidate, exist_ok=True)
                # Yazma testi
                test_f = os.path.join(candidate, ".test")
                with open(test_f, "w") as _f: _f.write("ok")
                os.remove(test_f)
                csv_dir = candidate
            except Exception:
                pass

            if not csv_dir:
                try:
                    # Yöntem 2: çalışma dizini (cwd)
                    candidate = os.path.join(os.getcwd(), "CSV")
                    os.makedirs(candidate, exist_ok=True)
                    csv_dir = candidate
                except Exception:
                    pass

            if not csv_dir:
                # Yöntem 3: sabit konum
                candidate = r"C:\MDSABLON_BG\CSV"
                os.makedirs(candidate, exist_ok=True)
                csv_dir = candidate

            csv_path = os.path.join(csv_dir, f"{siparis_no}.csv")
            satirlar = build_cnc_csv_lines(siparis_no, detay_rows)
            # Windows uyumlu — satır sonu \r\n, BOM yok
            with open(csv_path, "w", encoding="utf-8", newline="") as f:
                for satir in satirlar:
                    f.write(satir + "\r\n")
            logger.info("CNC CSV: %s (%d satır)", csv_path, len(satirlar))
            return csv_path
        except Exception:
            logger.exception("CNC CSV oluşturma hatası")
            raise

    def _register_pdf_fonts(self):
        if self._pdf_fonts_registered:
            return
        try:
            from reportlab.pdfbase import pdfmetrics
            from reportlab.pdfbase.ttfonts import TTFont
            fd = os.path.join(os.environ.get("WINDIR", "C:\\Windows"), "Fonts")
            pdfmetrics.registerFont(TTFont("TR", os.path.join(fd, "arial.ttf")))
            pdfmetrics.registerFont(TTFont("TRB", os.path.join(fd, "arialbd.ttf")))
            self._pdf_fonts_registered = True
        except Exception as e:
            logger.debug("PDF font kaydedilemedi: %s", e)

    def _get_pdf_order_meta(self):
        meta = {
            "siparis_turu": (self.cmb_siparis_turu.get() or "").strip(),
            "teslim_sekli": (self.cmb_teslim.get() or "").strip(),
            "teslim_tarihi": (self.ent_teslim_tarih.get() or "").strip(),
            "siparis_tarihi": (self.ent_sip_tarih.get() or "").strip(),
        }

        sno = str(self.current_siparis_no or "").strip()
        if not sno:
            return meta
        if meta["siparis_turu"] and meta["teslim_sekli"] and meta["teslim_tarihi"] and meta["siparis_tarihi"]:
            return meta

        cur = None
        try:
            cur = self.db.get_sql_conn().cursor()
            cur.execute("""
                SELECT TOP 1
                    ISNULL(SIPARISTURU, '') AS SIPARISTURU,
                    ISNULL(TESLIMSEKLI, '') AS TESLIMSEKLI,
                    ISNULL(TESLIMAT, '') AS TESLIMAT,
                    COALESCE(TESLIMTARIHI_Tarih,
                        TRY_CAST(NULLIF(LTRIM(RTRIM(ISNULL(TESLIMTARIHI,''))), '') AS DATETIME)
                    ) AS TESLIM_DT,
                    COALESCE(SIPARISTARIHI_Tarih,
                        TRY_CAST(NULLIF(LTRIM(RTRIM(ISNULL(SIPARISTARIHI,''))), '') AS DATETIME)
                    ) AS SIP_DT
                FROM SIPARISLER
                WHERE SIPARISNO = ?
            """, (sno,))
            row = cur.fetchone()
            if row:
                siparis_turu_db, teslim_sekli_db, teslimat_db, teslim_dt_db, sip_dt_db = row
                if not meta["siparis_turu"]:
                    meta["siparis_turu"] = str(siparis_turu_db or "").strip()
                if not meta["teslim_sekli"]:
                    meta["teslim_sekli"] = str(teslim_sekli_db or teslimat_db or "").strip()
                if not meta["teslim_tarihi"] and teslim_dt_db:
                    meta["teslim_tarihi"] = format_date(teslim_dt_db)
                if not meta["siparis_tarihi"] and sip_dt_db:
                    meta["siparis_tarihi"] = format_date(sip_dt_db)
        except Exception as e:
            logger.debug("PDF meta alınamadı: %s", e)
        finally:
            if cur:
                try:
                    cur.close()
                except Exception:
                    pass

        return meta

    def _build_teklif_pdf(self, path: str):
        from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, HRFlowable
        from reportlab.platypus import Image as RLImage
        from reportlab.lib.pagesizes import A4
        from reportlab.lib import colors
        from reportlab.lib.styles import ParagraphStyle
        from reportlab.lib.units import mm
        from reportlab.lib.enums import TA_CENTER, TA_RIGHT, TA_LEFT
        try:
            from reportlab.graphics.barcode import createBarcodeDrawing
            _has_bc = True
        except Exception:
            _has_bc = False

        self._register_pdf_fonts()
        fn = "TR" if self._pdf_fonts_registered else "Helvetica"
        fnb = "TRB" if self._pdf_fonts_registered else "Helvetica-Bold"
        _code39_pdf = _register_code39_pdf_font()

        row_count = max(len(self.detay_rows or []), 1)
        tight = row_count >= 30
        extra_tight = row_count >= 33

        left_margin = 7 * mm
        right_margin = 7 * mm
        top_margin = 4 * mm
        bottom_margin = 5 * mm
        page_w = A4[0] - left_margin - right_margin

        doc = SimpleDocTemplate(
            path,
            pagesize=A4,
            leftMargin=left_margin,
            rightMargin=right_margin,
            topMargin=top_margin,
            bottomMargin=bottom_margin,
        )

        def ps(name, *, size=9, align=TA_LEFT, bold=False, color=colors.black, leading=None):
            return ParagraphStyle(
                name,
                fontName=fnb if bold else fn,
                fontSize=size,
                leading=leading or (size + 1.2),
                alignment=align,
                textColor=color,
                spaceBefore=0,
                spaceAfter=0,
            )

        info_size = 6.5 if extra_tight else (6.8 if tight else 7.2)
        table_size = 6.0 if extra_tight else (6.25 if tight else 6.8)
        header_size = 10.5 if extra_tight else (11.2 if tight else 12.0)
        meta_size = 6.2 if extra_tight else 6.5
        footer_size = 5.8 if extra_tight else 6.2
        row_pad = 1.0 if extra_tight else 1.3
        logo_w = 33 * mm if extra_tight else 35 * mm
        logo_h = 10 * mm if extra_tight else 11 * mm

        s_title = ps("teklif_title", size=header_size, align=TA_CENTER, bold=True, color=colors.HexColor("#203247"))
        s_meta = ps("teklif_meta", size=meta_size, align=TA_RIGHT, color=colors.HexColor("#5d6d7e"))
        s_lbl = ps("teklif_lbl", size=info_size, bold=True, color=colors.HexColor("#203247"))
        s_val = ps("teklif_val", size=info_size, color=colors.black)
        s_th = ps("teklif_th", size=table_size, align=TA_CENTER, bold=True, color=colors.white, leading=table_size + 0.8)
        s_tc = ps("teklif_tc", size=table_size, align=TA_CENTER, leading=table_size + 0.8)
        s_tr = ps("teklif_tr", size=table_size, align=TA_RIGHT, leading=table_size + 0.8)
        s_tl = ps("teklif_tl", size=table_size, align=TA_LEFT, leading=table_size + 0.8)
        s_sum_l = ps("teklif_sum_l", size=7.0 if tight else 7.4, bold=True, color=colors.HexColor("#203247"))
        s_sum_r = ps("teklif_sum_r", size=7.0 if tight else 7.4, align=TA_RIGHT)
        s_sum_r_accent = ps("teklif_sum_r_accent", size=7.6 if tight else 8.0, align=TA_RIGHT, bold=True, color=colors.HexColor("#c0392b"))
        s_notice = ps("teklif_notice", size=7.0 if tight else 7.4, align=TA_CENTER, bold=True, color=colors.HexColor("#203247"))
        s_sign = ps("teklif_sign", size=6.2 if tight else 6.6, align=TA_CENTER, color=colors.HexColor("#6c757d"))
        s_foot = ps("teklif_foot", size=footer_size, align=TA_CENTER, color=colors.HexColor("#7f8c8d"))

        logo_path = self._resolve_header_logo_path()
        if logo_path and os.path.exists(logo_path):
            try:
                logo_cell = RLImage(logo_path, width=logo_w, height=logo_h)
            except Exception:
                logo_cell = Paragraph("<b>MODEKS</b>", ps("teklif_logo_fallback", size=12, bold=True))
        else:
            logo_cell = Paragraph("<b>MODEKS</b>", ps("teklif_logo_fallback", size=12, bold=True))

        pdf_meta = self._get_pdf_order_meta()
        sno = self.current_siparis_no or "YENİ"

        # Barkod hücresi oluştur (sağ köşe)
        _bc_w = 38 * mm
        _bc_h = 10 * mm if tight else 11 * mm
        if _has_bc:
            try:
                _bc_draw = createBarcodeDrawing(
                    "Standard39",
                    value=str(sno),
                    barWidth=0.32 * mm,
                    barHeight=_bc_h * 0.65,
                    quiet=False,
                    checksum=False,
                    humanReadable=True,
                    fontSize=5.5,
                    width=_bc_w,
                    height=_bc_h,
                )
                _meta_bc_cell = Table(
                    [[Paragraph(
                        f"{self._tr('teklif_pdf.number', default='Teklif No')}: <b>{sno}</b><br/>"
                        f"{self._tr('teklif_pdf.date', default='Tarih')}: {pdf_meta['siparis_tarihi']}",
                        s_meta,
                    )], [_bc_draw]],
                    colWidths=[42 * mm],
                )
                _meta_bc_cell.setStyle(TableStyle([
                    ("ALIGN",   (0, 0), (-1, -1), "RIGHT"),
                    ("VALIGN",  (0, 0), (-1, -1), "MIDDLE"),
                    ("LEFTPADDING",  (0, 0), (-1, -1), 0),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                    ("TOPPADDING",   (0, 0), (-1, -1), 0),
                    ("BOTTOMPADDING",(0, 0), (-1, -1), 1),
                ]))
            except Exception:
                _meta_bc_cell = Paragraph(
                    f"{self._tr('teklif_pdf.number', default='Teklif No')}: <b>{sno}</b><br/>"
                    f"{self._tr('teklif_pdf.date', default='Tarih')}: {pdf_meta['siparis_tarihi']}",
                    s_meta,
                )
        else:
            _meta_bc_cell = Paragraph(
                f"{self._tr('teklif_pdf.number', default='Teklif No')}: <b>{sno}</b><br/>"
                f"{self._tr('teklif_pdf.date', default='Tarih')}: {pdf_meta['siparis_tarihi']}",
                s_meta,
            )

        header = Table(
            [[
                logo_cell,
                Paragraph(self._tr("teklif_pdf.title", default="MDS TEKLİF FORMU"), s_title),
                _meta_bc_cell,
            ]],
            colWidths=[38 * mm, page_w - (38 * mm) - (42 * mm), 42 * mm],
        )
        header.setStyle(TableStyle([
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 0),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("ALIGN", (1, 0), (1, 0), "CENTER"),
            ("ALIGN", (2, 0), (2, 0), "RIGHT"),
        ]))

        musteri = self.cmb_musteri.get().strip()
        adres = self.txt_adres.get("1.0", "end").strip()
        telefon = self.ent_telefon.get().strip()
        sip_turu = pdf_meta["siparis_turu"]
        teslim_s = pdf_meta["teslim_sekli"]
        teslim_t = pdf_meta["teslim_tarihi"]
        aciklama = self.ent_aciklama.get().strip()

        info_rows = [
            [
                Paragraph(self._tr("teklif_pdf.customer", default="Müşteri"), s_lbl),
                Paragraph(musteri or "-", s_val),
                Paragraph(self._tr("teklif_pdf.order_no", default="Sipariş No"), s_lbl),
                Paragraph(str(sno), s_val),
            ],
            [
                Paragraph(self._tr("teklif_pdf.address", default="Adres"), s_lbl),
                Paragraph((adres or "-").replace("\n", "<br/>"), s_val),
                Paragraph(self._tr("teklif_pdf.order_type", default="Sipariş Türü"), s_lbl),
                Paragraph(sip_turu or "-", s_val),
            ],
            [
                Paragraph(self._tr("teklif_pdf.phone", default="Telefon"), s_lbl),
                Paragraph(telefon or "-", s_val),
                Paragraph(self._tr("teklif_pdf.delivery_type", default="Teslim Şekli"), s_lbl),
                Paragraph(teslim_s or "-", s_val),
            ],
            [
                Paragraph(self._tr("teklif_pdf.description", default="Açıklama"), s_lbl),
                Paragraph(aciklama or "-", s_val),
                Paragraph(self._tr("teklif_pdf.delivery_date", default="Teslim Tarihi"), s_lbl),
                Paragraph(teslim_t or "-", s_val),
            ],
        ]
        info_table = Table(
            info_rows,
            colWidths=[17 * mm, 86 * mm, 19 * mm, page_w - (17 * mm) - (86 * mm) - (19 * mm)],
        )
        info_table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f8fafc")),
            ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#d9e2ec")),
            ("LEFTPADDING", (0, 0), (-1, -1), 2),
            ("RIGHTPADDING", (0, 0), (-1, -1), 2),
            ("TOPPADDING", (0, 0), (-1, -1), 1),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ]))

        col_labels = [
            self._tr("teklif_pdf.col_index", default="#"),
            self._tr("teklif_pdf.col_model", default="Model"),
            self._tr("teklif_pdf.col_color", default="Renk"),
            self._tr("teklif_pdf.col_feature", default="Özellik"),
            self._tr("teklif_pdf.col_height", default="Boy"),
            self._tr("teklif_pdf.col_width", default="En"),
            self._tr("teklif_pdf.col_qty", default="Adet"),
            self._tr("teklif_pdf.col_area", default="m²"),
        ]
        col_widths = [6 * mm, 24 * mm, 58 * mm, 29 * mm, 14 * mm, 14 * mm, 10 * mm, 17 * mm]
        tbl_data = [[Paragraph(h, s_th) for h in col_labels]]

        toplam_m2 = 0.0
        toplam_adet = 0
        toplam_tutar = 0.0

        def _fmt_num(val):
            try:
                return f"{float(val or 0):.1f}".rstrip("0").rstrip(".")
            except Exception:
                return "0"

        for idx, r in enumerate(self.detay_rows, start=1):
            model = str(r.get("model", "") or "").strip()
            renk = str(r.get("renk", "") or "").strip()
            ozellik = str(r.get("ozellik", "") or "").strip()
            boy = float(r.get("boy", 0) or 0)
            en = float(r.get("en", 0) or 0)
            adet = int(r.get("adet", 0) or 0)
            m2 = float(r.get("m2", 0) or 0)
            toplam = float(r.get("toplam", 0) or 0)

            tbl_data.append([
                Paragraph(str(idx), s_tc),
                Paragraph(model or "-", s_tl),
                Paragraph(renk or "-", s_tl),
                Paragraph(ozellik or "-", s_tl),
                Paragraph(_fmt_num(boy), s_tr),
                Paragraph(_fmt_num(en), s_tr),
                Paragraph(str(adet), s_tc),
                Paragraph(f"{m2:.4f}", s_tr),
            ])
            toplam_m2 += m2
            toplam_adet += adet
            toplam_tutar += toplam

        detail_table = Table(tbl_data, colWidths=col_widths, repeatRows=1)
        detail_table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2f4458")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#c8d2dc")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f7f9fb")]),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LEFTPADDING", (0, 0), (-1, -1), 2),
            ("RIGHTPADDING", (0, 0), (-1, -1), 2),
            ("TOPPADDING", (0, 0), (-1, -1), row_pad),
            ("BOTTOMPADDING", (0, 0), (-1, -1), row_pad),
            ("ALIGN", (0, 0), (-1, -1), "CENTER"),
            ("LINEBELOW", (0, 0), (-1, 0), 0.9, colors.HexColor("#22313f")),
        ]))

        m2_ks = toplam_adet / toplam_m2 if toplam_m2 > 0 else 0
        genel = toplam_tutar + self._calc_extra("acil", toplam_m2, toplam_tutar) + self._calc_extra("kargo", toplam_m2, toplam_tutar) + self._calc_extra("kapak_fark", m2_ks, toplam_tutar)
        isk = 0.0
        if self.auto_discount_by_customer:
            isk = genel * BAYI_ISKONTO_PCT / 100.0
        elif self.current_manual_discount_pct:
            isk = genel * self.current_manual_discount_pct / 100.0
        dds_dahili = (genel - isk) * (1 + DEFAULT_KDV_ORAN)

        summary = Table(
            [
                [Paragraph(self._tr("teklif_pdf.total_panel", default="Toplam Kapak"), s_sum_l), Paragraph(str(toplam_adet), s_sum_r)],
                [Paragraph(self._tr("teklif_pdf.total_m2", default="Toplam m²"), s_sum_l), Paragraph(f"{toplam_m2:.4f} m²", s_sum_r)],
                [Paragraph(self._tr("teklif_pdf.dds_total", default="DDS DAHİLİ TOPLAM"), s_sum_l), Paragraph(format_currency(dds_dahili), s_sum_r_accent)],
            ],
            colWidths=[33 * mm, 36 * mm],
        )
        summary.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#fff8f4")),
            ("BOX", (0, 0), (-1, -1), 0.45, colors.HexColor("#f1c4b5")),
            ("LINEABOVE", (0, 2), (-1, 2), 0.9, colors.HexColor("#c0392b")),
            ("LEFTPADDING", (0, 0), (-1, -1), 3),
            ("RIGHTPADDING", (0, 0), (-1, -1), 3),
            ("TOPPADDING", (0, 0), (-1, -1), 2),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ]))

        summary_wrap = Table([[Paragraph("", s_val), summary]], colWidths=[page_w - 72 * mm, 69 * mm])
        summary_wrap.setStyle(TableStyle([
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 0),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ]))

        imza_table = Table(
            [
                [Paragraph(self._tr("teklif_pdf.notice", default="Yukarıdaki model ölçüler ve fiyat tarafımızca kontrol edilmiştir."), s_notice)],
                [Paragraph(self._tr("teklif_pdf.sign", default="Kaşe / İmza"), s_sign)],
                [Paragraph("", s_sign)],
            ],
            colWidths=[page_w],
            rowHeights=[5 * mm, 4 * mm, 15 * mm if extra_tight else 17 * mm],
        )
        imza_table.setStyle(TableStyle([
            ("BOX", (0, 0), (-1, -1), 0.7, colors.HexColor("#7b8a97")),
            ("LINEBELOW", (0, 0), (-1, 0), 0.35, colors.HexColor("#bcc7d0")),
            ("LINEBELOW", (0, 1), (-1, 1), 0.35, colors.HexColor("#bcc7d0")),
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f4f7fa")),
            ("BACKGROUND", (0, 1), (-1, 1), colors.HexColor("#fbfcfd")),
            ("LEFTPADDING", (0, 0), (-1, -1), 2),
            ("RIGHTPADDING", (0, 0), (-1, -1), 2),
            ("TOPPADDING", (0, 0), (-1, -1), 1),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
            ("ALIGN", (0, 0), (-1, -1), "CENTER"),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ]))

        story = [
            header,
            Spacer(1, 1.2 * mm),
            HRFlowable(width="100%", thickness=1.0, color=colors.HexColor("#2f4458"), spaceBefore=0, spaceAfter=1.5 * mm),
            info_table,
            Spacer(1, 1.5 * mm),
            detail_table,
            Spacer(1, 1.4 * mm),
            summary_wrap,
            Spacer(1, 1.6 * mm),
            imza_table,
            Spacer(1, 1.3 * mm),
            Paragraph(self._tr("teklif_pdf.footer", default="Bu teklif bilgi amaçlıdır. Fiyatlar KDV hariçtir (aksi belirtilmedikçe)."), s_foot),
        ]
        doc.build(story)

    def _teklif_olustur(self):
        if not self.detay_rows:
            messagebox.showwarning(
                self._tr("common.warning_title", default="Uyarı"),
                self._tr("common.no_rows", default="Satır yok"),
                parent=self,
            ); return
        try:
            td, _ = self._get_gunluk_klasorleri()
            sno = self.current_siparis_no or "YENİ"
            path = os.path.join(td, f"Teklif_{sno}.pdf")
            self._build_teklif_pdf(path)
            try: os.startfile(path)
            except Exception: pass
            messagebox.showinfo(
                self._tr("common.success_title", default="Başarılı"),
                self._tr("teklif_pdf.created", default="Teklif PDF oluşturuldu:\n{path}", path=path),
                parent=self,
            )
        except Exception as e:
            logger.exception("Teklif oluşturma hatası")
            messagebox.showerror(
                self._tr("common.error_title", default="Hata"),
                self._tr("teklif_pdf.create_error", default="Teklif oluşturulamadı:\n{error}", error=e),
                parent=self,
            )

    def _teklif_yazdir(self):
        """Teklif PDF'ini oluşturup varsayılan yazıcıya direkt gönderir."""
        try:
            td, _ = self._get_gunluk_klasorleri()
            sno = self.current_siparis_no or "YENİ"
            path = os.path.join(td, f"Teklif_{sno}.pdf")
            self._build_teklif_pdf(path)

            # Direkt yazıcıya gönder (Windows)
            import subprocess
            subprocess.Popen(
                ["rundll32.exe", "C:\\Windows\\System32\\mshtml.dll,PrintHTML", path],
                shell=False
            )
            # Daha güvenilir yöntem: Adobe/Foxit varsa shellexec print
            try:
                import win32api
                win32api.ShellExecute(0, "print", path, None, ".", 0)
            except ImportError:
                # win32api yoksa os.startfile ile aç (kullanıcı manuel yazdırır)
                os.startfile(path, "print")

        except Exception as e:
            logger.exception("Teklif yazdırma hatası")
            messagebox.showwarning(
                self._tr("teklif_pdf.print_error_title", default="Yazdırma Hatası"),
                self._tr(
                    "teklif_pdf.print_error",
                    default="Teklif yazıcıya gönderilemedi:\n{error}\n\nPDF kaydedildi: {path}",
                    error=e,
                    path=path if "path" in dir() else "?",
                ),
                parent=self
            )

    def _uretim_formu(self):
        if not self.detay_rows:
            messagebox.showwarning(
                self._tr("common.warning_title", default="Uyarı"),
                self._tr("common.no_rows", default="Satır yok"),
                parent=self,
            ); return
        try:
            from reportlab.platypus import (SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, HRFlowable)
            from reportlab.lib.pagesizes import A4
            from reportlab.lib import colors
            from reportlab.lib.styles import ParagraphStyle
            from reportlab.lib.units import mm
            from reportlab.lib.enums import TA_CENTER, TA_RIGHT, TA_LEFT
            from reportlab.graphics.barcode import createBarcodeDrawing
            self._register_pdf_fonts()
            fn  = "TR"  if self._pdf_fonts_registered else "Helvetica"
            fnb = "TRB" if self._pdf_fonts_registered else "Helvetica-Bold"
            # Code 39 barkod fontunu PDF için kaydet
            _code39_font = _register_code39_pdf_font()
            _, ud = self._get_gunluk_klasorleri()
            sno = self.current_siparis_no or "YENİ"
            path = os.path.join(ud, f"Uretim_{sno}.pdf")
            doc = SimpleDocTemplate(path, pagesize=A4, leftMargin=15*mm, rightMargin=15*mm, topMargin=12*mm, bottomMargin=12*mm)
            row_count = len(self.detay_rows or [])
            if row_count <= 10:
                row_font = 9.0
                info_font = 8.4
                row_pad = 4
                barcode_w = 34 * mm
                barcode_h = 12 * mm
            elif row_count <= 18:
                row_font = 8.6
                info_font = 8.1
                row_pad = 3.5
                barcode_w = 33 * mm
                barcode_h = 11 * mm
            elif row_count <= 28:
                row_font = 8.1
                info_font = 7.8
                row_pad = 3
                barcode_w = 32 * mm
                barcode_h = 10.5 * mm
            else:
                row_font = 7.6
                info_font = 7.4
                row_pad = 2.5
                barcode_w = 31 * mm
                barcode_h = 10 * mm

            def ps(name, font=fn, size=9, align=TA_LEFT, bold=False, color=colors.black, sb=0, sa=1, leading=None):
                return ParagraphStyle(
                    name,
                    fontName=fnb if bold else font,
                    fontSize=size,
                    leading=leading or (size + 1.2),
                    alignment=align,
                    textColor=color,
                    spaceBefore=sb*mm,
                    spaceAfter=sa*mm
                )
            s_title=ps("title",size=15,bold=True,align=TA_CENTER,color=colors.HexColor("#1a5276"))
            s_sub=ps("sub",size=8,align=TA_RIGHT,color=colors.HexColor("#555555"))
            s_lbl=ps("lbl",size=info_font,bold=True); s_val=ps("val",size=info_font)
            s_th=ps("th",size=row_font,bold=True,align=TA_CENTER,color=colors.white,leading=row_font + 1)
            s_tc=ps("tc",size=row_font,align=TA_CENTER,leading=row_font + 0.9)
            s_tr=ps("tr",size=row_font,align=TA_RIGHT,leading=row_font + 0.9)
            s_tl=ps("tl",size=row_font,align=TA_LEFT,leading=row_font + 0.9)
            s_blank=ps("blank",size=8); s_foot=ps("foot",size=7,align=TA_CENTER,color=colors.HexColor("#888888"))
            story=[]
            try:
                bc_cell = createBarcodeDrawing(
                    "Standard39",
                    value=str(sno),
                    barWidth=0.33 * mm,
                    barHeight=7.5 * mm,
                    quiet=False,
                    checksum=False,
                    humanReadable=True,
                    fontName=fn,
                    fontSize=6.2,
                    width=barcode_w,
                    height=barcode_h,
                )
            except Exception:
                _fb_fn = _code39_font if _code39_font else fnb
                bc_cell = Paragraph(
                    f"*{sno}*",
                    ParagraphStyle("bcfb", fontName=_fb_fn, fontSize=14, alignment=TA_CENTER)
                )
            logo_path = self._resolve_header_logo_path()
            if logo_path and os.path.exists(logo_path):
                try:
                    from reportlab.platypus import Image as RLImage
                    logo_cell=RLImage(logo_path,width=38*mm,height=14*mm)
                except Exception: logo_cell=Paragraph("<b>MODEKS</b>",ps("lc",size=12,bold=True))
            else: logo_cell=Paragraph("<b>MODEKS</b>",ps("lc",size=12,bold=True))
            page_w=A4[0]-30*mm
            pdf_meta = self._get_pdf_order_meta()
            hdr=Table([[
                logo_cell,
                bc_cell,
                Paragraph(
                    f"{self._tr('uretim_pdf.order_no', default='Sipariş No')}: <b>{sno}</b><br/>"
                    f"{self._tr('uretim_pdf.date', default='Tarih')}: {pdf_meta['siparis_tarihi']}",
                    s_sub,
                )
            ]],colWidths=[45*mm,page_w-45*mm-50*mm,50*mm])
            hdr.setStyle(TableStyle([("VALIGN",(0,0),(-1,-1),"MIDDLE"),("ALIGN",(1,0),(1,0),"CENTER"),("ALIGN",(2,0),(2,0),"RIGHT")]))
            story.append(hdr); story.append(Paragraph(self._tr("uretim_pdf.title", default="MDS ÜRETİM FORMU"),s_title))
            story.append(HRFlowable(width="100%",thickness=1.5,color=colors.HexColor("#1a5276"),spaceAfter=3*mm))
            musteri=self.cmb_musteri.get()
            teslim_s=pdf_meta["teslim_sekli"]
            teslim_t=pdf_meta["teslim_tarihi"]
            sip_turu=pdf_meta["siparis_turu"]
            aciklama=self.ent_aciklama.get().strip()
            info_rows=[[
                Paragraph(self._tr("uretim_pdf.customer", default="Müşteri:"),s_lbl),
                Paragraph(musteri,s_val),
                Paragraph(self._tr("uretim_pdf.delivery_type", default="Teslim Şekli:"),s_lbl),
                Paragraph(teslim_s,s_val)
            ],[
                Paragraph(self._tr("uretim_pdf.order_type", default="Sipariş Türü:"),s_lbl),
                Paragraph(sip_turu,s_val),
                Paragraph(self._tr("uretim_pdf.delivery_date", default="Teslim Tarihi:"),s_lbl),
                Paragraph(teslim_t,s_val)
            ]]
            if aciklama:
                info_rows.append([
                    Paragraph(self._tr("uretim_pdf.description", default="Açıklama:"),s_lbl),
                    Paragraph(aciklama,s_val),
                    Paragraph("",s_lbl),
                    Paragraph("",s_val),
                ])
            it=Table(info_rows,colWidths=[30*mm,70*mm,30*mm,50*mm])
            it.setStyle(TableStyle([("VALIGN",(0,0),(-1,-1),"TOP"),("TOPPADDING",(0,0),(-1,-1),2),("BOTTOMPADDING",(0,0),(-1,-1),2),("BACKGROUND",(0,0),(-1,-1),colors.HexColor("#eaf4fb")),("GRID",(0,0),(-1,-1),0.3,colors.HexColor("#aed6f1"))]))
            story.append(it); story.append(Spacer(1,4*mm))
            col_labels=[
                self._tr("uretim_pdf.col_index", default="#"),
                self._tr("uretim_pdf.col_model", default="Model"),
                self._tr("uretim_pdf.col_color", default="Renk"),
                self._tr("uretim_pdf.col_feature", default="Özellik"),
                self._tr("uretim_pdf.col_height", default="Boy\n(cm)"),
                self._tr("uretim_pdf.col_width", default="En\n(cm)"),
                self._tr("uretim_pdf.col_qty", default="Adet"),
                self._tr("uretim_pdf.col_area", default="m²"),
            ]
            col_w=[8*mm,32*mm,50*mm,28*mm,15*mm,15*mm,12*mm,20*mm]
            tbl_data=[[Paragraph(h,s_th) for h in col_labels]]
            toplam_m2=0.0; toplam_adet=0
            for idx,r in enumerate(self.detay_rows):
                tbl_data.append([Paragraph(str(idx+1),s_tc),Paragraph(str(r.get("model","")),s_tl),Paragraph(str(r.get("renk","")),s_tl),Paragraph(str(r.get("ozellik","")),s_tl),Paragraph(f"{r['boy']:.1f}",s_tr),Paragraph(f"{r['en']:.1f}",s_tr),Paragraph(str(r["adet"]),s_tc),Paragraph(f"{r['m2']:.4f}",s_tr)])
                toplam_m2+=r["m2"]; toplam_adet+=r["adet"]
            pt=Table(tbl_data,colWidths=col_w,repeatRows=1)
            pt.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#1a5276")),("TEXTCOLOR",(0,0),(-1,0),colors.white),("ALIGN",(0,0),(-1,-1),"CENTER"),("VALIGN",(0,0),(-1,-1),"MIDDLE"),("TOPPADDING",(0,0),(-1,-1),row_pad),("BOTTOMPADDING",(0,0),(-1,-1),row_pad),("GRID",(0,0),(-1,-1),0.3,colors.HexColor("#aed6f1")),("ROWBACKGROUNDS",(0,1),(-1,-1),[colors.white,colors.HexColor("#eaf4fb")]),("LINEBELOW",(0,0),(-1,0),1.2,colors.HexColor("#154360"))]))
            story.append(pt); story.append(Spacer(1,4*mm))
            def trow(label,val,bold=False):
                ls=ParagraphStyle("_tl",fontName=fnb if bold else fn,fontSize=10 if bold else 9,alignment=TA_LEFT)
                rs=ParagraphStyle("_tr",fontName=fnb if bold else fn,fontSize=10 if bold else 9,alignment=TA_RIGHT)
                return [Paragraph(label,ls),Paragraph(val,rs)]
            rw=55*mm
            tt=Table([
                trow(self._tr("uretim_pdf.total_qty", default="Toplam Adet:"),str(toplam_adet)),
                trow(self._tr("uretim_pdf.total_m2", default="Toplam m²:"),f"{toplam_m2:.4f} m²",bold=True)
            ],colWidths=[None,rw])
            tt.setStyle(TableStyle([("ALIGN",(1,0),(1,-1),"RIGHT"),("VALIGN",(0,0),(-1,-1),"MIDDLE"),("TOPPADDING",(0,0),(-1,-1),4),("BOTTOMPADDING",(0,0),(-1,-1),4),("LINEBELOW",(0,0),(-1,0),0.5,colors.HexColor("#aed6f1")),("LINEABOVE",(0,-1),(-1,-1),1.5,colors.HexColor("#1a5276")),("BACKGROUND",(0,-1),(-1,-1),colors.HexColor("#eaf4fb"))]))
            spacer_w=(A4[0]-30*mm)-(rw+20*mm)
            story.append(Table([[Paragraph("",s_blank),tt]],colWidths=[spacer_w,rw+20*mm],style=[("VALIGN",(0,0),(-1,-1),"TOP")]))
            story.append(Spacer(1,6*mm))
            story.append(HRFlowable(width="100%",thickness=0.5,color=colors.HexColor("#cccccc"),spaceAfter=2*mm))
            story.append(Paragraph(self._tr("uretim_pdf.footer", default="MDS Üretim Formu — Gizlidir"),s_foot))
            doc.build(story)
            try: os.startfile(path)
            except Exception: pass
            messagebox.showinfo(
                self._tr("common.success_title", default="Başarılı"),
                self._tr("uretim_pdf.created", default="Üretim formu PDF oluşturuldu:\n{path}", path=path),
                parent=self,
            )
        except Exception as e:
            logger.exception("Üretim formu hatası")
            messagebox.showerror(
                self._tr("common.error_title", default="Hata"),
                self._tr("uretim_pdf.create_error", default="Üretim formu oluşturulamadı:\n{error}", error=e),
                parent=self,
            )


    # ============================================================
    # MÜŞTERİ EKLE/GÜNCELLE (Firebird)
    # ============================================================
    def _musteri_ekle_guncelle(self):
        ad = self.cmb_musteri.get().strip()
        tel = self.ent_telefon.get().strip()
        if not ad or not tel:
            messagebox.showwarning("Eksik", "Ad ve Telefon zorunlu", parent=self)
            return
        adres_raw = self.txt_adres.get("1.0", "end").strip()
        try:
            adres_blob = adres_raw.encode('utf-8')
        except Exception as e:
            logger.debug("Adres encode hatası: %s", e)
            adres_blob = adres_raw.encode('utf-8', errors='ignore')
        try:
            fb_conn = self.db.get_firebird_conn()
            if fb_conn is None:
                messagebox.showerror("Bağlantı", "Firebird bağlantısı kurulamadı.", parent=self)
                return
            cur = fb_conn.cursor()
            cur.execute("SELECT ID FROM MUSTERILER WHERE UPPER(ADI_SOYADI)=UPPER(?)", (ad,))
            r = cur.fetchone()
            if r:
                cur.execute("UPDATE MUSTERILER SET TELEFON1=?, EPOSTA=?, ADRES=? WHERE ID=?",
                            (tel, self.ent_eposta.get(), adres_blob, r[0]))
                msg = "Müşteri güncellendi"
            else:
                cur.execute("SELECT MAX(ID) FROM MUSTERILER")
                max_row = cur.fetchone()
                new_id = int(max_row[0]) + 1 if max_row and max_row[0] is not None else 1
                cur.execute("INSERT INTO MUSTERILER (ID, ADI_SOYADI, TELEFON1, EPOSTA, ADRES) VALUES (?,?,?,?,?)",
                            (new_id, ad, tel, self.ent_eposta.get(), adres_blob))
                msg = f"Müşteri eklendi (ID: {new_id})"
            self.db.firebird_conn.commit()
            self._load_musteriler()
            messagebox.showinfo("Başarılı", msg, parent=self)
        except Exception as e:
            logger.exception("Müşteri ekle/güncelle hatası")
            messagebox.showerror("Hata", f"Müşteri kaydedilemedi:\n{e}", parent=self)

    # ============================================================
    # YARDIMCI METODLAR
    # ============================================================
    def _set_status(self, msg: str):
        try:
            self.lbl_status.config(text=msg)
        except Exception as e:
            logger.debug("Status güncelleme hatası: %s", e)

    def apply_onay_lock(self, onay_durumu: str):
        KILITLI_DURUMLAR = {"ONAYLANDI", "TAMAM", "KAPALI"}
        kilitli = (onay_durumu or "").upper().strip() in KILITLI_DURUMLAR
        self.form_locked = kilitli
        state = "disabled" if kilitli else "normal"
        for btn_name in ["btn_kaydet", "btn_siparis_onay", "btn_sablondan_yukle", "btn_ekle", "btn_duzenle", "btn_sil"]:
            if hasattr(self, btn_name):
                try:
                    getattr(self, btn_name).config(state=state)
                except Exception as e:
                    logger.debug("Buton state hatası (%s): %s", btn_name, e)
        for cmb in [self.cmb_musteri, self.cmb_teslim, self.cmb_siparis_turu]:
            try:
                cmb.config(state="disabled" if kilitli else "normal")
            except Exception as e:
                logger.debug("Combobox state hatası: %s", e)
        for cmb in [self.cmb_model, self.cmb_renk, self.cmb_ozellik]:
            try: cmb.config(state="disabled" if kilitli else "normal")
            except Exception as e: logger.debug("Combobox state hatası: %s", e)
        for ent in [self.ent_telefon, self.ent_eposta, self.ent_sip_tarih, self.ent_teslim_tarih, self.ent_iskonto,
                    self.ent_birim_fiyat, self.ent_boy, self.ent_en, self.ent_adet, self.ent_m2]:
            try: ent.config(state=state)
            except Exception as e: logger.debug("Entry state hatası: %s", e)
        try:
            self.txt_adres.config(state=state)
        except Exception as e:
            logger.debug("Text adres state hatası: %s", e)
        self._set_status(f"Sipariş {'KİLİTLİ' if kilitli else 'AÇIK'}")

    def _repair_legacy_order_meta(
        self,
        siparis_no: str,
        is_approved: bool,
        siparis_turu: str,
        teslim_sekli: str,
        header_siparis_turu: str,
        header_teslim_sekli: str,
    ):
        repaired_tur = (siparis_turu or "").strip()
        repaired_teslim = (teslim_sekli or "").strip()
        header_tur = (header_siparis_turu or "").strip()
        header_teslim = (header_teslim_sekli or "").strip()

        if is_approved and not repaired_tur:
            repaired_tur = "NORMALNO"

        need_header_tur = bool(repaired_tur and not header_tur)
        need_header_teslim = bool(repaired_teslim and not header_teslim)
        need_detail_tur = bool(repaired_tur)
        need_detail_teslim = bool(repaired_teslim)

        if not any((need_header_tur, need_header_teslim, need_detail_tur, need_detail_teslim)):
            return repaired_tur, repaired_teslim

        conn = None
        cur = None
        try:
            conn = self.db.get_sql_conn()
            cur = conn.cursor()
            if need_header_tur:
                cur.execute(
                    """
                    UPDATE SIPARISLER
                    SET SIPARISTURU = ?
                    WHERE SIPARISNO = ?
                      AND ISNULL(LTRIM(RTRIM(SIPARISTURU)), '') = ''
                    """,
                    (repaired_tur, siparis_no),
                )
            if need_header_teslim:
                cur.execute(
                    """
                    UPDATE SIPARISLER
                    SET TESLIMSEKLI = ?
                    WHERE SIPARISNO = ?
                      AND ISNULL(LTRIM(RTRIM(TESLIMSEKLI)), '') = ''
                    """,
                    (repaired_teslim, siparis_no),
                )
            if need_detail_tur:
                cur.execute(
                    """
                    UPDATE SIPAYRINTI
                    SET SIPARISTURU = ?
                    WHERE SIPARISNO = ?
                      AND ISNULL(LTRIM(RTRIM(SIPARISTURU)), '') = ''
                    """,
                    (repaired_tur, siparis_no),
                )
            if need_detail_teslim:
                cur.execute(
                    """
                    UPDATE SIPAYRINTI
                    SET TESLIMSEKLI = ?
                    WHERE SIPARISNO = ?
                      AND ISNULL(LTRIM(RTRIM(TESLIMSEKLI)), '') = ''
                    """,
                    (repaired_teslim, siparis_no),
                )
            conn.commit()
        except Exception as e:
            logger.debug("Eski sipariş meta backfill atlandı (%s): %s", siparis_no, e)
        finally:
            if cur:
                try:
                    cur.close()
                except Exception:
                    pass
        return repaired_tur, repaired_teslim


    def _sql_col(self, col_name):
        """
        SQL Server kolon adını güvenli [] içine alır.
        Örnek: SIPARISNO -> [SIPARISNO]
        """
        return "[" + str(col_name).replace("]", "]]" ) + "]"

    def _get_table_columns_with_types(self, cur, table_name: str):
        """
        Tablo kolonlarını {orijinal_kolon_adi: data_type} şeklinde döndürür.
        INFORMATION_SCHEMA kullandığı için SQL Server 2008 ile uyumludur.
        """
        table_name = str(table_name or "").strip()
        if not table_name:
            return {}
        try:
            cur.execute(
                """
                SELECT COLUMN_NAME, DATA_TYPE
                FROM INFORMATION_SCHEMA.COLUMNS
                WHERE TABLE_NAME = ?
                """,
                (table_name,),
            )
            rows = cur.fetchall()
            return {str(r[0]): str(r[1]).lower() for r in rows}
        except Exception as exc:
            logger.debug("%s kolonları okunamadı: %s", table_name, exc)
            return {}

    def _build_safe_lookup_where(self, cur, table_name: str, raw_value, primary_col: str = "SIPARISNO", extra_candidates=None):
        """
        F19187 gibi harfli fiş/belge kodları geldiğinde int SIPARISNO ile doğrudan
        karşılaştırma yapıp SQL Server 245 dönüşüm hatasına düşmemek için güvenli WHERE üretir.

        Mantık:
          - Değer sadece rakamsa önce gerçek kolon tipi uygunsa indexli eşleşme eklenir.
          - Her aday kolon ayrıca NVARCHAR'a çevrilerek karşılaştırılır; böylece int kolon
            F19187'ye çevrilmeye çalışılmaz, kolon metne çevrilir.
          - Harfli değerlerde FISNO/BELGENO/EVRAKNO/FATURANO/SIPARIS_NO gibi metin kolonları da aranır.
        """
        raw = "" if raw_value is None else str(raw_value).strip()
        if not raw:
            return "1 = 0", []

        cols = self._get_table_columns_with_types(cur, table_name)
        if not cols:
            return "1 = 0", []

        upper_map = {name.upper(): name for name in cols.keys()}
        numeric_types = {"bigint", "int", "smallint", "tinyint", "numeric", "decimal"}
        text_types = {"varchar", "nvarchar", "char", "nchar", "text", "ntext"}
        where_parts = []
        params = []
        used_cols = set()
        is_numeric = bool(re.fullmatch(r"\d+", raw))

        def add_raw_compare(col_name):
            if not col_name or col_name in used_cols:
                return
            used_cols.add(col_name)
            where_parts.append(
                "LTRIM(RTRIM(CONVERT(NVARCHAR(255), {col}))) = ?".format(
                    col=self._sql_col(col_name)
                )
            )
            params.append(raw)

        primary_real = upper_map.get(str(primary_col or "SIPARISNO").upper())

        # KRİTİK FIX:
        # Değer sadece rakamsa bu değer gerçek SIPARISNO'dur.
        # Eski geniş OR araması FISNO/BELGENO/REFNO gibi başka kolonları da taradığı için
        # SELECT TOP 1 bazen başka siparişi döndürebiliyordu.
        # Bu yüzden rakamsal sipariş no geldiğinde SADECE ana SIPARISNO kolonunda ara.
        if is_numeric and primary_real:
            dtype = cols.get(primary_real, "").lower()
            if dtype in numeric_types:
                return "{col} = ?".format(col=self._sql_col(primary_real)), [int(raw)]
            return (
                "LTRIM(RTRIM(CONVERT(NVARCHAR(255), {col}))) = ?".format(
                    col=self._sql_col(primary_real)
                ),
                [raw],
            )

        # Ana kolonu her durumda metne çevirip güvenli karşılaştır.
        if primary_real:
            add_raw_compare(primary_real)

        priority_names = [
            primary_col,
            "FISNO", "FIS_NO", "FIS_NO_TEXT", "FISNO_TEXT",
            "FATURANO", "FATURA_NO", "FATURA", "FATURA_SERI_NO",
            "BELGENO", "BELGE_NO", "BELGEKODU", "BELGE_KODU",
            "EVRAKNO", "EVRAK_NO", "EVRAKKODU", "EVRAK_KODU",
            "SIPARIS_NO", "SIPARISNO_TEXT", "SIPARISKODU", "SIPARIS_KODU",
            "ORDERNO", "ORDER_NO", "REFERANSNO", "REFERANS_NO", "REFNO", "REF_NO",
            "KAYITNO", "KAYIT_NO", "CARI_FISNO", "CARI_FIS_NO",
        ]
        if extra_candidates:
            priority_names.extend(list(extra_candidates))

        for key in priority_names:
            real = upper_map.get(str(key or "").upper())
            if real:
                add_raw_compare(real)

        # Harfli değerlerde adı NO/FIS/BELGE/EVRAK/KOD/REF/SIPARIS/FATURA içeren metin kolonlarını da tara.
        if not is_numeric:
            tokens = ("NO", "FIS", "BELGE", "EVRAK", "KOD", "REF", "SIPARIS", "FATURA")
            for col_name, data_type in cols.items():
                col_upper = col_name.upper()
                if data_type.lower() not in text_types:
                    continue
                if any(token in col_upper for token in tokens):
                    add_raw_compare(col_name)

        if not where_parts:
            return "1 = 0", []
        return " OR ".join(where_parts), params

    def _execute_siparis_lookup(self, cur, siparis_no):
        """
        SIPARISLER başlık kaydını güvenli şekilde bulur.
        Eski hata: WHERE SIPARISNO = 'F19187' int dönüşüm hatası veriyordu.
        """
        where_sql, params = self._build_safe_lookup_where(
            cur,
            "SIPARISLER",
            siparis_no,
            primary_col="SIPARISNO",
        )
        cur.execute(
            """
            SELECT TOP 1 *
            FROM SIPARISLER WITH (NOLOCK)
            WHERE {where_sql}
            """.format(where_sql=where_sql),
            tuple(params),
        )

    def _fetch_siparis_detail_rows(self, cur, resolved_siparis_no, original_lookup_value=None):
        """
        SIPAYRINTI satırlarını güvenli şekilde yükler.
        Önce gerçek SIPARISNO denenir; boş kalırsa kullanıcının girdiği F19187 gibi değer de denenir.
        """
        values_to_try = []
        for val in (resolved_siparis_no, original_lookup_value):
            s = "" if val is None else str(val).strip()
            if s and s not in values_to_try:
                values_to_try.append(s)

        last_description = None
        for val in values_to_try:
            where_sql, params = self._build_safe_lookup_where(
                cur,
                "SIPAYRINTI",
                val,
                primary_col="SIPARISNO",
            )
            cur.execute(
                """
                SELECT *
                FROM SIPAYRINTI WITH (NOLOCK)
                WHERE {where_sql}
                """.format(where_sql=where_sql),
                tuple(params),
            )
            rows = cur.fetchall()
            last_description = cur.description
            if rows:
                return rows, last_description

        # Hiç satır yoksa son denemenin kolon bilgisini yine döndürmeye çalış.
        return [], last_description or cur.description

    def siparis_yukle(self, siparis_no: str):
        if not siparis_no:
            return
        # İkinci savunma katmanı: bootstrap henüz çalışmadıysa bayrağı yenile.
        self._skip_auto_new_sipno_once = True
        self.is_loading = True
        try:
            requested_siparis_no = str(siparis_no).strip()
            cur = self.db.get_sql_conn().cursor()
            self._execute_siparis_lookup(cur, requested_siparis_no)
            header_row = cur.fetchone()
            if not header_row:
                messagebox.showerror("Hata", f"{siparis_no} numaralı sipariş bulunamadı.")
                self.is_loading = False
                return
            col_names = [c[0].upper() for c in cur.description]
            h_data = dict(zip(col_names, header_row))
            resolved_siparis_no = str(h_data.get("SIPARISNO") or requested_siparis_no).strip()
            if not resolved_siparis_no:
                resolved_siparis_no = requested_siparis_no

            self._temizle_form()
            self.current_siparis_no = resolved_siparis_no

            self.lbl_siparis_no.config(text=resolved_siparis_no)
            self.lbl_barcode.config(text=f"*{resolved_siparis_no}*")
            if requested_siparis_no != resolved_siparis_no:
                self._set_status(f"✓ {requested_siparis_no} kaydı {resolved_siparis_no} sipariş no ile açıldı")

            musteri_adi = h_data.get("MUSTERI", "")
            self.cmb_musteri.set(musteri_adi)
            self._resolve_current_musteri(refresh_ui=True)
            self._check_bayi_customer(musteri_adi)

            def _fmt_tarih(v):
                if not v:
                    return ""
                if isinstance(v, datetime):
                    return v.strftime("%d.%m.%Y %H:%M")
                s = str(v).strip()
                for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d",
                            "%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M", "%d.%m.%Y"):
                    try:
                        return datetime.strptime(s[:len(fmt)], fmt).strftime("%d.%m.%Y %H:%M")
                    except Exception:
                        pass
                return s[:16]

            def _coal(*keys):
                for k in keys:
                    v = h_data.get(str(k).upper())
                    if v:
                        return v
                return None

            s_tar = _coal("SIPARISTARIHI_Tarih", "SIPARISTARIHI")
            t_tar = _coal("TESLIMTARIHI_Tarih",  "TESLIMTARIHI")
            o_tar = _coal("ONAY_DT", "ONAYTARIHI")

            if s_tar:
                self.ent_sip_tarih.delete(0, tk.END)
                self.ent_sip_tarih.insert(0, _fmt_tarih(s_tar))
            if t_tar:
                self.ent_teslim_tarih.delete(0, tk.END)
                self.ent_teslim_tarih.insert(0, _fmt_tarih(t_tar))
            if o_tar and hasattr(self, "ent_onay_tarih"):
                self.ent_onay_tarih.config(state="normal")
                self.ent_onay_tarih.delete(0, tk.END)
                self.ent_onay_tarih.insert(0, _fmt_tarih(o_tar))
                self.ent_onay_tarih.config(state="readonly")
            # Onaylı sipariş: DB değeri gelir. Onaysız: boş gelsin
            _header_sip_tur_db = str(h_data.get("SIPARISTURU") or "").strip()
            _header_teslim_db = str(h_data.get("TESLIMSEKLI") or "").strip()
            _sip_tur_db = _header_sip_tur_db
            _teslim_db  = str(
                h_data.get("TESLIMSEKLI")
                or h_data.get("TESLIMAT")
                or h_data.get("KARGO")
                or ""
            ).strip()
            _aciklama_db = str(h_data.get("ACIKLAMA") or "").strip()
            _bid_db = str(h_data.get("BID") or "").strip()
            _onay_db    = str(h_data.get("ONAY") or "").strip().upper()
            # ONAY_DT de kontrol et — ONAY alanı bazen farklı formatta gelebilir
            _onay_dt    = h_data.get("ONAY_DT")
            _is_onaylandi = (
                _onay_db in ("ONAYLANDI", "TAMAM")
                or _onay_dt is not None
                or bool(h_data.get("ONAYTARIHI", ""))
            )
            if _sip_tur_db:
                vals = list(self.cmb_siparis_turu["values"] or [])
                if _sip_tur_db not in vals:
                    vals.append(_sip_tur_db)
                    self.cmb_siparis_turu.configure(values=vals)
                self.cmb_siparis_turu.set(_sip_tur_db)
            if _teslim_db:
                vals = list(self.cmb_teslim["values"] or [])
                if _teslim_db not in vals:
                    vals.append(_teslim_db)
                self.cmb_teslim.configure(values=vals)
                self.cmb_teslim.set(_teslim_db)
            if "ACIKLAMA" in h_data:
                self.ent_aciklama.delete(0, tk.END)
                self.ent_aciklama.insert(0, _aciklama_db)
            if "BID" in h_data:
                self.ent_bid.delete(0, tk.END)
                self.ent_bid.insert(0, _bid_db)
            isk_tl = h_data.get("ISKONTO_TL") or h_data.get("ISKONTOTL") or 0.0
            self.ent_iskonto.delete(0, tk.END)
            self.ent_iskonto.insert(0, format_currency(isk_tl, no_symbol=True))
            # TELEFON, Eposta, ADRES yükle
            _tel = str(h_data.get("TELEFON") or "").strip()
            _epo = str(h_data.get("Eposta") or h_data.get("EPOSTA") or "").strip()
            _adr = str(h_data.get("ADRES") or "").strip()
            if _tel and hasattr(self, "ent_telefon"):
                self.ent_telefon.delete(0, tk.END)
                self.ent_telefon.insert(0, _tel)
            if _epo and hasattr(self, "ent_eposta"):
                self.ent_eposta.delete(0, tk.END)
                self.ent_eposta.insert(0, _epo)
            if _adr and hasattr(self, "txt_adres"):
                self.txt_adres.delete("1.0", tk.END)
                self.txt_adres.insert("1.0", _adr)

            detail_rows, detail_description = self._fetch_siparis_detail_rows(cur, resolved_siparis_no, requested_siparis_no)
            d_col_names = [c[0].upper() for c in (detail_description or [])]
            for row in detail_rows:
                d_data = dict(zip(d_col_names, row))
                if not _sip_tur_db:
                    _sip_tur_db = str(d_data.get("SIPARISTURU") or "").strip()
                if not _teslim_db:
                    _teslim_db = str(d_data.get("TESLIMSEKLI") or "").strip()
                if _sip_tur_db and _teslim_db:
                    break
            _sip_tur_db, _teslim_db = self._repair_legacy_order_meta(
                siparis_no=resolved_siparis_no,
                is_approved=_is_onaylandi,
                siparis_turu=_sip_tur_db,
                teslim_sekli=_teslim_db,
                header_siparis_turu=_header_sip_tur_db,
                header_teslim_sekli=_header_teslim_db,
            )
            if _sip_tur_db:
                vals = list(self.cmb_siparis_turu["values"] or [])
                if _sip_tur_db not in vals:
                    vals.append(_sip_tur_db)
                    self.cmb_siparis_turu.configure(values=vals)
                self.cmb_siparis_turu.set(_sip_tur_db)
            if _teslim_db:
                vals = list(self.cmb_teslim["values"] or [])
                if _teslim_db not in vals:
                    vals.append(_teslim_db)
                    self.cmb_teslim.configure(values=vals)
                self.cmb_teslim.set(_teslim_db)
            self.detay_rows = []
            row_id_counter = 1
            for row in detail_rows:
                d_data = dict(zip(d_col_names, row))
                v = {
                    "id": row_id_counter,
                    "sipno": resolved_siparis_no,
                    "model": d_data.get("MODEL", ""),
                    "renk": d_data.get("RENK", ""),
                    "ozellik": d_data.get("OZELLIK", "-"),
                    "boy": float(d_data.get("BOY", 0)),
                    "en": float(d_data.get("EN", 0)),
                    "adet": int(d_data.get("ADET", 0)),
                    "m2": float(d_data.get("M2", 0)),
                    "birim_fiyat": float(d_data.get("M2FIYATI", 0)),
                    "toplam": float(d_data.get("TUTARI", 0)),
                    "teslim_sekli": _teslim_db,
                    "siparis_turu": _sip_tur_db,
                    "aciklama": _aciklama_db,
                    "bid": _bid_db,
                }
                self.detay_rows.append(v)
                tag = 'cift_satir' if len(self.tree.get_children()) % 2 == 0 else 'tek_satir'
                self.tree.insert("", "end", tags=(tag,), values=(
                    v["id"], v["sipno"], v["model"], v["renk"], v["ozellik"],
                    f"{v['boy']:.1f}", f"{v['en']:.1f}", v["adet"],
                    format_number(v['m2']), format_number(v['birim_fiyat']), format_number(v['toplam']),
                    v["teslim_sekli"], v["siparis_turu"], v["aciklama"],
                    v["bid"]
                ))
                row_id_counter += 1

            # Önbelleği yenile (ayar tablosu güncel olabilir)
            self._load_ayar_cache()
            self._hesapla_toplamlar()

            onay_durumu = h_data.get("ONAY", "")
            if onay_durumu:
                _ot = _fmt_tarih(o_tar) if o_tar else ""
                _s1 = f"Durum: {onay_durumu}" + (f"  {_ot}" if _ot else "")
                _s2p = []
                if _sip_tur_db: _s2p.append(_sip_tur_db)
                if _teslim_db:  _s2p.append(_teslim_db)
                _s2 = "   │   ".join(_s2p)
                self.lbl_onay_bilgi.config(text=_s1 + ("\n" + _s2 if _s2 else ""))
                if hasattr(self, "lbl_onay_bilgi_durum"):
                    self.lbl_onay_bilgi_durum.config(text=_s1 + ("\n" + _s2 if _s2 else ""))
            self.apply_onay_lock(onay_durumu)
            self.is_saved = True
            self.degisiklik_var = False
            self.btn_ekle.config(text="➕ EKLE", command=self._ekle_detay)
        except Exception as e:
            logger.exception("Sipariş yüklenirken hata")
            messagebox.showerror("Hata", f"Sipariş yüklenemedi:\n{e}")
        finally:
            self.is_loading = False
            self.after(100, self._goster_stok_bilgi)

    def _temizle_form(self):
        self.cmb_musteri.set("")
        self.cmb_teslim.set("")
        self.cmb_siparis_turu.set("")
        self.cmb_ozellik.set("-")
        self.ent_telefon.delete(0, tk.END)
        self.ent_eposta.delete(0, tk.END)
        self.txt_adres.delete("1.0", tk.END)
        self.ent_aciklama.delete(0, tk.END)
        self.ent_bid.delete(0, tk.END)
        self.lbl_limit.config(text="Limit: 0")
        self.lbl_bakiye.config(text="Bakiye: 0")
        self.ent_sip_tarih.delete(0, tk.END)
        self.ent_sip_tarih.insert(0, datetime.now().strftime("%d.%m.%Y %H:%M"))
        self.ent_teslim_tarih.delete(0, tk.END)
        # current_siparis_no sıfırlanır → _generate_siparis_no_ui yeni sipariş için
        # çalışabilir. siparis_yukle çağrısı bu değeri hemen resolve_siparis_no ile
        # doldurduğu için yüklü sipariş üzerine yazma riski kalmaz.
        self.current_siparis_no = None
        if hasattr(self, "ent_onay_tarih"):
            self.ent_onay_tarih.config(state="normal")
            self.ent_onay_tarih.delete(0, tk.END)
            self.ent_onay_tarih.config(state="readonly")
        self.tree.delete(*self.tree.get_children())
        self.detay_rows = []
        self.ent_iskonto.delete(0, tk.END)
        self.ent_iskonto.insert(0, "0,00")
        self._hesapla_toplamlar()
        self.current_musteri_id = None
        self.is_saved = True
        self.degisiklik_var = False
        self.form_locked = False
        self.auto_discount_by_customer = False
        self.current_manual_discount_pct = 0.0
        self.btn_bayi_iskonto.config(text=f"Bayi İskontosu (%{BAYI_ISKONTO_PCT})", bg="#95a5a6")
        self.lbl_barcode.config(text="")

    def _install_speed_indexes(self):
        """Sipariş formunun sık kullandığı arama/yükleme alanları için güvenli index oluşturur."""
        if messagebox.askyesno(
            "Index Oluştur",
            "Sipariş formu hız indexleri oluşturulsun mu?\n\n"
            "Bu işlem mevcut index varsa atlar. İlk çalıştırma birkaç dakika sürebilir.",
            parent=self,
        ) is False:
            return

        try:
            if hasattr(self, "btn_index"):
                self.btn_index.config(state="disabled", text="⚡ INDEX...")
        except Exception:
            pass
        self.is_loading = True
        self._start_form_loading("Indexler hazırlanıyor", 1)

        def _worker():
            created = []
            skipped = []
            errors = []

            def qname(name):
                return "[" + str(name).replace("]", "]]" ) + "]"

            def has_table(cur, table):
                cur.execute("SELECT 1 FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_NAME = ?", (table,))
                return cur.fetchone() is not None

            def has_col(cur, table, col):
                cur.execute("SELECT 1 FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME = ? AND COLUMN_NAME = ?", (table, col))
                return cur.fetchone() is not None

            def index_exists(cur, name):
                cur.execute("SELECT 1 FROM sys.indexes WHERE name = ?", (name,))
                return cur.fetchone() is not None

            def create_index(cur, table, cols, name, include_cols=None):
                if not has_table(cur, table):
                    skipped.append(f"{table}: tablo yok")
                    return
                cols = [c for c in cols if has_col(cur, table, c)]
                if not cols:
                    skipped.append(f"{name}: kolon yok")
                    return
                include_cols = [c for c in (include_cols or []) if c not in cols and has_col(cur, table, c)]
                if index_exists(cur, name):
                    skipped.append(f"{name}: zaten var")
                    return
                include_sql = ""
                if include_cols:
                    include_sql = " INCLUDE (" + ", ".join(qname(c) for c in include_cols) + ")"
                sql = (
                    f"CREATE NONCLUSTERED INDEX {qname(name)} ON dbo.{qname(table)} "
                    f"(" + ", ".join(qname(c) for c in cols) + ")" + include_sql
                )
                cur.execute(sql)
                created.append(name)

            try:
                conn = self.db.get_sql_conn()
                try:
                    conn.timeout = 600
                except Exception:
                    pass
                cur = conn.cursor()

                create_index(cur, "SIPARISLER", ["SIPARISNO"], "IX_MDS_SIPARIS_FORM_SIPARISNO",
                             ["MUSTERI", "ONAY", "ONAY_DT", "SIPARISTARIHI_Tarih", "TESLIMTARIHI_Tarih", "SIPARISTURU", "TESLIMSEKLI", "KARGO", "IPTAL"])
                create_index(cur, "SIPAYRINTI", ["SIPARISNO"], "IX_MDS_SIPARIS_FORM_DETAY_SIPARISNO",
                             ["MODEL", "RENK", "OZELLIK", "BOY", "EN", "ADET", "M2", "M2FIYATI", "TUTARI", "SIPARISTURU", "TESLIMSEKLI"])

                create_index(cur, "MUSTERILER", ["MUSTERI"], "IX_MDS_SIPARIS_FORM_MUSTERILER_MUSTERI")
                create_index(cur, "MUSTERILER", ["MUSTERIADI"], "IX_MDS_SIPARIS_FORM_MUSTERILER_MUSTERIADI")
                create_index(cur, "MUSTERILER", ["ADI_SOYADI"], "IX_MDS_SIPARIS_FORM_MUSTERILER_ADI_SOYADI")
                create_index(cur, "MODELLER", ["Alan1"], "IX_MDS_SIPARIS_FORM_MODELLER_ALAN1")
                create_index(cur, "RENKLER", ["RENKADI"], "IX_MDS_SIPARIS_FORM_RENKLER_RENKADI")
                create_index(cur, "AYAR", ["TESLIMSEKLI"], "IX_MDS_SIPARIS_FORM_AYAR_TESLIMSEKLI")
                create_index(cur, "AYAR", ["SIPARISTURU"], "IX_MDS_SIPARIS_FORM_AYAR_SIPARISTURU")
                create_index(cur, "AYAR", ["OZELLIK"], "IX_MDS_SIPARIS_FORM_AYAR_OZELLIK")

                try:
                    cur.execute("UPDATE STATISTICS SIPARISLER")
                    cur.execute("UPDATE STATISTICS SIPAYRINTI")
                    if has_table(cur, "MUSTERILER"):
                        cur.execute("UPDATE STATISTICS MUSTERILER")
                except Exception as stat_exc:
                    skipped.append(f"istatistik: {stat_exc}")

                try:
                    conn.commit()
                except Exception:
                    pass
                try:
                    cur.close()
                except Exception:
                    pass
            except Exception as exc:
                errors.append(str(exc))

            def _done():
                self.is_loading = False
                self._stop_form_loading("Index işlemi tamamlandı")
                try:
                    if hasattr(self, "btn_index"):
                        self.btn_index.config(state="normal", text="⚡ INDEX")
                except Exception:
                    pass

                msg = []
                if created:
                    msg.append("Oluşturulan indexler:\n" + "\n".join("✓ " + x for x in created))
                if skipped:
                    msg.append("Atlananlar:\n" + "\n".join("• " + x for x in skipped[:12]))
                if errors:
                    msg.append("Hatalar:\n" + "\n".join(errors))
                messagebox.showinfo("Index İşlemi", "\n\n".join(msg) if msg else "Index işlemi tamamlandı.", parent=self)

            self._safe_after(_done)

        threading.Thread(target=_worker, daemon=True).start()


    def _on_closing(self):
        try:
            self.unbind_all("<MouseWheel>")
        except Exception:
            pass
        try:
            if self._form_loading_after_id:
                self.after_cancel(self._form_loading_after_id)
                self._form_loading_after_id = None
        except Exception:
            pass
        try:
            if self._ui_drain_job:
                self.after_cancel(self._ui_drain_job)
                self._ui_drain_job = None
        except Exception:
            pass
        if not self.is_saved and self.detay_rows:
            if not messagebox.askyesno("Çıkış", "Kaydedilmemiş veriler var. Yine de çıkılsın mı?", parent=self):
                return
        self.withdraw()
        try:
            if self.ozet_form and self.ozet_form.winfo_exists():
                self.ozet_form.deiconify(); self.ozet_form.lift(); self.ozet_form.focus_force()
        except Exception:
            pass

    def _ana_menu(self):
        try:
            self.unbind_all("<MouseWheel>")
        except Exception:
            pass
        if not self.is_saved and self.detay_rows:
            if not messagebox.askyesno("Çıkış", "Kaydedilmemiş veriler var. Yine de ana menüye dön?", parent=self):
                return
        self.withdraw()
        try:
            if self.ozet_form and self.ozet_form.winfo_exists():
                self.ozet_form.deiconify(); self.ozet_form.lift(); self.ozet_form.focus_force()
            elif self.parent and self.parent.winfo_exists():
                self.parent.deiconify(); self.parent.lift()
        except Exception:
            pass


if __name__ == "__main__":
    root = tk.Tk()
    class MockDB:
        access_conn = None
        firebird_conn = None
    open_siparis_form(root, MockDB())
    root.mainloop()

# ==== FINAL OVERRIDE: ORIGINAL STOK FORM + FIREBIRD DETAIL START ====
try:
    from core.order_workflow_service import (
        OrderWorkflowService as _OWS,
        InsufficientStockError as _InsufficientStockError,
    )
except Exception:
    _OWS = None
    _InsufficientStockError = None

def _patched_workflow_service(self):
    svc = getattr(self, "_patched_workflow_service_instance", None)
    if svc is None and _OWS is not None:
        svc = _OWS(self.db)
        self._patched_workflow_service_instance = svc
    return svc

def _patched_open_original_stock_form(self, issue_items):
    try:
        from ui.stok_takip_form import StokTakipForm
        win = StokTakipForm(self, self.db)

        if issue_items:
            first = issue_items[0]
            urun_kodu = str(first.get("urun_kodu", "") or "").strip()
            eksik_miktar = str(first.get("eksik", first.get("gerekli", 0)) or "").strip()

            # Orijinal stok formundaki gerçek alanlar
            if hasattr(win, "var_urun_kodu"):
                win.var_urun_kodu.set(urun_kodu)

            if hasattr(win, "var_miktar"):
                win.var_miktar.set(eksik_miktar)

            if hasattr(win, "var_islem_tip"):
                win.var_islem_tip.set("GIRIS")

            if hasattr(win, "var_aciklama"):
                win.var_aciklama.set(
                    f"Eksik stok tamamlama | Sipariş {getattr(self, 'current_siparis_no', '')}"
                )

            if hasattr(win, "var_hareket_tarih"):
                from datetime import datetime
                win.var_hareket_tarih.set(datetime.now().strftime("%Y-%m-%d"))

            # Hareket geçmişi filtresi de dolsun
            if hasattr(win, "var_filtre_kod"):
                win.var_filtre_kod.set(urun_kodu)

            # Açılınca stok kartında ilgili ürünü otomatik seç
            try:
                if hasattr(win, "_load_stok"):
                    win._load_stok()
            except Exception:
                pass

            try:
                if hasattr(win, "tree_stok") and win.tree_stok:
                    for iid in win.tree_stok.get_children():
                        vals = win.tree_stok.item(iid, "values")
                        if vals and str(vals[0]).strip() == urun_kodu:
                            win.tree_stok.selection_set(iid)
                            win.tree_stok.focus(iid)
                            win.tree_stok.see(iid)
                            try:
                                if hasattr(win, "_on_stok_select"):
                                    win._on_stok_select(None)
                            except Exception:
                                pass
                            break
            except Exception:
                pass

        return win

    except Exception as e:
        messagebox.showerror("Hata", f"Stok takip formu açılamadı:\n{e}", parent=self)
        return None

def _patched_collect_live_totals(self):
    rows = list(getattr(self, "detay_rows", []) or [])
    toplam_m2 = sum(float(r.get("m2") or 0) for r in rows)
    toplam_adet = sum(int(r.get("adet") or 0) for r in rows)
    kapak_toplam = sum(float(r.get("toplam") or 0) for r in rows)
    m2_kapak_sayi = (toplam_adet / toplam_m2) if toplam_m2 > 0 else 0.0

    try:
        acil_fiyat = float(self._calc_extra("acil", toplam_m2, kapak_toplam))
    except Exception:
        acil_fiyat = 0.0
    try:
        kargo_fiyat = float(self._calc_extra("kargo", toplam_m2, kapak_toplam))
    except Exception:
        kargo_fiyat = 0.0
    try:
        kapak_farki = float(self._calc_extra("kapak_fark", m2_kapak_sayi, kapak_toplam))
    except Exception:
        kapak_farki = 0.0

    if 0 < toplam_m2 < 0.5:
        kapak_farki += kapak_toplam * 0.30
    elif 0.5 <= toplam_m2 < 1.0:
        kapak_farki += kapak_toplam * 0.15

    genel_toplam = kapak_toplam + acil_fiyat + kargo_fiyat + kapak_farki

    try:
        isk_tl = float(parse_tr_number(self.ent_iskonto.get()))
    except Exception:
        isk_tl = 0.0
    isk_tl = max(0.0, min(isk_tl, genel_toplam))

    isk_pct = (isk_tl / genel_toplam * 100.0) if genel_toplam > 0 else 0.0
    ara_toplam = genel_toplam - isk_tl
    dds = ara_toplam * DEFAULT_KDV_ORAN
    dds_dahil_toplam = ara_toplam + dds

    return {
        "toplam_m2": round(toplam_m2, 4),
        "toplam_adet": int(toplam_adet),
        "kapak_toplam": round(kapak_toplam, 2),
        "m2_kapak_sayi": round(m2_kapak_sayi, 6),
        "acil_fiyat": round(acil_fiyat, 2),
        "kargo_fiyat": round(kargo_fiyat, 2),
        "kapak_farki": round(kapak_farki, 2),
        "genel_toplam": round(genel_toplam, 2),
        "iskonto_tl": round(isk_tl, 2),
        "iskonto_pct": round(isk_pct, 6),
        "ara_toplam": round(ara_toplam, 2),
        "dds": round(dds, 2),
        "dds_dahil_toplam": round(dds_dahil_toplam, 2),
    }


def _patched_sync_sql_totals_from_ui(self, teslim_dt=None):
    sip_no = getattr(self, "current_siparis_no", None)
    if not sip_no:
        return {"ok": False, "message": "Sipariş no yok."}

    live = _patched_collect_live_totals(self)
    conn = self.db.get_sql_conn()
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM SIPARISLER WHERE SIPARISNO = ?", (sip_no,))
    exists = cur.fetchone()[0] > 0
    if not exists:
        try:
            cur.close()
        except Exception:
            pass
        return {"ok": False, "message": "Sipariş SQL tarafında bulunamadı.", "live": live}

    try:
        siparis_turu = getattr(self.cmb_siparis_turu, "get", lambda: "")().strip()
    except Exception:
        siparis_turu = ""
    try:
        teslim_sekli = getattr(self.cmb_teslim, "get", lambda: "")().strip()
    except Exception:
        teslim_sekli = ""
    try:
        aciklama = getattr(self.ent_aciklama, "get", lambda: "")().strip()
    except Exception:
        aciklama = ""
    try:
        bid = getattr(self.ent_bid, "get", lambda: "")().strip()
    except Exception:
        bid = ""
    try:
        telefon = getattr(self.ent_telefon, "get", lambda: "")().strip()
    except Exception:
        telefon = ""
    try:
        eposta = getattr(self.ent_eposta, "get", lambda: "")().strip()
    except Exception:
        eposta = ""
    try:
        adres = self.txt_adres.get("1.0", "end").strip()
    except Exception:
        adres = ""

    params = [
        siparis_turu,
        teslim_sekli,
        live["toplam_adet"], live["toplam_m2"], live["toplam_m2"], live["toplam_adet"], live["m2_kapak_sayi"],
        live["kapak_toplam"], live["acil_fiyat"], live["kargo_fiyat"], live["kapak_farki"],
        live["genel_toplam"], live["iskonto_pct"], live["iskonto_tl"], live["iskonto_pct"], live["iskonto_tl"],
        live["ara_toplam"], live["dds"], live["dds"], live["dds_dahil_toplam"],
        aciklama, bid, telefon, eposta, adres,
    ]
    sql = """
        UPDATE SIPARISLER
        SET SIPARISTURU=?, TESLIMSEKLI=?,
            ADET=?, M2=?, TOPLAMM2=?, KAPAKADET=?, M2KAPAKSAYISI=?,
            KAPAKTOPLAMI=?, ACILFIYATI=?, KARGOFIYATI=?, M2KAPAKFARKI=?,
            TOPFIYAT=?, ISKONTO=?, ISKONTOTL=?, ISKONTO_PCT=?, ISKONTO_TL=?,
            ARATOPLAM=?, KDV=?, DDS=?, DDSDAHILTOPLAM=?,
            ACIKLAMA=?, BID=?, TELEFON=?, Eposta=?, ADRES=?
    """
    if teslim_dt is not None:
        try:
            tes_tarih_str = teslim_dt.strftime("%d.%m.%Y %H:%M")
        except Exception:
            tes_tarih_str = ""
        sql += ", TESLIMTARIHI=?, TESLIMTARIHI_Tarih=?"
        params.extend([tes_tarih_str, teslim_dt])
    sql += " WHERE SIPARISNO=?"
    params.append(sip_no)
    cur.execute(sql, tuple(params))
    conn.commit()
    try:
        cur.close()
    except Exception:
        pass
    live["ok"] = True
    live["siparis_no"] = sip_no
    return live


def _patched_firebird_satis_kaydi(self, odt):
    fb = self.db.get_firebird_conn()
    if not fb:
        return {"ok": False, "message": "Firebird bağlantısı yok."}

    live = {}
    try:
        live = _patched_sync_sql_totals_from_ui(self)
    except Exception as sync_err:
        logger.warning("Onay öncesi canlı toplamlar SQL'e senkronize edilemedi: %s", sync_err)
        try:
            live = _patched_collect_live_totals(self)
        except Exception:
            live = {}

    acc = self.db.get_sql_conn().cursor()
    acc.execute("SELECT * FROM SIPARISLER WHERE SIPARISNO = ?", (self.current_siparis_no,))
    r = acc.fetchone()
    if not r:
        try:
            acc.close()
        except Exception:
            pass
        return {"ok": False, "message": "Sipariş SQL tarafında bulunamadı."}

    col_names = [c[0].upper() for c in acc.description]
    d = dict(zip(col_names, r))
    try:
        acc.close()
    except Exception:
        pass

    musteri_id = d.get("MUSTERI_ID")
    musteri_adi = (d.get("MUSTERI") or "").strip()
    logger.info("Firebird MUSTERI_ID kontrol: SQL'den=%s, müşteri adı='%s'", musteri_id, musteri_adi)
    # musteri_id SQL'de yoksa Firebird MUSTERILER'den müşteri adıyla bul
    if not musteri_id:
        if musteri_adi:
            try:
                _fbc_m = fb.cursor()
                # 1. Tam eşleşme (UPPER ile büyük/küçük harf duyarsız)
                _fbc_m.execute(
                    "SELECT FIRST 1 ID FROM MUSTERILER WHERE UPPER(TRIM(ADI_SOYADI)) = UPPER(?)",
                    (musteri_adi,)
                )
                _mr = _fbc_m.fetchone()
                # 2. Tam eşleşme yoksa CONTAINING ile kısmi arama
                if not _mr:
                    _fbc_m.execute(
                        "SELECT FIRST 1 ID FROM MUSTERILER WHERE UPPER(ADI_SOYADI) CONTAINING UPPER(?)",
                        (musteri_adi[:20],)
                    )
                    _mr = _fbc_m.fetchone()
                _fbc_m.close()
                if _mr:
                    musteri_id = _mr[0]
                    logger.info("Firebird müşteri ID bulundu: '%s' → ID=%s", musteri_adi, musteri_id)
                else:
                    logger.warning("Firebird müşteri bulunamadı: '%s' — cari güncellenmeyecek!", musteri_adi)
            except Exception as _me:
                logger.warning("Firebird müşteri ID araması başarısız: %s", _me)
        else:
            logger.warning("Müşteri adı boş — MUSTERI_ID aranamıyor!")

    logger.info("Firebird MUSTERI_ID sonuç: %s", musteri_id)
    tm2 = float((live or {}).get("toplam_m2") or d.get("TOPLAMM2") or d.get("M2") or 0)
    dds_top = float((live or {}).get("dds_dahil_toplam") or d.get("DDSDAHILTOPLAM") or 0)
    if dds_top <= 0:
        ara_toplam = float((live or {}).get("ara_toplam") or d.get("ARATOPLAM") or 0)
        dds_tutar = float((live or {}).get("dds") or d.get("DDS") or d.get("KDV") or 0)
        dds_top = ara_toplam + dds_tutar
    if dds_top <= 0:
        dds_top = float((live or {}).get("genel_toplam") or d.get("TOPFIYAT") or 0)
    isk_tl = float((live or {}).get("iskonto_tl") or d.get("ISKONTO_TL") or d.get("ISKONTOTL") or 0)
    renk = (d.get("RENK") or "").strip()
    aciklama = f"{self.current_siparis_no} - {(d.get('ACIKLAMA') or '').strip()}"
    trh = odt.strftime("%Y-%m-%d %H:%M:%S")
    birim_fiyat = round((dds_top / tm2), 2) if tm2 > 0 else round(dds_top, 2)
    toplam_tutar = round(dds_top, 2)
    adet_m2 = round(tm2, 2)

    # Dinamik kolon tespiti — SATISLAR şemasına göre yaz
    from core.user_tracker import UserTracker
    cols = UserTracker.get_firebird_columns(fb, "SATISLAR")
    logger.info("Firebird SATISLAR kolonları (patched): %s", cols)

    musteri_adi_val = (d.get("MUSTERI") or "").strip()
    alan_map = {
        "ALINANLAR":   renk,
        "MUSTERI_ADI": musteri_adi_val,
        "MUSTERI":     musteri_adi_val,
        "CARI_ADI":    musteri_adi_val,
        "TARIH":       trh,
        "MIKTAR":      birim_fiyat,
        "ADET":        adet_m2,
        "MUSTERI_ID":  musteri_id,
        "TOPLAM":      toplam_tutar,
        "TUR":         "SATIS",
        "BIRIM":       "m2",
        "TUR_ID":      1,
        "ACIKLAMA":    aciklama,
        "ISKONTO":     round(isk_tl, 2),
        "SATIS_NO":    self.current_siparis_no,
    }

    yazilacak = {k: v for k, v in alan_map.items() if k in cols} if cols else {}
    # Kritik kolon yoksa hardcoded fallback
    if not yazilacak or "TOPLAM" not in yazilacak or "SATIS_NO" not in yazilacak:
        logger.warning("Firebird dinamik kolon eşleşmesi yetersiz (%s), hardcoded INSERT kullanılıyor", list(yazilacak.keys()))
        yazilacak = None

    fbc = fb.cursor()
    fbc.execute("SELECT FIRST 1 ID FROM SATISLAR WHERE SATIS_NO = ?", (self.current_siparis_no,))
    exists = fbc.fetchone()

    if not exists:
        if yazilacak:
            logger.info("Firebird INSERT (dinamik) kolonlar: %s", list(yazilacak.keys()))
            kolonlar = ", ".join(yazilacak.keys())
            placelar = ", ".join(["?" for _ in yazilacak])
            fbc.execute(
                f"INSERT INTO SATISLAR ({kolonlar}) VALUES ({placelar})",
                list(yazilacak.values())
            )
        else:
            fbc.execute("""
                INSERT INTO SATISLAR
                (ALINANLAR, TARIH, MIKTAR, ADET, MUSTERI_ID, TOPLAM, TUR, BIRIM, TUR_ID, ACIKLAMA, ISKONTO, SATIS_NO)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
            """, (renk, trh, birim_fiyat, adet_m2, musteri_id, toplam_tutar,
                  "SATIS", "m2", 1, aciklama, round(isk_tl, 2), self.current_siparis_no))
        action = "INSERT"
    else:
        if yazilacak:
            update_map = {k: v for k, v in yazilacak.items() if k != "SATIS_NO"}
            set_clause = ", ".join([f"{k} = ?" for k in update_map.keys()])
            fbc.execute(
                f"UPDATE SATISLAR SET {set_clause} WHERE SATIS_NO = ?",
                list(update_map.values()) + [self.current_siparis_no]
            )
        else:
            fbc.execute("""
                UPDATE SATISLAR
                SET ALINANLAR = ?, TARIH = ?, MIKTAR = ?, ADET = ?,
                    MUSTERI_ID = ?, TOPLAM = ?, TUR = 'SATIS',
                    BIRIM = 'm2', TUR_ID = 1, ACIKLAMA = ?, ISKONTO = ?
                WHERE SATIS_NO = ?
            """, (renk, trh, birim_fiyat, adet_m2, musteri_id, toplam_tutar,
                  aciklama, round(isk_tl, 2), self.current_siparis_no))
        action = "UPDATE"

    if musteri_id:
        fbc.execute("""
            UPDATE MUSTERILER M
            SET SATIS = COALESCE((SELECT SUM(S.TOPLAM) FROM SATISLAR S WHERE S.MUSTERI_ID = M.ID), 0)
            WHERE M.ID = ?
        """, (musteri_id,))
    fb.commit()

    result = {
        "ok": True,
        "action": action,
        "satir_no": self.current_siparis_no,
        "miktar_birim_fiyat": birim_fiyat,
        "adet_m2": adet_m2,
        "toplam": toplam_tutar,
        "iskonto": round(isk_tl, 2),
        "renk": renk,
        "musteri_id": musteri_id,
        "sql_sync": bool((live or {}).get("ok")),
    }
    try:
        if self.user_tracker:
            result = self.user_tracker.apply_user_to_firebird_record(self, result)
    except Exception as _ue:
        logger.warning("Firebird kullanıcı bilgisi yazılamadı: %s", _ue)
        result.setdefault("kullanici_display", self.user_tracker.user_display(self) if self.user_tracker else "-")
    return result

def _patched_do_onayla(self):
    try:
        wf = _patched_workflow_service(self)
        if wf is None:
            if hasattr(SiparisForm, "__old__do_onayla"):
                return SiparisForm.__old__do_onayla(self)
            raise RuntimeError("OrderWorkflowService yüklenemedi.")

        odt = datetime.now()
        try:
            siparis_turu = self.cmb_siparis_turu.get().strip()
        except Exception:
            siparis_turu = ""
        try:
            teslim_sekli = self.cmb_teslim.get().strip()
        except Exception:
            teslim_sekli = ""
        try:
            gun = ACIL_SIPARIS_GUN if _is_acil(siparis_turu) else NORMAL_SIPARIS_GUN
        except Exception:
            gun = 20
        tdt = odt + timedelta(days=gun)

        try:
            _patched_sync_sql_totals_from_ui(self, teslim_dt=tdt)
        except Exception as sync_err:
            logger.warning("Onay öncesi SQL toplam senkronizasyonu başarısız: %s", sync_err)

        try:
            _u_sip = str(getattr(self, "current_siparis_no", "") or "").strip()
            if _u_sip and self.user_tracker:
                self.user_tracker.write_user_to_orders(self, [_u_sip], approved=False)
        except Exception as _ue:
            logger.debug("Onay öncesi kullanıcı bilgisi yazılamadı: %s", _ue)

        result = wf.mark_approved(
            getattr(self, "current_siparis_no", "") or "",
            siparis_turu=siparis_turu,
            teslim_sekli=teslim_sekli,
            teslim_dt=tdt,
            actor="siparis_form",
        )

        try:
            _u_sip = str(getattr(self, "current_siparis_no", "") or "").strip()
            if _u_sip and self.user_tracker:
                _uc = self.db.get_sql_conn().cursor()
                _uc.execute("SELECT ISNULL(ONAY,''), ONAY_DT FROM SIPARISLER WHERE SIPARISNO=?", (_u_sip,))
                _ur = _uc.fetchone()
                try: _uc.close()
                except Exception: pass
                if _ur and (_ur[1] or str(_ur[0] or "").strip()):
                    self.user_tracker.write_user_to_orders(self, [_u_sip], approved=True)
        except Exception as _ue:
            logger.debug("Onay sonrası kullanıcı bilgisi yazılamadı: %s", _ue)

        fb_result = {"ok": False, "message": "Firebird yazılmadı."}
        try:
            fb_result = _patched_firebird_satis_kaydi(self, odt)
        except Exception as fb_err:
            fb_result = {"ok": False, "message": str(fb_err)}

        tes_tarih_display = tdt.strftime("%d.%m.%Y %H:%M")
        onay_tarih_display = result["onay_dt"].strftime("%d.%m.%Y %H:%M")

        try:
            self.ent_teslim_tarih.config(state="normal")
            self.ent_teslim_tarih.delete(0, tk.END)
            self.ent_teslim_tarih.insert(0, tes_tarih_display)
        except Exception:
            pass

        try:
            if hasattr(self, "ent_onay_tarih"):
                self.ent_onay_tarih.config(state="normal")
                self.ent_onay_tarih.delete(0, tk.END)
                self.ent_onay_tarih.insert(0, onay_tarih_display)
                self.ent_onay_tarih.config(state="readonly")
        except Exception:
            pass

        try:
            self.apply_onay_lock("ONAYLANDI")
        except Exception:
            pass
        try:
            self.lbl_onay_bilgi.config(text=f"✓ Onay: {onay_tarih_display}")
        except Exception:
            pass

        try:
            if self.ozet_form and self.ozet_form.winfo_exists():
                if hasattr(self.ozet_form, "update_siparis_onay"):
                    self.ozet_form.update_siparis_onay(self.current_siparis_no, odt)
                elif hasattr(self.ozet_form, "load_siparis_data"):
                    self.ozet_form.load_siparis_data()
        except Exception:
            pass

        # Stok düşüm bilgisi
        stok_ozet = "- stok satırı yok"
        try:
            if self.order_status_mgr:
                osm_result = self.order_status_mgr.process_on_approval(
                    getattr(self, "current_siparis_no", "") or ""
                )
                _d = osm_result.get("stock_deducted", [])
                if _d:
                    stok_ozet = "\n".join(f"- {u}: {m:.2f}" for u, m in _d)
                elif osm_result.get("already_done"):
                    try:
                        from core.order_status_manager import MDF_KATSAYI, TUTKAL_KG_PER_M2, PVC_M_PER_M2
                        from collections import defaultdict
                        _det = self.order_status_mgr._get_detay(getattr(self, "current_siparis_no", ""))
                        _tm = sum(d["M2"] for d in _det)
                        _sl = []
                        if _tm > 0:
                            _sl.append(f"- MDF: {_tm*MDF_KATSAYI:.2f} m²")
                            _sl.append(f"- TUTKAL: {_tm*TUTKAL_KG_PER_M2:.2f} kg")
                        _rm = defaultdict(float)
                        for _dd in _det:
                            if _dd["RENK"]: _rm[_dd["RENK"]] += _dd["M2"] * PVC_M_PER_M2
                        for _rk, _mt in _rm.items(): _sl.append(f"- {_rk}: {_mt:.2f} m")
                        if _sl: stok_ozet = "\n".join(_sl)
                    except Exception: pass
        except Exception: pass

        if fb_result.get("ok"):
            _mid = fb_result.get('musteri_id')
            _cari_durum = f"✓ Cari güncellendi (ID={_mid})" if _mid else "⚠ MUSTERI_ID bulunamadı — cari güncellenmedi!"
            firebird_text = (
                f"Veresiye/Firebird kaydı yazıldı.\n"
                f"Firebird SATIS_NO: {fb_result.get('satir_no','')}\n"
                f"Firebird MIKTAR: {fb_result.get('miktar_birim_fiyat',0):.2f}\n"
                f"Firebird ADET(m2): {fb_result.get('adet_m2',0):.2f}\n"
                f"Firebird TOPLAM: {fb_result.get('toplam',0):.2f}\n"
                f"Firebird İSKONTO: {fb_result.get('iskonto',0):.2f}\n"
                f"Firebird Kullanıcı: {fb_result.get('kullanici_display','-')}\n"
                f"Cari: {_cari_durum}"
            )
        else:
            firebird_text = f"Veresiye/Firebird kaydı yazılamadı: {fb_result.get('message','Bilinmeyen hata')}"

        # CNC CSV oluştur
        _csv_bilgi = ""
        try:
            _csv_path = self._olustur_cnc_csv(
                getattr(self, "current_siparis_no", ""),
                getattr(self, "detay_rows", [])
            )
            _csv_bilgi = f"\nCSV: {_csv_path}" if _csv_path else "\nCSV: oluşturulamadı"
        except Exception as _ce:
            _csv_bilgi = f"\nCSV Hatası: {_ce}"

        msg = (
            f"SİPARİŞ ONAYLANDI\n\n"
            f"Sipariş No: {result['siparis_no']}\n"
            f"Müşteri: {result.get('musteri','')}\n"
            f"Kullanıcı: {self.user_tracker.user_display(self) if self.user_tracker else '-'}\n\n"
            f"Düşen stoklar:\n{stok_ozet}\n\n"
            f"{firebird_text}"
            f"{_csv_bilgi}"
        )
        messagebox.showinfo("Sipariş Onaylandı", msg, parent=self)
        try:
            self._set_status(f"✅ Sipariş onaylandı: {self.current_siparis_no}")
        except Exception:
            pass

    except Exception as e:
        if _InsufficientStockError is not None and isinstance(e, _InsufficientStockError):
            lines = "\n".join(
                f"- {x['urun_kodu']} | gerekli: {x['gerekli']} | mevcut: {x['mevcut']} | eksik: {x['eksik']}"
                for x in e.grouped_items
            )
            msg = (
                f"Sipariş onaylanmadı.\n\n"
                f"Sipariş No: {e.siparis_no}\n"
                f"Müşteri: {e.musteri}\n\n"
                f"Eksik stoklar:\n{lines}\n\n"
                f"Stok eklemek / güncellemek istiyor musun?"
            )
            cevap = messagebox.askyesno("Eksik Stok", msg, parent=self)
            if cevap:
                win = _patched_open_original_stock_form(self, e.grouped_items)
                if win is not None:
                    messagebox.showinfo(
                        "Bilgi",
                        "Orijinal stok giriş / güncelleme ekranı açıldı.\n"
                        "Eksik stoğu girdikten sonra şimdi siparişi onaylayabilirsin.",
                        parent=self
                    )
            return

        logger.exception("Sipariş onay hatası")
        messagebox.showerror("Hata", f"Sipariş onay hatası:\n{e}", parent=self)

if 'SiparisForm' in globals():
    try:
        SiparisForm._guncelle_firebird_satis_kaydi = _patched_firebird_satis_kaydi
    except Exception:
        pass
    if not hasattr(SiparisForm, "__old__do_onayla"):
        try:
            SiparisForm.__old__do_onayla = SiparisForm._do_onayla
        except Exception:
            pass
    SiparisForm._do_onayla = _patched_do_onayla
# ==== FINAL OVERRIDE: ORIGINAL STOK FORM + FIREBIRD DETAIL END ====

# (Kullanıcı izleme: core/user_tracker.py → UserTracker sınıfına taşındı)

# =====================================================================
# MDS_SIPARIS_CONNECTION_BANNER_PATCH_V2
# Yeni Sipariş formu alt bağlantı sağlık bannerı + yazma butonu kilidi
# =====================================================================
def _mds_siparis_connection_banner_patch_v2():
    try:
        import tkinter as _tk
        import unicodedata as _unicodedata
    except Exception:
        return

    def _norm(text):
        try:
            value = str(text or "").upper().replace("İ", "I").replace("ı", "I")
            value = _unicodedata.normalize("NFKD", value)
            value = "".join(ch for ch in value if not _unicodedata.combining(ch))
            return " ".join(value.split())
        except Exception:
            return str(text or "").upper()

    def _find_host_app(obj):
        for attr in ("host_app", "app", "main_app", "parent_app"):
            host = getattr(obj, attr, None)
            if host is not None:
                return host
        parent = getattr(obj, "master", None)
        for _ in range(8):
            if parent is None:
                break
            for attr in ("host_app", "app", "main_app", "parent_app"):
                host = getattr(parent, attr, None)
                if host is not None:
                    return host
            parent = getattr(parent, "master", None)
        return None

    def _find_db_manager(obj):
        for attr in ("db_manager", "db", "database_manager"):
            dbm = getattr(obj, attr, None)
            if dbm is not None:
                return dbm
        host = _find_host_app(obj)
        if host is not None:
            for attr in ("db_manager", "db", "database_manager"):
                dbm = getattr(host, attr, None)
                if dbm is not None:
                    return dbm
        parent = getattr(obj, "master", None)
        for _ in range(8):
            if parent is None:
                break
            for attr in ("db_manager", "db", "database_manager"):
                dbm = getattr(parent, attr, None)
                if dbm is not None:
                    return dbm
            parent = getattr(parent, "master", None)
        return None

    def _conn_state(obj):
        host = _find_host_app(obj)
        try:
            if host is not None and callable(getattr(host, "_database_connection_state", None)):
                sql_ok, fb_ok = host._database_connection_state()
                return bool(sql_ok), bool(fb_ok)
        except Exception:
            pass

        dbm = _find_db_manager(obj)
        sql_ok = False
        fb_ok = False
        try:
            sql_ok = getattr(dbm, "_sql_conn_obj", None) is not None
        except Exception:
            sql_ok = False
        for attr in ("_firebird_conn_obj", "_fb_conn_obj", "firebird_conn", "fb_conn", "_firebird_connection"):
            try:
                if getattr(dbm, attr, None) is not None:
                    fb_ok = True
                    break
            except Exception:
                pass
        return bool(sql_ok), bool(fb_ok)

    _WRITE_WORDS = (
        "KAYDET", "SIPARIS ONAYLAMA", "SIPARIS ONAY", "ONAYLAMA", "ONAYLA",
        "EKLE", "DUZENLE", "DÜZENLE", "SIL", "SİL", "MUSTERI EKLE",
        "MÜŞTERI EKLE", "MÜŞTERİ EKLE", "GUNCELLE", "GÜNCELLE",
    )

    def _walk_widgets(widget):
        try:
            children = widget.winfo_children()
        except Exception:
            children = []
        for child in children:
            yield child
            yield from _walk_widgets(child)

    def _set_write_buttons(obj, enabled):
        try:
            widgets = list(_walk_widgets(obj))
        except Exception:
            widgets = []
        for w in widgets:
            try:
                if not isinstance(w, _tk.Button):
                    continue
                text = _norm(w.cget("text"))
                if not any(word in text for word in _WRITE_WORDS):
                    continue
                if not hasattr(w, "_mds_conn_guard_original_state"):
                    try:
                        w._mds_conn_guard_original_state = str(w.cget("state") or "normal")
                    except Exception:
                        w._mds_conn_guard_original_state = "normal"
                w.config(state=(getattr(w, "_mds_conn_guard_original_state", "normal") if enabled else "disabled"))
            except Exception:
                pass

    def _safe_after(obj, ms, callback):
        try:
            if obj.winfo_exists():
                return obj.after(ms, callback)
        except Exception:
            return None
        return None

    def _install_banner(obj):
        if getattr(obj, "_mds_siparis_conn_banner_installed", False):
            return
        obj._mds_siparis_conn_banner_installed = True
        obj._mds_siparis_conn_blink = False
        obj._mds_siparis_conn_job = None
        try:
            frame = _tk.Frame(obj, bg="#15803d", height=32)
            frame.pack(side="bottom", fill="x")
        except Exception:
            try:
                frame = _tk.Frame(getattr(obj, "master", obj), bg="#15803d", height=32)
                frame.pack(side="bottom", fill="x")
            except Exception:
                return
        try:
            frame.pack_propagate(False)
        except Exception:
            pass
        label = _tk.Label(
            frame,
            text="BAĞLANTI KONTROL EDİLİYOR...",
            bg="#374151",
            fg="#ffffff",
            font=("Segoe UI", 10, "bold"),
            anchor="e",
            justify="right",
            padx=12,
        )
        label.pack(fill="both", expand=True)
        obj._mds_siparis_conn_banner_frame = frame
        obj._mds_siparis_conn_banner_label = label
        _update_banner(obj)

    def _update_banner(obj):
        try:
            if not obj.winfo_exists():
                return
        except Exception:
            return
        label = getattr(obj, "_mds_siparis_conn_banner_label", None)
        frame = getattr(obj, "_mds_siparis_conn_banner_frame", None)
        if label is None:
            return
        sql_ok, fb_ok = _conn_state(obj)
        if sql_ok and fb_ok:
            bg = "#15803d"
            txt = "✅ FB: BAĞLI   SQL: BAĞLI   |   SORUN YOK, HER ŞEY KONTROL ALTINDA KAYITTADIR"
            try:
                label.config(text=txt, bg=bg, fg="#ffffff")
                if frame is not None:
                    frame.config(bg=bg)
            except Exception:
                pass
            _set_write_buttons(obj, True)
        else:
            obj._mds_siparis_conn_blink = not bool(getattr(obj, "_mds_siparis_conn_blink", False))
            bg = "#dc2626" if obj._mds_siparis_conn_blink else "#7f1d1d"
            sql_text = "BAĞLI" if sql_ok else "KOPUK"
            fb_text = "BAĞLI" if fb_ok else "KOPUK"
            txt = f"🚨 SORUN VAR! ADMIN'E SORUNUZ  |  FB: {fb_text}  SQL: {sql_text}  |  KAYIT YAZMA KİLİTLENDİ"
            try:
                label.config(text=txt, bg=bg, fg="#ffffff")
                if frame is not None:
                    frame.config(bg=bg)
            except Exception:
                pass
            _set_write_buttons(obj, False)
        obj._mds_siparis_conn_job = _safe_after(obj, 1000, lambda o=obj: _update_banner(o))

    def _patch_class(cls):
        try:
            if getattr(cls, "_mds_siparis_connection_banner_patched_v2", False):
                return
            original_init = cls.__init__
            def patched_init(self, *args, **kwargs):
                original_init(self, *args, **kwargs)
                try:
                    _safe_after(self, 250, lambda obj=self: _install_banner(obj))
                except Exception:
                    pass
            cls.__init__ = patched_init
            cls._mds_siparis_connection_banner_patched_v2 = True
        except Exception:
            pass

    for _name, _cls in list(globals().items()):
        try:
            if not isinstance(_cls, type):
                continue
            lname = str(_name).lower()
            if "siparis" not in lname and "sipariş" not in lname:
                continue
            if not callable(getattr(_cls, "__init__", None)):
                continue
            try:
                if not issubclass(_cls, (_tk.Frame, _tk.Toplevel)):
                    continue
            except Exception:
                pass
            _patch_class(_cls)
        except Exception:
            pass

try:
    _mds_siparis_connection_banner_patch_v2()
except Exception:
    pass
# =====================================================================
# /MDS_SIPARIS_CONNECTION_BANNER_PATCH_V2
# =====================================================================


# =====================================================================
# MDS_SIPARIS_CONNECTION_BANNER_PATCH_V4
# Yeni Sipariş alt barına FB/SQL uyarısını zorla yerleştirir.
# =====================================================================
def _mds_siparis_connection_banner_patch_v4():
    try:
        import tkinter as _tk
        import unicodedata as _unicodedata
    except Exception:
        return

    def _norm(text):
        try:
            value = str(text or "").upper().replace("İ", "I").replace("ı", "I")
            value = _unicodedata.normalize("NFKD", value)
            value = "".join(ch for ch in value if not _unicodedata.combining(ch))
            return " ".join(value.split())
        except Exception:
            return str(text or "").upper()

    def _walk(widget):
        try:
            children = widget.winfo_children()
        except Exception:
            children = []
        for child in children:
            yield child
            yield from _walk(child)

    def _find_host(obj):
        for attr in ("host_app", "app", "main_app", "parent_app"):
            try:
                v = getattr(obj, attr, None)
                if v is not None:
                    return v
            except Exception:
                pass
        p = getattr(obj, "master", None)
        for _ in range(15):
            if p is None:
                break
            for attr in ("host_app", "app", "main_app", "parent_app"):
                try:
                    v = getattr(p, attr, None)
                    if v is not None:
                        return v
                except Exception:
                    pass
            p = getattr(p, "master", None)
        return None

    def _find_db(obj):
        for attr in ("db_manager", "db", "database_manager"):
            try:
                v = getattr(obj, attr, None)
                if v is not None:
                    return v
            except Exception:
                pass
        host = _find_host(obj)
        if host is not None:
            for attr in ("db_manager", "db", "database_manager"):
                try:
                    v = getattr(host, attr, None)
                    if v is not None:
                        return v
                except Exception:
                    pass
        p = getattr(obj, "master", None)
        for _ in range(15):
            if p is None:
                break
            for attr in ("db_manager", "db", "database_manager"):
                try:
                    v = getattr(p, attr, None)
                    if v is not None:
                        return v
                except Exception:
                    pass
            p = getattr(p, "master", None)
        return None

    def _state(obj):
        host = _find_host(obj)
        try:
            if host is not None and callable(getattr(host, "_database_connection_state", None)):
                sql_ok, fb_ok = host._database_connection_state()
                return bool(sql_ok), bool(fb_ok)
        except Exception:
            pass
        dbm = _find_db(obj)
        sql_ok = False
        fb_ok = False
        for attr in ("_sql_conn_obj", "_sql_connection", "sql_conn"):
            try:
                if getattr(dbm, attr, None) is not None:
                    sql_ok = True
                    break
            except Exception:
                pass
        for attr in ("_firebird_conn_obj", "_fb_conn_obj", "_firebird_connection", "firebird_conn", "fb_conn"):
            try:
                if getattr(dbm, attr, None) is not None:
                    fb_ok = True
                    break
            except Exception:
                pass
        return bool(sql_ok), bool(fb_ok)

    _WRITE_WORDS = (
        "KAYDET", "SIPARIS ONAYLAMA", "SIPARIS ONAY", "ONAYLAMA", "ONAYLA",
        "EKLE", "DUZENLE", "DÜZENLE", "SIL", "SİL",
        "MUSTERI EKLE", "MÜŞTERI EKLE", "MÜŞTERİ EKLE",
        "GUNCELLE", "GÜNCELLE"
    )

    def _set_buttons(obj, enabled):
        for w in list(_walk(obj)):
            try:
                if not isinstance(w, _tk.Button):
                    continue
                txt = _norm(w.cget("text"))
                if not any(word in txt for word in _WRITE_WORDS):
                    continue
                if not hasattr(w, "_mds_conn_guard_original_state"):
                    try:
                        w._mds_conn_guard_original_state = str(w.cget("state") or "normal")
                    except Exception:
                        w._mds_conn_guard_original_state = "normal"
                w.config(state=(getattr(w, "_mds_conn_guard_original_state", "normal") if enabled else "disabled"))
            except Exception:
                pass

    def _find_sql_label(obj):
        labels = []
        for w in list(_walk(obj)):
            try:
                if not isinstance(w, _tk.Label):
                    continue
                t = _norm(w.cget("text"))
                if "SQL SERVER" in t or "SQL:" in t or "FB:" in t:
                    labels.append(w)
            except Exception:
                pass
        try:
            labels.sort(key=lambda x: x.winfo_rooty(), reverse=True)
        except Exception:
            pass
        return labels[0] if labels else None

    def _make_banner(obj):
        lbl = _find_sql_label(obj)
        if lbl is not None:
            try:
                lbl.config(font=("Segoe UI", 10, "bold"), anchor="e", justify="right", padx=12, fg="#ffffff", bg="#15803d")
                obj._mds_siparis_conn_banner_label_v4 = lbl
                obj._mds_siparis_conn_banner_frame_v4 = getattr(lbl, "master", None)
                return True
            except Exception:
                pass
        try:
            frame = _tk.Frame(obj, bg="#15803d", height=32)
            frame.pack(side="bottom", fill="x")
            try:
                frame.pack_propagate(False)
            except Exception:
                pass
            lbl = _tk.Label(frame, text="BAĞLANTI KONTROL EDİLİYOR...", bg="#15803d", fg="#ffffff", font=("Segoe UI", 10, "bold"), anchor="e", justify="right", padx=12)
            lbl.pack(fill="both", expand=True)
            obj._mds_siparis_conn_banner_label_v4 = lbl
            obj._mds_siparis_conn_banner_frame_v4 = frame
            return True
        except Exception:
            return False

    def _after(obj, ms, cb):
        try:
            if obj.winfo_exists():
                return obj.after(ms, cb)
        except Exception:
            return None
        return None

    def _refresh(obj):
        try:
            if not obj.winfo_exists():
                return
        except Exception:
            return
        if not getattr(obj, "_mds_siparis_conn_banner_installed_v4", False):
            obj._mds_siparis_conn_blink_v4 = False
            if _make_banner(obj):
                obj._mds_siparis_conn_banner_installed_v4 = True
        lbl = getattr(obj, "_mds_siparis_conn_banner_label_v4", None)
        frame = getattr(obj, "_mds_siparis_conn_banner_frame_v4", None)
        if lbl is None:
            _after(obj, 500, lambda o=obj: _refresh(o))
            return
        sql_ok, fb_ok = _state(obj)
        if sql_ok and fb_ok:
            bg = "#15803d"
            txt = "✅ FB: BAĞLI   SQL: BAĞLI   |   SORUN YOK, HER ŞEY KONTROL ALTINDA KAYITTADIR"
            _set_buttons(obj, True)
        else:
            obj._mds_siparis_conn_blink_v4 = not bool(getattr(obj, "_mds_siparis_conn_blink_v4", False))
            bg = "#dc2626" if obj._mds_siparis_conn_blink_v4 else "#7f1d1d"
            sql_text = "BAĞLI" if sql_ok else "KOPUK"
            fb_text = "BAĞLI" if fb_ok else "KOPUK"
            txt = f"🚨 SORUN VAR! ADMIN'E SORUNUZ  |  FB: {fb_text}  SQL: {sql_text}  |  KAYIT YAZMA KİLİTLENDİ"
            _set_buttons(obj, False)
        try:
            lbl.config(text=txt, bg=bg, fg="#ffffff")
        except Exception:
            pass
        try:
            if frame is not None:
                frame.config(bg=bg)
        except Exception:
            pass
        _after(obj, 750, lambda o=obj: _refresh(o))

    def _looks_siparis(obj):
        try:
            title = obj.title() if hasattr(obj, "title") else ""
        except Exception:
            title = ""
        try:
            if "SIPARIS" in _norm(title + " " + obj.__class__.__name__):
                return True
        except Exception:
            pass
        try:
            labels = []
            for w in list(_walk(obj)):
                if isinstance(w, _tk.Label):
                    labels.append(str(w.cget("text") or ""))
            txt = _norm(" ".join(labels[:120]))
            return "SIPARIS BILGILERI" in txt or "MUSTERI BILGILERI" in txt or "URUN DETAYLARI" in txt or "SQL SERVER" in txt
        except Exception:
            return False

    def _patch_class(cls):
        try:
            if getattr(cls, "_mds_siparis_connection_banner_patched_v4", False):
                return
            old_init = cls.__init__
            def new_init(self, *args, **kwargs):
                old_init(self, *args, **kwargs)
                try:
                    for ms in (300, 1000, 2500, 5000):
                        _after(self, ms, lambda o=self: _refresh(o) if _looks_siparis(o) else None)
                except Exception:
                    pass
            cls.__init__ = new_init
            cls._mds_siparis_connection_banner_patched_v4 = True
        except Exception:
            pass

    for _n, _c in list(globals().items()):
        try:
            if isinstance(_c, type) and issubclass(_c, (_tk.Frame, _tk.Toplevel)):
                _patch_class(_c)
        except Exception:
            pass

try:
    _mds_siparis_connection_banner_patch_v4()
except Exception:
    pass
# =====================================================================
# /MDS_SIPARIS_CONNECTION_BANNER_PATCH_V4
# =====================================================================
