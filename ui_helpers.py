# ui/ui_helpers.py
# MDS CRM — Ortak UI Yardımcı Fonksiyonlar
# Bu dosyayı ui/ klasörüne koy.
# cnc_form, etiket_palet_form, membran_form, paketleme_form,
# teslime_hazir_form, siparis_durum_form buradan import eder.

from datetime import datetime, date
from typing import Optional
import re
import os
from pathlib import Path

# ─────────────────────────────────────────────
# TARİH FORMATLAYICILAR
# ─────────────────────────────────────────────

def _is_fake_date_value(val) -> bool:
    """1900-01-01 gibi placeholder tarihleri boş kabul et."""
    if val is None:
        return False
    try:
        if isinstance(val, datetime):
            return val.date() == date(1900, 1, 1)
        if isinstance(val, date):
            return val == date(1900, 1, 1)
        s = str(val).strip()
        return s.startswith("1900-01-01") or s.startswith("01.01.1900")
    except Exception:
        return False

def fmt_date(val, include_time: bool = True) -> str:
    """
    datetime / date / str → 'gg.aa.yyyy [SS:DD]'
    Herhangi bir formatta gelen tarihi Türkçe formatına çevirir.
    Geçersiz / None değer → boş string döner, asla hata fırlatmaz.
    """
    if val is None:
        return ""
    try:
        if _is_fake_date_value(val):
            return ""
        if isinstance(val, datetime):
            return val.strftime("%d.%m.%Y %H:%M") if include_time else val.strftime("%d.%m.%Y")
        if isinstance(val, date):
            if include_time:
                return datetime(val.year, val.month, val.day).strftime("%d.%m.%Y %H:%M")
            return val.strftime("%d.%m.%Y")
        s = str(val).strip()
        if not s:
            return ""
        normalized = re.sub(r"\s+", " ", s.replace("T", " ").replace("Z", "")).strip()
        normalized = re.sub(r"(\.\d{6})\d+", r"\1", normalized)

        try:
            dt = datetime.fromisoformat(normalized)
            if _is_fake_date_value(dt):
                return ""
            return dt.strftime("%d.%m.%Y %H:%M") if include_time else dt.strftime("%d.%m.%Y")
        except ValueError:
            pass

        for fmt in (
            "%d.%m.%y %H:%M:%S",
            "%d.%m.%y %H:%M",
            "%d.%m.%y",
            "%Y-%m-%d %H:%M:%S.%f",
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%d %H:%M",
            "%Y-%m-%d",
            "%d.%m.%Y %H:%M:%S",
            "%d.%m.%Y %H:%M",
            "%d.%m.%Y",
            "%b %d %Y %I:%M:%S%p",
            "%b %d %Y %I:%M%p",
            "%b %d %Y %I:%M:%S %p",
            "%b %d %Y %I:%M %p",
            "%b %d %Y %H:%M:%S",
            "%b %d %Y %H:%M",
            "%b %d %Y",
            "%B %d %Y %I:%M:%S%p",
            "%B %d %Y %I:%M%p",
            "%B %d %Y %I:%M:%S %p",
            "%B %d %Y %I:%M %p",
            "%B %d %Y %H:%M:%S",
            "%B %d %Y %H:%M",
            "%B %d %Y",
        ):
            try:
                dt = datetime.strptime(normalized, fmt)
                if _is_fake_date_value(dt):
                    return ""
                return dt.strftime("%d.%m.%Y %H:%M") if include_time else dt.strftime("%d.%m.%Y")
            except ValueError:
                continue

        iso_match = re.search(
            r"(?P<y>\d{4})-(?P<m>\d{1,2})-(?P<d>\d{1,2})(?: (?P<h>\d{1,2}):(?P<mi>\d{1,2})(?::(?P<s>\d{1,2}))?)?",
            normalized,
        )
        if iso_match:
            parts = iso_match.groupdict(default="0")
            dt = datetime(
                int(parts["y"]),
                int(parts["m"]),
                int(parts["d"]),
                int(parts["h"]),
                int(parts["mi"]),
                int(parts["s"]),
            )
            if _is_fake_date_value(dt):
                return ""
            return dt.strftime("%d.%m.%Y %H:%M") if include_time else dt.strftime("%d.%m.%Y")

        return s[:16] if include_time else s[:10]
    except Exception:
        return ""


