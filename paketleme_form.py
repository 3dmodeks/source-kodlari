# ui/paketleme_form.py
# MDS CRM — Paketleme Formu (Tarih formatı dd.mm.yy)

import tkinter as tk
from tkinter import ttk, messagebox
import logging
import os
from datetime import datetime, date
import threading
import re
from ui.i18n import personal_greeting
from ui.ui_helpers import fmt_date
from ui.date_widgets import create_tr_date_widget, open_date_dropdown

try:
    from PIL import Image, ImageTk, ImageOps, ImageDraw, ImageFont
    PIL_AVAILABLE = True
except Exception:
    PIL_AVAILABLE = False

try:
    from ui.user_avatar_mixin import UserAvatarMixin
    _MIXIN_BASE = UserAvatarMixin
except ImportError:
    _MIXIN_BASE = object

# BUG-05 FIX: OrderWorkflowService kullan → merkezi iş kuralları + SIPARIS_LOG kaydı
try:
    from core.order_workflow_service import OrderWorkflowService, OrderWorkflowError
    _WORKFLOW_AVAILABLE = True
except ImportError:
    _WORKFLOW_AVAILABLE = False
    OrderWorkflowError = Exception

try:
    from _shared_utils import is_acil as _is_acil_shared, uyari_metinleri, format_delivery_eta
except ImportError:
    def _is_acil_shared(r): return False
    def uyari_metinleri(m): return [], []
    def format_delivery_eta(*args, **kwargs): return "Teslim tarihi yok"

logger = logging.getLogger(__name__)


def _set_cur_timeout(cur, secs=300):
    try:
        cur.timeout = int(secs)
    except Exception:
        pass

SIP_MIN    = 140_000
REFRESH_MS = 30_000
ACIL_RENK2 = "+Speshno 5 rabotni dni!"

BG_DARK    = "#0d1b2a"
BG_HDR     = "#1b2838"
BG_STAT    = "#0f3460"
BG_MID     = "#16213e"
BG_CARD    = "#1e2a3a"
BG_LIST    = "#1b2838"
ACCENT     = "#e94560"
GREEN      = "#2ecc71"
ORANGE     = "#f39c12"
BLUE       = "#3498db"
CYAN       = "#1abc9c"
RED        = "#e74c3c"
PURPLE     = "#9b59b6"
WHITE      = "#ecf0f1"
TEXT_DIM   = "#7f8c8d"
YELLOW     = "#f1c40f"

TAG_NORMAL = {"background": "#1e2a3a", "foreground": WHITE}
TAG_ACIL   = {"background": "#4a0a0a", "foreground": "#ff9999"}
TAG_KARGO  = {"background": "#0d2a3a", "foreground": "#90d4ff"}
TAG_FAB    = {"background": "#0d3a1a", "foreground": "#90ffb0"}
TAG_ACIL_K = {"background": "#5a0a1a", "foreground": "#ffb0c0"}

def _fmt(val):
    return fmt_date(val)

def _fmt_tarih(val):
    return fmt_date(val)

def _is_acil(renk2, turu=""):
    def _chk(s):
        if not s: return False
        sl = str(s).lower().replace("\u0131","i")
        return (ACIL_RENK2.lower() in sl or
                any(k in sl for k in ["acil","speshno","\u0441\u043f\u0435\u0448","urgent"]))
    return _chk(renk2) or _chk(turu)

try:
    from utils import format_number, format_m2, format_adet
except Exception:
    def format_number(v, decimals=2):
        try: val = float(v)
        except (ValueError, TypeError): val = 0.0
        return f"{val:,.{decimals}f}".replace(",","X").replace(".","," ).replace("X",".")
    def format_m2(v): return f"{format_number(v)} m²"
    def format_adet(v):
        try: val = int(round(float(v)))
        except (ValueError, TypeError): val = 0
        return f"{val:,}".replace(",",".")


def _is_kargo(kargo, musteri):
    if kargo and str(kargo).strip():
        return True
    if musteri and "ANGEL" in str(musteri).upper() and "DICHEV" in str(musteri).upper().replace("İ","I"):
        return True
    return False