def fmt_date_only(val) -> str:
    """Sadece tarih kısmı — saat olmadan."""
    return fmt_date(val, include_time=False)


def bind_operator_status_labels(host_app, *, sql_label=None, firebird_label=None) -> None:
    """Operatör formundaki durum etiketlerini ana uygulamadaki updater'a bağlar."""
    if host_app is None:
        return
    try:
        host_app.lbl_status_sql_top = sql_label
        host_app.lbl_status_firebird_top = firebird_label
        updater = getattr(host_app, "_update_status_labels", None)
        if callable(updater):
            updater()
    except Exception:
        pass


def fmt_time(val) -> str:
    """
    datetime → 'SS:DD'
    Sadece saat:dakika kısmı.
    """
    if val is None:
        return ""
    try:
        if isinstance(val, datetime):
            return val.strftime("%H:%M")
        s = str(val).strip()
        if " " in s:
            return s.split(" ")[1][:5]
        return ""
    except Exception:
        return ""


# ─────────────────────────────────────────────
# SİPARİŞ TİPİ YARDIMCILARI
# ─────────────────────────────────────────────

def is_acil(siparis_turu: str) -> bool:
    """
    Sipariş türü 'acil' içeriyorsa True.
    Türkçe 'ı' / 'i' karışıklığını tolere eder.
    """
    if not siparis_turu:
        return False
    t = str(siparis_turu).lower()
    # Türkçe 'ı' → 'i' normalize
    t = t.replace("\u0131", "i")
    return "acil" in t


def is_hg(renk: str) -> bool:
    """Renk kodu 'HG' ile başlıyorsa True (High Gloss PVC)."""
    return str(renk or "").strip().upper().startswith("HG")


def is_kargo(kargo, musteri: str = "") -> bool:
    """
    KARGO alanı dolu VEYA müşteri adında 'kargo' geçiyorsa True.
    FARK=1 sütunu da kontrol edilebilir — o durumda kargo parametresi olarak geç.
    """
    if kargo:
        return True
    musteri_str = str(musteri or "")
    return "kargo" in musteri_str.lower() or is_bayi(musteri_str)


def is_bayi(musteri_adi: str, bayi_kelime: str = "ANGEL DICHEV") -> bool:
    """Müşteri adı bayi anahtar kelimesini içeriyorsa True."""
    return bayi_kelime.lower() in str(musteri_adi or "").lower()


# ─────────────────────────────────────────────
# SAYI / PARA FORMATLAYICILAR
# ─────────────────────────────────────────────

def fmt_currency(val, symbol: bool = True) -> str:
    """
    Sayıyı Türk para formatına çevirir.
    1234.5 -> '1.234,50'
    """
    try:
        f = float(val or 0)
    except (TypeError, ValueError):
        f = 0.0
    s = f"{f:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return s


def parse_tr_number(val, default: float = 0.0) -> float:
    """
    Türk formatındaki string'i float'a çevirir.
    '1.234,56' → 1234.56
    None / '' → default
    """
    if val is None:
        return default
    try:
        s = str(val).strip().replace(".", "").replace(",", ".")
        return float(s) if s else default
    except (ValueError, TypeError):
        return default


def safe_float(val, default: float = 0.0) -> float:
    """Her türlü girdiden güvenli float döner."""
    return parse_tr_number(val, default)


def safe_int(val, default: int = 0) -> int:
    """Her türlü girdiden güvenli int döner."""
    try:
        return int(round(parse_tr_number(val, float(default))))
    except Exception:
        return default


# ─────────────────────────────────────────────
# BARKOD / SİPARİŞ NO YARDIMCISI
# ─────────────────────────────────────────────

def extract_siparis_no(scan: str) -> str:
    """
    Barkod taramasından sipariş numarasını çıkarır.
    '*147001*' → '147001'
    'SIP-147001' → '147001'
    '147001' → '147001'
    """
    s = (scan or "").strip().strip("*")
    m = re.search(r"(\d{4,})", s)
    return m.group(1) if m else "".join(c for c in s if c.isdigit())


# ─────────────────────────────────────────────
# GÜN SAYACI
# ─────────────────────────────────────────────


def bekleyen_gun(baslangic_val, bitis_val=None) -> int:
    """
    Bir aşamanın kaç gündür beklediğini hesaplar.
    baslangic_val: aşamanın tamamlandığı tarih (datetime/str)
    bitis_val: bitiş tarihi (None ise bugün)
    """
    try:
        bitis = bitis_val if isinstance(bitis_val, date) else date.today()
        if baslangic_val is None:
            return 0
        if isinstance(baslangic_val, datetime):
            bas = baslangic_val.date()
        elif isinstance(baslangic_val, date):
            bas = baslangic_val
        else:
            s = str(baslangic_val).strip()
            for fmt in ("%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M", "%d.%m.%Y", "%Y-%m-%d"):
                try:
                    bas = datetime.strptime(s[:len(fmt)], fmt).date()
                    break
                except ValueError:
                    continue
            else:
                return 0
        return max(0, (bitis - bas).days)
    except Exception:
        return 0

# ─────────────────────────────────────────────
# FORM KAPATMA / YÜKLEME İYİLEŞTİRMELERİ
# ─────────────────────────────────────────────

import tkinter as tk
from functools import wraps

try:
    from PIL import Image, ImageTk
    _PIL_HEADER_OK = True
except Exception:
    Image = None
    ImageTk = None
    _PIL_HEADER_OK = False

try:
    from config import Config
except Exception:
    Config = None

try:
    from ui.user_avatar_mixin import UserAvatarMixin as _USER_AVATAR_MIXIN
except Exception:
    _USER_AVATAR_MIXIN = None

_DEFAULT_LOAD_METHODS = (
    "_load_data", "_load_backups", "_refresh_all_lists", "_listele",
    "_load_modeller", "_load_renkler", "_load_stok", "_load_hareket",
    "_load_siparis_dusumler", "_refresh", "_yukle_tum", "_on_refresh_click",
    "_apply_filter", "load_siparisler", "_verileri_db_yukle", "_load_kullanicilar"
)

_TR_MONTHS = (
    "ocak", "subat", "mart", "nisan", "mayis", "haziran",
    "temmuz", "agustos", "eylul", "ekim", "kasim", "aralik",
)
_TR_WEEKDAYS = (
    "pazartesi", "sali", "carsamba", "persembe",
    "cuma", "cumartesi", "pazar",
)
_TR_MONTHS_UPPER = (
    "OCAK", "ŞUBAT", "MART", "NİSAN", "MAYIS", "HAZİRAN",
    "TEMMUZ", "AĞUSTOS", "EYLÜL", "EKİM", "KASIM", "ARALIK",
)
_TR_WEEKDAYS_UPPER = (
    "PAZARTESİ", "SALI", "ÇARŞAMBA", "PERŞEMBE",
    "CUMA", "CUMARTESİ", "PAZAR",
)
_MODEKS_LOGO_CACHE = None
_MODEKS_LOGO_CACHE_KEY = None
MODEKS_LOGO_STANDARD_HEIGHT = 52
_MODEKS_LOGO_SEARCH = [
    getattr(Config, "LOGO_PATH", "") if Config is not None else "",
    r"C:\MDSABLON_BG\LOGO\logo.png",
    r"C:\MDSABLON_BG\LOGO\logo.jpg",
    r"C:\MDSABLON_BG\LOGO\LOGO.png",
    r"C:\MDSABLON_BG\LOGO\LOGO.ico",
]
_BRAND_HEADER_SKIP_TARGETS = {
    ("ui.siparis_form", "SiparisForm"),
}