def _bekleyen_gun(membran_val):
    if not membran_val:
        return None
    try:
        if isinstance(membran_val, datetime):
            return (datetime.now() - membran_val).days
        s = str(membran_val).strip()
        for fmt in ("%d.%m.%y %H:%M", "%d.%m.%y", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                return (datetime.now() - datetime.strptime(s[:len(fmt)], fmt)).days
            except Exception:
                pass
    except Exception:
        pass
    return None

def _parse_date_only(val):
    if not val:
        return None
    try:
        if isinstance(val, datetime):
            return val.date()
        if isinstance(val, date):
            return val
        s = str(val).strip()
        if not s:
            return None
        samples = [s, s[:19], s[:16], s[:10]]
        for sample in samples:
            for fmt in (
                "%d.%m.%Y %H:%M:%S",
                "%d.%m.%Y %H:%M",
                "%d.%m.%y %H:%M",
                "%d.%m.%Y",
                "%d.%m.%y",
                "%Y-%m-%d %H:%M:%S",
                "%Y-%m-%d %H:%M",
                "%Y-%m-%d",
            ):
                try:
                    return datetime.strptime(sample, fmt).date()
                except Exception:
                    pass
    except Exception:
        pass
    return None

def _teslim_gun_kalan(teslim_val, today=None):
    teslim_date = _parse_date_only(teslim_val)
    if not teslim_date:
        return None
    ref_day = today or date.today()
    return (teslim_date - ref_day).days

class PaketlemeForm(tk.Frame, _MIXIN_BASE):
    REFRESH_MS = REFRESH_MS
    _mds_has_own_close = True

    def __init__(self, parent, db_manager, on_logout=None, kullanici="", ad_soyad="", rol="paketleme"):
        super().__init__(parent, bg=BG_DARK)
        self.db          = db_manager
        self.kullanici   = kullanici
        self.ad_soyad    = ad_soyad
        self.rol         = rol
        self.on_logout   = on_logout
        self._refresh_job = None
        self._loading    = False
        self._pending_refresh = False
        self._active_ops = set()
        self._db_lock    = threading.Lock()
        self._blink_job  = None
        self._blink_on   = True
        self._show_teslim_geciken = False
        self._last_key_time = 0.0  # barkod hızı algılama

        today = datetime.now().strftime("%d.%m.%Y")
        self._baslangic  = tk.StringVar(value=today)
        self._bitis      = tk.StringVar(value=today)
        self._paket_logo_mode = tk.StringVar(value="logolu")

        self._rows_cache = []
        self._fragile_banner_cache = {}
        self._pil_font_cache = {}
        self._search_job = None  # debounce timer

        self._build_ui()
        self.after(80, self._refresh)
        self._schedule_refresh()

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

    def _get_pil_font(self, size: int, bold: bool = False):
        if not PIL_AVAILABLE:
            return None
        size = max(8, int(size))
        key = ("b" if bold else "r", size)
        cached = self._pil_font_cache.get(key)
        if cached is not None:
            return cached

        names = [
            "arialbd.ttf" if bold else "arial.ttf",
            "segoeuib.ttf" if bold else "segoeui.ttf",
            "calibrib.ttf" if bold else "calibri.ttf",
        ]
        candidates = []
        if os.name == "nt":
            candidates.extend(os.path.join(r"C:\Windows\Fonts", name) for name in names)
        candidates.extend(names)

        for path in candidates:
            try:
                font = ImageFont.truetype(path, size=size)
                self._pil_font_cache[key] = font
                return font
            except Exception:
                continue

        font = ImageFont.load_default()
        self._pil_font_cache[key] = font
        return font

    def _build_fragile_banner_image(self, width: int, height: int):
        if not PIL_AVAILABLE:
            return None

        width = max(140, int(width))
        height = max(70, int(height))
        key = (width, height)
        cached = self._fragile_banner_cache.get(key)
        if cached is not None:
            return cached

        img = Image.new("RGBA", (width, height), (255, 255, 255, 255))
        draw = ImageDraw.Draw(img)
        red = (217, 4, 22, 255)
        dark = (44, 62, 80, 255)
        white_rgba = (255, 255, 255, 255)
        line_w = max(2, min(width, height) // 38)

        def _text_size(text, font):
            try:
                box = draw.textbbox((0, 0), text, font=font)
                return box[2] - box[0], box[3] - box[1]
            except Exception:
                try:
                    return draw.textsize(text, font=font)
                except Exception:
                    return (len(text) * max(6, font.size // 2), max(10, font.size))

        def _center_text(box, text, font, fill):
            x0, y0, x1, y1 = box
            tw, th = _text_size(text, font)
            draw.text(
                (x0 + (x1 - x0 - tw) / 2, y0 + (y1 - y0 - th) / 2 - 1),
                text,
                font=font,
                fill=fill,
            )

        def _icon_glass(box):
            x0, y0, x1, y1 = box
            bw, bh = x1 - x0, y1 - y0
            cx = (x0 + x1) / 2
            top = y0 + bh * 0.16
            bowl_bottom = y0 + bh * 0.56
            stem_bottom = y0 + bh * 0.82
            draw.polygon(
                [
                    (cx - bw * 0.20, top),
                    (cx + bw * 0.20, top),
                    (cx + bw * 0.11, bowl_bottom),
                    (cx - bw * 0.11, bowl_bottom),
                ],
                outline=dark,
                width=line_w,
            )
            draw.line((cx, bowl_bottom, cx, stem_bottom), fill=dark, width=line_w)
            draw.line(
                (cx - bw * 0.16, stem_bottom, cx + bw * 0.16, stem_bottom),
                fill=dark,
                width=line_w,
            )
            draw.line(
                (cx - bw * 0.08, top + bh * 0.05, cx + bw * 0.03, bowl_bottom - bh * 0.06),
                fill=red,
                width=max(2, line_w - 1),
            )
            draw.line(
                (cx + bw * 0.03, bowl_bottom - bh * 0.06, cx - bw * 0.02, stem_bottom - bh * 0.08),
                fill=red,
                width=max(2, line_w - 1),
            )

        def _icon_hands(box):
            x0, y0, x1, y1 = box
            bw, bh = x1 - x0, y1 - y0
            cx = (x0 + x1) / 2
            box_w = bw * 0.30
            box_h = bh * 0.19
            bx0 = cx - box_w / 2
            by0 = y0 + bh * 0.18
            draw.rectangle((bx0, by0, bx0 + box_w, by0 + box_h), outline=dark, width=line_w)
            left = [
                (x0 + bw * 0.12, y1 - bh * 0.20),
                (x0 + bw * 0.28, y1 - bh * 0.44),
                (cx - bw * 0.03, y1 - bh * 0.30),
            ]
            right = [
                (x1 - bw * 0.12, y1 - bh * 0.20),
                (x1 - bw * 0.28, y1 - bh * 0.44),
                (cx + bw * 0.03, y1 - bh * 0.30),
            ]
            draw.line(left, fill=dark, width=line_w)
            draw.line(right, fill=dark, width=line_w)
            draw.arc(
                (cx - bw * 0.16, y1 - bh * 0.38, cx + bw * 0.16, y1 - bh * 0.12),
                start=200,
                end=340,
                fill=dark,
                width=max(1, line_w - 1),
            )

        def _icon_up_arrows(box):
            x0, y0, x1, y1 = box
            bw, bh = x1 - x0, y1 - y0
            for frac in (0.38, 0.62):
                ax = x0 + bw * frac
                tail_y = y1 - bh * 0.18
                head_y = y0 + bh * 0.18
                draw.line((ax, tail_y, ax, head_y + bh * 0.14), fill=dark, width=line_w)
                draw.polygon(
                    [
                        (ax, head_y),
                        (ax - bw * 0.09, head_y + bh * 0.16),
                        (ax + bw * 0.09, head_y + bh * 0.16),
                    ],
                    outline=dark,
                    fill=None,
                    width=line_w,
                )
            draw.line(
                (x0 + bw * 0.22, y1 - bh * 0.12, x1 - bw * 0.22, y1 - bh * 0.12),
                fill=dark,
                width=max(1, line_w - 1),
            )

        def _icon_umbrella(box):
            x0, y0, x1, y1 = box
            bw, bh = x1 - x0, y1 - y0
            cx = (x0 + x1) / 2
            arc_box = (cx - bw * 0.28, y0 + bh * 0.16, cx + bw * 0.28, y0 + bh * 0.60)
            draw.arc(arc_box, start=180, end=360, fill=dark, width=line_w)
            draw.line((cx, y0 + bh * 0.38, cx, y1 - bh * 0.20), fill=dark, width=line_w)
            draw.arc(
                (cx - bw * 0.05, y1 - bh * 0.30, cx + bw * 0.12, y1 - bh * 0.09),
                start=90,
                end=265,
                fill=dark,
                width=line_w,
            )
            for frac in (-0.18, 0.0, 0.18):
                draw.line(
                    (cx, y0 + bh * 0.38, cx + bw * frac, y0 + bh * 0.52),
                    fill=dark,
                    width=max(1, line_w - 1),
                )

        def _icon_dolly(box):
            x0, y0, x1, y1 = box
            bw, bh = x1 - x0, y1 - y0
            cx = (x0 + x1) / 2
            box_l = cx - bw * 0.18
            box_t = y0 + bh * 0.18
            box_r = cx + bw * 0.10
            box_b = y0 + bh * 0.45
            draw.rectangle((box_l, box_t, box_r, box_b), outline=dark, width=line_w)
            draw.line((box_r, box_t, cx + bw * 0.24, y0 + bh * 0.08), fill=dark, width=line_w)
            plat_y = y1 - bh * 0.18
            draw.line((cx - bw * 0.24, plat_y, cx + bw * 0.18, plat_y), fill=dark, width=line_w)
            draw.line((cx - bw * 0.15, box_b, cx - bw * 0.15, plat_y), fill=dark, width=line_w)
            draw.line((cx + bw * 0.06, box_b, cx + bw * 0.06, plat_y), fill=dark, width=line_w)
            wheel_r = bw * 0.05
            draw.ellipse(
                (cx - bw * 0.24, plat_y - wheel_r, cx - bw * 0.14, plat_y + wheel_r),
                outline=dark,
                width=line_w,
            )
            draw.ellipse(
                (cx + bw * 0.08, plat_y - wheel_r, cx + bw * 0.18, plat_y + wheel_r),
                outline=dark,
                width=line_w,
            )

        header_h = max(18, int(height * 0.38))
        footer_h = max(10, int(height * 0.16))
        icons_top = header_h
        icons_bottom = height - footer_h
        draw.rectangle((0, 0, width - 1, height - 1), outline=red, width=max(1, line_w - 1))
        draw.rectangle((0, 0, width - 1, header_h), fill=red, outline=red)
        draw.rectangle((0, icons_bottom, width - 1, height - 1), fill=red, outline=red)

        title_font = self._get_pil_font(header_h * 0.62, bold=True)
        footer_font = self._get_pil_font(footer_h * 0.52, bold=True)
        _center_text((0, 0, width, header_h), "FRAGILE", title_font, white_rgba)
        _center_text((0, icons_bottom, width, height), "PLEASE HANDLE WITH CARE", footer_font, white_rgba)

        icon_drawers = (
            _icon_glass,
            _icon_hands,
            _icon_up_arrows,
            _icon_umbrella,
            _icon_dolly,
        )
        icon_w = width / len(icon_drawers)
        for idx, drawer in enumerate(icon_drawers):
            ix0 = int(idx * icon_w)
            ix1 = int((idx + 1) * icon_w)
            draw.rectangle((ix0, icons_top, ix1, icons_bottom), outline=red, width=max(1, line_w - 1))
            drawer((ix0 + 2, icons_top + 2, ix1 - 2, icons_bottom - 2))

        self._fragile_banner_cache[key] = img
        return img

    def _draw_fragile_banner_preview(self, canvas_obj, x: int, y: int, width: int, height: int, refs: dict):
        banner = self._build_fragile_banner_image(width, height)
        if banner is not None and PIL_AVAILABLE:
            refs["fragile"] = ImageTk.PhotoImage(banner)
            canvas_obj.create_image(x, y, image=refs["fragile"], anchor="nw")
            return

        canvas_obj.create_rectangle(x, y, x + width, y + height, fill="#d90416", outline="#a30010", width=2)
        canvas_obj.create_text(
            x + width / 2,
            y + height / 2,
            text="KIRILACAK",
            font=("Helvetica", max(10, int(height * 0.22)), "bold"),
            fill="#ffffff",
            anchor="center",
        )

    def _draw_fragile_banner_pdf(self, c, x, y, width, height):
        from reportlab.lib.colors import HexColor, white
        from reportlab.lib.utils import ImageReader

        banner = self._build_fragile_banner_image(int(max(200, width * 3)), int(max(100, height * 3)))
        if banner is not None:
            try:
                c.drawImage(ImageReader(banner), x, y, width=width, height=height, mask="auto")
                return
            except Exception as e:
                logger.debug("Fragile band PDF fallback: %s", e)

        c.setFillColor(HexColor("#d90416"))
        c.setStrokeColor(HexColor("#a30010"))
        c.rect(x, y, width, height, stroke=1, fill=1)
        c.setFillColor(white)
        c.setFont("Helvetica-Bold", 12)
        c.drawCentredString(x + width / 2, y + height / 2 - 4, "KIRILACAK")

    def _resolve_label_logo_path(self):
        base = os.path.dirname(__file__)
        root = os.path.dirname(base)
        for logo_path in (
            os.path.join(root, "assets", "modeks_logo.png"),
            os.path.join(root, "assets", "logo.png"),
            r"C:\MDSABLON_BG\LOGO\logo.png",
            r"C:\MDSABLON_BG\LOGO\logo.jpg",
            r"C:\MDSABLON_BG\LOGO\LOGO.png",
            os.path.join(root, "modeks_logo.png"),
            os.path.join(root, "logo.png"),
            os.path.join(base, "modeks_logo.png"),
            os.path.join(base, "logo.png"),
        ):
            if os.path.isfile(logo_path):
                return logo_path
        return ""

    def _build_ui(self):
        self.pack(fill="both", expand=True)
        self._build_header()
        self._build_stat_panel()
        self._build_mid_panel()
        self._build_list()
        self._build_statusbar()

    def _build_header(self):
        hdr = tk.Frame(self, bg=BG_HDR)
        hdr.pack(fill="x")

        # Sol bölüm - Logo ve Başlık
        sol = tk.Frame(hdr, bg=BG_HDR)
        sol.pack(side="left", padx=(10, 0), pady=6)

        logo_col = tk.Frame(sol, bg=BG_HDR)
        logo_col.pack(side="left", padx=(0, 12))
        self._logo_ref = None
        try:
            import os as _os
            from PIL import Image as _I, ImageTk as _IT
            for _lp in [
                _os.path.join(_os.path.dirname(__file__), "..", "assets", "modeks_logo.png"),
                _os.path.join(_os.path.dirname(__file__), "..", "assets", "logo.png"),
                r"C:\MDSABLON_BG\LOGO\logo.png",
                r"C:\MDSABLON_BG\LOGO\logo.jpg",
                r"C:\MDSABLON_BG\LOGO\LOGO.png",
                _os.path.join(_os.path.dirname(__file__), "..", "modeks_logo.png"),
                _os.path.join(_os.path.dirname(__file__), "modeks_logo.png"),
                _os.path.join(_os.path.dirname(__file__), "logo.png"),
            ]:
                if _os.path.exists(_lp):
                    _img = _I.open(_lp)
                    _h = 52; _w = int(_img.width * _h / _img.height)
                    self._logo_ref = _IT.PhotoImage(_img.resize((_w, _h), _I.LANCZOS))
                    tk.Label(logo_col, image=self._logo_ref, bg=BG_HDR, bd=0).pack()
                    break
        except Exception:
            pass
        if not self._logo_ref:
            tk.Label(logo_col, text="MODEKS", font=("Segoe UI", 18, "bold"),
                     fg=CYAN, bg=BG_HDR).pack()
        title_col = tk.Frame(sol, bg=BG_HDR)
        title_col.pack(side="left")
        tk.Label(title_col, text="PAKETLENECEK", font=("Segoe UI", 16, "bold"),
                 fg=CYAN, bg=BG_HDR, anchor="w").pack(anchor="w")
        tk.Label(title_col, text="Paketleme Operatörü",
                 font=("Segoe UI", 8), fg=TEXT_DIM, bg=BG_HDR, anchor="w").pack(anchor="w")
        self._greeting_lbl = tk.Label(
            title_col,
            text=personal_greeting(self.ad_soyad or self.kullanici or "Paketleme Operatörü"),
            font=("Segoe UI", 14, "bold"),
            fg="#60a5fa",
            bg=BG_HDR,
            anchor="w",
        )
        self._greeting_lbl.pack(anchor="w", pady=(4, 0))

        # Orta bölüm - P1 Göstergesi
        p1_frame = tk.Frame(hdr, bg=BG_HDR)
        p1_frame.pack(side="left", padx=20, pady=6)
        self.lbl_p1 = tk.Label(p1_frame, text="P1",
                               font=("Segoe UI", 28, "bold"),
                               fg=GREEN, bg=BG_HDR, width=3,
                               relief="raised", bd=2)
        self.lbl_p1.pack()

        # Sağ bölüm - Kullanıcı ve Çıkış
        sag = tk.Frame(hdr, bg=BG_HDR)
        sag.pack(side="right", padx=8, pady=4)

        if self.on_logout:
            self._btn(sag, "Cikis", self._logout, bg=RED
                      ).pack(side="top", anchor="e", pady=(0,4))

        try:
            av = self.build_user_avatar_widget(sag, bg=BG_HDR, size=56)
            av.pack(side="top", anchor="e", pady=(4,0))
        except Exception:
            pass

        tk.Frame(self, bg=CYAN, height=2).pack(fill="x")

    def _build_stat_panel(self):
        panel = tk.Frame(self, bg=BG_STAT)
        panel.pack(fill="x")

        # Sadece admin rolunde günlük ve aylık istatistikler göster
        is_admin = (getattr(self, 'rol', '') or '').lower() in ('admin', 'yönetici', 'root')

        if is_admin:
            gunluk_fr = tk.LabelFrame(panel, text="  GÜNLÜK  ",
                                      font=("Segoe UI", 8, "bold"),
                                      fg=ORANGE, bg=BG_STAT,
                                      bd=1, relief="groove")
            gunluk_fr.pack(side="left", padx=12, pady=6, fill="y")
            self.lbl_gunluk = tk.Label(gunluk_fr,
                                       text="KARGO M2: —\nKARGO Adet: —\nKARGO Paket: —\n\nFAB.TESLİM M2: —\nFAB.TESLİM Adet: —\nFAB.TESLİM Paket: —",
                                       font=("Courier New", 8),
                                       fg=WHITE, bg=BG_STAT,
                                       justify="left", anchor="nw")
            self.lbl_gunluk.pack(padx=8, pady=4)

            tk.Frame(panel, bg="#2c3e50", width=2).pack(side="left", fill="y", pady=6)

            aylik_fr = tk.LabelFrame(panel, text="  AYLIK  ",
                                     font=("Segoe UI", 8, "bold"),
                                     fg=GREEN, bg=BG_STAT,
                                     bd=1, relief="groove")
            aylik_fr.pack(side="left", padx=12, pady=6, fill="y")
            self.lbl_aylik = tk.Label(aylik_fr,
                                      text="KARGO M2: —\nKARGO Adet: —\nKARGO Paket: —\n\nFAB.TESLİM M2: —\nFAB.TESLİM Adet: —\nFAB.TESLİM Paket: —",
                                      font=("Courier New", 8),
                                      fg=WHITE, bg=BG_STAT,
                                      justify="left", anchor="nw")
            self.lbl_aylik.pack(padx=8, pady=4)

            tk.Frame(panel, bg="#2c3e50", width=2).pack(side="left", fill="y", pady=6)

        else:
            self.lbl_gunluk = None
            self.lbl_aylik = None

        # PAKET BEKLEYEN - Görseldeki tasarıma uygun
        bkl_fr = tk.LabelFrame(panel, text="  PAKET BEKLEYEN  ",
                               font=("Segoe UI", 8, "bold"),
                               fg=YELLOW, bg=BG_STAT,
                               bd=1, relief="groove")
        bkl_fr.pack(side="left", padx=12, pady=6, fill="y")
        self.lbl_bekleyen_kargo = tk.Label(bkl_fr,
                                           text="KARGO M2: —",
                                           font=("Segoe UI", 10, "bold"),
                                           fg="#90d4ff", bg=BG_STAT,
                                           justify="left", anchor="nw")
        self.lbl_bekleyen_kargo.pack(padx=8, pady=(4, 2))
        self.lbl_bekleyen_fab = tk.Label(bkl_fr,
                                         text="FAB.TESLİM M2: —",
                                         font=("Segoe UI", 10, "bold"),
                                         fg="#90ffb0", bg=BG_STAT,
                                         justify="left", anchor="nw")
        self.lbl_bekleyen_fab.pack(padx=8, pady=(0, 4))

        tk.Frame(panel, bg="#2c3e50", width=2).pack(side="left", fill="y", pady=6)

        # PAKETLENECEK - Kargo ve Fab.Teslim
        pkl_fr = tk.LabelFrame(panel, text="  PAKETLENECEK  ",
                              font=("Segoe UI", 8, "bold"),
                              fg=ORANGE, bg=BG_STAT,
                              bd=1, relief="groove")
        pkl_fr.pack(side="left", padx=10, pady=6, fill="y")
        self.lbl_paketlenecek_kargo = tk.Label(pkl_fr,
                                               text="KARGO: —",
                                               font=("Segoe UI", 10, "bold"),
                                               fg=ORANGE, bg=BG_STAT,
                                               justify="left", anchor="nw")
        self.lbl_paketlenecek_kargo.pack(padx=8, pady=(4, 2))
        self.lbl_paketlenecek_fab = tk.Label(pkl_fr,
                                             text="FAB.TESLIM: —",
                                             font=("Segoe UI", 10, "bold"),
                                             fg=ORANGE, bg=BG_STAT,
                                             justify="left", anchor="nw")
        self.lbl_paketlenecek_fab.pack(padx=8, pady=(0, 4))

        tk.Frame(panel, bg="#2c3e50", width=2).pack(side="left", fill="y", pady=6)

        # PAKETLENEN - Kargo ve Fab.Teslim
        plt_fr = tk.LabelFrame(panel, text="  PAKETLENEN (BUGUN)  ",
                             font=("Segoe UI", 8, "bold"),
                             fg=GREEN, bg=BG_STAT,
                             bd=1, relief="groove")
        plt_fr.pack(side="left", padx=10, pady=6, fill="y")
        self.lbl_paketlenen_kargo = tk.Label(plt_fr,
                                             text="KARGO: —",
                                             font=("Segoe UI", 10, "bold"),
                                             fg=GREEN, bg=BG_STAT,
                                             justify="left", anchor="nw")
        self.lbl_paketlenen_kargo.pack(padx=8, pady=(4, 2))
        self.lbl_paketlenen_fab = tk.Label(plt_fr,
                                            text="FAB.TESLIM: —",
                                            font=("Segoe UI", 10, "bold"),
                                            fg=GREEN, bg=BG_STAT,
                                            justify="left", anchor="nw")
        self.lbl_paketlenen_fab.pack(padx=8, pady=(0, 4))

        tk.Frame(panel, bg="#2c3e50", width=2).pack(side="left", fill="y", pady=6)

        # Sadece admin rolunde tarih araligi göster
        if is_admin:
            tarih_fr = tk.Frame(panel, bg=BG_STAT)
            tarih_fr.pack(side="left", padx=12, pady=6, fill="y")

            top_row = tk.Frame(tarih_fr, bg=BG_STAT)
            top_row.pack(fill="x")
            tk.Label(top_row, text="Baslangic:", font=("Segoe UI", 8),
                     fg=TEXT_DIM, bg=BG_STAT).pack(side="left")
            self._w_tarih_baslangic = create_tr_date_widget(
                top_row,
                textvariable=self._baslangic,
                width=11,
                font=("Segoe UI", 9, "bold"),
                entry_bg="#2c3e50",
                entry_fg=WHITE,
                entry_border=BLUE,
                focus_border=CYAN,
                calendar_bg=BG_CARD,
                calendar_fg=WHITE,
                header_bg=BLUE,
                header_fg="#ffffff",
                select_bg=PURPLE,
                select_fg="#ffffff",
                weekend_fg="#9bd3ff",
                other_bg=BG_MID,
                other_fg=TEXT_DIM,
                fallback_bg="#2c3e50",
                fallback_fg=WHITE,
                fallback_border=BLUE,
            )
            self._w_tarih_baslangic.pack(side="left", padx=(2, 8))
            bas_popup_btn = tk.Button(
                top_row,
                text="📅",
                font=("Segoe UI", 8, "bold"),
                bg=BLUE,
                fg="white",
                relief="flat",
                bd=0,
                padx=4,
                pady=2,
                cursor="hand2",
                activebackground=CYAN,
                activeforeground=BG_DARK,
            )
            bas_popup_btn.configure(command=lambda w=self._w_tarih_baslangic, a=bas_popup_btn: open_date_dropdown(w, anchor_widget=a))
            bas_popup_btn.pack(side="left", padx=(0, 8))
            tk.Label(top_row, text="Bitis:", font=("Segoe UI", 8),
                     fg=TEXT_DIM, bg=BG_STAT).pack(side="left")
            self._w_tarih_bitis = create_tr_date_widget(
                top_row,
                textvariable=self._bitis,
                width=11,
                font=("Segoe UI", 9, "bold"),
                entry_bg="#2c3e50",
                entry_fg=WHITE,
                entry_border=BLUE,
                focus_border=CYAN,
                calendar_bg=BG_CARD,
                calendar_fg=WHITE,
                header_bg=BLUE,
                header_fg="#ffffff",
                select_bg=GREEN,
                select_fg="#ffffff",
                weekend_fg="#9bd3ff",
                other_bg=BG_MID,
                other_fg=TEXT_DIM,
                fallback_bg="#2c3e50",
                fallback_fg=WHITE,
                fallback_border=BLUE,
            )
            self._w_tarih_bitis.pack(side="left", padx=(2, 8))
            bit_popup_btn = tk.Button(
                top_row,
                text="📅",
                font=("Segoe UI", 8, "bold"),
                bg=BLUE,
                fg="white",
                relief="flat",
                bd=0,
                padx=4,
                pady=2,
                cursor="hand2",
                activebackground=CYAN,
                activeforeground=BG_DARK,
            )
            bit_popup_btn.configure(command=lambda w=self._w_tarih_bitis, a=bit_popup_btn: open_date_dropdown(w, anchor_widget=a))
            bit_popup_btn.pack(side="left", padx=(0, 8))
            self._btn(top_row, "TARIH ARALIGI GETIR",
                      self._tarih_aralik_hesapla,
                      bg=PURPLE, padx=10, pady=3
                      ).pack(side="left", padx=(0, 6))

            self.lbl_tarih_sonuc = tk.Label(tarih_fr,
                                            text="—",
                                            font=("Courier New", 8),
                                            fg=CYAN, bg=BG_STAT,
                                            justify="left", anchor="nw")
            self.lbl_tarih_sonuc.pack(fill="x", pady=(4, 0))

            tk.Frame(panel, bg="#2c3e50", width=2).pack(side="left", fill="y", pady=6)
        else:
            self.lbl_tarih_sonuc = None

        # Son Okutulan
        son_fr = tk.LabelFrame(panel, text="  SON OKUTULAN  ",
                              font=("Segoe UI", 8, "bold"),
                              fg=BLUE, bg=BG_STAT,
                              bd=1, relief="groove")
        son_fr.pack(side="left", padx=12, pady=6, fill="y")
        self.lbl_son_okutulan = tk.Label(son_fr,
                                         text="—",
                                         font=("Segoe UI", 14, "bold"),
                                         fg=BLUE, bg=BG_STAT,
                                         justify="left", anchor="nw")
        self.lbl_son_okutulan.pack(padx=8, pady=4)

        # Kayan Uyarı Bandı (Marquee Ticker)
        self._build_marquee_ticker()

    def _build_marquee_ticker(self):
        """Kayan uyarı bandı oluşturur"""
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
        self._ticker_text = "TESLİM TARİHİ YAKLAŞANLARI ÖNCEKLİKLE PAKETLEYİNİZ."
        self._ticker_pos = 0
        self._ticker_speed = 1
        self._ticker_running = False

        # Canvas text item oluştur
        self._ticker_label = self._ticker_canvas.create_text(
            1200, 18, text=self._ticker_text, fill=YELLOW,
            font=("Segoe UI", 11, "bold"), anchor="w"
        )

        # Başlangıçtaki default mesajla ticker'ı başlat
        self.after(200, lambda: self._start_ticker_internal(["TESLİM TARİHİ YAKLAŞANLARI ÖNCEKLİKLE PAKETLEYİNİZ."]))

    def _start_ticker_internal(self, messages):
        """Ticker'ı dahili olarak başlatır"""
        try:
            if not hasattr(self, '_ticker_canvas'):
                return
            if not self._ticker_canvas.winfo_exists():
                return

            if not messages:
                messages = ["TESLİM TARİHİ YAKLAŞANLARI ÖNCEKLİKLE PAKETLEYİNİZ."]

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

            # Yanıp sönme efekti
            if hasattr(self, '_blink_on') and self._blink_on:
                self._ticker_canvas.config(bg="#2a0a00")
            else:
                self._ticker_canvas.config(bg="#1a0a00")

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
            messages = ["TESLİM TARİHİ YAKLAŞANLARI ÖNCEKLİKLE PAKETLEYİNİZ."]
        self._start_ticker(messages)

    def _build_mid_panel(self):
        mid = tk.Frame(self, bg=BG_MID, pady=8)
        mid.pack(fill="x", padx=8, pady=(6, 0))

        # Sol bölüm - Barkod giriş ve butonlar
        left = tk.Frame(mid, bg=BG_MID)
        left.pack(side="left", fill="x", expand=True)

        scan_row = tk.Frame(left, bg=BG_MID)
        scan_row.pack(fill="x", pady=(0, 4))

        tk.Label(scan_row, text="Barkod / Sipariş No:",
                 font=("Segoe UI", 11, "bold"),
                 fg=WHITE, bg=BG_MID
                 ).pack(side="left", padx=(12, 8))

        self.ent_barkod = tk.Entry(scan_row,
                                   font=("Courier New", 15, "bold"),
                                   width=18, relief="flat",
                                   bg="#2c3e50", fg=WHITE,
                                   insertbackground=WHITE,
                                   highlightthickness=2,
                                   highlightcolor=CYAN,
                                   highlightbackground="#34495e")
        self.ent_barkod.pack(side="left", padx=(0, 10), ipady=5)
        self.ent_barkod.bind("<Return>",    self._on_scan)
        self.ent_barkod.bind("<KeyPress>",  self._on_barkod_keypress)
        self.ent_barkod.bind("<KeyRelease>", self._on_key)
        self.ent_barkod.focus_set()

        self._btn(scan_row, "PAKETLEME TAMAM -> TESLİME HAZIR",
                  self._on_scan, bg=GREEN, fg="#0d1b2a", padx=16, pady=6
                  ).pack(side="left", padx=(0, 10))

        self._btn(scan_row, "YENİLE REFLESH",
                  self._refresh_click, bg="#27ae60", fg=WHITE, padx=14, pady=6
                  ).pack(side="left", padx=(0, 8))

        self.btn_teslim_geciken = self._btn(
            scan_row,
            "TESLİMİ 1+ GÜN GEÇENLER",
            self._toggle_teslim_geciken,
            bg=YELLOW,
            fg=BG_DARK,
            padx=14,
            pady=6,
        )
        self.btn_teslim_geciken.pack(side="left", padx=(0, 8))

        self.lbl_msg = tk.Label(left, text="",
                                font=("Segoe UI", 10, "bold"),
                                bg=BG_MID, fg=GREEN,
                                wraplength=700, anchor="w")
        self.lbl_msg.pack(fill="x", padx=12, pady=(0, 2))
        self._update_teslim_geciken_button()

    def _build_list(self):
        lf = tk.Frame(self, bg=BG_LIST)
        lf.pack(fill="both", expand=True, padx=8, pady=(4, 2))

        self.lbl_list_hint = tk.Label(
            lf,
            text=self._list_heading_text(),
            font=("Segoe UI", 9, "bold"),
            bg=BG_LIST, fg=TEXT_DIM, anchor="w"
        )
        self.lbl_list_hint.pack(fill="x", padx=4, pady=(4, 2))

        search_row = tk.Frame(lf, bg=BG_LIST)
        search_row.pack(fill="x", padx=4, pady=(0, 4))
        tk.Label(search_row, text="🔍 Arama:",
                 font=("Segoe UI", 9), fg=TEXT_DIM, bg=BG_LIST
                 ).pack(side="left", padx=(0, 6))
        self.ent_ara = tk.Entry(search_row,
                                font=("Segoe UI", 10),
                                bg="#2c3e50", fg=WHITE,
                                relief="flat", width=30,
                                insertbackground=WHITE,
                                highlightthickness=1,
                                highlightcolor=CYAN,
                                highlightbackground="#34495e")
        self.ent_ara.pack(side="left", ipady=3)
        self.ent_ara.bind("<KeyRelease>", self._on_search_debounced)

        cols = ("sipno","musteri","model","renk","renk2",
                "m2","adet","adres","sip_t","tes_t","durum","kargo_durum")
        col_defs = [
            ("sipno",      "Sipariş No",     80),
            ("musteri",    "Müşteri",        150),
            ("model",      "Model",           80),
            ("renk",       "Renk",           170),
            ("renk2",      "RENK2",           60),
            ("m2",         "M2",              55),
            ("adet",       "Adet",            55),
            ("adres",      "Adres",          100),
            ("sip_t",      "Sipariş Tarihi", 120),
            ("tes_t",      "Teslimat Tarihi", 100),
            ("durum",      "Durum",          360),
            ("kargo_durum","KARGO DURUM",     90),
        ]

        self._tree_cols = cols
        self._tree_base_widths = [w for _, _, w in col_defs]
        self._tree_base_total_width = sum(self._tree_base_widths)
        self._all_rows_data = []

        frame = tk.Frame(lf, bg=BG_LIST)
        frame.pack(fill="both", expand=True)

        filter_canvas = tk.Canvas(frame, bg=BG_LIST, height=28,
                                  highlightthickness=0, bd=0)
        filter_canvas.pack(fill="x", side="top")

        filter_inner = tk.Frame(filter_canvas, bg=BG_LIST)
        filter_window = filter_canvas.create_window((0, 0), window=filter_inner, anchor="nw")

        self._filter_canvas = filter_canvas
        self._filter_inner = filter_inner
        self._filter_window = filter_window
        self._column_filter_vars = {}
        self._filter_holders = {}

        for col, txt, w in col_defs:
            holder = tk.Frame(filter_inner, bg=BG_LIST, width=w, height=28,
                              highlightthickness=1,
                              highlightbackground="#34495e",
                              highlightcolor="#34495e", bd=0)
            holder.pack(side="left", fill="y")
            holder.pack_propagate(False)

            var = tk.StringVar()
            self._column_filter_vars[col] = var
            self._filter_holders[col] = holder

            ent = tk.Entry(holder, textvariable=var, font=("Segoe UI", 9),
                           bg="white", fg="#2c3e50", insertbackground="#2c3e50",
                           relief="flat", bd=0, justify="left")
            ent.pack(fill="both", expand=True, padx=1, pady=1)
            ent.bind("<KeyRelease>", self._filtrele)

        filter_inner.update_idletasks()
        filter_canvas.configure(scrollregion=(0, 0, self._tree_base_total_width, 28))

        vsb = ttk.Scrollbar(frame, orient="vertical")
        hsb = ttk.Scrollbar(frame, orient="horizontal")

        style = ttk.Style()
        try: style.theme_use("clam")
        except Exception: pass
        style.configure("Paket.Treeview",
                        background=BG_CARD,
                        foreground=WHITE,
                        fieldbackground=BG_CARD,
                        font=("Segoe UI", 9),
                        rowheight=24,
                        borderwidth=0)
        style.configure("Paket.Treeview.Heading",
                        background=BG_STAT,
                        foreground=ORANGE,
                        font=("Segoe UI", 9, "bold"),
                        relief="flat")
        style.map("Paket.Treeview",
                  background=[("selected", CYAN)],
                  foreground=[("selected", BG_DARK)])

        self.tree = ttk.Treeview(frame, columns=cols, show="headings",
                                 style="Paket.Treeview",
                                 yscrollcommand=vsb.set)

        vsb.config(command=self.tree.yview)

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
        vsb.pack(side="right", fill="y")
        hsb.pack(side="bottom", fill="x")
        self.tree.pack(fill="both", expand=True)

        for col, txt, w in col_defs:
            self.tree.heading(col, text=txt,
                              command=lambda c=col: self._sort(c))
            self.tree.column(col, width=w, anchor="center", minwidth=40, stretch=False)

        self._list_resize_job = None

        def _fit_columns(_event=None):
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
                    effective_widths = [max(40, int(round(w * scale))) for w in base_widths]
                    fark = visible_width - sum(effective_widths)
                    effective_widths[-1] += fark
                total_width = sum(effective_widths)
                for col, w in zip(self._tree_cols, effective_widths):
                    self.tree.column(col, width=w, minwidth=40, stretch=False)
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
                    self._filter_canvas.configure(scrollregion=(0, 0, total_width, 28))
                except Exception:
                    pass
            except Exception:
                pass

        def _schedule_fit(_event=None):
            try:
                if self._list_resize_job:
                    self.after_cancel(self._list_resize_job)
            except Exception:
                pass
            self._list_resize_job = self.after(30, _fit_columns)

        self.tree.bind("<Configure>", _schedule_fit, add="+")

        self.tree.tag_configure("normal",     background=BG_CARD,    foreground=WHITE)
        self.tree.tag_configure("kargo",      background="#0d2a3a",   foreground="#90d4ff")
        self.tree.tag_configure("fab",        background="#0d2a1a",   foreground="#90ffb0")
        self.tree.tag_configure("acil",       background="#b71c1c",   foreground="white")
        self.tree.tag_configure("acil_k",     background="#b71c1c",   foreground="white")
        self.tree.tag_configure("basilmicak", background="#1a2a1a",   foreground="#f1c40f")
        self.tree.tag_configure("teslim_gecikti",   background="#3a250d", foreground="#ffd88a")
        self.tree.tag_configure("teslim_gecikti_k", background="#3a1820", foreground="#ffd0a8")

        self.tree.bind("<Double-1>", self._on_dbl)
        self.tree.bind("<Return>",   self._on_enter)

    def _build_statusbar(self):
        sb = tk.Frame(self, bg=BG_STAT, height=28)
        sb.pack(fill="x"); sb.pack_propagate(False)
        self.lbl_status = tk.Label(sb, text="Hazır",
                                   font=("Segoe UI", 9),
                                   fg=WHITE, bg=BG_STAT, anchor="w")
        self.lbl_status.pack(side="left", padx=12)
        self.lbl_sayi = tk.Label(sb, text="",
                                 font=("Segoe UI", 9, "bold"),
                                 fg=ORANGE, bg=BG_STAT, anchor="e")
        self.lbl_sayi.pack(side="right", padx=12)

    def _refresh(self):
        if self._loading:
            self._pending_refresh = True
            return
        self._loading = True
        self.lbl_status.config(text="⏳ Yükleniyor...", fg=ORANGE)
        threading.Thread(target=self._load, daemon=True).start()

    def _refresh_click(self):
        threading.Thread(target=self._refresh_with_kargo_update, daemon=True).start()

    def _refresh_with_kargo_update(self):
        try:
            conn = self.db.get_sql_conn()
            cur  = conn.cursor()
            cur.execute("UPDATE SIPARISLER SET KARGO = 'KARGO' WHERE FARK = 1")
            conn.commit()
            cur.close()
            logger.debug("KARGO güncellendi: FARK=1 olanlar KARGO yapıldı")
        except Exception as e:
            logger.warning("KARGO güncelleme hatası: %s", e)
        self.after(0, self._refresh)

    def _load(self):
        with self._db_lock:
            try:
                def _txt(expr: str) -> str:
                    return f"NULLIF(LTRIM(RTRIM(CAST({expr} AS NVARCHAR(255)))), '')"

                def _dt(dt_col: str, text_col: str) -> str:
                    raw = _txt(text_col)
                    parsed = (
                        f"COALESCE("
                        f"TRY_CONVERT(DATETIME, {raw}, 104), "
                        f"TRY_CONVERT(DATETIME, {raw}, 120), "
                        f"TRY_CONVERT(DATETIME, {raw}, 121), "
                        f"TRY_CONVERT(DATETIME, {raw}, 126), "
                        f"TRY_CONVERT(DATETIME, {raw})"
                        f")"
                    )
                    return (
                        f"COALESCE("
                        f"CASE WHEN TRY_CONVERT(DATE, {dt_col}) = '1900-01-01' THEN NULL ELSE {dt_col} END, "
                        f"CASE WHEN TRY_CONVERT(DATE, {parsed}) = '1900-01-01' THEN NULL ELSE {parsed} END"
                        f")"
                    )

                sip_expr = _dt("s.SIPARISTARIHI_Tarih", "s.SIPARISTARIHI")
                teslim_expr = _dt("s.TESLIMTARIHI_Tarih", "s.TESLIMTARIHI")
                onay_expr = self._sql_effective_onay_expr("s")
                kesim_expr = self._sql_stage_datetime_expr("s.KESIM_Tarih", "s.KESIM")
                etiket_expr = self._sql_stage_datetime_expr("s.ETIKETTARIH_Tarih", "s.ETIKETTARIH")
                tutkal_expr = self._sql_stage_datetime_expr("s.TUTKAL_Tarih", "s.TUTKAL")
                membran_expr = self._sql_stage_datetime_expr("s.MEMBRAN_Tarih", "s.MEMBRAN")
                paket_expr = self._sql_stage_datetime_expr("s.PAKETLEME_Tarih", "s.PAKETLEME")
                sevk_expr = self._sql_stage_datetime_expr("s.SEVKTARIHI_Tarih", "s.SEVKTARIHI")
                extra_filter = ""
                if self._show_teslim_geciken:
                    extra_filter = f"""
                          AND {teslim_expr} IS NOT NULL
                          AND CAST({teslim_expr} AS DATE) <= DATEADD(DAY, -1, CAST(GETDATE() AS DATE))
                    """

                def _configure(cur):
                    try:
                        if hasattr(self.db, "configure_cursor_timeout"):
                            self.db.configure_cursor_timeout(cur)
                    except Exception:
                        pass
                    return cur

                def _run_query(sql):
                    if hasattr(self.db, "sql_cursor"):
                        with self.db.sql_cursor() as cur:
                            _configure(cur)
                            cur.execute(sql)
                            return cur.fetchall()
                    conn = self.db.get_sql_conn()
                    cur = _configure(conn.cursor())
                    _set_cur_timeout(cur)
                    try:
                        cur.execute(sql)
                        return cur.fetchall()
                    finally:
                        try:
                            cur.close()
                        except Exception:
                            pass

                # PRES→PAKET FIX: VW_SIPARISLER_TARIHLI yerine doğrudan SIPARISLER.
                # X_MEMBRAN (view) → MEMBRAN_Tarih (tablo); X_SEVKTARIHI → SEVKTARIHI_Tarih.
                # Membran presinde MEMBRAN_Tarih=GETDATE() yazılır; view bunu gecikmeli
                # veya farklı expose edebilir. Doğrudan tablo kolonu kesin çalışır.
                rows = _run_query(f"""
                        SELECT TOP 2000
                            s.SIPARISNO, s.MUSTERI, s.MODEL,
                            s.RENK, s.RENK2,
                            ISNULL(s.TOPLAMM2, ISNULL(s.M2, 0)) AS M2,
                            ISNULL(s.KAPAKADET, ISNULL(s.ADET, 0)) AS ADET,
                            s.ADRES,
                            {sip_expr}                          AS SIP_T,
                            {teslim_expr}                       AS TES_T,
                            {membran_expr}                      AS MEMBRAN_DT,
                            {_txt('s.MEMBRAN')}                 AS MEMBRAN_TXT,
                            s.KARGO,
                            s.PKADET,
                            ISNULL(s.SIPARISTURU,'') AS SIPARISTURU,
                            ISNULL(s.BASKI,'') AS BASKI
                        FROM SIPARISLER s WITH (NOLOCK)
                        WHERE {onay_expr} IS NOT NULL
                          AND {kesim_expr} IS NOT NULL
                          AND {etiket_expr} IS NOT NULL
                          AND {tutkal_expr} IS NOT NULL
                          AND (
                              {membran_expr} IS NOT NULL
                              OR UPPER(ISNULL(LTRIM(RTRIM(s.BASKI)),'')) = 'BASILMICAK'
                          )
                          AND {paket_expr} IS NULL
                          AND {sevk_expr} IS NULL
                          AND (s.IPTAL IS NULL OR s.IPTAL = '')
                          AND TRY_CAST(s.SIPARISNO AS INT) > {SIP_MIN}
                          {extra_filter}
                        ORDER BY
                          CASE WHEN {teslim_expr} IS NULL THEN 1 ELSE 0 END,
                          {teslim_expr} ASC,
                          s.SIPARISNO DESC
                    """)

                self.after(0, lambda r=rows: self._safe_upd(r, []))

                # PRES→PAKET FIX: İstatistik sorgusu da doğrudan SIPARISLER tablosu
                stat_rows = _run_query(f"""
                        SELECT
                            {paket_expr} AS PAKETLEME_Tarih,
                            ISNULL(s.TOPLAMM2, ISNULL(s.M2, 0)) AS M2,
                            ISNULL(s.KAPAKADET, ISNULL(s.ADET,0)) AS ADET,
                            s.MUSTERI,
                            s.KARGO,
                            ISNULL(s.PKADET, 0)              AS PKADET
                        FROM SIPARISLER s WITH (NOLOCK)
                        WHERE {paket_expr} IS NOT NULL
                          AND TRY_CAST(s.SIPARISNO AS INT) > {SIP_MIN}
                    """)

                self.after(0, lambda r=rows, sr=stat_rows:
                           self._safe_upd(r, sr, keep_loading=False))
            except Exception as e:
                logger.exception("Paketleme yükleme hatası")
                msg = str(e)
                self._loading = False
                self.after(0, lambda m=msg:
                           self.lbl_status.config(text=f"❌ {m}", fg=RED))

    def _safe_upd(self, rows, stat_rows, keep_loading=True):
        try:
            if not self.winfo_exists(): return
        except Exception: return

        if stat_rows:
            self._hesapla_istatistikler(stat_rows)

        self._rows_cache = rows
        self._doldur_tree(rows)
        if keep_loading:
            return

        self._loading = False
        try:
            self.lbl_status.config(
                text=self._status_summary_text(len(rows)),
                fg=WHITE
            )
        except Exception:
            pass
        if self._pending_refresh:
            self._pending_refresh = False
            self.after(100, self._refresh)

    def _doldur_tree(self, rows):
        self.tree.delete(*self.tree.get_children())
        self._all_rows_data = []
        acil_liste = []

        today = date.today()

        def _sort_key(r):
            tes_t = r[9]
            renk2 = r[4]
            turu_s = r[14] if len(r) > 14 else ""
            acil  = _is_acil(renk2, turu_s)
            gun_kalan = _teslim_gun_kalan(tes_t, today)
            if gun_kalan is None:
                gun_kalan = 9999
            acil_key = 0 if acil else 1
            return (acil_key, gun_kalan)

        rows_sorted = sorted(rows, key=_sort_key)

        for r in rows_sorted:
            (sipno, musteri, model, renk, renk2,
             m2, adet, adres, sip_t, tes_t,
             membran_dt, membran_txt, kargo, pkadet, turu, baski) = r

            m2_val   = float(m2 or 0)
            adet_val = int(adet or 0)

            is_kargo = _is_kargo(kargo, musteri)
            base_status = "KARGO" if is_kargo else "FAB.TESLİM"
            is_basilmicak = str(baski or "").strip().upper() == "BASILMICAK"
            gun_kalan = _teslim_gun_kalan(tes_t, today)
            teslim_gecikme = abs(gun_kalan) if gun_kalan is not None and gun_kalan <= -1 else 0

            gun = _bekleyen_gun(membran_dt or membran_txt)
            if is_basilmicak:
                durum = f"{base_status}  BASILMICAK — Membran Atlandı"
            elif gun is not None:
                durum = f"{base_status}  {gun} gündür paketlenmeyi bekliyor"
            else:
                durum = f"{base_status} — PAKET İÇİN HAZIR (TARİH BİLİNMİYOR)"

            teslim_eta = format_delivery_eta(tes_t, today=today)
            if teslim_eta != "Teslim tarihi yok" or "TARİH BİLİNMİYOR" not in durum:
                durum = f"{durum} | {teslim_eta}"
            if teslim_gecikme:
                durum = f"{durum} — teslim ettiysen OKU / TESLİM ET"

            acil = _is_acil(renk2, turu)
            if acil:
                acil_liste.append(f"DİKKAT ACİL SİPARİŞ  PAKETLEME  ÖNCELİKLİDİR : "
                                  f"{sipno} - {musteri}")
            if acil and is_kargo:   tag = "acil_k"
            elif acil:              tag = "acil"
            elif teslim_gecikme:    tag = "teslim_gecikti_k" if is_kargo else "teslim_gecikti"
            elif is_basilmicak:     tag = "basilmicak"
            elif is_kargo:          tag = "kargo"
            else:                   tag = "fab"

            values = (
                sipno,
                musteri  or "",
                model    or "",
                renk     or "",
                renk2    or "",
                format_number(m2_val),
                str(adet_val),
                adres    or "",
                _fmt_tarih(sip_t),
                _fmt_tarih(tes_t),
                durum,
                base_status,
            )
            self._all_rows_data.append((values, (tag,)))
            self.tree.insert("", "end", iid=str(sipno), tags=(tag,), values=values)

        # Ticker mesajları oluştur - görseldeki formata uygun
        ticker_mesajlari = []
        today = date.today()

        try:
            for r in rows_sorted:
                sipno = r[0]
                tes_t = r[9]
                renk2 = r[4]
                turu = r[14] if len(r) > 14 else ""

                acil = _is_acil(renk2, turu)
                gun_kalan = _teslim_gun_kalan(tes_t, today)
                if gun_kalan is None:
                    gun_kalan = 9999

                # Görseldeki gibi acil veya 14 gün veya daha az kalan
                if acil or gun_kalan <= 14:
                    if gun_kalan < 0:
                        ticker_mesajlari.append(f"#{sipno} -> {abs(gun_kalan)} gun GECIKTI")
                    elif gun_kalan == 0:
                        ticker_mesajlari.append(f"#{sipno} -> BUGUN TESLIM")
                    elif gun_kalan == 1:
                        ticker_mesajlari.append(f"#{sipno} -> 1 gun kaldi")
                    else:
                        ticker_mesajlari.append(f"#{sipno} -> {gun_kalan} gun kaldi")
        except Exception:
            pass

        # Kayan bandı güncelle - her zaman bir mesaj göster
        self._update_ticker_messages(ticker_mesajlari)

        self._guncelle_bekleyen_toplamlar(rows)

        n = len(rows)
        self.lbl_status.config(
            text=self._status_summary_text(n),
            fg=WHITE
        )
        self.lbl_sayi.config(text=self._count_summary_text(n))

    def _filtrele(self, event=None):
        if not getattr(self, "_all_rows_data", None):
            return
        column_filters = {col: var.get().strip().lower() for col, var in getattr(self, "_column_filter_vars", {}).items()}
        self.tree.delete(*self.tree.get_children())
        for values, tags in self._all_rows_data:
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

    def _hesapla_istatistikler(self, stat_rows):
        bugun     = datetime.now().date()
        ay_bas    = bugun.replace(day=1)
        if bugun.month == 12:
            ay_son = bugun.replace(year=bugun.year+1, month=1, day=1)
        else:
            ay_son = bugun.replace(month=bugun.month+1, day=1)

        gkM2 = 0.0; gkA = 0; gkP = 0
        gfM2 = 0.0; gfA = 0; gfP = 0
        akM2 = 0.0; akA = 0; akP = 0
        afM2 = 0.0; afA = 0; afP = 0

        for r in stat_rows:
            pkt_tarih, m2, adet, musteri, kargo, pkadet = r
            m2_v    = float(m2 or 0)
            adet_v  = int(adet or 0)
            pkadet_v= int(pkadet or 0)
            is_k    = _is_kargo(kargo, musteri)

            try:
                if isinstance(pkt_tarih, datetime):
                    pt = pkt_tarih.date()
                else:
                    s = str(pkt_tarih).strip()[:10]
                    for fmt in ("%d.%m.%y", "%Y-%m-%d"):
                        try: pt = datetime.strptime(s, fmt).date(); break
                        except Exception: pt = None
                    if not pt: continue
            except Exception: continue

            if pt == bugun:
                if is_k:
                    gkM2 += m2_v; gkA += adet_v; gkP += pkadet_v
                else:
                    gfM2 += m2_v; gfA += adet_v; gfP += pkadet_v
            if ay_bas <= pt < ay_son:
                if is_k:
                    akM2 += m2_v; akA += adet_v; akP += pkadet_v
                else:
                    afM2 += m2_v; afA += adet_v; afP += pkadet_v

        # Sadece admin ise günlük ve aylık istatistikleri güncelle
        if self.lbl_gunluk is not None:
            try:
                self.lbl_gunluk.config(text=(
                    f"KARGO M2: {format_number(gkM2)}\n"
                    f"KARGO Adet: {gkA}\n"
                    f"KARGO Paket: {gkP}\n\n"
                    f"FAB.TESLİM M2: {format_number(gfM2)}\n"
                    f"FAB.TESLİM Adet: {gfA}\n"
                    f"FAB.TESLİM Paket: {gfP}"
                ))
            except Exception:
                pass
        if self.lbl_aylik is not None:
            try:
                self.lbl_aylik.config(text=(
                    f"KARGO M2: {format_number(akM2)}\n"
                    f"KARGO Adet: {akA}\n"
                    f"KARGO Paket: {akP}\n\n"
                    f"FAB.TESLİM M2: {format_number(afM2)}\n"
                    f"FAB.TESLİM Adet: {afA}\n"
                    f"FAB.TESLİM Paket: {afP}"
                ))
            except Exception:
                pass

        # PAKETLENEN (BUGUN) guncelle
        try:
            if hasattr(self, 'lbl_paketlenen_kargo') and self.lbl_paketlenen_kargo.winfo_exists():
                self.lbl_paketlenen_kargo.config(text=f"KARGO: {format_number(gkM2)} m² / {gkA} adet")
        except Exception:
            pass
        try:
            if hasattr(self, 'lbl_paketlenen_fab') and self.lbl_paketlenen_fab.winfo_exists():
                self.lbl_paketlenen_fab.config(text=f"FAB.TESLIM: {format_number(gfM2)} m² / {gfA} adet")
        except Exception:
            pass

    def _guncelle_bekleyen_toplamlar(self, rows):
        kM2 = kA = fM2 = fA = 0.0
        for r in rows:
            (sipno, musteri, model, renk, renk2,
             m2, adet, adres, sip_t, tes_t,
             membran_dt, membran_txt, kargo, pkadet, turu, baski) = r
            m2_v = float(m2 or 0)
            a_v  = int(adet or 0)
            if _is_kargo(kargo, musteri):
                kM2 += m2_v; kA += a_v
            else:
                fM2 += m2_v; fA += a_v

        # PAKET BEKLEYEN güncelle - Görseldeki tasarıma uygun
        try:
            if hasattr(self, 'lbl_bekleyen_kargo') and self.lbl_bekleyen_kargo.winfo_exists():
                self.lbl_bekleyen_kargo.config(text=f"KARGO M2: {format_number(kM2)}")
        except Exception:
            pass
        try:
            if hasattr(self, 'lbl_bekleyen_fab') and self.lbl_bekleyen_fab.winfo_exists():
                self.lbl_bekleyen_fab.config(text=f"FAB.TESLİM M2: {format_number(fM2)}")
        except Exception:
            pass

        # PAKETLENECEK guncelle
        try:
            if hasattr(self, 'lbl_paketlenecek_kargo') and self.lbl_paketlenecek_kargo.winfo_exists():
                self.lbl_paketlenecek_kargo.config(text=f"KARGO: {format_number(kM2)} m² / {kA} adet")
        except Exception:
            pass
        try:
            if hasattr(self, 'lbl_paketlenecek_fab') and self.lbl_paketlenecek_fab.winfo_exists():
                self.lbl_paketlenecek_fab.config(text=f"FAB.TESLIM: {format_number(fM2)} m² / {fA} adet")
        except Exception:
            pass

    def _tarih_aralik_hesapla(self):
        bas = self._baslangic.get().strip()
        bit = self._bitis.get().strip()
        threading.Thread(
            target=self._tarih_aralik_load,
            args=(bas, bit), daemon=True
        ).start()

    def _tarih_aralik_load(self, bas_str, bit_str):
        try:
            bas = datetime.strptime(bas_str, "%d.%m.%y")
            bit = datetime.strptime(bit_str, "%d.%m.%y")
        except ValueError:
            self.after(0, lambda: self._msg("❌ Tarih formatı: GG.AA.YY", RED))
            return
        try:
            conn = self.db.get_sql_conn()
            cur  = conn.cursor()
            try:
                paket_expr = self._sql_stage_datetime_expr("s.PAKETLEME_Tarih", "s.PAKETLEME")
                cur.execute(f"""
                    SELECT
                        SUM(CASE WHEN ISNULL(KARGO,'') <> '' OR UPPER(LTRIM(RTRIM(ISNULL(MUSTERI,'')))) LIKE '%ANGEL DICHEV%' THEN
                                ISNULL(sd.TM2, ISNULL(s.M2,0)) ELSE 0 END) AS KargoM2,
                        SUM(CASE WHEN ISNULL(KARGO,'') <> '' OR UPPER(LTRIM(RTRIM(ISNULL(MUSTERI,'')))) LIKE '%ANGEL DICHEV%' THEN
                                ISNULL(sd.TA,  ISNULL(s.ADET,0)) ELSE 0 END) AS KargoAdet,
                        SUM(CASE WHEN ISNULL(KARGO,'') <> '' OR UPPER(LTRIM(RTRIM(ISNULL(MUSTERI,'')))) LIKE '%ANGEL DICHEV%' THEN ISNULL(s.PKADET,0) ELSE 0 END) AS KargoPaket,
                        SUM(CASE WHEN ISNULL(KARGO,'') =  '' AND UPPER(LTRIM(RTRIM(ISNULL(MUSTERI,'')))) NOT LIKE '%ANGEL DICHEV%' THEN
                                ISNULL(sd.TM2, ISNULL(s.M2,0)) ELSE 0 END) AS FabM2,
                        SUM(CASE WHEN ISNULL(KARGO,'') =  '' AND UPPER(LTRIM(RTRIM(ISNULL(MUSTERI,'')))) NOT LIKE '%ANGEL DICHEV%' THEN
                                ISNULL(sd.TA,  ISNULL(s.ADET,0)) ELSE 0 END) AS FabAdet,
                        SUM(CASE WHEN ISNULL(KARGO,'') =  '' AND UPPER(LTRIM(RTRIM(ISNULL(MUSTERI,'')))) NOT LIKE '%ANGEL DICHEV%' THEN ISNULL(s.PKADET,0) ELSE 0 END) AS FabPaket
                    FROM SIPARISLER s
                    LEFT JOIN (
                        SELECT SIPARISNO, SUM(M2) TM2, SUM(ADET) TA
                        FROM SIPAYRINTI GROUP BY SIPARISNO
                    ) sd ON sd.SIPARISNO = s.SIPARISNO
                    WHERE {paket_expr} IS NOT NULL
                      AND CAST({paket_expr} AS DATE) BETWEEN ? AND ?
                """, (bas.date(), bit.date()))
                row = cur.fetchone()
            finally:
                cur.close()

            kM2  = float(row[0] or 0)
            kA   = int(row[1] or 0)
            kP   = int(row[2] or 0)
            fM2  = float(row[3] or 0)
            fA   = int(row[4] or 0)
            fP   = int(row[5] or 0)
            sonuc = (
                f"KARGO M2         : {format_number(kM2)}\n"
                f"KARGO Adet       : {kA}\n"
                f"KARGO Paket      : {kP}\n\n"
                f"FAB.TESLİM M2    : {format_number(fM2)}\n"
                f"FAB.TESLİM Adet  : {fA}\n"
                f"FAB.TESLİM Paket : {fP}"
            )
            if self.lbl_tarih_sonuc is not None:
                self.after(0, lambda s=sonuc: self.lbl_tarih_sonuc.config(text=s))
        except Exception as e:
            logger.exception("Tarih aralığı hesaplama hatası")
            if self.lbl_tarih_sonuc is not None:
                msg = str(e)
                self.after(0, lambda m=msg:
                           self.lbl_tarih_sonuc.config(text=f"❌ {m}"))

    def _on_barkod_keypress(self, event=None):
        import time
        self._last_key_time = time.monotonic()

    def _on_scan(self, event=None):
        raw = self.ent_barkod.get().strip()
        self.ent_barkod.delete(0, tk.END)
        if not raw: return
        m = re.search(r"(\d{4,})", raw)
        sipno = m.group(1) if m else raw
        self._paket_isle(sipno)

    def _on_key(self, event=None):
        import time
        val = self.ent_barkod.get().strip()
        digits = re.sub(r"\D", "", val)
        if len(digits) < 6:
            return
        elapsed_ms = (time.monotonic() - self._last_key_time) * 1000
        if elapsed_ms < 60:
            # Barkod — anında tetikle
            self.ent_barkod.delete(0, tk.END)
            self._paket_isle(digits)
        else:
            # Klavye — küçük gecikmeyle tetikle (kullanıcı silip yeniden yazmasın)
            def _delayed():
                current = re.sub(r"\D", "", self.ent_barkod.get())
                if current == digits:
                    self.ent_barkod.delete(0, tk.END)
                    self._paket_isle(digits)
            self.after(50, _delayed)

    def _on_dbl(self, event=None):
        sel = self.tree.selection()
        if not sel: return
        self._show_detay(sel[0])

    def _on_enter(self, event=None):
        sel = self.tree.selection()
        if not sel: return
        self._paket_isle(sel[0])

    def _show_detay(self, sipno: str):
        from datetime import datetime as _dt
        sipno = str(sipno).strip()
        if not sipno: return

        row = None; detaylar = []; hata = None
        with self._db_lock:
            try:
                conn = self.db.get_sql_conn(); cur = conn.cursor()
                _set_cur_timeout(cur)
                # PRES→PAKET FIX: VW→SIPARISLER, X_ kolonları normalize et
                onay_expr = self._sql_effective_onay_expr("s")
                sip_t_expr = self._sql_stage_datetime_expr("s.SIPARISTARIHI_Tarih", "s.SIPARISTARIHI")
                tes_t_expr = self._sql_stage_datetime_expr("s.TESLIMTARIHI_Tarih", "s.TESLIMTARIHI")
                kesim_expr = self._sql_stage_datetime_expr("s.KESIM_Tarih", "s.KESIM")
                etiket_expr = self._sql_stage_datetime_expr("s.ETIKETTARIH_Tarih", "s.ETIKETTARIH")
                membran_expr = self._sql_stage_datetime_expr("s.MEMBRAN_Tarih", "s.MEMBRAN")
                paket_expr = self._sql_stage_datetime_expr("s.PAKETLEME_Tarih", "s.PAKETLEME")
                sevk_expr = self._sql_stage_datetime_expr("s.SEVKTARIHI_Tarih", "s.SEVKTARIHI")
                cur.execute(f"""
                    SELECT s.SIPARISNO, s.MUSTERI, s.RENK, s.RENK2, s.MODEL,
                           s.ONAY, s.PALET, s.PKADET,
                           s.ADRES, s.ACIKLAMA, s.SIPARISTURU, s.KARGO,
                           {sip_t_expr} AS SIP_T,
                           {tes_t_expr} AS TES_T,
                           {kesim_expr} AS KESIM_T,
                           {etiket_expr} AS ETIKETTARIH_Tarih,
                           {membran_expr} AS MEMBRAN_Tarih,
                           {paket_expr} AS PAKETLEME_Tarih,
                           {sevk_expr} AS SEVKTARIHI_Tarih,
                           s.MEMBRAN1RENK, s.MEMBRAN2RENK,
                           s.OZELLIK, s.BASKI,
                           {onay_expr} AS ONAY_DT
                    FROM SIPARISLER s WHERE s.SIPARISNO = ?
                """, (sipno,))
                row = cur.fetchone()
                if row:
                    cur.execute("""
                        SELECT MODEL, OZELLIK, RENK, RENK2,
                               BOY, EN, ADET,
                               ISNULL(M2, ROUND((BOY*EN*ADET)/10000.0,3)) AS M2,
                               DESEN
                        FROM SIPAYRINTI WHERE SIPARISNO = ? ORDER BY ID
                    """, (sipno,))
                    detaylar = cur.fetchall()
                cur.close()
            except Exception as e:
                hata = str(e)

        if hata:
            messagebox.showerror("Hata", hata, parent=self); return
        if not row:
            messagebox.showinfo("Bilgi", f"Sipariş bulunamadı: {sipno}", parent=self); return

        (sno, musteri, renk, renk2, model,
         onay, palet, pkadet,
         adres, aciklama, turu, kargo,
         sip_t, tes_t,
         kesim_t, etiket_t, membran_t, paket_t, sevk_t,
         membran1renk, membran2renk, ozellik, baski,
         onay_dt) = row

        if sevk_t:      asama = "🚚 SEVKEDİLDİ"
        elif paket_t:   asama = "✅ TESLİME HAZIR"
        elif membran_t: asama = "📦 Paket Bekliyor"
        elif etiket_t:  asama = "🟣 Membran Bekliyor"
        elif kesim_t:   asama = "🏷 Etiket/Palet Bekliyor"
        elif onay_dt:   asama = "⚙ CNC Bekliyor"
        else:           asama = f"🕐 {onay or 'Onay Bekleniyor'}"

        def _fd(v):
            if not v: return "—"
            if isinstance(v, _dt): return v.strftime("%d.%m.%Y %H:%M")
            return str(v)[:16]
        def _fdo(v):
            if not v: return "—"
            if isinstance(v, _dt): return v.strftime("%d.%m.%Y %H:%M")
            return str(v)[:10]

        dlg = tk.Toplevel(self)
        dlg.title(f"Sipariş #{sno}")
        dlg.geometry("820x620")
        dlg.resizable(True, True)
        dlg.grab_set()
        dlg.focus_set()

        hdr_f = tk.Frame(dlg, bg="#2c3e50", height=52)
        hdr_f.pack(fill="x"); hdr_f.pack_propagate(False)
        tk.Label(hdr_f, text=f"📋  #{sno}  —  {musteri or '—'}",
            font=("Segoe UI", 13, "bold"), fg="white", bg="#2c3e50"
        ).pack(side="left", padx=16, pady=13)
        tk.Label(hdr_f, text=asama,
            font=("Segoe UI", 11, "bold"), fg="#f1c40f", bg="#2c3e50"
        ).pack(side="right", padx=16)

        frm = tk.Frame(dlg, bg="white")
        frm.pack(fill="both", expand=True)
        canvas = tk.Canvas(frm, bg="white", highlightthickness=0)
        vsb = ttk.Scrollbar(frm, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        inner = tk.Frame(canvas, bg="white")
        cwin = canvas.create_window((0,0), window=inner, anchor="nw")
        canvas.bind("<Configure>", lambda e: canvas.itemconfig(cwin, width=e.width))
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        dlg.bind("<MouseWheel>", lambda e: canvas.yview_scroll(-1*(e.delta//120), "units"))

        def sec(txt, bg="#34495e"):
            f2 = tk.Frame(inner, bg=bg, height=26)
            f2.pack(fill="x", pady=(0,2))
            tk.Label(f2, text=f"  {txt}",
                font=("Segoe UI", 9, "bold"), fg="white", bg=bg, anchor="w"
            ).pack(fill="x", ipady=4)

        def fld(lbl, val, bold=False):
            f = tk.Frame(inner, bg="white"); f.pack(fill="x", padx=20, pady=1)
            tk.Label(f, text=lbl+":", width=22, anchor="w",
                font=("Segoe UI", 9), fg="#95a5a6", bg="white"
            ).pack(side="left")
            tk.Label(f, text=str(val) if val else "—", anchor="w",
                font=("Segoe UI", 9, "bold" if bold else "normal"),
                fg="#2c3e50", bg="white", wraplength=520, justify="left"
            ).pack(side="left")

        f_sip = tk.Frame(inner, bg="#34495e", height=26)
        f_sip.pack(fill="x", pady=(10,0))
        tk.Label(f_sip, text="  SİPARİŞ BİLGİLERİ",
            font=("Segoe UI", 9, "bold"), fg="white", bg="#34495e", anchor="w"
        ).pack(fill="x", ipady=4)

        fld("Sipariş No",     sno,       bold=True)
        fld("Müşteri",        musteri,   bold=True)
        fld("Model",          model)
        fld("Renk",           renk,      bold=True)
        if renk2:    fld("Renk 2",      renk2)
        if ozellik:  fld("Özellik",     ozellik)
        if baski:    fld("Baskı",       baski)
        fld("Sipariş Türü",  turu)
        fld("Sipariş Tarihi",_fdo(sip_t))
        fld("Teslim Tarihi", _fdo(tes_t), bold=True)
        if adres:    fld("Adres",       adres)
        if aciklama: fld("Açıklama",   aciklama)
        if kargo:    fld("Kargo",       kargo)
        if palet:    fld("Palet No",    palet,    bold=True)
        if pkadet:   fld("Paket Adedi", pkadet)

        if membran1renk or membran2renk:
            f_mb = tk.Frame(inner, bg="#8e44ad", height=26)
            f_mb.pack(fill="x", pady=(10,0))
            tk.Label(f_mb, text="  MEMBRAN BİLGİLERİ",
                font=("Segoe UI", 9, "bold"), fg="white", bg="#8e44ad", anchor="w"
            ).pack(fill="x", ipady=4)
            if membran1renk: fld("Membran 1 Renk", membran1renk)
            if membran2renk: fld("Membran 2 Renk", membran2renk)

        f_as = tk.Frame(inner, bg="#16a085", height=26)
        f_as.pack(fill="x", pady=(10,0))
        tk.Label(f_as, text="  AŞAMA TAKİP",
            font=("Segoe UI", 9, "bold"), fg="white", bg="#16a085", anchor="w"
        ).pack(fill="x", ipady=4)

        fld("✔  Onay",    _fd(onay_dt))
        fld("⚙  Kesim",   _fd(kesim_t))
        fld("🏷  Etiket",  _fd(etiket_t))
        fld("🟣 Membran", _fd(membran_t))
        pk_str = _fd(paket_t)
        if pkadet and paket_t: pk_str += f"  ({pkadet} paket)"
        fld("📦 Paket",   pk_str)
        fld("🚚 Sevk",    _fd(sevk_t))

        if detaylar:
            f_ic = tk.Frame(inner, bg="#e67e22", height=26)
            f_ic.pack(fill="x", pady=(10,0))
            tk.Label(f_ic, text="  SİPARİŞ İÇERİĞİ — KAPAKLAR",
                font=("Segoe UI", 9, "bold"), fg="white", bg="#e67e22", anchor="w"
            ).pack(fill="x", ipady=4)

            COLS = [("Model",110),("Özellik",80),("Renk",110),("Renk2",80),
                    ("Boy(cm)",65),("En(cm)",65),("Adet",50),("m²",70),("Desen",80)]
            hrow = tk.Frame(inner, bg="#fef9e7"); hrow.pack(fill="x", padx=16, pady=(4,0))
            for ctxt, cw in COLS:
                tk.Label(hrow, text=ctxt, font=("Segoe UI", 8, "bold"),
                    width=cw//7, anchor="center", bg="#fef9e7", fg="#784212"
                ).pack(side="left", padx=1)

            tm2 = 0.0; tadet = 0
            for i, (dm, doz, dr, dr2, dboy, den, dadet, dm2, ddes) in enumerate(detaylar):
                bg2 = "#ffffff" if i%2==0 else "#f9f9f9"
                rrow = tk.Frame(inner, bg=bg2); rrow.pack(fill="x", padx=16, pady=1)
                vals = [dm or "", doz or "", dr or "", dr2 or "",
                        f"{float(dboy or 0):.0f}", f"{float(den or 0):.0f}",
                        str(int(dadet or 0)), f"{float(dm2 or 0):.3f}", ddes or ""]
                for v, (_, cw) in zip(vals, COLS):
                    tk.Label(rrow, text=v, font=("Segoe UI", 8),
                        width=cw//7, anchor="center", bg=bg2, fg="#2c3e50"
                    ).pack(side="left", padx=1)
                tm2   += float(dm2   or 0)
                tadet += int(dadet or 0)

            trow = tk.Frame(inner, bg="#ecf0f1"); trow.pack(fill="x", padx=16, pady=(2,10))
            tk.Label(trow,
                text=f"  TOPLAM:  {tadet} kapak  |  {tm2:.3f} m²",
                font=("Segoe UI", 10, "bold"), fg="#2c3e50", bg="#ecf0f1"
            ).pack(side="left", ipady=5)

        tk.Button(dlg, text="✖  Kapat",
            font=("Segoe UI", 10, "bold"), bg="#e74c3c", fg="white",
            relief="flat", padx=24, pady=7, cursor="hand2",
            command=dlg.destroy
        ).pack(pady=10)

    def _paket_isle(self, sipno: str):
        sipno = str(sipno).strip()
        if not sipno:
            return
        op_key = f"paket:{sipno}"
        if op_key in self._active_ops:
            self._msg(f"⏳ {sipno} zaten işleniyor...", ORANGE)
            return
        self._active_ops.add(op_key)
        try:
            self._paket_isle_impl(sipno)
        finally:
            self._active_ops.discard(op_key)

    def _paket_isle_impl(self, sipno: str):
        # DUS-01 FIX: Çift kontrol bloğu kaldırıldı. Tüm ön koşul kontrolleri
        # (ONAY, KESİM, ETİKET, TUTKAL, MEMBRAN, BASILMICAK bypass) tek blokta
        # aşağıda yapılıyor — BUG-01 fix ile BASKI da okunuyor.
        sipno = str(sipno).strip()
        if not sipno: return

        with self._db_lock:
            try:
                conn = self.db.get_sql_conn()
                cur  = conn.cursor()
                onay_expr = self._sql_effective_onay_expr()
                kesim_expr = self._sql_stage_datetime_expr("KESIM_Tarih", "KESIM")
                etiket_expr = self._sql_stage_datetime_expr("ETIKETTARIH_Tarih", "ETIKETTARIH")
                tutkal_expr = self._sql_stage_datetime_expr("TUTKAL_Tarih", "TUTKAL")
                membran_expr = self._sql_stage_datetime_expr("MEMBRAN_Tarih", "MEMBRAN")
                paket_expr = self._sql_stage_datetime_expr("PAKETLEME_Tarih", "PAKETLEME")
                sip_expr = self._sql_stage_datetime_expr("SIPARISTARIHI_Tarih", "SIPARISTARIHI")
                teslim_expr = self._sql_stage_datetime_expr("TESLIMTARIHI_Tarih", "TESLIMTARIHI")

                cur.execute(f"""
                    SELECT {membran_expr} AS MEMBRAN_Tarih,
                           {paket_expr} AS PAKETLEME_Tarih,
                           MUSTERI, RENK, RENK2, MODEL, ADRES,
                           PKADET, KARGO,
                           {sip_expr} AS SIPARISTARIHI_Tarih,
                           {teslim_expr} AS TESLIMTARIHI_Tarih,
                           ACIKLAMA,
                           ONAY,
                           {onay_expr} AS ONAY_Tarih,
                           {kesim_expr} AS KESIM_Tarih,
                           {etiket_expr} AS ETIKETTARIH_Tarih,
                           {tutkal_expr} AS TUTKAL_Tarih,
                           ISNULL(BASKI, '') AS BASKI
                    FROM SIPARISLER WHERE SIPARISNO = ?
                """, (sipno,))
                row = cur.fetchone()

                if not row:
                    self._msg(f"❌ Sipariş bulunamadı: {sipno}", RED)
                    cur.close(); return

                (membran_t, paket_t, musteri, renk, renk2, model,
                 adres, pkadet_eski, kargo,
                 sip_tarih, tes_tarih, aciklama,
                 onay, onay_tarih, kesim_t, etiket_t, tutkal_t,
                 baski_2) = row

                # BUG-01 FIX: BASILMICAK kontrolü 2. blokta da yapılıyor
                basilmicak_2 = str(baski_2 or "").strip().upper() == "BASILMICAK"

                onay_str = str(onay or "").strip()
                onaylandi = bool(onay_tarih) or bool(onay_str)
                if not onaylandi:
                    self._msg(f"🚫 {sipno} — Sipariş onaylanmamış! Paketlenemez.", RED)
                    cur.close(); return
                if not kesim_t:
                    self._msg(f"🚫 {sipno} — CNC kesimi yapılmamış! Önce kesilmesi gerekir.", RED)
                    cur.close(); return
                if not etiket_t:
                    self._msg(f"🚫 {sipno} — Etiket/Palet tamamlanmamış! Paketlenemez.", RED)
                    cur.close(); return
                if not tutkal_t:
                    self._msg(f"🚫 {sipno} — Tutkal aşaması eksik! Paketlenemez.", ORANGE)
                    cur.close(); return
                # BUG-01 FIX: BASILMICAK siparişlerde membran aşaması atlanır
                if not basilmicak_2 and not membran_t:
                    self._msg(f"🚫 {sipno} — Membran baskısı tamamlanmamış! Paketlenemez.", ORANGE)
                    cur.close(); return

                if paket_t:
                    self._msg(
                        f"ℹ {sipno} zaten paketlenmiş ({_fmt(paket_t)})",
                        BLUE
                    )
                    cur.close(); return

                cur.close()

            except Exception as e:
                logger.exception("Paket kontrol hatası")
                self._msg(f"❌ {e}", RED)
                return

        yeni_pk = self._paket_adet_dialog(
            sipno, musteri, model, renk, adres,
            sip_tarih, tes_tarih, pkadet_eski
        )
        if yeni_pk is None:
            self._msg("İptal edildi.", TEXT_DIM)
            return
        if yeni_pk <= 0:
            self._msg("❌ Paket adedi sıfır veya negatif olamaz!", RED)
            return

        # BUG-05 FIX: Service varsa log kaydı düşsün; yoksa direkt SQL
        with self._db_lock:
            try:
                if _WORKFLOW_AVAILABLE:
                    svc = OrderWorkflowService(self.db)
                    actor = getattr(self, "kullanici", "") or ""
                    result = svc.mark_packaged(sipno, yeni_pk, actor=actor)
                    now = result["when"]
                else:
                    # Fallback: doğrudan SQL
                    conn = self.db.get_sql_conn()
                    cur  = conn.cursor()
                    now  = datetime.now()
                    dt_text = now.strftime("%d.%m.%Y %H:%M")
                    cur.execute("""
                        UPDATE SIPARISLER
                        SET PAKETLEME       = ?,
                            PAKETLEME_Tarih = ?,
                            PKADET          = ?
                        WHERE SIPARISNO = ?
                    """, (dt_text, now, yeni_pk, sipno))
                    conn.commit()
                    cur.close()

                is_k = _is_kargo(kargo, musteri)
                tip  = "KARGO" if is_k else "FAB.TESLİM"
                self._msg(
                    f"✅ {sipno} paketlendi → TESLİME HAZIR | {musteri} | "
                    f"{yeni_pk} paket | {tip}  {fmt_date(now)}",
                    GREEN
                )
                logger.info("Paket: sipariş=%s paket=%d tip=%s", sipno, yeni_pk, tip)

                # SON OKUTULAN guncelle
                try:
                    if hasattr(self, 'lbl_son_okutulan') and self.lbl_son_okutulan.winfo_exists():
                        tarih_str = fmt_date(now)
                        self.lbl_son_okutulan.config(
                            text=f"#{sipno} | {tarih_str} | {yeni_pk} paket | {tip}"
                        )
                except Exception:
                    pass

                try: self.tree.delete(sipno)
                except Exception: pass

                self._rows_cache = [r for r in self._rows_cache
                                    if str(r[0]) != sipno]

            except OrderWorkflowError as e:
                self._msg(f"🚫 {sipno} — {e}", RED)
                return
            except Exception as e:
                logger.exception("Paket güncelleme hatası")
                self._msg(f"❌ Güncelleme hatası: {e}", RED)
                return

        logolu = self._paket_logo_mode.get() != "logosuz"
        threading.Thread(
            target=self._etiket_yazdir,
            args=(sipno, yeni_pk, musteri, renk, model,
                  adres, aciklama, sip_tarih, tes_tarih, logolu),
            daemon=True
        ).start()

        self._refresh()

    def _paket_adet_dialog(self, sipno, musteri, model, renk, adres,
                           sip_tarih, tes_tarih, pkadet_eski):
        from datetime import datetime as _dt, date as _d
        result = [None]

        dlg = tk.Toplevel(self)
        dlg.title(f"📦  Etiket Yazdırma — Sipariş #{sipno}")
        dlg.configure(bg=BG_DARK)
        dlg.resizable(False, False)
        dlg.grab_set()

        dlg_w, dlg_h = 1020, 640
        dlg.update_idletasks()
        x = max(0, (dlg.winfo_screenwidth()  - dlg_w) // 2)
        y = max(0, (dlg.winfo_screenheight() - dlg_h) // 2)
        dlg.geometry(f"{dlg_w}x{dlg_h}+{x}+{y}")

        hdr = tk.Frame(dlg, bg=BG_HDR, height=58)
        hdr.pack(fill="x"); hdr.pack_propagate(False)
        tk.Label(hdr,
                 text=f"📦   SİPARİŞ #{sipno}   —   {musteri or '—'}",
                 font=("Segoe UI", 14, "bold"),
                 fg=CYAN, bg=BG_HDR).pack(side="left", padx=20, pady=14)
        tk.Frame(dlg, bg=CYAN, height=2).pack(fill="x")

        body = tk.Frame(dlg, bg=BG_DARK)
        body.pack(fill="both", expand=True, padx=18, pady=14)

        left = tk.Frame(body, bg=BG_DARK)
        left.pack(side="left", fill="y", padx=(0, 18))

        card = tk.Frame(left, bg=BG_MID, padx=14, pady=10)
        card.pack(fill="x")
        for _lbl, _val in [
            ("Sipariş", sipno),
            ("Müşteri", musteri),
            ("Model",   model),
            ("Renk",    renk),
            ("Adres",   (str(adres)[:40] + "…") if adres and len(str(adres)) > 40 else adres),
        ]:
            _row = tk.Frame(card, bg=BG_MID); _row.pack(fill="x", pady=1)
            tk.Label(_row, text=f"{_lbl}:", width=9, anchor="w",
                     font=("Segoe UI", 10), fg=TEXT_DIM, bg=BG_MID).pack(side="left")
            tk.Label(_row, text=str(_val or "—"), anchor="w",
                     font=("Segoe UI", 10, "bold"), fg=WHITE, bg=BG_MID).pack(side="left")

        tk.Label(left,
                 text="Kaç adet etiket\nçıkarmak istersiniz?",
                 font=("Segoe UI", 50, "bold"),
                 fg=YELLOW, bg=BG_DARK,
                 justify="center").pack(pady=(18, 10))

        ent_adet = tk.Entry(left,
                            font=("Segoe UI", 44, "bold"),
                            width=5, justify="center",
                            bg=BG_CARD, fg=WHITE,
                            insertbackground=WHITE,
                            relief="flat",
                            highlightthickness=3,
                            highlightcolor=CYAN,
                            highlightbackground="#34495e")
        ent_adet.pack(ipady=8, pady=(0, 10))
        if pkadet_eski:
            ent_adet.insert(0, str(pkadet_eski))
            ent_adet.select_range(0, tk.END)
        ent_adet.focus_set()

        # Geri sayım etiketi — "3… 2… 1… Gönderiliyor"
        lbl_sayac = tk.Label(left,
                             text="",
                             font=("Segoe UI", 12),
                             fg=CYAN, bg=BG_DARK)
        lbl_sayac.pack(pady=(0, 6))

        btn_fr = tk.Frame(left, bg=BG_DARK)
        btn_fr.pack()

        _auto_job = [None]   # after() job id

        def _cancel_auto():
            if _auto_job[0]:
                try: dlg.after_cancel(_auto_job[0])
                except Exception: pass
            _auto_job[0] = None
            lbl_sayac.config(text="")

        def _tamam(event=None):
            _cancel_auto()
            txt = ent_adet.get().strip()
            try:
                val = int(txt) if txt else 0
            except ValueError:
                val = -1
            result[0] = val
            dlg.destroy()

        def _iptal(event=None):
            _cancel_auto()
            dlg.destroy()

        def _otomatik_gonder(kalan):
            """Geri sayım: 0'a ulaşınca _tamam() çağır."""
            txt = ent_adet.get().strip()
            if not txt or not txt.isdigit():
                lbl_sayac.config(text="")
                _auto_job[0] = None
                return
            if kalan <= 0:
                lbl_sayac.config(text="✅ Gönderiliyor…", fg=GREEN)
                dlg.after(120, _tamam)
                return
            lbl_sayac.config(text=f"⏱  {kalan} saniye içinde otomatik gönderilecek…", fg=CYAN)
            _auto_job[0] = dlg.after(1000, lambda: _otomatik_gonder(kalan - 1))

        def _on_key_adet(event=None):
            """Her tuş basışında geri sayımı sıfırla."""
            _cancel_auto()
            txt = ent_adet.get().strip()
            if txt and txt.isdigit() and int(txt) > 0:
                _otomatik_gonder(2)   # 2 saniyelik geri sayım başlat

        tk.Button(btn_fr, text="✅  YAZDIR",
                  font=("Segoe UI", 14, "bold"),
                  bg=GREEN, fg=BG_DARK, relief="flat",
                  padx=22, pady=9, cursor="hand2",
                  activebackground="#27ae60",
                  command=_tamam).pack(side="left", padx=(0, 12))
        tk.Button(btn_fr, text="✖  İPTAL",
                  font=("Segoe UI", 14, "bold"),
                  bg=RED, fg=WHITE, relief="flat",
                  padx=22, pady=9, cursor="hand2",
                  activebackground="#c0392b",
                  command=_iptal).pack(side="left")

        ent_adet.bind("<Return>",    _tamam)
        ent_adet.bind("<KP_Enter>",  _tamam)
        ent_adet.bind("<KeyRelease>", _on_key_adet)
        dlg.bind("<Escape>", _iptal)

        # Dialog açılır açılmaz eski adet dolu geliyorsa geri sayımı başlat
        if pkadet_eski and str(pkadet_eski).isdigit() and int(pkadet_eski) > 0:
            dlg.after(400, lambda: _otomatik_gonder(2))

        right = tk.Frame(body, bg=BG_DARK)
        right.pack(side="left", fill="both", expand=True)

        toplam_kapak = 0
        try:
            conn = self.db.get_sql_conn()
            cur = conn.cursor()
            _set_cur_timeout(cur)
            cur.execute("SELECT ISNULL(SUM(ADET), 0) FROM SIPAYRINTI WHERE SIPARISNO = ?", (sipno,))
            row = cur.fetchone()
            toplam_kapak = int(row[0] or 0) if row else 0
            cur.close()
        except Exception as e:
            logger.debug("Liste kapak sayısı alınamadı: %s", e)

        mode_row = tk.Frame(right, bg=BG_DARK)
        mode_row.pack(fill="x", pady=(0, 6))
        tk.Label(mode_row, text="Tasarım:",
                 font=("Segoe UI", 10, "bold"),
                 fg=WHITE, bg=BG_DARK).pack(side="left", padx=(0, 8))
        tk.Radiobutton(mode_row, text="Logolu",
                       variable=self._paket_logo_mode, value="logolu",
                       command=lambda: _render_preview(),
                       font=("Segoe UI", 10, "bold"),
                       fg=WHITE, bg=BG_DARK,
                       selectcolor=BG_MID,
                       activebackground=BG_DARK,
                       activeforeground=WHITE).pack(side="left", padx=(0, 8))
        tk.Radiobutton(mode_row, text="Logosuz",
                       variable=self._paket_logo_mode, value="logosuz",
                       command=lambda: _render_preview(),
                       font=("Segoe UI", 10, "bold"),
                       fg=WHITE, bg=BG_DARK,
                       selectcolor=BG_MID,
                       activebackground=BG_DARK,
                       activeforeground=WHITE).pack(side="left")

        tk.Label(right,
                 text="ETİKET ÖNİZLEME",
                 font=("Segoe UI", 11, "bold"),
                 fg=TEXT_DIM, bg=BG_DARK).pack(pady=(0, 8))

        CM       = 36
        CW       = 10 * CM
        CH       = 10 * CM
        MARG     = 6
        HEADER_H = int(CH * 0.24)
        SEP1_Y   = MARG + HEADER_H + 6
        SEP2_Y   = int(CH * 0.65)
        TX       = MARG + 8

        cv = tk.Canvas(right, width=CW, height=CH,
                       bg="white",
                       highlightthickness=3,
                       highlightbackground=CYAN)
        cv.pack()
        logo_path = self._resolve_label_logo_path()
        preview_refs = {"logo": None, "fragile": None}

        def _fmt_d(val):
            if not val: return ""
            if isinstance(val, (_dt, _d)):
                return val.strftime("%d.%m.%Y %H:%M")
            return str(val).strip()[:10]

        def _render_preview(*_):
            cv.delete("all")
            cv.create_rectangle(MARG - 2, MARG - 2, CW - MARG + 2, CH - MARG + 2,
                                outline="#1a2a3a", width=2)

            if self._paket_logo_mode.get() == "logolu":
                if logo_path and PIL_AVAILABLE:
                    try:
                        img = Image.open(logo_path).convert("RGBA")
                        img = ImageOps.fit(img, (CW - 2 * MARG, HEADER_H), method=Image.LANCZOS)
                        preview_refs["logo"] = ImageTk.PhotoImage(img)
                        cv.create_image(MARG, MARG, image=preview_refs["logo"], anchor="nw")
                    except Exception:
                        preview_refs["logo"] = None
                if preview_refs["logo"] is None:
                    cv.create_rectangle(MARG, MARG, CW - MARG, MARG + HEADER_H,
                                        outline="#c0392b", width=1, fill="#d90416")
                    cv.create_text(CW // 2, MARG + HEADER_H // 2,
                                   text="MODEKS", font=("Helvetica", 24, "bold"),
                                   fill="#ffffff", anchor="center")
            else:
                preview_refs["logo"] = None
                cv.create_rectangle(MARG, MARG, CW - MARG, MARG + HEADER_H,
                                    outline="#d5d8dc", width=1, fill="#fbfbfb")

            cv.create_line(MARG, SEP1_Y, CW - MARG, SEP1_Y, fill="#555555", width=1)

            ty = SEP1_Y + 18
            cv.create_text(TX, ty, text=str(musteri or ""),
                           font=("Helvetica", 12, "bold"),
                           fill="#111111", anchor="w")
            ty += 18
            if adres:
                cv.create_text(TX, ty, text=str(adres)[:30],
                           font=("Helvetica", 9),
                           fill="#444444", anchor="w")

            info_y = SEP1_Y + 58
            cv.create_text(MARG + 6, info_y, text=str(model or ""),
                           font=("Helvetica", 10, "bold"),
                           fill="#111111", anchor="w")
            cv.create_text(CW - MARG - 8, info_y, text=f"Liste Kapak: {toplam_kapak}",
                           font=("Helvetica", 9, "bold"),
                           fill="#1a5276", anchor="e")
            info_y += 18
            cv.create_text(MARG + 6, info_y, text=str(renk or ""),
                           font=("Helvetica", 9),
                           fill="#333333", anchor="w")
            info_y += 18
            cv.create_text(MARG + 6, info_y, text=f"Sip: {_fmt_d(sip_tarih)}",
                           font=("Helvetica", 8), fill="#555555", anchor="w")
            cv.create_text(CW // 2 + 22, info_y, text=f"Tes: {_fmt_d(tes_tarih)}",
                           font=("Helvetica", 8), fill="#555555", anchor="w")

            cv.create_line(MARG, SEP2_Y, CW - MARG, SEP2_Y, fill="#aaaaaa", width=1)

            txt = ent_adet.get().strip()
            try:
                n = int(txt) if txt else 0
            except Exception:
                n = 0

            band_x = MARG + 6
            band_y = SEP2_Y + 8
            band_w = int((CW - 2 * MARG) * 0.58)
            band_h = CH - band_y - MARG - 8
            self._draw_fragile_banner_preview(cv, band_x, band_y, band_w, band_h, preview_refs)

            paket_x = band_x + band_w + 12
            cv.create_text(paket_x, band_y + band_h * 0.56,
                           text="PAKET",
                           font=("Helvetica", 13, "bold"),
                           fill="#111111", anchor="w")

            cv.create_text(CW - MARG - 4, band_y + 18,
                           text=f"1 / {n if n > 0 else '?'}",
                           font=("Helvetica", 20, "bold"),
                           fill="#7a0c02", anchor="e")

        ent_adet.bind("<KeyRelease>", _render_preview)
        _render_preview()

        dlg.wait_window()
        return result[0]

    def _etiket_yazdir(self, sipno, adet, musteri, renk, model,
                       adres, aciklama, sip_tarih, tes_tarih, logolu=True):
        with self._db_lock:
            try:
                conn = self.db.get_sql_conn()
                cur  = conn.cursor()
                try:
                    cur.execute("""
                        SELECT MODEL, RENK, ADET
                        FROM SIPAYRINTI
                        WHERE SIPARISNO = ?
                        ORDER BY ID
                    """, (sipno,))
                    detaylar    = cur.fetchall()
                    toplam_adet = sum(int(d[2] or 0) for d in detaylar)
                finally:
                    cur.close()
            except Exception as e:
                logger.warning("Etiket detay çekme hatası: %s", e)
                detaylar = []; toplam_adet = int(0)

        try:
            self._etiket_pdf(
                sipno, adet, musteri, renk, model,
                adres, aciklama, sip_tarih, tes_tarih,
                detaylar, toplam_adet, logolu=logolu
            )
        except Exception as e:
            logger.warning("Etiket PDF oluşturma hatası: %s", e)
            self.after(0, lambda m=str(e):
                       self._msg(f"⚠ Etiket yazılamadı: {m}", ORANGE))

    def _etiket_pdf(self, sipno, adet, musteri, renk, model,
                    adres, aciklama, sip_tarih, tes_tarih,
                    detaylar, toplam_adet, logolu=True):
        try:
            from reportlab.lib.units import mm
            from reportlab.lib.colors import HexColor, black, white
            from reportlab.lib.utils import ImageReader
            from reportlab.pdfgen import canvas as rl_canvas
            import os
            import tempfile

            tmp_pdf = os.path.join(tempfile.gettempdir(),
                                   f"kargo_etiket_{sipno}.pdf")

            W = H = 100 * mm
            c = rl_canvas.Canvas(tmp_pdf, pagesize=(W, H))

            def fmt_d(val):
                if not val: return ""
                if isinstance(val, (datetime, date)):
                    return val.strftime("%d.%m.%Y %H:%M")
                return str(val)[:10]

            det_model = detaylar[0][0] if detaylar else (model or "")
            det_renk  = detaylar[0][1] if detaylar else (renk or "")

            MARG     = 4 * mm
            HEADER_H = 22 * mm
            SEP1_Y   = H - MARG - HEADER_H - 2 * mm
            SEP2_Y   = H * 0.32

            _dark = HexColor("#2c3e50")
            _red  = HexColor("#c0392b")
            _gray = HexColor("#aaaaaa")
            logo_img = None
            if logolu:
                logo_path = self._resolve_label_logo_path()
                if logo_path:
                    try:
                        if PIL_AVAILABLE:
                            fitted_logo = ImageOps.fit(
                                Image.open(logo_path).convert("RGBA"),
                                (
                                    max(1, int(W - 2 * MARG)),
                                    max(1, int(HEADER_H)),
                                ),
                                method=Image.LANCZOS,
                            )
                            logo_img = ImageReader(fitted_logo)
                        else:
                            logo_img = ImageReader(logo_path)
                    except Exception:
                        logo_img = None

            for i in range(1, adet + 1):
                c.setStrokeColor(_dark)
                c.setLineWidth(1.5)
                c.rect(2*mm, 2*mm, W - 4*mm, H - 4*mm, stroke=1, fill=0)
                c.setLineWidth(1)
                c.setStrokeColor(black)

                if logolu and logo_img:
                    c.drawImage(
                        logo_img,
                        MARG,
                        H - MARG - HEADER_H,
                        width=W - 2 * MARG,
                        height=HEADER_H,
                        preserveAspectRatio=False,
                        mask="auto"
                    )
                elif logolu:
                    c.setStrokeColor(_red)
                    c.setFillColor(HexColor("#d90416"))
                    c.rect(MARG, H - MARG - HEADER_H,
                           W - 2 * MARG, HEADER_H, stroke=1, fill=1)
                    c.setFillColor(white)
                    c.setFont("Helvetica-Bold", 24)
                    c.drawCentredString(W / 2, H - MARG - HEADER_H / 2 - 7, "MODEKS")
                else:
                    c.setStrokeColor(_gray)
                    c.setFillColor(HexColor("#fbfbfb"))
                    c.rect(MARG, H - MARG - HEADER_H,
                           W - 2 * MARG, HEADER_H, stroke=1, fill=1)

                c.setStrokeColor(black)
                c.setFillColor(black)

                c.setStrokeColor(HexColor("#555555"))
                c.line(MARG, SEP1_Y, W - MARG, SEP1_Y)
                c.setStrokeColor(black)

                tx = MARG + 1.5 * mm
                ty = SEP1_Y - 7 * mm
                c.setFont("Helvetica-Bold", 11)
                c.setFillColor(black)
                c.drawString(tx, ty, str(musteri or "")[:34])

                if adres:
                    ty -= 6 * mm
                    c.setFont("Helvetica", 8)
                    c.setFillColor(HexColor("#444444"))
                    c.drawString(tx, ty, str(adres or "")[:34])
                    c.setFillColor(black)

                my = SEP1_Y - 21 * mm
                c.setFont("Helvetica-Bold", 10)
                c.drawString(MARG + 1.5 * mm, my, str(det_model or "")[:22])
                c.setFillColor(HexColor("#1a5276"))
                c.setFont("Helvetica-Bold", 9)
                c.drawRightString(W - MARG - 1.5 * mm, my, f"Liste Kapak: {toplam_adet}")
                c.setFillColor(black)

                my -= 6.5 * mm
                c.setFont("Helvetica", 9)
                c.drawString(MARG + 1.5 * mm, my, str(det_renk or "")[:34])

                my -= 5.5 * mm
                c.setFont("Helvetica", 8)
                c.drawString(MARG + 1.5 * mm, my, f"Sip: {fmt_d(sip_tarih)}")
                c.drawString(W / 2 + 6 * mm, my, f"Tes: {fmt_d(tes_tarih)}")

                c.setStrokeColor(_gray)
                c.line(MARG, SEP2_Y, W - MARG, SEP2_Y)
                c.setStrokeColor(black)

                band_x = MARG + 1 * mm
                band_y = MARG + 1.5 * mm
                band_w = min(52 * mm, (W - 2 * MARG) * 0.60)
                band_h = max(20 * mm, SEP2_Y - band_y - 2.5 * mm)
                self._draw_fragile_banner_pdf(c, band_x, band_y, band_w, band_h)

                c.setFont("Helvetica-Bold", 12)
                c.setFillColor(black)
                c.drawString(band_x + band_w + 4 * mm, band_y + band_h * 0.48, "PAKET")
                c.setFillColor(HexColor("#7a0c02"))
                c.setFont("Helvetica-Bold", 18)
                c.drawRightString(W - MARG, band_y + band_h - 3 * mm, f"{i} / {adet}")
                c.setFillColor(black)

                if i < adet:
                    c.showPage()

            c.save()

            try:
                os.startfile(tmp_pdf, "print")
                self.after(0, lambda:
                           self._msg(f"🖨 {adet} etiket yazdırıldı: {sipno}", CYAN))
            except Exception:
                self.after(0, lambda p=tmp_pdf:
                           self._msg(f"📄 Etiket hazır: {p}", CYAN))

        except ImportError:
            self.after(0, lambda:
                       self._msg("⚠ reportlab yüklü değil: pip install reportlab", ORANGE))

    def _on_search_debounced(self, event=None):
        """Arama kutusunda 300ms debounce"""
        if self._search_job is not None:
            self.after_cancel(self._search_job)
        self._search_job = self.after(300, self._on_search)

    def _on_search(self, event=None):
        q = self.ent_ara.get().strip().lower()
        if not q:
            self._doldur_tree(self._rows_cache)
            return
        filtre = []
        for r in self._rows_cache:
            satir = " ".join(str(x).lower() for x in r if x)
            if q in satir:
                filtre.append(r)
        self._doldur_tree(filtre)

    def _sort(self, col):
        items = [(self.tree.set(iid, col), iid)
                 for iid in self.tree.get_children()]
        try:   items.sort(key=lambda x: float(x[0].replace(",", ".")))
        except Exception: items.sort()
        for idx, (_, iid) in enumerate(items):
            self.tree.move(iid, "", idx)

    def _list_heading_text(self):
        if self._show_teslim_geciken:
            return (
                "TESLİM TARİHİ 1+ GÜN GEÇENLER — teslim ettiysen okut / teslim et "
                "kontrolünü yap"
            )
        return "MEMBRAN TAMAM — PAKETLEME BEKLİYOR  →  Barkod okutunca Teslime Hazır'a düşer"

    def _status_summary_text(self, count):
        if self._show_teslim_geciken:
            return f"✓ {count} siparişin teslim tarihi 1+ gün geçmiş  |  {fmt_date(datetime.now())}"
        return f"✓ {count} sipariş paket bekliyor  |  {fmt_date(datetime.now())}"

    def _count_summary_text(self, count):
        if self._show_teslim_geciken:
            return f"Teslimi geçen: {count} Sipariş"
        return f"Toplam: {count} Sipariş"

    def _update_teslim_geciken_button(self):
        try:
            if hasattr(self, "btn_teslim_geciken") and self.btn_teslim_geciken.winfo_exists():
                if self._show_teslim_geciken:
                    self.btn_teslim_geciken.config(
                        text="TÜM LİSTEYE DÖN",
                        bg=RED,
                        fg=WHITE,
                        activebackground=RED,
                        activeforeground=WHITE,
                    )
                else:
                    self.btn_teslim_geciken.config(
                        text="TESLİMİ 1+ GÜN GEÇENLER",
                        bg=YELLOW,
                        fg=BG_DARK,
                        activebackground=YELLOW,
                        activeforeground=BG_DARK,
                    )
        except Exception:
            pass

        try:
            if hasattr(self, "lbl_list_hint") and self.lbl_list_hint.winfo_exists():
                self.lbl_list_hint.config(text=self._list_heading_text())
        except Exception:
            pass

    def _toggle_teslim_geciken(self):
        self._show_teslim_geciken = not self._show_teslim_geciken
        self._update_teslim_geciken_button()
        try:
            self.ent_ara.delete(0, tk.END)
        except Exception:
            pass
        if self._show_teslim_geciken:
            self._msg(
                "Teslim tarihi 1+ gün geçen siparişler listeleniyor. "
                "Teslim ettiysen OKU / TESLİM ET kontrolü yap.",
                YELLOW,
            )
        else:
            self._msg("Tüm paket bekleyen sipariş listesine dönüldü.", CYAN)
        self._refresh()

    def _start_blink(self):
        if self._blink_job: return
        self._blink()

    def _stop_blink(self):
        if self._blink_job:
            try: self.after_cancel(self._blink_job)
            except Exception: pass
            self._blink_job = None

    def _blink(self):
        try:
            if not self.winfo_exists(): return
            self._blink_on = not self._blink_on
            self.lbl_acil.config(fg=RED if self._blink_on else YELLOW)
            self._blink_job = self.after(600, self._blink)
        except Exception:
            self._blink_job = None

    def _msg(self, text, color=GREEN):
        try:
            self.lbl_msg.config(text=text, fg=color)
            self.after(8000, lambda: self.lbl_msg.config(text=""))
        except Exception: pass

    def _schedule_refresh(self):
        self._refresh_job = self.after(self.REFRESH_MS, self._auto_refresh)

    def _auto_refresh(self):
        self._refresh(); self._schedule_refresh()

    def _logout(self):
        self._stop_blink()
        if self._refresh_job:
            try: self.after_cancel(self._refresh_job)
            except Exception: pass
        if self.on_logout: self.on_logout()

    @staticmethod
    def _btn(parent, text, cmd, bg="#2c3e50", fg=WHITE,
             padx=14, pady=5):
        return tk.Button(parent, text=text, command=cmd,
                         bg=bg, fg=fg,
                         font=("Segoe UI", 10, "bold"),
                         relief="flat",
                         activebackground=bg, activeforeground=fg,
                         cursor="hand2", padx=padx, pady=pady)