def _format_modeks_header_date(now: Optional[datetime] = None) -> str:
    current = now or datetime.now()
    return f"{current.day} {_TR_MONTHS[current.month - 1]} {_TR_WEEKDAYS[current.weekday()]} {current.year}"


def format_modeks_header_center_date(now: Optional[datetime] = None) -> str:
    current = now or datetime.now()
    return f"{current.day:02d} {_TR_MONTHS_UPPER[current.month - 1]} {current.year} {_TR_WEEKDAYS_UPPER[current.weekday()]}"


def _get_modeks_logo_image(widget, height: int = MODEKS_LOGO_STANDARD_HEIGHT):
    global _MODEKS_LOGO_CACHE, _MODEKS_LOGO_CACHE_KEY

    if not _PIL_HEADER_OK:
        return None

    search = [p for p in _MODEKS_LOGO_SEARCH if p]
    base_dir = os.path.dirname(__file__)
    root_dir = os.path.dirname(base_dir)
    search.extend([
        os.path.join(root_dir, "assets", "modeks_logo.png"),
        os.path.join(root_dir, "assets", "logo.png"),
        os.path.join(base_dir, "assets", "modeks_logo.png"),
        os.path.join(base_dir, "assets", "logo.png"),
        os.path.join(root_dir, "modeks_logo.png"),
        os.path.join(root_dir, "logo.png"),
    ])

    for path in search:
        if not path or not os.path.isfile(path):
            continue
        cache_key = (path, height)
        if _MODEKS_LOGO_CACHE is not None and _MODEKS_LOGO_CACHE_KEY == cache_key:
            return _MODEKS_LOGO_CACHE
        try:
            img = Image.open(path).convert("RGBA")
            width = max(1, int(img.width * height / max(img.height, 1)))
            img = img.resize((width, height), Image.LANCZOS)
            _MODEKS_LOGO_CACHE = ImageTk.PhotoImage(img, master=widget)
            _MODEKS_LOGO_CACHE_KEY = cache_key
            return _MODEKS_LOGO_CACHE
        except Exception:
            continue
    return None


def get_modeks_logo_image(widget, height: int = MODEKS_LOGO_STANDARD_HEIGHT):
    return _get_modeks_logo_image(widget, height=height)


def _get_brand_insert_before(target) -> Optional[tk.Widget]:
    for child in target.winfo_children():
        if child is getattr(target, "_mds_brand_header_wrap", None):
            continue
        if child is getattr(target, "_mds_close_wrap", None):
            continue
        try:
            manager = child.winfo_manager()
        except Exception:
            continue
        if manager in ("pack", "grid"):
            return child
    return None


def _should_skip_brand_header(target) -> bool:
    if getattr(target, "_mds_skip_brand_header", False):
        return True

    module_name = getattr(target.__class__, "__module__", "")
    class_name = getattr(target.__class__, "__name__", "")
    if (module_name, class_name) in _BRAND_HEADER_SKIP_TARGETS:
        return True

    if _USER_AVATAR_MIXIN is not None:
        try:
            if isinstance(target, _USER_AVATAR_MIXIN):
                return True
        except Exception:
            pass

    return False


def _shift_grid_children_down(target):
    moved = False
    for child in target.winfo_children():
        if child is getattr(target, "_mds_brand_header_wrap", None):
            continue
        if child is getattr(target, "_mds_close_wrap", None):
            continue
        try:
            if child.winfo_manager() != "grid":
                continue
            info = child.grid_info()
            row = int(info.get("row", 0))
            child.grid_configure(row=row + 1)
            moved = True
        except Exception:
            continue
    return moved


def ensure_modeks_brand_header(target):
    """Formun sol üstüne logo + saat + Türkçe tarih alanı ekler."""
    try:
        if target is None or not hasattr(target, "winfo_exists"):
            return None
        if getattr(target, "_mds_brand_header_installed", False):
            return getattr(target, "_mds_brand_header_wrap", None)
        if _should_skip_brand_header(target):
            return None
        try:
            if not target.winfo_exists():
                return None
        except Exception:
            return None

        bg = "#f8fafc"
        fg_primary = "#0f172a"
        fg_secondary = "#475569"
        border = "#dbe4ee"

        wrap = tk.Frame(target, bg=bg, highlightbackground=border, highlightthickness=1, bd=0)
        inner = tk.Frame(wrap, bg=bg)
        inner.pack(anchor="w", padx=12, pady=8)

        logo_box = tk.Frame(inner, bg=bg)
        logo_box.pack(side="left", anchor="n")

        logo_img = _get_modeks_logo_image(target, height=MODEKS_LOGO_STANDARD_HEIGHT)
        if logo_img is not None:
            logo_lbl = tk.Label(logo_box, image=logo_img, bg=bg, bd=0)
            logo_lbl.image = logo_img
            logo_lbl.pack(anchor="w")
        else:
            tk.Label(
                logo_box,
                text="MODEKS",
                font=("Segoe UI", 18, "bold"),
                fg="#1d4ed8",
                bg=bg,
            ).pack(anchor="w")

        info_box = tk.Frame(inner, bg=bg)
        info_box.pack(side="left", padx=(12, 0), anchor="center")

        saat_lbl = tk.Label(
            info_box,
            text="00:00:00",
            font=("Segoe UI", 12, "bold"),
            fg=fg_primary,
            bg=bg,
            anchor="w",
        )
        saat_lbl.pack(anchor="w")
        tarih_lbl = tk.Label(
            info_box,
            text="",
            font=("Segoe UI", 9),
            fg=fg_secondary,
            bg=bg,
            anchor="w",
        )
        tarih_lbl.pack(anchor="w")

        before_widget = _get_brand_insert_before(target)
        before_manager = None
        if before_widget is not None:
            try:
                before_manager = before_widget.winfo_manager()
            except Exception:
                before_manager = None

        if before_manager == "grid":
            _shift_grid_children_down(target)
            wrap.grid(row=0, column=0, columnspan=99, sticky="ew", padx=10, pady=(10, 6))
            try:
                target.grid_columnconfigure(0, weight=1)
            except Exception:
                pass
        else:
            pack_kw = dict(fill="x", padx=10, pady=(10, 6))
            if before_widget is not None and before_manager == "pack":
                wrap.pack(before=before_widget, **pack_kw)
            else:
                wrap.pack(**pack_kw)

        def _update_brand_clock(widget=target, lbl_time=saat_lbl, lbl_date=tarih_lbl):
            try:
                if not widget.winfo_exists():
                    return
            except Exception:
                return
            now = datetime.now()
            _safe_set_widget_text(lbl_time, now.strftime("%H:%M:%S"))
            _safe_set_widget_text(lbl_date, _format_modeks_header_date(now))
            try:
                job = widget.after(1000, _update_brand_clock)
                widget._mds_brand_header_job = job
            except Exception:
                pass

        target._mds_brand_header_installed = True
        target._mds_brand_header_wrap = wrap
        target._mds_brand_time_lbl = saat_lbl
        target._mds_brand_date_lbl = tarih_lbl
        _update_brand_clock()
        return wrap
    except Exception:
        return None


def _safe_set_widget_text(widget, text_value):
    try:
        if widget is not None and hasattr(widget, "config"):
            widget.config(text=text_value)
    except Exception:
        pass


def ensure_window_close_button(win, close_cmd=None, text="✕ Kapat"):
    """Her form penceresine standart sabit bir kapat/çıkış butonu ekler."""
    try:
        if not isinstance(win, tk.Toplevel):
            return None
        # Formun kendi kapat butonu varsa ekstra ekleme
        if getattr(win, "_mds_has_own_close", False):
            return None
        if getattr(win, "_mds_close_button_installed", False):
            return getattr(win, "_mds_close_btn", None)

        def _request_close():
            try:
                if callable(close_cmd):
                    close_cmd()
                else:
                    win.destroy()
            except Exception:
                try:
                    win.destroy()
                except Exception:
                    pass

        wrap = tk.Frame(win, bg="#c0392b", highlightthickness=0, bd=0)
        btn = tk.Button(
            wrap,
            text=text,
            font=("Segoe UI", 9, "bold"),
            bg="#c0392b",
            fg="white",
            activebackground="#a5281b",
            activeforeground="white",
            relief="flat",
            bd=0,
            padx=10,
            pady=4,
            cursor="hand2",
            command=_request_close,
        )
        btn.pack()
        wrap.place(relx=1.0, x=-12, y=12, anchor="ne")
        try:
            wrap.lift()
        except Exception:
            pass

        try:
            win.bind("<Escape>", lambda e: _request_close(), add="+")
        except Exception:
            pass

        win._mds_close_button_installed = True
        win._mds_close_btn = btn
        win._mds_close_wrap = wrap
        return btn
    except Exception:
        return None


def enhance_form_loading_feedback(target, method_names=None):
    """Form veri yükleme fonksiyonlarına bekleme imleci ve durum geri bildirimi ekler."""
    try:
        if getattr(target, "_mds_loading_feedback_installed", False):
            return target

        names = tuple(method_names or _DEFAULT_LOAD_METHODS)

        for method_name in names:
            if not hasattr(target, method_name):
                continue
            original = getattr(target, method_name)
            if not callable(original):
                continue
            if getattr(original, "_mds_busy_wrapped", False):
                continue

            @wraps(original)
            def wrapped(*args, __orig=original, __self=target, __name=method_name, **kwargs):
                top = None
                prev_cursor = ""
                prev_status = None
                status_widget = getattr(__self, "lbl_status", None)
                try:
                    try:
                        if hasattr(__self, "winfo_exists") and not __self.winfo_exists():
                            return None
                    except Exception:
                        return None

                    try:
                        if hasattr(__self, "winfo_toplevel"):
                            top = __self.winfo_toplevel()
                        elif isinstance(__self, tk.Toplevel):
                            top = __self
                    except tk.TclError:
                        return None

                    if top is not None and hasattr(top, "cget"):
                        try:
                            if hasattr(top, "winfo_exists") and not top.winfo_exists():
                                return None
                        except Exception:
                            return None
                        try:
                            prev_cursor = top.cget("cursor") or ""
                        except Exception:
                            prev_cursor = ""
                        try:
                            top.configure(cursor="watch")
                        except Exception:
                            pass
                    if status_widget is not None and hasattr(status_widget, "cget"):
                        try:
                            prev_status = status_widget.cget("text")
                            _safe_set_widget_text(status_widget, f"Yükleniyor... ({__name})")
                        except Exception:
                            prev_status = None
                    try:
                        if top is not None:
                            top.update_idletasks()
                    except Exception:
                        pass
                    return __orig(*args, **kwargs)
                finally:
                    try:
                        if top is not None:
                            top.configure(cursor=prev_cursor)
                            top.update_idletasks()
                    except Exception:
                        pass
                    if prev_status is not None:
                        _safe_set_widget_text(status_widget, prev_status)

            wrapped._mds_busy_wrapped = True
            setattr(target, method_name, wrapped)

        target._mds_loading_feedback_installed = True
        return target
    except Exception:
        return target


# ─────────────────────────────────────────────
# MODEKS WINDOW ICON HELPERS
# ─────────────────────────────────────────────

_MODEKS_ICO_CACHE = None


def _candidate_project_roots() -> list[Path]:
    roots = []

    def _add(p):
        try:
            pp = Path(p).resolve()
        except Exception:
            return
        if pp not in roots:
            roots.append(pp)

    try:
        _add(Path.cwd())
    except Exception:
        pass

    try:
        _add(Path(__file__).resolve().parents[1])
    except Exception:
        pass

    try:
        import sys
        if getattr(sys, "frozen", False):
            _add(Path(sys.executable).resolve().parent)
            _add(Path(getattr(sys, "_MEIPASS", "")).resolve())
            _add(Path(sys.executable).resolve().parent / "_internal")
    except Exception:
        pass

    return roots


def get_modeks_ico_path() -> str:
    global _MODEKS_ICO_CACHE
    if _MODEKS_ICO_CACHE and Path(_MODEKS_ICO_CACHE).exists():
        return _MODEKS_ICO_CACHE

    candidates = []
    for base in _candidate_project_roots():
        candidates.extend([
            base / "assets" / "modeks.ico",
            base / "assets" / "MODEKS.ico",
            base / "modeks.ico",
        ])

    seen = set()
    for cand in candidates:
        c = str(cand)
        if c in seen:
            continue
        seen.add(c)
        try:
            if cand.exists():
                _MODEKS_ICO_CACHE = str(cand.resolve())
                return _MODEKS_ICO_CACHE
        except Exception:
            pass

    return ""


def apply_modeks_window_icon(win, force: bool = False):
    """Tk/Toplevel pencerelerine MODEKS ico uygular."""
    try:
        if win is None or not hasattr(win, "winfo_exists"):
            return False
        if not force and getattr(win, "_mds_modeks_icon_applied", False):
            return True
        try:
            if not win.winfo_exists():
                return False
        except Exception:
            return False

        ico_path = get_modeks_ico_path()
        if not ico_path:
            return False

        ok = False
        try:
            win.iconbitmap(default=ico_path)
            ok = True
        except Exception:
            try:
                win.iconbitmap(ico_path)
                ok = True
            except Exception:
                ok = False

        if not ok:
            try:
                win.tk.call('wm', 'iconbitmap', win._w, ico_path)
                ok = True
            except Exception:
                ok = False

        if ok:
            try:
                win._mds_modeks_icon_applied = True
            except Exception:
                pass
        return ok
    except Exception:
        return False


def install_modeks_icon_for_root(root):
    try:
        if root is None:
            return False
        return apply_modeks_window_icon(root, force=True)
    except Exception:
        return False


_ORIGINAL_TOPLEVEL_INIT = None


def install_global_toplevel_enhancements():
    """Uygulamadaki Toplevel formlara otomatik geliştirmeler ekler."""
    global _ORIGINAL_TOPLEVEL_INIT
    if _ORIGINAL_TOPLEVEL_INIT is not None:
        return

    _ORIGINAL_TOPLEVEL_INIT = tk.Toplevel.__init__

    def _patched_toplevel_init(self, *args, **kwargs):
        _ORIGINAL_TOPLEVEL_INIT(self, *args, **kwargs)
        try:
            self.after(0, lambda w=self: apply_modeks_window_icon(w, force=True))
        except Exception:
            pass
        try:
            if self.__class__.__module__.startswith("ui."):
                self.after(0, lambda w=self: ensure_modeks_brand_header(w))
        except Exception:
            pass
        try:
            # Formun kendi kapat butonu varsa global handler ekleme
            self.after(0, lambda w=self: (
                None if getattr(w, "_mds_has_own_close", False)
                else ensure_window_close_button(w)
            ))
        except Exception:
            pass
        try:
            # Ağır işlemlere sebep olmaması için sadece UI formlarda ve idle anında uygula
            if self.__class__.__module__.startswith("ui."):
                self.after_idle(lambda w=self: enhance_form_loading_feedback(w))
        except Exception:
            pass

    tk.Toplevel.__init__ = _patched_toplevel_init


# NOT: form_load_optimizer artık burada import edilmiyor.
# Circular import önlemek için main_app.py'den explicit çağrılacak.
