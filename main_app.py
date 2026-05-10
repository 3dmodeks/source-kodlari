from __future__ import annotations
from typing import Optional
# ui/main_app.py — v6.0 Professional Design
# MODEKS Sipariş Yönetim Sistemi - Modern Ana Uygulama

import tkinter as tk
from tkinter import ttk, messagebox
import logging
import json
import os
import time
from datetime import datetime, date, timedelta
from threading import Thread, Lock, Semaphore

try:
    from PIL import Image, ImageTk
    PIL_AVAILABLE = True
except ImportError:
    PIL_AVAILABLE = False

from ui.date_widgets import create_tr_date_widget, open_date_dropdown, set_date_widget_value
from ui.i18n import role_label, tr

logger = logging.getLogger("mds_crm")

try:
    from ui.ui_helpers import (
        ensure_window_close_button as _orig_ewcb,
        enhance_form_loading_feedback,
        ensure_modeks_brand_header,
        format_modeks_header_center_date,
        apply_modeks_window_icon,
    )

    def ensure_window_close_button(win=None, *args, **kwargs):
        # Formun kendi kapat butonu varsa ekstra buton ekleme
        if win is not None and getattr(win, "_mds_has_own_close", False):
            return None
        return _orig_ewcb(win, *args, **kwargs) if win is not None else _orig_ewcb(*args, **kwargs)

except Exception:
    def ensure_window_close_button(win=None, *args, **kwargs):
        return None
    def enhance_form_loading_feedback(target, *args, **kwargs):
        return target
    def ensure_modeks_brand_header(target, *args, **kwargs):
        return None
    def apply_modeks_window_icon(win, *args, **kwargs):
        return False
    def format_modeks_header_center_date(now):
        months = [
            "OCAK", "ŞUBAT", "MART", "NİSAN", "MAYIS", "HAZİRAN",
            "TEMMUZ", "AĞUSTOS", "EYLÜL", "EKİM", "KASIM", "ARALIK",
        ]
        days = [
            "PAZARTESİ", "SALI", "ÇARŞAMBA", "PERŞEMBE",
            "CUMA", "CUMARTESİ", "PAZAR",
        ]
        return f"{now.day:02d} {months[now.month - 1]} {now.year} {days[now.weekday()]}"

try:
    from config import Config
except Exception:
    Config = None

try:
    from ui import form_load_optimizer as _flo
    _flo.patch_all()
except Exception:
    pass

try:
    from core.form_perf import record_form_event, install_form_idle_probes
except Exception:
    def record_form_event(*args, **kwargs):
        return None
    def install_form_idle_probes(*args, **kwargs):
        return None

try:
    from utils import format_number, format_m2, format_adet, format_currency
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
    def format_currency(v, no_symbol=False):
        s = format_number(v)
        return s


def format_siparis_kapak(siparis, kapak) -> str:
    return f"{format_adet(siparis)} / {format_adet(kapak)}"


def format_m2_siparis_kapak_paket(m2, siparis, kapak, paket, hiz=None) -> str:
    text = (
        f"{format_number(m2)} m²\n"
        f"{format_adet(siparis)} Sipariş / {format_adet(kapak)} Kapak / {format_adet(paket)} Paket"
    )
    if hiz is not None:
        text += f"\nSaatlik Hız: {format_number(hiz, 1)} m²"
    return text


def format_siparis_kapak_hiz(siparis, kapak, hiz) -> str:
    return (
        f"{format_adet(siparis)} Sipariş / {format_adet(kapak)} Kapak\n"
        f"Saatlik Hız: {format_number(hiz, 1)} m²"
    )


WORKING_HOURS_PER_DAY = 8

# ============================================================
# DARBOĞAZ UYARI PANELİ YARDIMCILARI
# ============================================================

BOTTLENECK_FORM_STAGES = {
    "cnc": {
        "title": "CNC Kesim",
        "verb": "kesim bekliyor",
        "soft": "Kesim hattında yoğunluk artıyor.",
        "firm": "DARBOĞAZ VAR: CNC hattı öncelik istiyor. Tempo lazım; boş beklemek yok.",
    },
    "etiket": {
        "title": "Etiket / Palet",
        "verb": "etiket/palet bekliyor",
        "soft": "Etiket / Palet hattında yoğunluk artıyor.",
        "firm": "DARBOĞAZ VAR: Etiket / Palet bekliyor. Bu hatta destek verilsin, işi bekletmeyelim.",
    },
    "membran": {
        "title": "Membran",
        "verb": "membran bekliyor",
        "soft": "Membran hattında preslenecek iş birikiyor.",
        "firm": "DARBOĞAZ VAR: Membran hattında iş birikti. Öncelik burası; oyalanmadan üretime yüklenelim.",
    },
    "paketleme": {
        "title": "Paketleme",
        "verb": "paketleme bekliyor",
        "soft": "Paketleme hattında sevke hazırlık yoğunlaşıyor.",
        "firm": "DARBOĞAZ VAR: Paketleme hattı sıkışıyor. Sevkiyat aksamasın; ekip buraya destek atsın.",
    },
}


def _mds_to_float(value) -> float:
    """TR biçimli sayı/m² metnini float'a çevirir."""
    import re
    if value is None:
        return 0.0
    text = str(value).strip()
    if not text:
        return 0.0
    match = re.search(r"-?\d+(?:[.,]\d{3})*(?:[.,]\d+)?|-?\d+", text)
    if not match:
        return 0.0
    raw = match.group(0)
    if "," in raw and "." in raw:
        raw = raw.replace(".", "").replace(",", ".")
    elif "," in raw:
        raw = raw.replace(",", ".")
    try:
        return float(raw)
    except Exception:
        return 0.0


def _mds_to_int(value) -> int:
    try:
        return int(round(_mds_to_float(value)))
    except Exception:
        return 0


def _mds_fmt_m2(value) -> str:
    try:
        return f"{float(value):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".") + " m²"
    except Exception:
        return "0,00 m²"


def _mds_level_for_backlog(count: int, m2: float, limit_m2: float | None = None) -> str:
    """
    MODEKS LIMIT KURALI:
    - Darboğaz uyarısı sadece adminin belirlediği m² limite ulaşınca aktif olur.
    - Limit altındaki işler takip edilir ama alarm/ses üretmez.
    - Admin sistemi kapatırsa ayrıca _mds_stage_message enabled=False ile susturulur.
    """
    try:
        count = int(count or 0)
        m2 = float(m2 or 0)
    except Exception:
        count, m2 = 0, 0.0

    try:
        limit = float(limit_m2 if limit_m2 is not None else 50.0)
    except Exception:
        limit = 50.0

    if limit <= 0:
        limit = 50.0

    if count <= 0 and m2 <= 0:
        return "normal"

    # Ana karar: belirtilen m² limitine ulaştı mı?
    if m2 >= limit:
        return "critical"

    # Limit altında alarm yok.
    return "normal"

def _mds_stage_message(stage_key: str, count: int, m2: float, *, short: bool = False, limit_m2: float | None = None, enabled: bool = True) -> tuple[str, str, str, str]:
    info = BOTTLENECK_FORM_STAGES.get(stage_key, {"title": stage_key.upper(), "verb": "iş bekliyor", "soft": "Yoğunluk artıyor.", "firm": "DARBOĞAZ VAR."})

    if not enabled:
        bg, fg = "#374151", "#e5e7eb"
        limit_text = f"Limit: {_mds_fmt_m2(limit_m2 or 0)}" if limit_m2 else "Limit admin panelinden ayarlanır"
        msg = f"🔕 Darboğaz uyarı sistemi kapalı (admin). {info['title']} bekleyen: {count} iş / {_mds_fmt_m2(m2)}. {limit_text}."
        return "normal", bg, fg, msg

    level = _mds_level_for_backlog(count, m2, limit_m2=limit_m2)
    limit_note = f" | Limit: {_mds_fmt_m2(limit_m2)}" if limit_m2 else ""

    if level == "critical":
        bg, fg = "#7f1d1d", "#ffffff"
        msg = f"🚨 {info['firm']}  {count} iş / {_mds_fmt_m2(m2)} {info['verb']}.{limit_note}"
    elif level == "warning":
        bg, fg = "#92400e", "#fff7ed"
        msg = f"⚠️ LİMİTE YAKLAŞTI: {info['title']} — {count} iş / {_mds_fmt_m2(m2)} {info['verb']}. Planı sıkı tutalım.{limit_note}"
    elif level == "watch":
        bg, fg = "#1e3a8a", "#dbeafe"
        msg = f"ℹ️ Takip: {info['title']} — {count} iş / {_mds_fmt_m2(m2)} bekliyor. Akış kontrol altında.{limit_note}"
    else:
        bg, fg = "#14532d", "#dcfce7"
        msg = f"✅ {info['title']} akışı normal. Bekleyen kritik iş yok."

    if short and level in ("critical", "warning"):
        msg = f"{'🚨' if level == 'critical' else '⚠️'} {info['title']}: {count} iş / {_mds_fmt_m2(m2)} — Darboğaz var, öncelik ver."

    return level, bg, fg, msg


_MDS_BOTTLENECK_ALERT_LAST = {}
_MDS_BOTTLENECK_ACTIVE = {}
_MDS_BOTTLENECK_THREADS = {}
_MDS_TTS_LOCK = Lock()
_MDS_TTS_STOP = False           # logout/kapat sinyali — TTS thread'leri bu bayrağı kontrol eder
_MDS_TTS_EDGE_INSTALLED = None  # None=bilinmiyor, True=kurulu, False=kurulamadı
_MDS_TTS_PYGAME_INSTALLED = None
_MDS_MUSIC_PROCESS = None
_MDS_MUSIC_LOCK = Lock()
_MDS_MUSIC_TOKEN = 0


def _mds_apply_blink(owner, widgets, active: bool, base_bg: str, alt_bg: str = "#dc2626", interval_ms: int = 520):
    """Uyarı panelini yakıp söndürür. Aktif değilse durdurur."""
    try:
        token = int(getattr(owner, "_mds_blink_token", 0)) + 1
        setattr(owner, "_mds_blink_token", token)
        setattr(owner, "_mds_blink_state", False)

        def _set(color):
            for w in widgets:
                try:
                    if w is not None and w.winfo_exists():
                        w.config(bg=color)
                except Exception:
                    pass

        if not active:
            _set(base_bg)
            return

        def _tick():
            try:
                if token != getattr(owner, "_mds_blink_token", None):
                    return
                if not owner.winfo_exists():
                    return
                state = not bool(getattr(owner, "_mds_blink_state", False))
                setattr(owner, "_mds_blink_state", state)
                _set(alt_bg if state else base_bg)
                owner.after(interval_ms, _tick)
            except Exception:
                pass

        _tick()
    except Exception:
        pass


def _mds_stop_bottleneck_voice(stage_title: str | None = None):
    """Sesli uyarıyı durdurur. stage_title boşsa tümünü durdurur."""
    try:
        if stage_title is None:
            for key in list(_MDS_BOTTLENECK_ACTIVE.keys()):
                _MDS_BOTTLENECK_ACTIVE[key] = False
            return
        _MDS_BOTTLENECK_ACTIVE[str(stage_title or "Darboğaz")] = False
    except Exception:
        pass




def _mds_db_cursor(db_manager):
    """db_manager üzerinden cursor context'i döndürür."""
    if db_manager is None:
        return None
    ctx = getattr(db_manager, "sql_cursor", None)
    if callable(ctx):
        return ctx()
    return None


def _mds_db_ensure_settings_table(db_manager):
    """Global program ayarları tablosunu güvenli şekilde oluşturur."""
    if db_manager is None:
        return
    sql = """
    IF OBJECT_ID(N'dbo.MDS_APP_SETTINGS', N'U') IS NULL
    BEGIN
        CREATE TABLE dbo.MDS_APP_SETTINGS(
            SETTING_KEY NVARCHAR(100) NOT NULL PRIMARY KEY,
            SETTING_VALUE NVARCHAR(500) NULL,
            UPDATED_AT DATETIME2(0) NOT NULL CONSTRAINT DF_MDS_APP_SETTINGS_UPDATED_AT DEFAULT SYSDATETIME()
        );
    END
    """
    ctx = _mds_db_cursor(db_manager)
    if ctx is not None:
        with ctx as cur:
            cur.execute(sql)
        return

    conn = db_manager.get_sql_conn()
    cur = conn.cursor()
    try:
        try:
            db_manager.configure_cursor_timeout(cur)
        except Exception:
            pass
        cur.execute(sql)
        try:
            conn.commit()
        except Exception:
            pass
    finally:
        try:
            cur.close()
        except Exception:
            pass


def _mds_db_read_bottleneck_sound_enabled(db_manager, default: bool = True) -> bool:
    """
    Darboğaz ses ayarını SQL'den okur.
    Tablo yoksa default döner; okuma sırasında DB'yi zorlamaz.
    """
    try:
        if db_manager is None:
            return default

        sql = """
        IF OBJECT_ID(N'dbo.MDS_APP_SETTINGS', N'U') IS NULL
            SELECT CAST(NULL AS NVARCHAR(20)) AS SETTING_VALUE;
        ELSE
            SELECT SETTING_VALUE
            FROM dbo.MDS_APP_SETTINGS WITH (NOLOCK)
            WHERE SETTING_KEY = N'DARBOGAZ_SES';
        """

        ctx = _mds_db_cursor(db_manager)
        if ctx is not None:
            with ctx as cur:
                cur.execute(sql)
                row = cur.fetchone()
        else:
            conn = db_manager.get_sql_conn()
            cur = conn.cursor()
            try:
                try:
                    db_manager.configure_cursor_timeout(cur)
                except Exception:
                    pass
                cur.execute(sql)
                row = cur.fetchone()
            finally:
                try:
                    cur.close()
                except Exception:
                    pass

        if not row or row[0] is None:
            return default
        val = str(row[0]).strip().lower()
        return val not in ("0", "false", "hayir", "hayır", "kapali", "kapalı", "off", "no")
    except Exception:
        return default


def _mds_db_write_bottleneck_sound_enabled(db_manager, enabled: bool):
    """Darboğaz ses ayarını SQL'e yazar. Sadece admin butonundan çağrılır."""
    if db_manager is None:
        _mds_set_bottleneck_sound_enabled(enabled)
        return

    _mds_db_ensure_settings_table(db_manager)
    value = "1" if enabled else "0"
    sql = """
    MERGE dbo.MDS_APP_SETTINGS AS target
    USING (SELECT N'DARBOGAZ_SES' AS SETTING_KEY, ? AS SETTING_VALUE) AS src
       ON target.SETTING_KEY = src.SETTING_KEY
    WHEN MATCHED THEN
        UPDATE SET SETTING_VALUE = src.SETTING_VALUE, UPDATED_AT = SYSDATETIME()
    WHEN NOT MATCHED THEN
        INSERT (SETTING_KEY, SETTING_VALUE, UPDATED_AT)
        VALUES (src.SETTING_KEY, src.SETTING_VALUE, SYSDATETIME());
    """

    ctx = _mds_db_cursor(db_manager)
    if ctx is not None:
        with ctx as cur:
            cur.execute(sql, (value,))
    else:
        conn = db_manager.get_sql_conn()
        cur = conn.cursor()
        try:
            try:
                db_manager.configure_cursor_timeout(cur)
            except Exception:
                pass
            cur.execute(sql, (value,))
            try:
                conn.commit()
            except Exception:
                pass
        finally:
            try:
                cur.close()
            except Exception:
                pass

    _mds_set_bottleneck_sound_enabled(enabled)


def _mds_sync_bottleneck_sound_from_db(db_manager, default: bool = True) -> bool:
    """SQL'deki global ses ayarını bu program oturumuna uygular."""
    enabled = _mds_db_read_bottleneck_sound_enabled(db_manager, default=default)
    _mds_set_bottleneck_sound_enabled(enabled)
    if not enabled:
        _mds_stop_bottleneck_voice(None)
    return enabled



def _mds_db_write_setting(db_manager, key: str, value: str):
    """MDS_APP_SETTINGS içine genel ayar yazar."""
    if db_manager is None:
        return
    _mds_db_ensure_settings_table(db_manager)
    sql = """
    MERGE dbo.MDS_APP_SETTINGS AS target
    USING (SELECT ? AS SETTING_KEY, ? AS SETTING_VALUE) AS src
       ON target.SETTING_KEY = src.SETTING_KEY
    WHEN MATCHED THEN
        UPDATE SET SETTING_VALUE = src.SETTING_VALUE, UPDATED_AT = SYSDATETIME()
    WHEN NOT MATCHED THEN
        INSERT (SETTING_KEY, SETTING_VALUE, UPDATED_AT)
        VALUES (src.SETTING_KEY, src.SETTING_VALUE, SYSDATETIME());
    """
    ctx = _mds_db_cursor(db_manager)
    if ctx is not None:
        with ctx as cur:
            cur.execute(sql, (key, value))
        return

    conn = db_manager.get_sql_conn()
    cur = conn.cursor()
    try:
        try:
            db_manager.configure_cursor_timeout(cur)
        except Exception:
            pass
        cur.execute(sql, (key, value))
        try:
            conn.commit()
        except Exception:
            pass
    finally:
        try:
            cur.close()
        except Exception:
            pass


def _mds_db_read_setting(db_manager, key: str, default: str = "") -> str:
    """MDS_APP_SETTINGS içinden genel ayar okur."""
    try:
        if db_manager is None:
            return default
        sql = """
        IF OBJECT_ID(N'dbo.MDS_APP_SETTINGS', N'U') IS NULL
            SELECT CAST(NULL AS NVARCHAR(500)) AS SETTING_VALUE;
        ELSE
            SELECT SETTING_VALUE
            FROM dbo.MDS_APP_SETTINGS WITH (NOLOCK)
            WHERE SETTING_KEY = ?;
        """
        ctx = _mds_db_cursor(db_manager)
        if ctx is not None:
            with ctx as cur:
                cur.execute(sql, (key,))
                row = cur.fetchone()
        else:
            conn = db_manager.get_sql_conn()
            cur = conn.cursor()
            try:
                try:
                    db_manager.configure_cursor_timeout(cur)
                except Exception:
                    pass
                cur.execute(sql, (key,))
                row = cur.fetchone()
            finally:
                try:
                    cur.close()
                except Exception:
                    pass
        return str(row[0] or default) if row and row[0] is not None else default
    except Exception:
        return default



def _mds_bottleneck_stage_labels() -> list[tuple[str, str]]:
    """Darboğaz limit ayarı yapılacak alanlar."""
    return [
        ("cnc", "CNC Kesim"),
        ("etiket", "Etiket / Palet"),
        ("membran", "Membran"),
        ("paketleme", "Paketleme"),
        ("kargo", "Kargo Teslim"),
        ("fabrika", "Fabrika Teslim"),
    ]


def _mds_default_bottleneck_limit(stage_key: str) -> float:
    """Varsayılan m² limitleri. Admin panelinden değiştirilebilir."""
    defaults = {
        "cnc": 50.0,
        "etiket": 50.0,
        "membran": 50.0,
        "paketleme": 50.0,
        "kargo": 50.0,
        "fabrika": 50.0,
    }
    return float(defaults.get(str(stage_key or "").lower(), 50.0))


def _mds_db_read_bottleneck_alarm_enabled(db_manager, default: bool = True) -> bool:
    val = _mds_db_read_setting(db_manager, "DARBOGAZ_UYARI_AKTIF", "1" if default else "0")
    return str(val).strip().lower() not in ("0", "false", "hayir", "hayır", "kapali", "kapalı", "off", "no")


def _mds_db_write_bottleneck_alarm_enabled(db_manager, enabled: bool):
    _mds_db_write_setting(db_manager, "DARBOGAZ_UYARI_AKTIF", "1" if enabled else "0")
    if not enabled:
        _mds_stop_bottleneck_voice(None)


def _mds_db_read_bottleneck_limit(db_manager, stage_key: str, default: float | None = None) -> float:
    stage = str(stage_key or "").lower().strip()
    if default is None:
        default = _mds_default_bottleneck_limit(stage)
    raw = _mds_db_read_setting(db_manager, f"DARBOGAZ_LIMIT_M2_{stage.upper()}", str(default))
    try:
        value = float(str(raw).replace(",", "."))
        if value <= 0:
            return float(default)
        return value
    except Exception:
        return float(default)


def _mds_db_write_bottleneck_limit(db_manager, stage_key: str, limit_m2: float):
    stage = str(stage_key or "").lower().strip()
    try:
        value = float(str(limit_m2).replace(",", "."))
    except Exception:
        value = _mds_default_bottleneck_limit(stage)
    value = max(1.0, value)
    _mds_db_write_setting(db_manager, f"DARBOGAZ_LIMIT_M2_{stage.upper()}", f"{value:.2f}")



# ============================================================
# MODEKS EDGE TTS SESLENDIRICI SECIMI
# ============================================================

_MDS_GLOBAL_DB_MANAGER = None

def _mds_tts_voice_options():
    return [
        ("Ahmet - Erkek Türkçe", "tr-TR-AhmetNeural"),
        ("Emel - Kadın Türkçe", "tr-TR-EmelNeural"),
    ]

def _mds_tts_voice_map():
    return {voice: label for label, voice in _mds_tts_voice_options()}

def _mds_normalize_tts_voice(value: str) -> str:
    raw = str(value or "").strip()
    allowed = {voice for _label, voice in _mds_tts_voice_options()}
    if raw in allowed:
        return raw

    low = raw.lower()
    if "emel" in low or "kadin" in low or "kadın" in low:
        return "tr-TR-EmelNeural"

    return "tr-TR-AhmetNeural"

def _mds_tts_voice_file_path() -> str:
    try:
        return os.path.join(_mds_project_root(), "MDS_TTS_VOICE.txt")
    except Exception:
        return "MDS_TTS_VOICE.txt"

def _mds_read_tts_voice_file(default: str = "tr-TR-AhmetNeural") -> str:
    try:
        path = _mds_tts_voice_file_path()
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                return _mds_normalize_tts_voice(f.read())
    except Exception:
        pass
    return _mds_normalize_tts_voice(default)

def _mds_write_tts_voice_file(voice: str):
    try:
        path = _mds_tts_voice_file_path()
        with open(path, "w", encoding="utf-8") as f:
            f.write(_mds_normalize_tts_voice(voice))
    except Exception:
        pass

def _mds_get_tts_voice(db_manager=None, default: str = "tr-TR-AhmetNeural") -> str:
    """
    Öncelik:
    1) SQL MDS_APP_SETTINGS / MDS_TTS_VOICE
    2) MDS_TTS_VOICE.txt
    3) Ortam değişkeni
    4) Ahmet varsayılan
    """
    try:
        dbm = db_manager or globals().get("_MDS_GLOBAL_DB_MANAGER")
        if dbm is not None and "_mds_db_read_setting" in globals():
            raw = _mds_db_read_setting(dbm, "MDS_TTS_VOICE", "")
            if str(raw or "").strip():
                voice = _mds_normalize_tts_voice(raw)
                os.environ["MDS_EDGE_TTS_VOICE"] = voice
                _mds_write_tts_voice_file(voice)
                return voice
    except Exception:
        pass

    try:
        file_voice = _mds_read_tts_voice_file("")
        if file_voice:
            os.environ["MDS_EDGE_TTS_VOICE"] = file_voice
            return file_voice
    except Exception:
        pass

    try:
        env_voice = os.environ.get("MDS_EDGE_TTS_VOICE", "")
        if env_voice:
            return _mds_normalize_tts_voice(env_voice)
    except Exception:
        pass

    return _mds_normalize_tts_voice(default)

def _mds_set_tts_voice(db_manager, voice: str) -> str:
    voice = _mds_normalize_tts_voice(voice)
    os.environ["MDS_EDGE_TTS_VOICE"] = voice
    _mds_write_tts_voice_file(voice)

    try:
        if db_manager is not None and "_mds_db_write_setting" in globals():
            _mds_db_write_setting(db_manager, "MDS_TTS_VOICE", voice)
    except Exception:
        pass

    return voice

def _mds_tts_voice_label(voice: str) -> str:
    voice = _mds_normalize_tts_voice(voice)
    return _mds_tts_voice_map().get(voice, voice)


def _mds_time_based_sound_test_message(now=None) -> str:
    """Saat aralığına göre anlaşılır Türkçe ses testi mesajı üretir."""
    now = now or datetime.now()
    hour = int(getattr(now, "hour", 12))

    if 5 <= hour < 11:
        return (
            "Günaydın arkadaşlar. Kolay gelsin. "
            "Bugün verimli, düzenli ve güvenli bir çalışma günü geçirmenizi dileriz. "
            "Darboğaz uyarı sistemi aktif."
        )
    if 11 <= hour < 14:
        return (
            "İyi günler arkadaşlar. Kolay gelsin. "
            "Üretim akışını düzenli takip edelim. "
            "Yoğun olan bölümlere destek verelim. Darboğaz uyarı sistemi aktif."
        )
    if 14 <= hour < 18:
        return (
            "İyi çalışmalar arkadaşlar. Kolay gelsin. "
            "Günün kalan bölümünde planı koruyalım, işleri bekletmeyelim. "
            "Darboğaz uyarı sistemi aktif."
        )
    if 18 <= hour < 23:
        return (
            "İyi akşamlar arkadaşlar. Kolay gelsin. "
            "Son işleri dikkatli ve düzenli tamamlayalım. "
            "Sevkiyat ve paketleme akışını kontrol edelim. Darboğaz uyarı sistemi aktif."
        )
    return (
        "Gece vardiyasına kolay gelsin arkadaşlar. "
        "Güvenli, dikkatli ve düzenli çalışalım. "
        "Darboğaz uyarı sistemi aktif."
    )


def _mds_expand_tts_abbreviations(message: str) -> str:
    """
    MODEKS TTS kısaltma düzeltici.
    En önemli kural: Bu fonksiyon asla hata fırlatmaz.
    CNC dahil tüm sık kısaltmaları TTS'ye gitmeden okunur hale getirir.
    """
    original = str(message or "")
    try:
        text = original
        if not text.strip():
            return ""

        # Bazı metinlerde görünmeyen karakter / tire / ok işaretleri olabiliyor.
        text = text.replace("–", "-").replace("—", "-").replace("→", " ")
        text = text.replace("㎡", " m2 ").replace("㎥", " m3 ")

        # CNC özel garanti: kelime sınırı regex yetmezse diye önce varyasyonları yakala.
        text = re.sub(r"(?i)(^|[^A-ZÇĞİÖŞÜ0-9])C\s*[\.\-_/]?\s*N\s*[\.\-_/]?\s*C(?=$|[^A-ZÇĞİÖŞÜ0-9])", r"\1si en si", text)

        # Ölçüler önce
        unit_patterns = [
            (r"(?i)(\d+(?:[.,]\d+)?)\s*m\s*[²2]\s*/\s*saat", r"\1 metre kare saat"),
            (r"(?i)(\d+(?:[.,]\d+)?)\s*m\s*[²2]\s*/\s*sa", r"\1 metre kare saat"),
            (r"(?i)(\d+(?:[.,]\d+)?)\s*m\s*[²2]", r"\1 metre kare"),
            (r"(?i)(\d+(?:[.,]\d+)?)\s*m\s*[³3]", r"\1 metre küp"),
            (r"(?i)(\d+(?:[.,]\d+)?)\s*mm\b", r"\1 milimetre"),
            (r"(?i)(\d+(?:[.,]\d+)?)\s*cm\b", r"\1 santimetre"),
            (r"(?i)(\d+(?:[.,]\d+)?)\s*kg\b", r"\1 kilogram"),
            (r"(?i)(\d+(?:[.,]\d+)?)\s*gr\b", r"\1 gram"),
            (r"(?i)(\d+(?:[.,]\d+)?)\s*tl\b", r"\1 Türk lirası"),
        ]
        for pattern, repl in unit_patterns:
            text = re.sub(pattern, repl, text)

        replacements = [
            (r"(?i)\bSQL\s*SERVER\b", "es kü el server"),
            (r"(?i)\bSQL\b", "es kü el"),
            (r"(?i)\bCNC\b", "si en si"),
            (r"(?i)\bMDS\b", "em de es"),
            (r"(?i)\bCRM\b", "si ar em"),
            (r"(?i)\bERP\b", "i ar pi"),
            (r"(?i)\bPDF\b", "pi di ef"),
            (r"(?i)\bQR\b", "kü ar"),
            (r"(?i)\bODBC\b", "o di bi si"),
            (r"(?i)\bAPI\b", "ey pi ay"),
            (r"(?i)\bUI\b", "yu ay"),
            (r"(?i)\bTTS\b", "ti ti es"),
            (r"(?i)\bSTT\b", "es ti ti"),
            (r"(?i)\bSMTP\b", "es em ti pi"),
            (r"(?i)\bRDP\b", "ar di pi"),
            (r"(?i)\bVPN\b", "vi pi en"),
            (r"(?i)\bIP\b", "ay pi"),
            (r"(?i)\bPC\b", "pi si"),
            (r"(?i)\bUSB\b", "yu es bi"),
            (r"(?i)\bCPU\b", "si pi yu"),
            (r"(?i)\bRAM\b", "rem"),
            (r"(?i)\bGB\b", "gigabayt"),
            (r"(?i)\bMB\b", "megabayt"),
            (r"(?i)\bEXE\b", "egze"),
            (r"(?i)\bZIP\b", "zip"),
            (r"(?i)\bCSV\b", "si es vi"),
            (r"(?i)\bXLSX\b", "eksel dosyası"),
            (r"(?i)\bFB\b", "Firebird"),
            (r"(?i)\bDB\b", "veri tabanı"),
            (r"(?i)\bID\b", "kimlik"),
            (r"(?i)\bNO\b", "numara"),
            (r"(?i)\bSN\b", "sıra numarası"),
            (r"(?i)\bHG\b", "ha ge"),
            (r"(?i)\bMD\b", "em de"),
        ]
        for pattern, repl in replacements:
            text = re.sub(pattern, repl, text)

        text = re.sub(r"(?i)\bm\s*[²2]\s*/\s*saat\b", "metre kare saat", text)
        text = re.sub(r"(?i)\bm\s*[²2]\s*/\s*sa\b", "metre kare saat", text)
        text = re.sub(r"(?i)\bm\s*[²2]\b", "metre kare", text)
        text = re.sub(r"(?i)\bm\s*[³3]\b", "metre küp", text)

        text = text.replace(" / ", " bölü ")
        text = re.sub(r"\s+", " ", text).strip()
        return text or original
    except Exception:
        return original


def _mds_speak_text_turkish(message: str, beep: bool = True, stop_music: bool = False, blocking: bool = False):
    # MODEKS EDGE TTS + PYGAME:
    # Türkçe Neural sesi MP3 olarak üretir, pygame ile pencere açmadan çalar.
    # Kısaltmaları burada güvenli genişletiyoruz; hata olursa orijinal metin okunur.
    try:
        message = _mds_expand_tts_abbreviations(message)
    except Exception:
        message = str(message or "")

    def _run():
        if _MDS_TTS_STOP or not _mds_is_global_sound_enabled():
            return
        mp3_path = ""
        try:
            import asyncio
            import os as _os
            import sys as _sys
            import tempfile
            import subprocess as _subprocess
            import time as _time

            speech = str(message or "").strip()
            if not speech:
                return
            if len(speech) > 900:
                speech = speech[:900]

            def _err(msg):
                try:
                    log_dir = _os.path.join(_mds_project_root(), "logs")
                    _os.makedirs(log_dir, exist_ok=True)
                    with open(_os.path.join(log_dir, "edge_tts_error.log"), "a", encoding="utf-8") as f:
                        f.write(str(_time.strftime("%Y-%m-%d %H:%M:%S")) + " | " + str(msg) + "\\n")
                except Exception:
                    pass

            global _MDS_TTS_EDGE_INSTALLED, _MDS_TTS_PYGAME_INSTALLED
            try:
                import edge_tts
                _MDS_TTS_EDGE_INSTALLED = True
            except Exception:
                if _MDS_TTS_EDGE_INSTALLED is False:
                    _err("edge-tts daha önce kurulamadı, atlanıyor.")
                    return
                try:
                    _subprocess.run(
                        [_sys.executable, "-m", "pip", "install", "--upgrade", "edge-tts"],
                        stdout=_subprocess.PIPE, stderr=_subprocess.PIPE,
                        text=True, timeout=120,
                    )
                    import edge_tts
                    _MDS_TTS_EDGE_INSTALLED = True
                except Exception as e:
                    _MDS_TTS_EDGE_INSTALLED = False
                    _err("edge-tts import/kurulum hatasi: " + repr(e))
                    return

            try:
                import pygame
                _MDS_TTS_PYGAME_INSTALLED = True
            except Exception:
                if _MDS_TTS_PYGAME_INSTALLED is False:
                    _err("pygame daha önce kurulamadı, atlanıyor.")
                    return
                try:
                    _subprocess.run(
                        [_sys.executable, "-m", "pip", "install", "--upgrade", "pygame"],
                        stdout=_subprocess.PIPE, stderr=_subprocess.PIPE,
                        text=True, timeout=120,
                    )
                    import pygame
                    _MDS_TTS_PYGAME_INSTALLED = True
                except Exception as e:
                    _MDS_TTS_PYGAME_INSTALLED = False
                    _err("pygame import/kurulum hatasi: " + repr(e))
                    return

            try:
                fd, mp3_path = tempfile.mkstemp(prefix="modeks_tts_", suffix=".mp3")
                try:
                    _os.close(fd)
                except Exception:
                    pass

                voice = _mds_get_tts_voice(None)

                async def _create():
                    communicate = edge_tts.Communicate(
                        speech,
                        voice=voice,
                        rate=_os.environ.get("MDS_EDGE_TTS_RATE", "+0%"),
                        volume=_os.environ.get("MDS_EDGE_TTS_VOLUME", "+0%"),
                    )
                    await communicate.save(mp3_path)

                asyncio.run(_create())

                if not (_os.path.exists(mp3_path) and _os.path.getsize(mp3_path) > 0):
                    _err("MP3 olusmadi veya bos: " + str(mp3_path))
                    return

            except Exception as e:
                _err("MP3 uretim hatasi: " + repr(e))
                return

            try:
                if stop_music:
                    try:
                        None  # MODEKS: sesli uyarı gelince müzik yayını devam etsin
                    except Exception:
                        pass

                if beep:
                    try:
                        _mds_beep_once("warning")
                    except Exception:
                        pass

                try:
                    if not pygame.mixer.get_init():
                        pygame.mixer.init()
                    if not pygame.mixer.get_init():
                        _err("pygame mixer başlatılamadı (ses cihazı yok)")
                        return
                    pygame.mixer.music.load(mp3_path)
                    pygame.mixer.music.set_volume(1.0)
                    pygame.mixer.music.play()

                    started = _time.time()
                    while pygame.mixer.music.get_busy():
                        if _MDS_TTS_STOP or (_time.time() - started) > 60:
                            break
                        _time.sleep(0.10)

                    try:
                        pygame.mixer.music.stop()
                    except Exception:
                        pass

                except pygame.error as e:
                    _err("pygame playback hatasi: " + repr(e))
                    return
                except Exception as e:
                    _err("pygame playback genel hata: " + repr(e))
                    return

            finally:
                try:
                    if mp3_path and _os.path.exists(mp3_path):
                        _os.remove(mp3_path)
                except Exception:
                    pass

        except Exception:
            try:
                logger.debug("Edge TTS pygame genel hata", exc_info=True)
            except Exception:
                pass

    try:
        lock = _MDS_TTS_LOCK
    except Exception:
        lock = None

    def _locked_run():
        if lock is None:
            _run()
        else:
            with lock:
                _run()

    if blocking:
        _locked_run()
    else:
        Thread(target=_locked_run, daemon=True).start()

def _mds_send_global_sound_test(db_manager, message: str = "") -> str:
    """Admin tarafından tüm açık istemcilere ses testi gönderir."""
    test_id = datetime.now().strftime("%Y%m%d%H%M%S")
    msg = str(message or "").strip() or _mds_time_based_sound_test_message()
    try:
        _mds_set_tts_voice(db_manager, _mds_get_tts_voice(db_manager))
    except Exception:
        pass
    _mds_db_write_setting(db_manager, "DARBOGAZ_SES_TEST_ID", test_id)
    _mds_db_write_setting(db_manager, "DARBOGAZ_SES_TEST_MESSAGE", msg)
    return test_id


def _mds_admin_warning_targets() -> list[tuple[str, str]]:
    return [
        ("all", "Tüm Birimler"),
        ("cnc", "CNC Kesim"),
        ("etiket", "Etiket / Palet"),
        ("membran", "Membran"),
        ("paketleme", "Paketleme"),
    ]


def _mds_admin_target_label(target: str) -> str:
    t = str(target or "all").lower()
    for key, label in _mds_admin_warning_targets():
        if key == t:
            return label
    return "Tüm Birimler"


def _mds_send_admin_warning(db_manager, target: str, message: str, sender: str = "Admin") -> str:
    """Adminin yazılı/sesli uyarısını SQL üzerinden hedef birimlere yollar."""
    msg_id = datetime.now().strftime("%Y%m%d%H%M%S%f")
    try:
        _mds_set_tts_voice(db_manager, _mds_get_tts_voice(db_manager))
    except Exception:
        pass
    target = str(target or "all").lower().strip() or "all"
    msg = str(message or "").strip()
    sender = str(sender or "Admin").strip() or "Admin"

    _mds_db_write_setting(db_manager, "ADMIN_WARNING_ID", msg_id)
    _mds_db_write_setting(db_manager, "ADMIN_WARNING_TARGET", target)
    _mds_db_write_setting(db_manager, "ADMIN_WARNING_MESSAGE", msg)
    _mds_db_write_setting(db_manager, "ADMIN_WARNING_SENDER", sender)
    return msg_id


def _mds_should_receive_admin_warning(role: str, target: str) -> bool:
    role = str(role or "").lower().strip()
    target = str(target or "all").lower().strip()
    if target in ("all", "tum", "tümü", "hepsi"):
        return role in ("cnc", "etiket", "membran", "paketleme", "ofis", "admin")
    return role == target


def _mds_project_root() -> str:
    """ui/main_app.py dosyasından proje kökünü bulur."""
    try:
        return os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    except Exception:
        return os.getcwd()


def _mds_music_folder() -> str:
    """Ödül müzikleri klasörü: assets/music."""
    try:
        path = os.path.join(_mds_project_root(), "assets", "music")
        os.makedirs(path, exist_ok=True)
        return path
    except Exception:
        return os.getcwd()


def _mds_make_music_relative(path: str) -> str:
    """Müzik dosyasını proje köküne göre göreceli kaydeder; mümkün değilse tam yolu döner."""
    raw = str(path or "").strip().strip('"')
    if not raw:
        return ""
    try:
        root = _mds_project_root()
        rel = os.path.relpath(raw, root)
        if not rel.startswith(".."):
            return rel.replace("\\", "/")
    except Exception:
        pass
    return raw


def _mds_resolve_music_path(path: str) -> str:
    """SQL'den gelen göreceli/tam müzik yolunu bu PC'de gerçek yola çevirir."""
    raw = str(path or "").strip().strip('"')
    if not raw:
        return ""
    try:
        if os.path.isabs(raw) and os.path.exists(raw):
            return raw
        # Proje köküne göre
        p1 = os.path.abspath(os.path.join(_mds_project_root(), raw))
        if os.path.exists(p1):
            return p1
        # assets/music altına göre
        p2 = os.path.abspath(os.path.join(_mds_music_folder(), os.path.basename(raw)))
        if os.path.exists(p2):
            return p2
    except Exception:
        pass
    return raw


def _mds_stop_music_local():
    """Bu PC'de çalan ödül müziğini durdurur."""
    global _MDS_MUSIC_PROCESS, _MDS_MUSIC_TOKEN
    try:
        with _MDS_MUSIC_LOCK:
            _MDS_MUSIC_TOKEN += 1
            proc = _MDS_MUSIC_PROCESS
            _MDS_MUSIC_PROCESS = None
            if proc is not None:
                try:
                    proc.terminate()
                except Exception:
                    pass
                try:
                    proc.kill()
                except Exception:
                    pass
        try:
            import winsound
            winsound.PlaySound(None, winsound.SND_PURGE)
        except Exception:
            pass
    except Exception:
        pass


def _mds_start_music_local(file_path: str, seconds: int = 120, volume: int = 70) -> bool:
    """
    Bu PC'de müzik çalar.

    En sağlam yol:
    - WAV dosyası ise doğrudan Python winsound ile çalar.
    - MP3/M4A/WMA ise Windows Media Player COM denenir.
    - Olmazsa Windows varsayılan oynatıcı fallback denenir.

    Not: MP3 dosyası Windows'ta elle de çalmıyorsa dosya bozuk/codec sorunudur.
    Bu durumda WAV kullanmak en sağlam çözümdür.
    """
    global _MDS_MUSIC_PROCESS, _MDS_MUSIC_TOKEN
    try:
        import subprocess
        resolved = _mds_resolve_music_path(file_path)
        if not resolved or not os.path.exists(resolved):
            logger.warning("Ödül müziği bulunamadı: %s -> %s", file_path, resolved)
            return False

        _mds_stop_music_local()

        seconds = max(5, min(int(seconds or 600), 10800))
        volume = max(0, min(int(volume or 70), 100))
        ext = os.path.splitext(resolved)[1].lower()

        # WAV doğrudan winsound ile çalsın: Server/RDP tarafında en sorunsuz yöntem.
        if ext == ".wav":
            try:
                import winsound
                with _MDS_MUSIC_LOCK:
                    _MDS_MUSIC_TOKEN += 1
                    token = _MDS_MUSIC_TOKEN

                winsound.PlaySound(resolved, winsound.SND_FILENAME | winsound.SND_ASYNC)

                def _stop_later():
                    import time as _time
                    _time.sleep(seconds)
                    try:
                        if token == _MDS_MUSIC_TOKEN:
                            winsound.PlaySound(None, winsound.SND_PURGE)
                    except Exception:
                        pass

                Thread(target=_stop_later, daemon=True).start()
                return True
            except Exception:
                logger.exception("WAV ödül müziği winsound ile çalınamadı")

        safe_path = resolved.replace("'", "''")

        ps = f"""
$ErrorActionPreference = 'Continue'
$path = '{safe_path}'
$duration = {seconds}
$volume = {volume}
$played = $false

try {{
    $player = New-Object -ComObject WMPlayer.OCX
    $player.settings.volume = $volume
    $player.URL = $path
    $player.controls.play()
    $end = (Get-Date).AddSeconds($duration)
    Start-Sleep -Milliseconds 800
    $played = $true
    while ((Get-Date) -lt $end) {{
        Start-Sleep -Milliseconds 400
        if ($player.playState -eq 1 -or $player.playState -eq 8 -or $player.playState -eq 10) {{
            break
        }}
    }}
    $player.controls.stop()
}} catch {{
    $played = $false
}}

if (-not $played) {{
    try {{
        Start-Process -FilePath $path
        Start-Sleep -Seconds $duration
    }} catch {{
    }}
}}
"""
        flags = 0
        try:
            flags = subprocess.CREATE_NO_WINDOW
        except Exception:
            flags = 0

        with _MDS_MUSIC_LOCK:
            _MDS_MUSIC_PROCESS = subprocess.Popen(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=flags,
            )
        return True
    except Exception:
        logger.exception("Ödül müziği başlatılamadı")
        return False


def _mds_send_admin_music(db_manager, target: str, action: str, file_path: str = "", seconds: int = 120, sender: str = "Admin") -> str:
    """Adminin ödül müziği komutunu SQL üzerinden hedef PC'lere yollar."""
    msg_id = datetime.now().strftime("%Y%m%d%H%M%S%f")
    target = str(target or "all").lower().strip() or "all"
    action = str(action or "start").lower().strip() or "start"
    rel_path = _mds_make_music_relative(file_path)
    sender = str(sender or "Admin").strip() or "Admin"

    _mds_db_write_setting(db_manager, "ADMIN_MUSIC_ID", msg_id)
    _mds_db_write_setting(db_manager, "ADMIN_MUSIC_TARGET", target)
    _mds_db_write_setting(db_manager, "ADMIN_MUSIC_ACTION", action)
    _mds_db_write_setting(db_manager, "ADMIN_MUSIC_PATH", rel_path)
    _mds_db_write_setting(db_manager, "ADMIN_MUSIC_SECONDS", str(int(seconds or 120)))
    _mds_db_write_setting(db_manager, "ADMIN_MUSIC_SENDER", sender)
    return msg_id


def _mds_should_receive_music(role: str, target: str) -> bool:
    return _mds_should_receive_admin_warning(role, target)



def _mds_is_bottleneck_sound_enabled() -> bool:
    return str(os.environ.get("MDS_DARBOGAZ_SES", "1")).strip() not in (
        "0", "false", "False", "hayir", "Hayir", "kapali", "Kapali", "off", "OFF"
    )


def _mds_is_global_sound_enabled() -> bool:
    return _mds_is_bottleneck_sound_enabled() and str(os.environ.get("MODEKS_VOICE_ENABLED", "1")).strip().lower() not in (
        "0", "false", "no", "off", "hayir", "hayır", "kapali", "kapalı"
    )


def _mds_set_bottleneck_sound_enabled(enabled: bool):
    os.environ["MDS_DARBOGAZ_SES"] = "1" if enabled else "0"
    os.environ["MODEKS_VOICE_ENABLED"] = "1" if enabled else "0"
    os.environ["MODEKS_PERSONAL_VOICE_ENABLED"] = "1" if enabled else "0"
    if not enabled:
        _mds_stop_bottleneck_voice(None)


def _mds_sound_button_text() -> str:
    return "🔊 Ses Açık" if _mds_is_bottleneck_sound_enabled() else "🔇 Ses Kapalı"


def _mds_sound_button_colors() -> tuple[str, str]:
    return ("#16a34a", "#ffffff") if _mds_is_bottleneck_sound_enabled() else ("#4b5563", "#e5e7eb")


def _mds_update_sound_button(btn):
    try:
        bg, fg = _mds_sound_button_colors()
        btn.config(text=_mds_sound_button_text(), bg=bg, fg=fg, activebackground=bg, activeforeground=fg)
    except Exception:
        pass


def _mds_toggle_sound_button(btn=None):
    _mds_set_bottleneck_sound_enabled(not _mds_is_bottleneck_sound_enabled())
    if btn is not None:
        _mds_update_sound_button(btn)


def _mds_build_turkish_speech_text(stage_title: str, level: str, count: int, m2: float) -> str:
    safe_stage = str(stage_title or "ilgili bölüm").replace("'", " ").strip()
    sayi = int(count or 0)
    m2_text = _mds_fmt_m2(m2).replace("m²", "metrekare").replace(",", " virgül ")

    if level == "critical":
        return (
            f"Dikkat dikkat. {safe_stage} bölümünde darboğaz var. "
            f"{sayi} iş ve {m2_text} bekliyor. "
            f"Öncelik bu bölüme verilsin. Lütfen ilgili ekip bu bölüme destek olsun."
        )

    return (
        f"Dikkat. {safe_stage} bölümünde yoğunluk artıyor. "
        f"{sayi} iş bekliyor. Lütfen bu hattı kontrol edin."
    )


def _mds_speak_turkish_windows(stage_title: str, level: str, count: int, m2: float):
    # Eski fonksiyon adi korunur, iceride artik Edge TTS + pygame kullanilir.
    try:
        speech = _mds_build_turkish_speech_text(stage_title, level, count, m2)
        _mds_speak_text_turkish(speech, beep=True, stop_music=True, blocking=False)
    except Exception:
        pass

def _mds_beep_once(level: str):
    try:
        import winsound
        if level == "critical":
            for freq, dur in ((1500, 240), (950, 220), (1500, 240), (700, 260)):
                try:
                    winsound.Beep(freq, dur)
                except Exception:
                    pass
        else:
            try:
                winsound.Beep(1100, 170)
                winsound.Beep(820, 150)
            except Exception:
                pass
    except Exception:
        pass


def _mds_beep_and_speak(stage_title: str, level: str, count: int, m2: float, db_manager=None):
    """
    Darboğaz devam ettiği sürece sesli uyarıyı tekrarlar.
    Varsayılan tekrar:
      - Kritik: 18 saniyede bir
      - Uyarı: 35 saniyede bir
    Ortam değişkenleri:
      MDS_DARBOGAZ_SES=0          -> sesi kapatır
      MDS_DARBOGAZ_REPEAT_SEC=20  -> tekrar süresini değiştirir
    """
    try:
        if level not in ("critical", "warning"):
            _mds_stop_bottleneck_voice(stage_title)
            return
        if db_manager is not None:
            _mds_sync_bottleneck_sound_from_db(db_manager, default=True)
        if not _mds_is_global_sound_enabled():
            _mds_stop_bottleneck_voice(stage_title)
            return

        key = str(stage_title or "Darboğaz")
        _MDS_BOTTLENECK_ACTIVE[key] = {
            "active": True,
            "stage_title": key,
            "level": level,
            "count": int(count or 0),
            "m2": float(m2 or 0),
            "db_manager": db_manager,
        }

        existing = _MDS_BOTTLENECK_THREADS.get(key)
        if existing is not None and getattr(existing, "is_alive", lambda: False)():
            return

        def _loop():
            import time as _time
            while True:
                state = _MDS_BOTTLENECK_ACTIVE.get(key)
                if not state or state is False or not state.get("active"):
                    break

                lvl = state.get("level", "warning")
                cnt = int(state.get("count", 0) or 0)
                mm2 = float(state.get("m2", 0) or 0)
                title = state.get("stage_title", key)
                dbm = state.get("db_manager")

                if dbm is not None and not _mds_sync_bottleneck_sound_from_db(dbm, default=True):
                    _mds_stop_bottleneck_voice(title)
                    break

                _mds_speak_turkish_windows(title, lvl, cnt, mm2)

                try:
                    repeat_sec = int(os.environ.get("MDS_DARBOGAZ_REPEAT_SEC", "0") or "0")
                except Exception:
                    repeat_sec = 0
                if repeat_sec <= 0:
                    repeat_sec = 18 if lvl == "critical" else 35

                # Uzun sleep yerine parça parça bekle: durdurma hızlı çalışsın.
                for _ in range(max(1, repeat_sec * 2)):
                    state = _MDS_BOTTLENECK_ACTIVE.get(key)
                    if not state or state is False or not state.get("active"):
                        return
                    _time.sleep(0.5)

        t = Thread(target=_loop, daemon=True)
        _MDS_BOTTLENECK_THREADS[key] = t
        t.start()
    except Exception:
        pass


def _mds_quote_col(name: str, alias: str = "s") -> str:
    safe = str(name or "").replace("]", "]]")
    return f"{alias}.[{safe}]" if alias else f"[{safe}]"


def _mds_column_map(cur) -> dict:
    cur.execute("""
        SELECT COLUMN_NAME
        FROM INFORMATION_SCHEMA.COLUMNS
        WHERE TABLE_NAME = 'SIPARISLER'
    """)
    return {str(r[0]).upper(): str(r[0]) for r in cur.fetchall() if r and r[0]}


def _mds_dt_expr(cols: dict, candidates: tuple[str, ...], alias: str = "s") -> str:
    parts = []
    for cand in candidates:
        real = cols.get(str(cand).upper())
        if not real:
            continue
        ref = _mds_quote_col(real, alias)
        upper = real.upper()
        if upper.startswith("DASH_") or upper.endswith("_TARIH") or upper.endswith("_TARIHI") or upper.endswith("_DT") or upper.endswith("DT"):
            parts.append(f"TRY_CONVERT(DATETIME, {ref})")
        parts.append(f"TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL({ref}, '') AS NVARCHAR(50)))), ''), 104)")
        parts.append(f"TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL({ref}, '') AS NVARCHAR(50)))), ''), 120)")

    if not parts:
        return "CAST(NULL AS DATETIME)"

    expr = parts[0] if len(parts) == 1 else "COALESCE(" + ", ".join(dict.fromkeys(parts)) + ")"
    return (
        "(CASE "
        f"WHEN {expr} IS NULL THEN NULL "
        f"WHEN TRY_CONVERT(DATE, {expr}) = '1900-01-01' THEN NULL "
        f"WHEN {expr} < '1900-01-02' THEN NULL "
        f"ELSE {expr} END)"
    )


def _mds_num_expr(cols: dict, candidates: tuple[str, ...], alias: str = "s") -> str:
    parts = []
    for cand in candidates:
        real = cols.get(str(cand).upper())
        if real:
            ref = _mds_quote_col(real, alias)
            parts.append(f"TRY_CONVERT(DECIMAL(18,4), {ref})")
            parts.append(f"TRY_CONVERT(DECIMAL(18,4), NULLIF(LTRIM(RTRIM(CAST({ref} AS NVARCHAR(50)))), ''))")
    return "COALESCE(" + ", ".join(dict.fromkeys(parts)) + ", 0)" if parts else "0"


def _mds_text_upper(cols: dict, candidate: str, alias: str = "s") -> str:
    real = cols.get(str(candidate).upper())
    if not real:
        return "CAST('' AS NVARCHAR(50))"
    ref = _mds_quote_col(real, alias)
    return f"UPPER(LTRIM(RTRIM(CAST(ISNULL({ref}, '') AS NVARCHAR(200)))))"


def _mds_stage_backlog_condition(stage_key: str, cols: dict) -> str:
    sip_t = _mds_dt_expr(cols, ("SIPARISTARIHI_Tarih", "SIPARISTARIHI_TARIH", "SIPARISTARIHI", "SIPARIS_TARIHI"), "s")
    onay_dt = _mds_dt_expr(cols, ("DASH_ONAY_DT", "ONAY_DT", "ONAYTARIHI_Tarih", "ONAYTARIHI_TARIH", "ONAYTARIHI"), "s")
    kesim = _mds_dt_expr(cols, ("DASH_KESIM_DT", "KESIM_Tarih", "KESIM_TARIH", "KESIM", "KESIM_TARIHI"), "s")
    etiket = _mds_dt_expr(cols, ("DASH_ETIKET_DT", "ETIKETTARIH_Tarih", "ETIKETTARIH_TARIH", "ETIKETTARIH", "ETIKET", "ETIKET_TARIHI"), "s")
    tutkal = _mds_dt_expr(cols, ("TUTKAL_Tarih", "TUTKAL_TARIH", "TUTKAL1_Tarih", "TUTKAL2_Tarih", "TUTKAL", "TUTKAL_TARIHI"), "s")
    membran = _mds_dt_expr(cols, ("DASH_MEMBRAN_DT", "MEMBRAN_Tarih", "MEMBRAN_TARIH", "MEMBRAN", "MEMBRAN_TARIHI"), "s")
    paket = _mds_dt_expr(cols, ("DASH_PAKET_DT", "PAKETLEME_Tarih", "PAKETLEME_TARIH", "PAKETLEME", "PAKET_TARIHI"), "s")
    sevk = _mds_dt_expr(cols, ("DASH_SEVK_DT", "SEVKTARIHI_Tarih", "SEVKTARIHI_TARIH", "SEVKTARIHI", "SEVK", "SEVK_TARIHI"), "s")

    onay_status = _mds_text_upper(cols, "ONAY", "s")
    onay_var = f"({onay_dt} IS NOT NULL OR {onay_status} IN ('ONAYLANDI', 'TAMAM', 'ONAY', '1', 'EVET'))"

    iptal = _mds_text_upper(cols, "IPTAL", "s")
    not_cancelled = f"({iptal} = '')" if cols.get("IPTAL") else "1=1"

    baski = _mds_text_upper(cols, "BASKI", "s")
    baski_skip = f"({baski} = 'BASILMICAK')" if cols.get("BASKI") else "1=0"

    base = f"{not_cancelled} AND ({sip_t} IS NULL OR {sip_t} >= '2026-01-01')"

    if stage_key == "cnc":
        return f"{base} AND {onay_var} AND {kesim} IS NULL AND {sevk} IS NULL"
    if stage_key == "etiket":
        return f"{base} AND {kesim} IS NOT NULL AND {etiket} IS NULL AND {sevk} IS NULL"
    if stage_key == "membran":
        return f"{base} AND {kesim} IS NOT NULL AND {etiket} IS NOT NULL AND {tutkal} IS NOT NULL AND {membran} IS NULL AND {sevk} IS NULL AND NOT {baski_skip}"
    if stage_key == "paketleme":
        return f"{base} AND {etiket} IS NOT NULL AND ({membran} IS NOT NULL OR {baski_skip}) AND {paket} IS NULL AND {sevk} IS NULL"
    return "1=0"


def _mds_fetch_stage_due_soon(db_manager, stage_key: str, days: int = 5) -> tuple[int, float, int, int | None]:
    """
    İlgili aşamada bekleyen ve teslim tarihine 0-5 gün kalan işleri getirir.
    Dönüş: (iş_sayısı, m2, kapak, min_kalan_gun)
    """
    if db_manager is None or stage_key not in BOTTLENECK_FORM_STAGES:
        return 0, 0.0, 0, None

    def run_with_cursor(cur):
        cols = _mds_column_map(cur)
        condition = _mds_stage_backlog_condition(stage_key, cols)
        teslim_expr = _mds_dt_expr(
            cols,
            ("TESLIMTARIHI_Tarih", "TESLIMTARIHI_TARIH", "TESLIMTARIHI", "TESLIM_TARIHI"),
            "s",
        )
        m2_expr = _mds_num_expr(cols, ("TOPLAMM2", "M2"), "s")
        adet_expr = _mds_num_expr(cols, ("KAPAKADET", "ADET", "TOPLAMKAPAK"), "s")

        sql = f"""
            SELECT
                COUNT(1),
                ISNULL(SUM({m2_expr}), 0),
                ISNULL(SUM({adet_expr}), 0),
                MIN(DATEDIFF(DAY, CAST(GETDATE() AS DATE), CAST({teslim_expr} AS DATE)))
            FROM SIPARISLER s WITH (NOLOCK)
            WHERE {condition}
              AND {teslim_expr} IS NOT NULL
              AND CAST({teslim_expr} AS DATE) >= CAST(GETDATE() AS DATE)
              AND CAST({teslim_expr} AS DATE) <= DATEADD(DAY, ?, CAST(GETDATE() AS DATE))
        """
        cur.execute(sql, (int(days),))
        row = cur.fetchone()
        if not row:
            return 0, 0.0, 0, None
        min_days = row[3]
        return int(row[0] or 0), float(row[1] or 0), int(float(row[2] or 0)), (int(min_days) if min_days is not None else None)

    ctx = getattr(db_manager, "sql_cursor", None)
    if callable(ctx):
        with ctx() as cur:
            return run_with_cursor(cur)

    conn = db_manager.get_sql_conn()
    cur = conn.cursor()
    try:
        try:
            db_manager.configure_cursor_timeout(cur)
        except Exception:
            pass
        return run_with_cursor(cur)
    finally:
        try:
            cur.close()
        except Exception:
            pass


def _mds_fetch_stage_backlog(db_manager, stage_key: str) -> tuple[int, float, int]:
    if db_manager is None or stage_key not in BOTTLENECK_FORM_STAGES:
        return 0, 0.0, 0

    def run_with_cursor(cur):
        cols = _mds_column_map(cur)
        condition = _mds_stage_backlog_condition(stage_key, cols)
        m2_expr = _mds_num_expr(cols, ("TOPLAMM2", "M2"), "s")
        adet_expr = _mds_num_expr(cols, ("KAPAKADET", "ADET", "TOPLAMKAPAK"), "s")
        sql = f"""
            SELECT COUNT(1),
                   ISNULL(SUM({m2_expr}), 0),
                   ISNULL(SUM({adet_expr}), 0)
            FROM SIPARISLER s WITH (NOLOCK)
            WHERE {condition}
        """
        cur.execute(sql)
        row = cur.fetchone()
        return int(row[0] or 0), float(row[1] or 0), int(float(row[2] or 0))

    ctx = getattr(db_manager, "sql_cursor", None)
    if callable(ctx):
        with ctx() as cur:
            return run_with_cursor(cur)

    conn = db_manager.get_sql_conn()
    cur = conn.cursor()
    try:
        try:
            db_manager.configure_cursor_timeout(cur)
        except Exception:
            pass
        return run_with_cursor(cur)
    finally:
        try:
            cur.close()
        except Exception:
            pass


def _mds_install_form_bottleneck_warning(parent, db_manager, form_name: str):
    """Üretim formu üstüne canlı, sesli ve yanıp sönen darboğaz uyarısı ekler."""
    stage_key = str(form_name or "").lower()
    if stage_key not in BOTTLENECK_FORM_STAGES:
        return None

    try:
        banner = tk.Frame(parent, bg="#111827", bd=0, relief="flat", highlightthickness=3, highlightbackground="#7f1d1d")
        banner.pack(fill="x", side="top", padx=0, pady=0)
        title = tk.Label(
            banner,
            text="⏳ DARBOĞAZ KONTROL EDİLİYOR...",
            font=("Segoe UI", 16, "bold"),
            bg="#111827",
            fg="#fbbf24",
            anchor="w",
            padx=18,
            pady=10,
        )
        title.pack(side="left", fill="x", expand=True)

        lock_lbl = tk.Label(
            banner,
            text="🔒 Ses admin kontrolünde",
            font=("Segoe UI", 10, "bold"),
            bg="#111827",
            fg="#fbbf24",
            anchor="e",
            padx=12,
            pady=7,
        )
        lock_lbl.pack(side="right", padx=(8, 12), pady=7)
    except Exception:
        return None

    def _apply(count=0, m2=0.0, kapak=0, due_count=0, due_m2=0.0, due_min_days=None, err=None):
        try:
            if not parent.winfo_exists() or not banner.winfo_exists():
                return
            if err:
                _mds_apply_blink(banner, [banner, title], False, "#374151")
                banner.config(bg="#374151", highlightbackground="#6b7280")
                title.config(
                    bg="#374151",
                    fg="#e5e7eb",
                    text=f"⚠️ Darboğaz kontrolü yapılamadı: {str(err)[:80]}",
                )
                return

            alarm_enabled = True
            stage_limit = 50.0
            try:
                enabled_now = _mds_sync_bottleneck_sound_from_db(db_manager, default=True)
                alarm_enabled = _mds_db_read_bottleneck_alarm_enabled(db_manager, default=True)
                stage_limit = _mds_db_read_bottleneck_limit(db_manager, stage_key)
                lock_lbl.config(
                    text=("🔊 Ses açık (admin)" if enabled_now else "🔇 Ses kapalı (admin)") + (" | 🚨 Uyarı açık" if alarm_enabled else " | 🔕 Uyarı kapalı"),
                    bg="#111827" if level == "normal" else lock_lbl.cget("bg") if 'level' in locals() else "#111827",
                    fg="#bbf7d0" if enabled_now and alarm_enabled else "#fecaca",
                )
            except Exception:
                pass
            level, bg, fg, msg = _mds_stage_message(stage_key, count, m2, limit_m2=stage_limit, enabled=alarm_enabled)
            extra = f"  |  Kapak: {kapak}" if kapak else ""

            due_count = int(due_count or 0)
            due_m2 = float(due_m2 or 0)
            if due_count > 0:
                days_txt = "BUGÜN" if due_min_days == 0 else (f"{due_min_days} GÜN" if due_min_days is not None else "5 GÜN")
                due_msg = f"  ⏰ TESLİM UYARISI: Teslimine {days_txt} kalan {due_count} iş / {_mds_fmt_m2(due_m2)} bu alanda bekliyor."
                msg = msg + due_msg
                # Teslime 5 gün kala iş bekliyorsa en az uyarı seviyesine çıkar.
                if level in ("normal", "watch"):
                    level, bg, fg = "warning", "#92400e", "#fff7ed"
                if due_min_days is not None and due_min_days <= 1:
                    level, bg, fg = "critical", "#7f1d1d", "#ffffff"

            if level == "critical":
                msg = msg + "  🔊 SESLİ UYARI AKTİF — ÖNCELİK BU HATTA."
                banner.config(highlightbackground="#ff0000")
                alt = "#dc2626"
            elif level == "warning":
                banner.config(highlightbackground="#f97316")
                alt = "#ea580c"
            else:
                banner.config(highlightbackground=bg)
                alt = bg

            banner.config(bg=bg)
            title.config(bg=bg, fg=fg, text=msg + extra)
            try:
                lock_lbl.config(
                    bg=bg,
                    text="🔊 Ses açık (admin)" if _mds_is_bottleneck_sound_enabled() else "🔇 Ses kapalı (admin)",
                    fg="#bbf7d0" if _mds_is_bottleneck_sound_enabled() else "#fecaca",
                )
            except Exception:
                pass

            if level == "normal":
                try:
                    title.config(font=("Segoe UI", 12, "bold"), pady=6)
                except Exception:
                    pass
                _mds_apply_blink(banner, [banner, title], False, bg)
                _mds_stop_bottleneck_voice(BOTTLENECK_FORM_STAGES.get(stage_key, {}).get("title", stage_key))
            else:
                try:
                    title.config(font=("Segoe UI", 17, "bold"), pady=11)
                    # Pencerenin boş zeminini de kırmızı tona çek; form içeriğini bozmaz.
                    parent.config(bg="#3b0909" if level == "critical" else "#4a1d05")
                except Exception:
                    pass
                _mds_apply_blink(banner, [banner, title], True, bg, alt_bg=alt, interval_ms=480)
                if alarm_enabled:
                    _mds_beep_and_speak(BOTTLENECK_FORM_STAGES.get(stage_key, {}).get("title", stage_key), level, count, m2, db_manager=db_manager)
                else:
                    _mds_stop_bottleneck_voice(BOTTLENECK_FORM_STAGES.get(stage_key, {}).get("title", stage_key))
        except Exception:
            pass

    def _refresh():
        def _worker():
            try:
                count, m2, kapak = _mds_fetch_stage_backlog(db_manager, stage_key)
                due_count, due_m2, _due_kapak, due_min_days = _mds_fetch_stage_due_soon(db_manager, stage_key, days=5)
                try:
                    parent.after(0, lambda: _apply(count, m2, kapak, due_count, due_m2, due_min_days))
                except Exception:
                    pass
            except Exception as exc:
                try:
                    parent.after(0, lambda e=exc: _apply(err=e))
                except Exception:
                    pass

        Thread(target=_worker, daemon=True).start()
        try:
            if parent.winfo_exists():
                parent.after(60000, _refresh)
        except Exception:
            pass

    _refresh()
    return banner



# Tema yükle
_current_theme = "dark"
try:
    from ui.theme import load_theme, get_colors
    _current_theme = load_theme()
    COLORS = get_colors(_current_theme)
except Exception:
    # Fallback: varsayılan karanlık tema
    COLORS = {
        'dark_bg': '#0d1117',
        'card_bg': '#161b22',
        'sidebar_bg': '#010409',
        'input_bg': '#21262d',
        'border': '#30363d',
        'accent': '#58a6ff',
        'accent_hover': '#79c0ff',
        'accent_dim': '#1f6feb',
        'success': '#3fb950',
        'error': '#f85149',
        'warning': '#d29922',
        'text_primary': '#f0f6fc',
        'text_secondary': '#8b949e',
        'text_muted': '#6e7681',
        'hover_bg': '#1c2128',
        'active_bg': '#262c36',
    }

SIPARIS_TARIH_EXPR = (
    "COALESCE("
    "SIPARISTARIHI_Tarih, "
    "TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL(SIPARISTARIHI,'') AS NVARCHAR(50)))), ''), 104), "
    "TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL(SIPARISTARIHI,'') AS NVARCHAR(50)))), ''), 120)"
    ")"
)
ONAY_VALUE_EXPR = "UPPER(LTRIM(RTRIM(CAST(ISNULL(ONAY,'') AS NVARCHAR(50)))))"
ONAY_DATE_EXPR = (
    "CASE WHEN COALESCE("
    "CASE WHEN TRY_CONVERT(DATE, ONAY_DT) = '1900-01-01' THEN NULL ELSE ONAY_DT END, "
    "CASE WHEN TRY_CONVERT(DATE, TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL(ONAYTARIHI,'') AS NVARCHAR(50)))), ''), 104)) = '1900-01-01' THEN NULL ELSE TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL(ONAYTARIHI,'') AS NVARCHAR(50)))), ''), 104) END, "
    "CASE WHEN TRY_CONVERT(DATE, TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL(ONAYTARIHI,'') AS NVARCHAR(50)))), ''), 120)) = '1900-01-01' THEN NULL ELSE TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL(ONAYTARIHI,'') AS NVARCHAR(50)))), ''), 120) END"
    ") < '1900-01-02' THEN NULL ELSE COALESCE("
    "CASE WHEN TRY_CONVERT(DATE, ONAY_DT) = '1900-01-01' THEN NULL ELSE ONAY_DT END, "
    "CASE WHEN TRY_CONVERT(DATE, TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL(ONAYTARIHI,'') AS NVARCHAR(50)))), ''), 104)) = '1900-01-01' THEN NULL ELSE TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL(ONAYTARIHI,'') AS NVARCHAR(50)))), ''), 104) END, "
    "CASE WHEN TRY_CONVERT(DATE, TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL(ONAYTARIHI,'') AS NVARCHAR(50)))), ''), 120)) = '1900-01-01' THEN NULL ELSE TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL(ONAYTARIHI,'') AS NVARCHAR(50)))), ''), 120) END"
    ") END"
)
ONAY_VAR_EXPR = (
    "("
    f"{ONAY_VALUE_EXPR} IN ('ONAYLANDI', 'TAMAM', 'ONAY', '1', 'EVET') "
    f"OR {ONAY_DATE_EXPR} IS NOT NULL"
    ")"
)
ONAY_EFFECTIVE_DATE_EXPR = (
    "COALESCE("
    f"{ONAY_DATE_EXPR}, "
    f"CASE WHEN {ONAY_VALUE_EXPR} IN ('ONAYLANDI', 'TAMAM', 'ONAY', '1', 'EVET') "
    f"THEN {SIPARIS_TARIH_EXPR} END"
    ")"
)
S_ONAY_VALUE_EXPR = "UPPER(LTRIM(RTRIM(CAST(ISNULL(s.ONAY,'') AS NVARCHAR(50)))))"
S_ONAY_DATE_EXPR = (
    "CASE WHEN COALESCE("
    "CASE WHEN TRY_CONVERT(DATE, s.ONAY_DT) = '1900-01-01' THEN NULL ELSE s.ONAY_DT END, "
    "CASE WHEN TRY_CONVERT(DATE, TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL(s.ONAYTARIHI,'') AS NVARCHAR(50)))), ''), 104)) = '1900-01-01' THEN NULL ELSE TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL(s.ONAYTARIHI,'') AS NVARCHAR(50)))), ''), 104) END, "
    "CASE WHEN TRY_CONVERT(DATE, TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL(s.ONAYTARIHI,'') AS NVARCHAR(50)))), ''), 120)) = '1900-01-01' THEN NULL ELSE TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL(s.ONAYTARIHI,'') AS NVARCHAR(50)))), ''), 120) END"
    ") < '1900-01-02' THEN NULL ELSE COALESCE("
    "CASE WHEN TRY_CONVERT(DATE, s.ONAY_DT) = '1900-01-01' THEN NULL ELSE s.ONAY_DT END, "
    "CASE WHEN TRY_CONVERT(DATE, TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL(s.ONAYTARIHI,'') AS NVARCHAR(50)))), ''), 104)) = '1900-01-01' THEN NULL ELSE TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL(s.ONAYTARIHI,'') AS NVARCHAR(50)))), ''), 104) END, "
    "CASE WHEN TRY_CONVERT(DATE, TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL(s.ONAYTARIHI,'') AS NVARCHAR(50)))), ''), 120)) = '1900-01-01' THEN NULL ELSE TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL(s.ONAYTARIHI,'') AS NVARCHAR(50)))), ''), 120) END"
    ") END"
)
S_ONAY_VAR_EXPR = (
    "("
    f"{S_ONAY_VALUE_EXPR} IN ('ONAYLANDI', 'TAMAM', 'ONAY', '1', 'EVET') "
    f"OR {S_ONAY_DATE_EXPR} IS NOT NULL"
    ")"
)


def _sql_name(name: str, alias: str = "") -> str:
    return f"{alias}.{name}" if alias else name


def _quote_col(name: str, alias: str = "") -> str:
    safe = str(name or "").strip().replace("]", "]]")
    quoted = f"[{safe}]"
    return f"{alias}.{quoted}" if alias else quoted


def _looks_datetime_col(name: str) -> bool:
    upper = str(name or "").upper()
    return upper.endswith("_TARIH") or upper.endswith("_TARIHI") or upper.endswith("_DT") or upper.endswith("DT")


def _find_column_case(columns: set[str], name: str) -> str | None:
    target = str(name or "").upper()
    for col in columns or set():
        if str(col).upper() == target:
            return str(col)
    return None


def _build_datetime_expr_from_columns(columns: set[str], candidates: tuple[str, ...], alias: str = "") -> str:
    existing = [_find_column_case(columns, c) for c in candidates]
    existing = [c for c in existing if c]
    if not existing:
        return "NULL"

    parts = []
    for col in existing:
        ref = _sql_name(col, alias)
        if _looks_datetime_col(col):
            parts.append(ref)
        parts.append(
            "TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL("
            + ref
            + ", '') AS NVARCHAR(50)))), ''), 104)"
        )
        parts.append(
            "TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL("
            + ref
            + ", '') AS NVARCHAR(50)))), ''), 120)"
        )

    deduped = []
    seen = set()
    for part in parts:
        if part in seen:
            continue
        seen.add(part)
        deduped.append(part)
    return deduped[0] if len(deduped) == 1 else f"COALESCE({', '.join(deduped)})"


def _nullify_fake_date_expr(expr: str) -> str:
    return (
        "(CASE "
        f"WHEN {expr} IS NULL THEN NULL "
        f"WHEN TRY_CONVERT(DATE, {expr}) = '1900-01-01' THEN NULL "
        f"WHEN {expr} < '1900-01-02' THEN NULL "
        f"ELSE {expr} END)"
    )


def _build_text_expr_from_columns(columns: set[str], candidates: tuple[str, ...], alias: str = "") -> str:
    existing = [_find_column_case(columns, c) for c in candidates]
    existing = [c for c in existing if c]
    if not existing:
        return "CAST('' AS NVARCHAR(50))"
    refs = [_sql_name(c, alias) for c in existing]
    return refs[0] if len(refs) == 1 else f"COALESCE({', '.join(refs)})"


def _build_numeric_expr_from_columns(columns: set[str], candidates: tuple[str, ...], alias: str = "") -> str:
    existing = [_find_column_case(columns, c) for c in candidates]
    existing = [c for c in existing if c]
    if not existing:
        return "0"

    parts = []
    for col in existing:
        ref = _sql_name(col, alias)
        parts.append(f"TRY_CONVERT(DECIMAL(18, 4), {ref})")
        parts.append(
            "TRY_CONVERT(DECIMAL(18, 4), NULLIF(LTRIM(RTRIM(CAST("
            + ref
            + " AS NVARCHAR(50)))), ''))"
        )

    deduped = []
    seen = set()
    for part in parts:
        if part in seen:
            continue
        seen.add(part)
        deduped.append(part)
    return f"COALESCE({', '.join(deduped)}, 0)"


class FormManager:
    """
    Aynı anda tek ana form açık kalsın.
    tk.Frame tabanlı formlar otomatik olarak tam ekran bir Toplevel içine embed edilir.
    """

    _FORM_TITLE_KEYS = {
        "cnc":           "form.title.cnc",
        "etiket":        "form.title.etiket",
        "membran":       "form.title.membran",
        "paketleme":     "form.title.paketleme",
        "siparis_takip": "form.title.siparis_takip",
    }

    def __init__(self, root, db_manager, on_all_closed=None, on_form_opened=None):
        self.root          = root
        self.db_manager    = db_manager
        self.active_forms: dict = {}
        self.on_all_closed = on_all_closed
        self.on_form_opened = on_form_opened
        logger.debug("FormManager başlatıldı")

    def _after_form_closed(self):
        any_open = any(
            w is not None and w.winfo_exists()
            for w in self.active_forms.values()
            if w is not None
        )
        if not any_open:
            # Yeni form açılırken eski form kapanınca root'u öne alma.
            # Aksi halde RDP/CNC ekranlarda dashboard açılışında kısa beyaz/siyah flash oluşuyor.
            if getattr(self, "_suppress_root_focus_once", False):
                # Yeni form açılıyorken ana pencereyi deiconify/lift yapma; flash'ın ana sebebi buydu.
                return
            try:
                self.root.lift()
                self.root.focus_force()
            except Exception as e:
                logger.debug("Root lift/focus hatası: %s", e)
            if self.on_all_closed:
                try:
                    self.on_all_closed()
                except Exception as e:
                    logger.debug("on_all_closed callback hatası: %s", e)

    def close_all_forms(self, except_form=None, suppress_root_focus=False):
        old_suppress = bool(getattr(self, "_suppress_root_focus_once", False))
        self._suppress_root_focus_once = bool(suppress_root_focus) or old_suppress
        try:
            for name, win in list(self.active_forms.items()):
                if name == except_form or not win:
                    continue
                try:
                    if win.winfo_exists():
                        close_handler = getattr(win, "on_closing", None)
                        if callable(close_handler):
                            close_handler()
                        else:
                            win.destroy()
                except Exception as e:
                    logger.debug("Form kapatma hatası: %s", e)
                self.active_forms[name] = None
        finally:
            self._suppress_root_focus_once = old_suppress

    def _notify_form_opened(self, form_name, form, reused=False):
        callback = getattr(self, "on_form_opened", None)
        if not callable(callback):
            return
        try:
            callback(form_name, form, reused=reused)
        except Exception as e:
            logger.debug("Form açılış bildirimi hatası: %s", e)

    def _make_zoomed(self, win):
        win.resizable(True, True)
        try:
            win.state("zoomed")
        except Exception as e:
            logger.debug("Zoomed state hatası: %s", e)
            try:
                win.geometry(
                    f"{self.root.winfo_screenwidth()}x"
                    f"{self.root.winfo_screenheight()}+0+0"
                )
            except Exception as e:
                logger.debug("Geometry ayarlama hatası: %s", e)

    def _show_form_no_flash(self, win, focus=True):
        """Form tamamen kurulduktan sonra tek seferde göster.

        Hafif tutulur: gereksiz tekrar zoom / yoğun redraw yapmaz.
        Böylece hem flash azalır hem de açılış süresi uzamaz.
        """
        try:
            apply_modeks_window_icon(win, force=True)
        except Exception:
            pass
        try:
            win.update_idletasks()
        except Exception:
            pass
        try:
            win.deiconify()
        except Exception:
            pass
        try:
            win.lift()
        except Exception:
            pass
        try:
            if focus:
                win.focus_force()
            else:
                win.focus()
        except Exception:
            try:
                win.focus()
            except Exception:
                pass

    def open_form(self, form_name, form_class, *args, **kwargs):
        start_perf = time.perf_counter()
        form_class_name = getattr(form_class, "__name__", "")
        form_mode = "unknown"
        # Yeni form açarken eski form kapanınca ana pencereyi araya sokma; bu flash yapıyordu.
        self.close_all_forms(except_form=form_name, suppress_root_focus=True)

        try:
            import inspect as _inspect

            bases = [c.__name__ for c in _inspect.getmro(form_class)]
            is_frame = (
                "Frame" in bases
                and "Toplevel" not in bases
                and "Tk" not in bases
            )

            if is_frame:
                form_mode = "frame"
                win = tk.Toplevel(self.root)
                try:
                    apply_modeks_window_icon(win, force=True)
                except Exception:
                    pass
                try:
                    win.withdraw()
                except Exception:
                    pass
                win._mds_skip_brand_header = True
                win.title(
                    tr(
                        self._FORM_TITLE_KEYS.get(form_name, ""),
                        default=getattr(form_class, "__name__", form_name),
                    )
                )
                self._make_zoomed(win)

                # Formun kendi kapat butonu varsa pencereye işaret koy
                if getattr(form_class, "_mds_has_own_close", False):
                    win._mds_has_own_close = True

                def _on_close(_n=form_name):
                    self.active_forms[_n] = None
                    logger.info("Frame form kapandı: %s", _n)
                    try:
                        win.destroy()
                    except Exception as e:
                        logger.debug("Frame form destroy hatası: %s", e)
                    self._after_form_closed()

                sig = _inspect.signature(form_class.__init__)
                if "on_logout" in sig.parameters:
                    kwargs.setdefault("on_logout", _on_close)

                frame = form_class(win, self.db_manager, *args, **kwargs)
                try:
                    _mds_install_form_bottleneck_warning(win, self.db_manager, form_name)
                except Exception:
                    pass
                frame.pack(fill="both", expand=True)
                try:
                    ensure_modeks_brand_header(frame)
                except Exception:
                    pass

                _has_own_close = (
                    "on_logout" in sig.parameters
                    or getattr(form_class, "_mds_has_own_close", False)
                )

                # Formun kendi kapat butonu YOKSA pencereye ekle
                if not _has_own_close:
                    try:
                        ensure_window_close_button(win, close_cmd=_on_close)
                    except Exception:
                        pass
                try:
                    enhance_form_loading_feedback(frame)
                except Exception:
                    pass
                self.active_forms[form_name] = win
                win.protocol("WM_DELETE_WINDOW", _on_close)
                self._show_form_no_flash(win, focus=True)
                elapsed_ms = (time.perf_counter() - start_perf) * 1000.0
                record_form_event("open", form_name, form_class_name, form_mode, elapsed_ms, status="ok")
                install_form_idle_probes(win, form_name, form_class_name, form_mode, start_perf)
                logger.debug("✓ Frame form embed edildi: %s", form_name)
                self._notify_form_opened(form_name, frame, reused=False)
                return frame

            existing = self.active_forms.get(form_name)
            if existing:
                try:
                    if existing.winfo_exists():
                        self._show_form_no_flash(existing, focus=True)
                        elapsed_ms = (time.perf_counter() - start_perf) * 1000.0
                        record_form_event("open", form_name, form_class_name, form_mode, elapsed_ms, status="reuse", note="already_open")
                        install_form_idle_probes(existing, form_name, form_class_name, form_mode, start_perf)
                        self._notify_form_opened(form_name, existing, reused=True)
                        return existing
                except Exception as e:
                    logger.debug("Mevcut form lift/focus hatası: %s", e)

            form_mode = "toplevel"
            form = form_class(self.root, self.db_manager, *args, **kwargs)
            try:
                apply_modeks_window_icon(form, force=True)
            except Exception:
                pass
            try:
                _mds_install_form_bottleneck_warning(form, self.db_manager, form_name)
            except Exception:
                pass
            try:
                ensure_window_close_button(form)
            except Exception:
                pass
            try:
                enhance_form_loading_feedback(form)
            except Exception:
                pass
            self.active_forms[form_name] = form

            try:
                old_destroy = form.destroy

                def wrapped_destroy():
                    try:
                        old_destroy()
                    finally:
                        self.active_forms[form_name] = None
                        logger.debug("Form kapandı: %s", form_name)
                        self._after_form_closed()

                form.destroy = wrapped_destroy
            except Exception as e:
                logger.debug("Destroy sarmalama hatası: %s", e)

            self._show_form_no_flash(form, focus=True)
            elapsed_ms = (time.perf_counter() - start_perf) * 1000.0
            record_form_event("open", form_name, form_class_name, form_mode, elapsed_ms, status="ok")
            install_form_idle_probes(form, form_name, form_class_name, form_mode, start_perf)
            logger.debug("✓ Form açıldı: %s", form_name)
            self._notify_form_opened(form_name, form, reused=False)
            return form

        except Exception as e:
            elapsed_ms = (time.perf_counter() - start_perf) * 1000.0
            record_form_event("open", form_name, form_class_name, form_mode, elapsed_ms, status="error", note=str(e))
            logger.exception("Form açma hatası: %s", form_name)
            messagebox.showerror(
                tr("common.error_title", default="Hata"),
                f"{form_name} açılamadı:\n{e}",
                parent=self.root,
            )
            raise

    def get_active_form(self, form_name):
        win = self.active_forms.get(form_name)
        if win:
            try:
                if win.winfo_exists():
                    return win
            except Exception as e:
                logger.debug("winfo_exists kontrol hatası: %s", e)
        return None

    def is_form_open(self, form_name) -> bool:
        return self.get_active_form(form_name) is not None

    def close_form(self, form_name):
        win = self.active_forms.get(form_name)
        if win:
            try:
                if win.winfo_exists():
                    win.destroy()
            except Exception as e:
                logger.debug("Form destroy hatası: %s", e)
            self.active_forms[form_name] = None


class MDSCRMApp:
    BACKUP_FIREBIRD_PATH = getattr(Config, "FIREBIRD_DB_PATH", r"C:\MDSABLON_BG\VERESIYE\VERESIYEDATA.FDB") if Config else r"C:\MDSABLON_BG\VERESIYE\VERESIYEDATA.FDB"
    LOGO_ICON_PATH       = getattr(Config, "LOGO_PATH", r"C:\MDSABLON_BG\LOGO\LOGO.png") if Config else r"C:\MDSABLON_BG\LOGO\LOGO.png"
    LOGO_DISPLAY_PATH    = getattr(Config, "LOGO_PATH", r"C:\MDSABLON_BG\LOGO\LOGO.png") if Config else r"C:\MDSABLON_BG\LOGO\LOGO.png"
    REFRESH_INTERVAL     = 60_000
    AUTO_CANCEL_CHECK_INTERVAL_SEC = 600
    MAX_PARALLEL_DB_WORKERS = 4

    IDLE_TIMEOUT_MS = 30 * 60 * 1000

    def __init__(
        self,
        root: tk.Tk,
        db_manager=None,
        rol="ofis",
        kullanici="",
        ad_soyad="",
        on_logout=None,
    ):
        self.root       = root
        self.rol        = rol
        self.kullanici  = kullanici
        self.ad_soyad   = ad_soyad
        self._on_logout = on_logout
        self._yetki: set = set()

        # Tema için instance kaydet
        MDSCRMApp._instance = self

        self.root.title(self._tr("main.window_title", default="MODEKS Sipariş Yönetim Sistemi v6.0"))
        self.root.resizable(True, True)
        self.root.minsize(1100, 700)
        try:
            self.root.state("zoomed")
        except Exception:
            pass

        self.display_logo_img            = None
        self._clock_logo_cache           = {}
        self._ofis_avatar_img            = None
        self._ofis_avatar_sidebar_img    = None
        self._ofis_header_avatar_img     = None
        self._ofis_avatar_path           = ""
        self._ofis_avatar_lbl            = None
        self._ofis_header_avatar_lbl     = None
        self._admin_header_greeting_lbl  = None
        self._ofis_logo_greeting_lbl     = None
        self._ofis_user_name_lbl         = None
        self._ofis_user_role_lbl         = None
        self._sidebar_icon_cache         = {}
        self._stok_pvc_frame             = None
        self.lbl_status_bottom           = None
        self.lbl_status_firebird_bottom  = None
        self.lbl_status_sql_bottom       = None
        self.lbl_status_firebird_top     = None
        self.lbl_status_sql_top          = None
        self._dashboard_progress_bar     = None
        self._dashboard_progress_label   = None
        self._dashboard_loading_after_id = None
        self._dashboard_loading_started  = 0.0
        self._dashboard_loading_active   = False
        self._dashboard_loading_message  = ""
        self._dashboard_batch_cache      = {}
        self._dashboard_worker_running   = False
        self._dashboard_refresh_queued   = False
        self._stock_refresh_min_interval = 300.0
        self._last_stock_refresh_at      = time.monotonic()
        self._voice_assistant_panel      = None
        self._personal_assistant_panel   = None
        self._voice_context              = {"last_order": "", "last_customer": "", "last_intent": "", "last_target": ""}
        self._voice_active_form_instances = {}
        self._last_active_production_form = ""
        self._embedded_operator_form      = None
        self._spoken_form_greetings      = {}
        self._form_greeting_min_interval = 90.0
        self._ui_sound_on = True          # Ses aç/kapat toggle
        self._last_click_speak_time = 0.0 # Çift-ses önleme: son tıklama TTS zamanı
        try:
            self.root.after(1200, self._ensure_tts_dictionary_button)
            self.root.after(3000, self._ensure_tts_dictionary_button)
            self.root.after(6000, self._ensure_tts_dictionary_button)
        except Exception:
            pass
        try:
            self.root.bind("<F9>", lambda _e: self._open_tts_abbreviation_form(), add="+")
        except Exception:
            pass
        try:
            from core.assistant_memory import AssistantMemoryStore
            self._voice_memory = AssistantMemoryStore()
        except Exception:
            self._voice_memory = None

        # Sidebar toggle — hangi görünüm açılırsa açılsın başlangıç değerleri
        self._sidebar_expanded        = True
        self._sidebar_visible         = True
        self._sidebar_canvas          = None
        self._toggle_btn              = None
        self._sidebar_width_full      = 240
        self._sidebar_width_collapsed = 52
        self._current_sidebar_width   = 240
        self._animation_speed         = 20

        self._refresh_jobs = []
        self._is_closing   = False
        self._last_db_write_block_popup_at = 0.0
        self._worker_lock  = Lock()
        self._db_worker_semaphore = Semaphore(self.MAX_PARALLEL_DB_WORKERS)
        self._active_workers = 0
        self._dashboard_refresh_pending = False
        self._last_auto_cancel_check = 0.0

        self._load_logo()

        from core.db_manager       import DatabaseManager
        from core.auto_reconnect   import AutoReconnectManager
        from core.auto_backup      import AutoBackupScheduler
        from core.stock_manager    import StockManager

        if db_manager is not None:
            self.db_manager = db_manager
        try:
            global _MDS_GLOBAL_DB_MANAGER
            _MDS_GLOBAL_DB_MANAGER = db_manager
            _mds_set_tts_voice(db_manager, _mds_get_tts_voice(db_manager))
        except Exception:
            pass
        else:
            self.db_manager = DatabaseManager()
            self.db_manager.connect_all()

        self._yetki_yukle()

        self.form_manager  = FormManager(self.root, self.db_manager,
                                          on_all_closed=self._on_all_forms_closed,
                                          on_form_opened=self._on_managed_form_opened)
        self.stock_manager = StockManager(self.db_manager)

        self.reconnect_manager = AutoReconnectManager(self.db_manager, interval_seconds=60)
        self.reconnect_manager.start()

        self._install_database_write_guard()

        try:
            self.backup_scheduler = AutoBackupScheduler(
                db_manager=self.db_manager,
                firebird_path=self.BACKUP_FIREBIRD_PATH,
                backup_hour=23,
                base_backup_dir=getattr(Config, "BACKUP_FOLDER", None) if Config else None,
            )
            self.backup_scheduler.start()
        except Exception as _be:
            logger.warning("AutoBackup başlatılamadı: %s", _be)
            self.backup_scheduler = None

        self.start_date = tk.StringVar(value=date.today().replace(day=1).strftime("%d.%m.%Y"))
        self.end_date   = tk.StringVar(value=date.today().strftime("%d.%m.%Y"))
        self.card_vars  = {}
        self._date_filter_after_id = None
        self._suspend_date_auto_refresh = False

        self._create_layout()
        # FAST START: pencereyi once ac, dashboard verisini arkadan yukle
        self.root.after(1200, self._refresh_all_cards)
        self._schedule_status_update()
        self._schedule_refresh()
        if self.rol in ("admin", "ofis"):
            self._start_idle_timer()

        try:
            self._last_sound_test_id = _mds_db_read_setting(self.db_manager, "DARBOGAZ_SES_TEST_ID", "")
        except Exception:
            self._last_sound_test_id = ""
        try:
            self._last_admin_warning_id = _mds_db_read_setting(self.db_manager, "ADMIN_WARNING_ID", "")
        except Exception:
            self._last_admin_warning_id = ""
        try:
            self._last_admin_music_id = _mds_db_read_setting(self.db_manager, "ADMIN_MUSIC_ID", "")
        except Exception:
            self._last_admin_music_id = ""
        try:
            self.root.after(3500, self._poll_bottleneck_sound_test)
            self.root.after(4500, self._poll_admin_warning_message)
            self.root.after(5500, self._poll_admin_music_broadcast)
        except Exception:
            pass

        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

        try:
            from ui.copy_utils import enable_copy_all
            enable_copy_all(self.root)
        except Exception as _ce:
            logger.warning("copy_utils yüklenemedi: %s", _ce)

    def _load_logo(self):
        if not PIL_AVAILABLE:
            return
        logo_paths = [
            getattr(self, "LOGO_DISPLAY_PATH", ""),
            os.path.join(os.path.dirname(__file__), "..", "assets", "modeks_logo.png"),
            os.path.join(os.path.dirname(__file__), "..", "assets", "logo.png"),
            os.path.join(os.path.dirname(__file__), "..", "modeks_logo.png"),
            os.path.join(os.path.dirname(__file__), "..", "logo.png"),
            os.path.join(os.path.dirname(__file__), "modeks_logo.png"),
            os.path.join(os.path.dirname(__file__), "logo.png"),
            "modeks_logo.png",
            "logo.png",
        ]
        seen = set()
        for logo_path in logo_paths:
            if not logo_path or logo_path in seen or not os.path.exists(logo_path):
                continue
            seen.add(logo_path)
            try:
                img = Image.open(logo_path).convert("RGBA")
                img.thumbnail((220, 52), Image.LANCZOS)
                self.display_logo_img = ImageTk.PhotoImage(img)
                return
            except Exception:
                logger.exception("Logo yüklenemedi: %s", logo_path)

    def _get_clock_logo_image(self, max_width: int, max_height: int):
        if not PIL_AVAILABLE:
            return None
        key = (int(max_width), int(max_height))
        if key in self._clock_logo_cache:
            return self._clock_logo_cache[key]

        logo_paths = [
            getattr(self, "LOGO_DISPLAY_PATH", ""),
            getattr(self, "LOGO_ICON_PATH", ""),
            os.path.join(os.path.dirname(__file__), "..", "assets", "modeks_logo.png"),
            os.path.join(os.path.dirname(__file__), "..", "assets", "logo.png"),
            os.path.join(os.path.dirname(__file__), "..", "modeks_logo.png"),
            os.path.join(os.path.dirname(__file__), "..", "logo.png"),
            os.path.join(os.path.dirname(__file__), "modeks_logo.png"),
            os.path.join(os.path.dirname(__file__), "logo.png"),
            "modeks_logo.png",
            "logo.png",
        ]
        seen = set()
        for path in logo_paths:
            if not path or path in seen or not os.path.exists(path):
                continue
            seen.add(path)
            try:
                img = Image.open(path).convert("RGBA")
                img.thumbnail((max(20, int(max_width)), max(12, int(max_height))), Image.LANCZOS)
                self._clock_logo_cache[key] = ImageTk.PhotoImage(img)
                return self._clock_logo_cache[key]
            except Exception:
                continue

        self._clock_logo_cache[key] = None
        return None

    def _get_sidebar_user_name(self) -> str:
        return ((self.ad_soyad or "").strip() or (self.kullanici or "").strip() or "Kullanıcı")

    def _get_sidebar_user_initials(self) -> str:
        name = self._get_sidebar_user_name()
        parts = [p for p in name.split() if p]
        if len(parts) >= 2:
            return (parts[0][:1] + parts[-1][:1]).upper()
        if parts:
            return parts[0][:2].upper()
        return "??"

    def _update_sidebar_user_labels(self, role_key: Optional[str] = None):
        if self._ofis_user_name_lbl and self._ofis_user_name_lbl.winfo_exists():
            self._ofis_user_name_lbl.config(text=self._get_sidebar_user_name())
        if self._ofis_user_role_lbl and self._ofis_user_role_lbl.winfo_exists():
            self._ofis_user_role_lbl.config(text=self._role_label(role_key or self.rol))

    def _get_ofis_avatar_targets(self, base_size: int = 50):
        targets = []
        for attr_name, bg, size, image_attr in (
            ("_ofis_avatar_lbl", COLORS['sidebar_bg'], max(44, int(base_size)), "_ofis_avatar_sidebar_img"),
            ("_ofis_header_avatar_lbl", "#1a252f", 150, "_ofis_header_avatar_img"),
        ):
            label = getattr(self, attr_name, None)
            if not label:
                continue
            try:
                if label.winfo_exists():
                    targets.append((label, bg, size, image_attr))
            except Exception:
                continue
        return targets

    def _draw_sidebar_avatar_placeholder(self, size: int = 50):
        targets = self._get_ofis_avatar_targets(base_size=size)
        if not targets:
            return

        initials = self._get_sidebar_user_initials()
        for label, _bg, target_size, image_attr in targets:
            image_ref = None
            if PIL_AVAILABLE:
                try:
                    from PIL import ImageDraw, ImageFont

                    img = Image.new("RGBA", (target_size, target_size), (0, 0, 0, 0))
                    draw = ImageDraw.Draw(img)
                    corner_radius = max(14, target_size // 4)
                    border_width = max(2, target_size // 24)
                    draw.rounded_rectangle(
                        [1, 1, target_size - 2, target_size - 2],
                        radius=corner_radius,
                        fill=(26, 35, 49, 255),
                        outline=(88, 166, 255, 255),
                        width=border_width,
                    )
                    font = None
                    for fpath in (
                        "C:/Windows/Fonts/arialbd.ttf",
                        "C:/Windows/Fonts/segoeuib.ttf",
                        "C:/Windows/Fonts/arial.ttf",
                    ):
                        try:
                            font = ImageFont.truetype(fpath, max(16, target_size // 3))
                            break
                        except Exception:
                            continue
                    if font:
                        bbox = draw.textbbox((0, 0), initials, font=font)
                        tw = bbox[2] - bbox[0]
                        th = bbox[3] - bbox[1]
                        draw.text(
                            ((target_size - tw) // 2, (target_size - th) // 2 - 2),
                            initials,
                            font=font,
                            fill=(240, 246, 252, 255),
                        )
                    else:
                        draw.text((target_size // 2 - 10, target_size // 2 - 10), initials, fill=(240, 246, 252, 255))
                    image_ref = ImageTk.PhotoImage(img)
                    setattr(self, image_attr, image_ref)
                    label.config(image=image_ref, text="", bg="#1a2331",
                                 width=target_size, height=target_size)
                    continue
                except Exception:
                    pass

            setattr(self, image_attr, None)
            label.config(
                image="",
                text=initials,
                font=("Segoe UI", max(12, target_size // 3), "bold"),
                fg="white",
                bg="#1a2331",
                width=max(4, target_size // 14),
                height=max(2, target_size // 26),
            )

    def _render_sidebar_avatar(self, path: str, size: int = 50):
        if not PIL_AVAILABLE or not path or not os.path.isfile(path):
            self._draw_sidebar_avatar_placeholder(size=size)
            return
        try:
            from PIL import ImageOps, ImageDraw

            for label, bg, target_size, image_attr in self._get_ofis_avatar_targets(base_size=size):
                avatar = Image.open(path).convert("RGBA")
                avatar = ImageOps.fit(avatar, (target_size, target_size), method=Image.LANCZOS)

                mask = Image.new("L", (target_size, target_size), 0)
                mask_draw = ImageDraw.Draw(mask)
                mask_draw.rounded_rectangle(
                    [0, 0, target_size - 1, target_size - 1],
                    radius=max(14, target_size // 4),
                    fill=255,
                )
                avatar.putalpha(mask)

                framed = Image.new("RGBA", (target_size + 4, target_size + 4), (0, 0, 0, 0))
                framed.paste(avatar, (2, 2), avatar)
                border_draw = ImageDraw.Draw(framed)
                border_draw.rounded_rectangle(
                    [1, 1, target_size + 2, target_size + 2],
                    radius=max(15, target_size // 4),
                    outline=(88, 166, 255, 255),
                    width=max(2, target_size // 24),
                )

                image_ref = ImageTk.PhotoImage(framed)
                setattr(self, image_attr, image_ref)
                label.config(image=image_ref, text="", bg=bg,
                             width=target_size + 4, height=target_size + 4)
        except Exception:
            self._draw_sidebar_avatar_placeholder(size=size)

    def _load_sidebar_avatar_from_db(self):
        if not self.db_manager or not self.kullanici:
            self._draw_sidebar_avatar_placeholder()
            return

        cur = None
        try:
            conn = self.db_manager.get_sql_conn()
            cur = conn.cursor()
            try:
                self.db_manager.configure_cursor_timeout(cur)
            except Exception:
                pass

            cur.execute(
                "SELECT COUNT(*) FROM INFORMATION_SCHEMA.COLUMNS "
                "WHERE TABLE_NAME='KULLANICILAR' AND COLUMN_NAME='PROFIL_RESIM_YOLU'"
            )
            exists_row = cur.fetchone()
            if not exists_row or not exists_row[0]:
                self._draw_sidebar_avatar_placeholder()
                self._update_sidebar_user_labels()
                return

            cur.execute(
                "SELECT ISNULL(PROFIL_RESIM_YOLU,''), ISNULL(AD_SOYAD,''), ISNULL(ROL,'') "
                "FROM KULLANICILAR WHERE KULLANICI=?",
                (self.kullanici,),
            )
            row = cur.fetchone()
            if not row:
                self._draw_sidebar_avatar_placeholder()
                self._update_sidebar_user_labels()
                return

            path = str(row[0] or "").strip()
            name = str(row[1] or "").strip()
            role_key = str(row[2] or "").strip() or self.rol

            if name and not (self.ad_soyad or "").strip():
                self.ad_soyad = name
            self._update_sidebar_user_labels(role_key=role_key)

            if path and os.path.isfile(path):
                self._ofis_avatar_path = path
                self._render_sidebar_avatar(path)
            else:
                self._ofis_avatar_path = ""
                self._draw_sidebar_avatar_placeholder()
        except Exception as e:
            logger.debug("Sidebar avatar yükleme hatası: %s", e)
            self._draw_sidebar_avatar_placeholder()
            self._update_sidebar_user_labels()
        finally:
            if cur:
                try:
                    cur.close()
                except Exception:
                    pass

    def _tr(self, key: str, default: Optional[str] = None, **kwargs):
        return tr(key, default=default, **kwargs)

    def _role_label(self, role_key: str) -> str:
        return role_label(role_key)

    def _get_greeting_period(self, now=None) -> str:
        now = now or datetime.now()
        hour = now.hour
        if 5 <= hour < 12:
            return "morning"
        if 12 <= hour < 18:
            return "afternoon"
        if 18 <= hour < 23:
            return "evening"
        return "night"

    def _format_greeting_name(self, value: str) -> str:
        raw = str(value or "").strip()
        if not raw:
            return "Kullanıcı"
        cleaned = " ".join(raw.replace("_", " ").replace(".", " ").replace("-", " ").split())
        if not cleaned:
            return "Kullanıcı"
        if any(sep in raw for sep in "_.-") or cleaned.islower() or cleaned.isupper():
            return cleaned.title()
        return cleaned

    def _get_personal_greeting(self, now=None) -> str:
        name = self._format_greeting_name(self.ad_soyad or self.kullanici)
        period = self._get_greeting_period(now)
        return self._tr(
            f"common.personal_greeting_{period}",
            default=f"Hoş geldiniz, {name}",
            name=name,
        )

    def _form_greeting_voice_enabled(self) -> bool:
        """Form/panel açılışlarında selamlama sesini kapalı tut."""
        return False

    def _form_greeting_voice_prefix(self) -> str:
        return str(
            os.environ.get(
                "MDS_FORM_GREETING_PREFIX",
                "",
            )
            or ""
        ).strip()

    def _extract_form_greeting_text(self, widget=None) -> str:
        for candidate in (
            getattr(widget, "_greeting_lbl", None) if widget is not None else None,
            getattr(self, "_admin_header_greeting_lbl", None),
            getattr(self, "_ofis_hdr_greeting_lbl", None),
            getattr(self, "_ofis_logo_greeting_lbl", None),
        ):
            if candidate is None:
                continue
            try:
                if candidate.winfo_exists():
                    text = str(candidate.cget("text") or "").strip()
                    if text:
                        return " ".join(text.split())
            except Exception:
                pass

        def _walk(parent, depth=0):
            if parent is None or depth > 4:
                return ""
            try:
                children = parent.winfo_children()
            except Exception:
                return ""
            for child in children:
                label = getattr(child, "_greeting_lbl", None)
                if label is not None:
                    try:
                        text = str(label.cget("text") or "").strip()
                        if text:
                            return " ".join(text.split())
                    except Exception:
                        pass
                found = _walk(child, depth + 1)
                if found:
                    return found
            return ""

        found_text = _walk(widget)
        if found_text:
            return found_text
        return self._get_personal_greeting()

    def _speak_form_greeting(self, form_key: str = "main", text: str = "", delay_ms: int = 650):
        if not getattr(self, "_ui_sound_on", True):
            return
        if not self._form_greeting_voice_enabled():
            return
        greeting = " ".join(str(text or self._get_personal_greeting()).split())
        if not greeting:
            return
        prefix = " ".join(self._form_greeting_voice_prefix().split())
        speech_text = f"{prefix} {greeting}".strip() if prefix else greeting

        key = str(form_key or "main").strip() or "main"
        now = time.monotonic()
        last_at = float(self._spoken_form_greetings.get(key, 0.0) or 0.0)
        if now - last_at < self._form_greeting_min_interval:
            return
        self._spoken_form_greetings[key] = now

        def _run():
            try:
                if self._form_greeting_voice_enabled():
                    _mds_speak_text_turkish(speech_text, beep=False, stop_music=False, blocking=False)
            except Exception as exc:
                logger.debug("Form selamlama sesi okunamadı: %s", exc)

        try:
            self.root.after(max(0, int(delay_ms)), _run)
        except Exception:
            _run()

    _FORM_SPEAK_NAMES = {
        "siparis": "Sipariş Formu",
        "siparis_takip": "Sipariş Takip",
        "siparis_ozeti": "Sipariş Özeti",
        "teslime_hazir": "Teslime Hazır",
        "stok_takip": "Stok Takip",
        "cnc": "si en si kesim formu",
        "etiket": "Etiket Palet",
        "membran": "Membran",
        "paketleme": "Paketleme",
        "ayar": "Ayarlar",
        "model_renk": "Model ve Renk",
        "kullanicilar": "Kullanıcılar",
        "yetki_yonetimi": "Yetki Yönetimi",
        "gunluk_rapor": "Günlük Rapor",
        "backup_take": "Yedek Al",
        "backup_restore": "Yedek Yükle",
        "istatistik_dashboard": "İstatistik Dashboard",
        "smart_dashboard": "Smart Dashboard",
        "unified_dashboard": "Birleşik Dashboard",
        "grafik_dashboard": "Grafik Dashboard",
        "paket_rapor": "Paket Raporu",
        "dashboard_perf": "Performans Monitör",
        "admin_stage_reset": "Aşama Sıfırla",
    }

    # Tıklama seslendirme ayarları
    _SPEAK_SKIP_TYPES = None
    _CLICK_SPEAK_SKIP_TYPES = None

    @staticmethod
    def _clean_speak(text: str) -> str:
        """Emoji/kontrol karakterlerini temizler; kısaltmaları TTS için okunur hale getirir."""
        try:
            text = _mds_expand_tts_abbreviations(text)
        except Exception:
            pass

        out = []
        for c in str(text or ""):
            if c.isalnum() or c in " .,/-:;()%":
                out.append(c)
            elif c.isspace():
                out.append(" ")
            else:
                out.append(" ")
        clean = " ".join("".join(out).split())
        return clean if len(clean) >= 2 else ""

    # Okunmayacak Treeview sütun başlıkları / boş değerler
    _TV_SKIP_HEADS = {"#", "no", "id", "sn", ""}
    _TV_SKIP_VALS = {"", "-", "—", "–", "0", "0,00", "0.00", "false", "hayır", "yok", "none", "null"}

    @classmethod
    def _treeview_row_text(cls, tree, event_y: int) -> str:
        """Tıklanan Treeview satırının tüm anlamlı sütunlarını okur."""
        try:
            row_id = tree.identify_row(event_y)
            if not row_id:
                return ""

            values = tree.item(row_id, "values")
            if not values:
                # Bazı treeviewlerde ana metin #0 alanındadır
                main_text = str(tree.item(row_id, "text") or "").strip()
                return cls._clean_speak(main_text)

            cols = list(tree["columns"])
            headings = []
            for col in cols:
                try:
                    headings.append(str(tree.heading(col, "text") or col))
                except Exception:
                    headings.append(str(col))

            parts = []
            for head, val in zip(headings, values):
                v = str(val or "").strip()
                if not v or v.lower() in cls._TV_SKIP_VALS:
                    continue

                h = str(head or "").strip()
                h_low = h.lower()
                if h_low in cls._TV_SKIP_HEADS:
                    parts.append(v)
                else:
                    parts.append(f"{h}: {v}")

            # #0 ana metin varsa başa ekle
            try:
                main_text = str(tree.item(row_id, "text") or "").strip()
                if main_text and main_text.lower() not in cls._TV_SKIP_VALS:
                    parts.insert(0, main_text)
            except Exception:
                pass

            return cls._clean_speak(", ".join(parts))
        except Exception:
            return ""

    @classmethod
    def _nearby_label_text(cls, w) -> str:
        """Entry/Combobox gibi alanlar için yanındaki/üstündeki label metnini bulur."""
        try:
            parent = w.nametowidget(w.winfo_parent())
        except Exception:
            parent = None

        # Grid yerleşiminde aynı satırdaki sol label en doğru sonuçtur.
        try:
            info = w.grid_info()
            if parent is not None and info:
                row = int(info.get("row", 0))
                col = int(info.get("column", 0))
                best = ""
                for child in parent.winfo_children():
                    if child is w:
                        continue
                    try:
                        cinfo = child.grid_info()
                        if not cinfo:
                            continue
                        crow = int(cinfo.get("row", -1))
                        ccol = int(cinfo.get("column", -1))
                        if crow == row and ccol <= col:
                            txt = cls._widget_text(child)
                            if txt:
                                best = txt
                    except Exception:
                        pass
                if best:
                    return best
        except Exception:
            pass

        # Pack/place yapılarda yakın parent içindeki ilk anlamlı label.
        try:
            if parent is not None:
                for child in parent.winfo_children():
                    if child is w:
                        continue
                    txt = cls._widget_text(child)
                    if txt:
                        return txt
        except Exception:
            pass

        # Bir üst parent'a çıkıp başlık arayalım.
        try:
            if parent is not None:
                grand = parent.nametowidget(parent.winfo_parent())
                for child in grand.winfo_children():
                    txt = cls._widget_text(child)
                    if txt:
                        return txt
        except Exception:
            pass

        return ""

    @classmethod
    def _entry_like_text(cls, w) -> str:
        """Giriş kutusu / combobox / text alanının adını ve değerini okur."""
        try:
            label = cls._nearby_label_text(w)
        except Exception:
            label = ""

        value = ""
        try:
            value = str(w.get() or "").strip()
        except Exception:
            try:
                value = str(w.get("1.0", "end-1c") or "").strip()
            except Exception:
                value = ""

        if len(value) > 220:
            value = value[:220] + "..."

        label = cls._clean_speak(label)
        value = cls._clean_speak(value)

        if label and value:
            return f"{label}: {value}"
        if label:
            return f"{label} alanı"
        if value:
            return value
        return ""

    @classmethod
    def _widget_text(cls, w) -> str:
        """Tek widget'tan okunacak metni üretir."""
        import tkinter as _tk
        import tkinter.ttk as _ttk

        try:
            if isinstance(w, _ttk.Treeview):
                return ""

            if isinstance(w, _ttk.Notebook):
                idx = w.index("current")
                return cls._clean_speak(w.tab(idx, "text") or "")

            if isinstance(w, (_tk.Entry, _ttk.Entry, _ttk.Combobox, _tk.Text, _tk.Spinbox, _ttk.Spinbox)):
                return cls._entry_like_text(w)

            if isinstance(w, (_tk.Button, _ttk.Button, _tk.Checkbutton, _ttk.Checkbutton, _tk.Radiobutton, _ttk.Radiobutton)):
                raw = str(w.cget("text") or "").strip()
                return cls._clean_speak(raw)

            if isinstance(w, (_tk.LabelFrame, _ttk.LabelFrame)):
                raw = str(w.cget("text") or "").strip()
                return cls._clean_speak(raw)

            raw = ""
            try:
                raw = str(w.cget("text") or "").strip()
            except Exception:
                raw = ""

            return cls._clean_speak(raw)
        except Exception:
            return ""

    @classmethod
    def _extract_click_text(cls, w, depth: int = 0) -> str:
        """Tıklanan widget / çocukları / parent başlığı üzerinden okunacak metni bulur."""
        import tkinter as _tk
        import tkinter.ttk as _ttk

        if w is None or depth > 5:
            return ""

        try:
            # Scrollbar gibi alanları okumayalım.
            if isinstance(w, (_tk.Scrollbar, _ttk.Scrollbar)):
                return ""

            text = cls._widget_text(w)
            if text:
                return text

            # Çocuklarda ara: kart/frame üzerine tıklanınca içindeki başlığı okusun.
            try:
                children = list(w.winfo_children())
            except Exception:
                children = []

            for child in children:
                if isinstance(child, (_tk.Scrollbar, _ttk.Scrollbar)):
                    continue
                t = cls._widget_text(child)
                if t:
                    return t

            # Çocukların çocuklarında da kısa bir arama yap.
            for child in children:
                try:
                    for sub in child.winfo_children():
                        t = cls._widget_text(sub)
                        if t:
                            return t
                except Exception:
                    pass

            # Ebeveyne çık.
            try:
                parent = w.nametowidget(w.winfo_parent())
                if parent and parent is not w:
                    return cls._extract_click_text(parent, depth + 1)
            except Exception:
                pass
        except Exception:
            pass

        return ""

    @classmethod
    def _click_speak_skip_types(cls):
        """Gerçekten okunmayacak widgetlar."""
        if cls._CLICK_SPEAK_SKIP_TYPES is None:
            import tkinter as _tk
            import tkinter.ttk as _ttk
            cls._CLICK_SPEAK_SKIP_TYPES = (
                _tk.Scrollbar,
                _ttk.Scrollbar,
            )
        return cls._CLICK_SPEAK_SKIP_TYPES

    _CLICK_SPEAK_MIN_INTERVAL = 0.45  # hızlı tıklamada boğmasın ama her alanı okuyabilsin

    def _on_click_speak(self, event):
        """Mouse ile tıklanan alanı seslendirir."""
        try:
            if not getattr(self, "_ui_sound_on", True):
                return

            import tkinter.ttk as _ttk
            w = event.widget

            if isinstance(w, self._click_speak_skip_types()):
                return

            now = time.monotonic()

            # Çok sık tıklama önlemi
            if now - getattr(self, "_last_click_speak_time", 0.0) < self._CLICK_SPEAK_MIN_INTERVAL:
                return

            if isinstance(w, _ttk.Treeview):
                text = self._treeview_row_text(w, event.y)
            else:
                text = self._extract_click_text(w)

            try:
                text = self._clean_speak(_mds_expand_tts_abbreviations(text))
            except Exception:
                text = self._clean_speak(text)
            if not text:
                return

            # Aynı metni arka arkaya sürekli tekrar etmesin.
            last_text = getattr(self, "_last_click_speak_text", "")
            last_text_at = float(getattr(self, "_last_click_speak_text_at", 0.0) or 0.0)
            if text == last_text and now - last_text_at < 1.0:
                return

            self._last_click_speak_time = now
            self._last_click_speak_text = text
            self._last_click_speak_text_at = now

            try:
                text = _mds_expand_tts_abbreviations(text)
            except Exception:
                pass
            _mds_speak_text_turkish(text, beep=False, stop_music=False, blocking=False)
        except Exception:
            pass

    def _toggle_ui_sound(self):
        self._ui_sound_on = not getattr(self, "_ui_sound_on", True)
        on = self._ui_sound_on
        btn = getattr(self, "_ui_sound_btn", None)
        if btn:
            try:
                btn.config(
                    text="🔊 Ses Açık" if on else "🔇 Ses Kapalı",
                    bg="#0f766e" if on else "#475569",
                    activebackground="#0d9488" if on else "#334155",
                )
            except Exception:
                pass

    # form_name → (sipariş/kapak_key, m2_key)  — card_vars'ta gerçekten var olan anahtarlar
    _FORM_STAT_KEYS = {
        "cnc":        ("cnc_kesilen_adet",   "cnc_bekleyen_m2"),
        "etiket":     ("etk_yapilan_adet",   "etk_bekleyen_m2"),
        "membran":    ("mem_yapilan_adet",   "mem_bekleyen_m2"),
        "paketleme":  (None,                 "pkt_kargo_bekleyen_m2"),
    }
    _FORM_STAT_GENERAL = ("onay_tum_kapak", "onay_tum_m2")

    def _opening_stat_voice_enabled(self) -> bool:
        """Açılışlarda m²/adet toplamlarını seslendirme."""
        return False

    def _build_stat_speech(self, form_name: str) -> str:
        """card_vars'tan bekleyen iş + m² okur. Veri henüz 0 ise boş döner."""
        try:
            if str(form_name or "").strip().lower() in self._PRODUCTION_ROLES:
                # Üretim formu açıkken açılış sesi dashboard kartlarından değil,
                # doğrudan o formun üst alanlarından okunmalı.
                return self._voice_form_card_summary(form_name)

            cvars = getattr(self, "card_vars", {})
            if not cvars:
                return ""

            keys = self._FORM_STAT_KEYS.get(str(form_name))
            if keys is None:
                adet_key, m2_key = self._FORM_STAT_GENERAL
            else:
                adet_key, m2_key = keys

            def _val(k):
                if not k or k not in cvars:
                    return ""
                return str(cvars[k].get() or "").strip()

            adet = _val(adet_key)
            m2   = _val(m2_key)

            # Sıfır / boş değerleri atla
            _zero = {"0", "0,00", "0.00", "0 m²", "0 m", ""}
            parts = []
            if adet and adet not in _zero:
                parts.append(f"{adet} sipariş")
            if m2 and m2 not in _zero:
                # "84,68 m²" → "84,68 metre kare" (TTS m² simgesini okumaz)
                m2_clean = m2.replace("m²", "").replace("m2", "").strip()
                if m2_clean:
                    parts.append(f"{m2_clean} metre kare")
            return ", ".join(parts)
        except Exception:
            return ""

    def _on_managed_form_opened(self, form_name, form, reused=False):
        if str(form_name or "") in self._PRODUCTION_ROLES:
            self._voice_set_active_production_form(str(form_name or ""), form)
        title = self._FORM_SPEAK_NAMES.get(str(form_name or ""), "")
        if not title:
            title = str(form_name or "").replace("_", " ").title()
        greet_delay = 450 if reused else 850
        self._speak_form_greeting(f"form:{form_name}", text=title, delay_ms=greet_delay)
        # Stat konuşması greet bittikten sonra başlamalı: greet gecikmesi + tahmini TTS süresi
        if not self._opening_stat_voice_enabled():
            return
        stat_delay = greet_delay + 2800
        stat_attempts = {"count": 0}
        def _speak_stat():
            if not getattr(self, "_ui_sound_on", True):
                return
            stat_attempts["count"] += 1
            stat = self._build_stat_speech(form_name)
            if (
                not stat
                and stat_attempts["count"] < 4
                and str(form_name or "").strip().lower() in self._PRODUCTION_ROLES
            ):
                try:
                    self.root.after(1200, _speak_stat)
                except Exception:
                    pass
                return
            if stat:
                try:
                    _mds_speak_text_turkish(stat, beep=False, stop_music=False, blocking=False)
                except Exception as exc:
                    logger.debug("Form stat sesi okunamadı: %s", exc)
        try:
            self.root.after(stat_delay, _speak_stat)
        except Exception:
            pass

    def _refresh_main_header_clock(self):
        now = datetime.now()
        date_text = format_modeks_header_center_date(now)
        time_text = now.strftime("%H:%M:%S")

        for attr_name, value in (
            ("lbl_header_date_main", date_text),
            ("lbl_header_time_main", time_text),
        ):
            label = getattr(self, attr_name, None)
            if label is None:
                continue
            try:
                if label.winfo_exists():
                    label.config(text=value)
            except Exception:
                pass

        for _glbl_attr in ("_admin_header_greeting_lbl", "_ofis_logo_greeting_lbl", "_ofis_hdr_greeting_lbl"):
            greeting_label = getattr(self, _glbl_attr, None)
            if greeting_label is not None:
                try:
                    if greeting_label.winfo_exists():
                        greeting_label.config(text=self._get_personal_greeting(now))
                except Exception:
                    pass

        try:
            self.root.after(5000, self._refresh_main_header_clock)
        except Exception:
            pass

    def _menu_label(self, key: str, default: str) -> str:
        return self._tr(key, default=default)

    def _menu_item_text(self, icon: str, key: str, default: str) -> str:
        return f"{icon}  {self._menu_label(key, default)}"

    @staticmethod
    def _hex_to_rgb(value: str) -> tuple[int, int, int]:
        raw = str(value or "#4b5563").strip().lstrip("#")
        if len(raw) == 3:
            raw = "".join(ch * 2 for ch in raw)
        if len(raw) != 6:
            return (75, 85, 99)
        try:
            return tuple(int(raw[idx:idx + 2], 16) for idx in (0, 2, 4))
        except Exception:
            return (75, 85, 99)

    @staticmethod
    def _blend_rgb(base: tuple[int, int, int], target: tuple[int, int, int], ratio: float) -> tuple[int, int, int]:
        ratio = max(0.0, min(1.0, float(ratio)))
        return tuple(
            int(base[idx] + (target[idx] - base[idx]) * ratio)
            for idx in range(3)
        )

    def _get_sidebar_icon_theme(self, key: str, kind: str = "item") -> tuple[str, str]:
        item_map = {
            "siparis_takip": ("#2563eb", "#60a5fa"),
            "yeni_siparis": ("#1d4ed8", "#38bdf8"),
            "siparis_ozet": ("#4338ca", "#818cf8"),
            "teslime_hazir": ("#0f766e", "#22c55e"),
            "stok": ("#065f46", "#10b981"),
            "cnc": ("#92400e", "#f59e0b"),
            "etiket": ("#6d28d9", "#a855f7"),
            "membran": ("#be185d", "#ec4899"),
            "paketleme": ("#047857", "#34d399"),
            "smart_dash": ("#1d4ed8", "#8b5cf6"),
            "unified_dash": ("#0ea5e9", "#22d3ee"),
            "gunluk": ("#0f766e", "#22d3ee"),
            "users": ("#4f46e5", "#60a5fa"),
            "permissions": ("#475569", "#94a3b8"),
            "settings": ("#334155", "#64748b"),
            "panel_color_price": ("#7c3aed", "#ec4899"),
            "backup_take": ("#0f766e", "#22c55e"),
            "restore_backup": ("#0ea5e9", "#14b8a6"),
            "saglik": ("#16a34a", "#86efac"),
            "stage_reset": ("#b91c1c", "#fb7185"),
            "legacy_fix": ("#9a3412", "#fb923c"),
            "orders": ("#2563eb", "#38bdf8"),
            "production": ("#b45309", "#f59e0b"),
            "management": ("#6d28d9", "#a855f7"),
        }
        group_map = {
            "orders": ("#1d4ed8", "#38bdf8"),
            "production": ("#b45309", "#f59e0b"),
            "management": ("#7c3aed", "#c084fc"),
            "reports": ("#0f766e", "#22d3ee"),
        }
        palette = group_map if kind == "group" else item_map
        return palette.get(key, ("#475569", "#94a3b8"))

    def _make_sidebar_icon(self, key: str, emoji: str, *, kind: str = "item", size: int = 30, active: bool = False):
        if not PIL_AVAILABLE:
            return None

        cache_key = (kind, key, emoji, size, active)
        cached = self._sidebar_icon_cache.get(cache_key)
        if cached is not None:
            return cached

        try:
            from PIL import Image as _I, ImageDraw as _ID, ImageFilter as _IF, ImageFont as _IFont, ImageTk as _ITk

            base_a, base_b = self._get_sidebar_icon_theme(key, kind=kind)
            top_rgb = self._hex_to_rgb(base_a)
            bottom_rgb = self._hex_to_rgb(base_b)
            if active:
                top_rgb = self._blend_rgb(top_rgb, (255, 255, 255), 0.18)
                bottom_rgb = self._blend_rgb(bottom_rgb, (255, 255, 255), 0.10)

            canvas_size = size + (12 if kind == "item" else 8)
            badge_pad = 4 if kind == "item" else 3
            badge_size = canvas_size - badge_pad * 2
            radius = 12 if kind == "item" else 10

            canvas = _I.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))

            shadow = _I.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))
            shadow_draw = _ID.Draw(shadow)
            shadow_draw.rounded_rectangle(
                (badge_pad + 1, badge_pad + 2, badge_pad + badge_size - 1, badge_pad + badge_size),
                radius=radius,
                fill=(0, 0, 0, 92 if active else 78),
            )
            shadow = shadow.filter(_IF.GaussianBlur(4 if kind == "item" else 3))
            canvas.alpha_composite(shadow)

            badge = _I.new("RGBA", (badge_size, badge_size), (0, 0, 0, 0))
            badge_draw = _ID.Draw(badge)
            for y in range(badge_size):
                ratio = y / max(1, badge_size - 1)
                row_rgb = self._blend_rgb(top_rgb, bottom_rgb, ratio)
                badge_draw.line((0, y, badge_size, y), fill=row_rgb + (255,))

            mask = _I.new("L", (badge_size, badge_size), 0)
            mask_draw = _ID.Draw(mask)
            mask_draw.rounded_rectangle((0, 0, badge_size - 1, badge_size - 1), radius=radius, fill=255)
            badge.putalpha(mask)

            gloss = _I.new("RGBA", (badge_size, badge_size), (0, 0, 0, 0))
            gloss_draw = _ID.Draw(gloss)
            gloss_draw.ellipse(
                (badge_size * 0.12, badge_size * 0.06, badge_size * 0.88, badge_size * 0.46),
                fill=(255, 255, 255, 70 if kind == "item" else 55),
            )
            badge = _I.alpha_composite(badge, gloss)

            border = _ID.Draw(badge)
            border.rounded_rectangle(
                (0, 0, badge_size - 1, badge_size - 1),
                radius=radius,
                outline=(255, 255, 255, 90 if active else 68),
                width=1,
            )

            canvas.alpha_composite(badge, (badge_pad, badge_pad))

            font_candidates = [
                r"C:\Windows\Fonts\seguiemj.ttf",
                r"C:\Windows\Fonts\segoeuiemoji.ttf",
                r"C:\Windows\Fonts\segoeui.ttf",
            ]
            font = None
            emoji_font_size = max(16, int(badge_size * (0.56 if kind == "group" else 0.60)))
            for font_path in font_candidates:
                try:
                    font = _IFont.truetype(font_path, emoji_font_size)
                    break
                except Exception:
                    continue
            if font is None:
                font = _IFont.load_default()

            draw = _ID.Draw(canvas)
            bbox = draw.textbbox((0, 0), emoji, font=font, embedded_color=True)
            text_w = bbox[2] - bbox[0]
            text_h = bbox[3] - bbox[1]
            text_x = (canvas_size - text_w) / 2 - bbox[0]
            text_y = (canvas_size - text_h) / 2 - bbox[1] - (1 if kind == "item" else 0)
            draw.text((text_x, text_y), emoji, font=font, embedded_color=True)

            photo = _ITk.PhotoImage(canvas)
            self._sidebar_icon_cache[cache_key] = photo
            return photo
        except Exception:
            logger.debug("Sidebar ikon üretilemedi: %s", key, exc_info=True)
            return None

    _PRODUCTION_ROLES = {"cnc", "etiket", "membran", "paketleme"}
    _ROLE_FORM_MAP = {
        "cnc":       ("_open_cnc",       "cnc"),
        "etiket":    ("_open_etiket",    "etiket"),
        "membran":   ("_open_membran",   "membran"),
        "paketleme": ("_open_paketleme", "paketleme"),
    }

    def _create_layout(self):
        if self.rol in self._PRODUCTION_ROLES:
            self._create_operator_view()
            return
        if self.rol == "ofis":
            self._create_ofis_view()
            return
        self._create_admin_view()

    def _create_admin_view(self):
        """Admin view - modern dashboard tasarımı"""
        self.root.configure(bg=COLORS['dark_bg'])

        # Üst bar
        top = tk.Frame(self.root, bg=COLORS['card_bg'], height=72)
        top.pack(fill="x")
        top.pack_propagate(False)

        # Logo
        logo_frame = tk.Frame(top, bg=COLORS['card_bg'])
        logo_frame.pack(side="left", padx=16, pady=(8, 6))

        if self.display_logo_img:
            tk.Label(logo_frame, image=self.display_logo_img, bg=COLORS['card_bg']).pack()
        else:
            tk.Label(logo_frame, text="MODEKS", font=("Segoe UI", 16, "bold"),
                     fg=COLORS['accent'], bg=COLORS['card_bg']).pack()

        # Başlık
        title_frame = tk.Frame(top, bg=COLORS['card_bg'])
        title_frame.pack(side="left", padx=8, pady=8)
        title_row = tk.Frame(title_frame, bg=COLORS['card_bg'])
        title_row.pack(anchor="w")
        tk.Label(title_row, text=self._tr("main.header_title", default="MODEKS SİPARİŞ YÖNETİM SİSTEMİ"),
                 font=("Segoe UI", 15, "bold"), fg=COLORS['text_primary'], bg=COLORS['card_bg']).pack(side="left")
        self._admin_header_greeting_lbl = tk.Label(
            title_row, text=self._get_personal_greeting(),
            font=("Segoe UI", 14, "bold"), fg=COLORS['accent'], bg=COLORS['card_bg'])
        self._admin_header_greeting_lbl.pack(side="left", padx=(14, 0))
        self._speak_form_greeting("main:admin", text="Yönetici Paneli")
        def _admin_stat_later():
            if not getattr(self, "_ui_sound_on", True): return
            if not self._opening_stat_voice_enabled(): return
            s = self._build_stat_speech("admin")
            if s:
                try: _mds_speak_text_turkish(s, beep=False, stop_music=False, blocking=False)
                except Exception as exc: logger.debug("Admin stat sesi okunamadı: %s", exc)
        try: self.root.after(4200, _admin_stat_later)  # greet(~650ms) + TTS(~2s) + buffer
        except Exception: pass
        tk.Label(title_frame, text=f"{self._get_sidebar_user_name()}  |  {self._role_label(self.rol)}",
                 font=("Segoe UI", 9), fg=COLORS['text_secondary'], bg=COLORS['card_bg']).pack(anchor="w")

        # Orta bağlantı sağlık bannerı
        self._conn_banner_blink_job = None
        self._conn_banner_blink_state = False
        self.conn_health_banner_host = tk.Frame(top, bg=COLORS['card_bg'])
        self.conn_health_banner_host.pack(side="left", fill="both", expand=True, padx=(28, 8), pady=10)

        self.lbl_connection_health_banner = tk.Label(
            self.conn_health_banner_host,
            text="BAĞLANTI KONTROL EDİLİYOR...",
            font=("Segoe UI", 12, "bold"),
            fg="#ffffff",
            bg="#374151",
            anchor="center",
            justify="center",
            padx=16,
            pady=8,
            relief="flat",
        )
        self.lbl_connection_health_banner.pack(fill="both", expand=True)

        # Sağ üst
        right_top = tk.Frame(top, bg=COLORS['card_bg'])
        right_top.pack(side="right", padx=16, pady=10)

        tk.Button(right_top, text=self._tr("common.logout", default="⬅  Çıkış Yap"),
                  font=("Segoe UI", 9, "bold"),
                  bg=COLORS['error'], fg="white",
                  relief="flat", padx=14, pady=6, cursor="hand2",
                  command=self._logout_button_clicked).pack(side="right", padx=(12, 0))

        tk.Frame(right_top, bg=COLORS['border'], width=1).pack(side="right", fill="y", pady=4, padx=8)

        self.lbl_status_sql_top = tk.Label(right_top, text="SQL: ...",
                                            font=("Segoe UI", 9, "bold"),
                                            fg=COLORS['warning'], bg=COLORS['card_bg'])
        self.lbl_status_sql_top.pack(side="right", padx=(0, 6))
        self.lbl_status_firebird_top = tk.Label(right_top, text="FB: ...",
                                                 font=("Segoe UI", 9, "bold"),
                                                 fg=COLORS['warning'], bg=COLORS['card_bg'])
        self.lbl_status_firebird_top.pack(side="right", padx=(0, 6))

        # Accent bar
        tk.Frame(self.root, bg=COLORS['accent'], height=2).pack(fill="x")

        # Body
        body = tk.Frame(self.root, bg=COLORS['dark_bg'])
        body.pack(fill="both", expand=True)
        self.body = body

        # Sidebar — kaydırılabilir
        self._sidebar_visible    = True
        self._sidebar_expanded   = True
        self._sidebar_width_full = 240
        self._sidebar_width_collapsed = 52
        self._current_sidebar_width   = 240
        self._animation_speed         = 20
        self._sidebar_frame = tk.Frame(body, bg=COLORS['sidebar_bg'], width=240)
        self._sidebar_frame.pack(side="left", fill="y")
        self._sidebar_frame.pack_propagate(False)

        # Scrollable sidebar içeriği
        _sb_canvas = tk.Canvas(self._sidebar_frame, bg=COLORS['sidebar_bg'],
                                highlightthickness=0, width=240)
        self._sidebar_canvas = _sb_canvas          # toggle animasyonu için
        _sb_scroll = tk.Scrollbar(self._sidebar_frame, orient="vertical",
                                   command=_sb_canvas.yview)
        _sb_canvas.configure(yscrollcommand=_sb_scroll.set)
        _sb_scroll.pack(side="right", fill="y")
        _sb_canvas.pack(side="left", fill="both", expand=True)

        _sb_inner = tk.Frame(_sb_canvas, bg=COLORS['sidebar_bg'])
        _sb_win = _sb_canvas.create_window((0, 0), window=_sb_inner, anchor="nw")

        def _sb_configure(e):
            _sb_canvas.configure(scrollregion=_sb_canvas.bbox("all"))
            _sb_canvas.itemconfig(_sb_win, width=_sb_canvas.winfo_width())
        _sb_inner.bind("<Configure>", _sb_configure)
        _sb_canvas.bind("<Configure>", lambda e: _sb_canvas.itemconfig(_sb_win, width=e.width))
        _sb_canvas.bind("<MouseWheel>", lambda e: _sb_canvas.yview_scroll(
            int(-1 * (e.delta / 120)), "units") if self._sidebar_visible else None)
        _sb_inner.bind("<MouseWheel>", lambda e: _sb_canvas.yview_scroll(
            int(-1 * (e.delta / 120)), "units") if self._sidebar_visible else None)

        self._build_sidebar(_sb_inner)

        # Content area
        self.right_content = tk.Frame(body, bg=COLORS['dark_bg'])
        self.right_content.pack(side="left", fill="both", expand=True)

        # Toolbar
        toolbar = tk.Frame(self.right_content, bg=COLORS['card_bg'], height=52)
        toolbar.pack(fill="x")
        toolbar.pack_propagate(False)

        # Tarih filtreleri
        tk.Label(toolbar, text=self._tr("common.start_date", default="Başlangıç:"), bg=COLORS['card_bg'],
                 font=("Segoe UI", 9), fg=COLORS['text_secondary']).pack(side="left", padx=(0, 4))
        self._w_bas = create_tr_date_widget(
            toolbar,
            textvariable=self.start_date,
            width=11,
            font=("Segoe UI", 9, "bold"),
            entry_bg=COLORS['input_bg'],
            entry_fg=COLORS['text_primary'],
            entry_border=COLORS['border'],
            focus_border=COLORS['accent'],
            calendar_bg=COLORS['card_bg'],
            calendar_fg=COLORS['text_primary'],
            header_bg=COLORS['accent_dim'],
            header_fg="#ffffff",
            select_bg=COLORS['accent'],
            select_fg="#ffffff",
            weekend_fg="#bfdbfe",
            other_bg=COLORS['hover_bg'],
            other_fg=COLORS['text_muted'],
            fallback_bg=COLORS['input_bg'],
            fallback_fg=COLORS['text_primary'],
            fallback_border=COLORS['border'],
        )
        self._w_bas.pack(side="left", padx=(0, 8), pady=10)
        bas_popup_btn = tk.Button(
            toolbar,
            text="📅",
            bg=COLORS['accent_dim'],
            fg="white",
            relief="flat",
            bd=0,
            padx=6,
            pady=3,
            font=("Segoe UI", 9, "bold"),
            cursor="hand2",
            activebackground=COLORS['accent'],
            activeforeground="white",
        )
        bas_popup_btn.configure(command=lambda w=self._w_bas, a=bas_popup_btn: open_date_dropdown(w, anchor_widget=a))
        bas_popup_btn.pack(side="left", padx=(0, 8), pady=10)

        tk.Label(toolbar, text=self._tr("common.end_date", default="Bitiş:"), bg=COLORS['card_bg'],
                 font=("Segoe UI", 9), fg=COLORS['text_secondary']).pack(side="left", padx=(0, 4))
        self._w_bit = create_tr_date_widget(
            toolbar,
            textvariable=self.end_date,
            width=11,
            font=("Segoe UI", 9, "bold"),
            entry_bg=COLORS['input_bg'],
            entry_fg=COLORS['text_primary'],
            entry_border=COLORS['border'],
            focus_border=COLORS['accent'],
            calendar_bg=COLORS['card_bg'],
            calendar_fg=COLORS['text_primary'],
            header_bg=COLORS['accent_dim'],
            header_fg="#ffffff",
            select_bg=COLORS['accent'],
            select_fg="#ffffff",
            weekend_fg="#bfdbfe",
            other_bg=COLORS['hover_bg'],
            other_fg=COLORS['text_muted'],
            fallback_bg=COLORS['input_bg'],
            fallback_fg=COLORS['text_primary'],
            fallback_border=COLORS['border'],
        )
        self._w_bit.pack(side="left", padx=(0, 10), pady=10)
        bit_popup_btn = tk.Button(
            toolbar,
            text="📅",
            bg=COLORS['accent_dim'],
            fg="white",
            relief="flat",
            bd=0,
            padx=6,
            pady=3,
            font=("Segoe UI", 9, "bold"),
            cursor="hand2",
            activebackground=COLORS['accent'],
            activeforeground="white",
        )
        bit_popup_btn.configure(command=lambda w=self._w_bit, a=bit_popup_btn: open_date_dropdown(w, anchor_widget=a))
        bit_popup_btn.pack(side="left", padx=(0, 10), pady=10)
        self._bind_dashboard_date_auto_refresh()

        # Filtre butonları
        BTN = dict(relief="flat", bd=0, padx=10, pady=4,
                   font=("Segoe UI", 8, "bold"), cursor="hand2")

        tk.Button(toolbar, text=self._tr("common.today", default="BUGÜN"),
                  bg="#164f2b", fg="#86efac",
                  command=lambda: self._apply_filter(date.today(), date.today()), **BTN
                  ).pack(side="left", padx=(0, 4))
        tk.Button(toolbar, text=self._tr("common.this_week", default="BU HAFTA"),
                  bg="#13455f", fg="#7dd3fc",
                  command=lambda: self._apply_filter(
                      date.today() - timedelta(days=date.today().weekday()),
                      date.today()), **BTN
                  ).pack(side="left", padx=(0, 4))
        tk.Button(toolbar, text=self._tr("common.this_month", default="BU AY"),
                  bg="#4a266a", fg="#d8b4fe",
                  command=lambda: self._apply_filter(date.today().replace(day=1), date.today()), **BTN
                  ).pack(side="left", padx=(0, 4))
        tk.Button(toolbar, text=self._tr("common.last_30_days", default="SON 30 GÜN"),
                  bg="#4d3d00", fg="#fde047",
                  command=lambda: self._apply_filter(date.today() - timedelta(days=29), date.today()), **BTN
                  ).pack(side="left", padx=(0, 6))

        # Yenile butonu
        tk.Button(toolbar, text=self._tr("common.refresh", default="🔄 Yenile"),
                  command=self._refresh_all_cards,
                  bg=COLORS['accent'], fg="white", relief="flat", padx=14, pady=6,
                  font=("Segoe UI", 9, "bold"), cursor="hand2").pack(side="left", padx=(0, 8))

        tk.Button(toolbar, text="🎙 Asistan",
                  command=self._open_voice_assistant,
                  bg="#0f766e", fg="white", relief="flat", padx=12, pady=6,
                  activebackground="#0d9488", activeforeground="white",
                  font=("Segoe UI", 9, "bold"), cursor="hand2").pack(side="left", padx=(0, 8))

        tk.Button(toolbar, text="💬 Kişisel Asistan",
                  command=self._open_personal_assistant,
                  bg="#1d4ed8", fg="white", relief="flat", padx=12, pady=6,
                  activebackground="#2563eb", activeforeground="white",
                  font=("Segoe UI", 9, "bold"), cursor="hand2").pack(side="left", padx=(0, 8))

        self._ui_sound_btn = tk.Button(
            toolbar, text="🔊 Ses Açık",
            command=self._toggle_ui_sound,
            bg="#0f766e", fg="white", relief="flat", padx=12, pady=6,
            activebackground="#0d9488", activeforeground="white",
            font=("Segoe UI", 9, "bold"), cursor="hand2",
        )
        self._ui_sound_btn.pack(side="left", padx=(0, 8))

        # Admin ses testi — üst barda sabit dursun, darboğaz panelinde alta düşmesin
        if str(getattr(self, "rol", "")).lower() == "admin":
            tk.Button(toolbar, text="🔈 Ses Testi",
                      command=self._send_bottleneck_sound_test,
                      bg="#7c3aed", fg="white",
                      activebackground="#6d28d9", activeforeground="white",
                      relief="flat", padx=12, pady=6,
                      font=("Segoe UI", 9, "bold"), cursor="hand2").pack(side="left", padx=(0, 6))

            tk.Button(toolbar, text="📢 Uyarı Gönder",
                      command=self._open_admin_warning_dialog,
                      bg="#b91c1c", fg="white",
                      activebackground="#991b1b", activeforeground="white",
                      relief="flat", padx=12, pady=6,
                      font=("Segoe UI", 9, "bold"), cursor="hand2").pack(side="left", padx=(0, 6))

            tk.Button(toolbar, text="🎵 Ödül Müziği",
                      command=self._open_admin_music_dialog,
                      bg="#0f766e", fg="white",
                      activebackground="#0d9488", activeforeground="white",
                      relief="flat", padx=12, pady=6,
                      font=("Segoe UI", 9, "bold"), cursor="hand2").pack(side="left", padx=(0, 6))

            self._bottleneck_alarm_toggle_btn = tk.Button(toolbar, text="🚨 Darboğaz Açık",
                      command=self._toggle_bottleneck_alarm_enabled,
                      bg="#dc2626", fg="white",
                      activebackground="#b91c1c", activeforeground="white",
                      relief="flat", padx=10, pady=6,
                      font=("Segoe UI", 9, "bold"), cursor="hand2")
            self._bottleneck_alarm_toggle_btn.pack(side="left", padx=(0, 6))

            tk.Button(toolbar, text="⚙️ Limitler",
                      command=self._open_bottleneck_limits_dialog,
                      bg="#475569", fg="white",
                      activebackground="#334155", activeforeground="white",
                      relief="flat", padx=10, pady=6,
                      font=("Segoe UI", 9, "bold"), cursor="hand2").pack(side="left", padx=(0, 8))
            try:
                self._update_bottleneck_alarm_button()
            except Exception:
                pass

        # Tema değiştirici
        tk.Frame(toolbar, bg=COLORS['border'], width=1).pack(side="left", fill="y", padx=8, pady=6)

        self._theme_var = tk.StringVar()
        try:
            from ui.theme import load_theme, list_themes
            self._theme_var.set(load_theme())
        except Exception:
            self._theme_var.set("dark")

        theme_list = []
        try:
            from ui.theme import list_themes
            for t in list_themes():
                theme_list.append(t["name"])
        except Exception:
            theme_list = ["Karanlık", "Açık"]

        self._theme_combo = ttk.Combobox(
            toolbar, textvariable=self._theme_var,
            values=theme_list,
            state="readonly", width=12, font=("Segoe UI", 8),
            cursor="hand2"
        )
        self._theme_combo.pack(side="left", padx=4)
        self._theme_combo.bind("<<ComboboxSelected>>", self._on_theme_change_dashboard)

        # Internal key mapping
        self._theme_name_to_key = {}
        self._theme_key_to_name = {}
        try:
            for t in list_themes():
                self._theme_name_to_key[t["name"]] = t["key"]
                self._theme_key_to_name[t["key"]] = t["name"]
        except Exception:
            self._theme_name_to_key = {"Karanlık": "dark", "Açık": "light", "Mavi Deniz": "blue", "Orman Yeşili": "green", "Mor Gecelik": "purple", "Kırmızı Gece": "red"}
            self._theme_key_to_name = {v: k for k, v in self._theme_name_to_key.items()}

        current_key = self._theme_var.get()
        current_idx = 0
        for i, name in enumerate(theme_list):
            if self._theme_name_to_key.get(name, "") == current_key:
                current_idx = i
                break
        if current_idx < len(theme_list):
            self._theme_combo.current(current_idx)

        # Content - tüm dashboard tek scroll canvas içinde
        content_wrapper = tk.Frame(self.right_content, bg=COLORS['dark_bg'])
        content_wrapper.pack(fill="both", expand=True)

        _ds_canvas = tk.Canvas(content_wrapper, bg=COLORS['dark_bg'], highlightthickness=0)
        _ds_scroll = tk.Scrollbar(content_wrapper, orient="vertical", command=_ds_canvas.yview)
        _ds_canvas.configure(yscrollcommand=_ds_scroll.set)
        _ds_scroll.pack(side="right", fill="y")
        _ds_canvas.pack(side="left", fill="both", expand=True)

        _ds_inner = tk.Frame(_ds_canvas, bg=COLORS['dark_bg'])
        _ds_win = _ds_canvas.create_window((0, 0), window=_ds_inner, anchor="nw")

        _ds_inner.bind("<Configure>", lambda e: _ds_canvas.configure(
            scrollregion=_ds_canvas.bbox("all")))
        _ds_canvas.bind("<Configure>", lambda e: _ds_canvas.itemconfig(_ds_win, width=e.width))
        _ds_canvas.bind("<MouseWheel>", lambda e: _ds_canvas.yview_scroll(
            int(-1 * (e.delta / 120)), "units"))

        # Üst 8 kart — 2 satır x 4 sütun grid
        self.dashboard = tk.Frame(_ds_inner, bg=COLORS['dark_bg'])
        self.dashboard.pack(fill="x", expand=False, padx=6, pady=(6, 4))
        for i in range(4):
            self.dashboard.columnconfigure(i, weight=1)
        for i in range(2):
            self.dashboard.rowconfigure(i, weight=1)

        self._create_dashboard_cards(self.dashboard)

        # Alt 2 kart — yan yana
        bottom_row = tk.Frame(_ds_inner, bg=COLORS['dark_bg'])
        bottom_row.pack(fill="x", expand=False, padx=6, pady=(0, 6))
        bottom_row.columnconfigure(0, weight=1)
        bottom_row.columnconfigure(1, weight=1)

        all_time_card = self._create_alltime_summary_card(bottom_row)
        all_time_card.grid(row=0, column=0, sticky="nsew", padx=(0, 4), pady=4)

        stock_card = self._create_stock_summary_card(bottom_row)
        stock_card.grid(row=0, column=1, sticky="nsew", padx=(4, 0), pady=4)

        self._stok_pvc_frame = tk.Frame(stock_card, bg="#1e293b")
        self._stok_pvc_frame.pack(fill="x", padx=14, pady=(0, 10))

        # Bottom bar
        bottom = tk.Frame(self.root, bg=COLORS['card_bg'], height=28)
        bottom.pack(fill="x")
        bottom.pack_propagate(False)

        self.lbl_status_bottom = tk.Label(bottom, text=self._tr("common.ready", default="Hazır"),
                                           font=("Segoe UI", 9),
                                           fg=COLORS['text_secondary'], bg=COLORS['card_bg'], anchor="w")
        self.lbl_status_bottom.pack(side="left", padx=14)

        self.lbl_status_sql_bottom = tk.Label(bottom, text="",
                                               font=("Segoe UI", 9, "bold"),
                                               fg=COLORS['warning'], bg=COLORS['card_bg'])
        self.lbl_status_sql_bottom.pack(side="right", padx=(0, 14))

        self.lbl_status_firebird_bottom = tk.Label(bottom, text="",
                                                    font=("Segoe UI", 9, "bold"),
                                                    fg=COLORS['warning'], bg=COLORS['card_bg'])
        self.lbl_status_firebird_bottom.pack(side="right", padx=(0, 14))

    def _bind_dashboard_date_auto_refresh(self):
        for var in (self.start_date, self.end_date):
            try:
                var.trace_add("write", self._schedule_dashboard_date_refresh)
            except Exception:
                pass
        for widget in (getattr(self, "_w_bas", None), getattr(self, "_w_bit", None)):
            if widget is None:
                continue
            for event_name in ("<KeyRelease>", "<FocusOut>", "<Return>", "<<ModeksDateChanged>>"):
                try:
                    widget.bind(event_name, self._schedule_dashboard_date_refresh, add="+")
                except Exception:
                    pass

    def _schedule_dashboard_date_refresh(self, *_):
        if self._is_closing or self._suspend_date_auto_refresh:
            return
        if self._date_filter_after_id is not None:
            try:
                self.root.after_cancel(self._date_filter_after_id)
            except Exception:
                pass
        self._date_filter_after_id = self._safe_after(self._run_dashboard_date_refresh, 450)

    def _run_dashboard_date_refresh(self):
        self._date_filter_after_id = None
        if len(self.start_date.get().strip()) != 10 or len(self.end_date.get().strip()) != 10:
            return
        start, end = self._parse_dates()
        if not start:
            return
        self._refresh_all_cards()

    def _apply_filter(self, bas: date, bit: date):
        self._suspend_date_auto_refresh = True
        try:
            self.start_date.set(bas.strftime("%d.%m.%Y"))
            self.end_date.set(bit.strftime("%d.%m.%Y"))
            try:
                set_date_widget_value(self._w_bas, bas)
                set_date_widget_value(self._w_bit, bit)
            except Exception as e:
                logger.debug("Takvim tarih ayarlama hatası: %s", e)
        finally:
            self._suspend_date_auto_refresh = False
        self._refresh_all_cards()

    def _create_operator_view(self):
        """Üretim rolleri için modern header + form"""
        self.root.configure(bg=COLORS['dark_bg'])

        _, role_key = self._ROLE_FORM_MAP.get(self.rol, ("", self.rol))
        role_title = self._role_label(role_key)

        self.lbl_status_sql_top = None
        self.lbl_status_firebird_top = None

        # Content
        content = tk.Frame(self.root, bg=COLORS['dark_bg'])
        content.pack(fill="both", expand=True)

        open_method_name, _ = self._ROLE_FORM_MAP.get(self.rol, (None, None))
        if open_method_name:
            try:
                form_map = {
                    "cnc":       ("ui.cnc_form",          "CNCForm"),
                    "etiket":    ("ui.etiket_palet_form", "EtiketPaletForm"),
                    "membran":   ("ui.membran_form",       "MembranForm"),
                    "paketleme": ("ui.paketleme_form",     "PaketlemeForm"),
                }
                module_name, class_name = form_map[self.rol]
                import importlib
                mod = importlib.import_module(module_name)
                form_class = getattr(mod, class_name)

                import inspect as _insp
                bases = [c.__name__ for c in _insp.getmro(form_class)]
                if "Frame" in bases and "Toplevel" not in bases and "Tk" not in bases:
                    sig = _insp.signature(form_class.__init__)
                    form_kwargs = {
                        "kullanici": self.kullanici,
                        "ad_soyad": self.ad_soyad,
                        "rol": self.rol,
                    }
                    if "on_logout" in sig.parameters:
                        form_kwargs["on_logout"] = self._logout_button_clicked
                    if "host_app" in sig.parameters:
                        form_kwargs["host_app"] = self
                    frame = form_class(content, self.db_manager, **form_kwargs)
                    try:
                        _mds_install_form_bottleneck_warning(content, self.db_manager, self.rol)
                    except Exception:
                        pass
                    frame.pack(fill="both", expand=True)
                    self._embedded_operator_form = frame
                    self._voice_set_active_production_form(self.rol, frame)
                    self._speak_form_greeting(
                        f"main:operator:{self.rol}",
                        text=self._FORM_SPEAK_NAMES.get(self.rol, self._role_label(self.rol)),
                        delay_ms=850,
                    )
                    try:
                        self._update_status_labels()
                    except Exception:
                        pass
                else:
                    self.root.after(100, getattr(self, open_method_name))
            except Exception as _e:
                logger.exception("Operatör formu yüklenemedi: %s", _e)
                tk.Label(content, text=self._tr("operator.load_error", default="{label} formu yüklenemedi:\n{error}", label=role_title, error=_e),
                    font=("Segoe UI", 11), fg=COLORS['error'], bg=COLORS['dark_bg']).pack(expand=True)

        # Bottom
        bottom = tk.Frame(self.root, bg=COLORS['card_bg'], height=24)
        bottom.pack(fill="x")
        bottom.pack_propagate(False)
        self.lbl_status_bottom = tk.Label(bottom, text=self._tr("common.ready", default="Hazır"), font=("Segoe UI", 9),
            fg=COLORS['text_secondary'], bg=COLORS['card_bg'], anchor="w")
        self.lbl_status_bottom.pack(side="left", padx=12)
        tk.Button(bottom, text="🎙 Asistan",
            command=self._open_voice_assistant,
            bg="#0f766e", fg="white", activebackground="#0d9488", activeforeground="white",
            relief="flat", padx=10, pady=1, font=("Segoe UI", 8, "bold"),
            cursor="hand2").pack(side="right", padx=(0, 10))
        tk.Button(bottom, text="💬 Kişisel",
            command=self._open_personal_assistant,
            bg="#1d4ed8", fg="white", activebackground="#2563eb", activeforeground="white",
            relief="flat", padx=10, pady=1, font=("Segoe UI", 8, "bold"),
            cursor="hand2").pack(side="right", padx=(0, 8))
        self.lbl_status_sql_bottom = tk.Label(bottom, text="", font=("Segoe UI", 9), fg=COLORS['warning'], bg=COLORS['card_bg'])
        self.lbl_status_sql_bottom.pack(side="right", padx=(0, 10))
        self.lbl_status_firebird_bottom = tk.Label(bottom, text="", font=("Segoe UI", 9), fg=COLORS['warning'], bg=COLORS['card_bg'])
        self.lbl_status_firebird_bottom.pack(side="right", padx=(0, 10))

    def _create_ofis_view(self):
        """Ofis rolü için profesyonel sidebar menü"""
        self.root.configure(bg=COLORS['dark_bg'])

        # Ana container
        main_container = tk.Frame(self.root, bg=COLORS['dark_bg'])
        main_container.pack(fill="both", expand=True)

        try:
            self.root.after(120, self._load_sidebar_avatar_from_db)
        except Exception:
            pass

        # Kart grid için izinli liste
        _FORM_ITEMS = [
            ("siparis_takip",  "📊", "menu.order_tracking",     "Sipariş Takibi", self._open_siparis_takip),
            ("yeni_siparis",   "📄", "menu.new_order",          "Yeni Sipariş", self._open_yeni_siparis),
            ("siparis_ozet",   "📊", "menu.order_summary",      "Sipariş Özeti", self._open_siparis_ozeti),
            ("teslime_hazir",  "🚚", "menu.ready_for_delivery", "Teslime Hazır", self._open_teslime_hazir),
            ("stok",           "📦", "menu.stock_tracking",     "Stok Takip", self._open_stok),
            ("cnc",            "⚙",  "menu.cnc_cutting",        "CNC Kesim", self._open_cnc),
            ("etiket",         "🏷", "menu.label_pallet",       "Etiket / Palet", self._open_etiket),
            ("membran",        "🔧", "menu.membrane",           "Membran", self._open_membran),
            ("paketleme",      "📦", "menu.packaging",          "Paketleme", self._open_paketleme),
            ("gunluk",         "📅", "menu.daily_report",       "Günlük Rapor", self._open_gunluk),
            ("istatistik",     "📊", "menu.statistics_dashboard", "İstatistik Dashboard", self._open_istatistik_dashboard),
            ("saglik",         "🩺", "menu.system_health",        "Sistem Sağlık Kontrolü", self._open_saglik_kontrol),
            ("smart_dash",     "📈", "menu.smart_dashboard",    "Dashboard", self._open_smart_dashboard),
            ("unified_dash",   "🚀", "menu.unified_dashboard",  "Dashboard Pro", self._open_unified_dashboard),
            ("grafik_dash",    "📊", "menu.grafik_dashboard",   "Grafik Dashboard", self._open_grafik_dashboard),
            ("paket_rapor",    "📋", "menu.paket_rapor",        "Bölüm Aşamaları Raporu", self._open_paket_rapor),
        ]
        izinli = [item for item in _FORM_ITEMS if item[0] in self._yetki or self.rol == "admin"]

        # Body: admin görünümündeki gibi kayar sidebar + içerik
        body = tk.Frame(main_container, bg=COLORS['dark_bg'])
        body.pack(fill="both", expand=True)
        self.body = body

        self._sidebar_visible = True
        self._sidebar_expanded = True
        self._sidebar_width_full = 240
        self._sidebar_width_collapsed = 52
        self._current_sidebar_width = 240
        self._animation_speed = 20

        self._sidebar_frame = tk.Frame(body, bg=COLORS['sidebar_bg'], width=240)
        self._sidebar_frame.pack(side="left", fill="y")
        self._sidebar_frame.pack_propagate(False)

        _sb_canvas = tk.Canvas(
            self._sidebar_frame,
            bg=COLORS['sidebar_bg'],
            highlightthickness=0,
            width=240,
        )
        self._sidebar_canvas = _sb_canvas
        _sb_scroll = tk.Scrollbar(self._sidebar_frame, orient="vertical", command=_sb_canvas.yview)
        _sb_canvas.configure(yscrollcommand=_sb_scroll.set)
        _sb_scroll.pack(side="right", fill="y")
        _sb_canvas.pack(side="left", fill="both", expand=True)

        _sb_inner = tk.Frame(_sb_canvas, bg=COLORS['sidebar_bg'])
        _sb_win = _sb_canvas.create_window((0, 0), window=_sb_inner, anchor="nw")

        def _sb_configure(_event=None):
            _sb_canvas.configure(scrollregion=_sb_canvas.bbox("all"))
            _sb_canvas.itemconfig(_sb_win, width=_sb_canvas.winfo_width())

        _sb_inner.bind("<Configure>", _sb_configure)
        _sb_canvas.bind("<Configure>", lambda e: _sb_canvas.itemconfig(_sb_win, width=e.width))
        _sb_scroll_handler = lambda e: _sb_canvas.yview_scroll(
            int(-1 * (e.delta / 120)), "units") if self._sidebar_visible else None
        _sb_canvas.bind("<MouseWheel>", _sb_scroll_handler)
        _sb_inner.bind("<MouseWheel>", _sb_scroll_handler)

        self._build_sidebar(_sb_inner)

        # Main content area
        content = tk.Frame(body, bg=COLORS['dark_bg'])
        content.pack(side="left", fill="both", expand=True)
        self.right_content = content

        # Content header — CNC ile aynı yapı
        hdr = tk.Frame(content, bg="#1a252f", height=165)
        hdr.pack(fill="x")
        hdr.pack_propagate(False)

        # Sol: Logo + Başlık (CNC ile aynı)
        sol = tk.Frame(hdr, bg="#1a252f")
        sol.pack(side="left", anchor="nw", padx=(10, 0), pady=(4, 6))

        # Logo
        _hdr_logo_img = None
        for _lp in [
            os.path.join(os.path.dirname(__file__), "..", "assets", "modeks_logo.png"),
            os.path.join(os.path.dirname(__file__), "..", "assets", "logo.png"),
            r"C:\MDSABLON_BG\LOGO\logo.png",
            r"C:\MDSABLON_BG\LOGO\logo.jpg",
            r"C:\MDSABLON_BG\LOGO\LOGO.png",
            os.path.join(os.path.dirname(__file__), "..", "modeks_logo.png"),
            os.path.join(os.path.dirname(__file__), "assets", "logo.png"),
            os.path.join(os.path.dirname(__file__), "modeks_logo.png"),
            os.path.join(os.path.dirname(__file__), "logo.png"),
        ]:
            if os.path.isfile(_lp):
                try:
                    if PIL_AVAILABLE:
                        _i = Image.open(_lp)
                        _h = 52; _w = int(_i.width * _h / _i.height)
                        _hdr_logo_img = ImageTk.PhotoImage(_i.resize((_w, _h), Image.LANCZOS))
                        self._hdr_logo_ref = _hdr_logo_img
                    else:
                        _hdr_logo_img = tk.PhotoImage(file=_lp)
                        self._hdr_logo_ref = _hdr_logo_img
                    tk.Label(sol, image=_hdr_logo_img, bg="#1a252f", bd=0).pack(anchor="w")
                    break
                except Exception:
                    pass
        if not _hdr_logo_img:
            tk.Label(sol, text="MODEKS",
                     font=("Segoe UI", 15, "bold"), fg="#3498db",
                     bg="#1a252f").pack(anchor="w")

        # Yazılar logonun altında
        title_col = tk.Frame(sol, bg="#1a252f")
        title_col.pack(anchor="w", pady=(2, 0))
        tk.Label(title_col,
                 text=self._tr("main.welcome", default="Hoş Geldiniz"),
                 font=("Segoe UI", 16, "bold"), fg="#2ecc71",
                 bg="#1a252f", anchor="w").pack(anchor="w")
        tk.Label(title_col,
                 text=self._tr("main.subtitle", default="Sipariş Yönetim Sistemi v6.0"),
                 font=("Segoe UI", 8), fg="#95a5a6",
                 bg="#1a252f", anchor="w").pack(anchor="w")
        self._ofis_hdr_greeting_lbl = tk.Label(
            title_col, text=self._get_personal_greeting(),
            font=("Segoe UI", 14, "bold"), fg="#60a5fa",
            bg="#1a252f", anchor="w")
        self._ofis_hdr_greeting_lbl.pack(anchor="w", pady=(3, 0))
        self._speak_form_greeting("main:ofis", text="Ofis Paneli")
        def _ofis_stat_later():
            if not getattr(self, "_ui_sound_on", True): return
            if not self._opening_stat_voice_enabled(): return
            s = self._build_stat_speech("siparis")
            if s:
                try: _mds_speak_text_turkish(s, beep=False, stop_music=False, blocking=False)
                except Exception as exc: logger.debug("Ofis stat sesi okunamadı: %s", exc)
        try: self.root.after(4200, _ofis_stat_later)
        except Exception: pass

        # Orta: Tarih + Saat
        center_col = tk.Frame(hdr, bg="#1a252f")
        center_col.pack(side="left", expand=True, fill="both", pady=(10, 4))
        self.lbl_header_date_main = tk.Label(
            center_col, text="",
            font=("Segoe UI", 25, "bold"), fg="white",
            bg="#1a252f", anchor="center", justify="center")
        self.lbl_header_date_main.pack(anchor="center")
        self.lbl_header_time_main = tk.Label(
            center_col, text="",
            font=("Segoe UI", 25, "bold"), fg="white",
            bg="#1a252f", anchor="center", justify="center")
        self.lbl_header_time_main.pack(anchor="center")

        # Sağ: Toggle + Avatar + Çıkış
        sag = tk.Frame(hdr, bg="#1a252f")
        sag.pack(side="right", anchor="ne", padx=(0, 12), pady=(4, 6), fill="y")

        top_row = tk.Frame(sag, bg="#1a252f")
        top_row.pack(anchor="e")

        av_frame = tk.Frame(top_row, bg="#1a252f")
        av_frame.pack(side="left", fill="y", padx=(0, 10))

        self._ofis_header_avatar_lbl = tk.Label(av_frame, width=150, height=150,
            bg="#2c3e50", cursor="hand2", relief="flat")
        self._ofis_header_avatar_lbl.pack(anchor="center", pady=(4, 2))

        _av_name = getattr(self, "ad_soyad", None) or getattr(self, "kullanici", None) or "OFİS"
        _av_rol = getattr(self, "rol", "ofis") or "ofis"
        tk.Label(av_frame, text=_av_name,
                 font=("Segoe UI", 8, "bold"), fg="white", bg="#1a252f",
                 wraplength=100, justify="right").pack(anchor="e", pady=(2, 0))
        tk.Label(av_frame, text=_av_rol.upper(),
                 font=("Segoe UI", 7), fg="#60a5fa", bg="#1a252f",
                 justify="right").pack(anchor="e", pady=(1, 0))

        if self._ofis_avatar_path and os.path.isfile(self._ofis_avatar_path):
            self._render_sidebar_avatar(self._ofis_avatar_path)
        else:
            self._draw_sidebar_avatar_placeholder()

        tk.Button(top_row, text=self._tr("common.logout", default="⬅  Çıkış Yap"),
            font=("Segoe UI", 9, "bold"), bg="#c0392b", fg="white",
            activebackground="#922b21",
            relief="flat", padx=14, pady=5, cursor="hand2",
            command=self._logout_button_clicked).pack(side="left", anchor="e", pady=(4, 4))

        tk.Button(top_row, text="🎙 Asistan",
            font=("Segoe UI", 9, "bold"), bg="#0f766e", fg="white",
            activebackground="#0d9488", activeforeground="white",
            relief="flat", padx=14, pady=5, cursor="hand2",
            command=self._open_voice_assistant).pack(side="left", anchor="e", padx=(8, 0), pady=(4, 4))

        tk.Button(top_row, text="💬 Kişisel",
            font=("Segoe UI", 9, "bold"), bg="#1d4ed8", fg="white",
            activebackground="#2563eb", activeforeground="white",
            relief="flat", padx=14, pady=5, cursor="hand2",
            command=self._open_personal_assistant).pack(side="left", anchor="e", padx=(8, 0), pady=(4, 4))

        self._refresh_main_header_clock()

        # Mavi ayraç çizgisi (CNC ile aynı)
        tk.Frame(content, bg="#3498db", height=2).pack(fill="x")

        # ── PIL ikon üretici ─────────────────────────────────────────────
        _ICON_COLORS = {
            "siparis_takip": "#1e6091", "yeni_siparis":  "#1a7e34",
            "siparis_ozet":  "#6f42c1",
            "teslime_hazir": "#059669",
            "stok":          "#7c3aed",
            "cnc":           "#374151", "etiket":        "#db2777",
            "membran":       "#0369a1", "paketleme":     "#92400e",
            "gunluk":        "#065f46", "smart_dash":    "#1d4ed8",
            "istatistik":    "#0f766e",
        }
        self._card_icons = []  # GC koruması

        def _make_icon(emoji_ch, hex_bg, size=56):
            if not PIL_AVAILABLE:
                return None
            try:
                from PIL import Image, ImageDraw, ImageFont, ImageTk as _ITk
                img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
                draw = ImageDraw.Draw(img)
                r8 = size // 5
                rgb = tuple(int(hex_bg.lstrip('#')[i:i+2], 16) for i in (0, 2, 4))
                draw.rounded_rectangle([0, 0, size-1, size-1], radius=r8,
                                       fill=rgb + (255,))
                # Emoji font dene
                fnt = None
                for fpath in [
                    "C:/Windows/Fonts/seguiemj.ttf",
                    "C:/Windows/Fonts/segoeui.ttf",
                ]:
                    try:
                        fnt = ImageFont.truetype(fpath, size - 16)
                        break
                    except Exception:
                        pass
                if fnt is None:
                    fnt = ImageFont.load_default()
                bbox = draw.textbbox((0, 0), emoji_ch, font=fnt,
                                     embedded_color=True)
                tw, th = bbox[2]-bbox[0], bbox[3]-bbox[1]
                draw.text(((size-tw)//2 - bbox[0], (size-th)//2 - bbox[1]),
                          emoji_ch, font=fnt, embedded_color=True)
                return _ITk.PhotoImage(img)
            except Exception:
                return None

        # Kart grid
        grid = tk.Frame(content, bg=COLORS['dark_bg'])
        grid.pack(fill="both", expand=True, padx=30, pady=30)

        COLS = 3
        num_rows = (len(izinli) + COLS - 1) // COLS
        for c in range(COLS):
            grid.columnconfigure(c, weight=1)
        for r in range(num_rows):
            grid.rowconfigure(r, weight=1)

        for idx, (key, icon, label_key, label_default, cmd) in enumerate(izinli):
            row, col = divmod(idx, COLS)

            card = tk.Frame(grid, bg=COLORS['card_bg'], cursor="hand2")
            card.grid(row=row, column=col, padx=12, pady=12, sticky="nsew")

            inner = tk.Frame(card, bg=COLORS['card_bg'])
            inner.pack(fill="both", expand=True, padx=18, pady=18)

            # PIL ikonu dene, fallback emoji text
            _hex = _ICON_COLORS.get(key, "#1e6091")
            _photo = _make_icon(icon, _hex, size=56)
            if _photo:
                self._card_icons.append(_photo)
                tk.Label(inner, image=_photo, bg=COLORS['card_bg']).pack(
                    anchor="w", pady=(8, 8))
            else:
                tk.Label(inner, text=icon, font=("Segoe UI", 36),
                    bg=COLORS['card_bg'], fg=COLORS['accent']).pack(
                    anchor="w", pady=(8, 8))

            tk.Label(inner, text=self._menu_label(label_key, label_default), font=("Segoe UI", 13, "bold"), bg=COLORS['card_bg'],
                fg="white", anchor="w", wraplength=180).pack(anchor="w", pady=(0, 12))

            btn_frame = tk.Frame(inner, bg=COLORS['card_bg'])
            btn_frame.pack(side="bottom", fill="x")

            open_btn = tk.Label(btn_frame, text=self._tr("common.open", default="Aç →"),
                font=("Segoe UI", 11, "bold"), bg=COLORS['accent'], fg="white",
                cursor="hand2", padx=16, pady=6)
            open_btn.pack(side="left")

            def _card_enter(e, c=card, i=inner, b=open_btn):
                c.config(bg="#1e293b")
                i.config(bg="#1e293b")
                b.config(bg=COLORS['accent_hover'])

            def _card_leave(e, c=card, i=inner, b=open_btn):
                c.config(bg=COLORS['card_bg'])
                i.config(bg=COLORS['card_bg'])
                b.config(bg=COLORS['accent'])

            def _card_click(e, c=cmd):
                c()

            for w in [card, inner, open_btn]:
                w.bind("<Enter>", _card_enter)
                w.bind("<Leave>", _card_leave)
                w.bind("<Button-1>", _card_click)

        # Alt bar
        bottom = tk.Frame(content, bg=COLORS['card_bg'], height=26)
        bottom.pack(fill="x", side="bottom")
        bottom.pack_propagate(False)
        self.lbl_status_bottom = tk.Label(bottom, text=self._tr("common.ready", default="Hazır"), font=("Segoe UI", 9),
            fg=COLORS['text_secondary'], bg=COLORS['card_bg'], anchor="w")
        self.lbl_status_bottom.pack(side="left", padx=12)
        self.lbl_status_sql_bottom = tk.Label(bottom, text="", font=("Segoe UI", 9), fg=COLORS['warning'], bg=COLORS['card_bg'])
        self.lbl_status_sql_bottom.pack(side="right", padx=(0, 10))
        self.lbl_status_firebird_bottom = tk.Label(bottom, text="", font=("Segoe UI", 9), fg=COLORS['warning'], bg=COLORS['card_bg'])
        self.lbl_status_firebird_bottom.pack(side="right", padx=(0, 10))

    def _toggle_sidebar(self):
        """Sidebar'ı aç/kapa"""
        if self._sidebar_canvas is None:
            return   # sidebar bu görünümde yok
        if self._sidebar_expanded:
            self._collapse_sidebar()
        else:
            self._expand_sidebar()

    def _collapse_sidebar(self):
        """Sidebar'ı kapat — _sidebar_frame genişliğini küçült."""
        if not hasattr(self, '_sidebar_frame') or self._sidebar_frame is None:
            return
        if not self._sidebar_expanded:
            return
        self._sidebar_expanded = False
        self._sidebar_visible  = False
        if self._toggle_btn:
            try: self._toggle_btn.configure(fg=COLORS['accent'])
            except Exception: pass

        def animate():
            if self._current_sidebar_width > self._sidebar_width_collapsed:
                self._current_sidebar_width = max(
                    self._current_sidebar_width - self._animation_speed,
                    self._sidebar_width_collapsed)
                try:
                    self._sidebar_frame.configure(width=self._current_sidebar_width)
                except Exception:
                    return
                self.root.after(8, animate)
            else:
                try:
                    self._sidebar_frame.configure(width=self._sidebar_width_collapsed)
                except Exception:
                    pass

        animate()

    def _expand_sidebar(self):
        """Sidebar'ı aç — _sidebar_frame genişliğini büyüt."""
        if not hasattr(self, '_sidebar_frame') or self._sidebar_frame is None:
            return
        if self._sidebar_expanded:
            return
        self._sidebar_expanded = True
        self._sidebar_visible  = True
        if self._toggle_btn:
            try: self._toggle_btn.configure(fg=COLORS['text_primary'])
            except Exception: pass

        def animate():
            if self._current_sidebar_width < self._sidebar_width_full:
                self._current_sidebar_width = min(
                    self._current_sidebar_width + self._animation_speed,
                    self._sidebar_width_full)
                try:
                    self._sidebar_frame.configure(width=self._current_sidebar_width)
                except Exception:
                    return
                self.root.after(8, animate)
            else:
                try:
                    self._sidebar_frame.configure(width=self._sidebar_width_full)
                except Exception:
                    pass

        animate()

    def _build_analog_clock(self, parent, size=200):
        """Analog saat canvas'ı oluşturur ve güncellemeyi başlatır."""
        import math as _m
        R = size // 2 - 10
        CX = CY = size // 2
        cv = tk.Canvas(parent, bg=COLORS['sidebar_bg'],
                       width=size, height=size, highlightthickness=0)
        cv.pack(pady=6)

        def _redraw():
            if self._is_closing:
                return
            try:
                if not cv.winfo_exists():
                    return
            except Exception:
                return
            cv.delete("all")
            now = datetime.now()

            # Dış çember — çift halka
            cv.create_oval(CX-R, CY-R, CX+R, CY+R,
                fill="#0d1b2e", outline=COLORS['accent'], width=3)
            cv.create_oval(CX-R+5, CY-R+5, CX+R-5, CY+R-5,
                fill="", outline="#1e3050", width=1)

            # Tık işaretleri + rakamlar
            for i in range(60):
                ang = _m.radians(i * 6 - 90)
                if i % 5 == 0:
                    r1, r2 = R - 4, R - 16
                    cv.create_line(CX + r1*_m.cos(ang), CY + r1*_m.sin(ang),
                                   CX + r2*_m.cos(ang), CY + r2*_m.sin(ang),
                                   fill=COLORS['accent'], width=2)
                    rn = R - 28
                    num = i // 5 or 12
                    cv.create_text(CX + rn*_m.cos(ang), CY + rn*_m.sin(ang),
                                   text=str(num),
                                   font=("Segoe UI", max(7, size//24), "bold"),
                                   fill="white")
                else:
                    r1, r2 = R - 4, R - 10
                    cv.create_line(CX + r1*_m.cos(ang), CY + r1*_m.sin(ang),
                                   CX + r2*_m.cos(ang), CY + r2*_m.sin(ang),
                                   fill=COLORS['text_muted'], width=1)

            logo_img = self._get_clock_logo_image(int(R * 1.30), int(R * 0.42))
            logo_y = CY - int(R * 0.08)
            if logo_img:
                cv.create_image(CX, logo_y, image=logo_img)
            else:
                cv.create_text(CX, logo_y, text="MODEKS",
                               font=("Segoe UI", max(8, size // 18), "bold"),
                               fill=COLORS['accent'])

            # Saat akrebi (kısa, kalın)
            ha = _m.radians((now.hour % 12 + now.minute / 60) * 30 - 90)
            hl = int(R * 0.52)
            cv.create_line(CX, CY, CX + hl*_m.cos(ha), CY + hl*_m.sin(ha),
                           fill="white", width=5, capstyle="round")

            # Dakika akrebi
            ma = _m.radians((now.minute + now.second / 60) * 6 - 90)
            ml = int(R * 0.74)
            cv.create_line(CX, CY, CX + ml*_m.cos(ma), CY + ml*_m.sin(ma),
                           fill=COLORS['accent'], width=3, capstyle="round")

            # Saniye akrebi (kırmızı, ince)
            sa = _m.radians(now.second * 6 - 90)
            sl = int(R * 0.82)
            cv.create_line(CX, CY, CX + sl*_m.cos(sa), CY + sl*_m.sin(sa),
                           fill=COLORS['error'], width=1, capstyle="round")
            cv.create_line(CX, CY, CX - int(R*0.2)*_m.cos(sa),
                           CY - int(R*0.2)*_m.sin(sa),
                           fill=COLORS['error'], width=1)

            # Merkez nokta
            cv.create_oval(CX-5, CY-5, CX+5, CY+5,
                fill=COLORS['accent'], outline=COLORS['dark_bg'], width=2)

            self.root.after(1000, _redraw)

        _redraw()
        return cv

    # ── YouTube-style sidebar ──────────────────────────────────────────────────
    _ICON_W = 52   # ikon hücresi genişliği (daralınca sadece bu görünür)

    def _build_sidebar(self, parent):
        """YouTube tarzı sidebar: ikon(52px) + metin — daralınca sadece ikon."""
        BG   = COLORS['sidebar_bg']
        BG_C = COLORS['card_bg']

        # ── Üst satır: ☰ toggle + kullanıcı adı ─────────────────────────────
        top_row = tk.Frame(parent, bg=BG_C, height=54)
        top_row.pack(fill="x")
        top_row.pack_propagate(False)

        # ☰ butonu — ikon hücresinde (52px), her zaman görünür
        self._toggle_btn = tk.Button(
            top_row, text="☰",
            font=("Segoe UI", 15, "bold"),
            bg=BG_C, fg=COLORS['text_primary'],
            relief="flat", cursor="hand2",
            activebackground=COLORS['hover_bg'],
            activeforeground=COLORS['accent'],
            width=3,
            command=self._toggle_sidebar)
        self._toggle_btn.pack(side="left", fill="y", ipadx=2)

        # Kullanıcı adı + rol (kırpılır — sidebar daralınca kaybolur)
        usr_cell = tk.Frame(top_row, bg=BG_C)
        usr_cell.pack(side="left", fill="both", expand=True)
        self._ofis_user_name_lbl = tk.Label(
            usr_cell,
            text=self.ad_soyad or self.kullanici,
            font=("Segoe UI", 9, "bold"),
            bg=BG_C,
            fg=COLORS['text_primary'],
            anchor="w",
        )
        self._ofis_user_name_lbl.pack(fill="x", padx=(4, 8), pady=(10, 1))
        self._ofis_user_role_lbl = tk.Label(
            usr_cell,
            text=self._role_label(self.rol),
            font=("Segoe UI", 8),
            bg=BG_C,
            fg=COLORS['accent'],
            anchor="w",
        )
        self._ofis_user_role_lbl.pack(fill="x", padx=(4, 8))

        tk.Frame(parent, bg=COLORS['border'], height=1).pack(fill="x")

        # ── Menü grupları ─────────────────────────────────────────────────────
        def _izinli(key):
            return True if self.rol == "admin" else key in self._yetki

        groups = []  # [ (grp_key, grp_icon, grp_label, [ (item_key, icon, label, cmd), ... ]) ]

        if self.rol in ("admin", "ofis"):
            sip = []
            if _izinli("siparis_takip"):
                sip.append(("siparis_takip", "📊", self._menu_label("menu.order_tracking",  "Sipariş Durum Takibi"), self._open_siparis_takip))
            if _izinli("yeni_siparis"):
                sip.append(("yeni_siparis", "📄", self._menu_label("menu.new_order",        "Yeni Sipariş"),         self._open_yeni_siparis))
            if _izinli("siparis_ozet"):
                sip.append(("siparis_ozet", "📊", self._menu_label("menu.order_summary",    "Sipariş Özeti"),         self._open_siparis_ozeti))
            if _izinli("teslime_hazir"):
                sip.append(("teslime_hazir", "🚚", self._menu_label("menu.ready_for_delivery","Teslime Hazır"),        self._open_teslime_hazir))
            if _izinli("stok"):
                sip.append(("stok", "📦", self._menu_label("menu.stock_tracking",   "Stok Takip"),            self._open_stok))
            if sip:
                groups.append(("orders", "📄", self._menu_label("main.group.orders", "SİPARİŞ"), sip))

        prod = []
        if self.rol in ("admin", "ofis", "cnc") and _izinli("cnc"):
            prod.append(("cnc", "⚙",  self._menu_label("menu.cnc_cutting",   "CNC Kesim"),     self._open_cnc))
        if self.rol in ("admin", "ofis", "etiket") and _izinli("etiket"):
            prod.append(("etiket", "🏷", self._menu_label("menu.label_pallet",  "Etiket / Palet"), self._open_etiket))
        if self.rol in ("admin", "ofis", "membran") and _izinli("membran"):
            prod.append(("membran", "🔧", self._menu_label("menu.membrane",      "Membran"),        self._open_membran))
        if self.rol in ("admin", "ofis", "paketleme") and _izinli("paketleme"):
            prod.append(("paketleme", "📦", self._menu_label("menu.packaging",     "Paketleme"),      self._open_paketleme))
        if prod:
            groups.append(("production", "⚙", self._menu_label("main.group.production", "ÜRETİM"), prod))

        rapor = []
        if self.rol in ("admin", "ofis"):
            if _izinli("smart_dash") or _izinli("unified_dash"):
                rapor.append(("unified_dash", "🚀", self._menu_label("menu.unified_dashboard", "Dashboard Pro"), self._open_unified_dashboard))
            if _izinli("smart_dash"):
                rapor.append(("smart_dash", "📈", self._menu_label("menu.smart_dashboard", "Smart Dashboard"), self._open_smart_dashboard))
            rapor.append(("istatistik", "📊", self._menu_label("menu.statistics_dashboard", "İstatistik Dashboard"), self._open_istatistik_dashboard))
            rapor.append(("saglik", "🩺", self._menu_label("menu.system_health", "Sistem Sağlık Kontrolü"), self._open_saglik_kontrol))
            if _izinli("smart_dash") or _izinli("unified_dash") or _izinli("grafik_dash"):
                rapor.append(("grafik_dash", "📊", self._menu_label("menu.grafik_dashboard", "Grafik Dashboard"), self._open_grafik_dashboard))
            if _izinli("grafik_dash") or _izinli("paket_rapor"):
                rapor.append(("paket_rapor", "📋", self._menu_label("menu.paket_rapor", "Bölüm Aşamaları Raporu"), self._open_paket_rapor))
            if _izinli("gunluk"):
                rapor.append(("gunluk", "📅", self._menu_label("menu.daily_report", "Günlük Rapor"), self._open_gunluk))

        if self.rol == "admin":
            yon = list(rapor)
            yon += [
                ("users", "👥", self._menu_label("menu.users",           "Kullanıcılar"),           self._open_kullanicilar),
                ("permissions", "🔒", self._menu_label("menu.permissions",     "Yetki Yönetimi"),         self._open_yetki_yonetimi),
                ("settings", "⚙",  self._menu_label("menu.settings",        "Ayarlar"),                self._open_ayar),
                ("panel_color_price", "💎", self._menu_label("menu.panel_color_price","Kapak/Renk Fiyat"),      self._open_model_renk),
                ("backup_take", "💾", self._menu_label("menu.backup_take",     "Yedek Al"),               self._open_backup_take),
                ("restore_backup", "♻",  self._menu_label("menu.restore_backup",  "Yedekten Geri Yükle"),   self._open_backup_restore),
                ("stage_reset", "🔧", self._menu_label("menu.stage_reset",     "Aşama Sıfırla"),          self._open_admin_stage_reset),
                ("legacy_fix", "🛠", self._menu_label("menu.legacy_fix",      "Eski Veri Düzelt (≤2025)"),self._run_old_data_fix),
            ]
            groups.append(("management", "👑", self._menu_label("main.group.management", "YÖNETİM"), yon))
        elif rapor:
            groups.append(("reports", "📈", self._menu_label("main.group.reports", "RAPOR"), rapor))

        for g_key, g_ico, g_lbl, items in groups:
            self._add_sidebar_group(parent, g_key, g_ico, g_lbl, items)

    def _add_sidebar_group(self, parent, grp_key, grp_icon, grp_label, items):
        """Grup başlığı + altındaki item'lar — YouTube tarzı ikon+metin."""
        BG      = COLORS['sidebar_bg']
        IW      = self._ICON_W
        ITEM_H  = 40

        open_var = tk.BooleanVar(value=True)

        # ── Grup başlığı (ikon + GRUPADI) ────────────────────────────────────
        hdr_frm = tk.Frame(parent, bg=BG, height=36, cursor="hand2")
        hdr_frm.pack(fill="x", pady=(6, 0))
        hdr_frm.pack_propagate(False)

        hdr_ico_img = self._make_sidebar_icon(grp_key, grp_icon, kind="group", size=24, active=False)
        hdr_ico_img_hover = self._make_sidebar_icon(grp_key, grp_icon, kind="group", size=24, active=True) or hdr_ico_img
        hdr_ico = tk.Label(
            hdr_frm,
            image=hdr_ico_img,
            text="" if hdr_ico_img else grp_icon,
            font=("Segoe UI Emoji", 12),
            bg=BG,
            fg=COLORS['accent'],
            width=3,
            anchor="center",
        )
        hdr_ico._icon_normal = hdr_ico_img
        hdr_ico._icon_hover = hdr_ico_img_hover
        hdr_ico.pack(side="left", fill="y")

        hdr_txt = tk.Label(hdr_frm, text=f"  {grp_label}",
                           font=("Segoe UI", 8, "bold"),
                           bg=BG, fg=COLORS['accent'], anchor="w")
        hdr_txt.pack(side="left", fill="both", expand=True)

        hdr_arr = tk.Label(hdr_frm, text="▾",
                           font=("Segoe UI", 9),
                           bg=BG, fg=COLORS['accent'])
        hdr_arr.pack(side="right", padx=6)

        # ── Item'lar ──────────────────────────────────────────────────────────
        items_frm = tk.Frame(parent, bg=BG)
        items_frm.pack(fill="x")

        _item_widgets = []   # [(item_frm, ico_lbl, txt_lbl), ...]

        for item_key, ico, lbl, cmd in items:
            row = tk.Frame(items_frm, bg=BG, height=ITEM_H, cursor="hand2")
            row.pack(fill="x")
            row.pack_propagate(False)

            # Sol kenarda ince aktif çizgisi için 3px'lik bölüm
            bar = tk.Frame(row, bg=BG, width=3)
            bar.pack(side="left", fill="y")

            # İkon hücresi (IW-3 px)
            ico_cell = tk.Frame(row, bg=BG, width=IW - 3)
            ico_cell.pack(side="left", fill="y")
            ico_cell.pack_propagate(False)
            icon_img = self._make_sidebar_icon(item_key, ico, kind="item", size=28, active=False)
            icon_img_hover = self._make_sidebar_icon(item_key, ico, kind="item", size=28, active=True) or icon_img
            ico_lbl = tk.Label(
                ico_cell,
                image=icon_img,
                text="" if icon_img else ico,
                font=("Segoe UI Emoji", 13),
                bg=BG,
                fg=COLORS['text_secondary'],
                anchor="center",
            )
            ico_lbl._icon_normal = icon_img
            ico_lbl._icon_hover = icon_img_hover
            ico_lbl.pack(expand=True, fill="both")

            # Metin (kırpılır)
            txt_lbl = tk.Label(row, text=lbl, font=("Segoe UI", 9),
                               bg=BG, fg=COLORS['text_secondary'], anchor="w")
            txt_lbl.pack(side="left", fill="both", expand=True, padx=(2, 8))

            _item_widgets.append((row, bar, ico_cell, ico_lbl, txt_lbl))

            # Hover & tıklama
            all_w = (row, bar, ico_cell, ico_lbl, txt_lbl)
            def _enter(e, ws=all_w, icon_label=ico_lbl):
                for w in ws:
                    try: w.config(bg=COLORS['hover_bg'])
                    except Exception: pass
                try:
                    if getattr(icon_label, "_icon_hover", None) is not None:
                        icon_label.config(image=icon_label._icon_hover)
                except Exception:
                    pass
            def _leave(e, ws=all_w, icon_label=ico_lbl):
                for w in ws:
                    try: w.config(bg=BG)
                    except Exception: pass
                try:
                    if getattr(icon_label, "_icon_normal", None) is not None:
                        icon_label.config(image=icon_label._icon_normal)
                except Exception:
                    pass
            def _click(e, c=cmd, ws=all_w, icon_label=ico_lbl):
                for w in ws:
                    try: w.config(bg=COLORS['accent_dim'])
                    except Exception: pass
                try:
                    if getattr(icon_label, "_icon_hover", None) is not None:
                        icon_label.config(image=icon_label._icon_hover)
                except Exception:
                    pass
                parent.after(120, c)
            for w in all_w:
                w.bind("<Enter>",    _enter)
                w.bind("<Leave>",    _leave)
                w.bind("<Button-1>", _click)

        # ── Aç/Kapa toggle ───────────────────────────────────────────────────
        def _toggle_group(e=None):
            if open_var.get():
                items_frm.pack_forget()
                hdr_arr.config(text="▸")
                open_var.set(False)
            else:
                items_frm.pack(fill="x")
                hdr_arr.config(text="▾")
                open_var.set(True)

        def _hdr_enter(e, h=hdr_frm, i=hdr_ico, t=hdr_txt, a=hdr_arr):
            for x in (h, i, t, a):
                x.config(bg=COLORS['hover_bg'])
            try:
                if getattr(i, "_icon_hover", None) is not None:
                    i.config(image=i._icon_hover)
            except Exception:
                pass

        def _hdr_leave(e, h=hdr_frm, i=hdr_ico, t=hdr_txt, a=hdr_arr):
            for x in (h, i, t, a):
                x.config(bg=BG)
            try:
                if getattr(i, "_icon_normal", None) is not None:
                    i.config(image=i._icon_normal)
            except Exception:
                pass

        for w in (hdr_frm, hdr_ico, hdr_txt, hdr_arr):
            w.bind("<Button-1>", _toggle_group)
            w.bind("<Enter>", _hdr_enter)
            w.bind("<Leave>", _hdr_leave)

    def _create_dashboard_cards(self, parent):
        # Smart Dashboard'a geçiş butonu - ayrı frame'de
        header_frame = tk.Frame(parent, bg=COLORS['dark_bg'])
        header_frame.pack(fill="x", padx=10, pady=(10, 0))

        self._dashboard_progress_label = tk.Label(
            header_frame, text="", font=("Segoe UI", 10, "bold"),
            bg=COLORS['dark_bg'], fg="#fbbf24"
        )
        self._dashboard_progress_label.pack(side="right", padx=(0, 8))
        self._dashboard_progress_label.pack_forget()

        self._dashboard_progress_bar = ttk.Progressbar(
            header_frame, mode="indeterminate", length=150
        )
        self._dashboard_progress_bar.pack(side="right", padx=(0, 8), pady=8)
        self._dashboard_progress_bar.pack_forget()
        
        perf_btn = tk.Button(
            header_frame,
            text="⏱ Perf Log",
            font=("Segoe UI", 11, "bold"),
            bg="#334155",
            fg="white",
            padx=16,
            pady=8,
            cursor="hand2",
            command=self._open_dashboard_perf_monitor,
        )
        perf_btn.pack(side="right", padx=(0, 8))

        ist_btn = tk.Button(
            header_frame,
            text="📊 İstatistik",
            font=("Segoe UI", 11, "bold"),
            bg="#0f766e",
            fg="white",
            padx=16,
            pady=8,
            cursor="hand2",
            command=self._open_istatistik_dashboard,
        )
        ist_btn.pack(side="right", padx=(0, 8))

        health_btn = tk.Button(
            header_frame,
            text="🩺 Sağlık",
            font=("Segoe UI", 11, "bold"),
            bg="#16a34a",
            fg="white",
            padx=16,
            pady=8,
            cursor="hand2",
            command=self._open_saglik_kontrol,
        )
        health_btn.pack(side="right", padx=(0, 8))

        smart_btn = tk.Button(
            header_frame,
            text="📈 Smart Dashboard",
            font=("Segoe UI", 11, "bold"),
            bg="#1e40af",
            fg="white",
            padx=16,
            pady=8,
            cursor="hand2",
            command=self._open_smart_dashboard,
        )
        smart_btn.pack(side="right")

        unified_btn = tk.Button(
            header_frame,
            text="🚀 Dashboard Pro",
            font=("Segoe UI", 11, "bold"),
            bg="#0891b2",
            fg="white",
            padx=16,
            pady=8,
            cursor="hand2",
            command=self._open_unified_dashboard,
        )
        unified_btn.pack(side="right", padx=(0, 8))

        grafik_btn = tk.Button(
            header_frame,
            text="📊 Grafik Dashboard",
            font=("Segoe UI", 11, "bold"),
            bg="#7c3aed",
            fg="white",
            padx=16,
            pady=8,
            cursor="hand2",
            command=self._open_grafik_dashboard,
        )
        grafik_btn.pack(side="right", padx=(0, 8))

        asama_btn = tk.Button(
            header_frame,
            text="📋 Bölüm Aşamaları",
            font=("Segoe UI", 11, "bold"),
            bg="#0f766e",
            fg="white",
            padx=16,
            pady=8,
            cursor="hand2",
            command=self._open_paket_rapor,
        )
        asama_btn.pack(side="right", padx=(0, 8))
        
        tk.Label(
            header_frame,
            text="ANA DASHBOARD",
            font=("Segoe UI", 16, "bold"),
            bg=COLORS['dark_bg'],
            fg="white",
        ).pack(side="left")
        

        # Darboğaz Uyarı Paneli
        self._current_bottleneck_key = None
        self.card_vars["bottleneck_text"] = tk.StringVar(
            value="✅ Darboğaz kontrolü hazırlanıyor..."
        )
        self.card_vars["bottleneck_detail"] = tk.StringVar(value="")

        # Darboğaz butonları uyarı bandının içinde kalmasın diye
        # uyarı panelinin üstünde ayrı sağ aksiyon satırı oluşturuyoruz.
        self._bottleneck_action_bar = tk.Frame(header_frame, bg=COLORS['dark_bg'], bd=0, relief="flat")
        # Forma Git / Ses butonları üst menüde, Perf Log hizasında sağda duracak.
        self._bottleneck_action_bar.pack(side="right", padx=(8, 0), pady=0)

        self._bottleneck_panel = tk.Frame(parent, bg="#0f172a", bd=0, relief="flat")
        self._bottleneck_panel.pack(fill="x", padx=12, pady=(4, 4))

        self._bottleneck_title_lbl = tk.Label(
            self._bottleneck_panel,
            textvariable=self.card_vars["bottleneck_text"],
            font=("Segoe UI", 14, "bold"),
            bg="#0f172a",
            fg="#e5e7eb",
            anchor="w",
            padx=14,
            pady=8,
        )
        self._bottleneck_title_lbl.pack(side="left", fill="x", expand=True)

        self._bottleneck_detail_lbl = tk.Label(
            self._bottleneck_panel,
            textvariable=self.card_vars["bottleneck_detail"],
            font=("Segoe UI", 10, "bold"),
            bg="#0f172a",
            fg="#93c5fd",
            anchor="e",
            padx=12,
            pady=8,
        )
        self._bottleneck_detail_lbl.pack(side="left")

        self._bottleneck_go_btn = tk.Button(
            self._bottleneck_action_bar,
            text="Forma Git",
            font=("Segoe UI", 10, "bold"),
            bg="#2563eb",
            fg="white",
            activebackground="#1d4ed8",
            activeforeground="white",
            relief="flat",
            padx=14,
            pady=6,
            cursor="hand2",
            command=self._open_current_bottleneck_form,
        )
        self._bottleneck_go_btn.pack(side="right", padx=(6, 0), pady=0)
        self._bottleneck_go_btn.pack_forget()

        if str(getattr(self, "rol", "")).lower() == "admin":
            self._bottleneck_sound_btn = tk.Button(
                self._bottleneck_action_bar,
                text=_mds_sound_button_text(),
                font=("Segoe UI", 10, "bold"),
                bg=_mds_sound_button_colors()[0],
                fg=_mds_sound_button_colors()[1],
                activebackground=_mds_sound_button_colors()[0],
                activeforeground=_mds_sound_button_colors()[1],
                relief="flat",
                bd=0,
                padx=12,
                pady=6,
                cursor="hand2",
                command=self._toggle_bottleneck_sound,
            )
            self._bottleneck_sound_btn.pack(side="right", padx=(6, 0), pady=0)

            self._bottleneck_sound_test_btn = tk.Button(
                self._bottleneck_action_bar,
                text="🔈 Ses Testi",
                font=("Segoe UI", 10, "bold"),
                bg="#7c3aed",
                fg="white",
                activebackground="#6d28d9",
                activeforeground="white",
                relief="flat",
                bd=0,
                padx=12,
                pady=6,
                cursor="hand2",
                command=self._send_bottleneck_sound_test,
            )
            # Ses testi artık üst toolbar'da sabit. Panelde yer kaplamasın.
            self._bottleneck_sound_test_btn.pack_forget()
        else:
            self._bottleneck_sound_btn = None
            self._bottleneck_sound_info_lbl = tk.Label(
                self._bottleneck_action_bar,
                text="🔒 Ses admin kontrolünde",
                font=("Segoe UI", 10, "bold"),
                bg="#0f172a",
                fg="#fbbf24",
                padx=12,
                pady=6,
            )
            self._bottleneck_sound_info_lbl.pack(side="right", padx=(6, 0), pady=0)


        # Kartlar için ayrı container frame (grid için)
        cards_container = tk.Frame(parent, bg=COLORS['dark_bg'])
        cards_container.pack(fill="both", expand=True, padx=6, pady=6)
        cards_container.columnconfigure(0, weight=1)
        cards_container.columnconfigure(1, weight=1)
        cards_container.columnconfigure(2, weight=1)
        cards_container.columnconfigure(3, weight=1)
        
        # Ana dashboard kartları - profesyonel modern tasarım
        cards_config = [
            # Satır 1
            {"title": "Onay", "icon": "✓", "bg_start": "#1e3a5f", "bg_end": "#1e40af",
             "rows": [
                 ("Onaylanan m²", "onay_m2", "#60a5fa"),
                 {"label": "Sipariş / Kapak", "key": "onay_adet", "color": "#ffffff", "value_font": 14, "label_font": 15, "stacked": True},
                 ("DDS Dahil Genel Toplam", "onay_fiyat", "#93c5fd"),
             ], "row": 0, "col": 0},
            {"title": "CNC", "icon": "⚙", "bg_start": "#78350f", "bg_end": "#92400e",
             "rows": [
                 ("Kesilen m²", "cnc_kesilen_m2", "#fbbf24"),
                 {"label": "Kesilen Sipariş / Kapak", "key": "cnc_kesilen_adet", "color": "#ffffff", "value_font": 14, "label_font": 14, "stacked": True},
                 ("Kesilecek m²", "cnc_bekleyen_m2", "#fde68a"),
             ], "row": 0, "col": 1},
            {"title": "Etiket", "icon": "🏷", "bg_start": "#5b21b6", "bg_end": "#6d28d9",
             "rows": [
                 ("Etiketlenen m²", "etk_yapilan_m2", "#c4b5fd"),
                 {"label": "Etiketlenen Sipariş / Kapak", "key": "etk_yapilan_adet", "color": "#ffffff", "value_font": 14, "label_font": 14, "stacked": True},
                 ("Etiketlenecek m²", "etk_bekleyen_m2", "#ddd6fe"),
             ], "row": 0, "col": 2},
            {"title": "Membran", "icon": "🔧", "bg_start": "#831843", "bg_end": "#9d174d",
             "rows": [
                 ("Preslenen m²", "mem_yapilan_m2", "#f9a8d4"),
                 {"label": "Preslenen Sipariş / Kapak", "key": "mem_yapilan_adet", "color": "#ffffff", "value_font": 14, "label_font": 14, "stacked": True},
                 ("Preslenecek m²", "mem_bekleyen_m2", "#fbcfe8"),
             ], "row": 0, "col": 3},
            # Satır 2
            {"title": "Paket", "icon": "📦", "bg_start": "#065f46", "bg_end": "#047857",
             "rows": [
                 {"label": "Yapılan Kargo", "key": "pkt_kargo_ozet", "color": "#6ee7b7", "value_font": 10, "label_font": 15, "stacked": True},
                 {"label": "Yapılan Fab.Tes", "key": "pkt_fabrika_ozet", "color": "#ffffff", "value_font": 10, "label_font": 15, "stacked": True},
                 ("Kargo Paketlenecek m²", "pkt_kargo_bekleyen_m2", "#a7f3d0"),
                 ("Fab.Teslim Paketlenecek m²", "pkt_fabrika_bekleyen_m2", "#d1fae5"),
             ], "row": 1, "col": 0},
            {"title": "Kargo Teslim", "icon": "🚚", "bg_start": "#1e3a8a", "bg_end": "#1d4ed8",
             "rows": [
                 {"label": "Yapılan Kargo", "key": "kargo_teslim_ozet", "color": "#93c5fd", "value_font": 10, "label_font": 15, "stacked": True},
                 {"label": "Bekleyen Kargo", "key": "kargo_bekleyen_ozet", "color": "#ffffff", "value_font": 10, "label_font": 15, "stacked": True},
             ], "row": 1, "col": 1},
            {"title": "Fabrika Teslim", "icon": "🏭", "bg_start": "#14532d", "bg_end": "#166534",
             "rows": [
                 {"label": "Yapılan Fab.Tes", "key": "fabrika_teslim_ozet", "color": "#6ee7b7", "value_font": 10, "label_font": 15, "stacked": True},
                 {"label": "Bekleyen Fab.Tes", "key": "fabrika_bekleyen_ozet", "color": "#ffffff", "value_font": 10, "label_font": 15, "stacked": True},
             ], "row": 1, "col": 2},
            {"title": "Ek Ücretler", "icon": "💰", "bg_start": "#78350f", "bg_end": "#92400e",
             "rows": [
                 ("Kargo", "extra_kargo", "#fbbf24"),
                 ("Acil", "extra_acil", "#f87171"),
                 ("Kapak Farkı", "extra_kapak", "#fde047"),
             ], "row": 1, "col": 3},
        ]

        for cfg in cards_config:
            self._create_pro_card(cards_container, cfg).grid(
                row=cfg["row"], column=cfg["col"], sticky="nsew", padx=6, pady=6)

    @staticmethod
    def _make_dash_icon(emoji_ch, bg_hex, size=64):
        """Kart ikonu: PIL ile yuvarlak köşeli renkli görsel üretir."""
        if not PIL_AVAILABLE:
            return None
        try:
            from PIL import Image, ImageDraw, ImageFont, ImageTk as _ITk
            img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
            draw = ImageDraw.Draw(img)
            rgb = tuple(int(bg_hex.lstrip('#')[i:i+2], 16) for i in (0, 2, 4))
            # Dış çember (koyu kenarlık)
            draw.ellipse([0, 0, size-1, size-1],
                         fill=rgb + (255,), outline=(255, 255, 255, 60), width=2)
            # İç parlama (üst beyaz yansıma)
            draw.ellipse([size//6, size//10, size*5//6, size//2],
                         fill=(255, 255, 255, 28))
            # Emoji / sembol
            fnt = None
            for fp in ["C:/Windows/Fonts/seguiemj.ttf",
                       "C:/Windows/Fonts/segoeui.ttf"]:
                try:
                    fnt = ImageFont.truetype(fp, size - 20)
                    break
                except Exception:
                    pass
            if fnt is None:
                fnt = ImageFont.load_default()
            bbox = draw.textbbox((0, 0), emoji_ch, font=fnt, embedded_color=True)
            tw, th = bbox[2]-bbox[0], bbox[3]-bbox[1]
            draw.text(((size-tw)//2 - bbox[0], (size-th)//2 - bbox[1]),
                      emoji_ch, font=fnt, embedded_color=True)
            return _ITk.PhotoImage(img)
        except Exception:
            return None

    def _create_pro_card(self, parent, config):
        """Profesyonel modern kart oluştur"""
        if not hasattr(self, '_dash_icons'):
            self._dash_icons = []

        card = tk.Frame(parent, bg=config["bg_end"], bd=0, relief="flat", cursor="hand2")
        
        # Kart tıklama handler
        card_key = config.get("title", "")

        def on_card_click(event, key=card_key):
            if key == "Onay":
                self._open_siparis_dokum("onay", key)
            elif key == "CNC":
                self._open_siparis_dokum("cnc", key)
            elif key == "Etiket":
                self._open_siparis_dokum("etiket", key)
            elif key == "Membran":
                self._open_siparis_dokum("membran", key)
            elif key == "Paket":
                self._open_siparis_dokum("paket", key)
            elif key == "Kargo Teslim":
                self._open_siparis_dokum("kargo", key)
            elif key == "Fabrika Teslim":
                self._open_siparis_dokum("fabrika", key)
            elif key == "Ek Ücretler":
                self._open_istatistik_dashboard(initial_tab="extra")
            elif key:
                self._open_smart_dashboard()

        card.bind("<Button-1>", on_card_click)

        # Gradient efekt için üst çerçeve
        header = tk.Frame(card, bg=config["bg_start"])
        header.pack(fill="x")

        # İkon ve başlık
        header_inner = tk.Frame(header, bg=config["bg_start"])
        header_inner.pack(fill="x", padx=20, pady=16)

        # PIL ikon dene, fallback emoji text
        _photo = self._make_dash_icon(config["icon"], config["bg_start"], size=70)
        if _photo:
            self._dash_icons.append(_photo)
            tk.Label(header_inner, image=_photo,
                     bg=config["bg_start"]).pack(side="left")
        else:
            tk.Label(header_inner, text=config["icon"], font=("Segoe UI", 42),
                     bg=config["bg_start"], fg="white").pack(side="left")

        title_frame = tk.Frame(header_inner, bg=config["bg_start"])
        title_frame.pack(side="left", padx=14)

        tk.Label(title_frame, text=config["title"], font=("Segoe UI", 24, "bold"),
                 bg=config["bg_start"], fg="white", anchor="w").pack(anchor="w")

        # Alt accent bar
        accent = tk.Frame(card, bg="white", height=2)
        accent.pack(fill="x")

        # İçerik alanı
        content = tk.Frame(card, bg=config["bg_end"])
        content.pack(fill="both", expand=True, padx=24, pady=18)

        # Değer satırları
        for row_cfg in config["rows"]:
            if isinstance(row_cfg, dict):
                label = row_cfg["label"]
                key = row_cfg["key"]
                color = row_cfg.get("color", "#ffffff")
                value_font_size = row_cfg.get("value_font", 21)
                label_font_size = row_cfg.get("label_font", 18)
                stacked = row_cfg.get("stacked", False)
            else:
                label, key, color = row_cfg
                value_font_size = 19
                label_font_size = 16
                stacked = False

            row_frame = tk.Frame(content, bg=config["bg_end"])
            row_frame.pack(fill="x", pady=9)
            row_frame.grid_columnconfigure(0, weight=1)

            self.card_vars[key] = tk.StringVar(value="0")
            if stacked:
                tk.Label(
                    row_frame,
                    text=label,
                    font=("Segoe UI", label_font_size),
                    bg=config["bg_end"],
                    fg="#e2e8f0",
                    anchor="w",
                    justify="left",
                ).grid(row=0, column=0, sticky="w")
                tk.Label(
                    row_frame,
                    textvariable=self.card_vars[key],
                    font=("Segoe UI", value_font_size, "bold"),
                    fg=color,
                    bg=config["bg_end"],
                    anchor="e",
                    justify="right",
                ).grid(row=1, column=0, sticky="e", pady=(4, 0))
            else:
                row_frame.grid_columnconfigure(1, weight=0)
                tk.Label(
                    row_frame,
                    text=label,
                    font=("Segoe UI", label_font_size),
                    bg=config["bg_end"],
                    fg="#e2e8f0",
                    anchor="w",
                ).grid(row=0, column=0, sticky="w")
                tk.Label(
                    row_frame,
                    textvariable=self.card_vars[key],
                    font=("Segoe UI", value_font_size, "bold"),
                    fg=color,
                    bg=config["bg_end"],
                    anchor="e",
                    justify="right",
                ).grid(row=0, column=1, sticky="e", padx=(12, 0))

        # Hover efekti
        def on_enter(e, c=card, bs=config["bg_start"], be=config["bg_end"]):
            c.config(bg=bs)
        def on_leave(e, c=card, be=config["bg_end"]):
            c.config(bg=be)
        card.bind("<Enter>", on_enter)
        card.bind("<Leave>", on_leave)

        # Tüm alt widget'lara tıklama bind et (recursive)
        def _bind_recursive(widget, handler):
            try:
                widget.bind("<Button-1>", handler)
            except Exception:
                pass
            try:
                for child in widget.winfo_children():
                    _bind_recursive(child, handler)
            except Exception:
                pass

        _bind_recursive(card, on_card_click)

        return card

    def _create_alltime_summary_card(self, parent):
        """Tüm zamanlar özet kartı"""
        card = tk.Frame(parent, bg="#0f172a", bd=0, relief="flat")

        # Başlık
        header = tk.Frame(card, bg="#1e293b")
        header.pack(fill="x", padx=16, pady=12)

        tk.Label(header, text="📊", font=("Segoe UI", 20), bg="#1e293b", fg="white").pack(side="left")
        tk.Label(header, text="TÜM ZAMANLAR ÖZETİ", font=("Segoe UI", 13, "bold"),
                 bg="#1e293b", fg="#f8fafc").pack(side="left", padx=10)

        tk.Frame(card, bg="#334155", height=1).pack(fill="x")

        # İçerik
        content = tk.Frame(card, bg="#0f172a")
        content.pack(fill="both", expand=True, padx=16, pady=12)

        # Sol kolon
        left = tk.Frame(content, bg="#0f172a")
        left.pack(side="left", fill="both", expand=True)

        self.card_vars["onay_tum_kapak"] = tk.StringVar(value="0")
        self.card_vars["onay_tum_m2"] = tk.StringVar(value="0")
        self.card_vars["onay_tum_ucret"] = tk.StringVar(value="0")

        # Kapak
        f = tk.Frame(left, bg="#0f172a")
        f.pack(fill="x", pady=4)
        tk.Label(f, text="🏷 Toplam Kapak:", font=("Segoe UI", 10), bg="#0f172a", fg="#94a3b8").pack(side="left")
        tk.Label(f, textvariable=self.card_vars["onay_tum_kapak"], font=("Segoe UI", 11, "bold"),
                 bg="#0f172a", fg="#fbbf24").pack(side="right")

        # m²
        f = tk.Frame(left, bg="#0f172a")
        f.pack(fill="x", pady=4)
        tk.Label(f, text="📐 Toplam m²:", font=("Segoe UI", 10), bg="#0f172a", fg="#94a3b8").pack(side="left")
        tk.Label(f, textvariable=self.card_vars["onay_tum_m2"], font=("Segoe UI", 11, "bold"),
                 bg="#0f172a", fg="#34d399").pack(side="right")

        # Ücret
        f = tk.Frame(left, bg="#0f172a")
        f.pack(fill="x", pady=4)
        tk.Label(f, text="💵 Toplam Ücret:", font=("Segoe UI", 10), bg="#0f172a", fg="#94a3b8").pack(side="left")
        tk.Label(f, textvariable=self.card_vars["onay_tum_ucret"], font=("Segoe UI", 11, "bold"),
                 bg="#0f172a", fg="#60a5fa").pack(side="right")

        # Sağ kolon - Ek ücretler
        right = tk.Frame(content, bg="#0f172a")
        right.pack(side="right", fill="both", expand=True, padx=(20, 0))

        tk.Label(right, text="EK ÜCRETLER", font=("Segoe UI", 10, "bold"),
                 bg="#0f172a", fg="#64748b").pack(anchor="w", pady=(0, 8))

        self.card_vars["extra_tum_kargo"] = tk.StringVar(value="0")
        self.card_vars["extra_tum_acil"] = tk.StringVar(value="0")
        self.card_vars["extra_tum_kapak"] = tk.StringVar(value="0")

        for label, key, color in [
            ("🚚 Tüm Kargo", "extra_tum_kargo", "#fb923c"),
            ("⚡ Tüm Acil", "extra_tum_acil", "#f87171"),
            ("🏷 Kapak Farkı", "extra_tum_kapak", "#fde047"),
        ]:
            f = tk.Frame(right, bg="#0f172a")
            f.pack(fill="x", pady=3)
            tk.Label(f, text=label, font=("Segoe UI", 9), bg="#0f172a", fg="#64748b").pack(side="left")
            tk.Label(f, textvariable=self.card_vars[key], font=("Segoe UI", 9, "bold"),
                     bg="#0f172a", fg=color).pack(side="right")

        return card

    def _create_stock_summary_card(self, parent):
        """Stok özeti kartı"""
        card = tk.Frame(parent, bg="#0f172a", bd=0, relief="flat")

        # Başlık
        header = tk.Frame(card, bg="#1e293b")
        header.pack(fill="x", padx=16, pady=12)

        tk.Label(header, text="📦", font=("Segoe UI", 20), bg="#1e293b", fg="white").pack(side="left")
        tk.Label(header, text="STOK ÖZETİ", font=("Segoe UI", 13, "bold"),
                 bg="#1e293b", fg="#f8fafc").pack(side="left", padx=10)

        tk.Frame(card, bg="#334155", height=1).pack(fill="x")

        # İçerik
        content = tk.Frame(card, bg="#0f172a")
        content.pack(fill="both", expand=True, padx=16, pady=12)

        # Sol - MDF ve Tutkal
        left = tk.Frame(content, bg="#0f172a")
        left.pack(side="left", fill="both", expand=True)

        self.card_vars["stok_mdf"] = tk.StringVar(value="0 m²")
        self.card_vars["stok_tutkal"] = tk.StringVar(value="0 kg")

        # MDF kartı
        mdf_frame = tk.Frame(left, bg="#1e3a5f", padx=12, pady=10)
        mdf_frame.pack(fill="x", pady=(0, 8))
        tk.Label(mdf_frame, text="🪵 MDF", font=("Segoe UI", 9, "bold"),
                 bg="#1e3a5f", fg="#93c5fd").pack(anchor="w")
        tk.Label(mdf_frame, textvariable=self.card_vars["stok_mdf"], font=("Segoe UI", 14, "bold"),
                 bg="#1e3a5f", fg="white").pack(anchor="w")

        # Tutkal kartı
        tutkal_frame = tk.Frame(left, bg="#78350f", padx=12, pady=10)
        tutkal_frame.pack(fill="x", pady=(0, 8))
        tk.Label(tutkal_frame, text="🧴 Tutkal", font=("Segoe UI", 9, "bold"),
                 bg="#78350f", fg="#fde68a").pack(anchor="w")
        tk.Label(tutkal_frame, textvariable=self.card_vars["stok_tutkal"], font=("Segoe UI", 14, "bold"),
                 bg="#78350f", fg="white").pack(anchor="w")

        # PVC
        pvc_frame = tk.Frame(left, bg="#065f46", padx=12, pady=10)
        pvc_frame.pack(fill="x")
        tk.Label(pvc_frame, text="🎨 PVC", font=("Segoe UI", 9, "bold"),
                 bg="#065f46", fg="#6ee7b7").pack(anchor="w")
        self.card_vars["stok_pvc_toplam"] = tk.StringVar(value="0 m")
        tk.Label(pvc_frame, textvariable=self.card_vars["stok_pvc_toplam"], font=("Segoe UI", 14, "bold"),
                 bg="#065f46", fg="white").pack(anchor="w")

        return card

    def _parse_dates(self):
        try:
            start = datetime.strptime(self.start_date.get(), "%d.%m.%Y")
            end = datetime.strptime(self.end_date.get(), "%d.%m.%Y") + timedelta(days=1)
            return start, end
        except Exception as e:
            logger.error("Tarih parse hatası: %s", e)
            return None, None

    def _set_multi(self, vals: dict):
        for key, val in vals.items():
            if key in self.card_vars:
                self.card_vars[key].set(str(val))

    def _set_stock(self, ozet):
        try:
            mdf_m2 = float(ozet.get("MDF_m2", 0))
            mdf_adet = mdf_m2 / 5 if mdf_m2 else 0
            self.card_vars["stok_mdf"].set(f"{format_m2(mdf_m2)}  ({format_adet(mdf_adet)})")
            self.card_vars["stok_tutkal"].set(format_number(ozet.get("TUTKAL_kg", 0)))

            if "stok_pvc_toplam" in self.card_vars:
                pvc_m = float(ozet.get("PVC_toplam_m", 0))
                pvc_cesit = int(ozet.get("PVC_cesit", 0))
                pvc_txt = format_number(pvc_m) if pvc_m else f"0,00  ({pvc_cesit} çeşit)"
                self.card_vars["stok_pvc_toplam"].set(pvc_txt)

            for child in self._stok_pvc_frame.winfo_children():
                child.destroy()

            canvas = tk.Canvas(self._stok_pvc_frame, bg="#1e293b", highlightthickness=0)
            scrollbar = tk.Scrollbar(self._stok_pvc_frame, orient="vertical", command=canvas.yview)
            scrollable_frame = tk.Frame(canvas, bg="#1e293b")
            scrollable_frame.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
            canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")
            canvas.configure(yscrollcommand=scrollbar.set)
            canvas.pack(side="left", fill="both", expand=True)
            scrollbar.pack(side="right", fill="y")

            for isim, miktar in ozet.get("MDF_DETAY", {}).items():
                row = tk.Frame(scrollable_frame, bg="#2c3e50")
                row.pack(fill="x", pady=1)
                tk.Label(row, text=isim, font=("Segoe UI", 9),
                         fg="#dfe6e9", bg="#2c3e50", anchor="w").pack(side="left", fill="x", expand=True)
                _m = float(miktar)
                _val = f"{format_number(_m)}  ({format_adet(_m/5)})" if ("18" in isim.upper() or "30" in isim.upper()) and "TEK" in isim.upper() else format_number(_m)
                tk.Label(row, text=_val, font=("Segoe UI", 9, "bold"),
                         fg="#f39c12", bg="#2c3e50", anchor="e").pack(side="right")

            for renk, miktar in ozet.get("RENKLER", {}).items():
                row = tk.Frame(scrollable_frame, bg="#2c3e50")
                row.pack(fill="x", pady=1)
                tk.Label(row, text=renk, font=("Segoe UI", 9),
                         fg="#dfe6e9", bg="#2c3e50", anchor="w").pack(side="left", fill="x", expand=True)
                tk.Label(row, text=format_number(miktar), font=("Segoe UI", 9, "bold"),
                         fg="#7dd3fc", bg="#2c3e50", anchor="e").pack(side="right")
        except Exception:
            logger.exception("Stok özeti UI set hatası")

    def _set_extra(self, kargo, acil, kapak, tum_kargo=0, tum_acil=0, tum_kapak=0):
        def fmt(v): return format_currency(v or 0)
        if "extra_kargo"     in self.card_vars: self.card_vars["extra_kargo"].set(fmt(kargo))
        if "extra_acil"      in self.card_vars: self.card_vars["extra_acil"].set(fmt(acil))
        if "extra_kapak"     in self.card_vars: self.card_vars["extra_kapak"].set(fmt(kapak))
        if "extra_tum_kargo" in self.card_vars: self.card_vars["extra_tum_kargo"].set(fmt(tum_kargo))
        if "extra_tum_acil"  in self.card_vars: self.card_vars["extra_tum_acil"].set(fmt(tum_acil))
        if "extra_tum_kapak" in self.card_vars: self.card_vars["extra_tum_kapak"].set(fmt(tum_kapak))

    def _inc_worker(self):
        with self._worker_lock:
            self._active_workers += 1

    def _dec_worker(self):
        should_refresh = False
        with self._worker_lock:
            if self._active_workers > 0:
                self._active_workers -= 1
            if self._active_workers == 0 and self._dashboard_refresh_pending and not self._is_closing:
                self._dashboard_refresh_pending = False
                should_refresh = True
        if should_refresh:
            self._safe_after(self._refresh_all_cards, 150)

    def _safe_after(self, callback, delay=0):
        if self._is_closing:
            return None
        # Called from worker threads: do not probe Tk widgets here.
        # Just enqueue the UI callback on Tk's event loop.
        try:
            return self.root.after(delay, callback)
        except Exception:
            return None

    def _open_voice_assistant(self):
        """Open the push-to-talk voice command panel."""
        try:
            if not bool(getattr(Config, "MODEKS_VOICE_ASSISTANT", True)):
                messagebox.showinfo(
                    "Sesli Asistan",
                    "Sesli asistan MODEKS_VOICE_ASSISTANT=0 olduğu için kapalı.",
                    parent=self.root,
                )
                return
            if not _mds_is_global_sound_enabled():
                messagebox.showinfo(
                    "Sesli Asistan",
                    "Ses kapalı olduğu için sesli asistan dinleme ve okuma kapalı.",
                    parent=self.root,
                )
                return

            panel = getattr(self, "_voice_assistant_panel", None)
            if panel is not None:
                try:
                    if panel.winfo_exists():
                        panel.lift()
                        panel.focus_force()
                        return
                except Exception:
                    pass

            from ui.voice_assistant_panel import VoiceAssistantPanel

            self._voice_assistant_panel = VoiceAssistantPanel(
                self.root,
                model_path=str(getattr(Config, "MODEKS_VOSK_MODEL_PATH", "") or ""),
                on_command=self._handle_voice_assistant_command,
                speak_callback=self._speak_voice_assistant_response,
            )
        except Exception as exc:
            logger.exception("Sesli asistan açılamadı")
            messagebox.showerror("Sesli Asistan", f"Sesli asistan açılamadı:\n{exc}", parent=self.root)

    def _speak_voice_assistant_response(self, text: str):
        try:
            _mds_speak_text_turkish(str(text or ""), beep=False, stop_music=False, blocking=False)
        except Exception:
            logger.debug("Sesli asistan cevabı okunamadı", exc_info=True)

    def _personal_assistant_context(self) -> str:
        ctx = getattr(self, "_voice_context", {}) or {}
        return (
            f"Kullanıcı: {getattr(self, 'kullanici', '') or '-'}; "
            f"rol: {getattr(self, 'rol', '') or '-'}; "
            f"son sipariş: {ctx.get('last_order', '') or '-'}; "
            f"son müşteri: {ctx.get('last_customer', '') or '-'}; "
            f"son hedef: {ctx.get('last_target', '') or '-'}."
        )

    def _open_personal_assistant(self):
        """Open the separate Groq personal assistant panel."""
        try:
            if Config is not None and not bool(getattr(Config, "MODEKS_ASSISTANT_GROQ_CHAT", True)):
                messagebox.showinfo(
                    "Kişisel Asistan",
                    "Kişisel asistan MODEKS_ASSISTANT_GROQ_CHAT=0 olduğu için kapalı.",
                    parent=self.root,
                )
                return

            panel = getattr(self, "_personal_assistant_panel", None)
            if panel is not None:
                try:
                    if panel.winfo_exists():
                        panel.lift()
                        panel.focus_force()
                        return
                except Exception:
                    pass

            from ui.personal_assistant_panel import PersonalAssistantPanel

            self._personal_assistant_panel = PersonalAssistantPanel(
                self.root,
                memory_provider=self._voice_memory_store,
                context_provider=self._personal_assistant_context,
                speak_callback=self._speak_voice_assistant_response,
                model_path=str(getattr(Config, "MODEKS_VOSK_MODEL_PATH", "") or ""),
                user=str(getattr(self, "kullanici", "") or ""),
                role=str(getattr(self, "rol", "") or ""),
            )
        except Exception as exc:
            logger.exception("Kişisel asistan açılamadı")
            messagebox.showerror("Kişisel Asistan", f"Kişisel asistan açılamadı:\n{exc}", parent=self.root)

    def _voice_denied_message(self) -> str:
        return "Bu komut için yetkiniz yok."

    def _voice_set_context(self, **values):
        ctx = getattr(self, "_voice_context", None)
        if not isinstance(ctx, dict):
            ctx = {"last_order": "", "last_customer": "", "last_intent": "", "last_target": ""}
            self._voice_context = ctx
        for key, value in values.items():
            ctx[key] = str(value or "").strip()

    def _voice_set_active_production_form(self, form_name: str, form=None):
        key = str(form_name or "").strip().lower()
        if key not in getattr(self, "_PRODUCTION_ROLES", set()):
            return
        self._last_active_production_form = key
        registry = getattr(self, "_voice_active_form_instances", None)
        if not isinstance(registry, dict):
            registry = {}
            self._voice_active_form_instances = registry
        if form is not None:
            registry[key] = form
        self._voice_set_context(last_intent="open_form", last_target=key)

    def _voice_last_order(self) -> str:
        ctx = getattr(self, "_voice_context", {}) or {}
        return str(ctx.get("last_order", "") or "").strip()

    def _voice_log_unknown(self, command):
        try:
            os.makedirs("logs", exist_ok=True)
            payload = {
                "ts": datetime.now().isoformat(timespec="seconds"),
                "user": self.kullanici,
                "role": self.rol,
                "raw_text": getattr(command, "raw_text", ""),
                "intent": getattr(command, "intent", ""),
                "response": getattr(command, "response", ""),
                "meta": getattr(command, "meta", {}) or {},
            }
            with open(os.path.join("logs", "voice_assistant_unknown.jsonl"), "a", encoding="utf-8") as fh:
                fh.write(json.dumps(payload, ensure_ascii=False) + "\n")
        except Exception:
            logger.debug("Sesli asistan bilinmeyen komut loglanamadı", exc_info=True)

    def _voice_memory_store(self):
        try:
            if Config is not None and not bool(getattr(Config, "MODEKS_ASSISTANT_MEMORY", True)):
                return None
        except Exception:
            pass
        store = getattr(self, "_voice_memory", None)
        if store is None:
            try:
                from core.assistant_memory import AssistantMemoryStore
                store = AssistantMemoryStore()
                self._voice_memory = store
            except Exception:
                return None
        return store

    def _voice_record_interaction(self, command, response: str, ok: bool):
        try:
            store = self._voice_memory_store()
            if store is None:
                return
            raw_text = str(getattr(command, "raw_text", "") or "").strip()
            intent = str(getattr(command, "intent", "") or "").strip()
            target = str(getattr(command, "target", "") or "").strip()
            if not raw_text and intent in {"unknown", ""}:
                return
            store.add(
                "interaction",
                f"Kullanıcı: {raw_text or intent}. Asistan: {str(response or '').strip()}",
                user=self.kullanici,
                role=self.rol,
                intent=intent,
                target=target,
                ok=bool(ok),
            )
        except Exception:
            logger.debug("Sesli asistan hafıza kaydı yazılamadı", exc_info=True)

    def _voice_notify_panel_result(self, title: str, message: str, ok: bool = True, speak: bool = True):
        def _apply():
            panel = getattr(self, "_voice_assistant_panel", None)
            try:
                if panel is not None and panel.winfo_exists():
                    panel.command_var.set(title or "Asistan")
                    panel.status_var.set("Tamamlandı" if ok else "İşlem yapılmadı")
                    panel.result_var.set(message or "-")
            except Exception:
                pass
            if speak and message:
                self._speak_voice_assistant_response(str(message)[:550])
        self._safe_after(_apply, 0)

    def _voice_remember(self, note: str):
        text = str(note or "").strip()
        if not text:
            return False, "Hatırlanacak not bulunamadı."
        store = self._voice_memory_store()
        if store is None:
            return False, "Hafıza sistemi hazır değil."
        store.add("note", text, user=self.kullanici, role=self.rol)
        return True, "Hatırladım: " + text

    def _voice_recall_memory(self, query: str = ""):
        store = self._voice_memory_store()
        if store is None:
            return False, "Hafıza sistemi hazır değil."
        return True, store.summary(query, limit=6)

    def _voice_clear_memory(self):
        store = self._voice_memory_store()
        if store is None:
            return False, "Hafıza sistemi hazır değil."
        store.clear()
        return True, "Sesli asistan hafızası temizlendi."

    def _voice_start_web_research(self, query: str):
        try:
            if Config is not None and not bool(getattr(Config, "MODEKS_ASSISTANT_WEB_RESEARCH", True)):
                return False, "İnternet araştırması ayarlardan kapalı."
        except Exception:
            pass
        q = str(query or "").strip()
        if not q:
            return False, "Araştırılacak konu bulunamadı."

        def _worker():
            try:
                from core.web_research import research_web
                answer = research_web(q, max_results=4, timeout=8)
                message = answer.answer
                ok = answer.ok
                try:
                    store = self._voice_memory_store()
                    if store is not None:
                        store.add(
                            "web_research",
                            f"Araştırma: {q}. Sonuç: {message}",
                            user=self.kullanici,
                            role=self.rol,
                            ok=ok,
                            sources=[item.url for item in answer.results],
                        )
                except Exception:
                    pass
                self._voice_notify_panel_result("Web Araştırma", message, ok=ok, speak=True)
            except Exception as exc:
                logger.exception("Sesli asistan web araştırması hata verdi")
                self._voice_notify_panel_result(
                    "Web Araştırma",
                    f"İnternet araştırması yapılamadı: {str(exc)[:160]}",
                    ok=False,
                    speak=True,
                )

        Thread(target=_worker, daemon=True).start()
        return True, f"{q} için internette araştırıyorum. Sonuç birazdan panelde görünecek."

    def _handle_voice_assistant_command(self, command):
        from core.voice_assistant import is_command_allowed

        def finish(ok: bool, message: str):
            if getattr(command, "intent", "") != "memory_clear":
                self._voice_record_interaction(command, message, ok)
            return ok, message

        try:
            if command.intent == "unknown":
                self._voice_log_unknown(command)
                return finish(False, command.response or "Komutu anlayamadım. Tekrar dener misin?")

            if not is_command_allowed(command, self.rol, getattr(self, "_yetki", set())):
                return finish(False, self._voice_denied_message())

            if command.intent == "help":
                return finish(True, command.response)

            if command.intent in {"assistant_chat", "assistant_guide"}:
                return finish(True, command.response)

            if command.intent == "memory_remember":
                ok, message = self._voice_remember(command.query)
                return finish(ok, message)

            if command.intent == "memory_recall":
                ok, message = self._voice_recall_memory(command.query)
                return finish(ok, message)

            if command.intent == "memory_clear":
                ok, message = self._voice_clear_memory()
                return finish(ok, message)

            if command.intent == "web_research":
                ok, message = self._voice_start_web_research(command.query)
                return finish(ok, message)

            if command.intent == "close_form":
                ok, message = self._voice_close_form(command.target)
                return finish(ok, message)

            if command.intent == "close_all_forms":
                ok, message = self._voice_close_all_forms()
                return finish(ok, message)

            if command.intent == "open_form":
                ok, message = self._voice_open_form(command.target)
                return finish(ok, message)

            if command.intent == "search_order":
                ok, message = self._voice_search_order(command.query)
                return finish(ok, message)

            if command.intent == "search_customer":
                ok, message = self._voice_search_customer(command.query)
                return finish(ok, message)

            if command.intent == "read_order_status":
                return finish(True, self._voice_order_status(command.query))

            if command.intent == "context_order_status":
                number = self._voice_last_order()
                if not number:
                    return finish(False, "Önce bir sipariş numarası söylemelisin.")
                return finish(True, self._voice_order_status(number))

            if command.intent == "context_order_detail":
                number = self._voice_last_order()
                if not number:
                    return finish(False, "Önce bir sipariş aramalısın.")
                ok, message = self._voice_search_order(number)
                return finish(ok, message)

            if command.intent == "read_stage_status":
                return finish(True, self._voice_stage_status(command.target))

            if command.intent == "read_stock_summary":
                return finish(True, self._voice_stock_summary(command.query))

            if command.intent == "refresh_dashboard":
                ok, message = self._voice_refresh_dashboard()
                return finish(ok, message)

            if command.intent == "read_today_summary":
                form_summary = self._voice_form_card_summary()
                if form_summary:
                    return finish(True, form_summary)
                return finish(True, self._voice_dashboard_summary())

            if command.intent == "read_bottleneck":
                return finish(True, self._voice_bottleneck_summary())

            return finish(False, command.response or "Komutu anlayamadım.")
        except Exception as exc:
            logger.exception("Sesli asistan komutu hata verdi")
            return finish(False, f"Komut çalıştırılamadı: {str(exc)[:120]}")

    def _voice_open_form(self, target: str):
        actions = {
            "siparis_takip": self._open_siparis_takip,
            "yeni_siparis": self._open_yeni_siparis,
            "siparis_ozet": self._open_siparis_ozeti,
            "teslime_hazir": self._open_teslime_hazir,
            "stok": self._open_stok,
            "cnc": self._open_cnc,
            "etiket": self._open_etiket,
            "membran": self._open_membran,
            "paketleme": self._open_paketleme,
            "unified_dashboard": self._open_unified_dashboard,
            "smart_dashboard": self._open_smart_dashboard,
            "grafik_dashboard": self._open_grafik_dashboard,
            "istatistik_dashboard": self._open_istatistik_dashboard,
            "paket_rapor": self._open_paket_rapor,
            "gunluk": self._open_gunluk,
            "saglik": self._open_saglik_kontrol,
            "perf_log": self._open_dashboard_perf_monitor,
            "bottleneck_limits": self._open_bottleneck_limits_dialog,
            "admin_warning": self._open_admin_warning_dialog,
            "admin_music": self._open_admin_music_dialog,
            "tts_voice": self._open_tts_voice_selector,
            "tts_abbrev": self._open_tts_abbreviation_form,
            "ayar": self._open_ayar,
            "model_renk": self._open_model_renk,
            "kullanicilar": self._open_kullanicilar,
            "yetki_yonetimi": self._open_yetki_yonetimi,
            "backup_take": self._open_backup_take,
            "backup_restore": self._open_backup_restore,
            "admin_stage_reset": self._open_admin_stage_reset,
        }
        labels = {
            "siparis_takip": "Sipariş Takibi",
            "yeni_siparis": "Yeni Sipariş",
            "siparis_ozet": "Sipariş Özeti",
            "teslime_hazir": "Teslime Hazır",
            "stok": "Stok Takip",
            "cnc": "Siensi kesim",
            "etiket": "Etiket / Palet",
            "membran": "Membran",
            "paketleme": "Paketleme",
            "unified_dashboard": "Dashboard Pro",
            "smart_dashboard": "Smart Dashboard",
            "grafik_dashboard": "Grafik Dashboard",
            "istatistik_dashboard": "İstatistik Dashboard",
            "paket_rapor": "Bölüm Aşamaları Raporu",
            "gunluk": "Günlük Rapor",
            "saglik": "Sistem Sağlık Kontrolü",
            "perf_log": "Performans Log",
            "bottleneck_limits": "Darboğaz Limitleri",
            "admin_warning": "Uyarı Gönder",
            "admin_music": "Ödül Müziği",
            "tts_voice": "Ses Seçimi",
            "tts_abbrev": "Ses Okuma Sözlüğü",
            "ayar": "Ayarlar",
            "model_renk": "Model Renk",
            "kullanicilar": "Kullanıcılar",
            "yetki_yonetimi": "Yetki Yönetimi",
            "backup_take": "Yedek Al",
            "backup_restore": "Yedekten Dön",
            "admin_stage_reset": "Aşama Reset",
        }
        action = actions.get(str(target or ""))
        if not callable(action):
            return False, "Bu ekran için sesli komut tanımlı değil."
        action()
        label = labels.get(str(target or ""), str(target or "ekran"))
        self._voice_set_context(last_intent="open_form", last_target=str(target or ""))
        if self.lbl_status_bottom is not None:
            try:
                self.lbl_status_bottom.config(text=f"Sesli asistan: {label} açıldı.")
            except Exception:
                pass
        return True, f"{label} açıldı."

    def _voice_close_form(self, target: str):
        _labels = {
            "siparis_takip": "Sipariş Takibi", "yeni_siparis": "Yeni Sipariş",
            "siparis_ozet": "Sipariş Özeti", "teslime_hazir": "Teslime Hazır",
            "stok": "Stok Takip", "cnc": "Siensi kesim", "etiket": "Etiket / Palet",
            "membran": "Membran", "paketleme": "Paketleme",
            "unified_dashboard": "Dashboard Pro", "smart_dashboard": "Smart Dashboard",
            "grafik_dashboard": "Grafik Dashboard", "istatistik_dashboard": "İstatistik Dashboard",
            "paket_rapor": "Bölüm Aşamaları Raporu", "gunluk": "Günlük Rapor",
            "saglik": "Sistem Sağlık Kontrolü", "perf_log": "Performans Log",
            "bottleneck_limits": "Darboğaz Limitleri", "admin_warning": "Uyarı Gönder",
            "admin_music": "Ödül Müziği", "tts_voice": "Ses Seçimi",
            "ayar": "Ayarlar", "model_renk": "Model Renk",
            "kullanicilar": "Kullanıcılar", "yetki_yonetimi": "Yetki Yönetimi",
            "backup_take": "Yedek Al", "backup_restore": "Yedekten Dön",
            "admin_stage_reset": "Aşama Reset",
        }
        if target:
            win = self.form_manager.get_active_form(target) if hasattr(self, "form_manager") else self.active_forms.get(target)
            if win:
                self.close_form(target) if hasattr(self, "close_form") else None
                label = _labels.get(target, target)
                return True, f"{label} kapatıldı."
            label = _labels.get(target, target)
            return False, f"{label} zaten kapalı."
        # Hedef belirtilmemişse açık son formu kapat
        forms = getattr(self, "active_forms", {})
        for name in reversed(list(forms.keys())):
            win = forms.get(name)
            if win:
                try:
                    self.close_form(name)
                    return True, f"{_labels.get(name, name)} kapatıldı."
                except Exception:
                    pass
        return False, "Kapatılacak açık ekran bulunamadı."

    def _voice_close_all_forms(self):
        forms = getattr(self, "active_forms", {})
        closed = []
        for name in list(forms.keys()):
            win = forms.get(name)
            if win:
                try:
                    self.close_form(name)
                    closed.append(name)
                except Exception:
                    pass
        if closed:
            return True, f"{len(closed)} ekran kapatıldı."
        return False, "Kapatılacak açık ekran yok."

    def _find_child_by_class_name(self, widget, class_name: str):
        try:
            if widget.__class__.__name__ == class_name:
                return widget
            for child in widget.winfo_children():
                found = self._find_child_by_class_name(child, class_name)
                if found is not None:
                    return found
        except Exception:
            return None
        return None

    def _voice_search_order(self, siparis_no: str):
        number = str(siparis_no or "").strip()
        if not number:
            return False, "Aranacak sipariş numarası bulunamadı."
        self._voice_set_context(last_order=number, last_intent="search_order", last_target="siparis_takip")

        self._open_siparis_takip()

        def _apply_search():
            try:
                root = self.form_manager.get_active_form("siparis_takip") or self.root
                takip = self._find_child_by_class_name(root, "SiparisTakipWidget")
                if takip is None:
                    return
                entry = getattr(takip, "txt_arama", None)
                if entry is not None:
                    entry.delete(0, tk.END)
                    entry.insert(0, number)
                search = getattr(takip, "_arama_yap", None)
                if callable(search):
                    search()
            except Exception:
                logger.debug("Sesli asistan sipariş araması uygulanamadı", exc_info=True)

        self._safe_after(_apply_search, 650)
        if self.lbl_status_bottom is not None:
            try:
                self.lbl_status_bottom.config(text=f"Sesli asistan: Sipariş {number} aranıyor.")
            except Exception:
                pass
        return True, f"Sipariş {number} aranıyor."

    def _voice_search_customer(self, customer: str):
        query = str(customer or "").strip()
        if not query:
            return False, "Aranacak müşteri adı bulunamadı."
        self._voice_set_context(last_customer=query, last_intent="search_customer", last_target="siparis_takip")

        self._open_siparis_takip()

        def _apply_search():
            try:
                root = self.form_manager.get_active_form("siparis_takip") or self.root
                takip = self._find_child_by_class_name(root, "SiparisTakipWidget")
                if takip is None:
                    return
                entry = getattr(takip, "txt_arama", None)
                if entry is not None:
                    entry.delete(0, tk.END)
                    entry.insert(0, query)
                search = getattr(takip, "_arama_yap", None)
                if callable(search):
                    search()
            except Exception:
                logger.debug("Sesli asistan müşteri araması uygulanamadı", exc_info=True)

        self._safe_after(_apply_search, 650)
        if self.lbl_status_bottom is not None:
            try:
                self.lbl_status_bottom.config(text=f"Sesli asistan: {query} müşterisi aranıyor.")
            except Exception:
                pass
        return True, f"{query} müşterisi aranıyor."

    def _voice_card_value(self, key: str, default: str = "0") -> str:
        try:
            var = self.card_vars.get(key)
            return str(var.get()).strip() if var is not None else default
        except Exception:
            return default

    def _voice_widget_text(self, widget, default: str = "yok") -> str:
        try:
            if widget is not None and hasattr(widget, "winfo_exists") and not widget.winfo_exists():
                return default
        except Exception:
            return default
        try:
            value = widget.cget("text")
        except Exception:
            value = ""
        value = self._voice_clean_text(value)
        bare = value.strip(" :")
        if not bare or bare == "—" or value.rstrip().endswith(":"):
            return default
        return value

    def _voice_active_form_instance(self, form_name: str, class_name: str):
        forms = getattr(getattr(self, "form_manager", None), "active_forms", {}) or {}
        candidates = []
        registry = getattr(self, "_voice_active_form_instances", {}) or {}
        registered = registry.get(str(form_name or "").strip().lower())
        if registered is not None:
            candidates.append(registered)
        embedded = getattr(self, "_embedded_operator_form", None)
        if embedded is not None and str(getattr(self, "rol", "") or "").lower() == str(form_name or "").lower():
            candidates.append(embedded)
        candidates.append(forms.get(form_name))
        candidates.append(getattr(self, "root", None))
        for candidate in candidates:
            if candidate is None:
                continue
            try:
                if hasattr(candidate, "winfo_exists") and not candidate.winfo_exists():
                    continue
            except Exception:
                continue
            if candidate.__class__.__name__ == class_name:
                return candidate
            found = self._find_child_by_class_name(candidate, class_name)
            if found is not None:
                return found
        return None

    def _voice_widget_contains(self, parent, child) -> bool:
        try:
            current = child
            while current is not None:
                if current is parent:
                    return True
                current = getattr(current, "master", None)
        except Exception:
            return False
        return False

    def _voice_current_form_name(self, specs: dict) -> str:
        forms = getattr(getattr(self, "form_manager", None), "active_forms", {}) or {}
        ctx_target = str((getattr(self, "_voice_context", {}) or {}).get("last_target", "")).strip().lower()
        if ctx_target in specs:
            form = self._voice_active_form_instance(ctx_target, specs[ctx_target]["class"])
            if form is not None:
                return ctx_target

        last_target = str(getattr(self, "_last_active_production_form", "") or "").strip().lower()
        if last_target in specs:
            form = self._voice_active_form_instance(last_target, specs[last_target]["class"])
            if form is not None:
                return last_target

        focus = None
        try:
            focus = self.root.focus_get()
        except Exception:
            focus = None

        if focus is not None:
            for name in reversed(list(forms.keys())):
                win = forms.get(name)
                if name in specs and win is not None and self._voice_widget_contains(win, focus):
                    return name

        registry = getattr(self, "_voice_active_form_instances", {}) or {}
        for name in reversed(list(registry.keys())):
            if name in specs and self._voice_active_form_instance(name, specs[name]["class"]) is not None:
                return name

        open_names = []
        for name in reversed(list(forms.keys())):
            win = forms.get(name)
            if name not in specs or win is None:
                continue
            try:
                if hasattr(win, "winfo_exists") and not win.winfo_exists():
                    continue
            except Exception:
                continue
            open_names.append(name)
        return open_names[0] if open_names else ""

    def _voice_form_card_summary(self, form_name: str = "") -> str:
        specs = {
            "cnc": {
                "class": "CNCForm",
                "title": "Siensi kesim form alanları",
                "cards": (
                    ("Kesilecek", "lbl_bekleyen_m2"),
                    ("Bugün kesilen", "lbl_bugun_m2"),
                    ("Bugün kesilen adet", "lbl_bugun_adet"),
                    ("Kapak bölü metre kare", "lbl_bugun_ratio"),
                    ("Son okutulan", "lbl_son_okutulan"),
                ),
            },
            "etiket": {
                "class": "EtiketPaletForm",
                "title": "Etiket palet form alanları",
                "cards": (
                    ("Kesilecek metrekare", "lbl_kesilecek_m2"),
                    ("Kesilmiş, etiketlenecek", "lbl_etiketlenecek_m2"),
                    ("Onay bekleyen metrekare", "lbl_onay_bekleyen_m2"),
                    ("Membrana hazır", "lbl_membrana_hazir_m2"),
                    ("Bugün etiketlenen", "lbl_bugun"),
                    ("Bugün etiket adet", "lbl_bugun_adet"),
                    ("Bugün etiket bölü metre kare", "lbl_bugun_oran"),
                    ("Son okutulan", "lbl_son_okutulan"),
                ),
            },
            "membran": {
                "class": "MembranForm",
                "title": "Membran form alanları",
                "cards": (
                    ("Preslenecek", "lbl_bekleyen_m2"),
                    ("Preslenecek adet", "lbl_bekleyen_adet"),
                    ("Bugün preslenen", "lbl_bugun_m2"),
                    ("Bugün preslenen adet", "lbl_bugun_adet"),
                    ("Son okutulan", "lbl_son_okutulan"),
                ),
            },
            "paketleme": {
                "class": "PaketlemeForm",
                "title": "Paketleme form alanları",
                "cards": (
                    ("Paket bekleyen kargo", "lbl_bekleyen_kargo"),
                    ("Paket bekleyen fabrika teslim", "lbl_bekleyen_fab"),
                    ("Paketlenecek kargo", "lbl_paketlenecek_kargo"),
                    ("Paketlenecek fabrika teslim", "lbl_paketlenecek_fab"),
                    ("Paketlenen kargo", "lbl_paketlenen_kargo"),
                    ("Paketlenen fabrika teslim", "lbl_paketlenen_fab"),
                    ("Son okutulan", "lbl_son_okutulan"),
                ),
            },
        }
        if form_name:
            names = [str(form_name or "").strip().lower()]
        else:
            current = self._voice_current_form_name(specs)
            names = [current] if current else []
            names.extend(name for name in specs.keys() if name not in names)
        for name in names:
            spec = specs.get(name)
            if not spec:
                continue
            form = self._voice_active_form_instance(name, spec["class"])
            if form is None:
                continue
            self._voice_set_context(last_intent="read_form_cards", last_target=name)
            parts = []
            for label, attr in spec["cards"]:
                value = self._voice_widget_text(getattr(form, attr, None))
                parts.append(f"{label}: {value}")
            return f"{spec['title']}. " + ". ".join(parts) + "."
        return ""

    def _voice_clean_text(self, value: str) -> str:
        import re
        text = str(value or "")
        for mark in ("✅", "🚨", "⚠️", "ℹ️", "🔕", "—"):
            text = text.replace(mark, " ")
        text = text.replace("/", " ve ")

        replacements = (
            (r"\bS[İI]P\.?\s*NO\.?\b", "Sipariş numarası"),
            (r"\bS[İI]PAR[İI]Ş\s*NO\.?\b", "Sipariş numarası"),
            (r"\bS[İI]P\.?\s*T\.?\b", "Sipariş tarihi"),
            (r"\bTESL[İI]M\s*T\.?\b", "Olası teslim tarihi"),
            (r"\bNO\.?\b", "numarası"),
            (r"\bFAB\.?\s*TESL[İI]M\b", "Fabrika teslim"),
            (r"\bFAB\.?\s*TES\.?\b", "Fabrika teslim"),
            (r"\bFAB\b", "Fabrika teslim"),
            (r"\bKARGO\b", "Kargo"),
            (r"\bADET\b", "adet"),
            (r"\bM\b", "metre"),
            (r"\bMDF\b", "M D F"),
            (r"\bPVC\b", "P V C"),
            (r"\bCNC\b", "Siensi kesim"),
            (r"\bSQL\b", "S Q L"),
            (r"\bDB\b", "veri tabanı"),
            (r"\bM\s*(?:2|²)", "metre kare"),
            (r"\bKG\b", "kilogram"),
            (r"\bDK\b", "dakika"),
            (r"\bSN\b", "saniye"),
            (r"\bCM\b", "santimetre"),
            (r"\bMM\b", "milimetre"),
        )
        for pattern, replacement in replacements:
            text = re.sub(pattern, replacement, text, flags=re.IGNORECASE)
        return " ".join(text.split())

    def _voice_stage_status(self, target: str) -> str:
        key = str(target or "").strip().lower()
        labels = {
            "cnc": "Siensi kesim",
            "etiket": "Etiket",
            "membran": "Membran",
            "paketleme": "Paketleme",
            "kargo": "Kargo teslim",
            "fabrika": "Fabrika teslim",
        }
        clean_card = lambda card_key: self._voice_clean_text(self._voice_card_value(card_key, "0"))
        flow_summaries = {
            "cnc": (
                "Siensi kesim durumu. "
                f"Kesilecek: {clean_card('cnc_bekleyen_m2')}. "
                f"Kesilenler, etiketlenecek: {clean_card('etk_bekleyen_m2')}."
            ),
            "etiket": (
                "Etiket ve palet durumu. "
                f"Kesilenler, etiketlenecek: {clean_card('etk_bekleyen_m2')}. "
                f"Etiket palet olanlar, preslenecek: {clean_card('mem_bekleyen_m2')}."
            ),
            "membran": (
                "Pres durumu. "
                f"Etiket palet olanlar, preslenecek: {clean_card('mem_bekleyen_m2')}. "
                f"Preslenenler, paketlenecek: kargo {clean_card('pkt_kargo_bekleyen_m2')}, "
                f"fabrika teslim {clean_card('pkt_fabrika_bekleyen_m2')}."
            ),
            "paketleme": (
                "Paketleme durumu. "
                f"Preslenenler, paketlenecek: kargo {clean_card('pkt_kargo_bekleyen_m2')}, "
                f"fabrika teslim {clean_card('pkt_fabrika_bekleyen_m2')}. "
                f"Paketlenen kargo: {clean_card('pkt_kargo_ozet')}. "
                f"Paketlenen fabrika teslim: {clean_card('pkt_fabrika_ozet')}."
            ),
        }
        if key in flow_summaries:
            self._voice_set_context(last_intent="read_stage_status", last_target=key)
            form_summary = self._voice_form_card_summary(key)
            return form_summary or flow_summaries[key]

        recipes = {
            "cnc": [
                ("kesilen", "cnc_kesilen_m2"),
                ("kesilecek", "cnc_bekleyen_m2"),
            ],
            "etiket": [
                ("etiketlenen", "etk_yapilan_m2"),
                ("etiketlenecek", "etk_bekleyen_m2"),
            ],
            "membran": [
                ("preslenen", "mem_yapilan_m2"),
                ("preslenecek", "mem_bekleyen_m2"),
            ],
            "paketleme": [
                ("kargo paketlenecek", "pkt_kargo_bekleyen_m2"),
                ("fabrika teslim paketlenecek", "pkt_fabrika_bekleyen_m2"),
            ],
            "kargo": [
                ("yapılan kargo", "kargo_teslim_ozet"),
                ("bekleyen kargo", "kargo_bekleyen_ozet"),
            ],
            "fabrika": [
                ("yapılan fabrika teslim", "fabrika_teslim_ozet"),
                ("bekleyen fabrika teslim", "fabrika_bekleyen_ozet"),
            ],
        }
        rows = recipes.get(key)
        if not rows:
            return "Bu bölüm için durum özeti tanımlı değil."
        self._voice_set_context(last_intent="read_stage_status", last_target=key)
        parts = []
        for label, card_key in rows:
            value = self._voice_clean_text(self._voice_card_value(card_key, "0"))
            parts.append(f"{label}: {value}")
        return f"{labels.get(key, key)} durumu. " + ". ".join(parts) + "."

    def _voice_stock_summary(self, target: str = "all") -> str:
        key = str(target or "all").strip().lower()
        self._voice_set_context(last_intent="read_stock_summary", last_target=key)
        values = {
            "mdf": f"MDF stok: {self._voice_clean_text(self._voice_card_value('stok_mdf', '0'))}.",
            "tutkal": f"Tutkal stok: {self._voice_clean_text(self._voice_card_value('stok_tutkal', '0'))}.",
            "pvc": f"PVC stok: {self._voice_clean_text(self._voice_card_value('stok_pvc_toplam', '0'))}.",
        }
        if key in values:
            return values[key]
        return "Stok özeti. " + " ".join(values.values())

    def _voice_refresh_dashboard(self):
        try:
            self._refresh_all_cards()
            if self.lbl_status_bottom is not None:
                try:
                    self.lbl_status_bottom.config(text="Sesli asistan: Dashboard yenileniyor.")
                except Exception:
                    pass
            self._voice_set_context(last_intent="refresh_dashboard", last_target="dashboard")
            return True, "Dashboard yenileniyor."
        except Exception as exc:
            logger.exception("Sesli asistan dashboard yenileme hatası")
            return False, f"Dashboard yenilenemedi: {str(exc)[:120]}"

    def _voice_dashboard_summary(self) -> str:
        form_summary = self._voice_form_card_summary()
        if form_summary:
            return form_summary

        last_target = str(getattr(self, "_last_active_production_form", "") or "").strip().lower()
        if last_target in {"cnc", "etiket", "membran", "paketleme"}:
            return self._voice_stage_status(last_target)

        ctx_target = str((getattr(self, "_voice_context", {}) or {}).get("last_target", "")).strip().lower()
        if ctx_target in {"cnc", "etiket", "membran", "paketleme"}:
            return self._voice_stage_status(ctx_target)

        if not self.card_vars:
            return "Dashboard verileri henüz hazır değil."

        clean_card = lambda card_key: self._voice_clean_text(self._voice_card_value(card_key, "0"))
        parts = [
            f"Kesilecek: {clean_card('cnc_bekleyen_m2')}.",
            f"Kesilenler, etiketlenecek: {clean_card('etk_bekleyen_m2')}.",
            f"Etiket palet olanlar, preslenecek: {clean_card('mem_bekleyen_m2')}.",
            f"Preslenenler, paketlenecek: kargo {clean_card('pkt_kargo_bekleyen_m2')}, fabrika teslim {clean_card('pkt_fabrika_bekleyen_m2')}.",
            f"Paketlenen kargo: {clean_card('pkt_kargo_ozet')}.",
            f"Paketlenen fabrika teslim: {clean_card('pkt_fabrika_ozet')}.",
        ]
        return "Üretim sesli özeti. " + " ".join(parts)

    def _voice_bottleneck_summary(self) -> str:
        text = self._voice_card_value("bottleneck_text", "")
        detail = self._voice_card_value("bottleneck_detail", "")
        if not text:
            return "Darboğaz verisi henüz hazır değil."
        clean = self._voice_clean_text(text)
        if detail:
            clean += " " + self._voice_clean_text(detail)
        return clean

    def _voice_existing_column_name(self, cur, candidates: tuple[str, ...]) -> str:
        cols = self._siparisler_columns(cur)
        for candidate in candidates:
            col = _find_column_case(cols, candidate)
            if col:
                return col
        return ""

    def _voice_text_expr(self, cur, candidates: tuple[str, ...], alias: str = "s") -> str:
        col = self._voice_existing_column_name(cur, candidates)
        if not col:
            return "''"
        return f"CAST(ISNULL({_quote_col(col, alias)}, '') AS NVARCHAR(255))"

    def _voice_order_status(self, siparis_no: str) -> str:
        number = str(siparis_no or "").strip()
        if not number:
            return "Sipariş numarası bulunamadı."
        self._voice_set_context(last_order=number, last_intent="read_order_status", last_target="siparis_takip")

        def _task(conn, cur):
            sip_col = self._voice_existing_column_name(cur, ("SIPARISNO", "SIPARIS_NO", "SIPNO", "NO"))
            if not sip_col:
                return None

            musteri_expr = self._voice_text_expr(cur, ("MUSTERI", "CARIADI", "MUSTERIADI", "FIRMA"), alias="s")
            model_expr = self._voice_text_expr(cur, ("MODEL", "MODELADI", "URUN", "ACIKLAMA"), alias="s")
            renk_expr = self._voice_text_expr(cur, ("RENK", "RENKADI", "RENK_ADI"), alias="s")
            m2_expr = _build_numeric_expr_from_columns(
                self._siparisler_columns(cur),
                ("M2", "TOPLAMM2", "TOPLAM_M2", "METREKARE"),
                alias="s",
            )
            adet_expr = self._total_adet_expr(cur, alias="s")
            onay_expr = self._onay_var_expr(cur, alias="s")
            kesim_expr = self._stage_datetime_expr(cur, "KESIM_TARIH", "KESIM", alias="s")
            etiket_expr = self._stage_datetime_expr(cur, "ETIKETTARIH_TARIH", "ETIKETTARIH", alias="s")
            membran_expr = self._stage_datetime_expr(cur, "MEMBRAN_TARIH", "MEMBRAN", alias="s")
            paket_expr = self._stage_datetime_expr(cur, "PAKETLEME_TARIH", "PAKETLEME", alias="s")
            sevk_expr = self._stage_datetime_expr(cur, "SEVKTARIHI_TARIH", "SEVKTARIHI", alias="s")

            def ok_expr(expr: str) -> str:
                return f"CASE WHEN {expr} IS NOT NULL AND TRY_CONVERT(DATE, {expr}) >= '1900-01-02' THEN 1 ELSE 0 END"

            sql = f"""
                SELECT TOP 1
                    CAST(ISNULL({_quote_col(sip_col, 's')}, '') AS NVARCHAR(50)) AS siparis_no,
                    {musteri_expr} AS musteri,
                    {model_expr} AS model,
                    {renk_expr} AS renk,
                    {m2_expr} AS m2,
                    {adet_expr} AS adet,
                    CASE WHEN {onay_expr} THEN 1 ELSE 0 END AS onay_ok,
                    {ok_expr(kesim_expr)} AS kesim_ok,
                    {ok_expr(etiket_expr)} AS etiket_ok,
                    {ok_expr(membran_expr)} AS membran_ok,
                    {ok_expr(paket_expr)} AS paket_ok,
                    {ok_expr(sevk_expr)} AS sevk_ok
                FROM SIPARISLER s WITH (NOLOCK)
                WHERE LTRIM(RTRIM(CAST(ISNULL({_quote_col(sip_col, 's')}, '') AS NVARCHAR(50)))) = ?
            """
            cur.execute(sql, (number,))
            row = cur.fetchone()
            if not row:
                return None
            names = [str(col[0]) for col in cur.description]
            return dict(zip(names, row))

        try:
            data = self._run_db_task(
                _task,
                error_label="Sesli asistan sipariş durumu",
                read_only=True,
                read_uncommitted=True,
                query_timeout=8,
            )
        except Exception as exc:
            logger.exception("Sesli asistan sipariş durumu sorgulanamadı")
            return f"Sipariş durumu okunamadı: {str(exc)[:120]}"

        if not data:
            return f"Sipariş {number} bulunamadı."

        stages = [
            ("onay_ok", "onay bekliyor"),
            ("kesim_ok", "Siensi kesim bekliyor"),
            ("etiket_ok", "etiket bekliyor"),
            ("membran_ok", "membran bekliyor"),
            ("paket_ok", "paketleme bekliyor"),
            ("sevk_ok", "teslimat bekliyor"),
        ]
        status = "teslim edildi veya sevki tamamlandı"
        for key, waiting in stages:
            try:
                ok = int(data.get(key) or 0) == 1
            except Exception:
                ok = False
            if not ok:
                status = waiting
                break

        detail = []
        musteri = self._voice_clean_text(data.get("musteri", ""))
        model = self._voice_clean_text(data.get("model", ""))
        renk = self._voice_clean_text(data.get("renk", ""))
        if musteri:
            detail.append(f"müşteri {musteri}")
        if model:
            detail.append(f"model {model}")
        if renk:
            detail.append(f"renk {renk}")
        try:
            m2 = float(data.get("m2") or 0)
            if m2:
                detail.append(f"{format_m2(m2)}")
        except Exception:
            pass
        try:
            adet = int(float(data.get("adet") or 0))
            if adet:
                detail.append(f"{adet} kapak")
        except Exception:
            pass
        suffix = ". " + ", ".join(detail) if detail else ""
        return f"Sipariş {number}: {status}{suffix}."

    def _count_active_days(self, cur, date_expr: str, where_clause: str, params=()) -> int:
        """Veri tabanında gerçekten işlem yapılan farklı gün sayısını döndür.

        Tüm dashboardlar için tek standart: COUNT(DISTINCT CAST(date_expr AS DATE)).
        """
        try:
            sql = (
                f"SELECT COUNT(DISTINCT CAST({date_expr} AS DATE)) "
                f"FROM SIPARISLER WITH (NOLOCK) WHERE {where_clause}"
            )
            cur.execute(sql, params)
            row = cur.fetchone()
            days = int(row[0] or 0) if row else 0
            return max(days, 1)
        except Exception:
            return 1

    @staticmethod
    def _hourly_speed(m2: float, active_days: int) -> float:
        total_hours = max(active_days, 1) * WORKING_HOURS_PER_DAY
        return (m2 / total_hours) if total_hours > 0 else 0.0

    def _db_retry_settings(self):
        retry_count = max(int(getattr(Config, "DB_RETRY_COUNT", 3) or 3), 1)
        retry_delay = float(getattr(Config, "DB_RETRY_DELAY", 2) or 2)
        return retry_count, max(retry_delay, 0.0)

    def _siparisler_columns(self, cur) -> set[str]:
        cache = getattr(self, "_siparisler_columns_cache", None)
        if cache is not None:
            return cache
        cur.execute(
            """
            SELECT COLUMN_NAME
            FROM INFORMATION_SCHEMA.COLUMNS
            WHERE TABLE_NAME = 'SIPARISLER'
            """
        )
        cols = {str(row[0]).strip() for row in cur.fetchall() if row and row[0]}
        self._siparisler_columns_cache = cols
        return cols

    def _direct_existing_column(self, cur, candidates: tuple[str, ...], alias: str = "") -> str | None:
        """Index kullanımı için veri içeren mevcut tarih kolonunu doğrudan döndürür."""
        cols = self._siparisler_columns(cur)
        lookup = {str(c).upper(): str(c) for c in cols}
        for cand in candidates:
            real = lookup.get(str(cand).upper())
            if real and self._column_has_real_date_data(cur, real):
                return _quote_col(real, alias)
        return None

    def _column_has_real_date_data(self, cur, col: str) -> bool:
        cache = getattr(self, "_date_column_data_cache", None)
        if cache is None:
            cache = {}
            self._date_column_data_cache = cache
        key = str(col or "").upper()
        if key in cache:
            return cache[key]
        try:
            qcol = _quote_col(col)
            cur.execute(
                f"SELECT TOP 1 1 FROM SIPARISLER WITH (NOLOCK) "
                f"WHERE {qcol} IS NOT NULL AND TRY_CONVERT(DATE, {qcol}) >= '1900-01-02'"
            )
            ok = cur.fetchone() is not None
        except Exception:
            ok = False
        cache[key] = ok
        return ok

    def _best_date_expr(
        self,
        cur,
        direct_candidates: tuple[str, ...],
        text_candidates: tuple[str, ...],
        alias: str = "",
    ) -> str:
        cols = self._siparisler_columns(cur)
        lookup = {str(c).upper(): str(c) for c in cols}

        all_parts: list[str] = []
        for cand in direct_candidates:
            real = lookup.get(str(cand).upper())
            if real:
                all_parts.append(_quote_col(real, alias))

        for cand in text_candidates:
            col = _find_column_case(cols, cand)
            if not col:
                continue
            ref = _quote_col(col, alias)
            val = f"ISNULL(TRY_CAST({ref} AS NVARCHAR(50)), '')"
            all_parts.append(
                "COALESCE("
                f"TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM({val})), ''), 104), "
                f"TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM({val})), ''), 120), "
                f"TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM({val})), ''), 103)"
                ")"
            )
        if not all_parts:
            return "NULL"
        if len(all_parts) == 1:
            return all_parts[0]
        return "COALESCE(" + ", ".join(all_parts) + ")"

    def _siparis_tarih_expr(self, cur, alias: str = "") -> str:
        return self._best_date_expr(
            cur,
            (
                "SIPARISTARIHI_Tarih",
                "SIPARISTARIHI_TARIH",
                "SIPARIS_Tarih",
                "SIPARIS_TARIH",
            ),
            (
                "SIPARISTARIHI",
                "SIPARIS_TARIHI",
                "SIPARIS_TARIH",
            ),
            alias=alias,
        )

    def _onay_date_expr(self, cur, alias: str = "") -> str:
        cols = self._siparisler_columns(cur)
        dash_col = _find_column_case(cols, "DASH_ONAY_DT")
        if dash_col:
            expr = _quote_col(dash_col, alias)
        else:
            expr = self._best_date_expr(
                cur,
                (
                    "ONAY_DT",
                    "ONAYTARIHI_Tarih",
                    "ONAYTARIHI_TARIH",
                ),
                (
                    "ONAYTARIHI",
                    "ONAY_TARIH",
                ),
                alias=alias,
            )
        return f"(CASE WHEN TRY_CONVERT(DATE, {expr}) = '1900-01-01' THEN NULL ELSE {expr} END)"

    def _onay_value_expr(self, cur, alias: str = "") -> str:
        cols = self._siparisler_columns(cur)
        return (
            "UPPER(LTRIM(RTRIM(CAST(ISNULL("
            + _build_text_expr_from_columns(cols, ("ONAY", "ONAY_DURUMU"), alias=alias)
            + ", '') AS NVARCHAR(50)))))"
        )

    def _onay_status_expr(self, cur, alias: str = "") -> str:
        onay_value_expr = self._onay_value_expr(cur, alias=alias)
        return (
            "("
            f"{onay_value_expr} IN ('ONAYLANDI', 'TAMAM', 'ONAY', '1', 'EVET') "
            f"OR {onay_value_expr} LIKE 'TAMAM%'"
            ")"
        )

    def _onay_var_expr(self, cur, alias: str = "") -> str:
        onay_status_expr = self._onay_status_expr(cur, alias=alias)
        onay_date_expr = self._onay_date_expr(cur, alias=alias)
        return (
            "("
            f"{onay_status_expr} "
            f"OR ({onay_date_expr} IS NOT NULL AND {onay_date_expr} >= '1900-01-02')"
            ")"
        )

    def _onay_effective_date_expr(self, cur, alias: str = "") -> str:
        onay_date_expr = self._onay_date_expr(cur, alias=alias)
        onay_status_expr = self._onay_status_expr(cur, alias=alias)
        siparis_tarih_expr = self._siparis_tarih_expr(cur, alias=alias)
        return (
            "COALESCE("
            f"CASE WHEN {onay_date_expr} >= '1900-01-02' THEN {onay_date_expr} END, "
            f"CASE WHEN {onay_status_expr} "
            f"THEN {siparis_tarih_expr} END"
            ")"
        )

    def _stage_datetime_expr(self, cur, date_col: str, text_col: str, alias: str = "") -> str:
        cols = self._siparisler_columns(cur)
        dash_by_date_col = {
            "KESIM_TARIH": "DASH_KESIM_DT",
            "ETIKETTARIH_TARIH": "DASH_ETIKET_DT",
            "MEMBRAN_TARIH": "DASH_MEMBRAN_DT",
            "PAKETLEME_TARIH": "DASH_PAKET_DT",
            "SEVKTARIHI_TARIH": "DASH_SEVK_DT",
        }
        dash_by_text_col = {
            "KESIM": "DASH_KESIM_DT",
            "ETIKETTARIH": "DASH_ETIKET_DT",
            "ETIKET": "DASH_ETIKET_DT",
            "MEMBRAN": "DASH_MEMBRAN_DT",
            "PAKETLEME": "DASH_PAKET_DT",
            "SEVKTARIHI": "DASH_SEVK_DT",
            "SEVK": "DASH_SEVK_DT",
        }
        dash_name = dash_by_date_col.get(str(date_col or "").upper())
        dash_name = dash_name or dash_by_text_col.get(str(text_col or "").upper())
        dash_col = _find_column_case(cols, dash_name or "")
        if dash_col:
            return _nullify_fake_date_expr(_quote_col(dash_col, alias))

        expr = self._best_date_expr(cur, (date_col,), (text_col,), alias=alias)
        return _nullify_fake_date_expr(expr)

    def _package_count_expr(self, cur, alias: str = "") -> str:
        cols = self._siparisler_columns(cur)
        return _build_numeric_expr_from_columns(
            cols,
            (
                "PKADET",
                "PAKETADET",
                "PAKET_ADET",
            ),
            alias=alias,
        )

    def _total_adet_expr(self, cur, alias: str = "") -> str:
        cols = self._siparisler_columns(cur)
        return _build_numeric_expr_from_columns(
            cols,
            (
                "KAPAKADET",
                "ADET",
            ),
            alias=alias,
        )

    def _delivery_type_expr(self, cur, alias: str = "") -> str:
        cols = self._siparisler_columns(cur)
        return _build_text_expr_from_columns(
            cols,
            (
                "TESLIMAT",
                "TESLIMSEKLI",
                "TESLIM_SEKLI",
            ),
            alias=alias,
        )

    def _kargo_case_expr(self, cur, alias: str = "") -> str:
        cols = self._siparisler_columns(cur)
        musteri_raw = _build_text_expr_from_columns(cols, ("MUSTERI", "CARIADI", "MUSTERIADI"), alias=alias)
        teslim_raw = self._delivery_type_expr(cur, alias=alias)
        kargo_raw = _build_text_expr_from_columns(cols, ("KARGO",), alias=alias)
        fark_raw = _build_numeric_expr_from_columns(cols, ("FARK",), alias=alias)
        musteri_expr = f"UPPER(LTRIM(RTRIM(CAST(ISNULL({musteri_raw}, '') AS NVARCHAR(255)))))"
        teslim_expr = f"UPPER(LTRIM(RTRIM(CAST(ISNULL({teslim_raw}, '') AS NVARCHAR(100)))))"
        kargo_expr = f"UPPER(LTRIM(RTRIM(CAST(ISNULL({kargo_raw}, '') AS NVARCHAR(100)))))"
        return (
            "CASE "
            f"WHEN {musteri_expr} LIKE '%ANGEL DICHEV%' THEN 1 "
            f"WHEN {teslim_expr} LIKE '%KARGO%' OR {teslim_expr} LIKE '%CARGO%' THEN 1 "
            f"WHEN {kargo_expr} <> '' AND {kargo_expr} NOT IN ('0','HAYIR','YOK','FAB','FABRIKA','FAB.TESLIM','FABRIKA TESLIM') THEN 1 "
            f"WHEN {fark_raw} = 1 THEN 1 "
            "ELSE 0 END"
        )

    def _is_deadlock_error(self, exc):
        msg = str(exc).lower()
        if "deadlock victim" in msg or "was deadlocked on lock resources" in msg or "(1205)" in msg:
            return True
        for arg in getattr(exc, "args", ()) or ():
            text = str(arg)
            if "1205" in text or "40001" in text:
                return True
        return False

    def _is_lock_timeout_error(self, exc):
        msg = str(exc).lower()
        if "lock request time out period exceeded" in msg or "(1222)" in msg:
            return True
        for arg in getattr(exc, "args", ()) or ():
            text = str(arg)
            if "1222" in text:
                return True
        return False


    def _ensure_dashboard_loading_overlay(self):
        """Büyük orta ekran yükleme paneli kapalı. Sadece küçük progressbar + saniye gösterilir."""
        self._dashboard_loading_panel = None
        self._dashboard_loading_panel_title = None
        self._dashboard_loading_panel_progress = None

    def _dashboard_loading_start(self, message="Ana dashboard yükleniyor"):
        """Ana dashboard için progressbar + geçen saniye göster."""
        if self._is_closing:
            return
        self._dashboard_loading_active = True
        self._dashboard_loading_started = time.perf_counter()
        self._dashboard_loading_message = str(message or "Ana dashboard yükleniyor")
        self._ensure_dashboard_loading_overlay()
        try:
            if self._dashboard_progress_bar is not None:
                self._dashboard_progress_bar.pack(side="right", padx=(0, 8), pady=8)
                self._dashboard_progress_bar.start(12)
            if self._dashboard_progress_label is not None:
                self._dashboard_progress_label.pack(side="right", padx=(0, 8))
            if self.lbl_status_bottom:
                self.lbl_status_bottom.config(text=f"{self._dashboard_loading_message}... 0.0 sn")
            if getattr(self, "_dashboard_loading_panel", None) is not None:
                self._dashboard_loading_panel.place(relx=0.5, y=18, anchor="n", width=560, height=84)
                self._dashboard_loading_panel.lift()
            if getattr(self, "_dashboard_loading_panel_progress", None) is not None:
                self._dashboard_loading_panel_progress.start(12)
            if getattr(self, "_dashboard_loading_panel_title", None) is not None:
                self._dashboard_loading_panel_title.config(text=f"{self._dashboard_loading_message}... | 0.0 sn")
        except Exception:
            pass
        self._dashboard_loading_tick()

    def _dashboard_loading_tick(self):
        if self._is_closing or not getattr(self, "_dashboard_loading_active", False):
            return
        try:
            elapsed = max(0.0, time.perf_counter() - float(self._dashboard_loading_started or time.perf_counter()))
            text = f"⏱ {elapsed:.1f} sn"
            if self._dashboard_progress_label is not None:
                self._dashboard_progress_label.config(text=text)
            if getattr(self, "_dashboard_loading_panel_title", None) is not None:
                self._dashboard_loading_panel_title.config(text=f"{self._dashboard_loading_message}... | {elapsed:.1f} sn")
            if self.lbl_status_bottom:
                self.lbl_status_bottom.config(text=f"{self._dashboard_loading_message}... {elapsed:.1f} sn")
            self._dashboard_loading_after_id = self.root.after(250, self._dashboard_loading_tick)
        except Exception:
            pass

    def _dashboard_loading_stop(self, final_text=None):
        self._dashboard_loading_active = False
        try:
            if self._dashboard_loading_after_id:
                self.root.after_cancel(self._dashboard_loading_after_id)
        except Exception:
            pass
        self._dashboard_loading_after_id = None
        try:
            if self._dashboard_progress_bar is not None:
                self._dashboard_progress_bar.stop()
                self._dashboard_progress_bar.pack_forget()
            if self._dashboard_progress_label is not None:
                self._dashboard_progress_label.pack_forget()
            if getattr(self, "_dashboard_loading_panel_progress", None) is not None:
                self._dashboard_loading_panel_progress.stop()
            if getattr(self, "_dashboard_loading_panel", None) is not None:
                self._dashboard_loading_panel.place_forget()
            if final_text and self.lbl_status_bottom:
                self.lbl_status_bottom.config(text=final_text)
        except Exception:
            pass

    def _run_db_task(self, task, *, error_label="", read_only=False, read_uncommitted=False, query_timeout=None):
        retries, retry_delay = self._db_retry_settings()
        last_exc = None

        for attempt in range(1, retries + 1):
            try:
                with self.db_manager.sql_conn(autocommit=read_only) as conn:
                    if query_timeout is not None:
                        try:
                            conn.timeout = int(query_timeout)
                        except Exception:
                            pass
                    cur = conn.cursor()
                    try:
                        if hasattr(self.db_manager, "configure_cursor_timeout"):
                            self.db_manager.configure_cursor_timeout(cur, timeout=query_timeout)
                        if read_uncommitted:
                            cur.execute("SET TRANSACTION ISOLATION LEVEL READ UNCOMMITTED")
                        else:
                            cur.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
                        return task(conn, cur)
                    finally:
                        try:
                            cur.close()
                        except Exception as e:
                            logger.debug("Cursor kapatma hatası: %s", e)
            except Exception as e:
                last_exc = e
                if not self._is_deadlock_error(e) or attempt >= retries:
                    raise
                wait_seconds = max(retry_delay * attempt, 0.25)
                logger.warning(
                    "%s deadlock nedeniyle yeniden deneniyor (%d/%d, %.1fs): %s",
                    error_label or "SQL",
                    attempt,
                    retries,
                    wait_seconds,
                    e,
                )
                time.sleep(wait_seconds)

        if last_exc is not None:
            raise last_exc

    def _run_worker(self, func, error_label=""):
        if self._is_closing:
            return

        def runner():
            self._inc_worker()
            try:
                if self._is_closing:
                    return
                with self._db_worker_semaphore:
                    if self._is_closing:
                        return
                    func()
            except Exception as e:
                if error_label:
                    logger.exception("%s sorgu hatası: %s", error_label, e)
                else:
                    logger.exception("Worker hatası")
            finally:
                self._dec_worker()

        Thread(target=runner, daemon=True).start()

    def _run_dashboard_worker(self, func):
        """Dashboard must not wait behind stock/maintenance workers."""
        if self._is_closing:
            return
        if getattr(self, "_dashboard_worker_running", False):
            self._dashboard_refresh_queued = True
            return

        self._dashboard_worker_running = True
        self._dashboard_refresh_queued = False

        def runner():
            try:
                if not self._is_closing:
                    func()
            except Exception as e:
                logger.exception("Dashboard sorgu hatası: %s", e)
            finally:
                self._dashboard_worker_running = False
                if bool(getattr(self, "_dashboard_refresh_queued", False)) and not self._is_closing:
                    self._dashboard_refresh_queued = False
                    self._safe_after(self._refresh_all_cards, 250)

        Thread(target=runner, daemon=True).start()

    def _refresh_all_cards(self):
        if self._is_closing:
            return
        if self.rol in self._PRODUCTION_ROLES or self.rol == "ofis":
            return

        # Worker sayısı çok fazlaysa sonraki refresh'e bırak
        with self._worker_lock:
            if self._active_workers >= self.MAX_PARALLEL_DB_WORKERS * 2:
                self._dashboard_refresh_pending = True
                return
            self._dashboard_refresh_pending = False

        start, end = self._parse_dates()
        if not start:
            if not self._is_closing:
                messagebox.showwarning("Uyarı", "Geçerli tarih aralığı girin (gg.aa.yyyy)", parent=self.root)
            return

        now_monotonic = time.monotonic()
        if (now_monotonic - self._last_auto_cancel_check) >= self.AUTO_CANCEL_CHECK_INTERVAL_SEC:
            self._last_auto_cancel_check = now_monotonic
            self._auto_cancel_expired_approvals()

        self._refresh_dashboard_batch(start, end)

        # Stok özeti ana dashboard süresini uzatmasın. 5 dakikada bir arkadan yenilenir.
        try:
            now_stock = time.monotonic()
            if (now_stock - float(getattr(self, "_last_stock_refresh_at", 0.0) or 0.0)) >= float(getattr(self, "_stock_refresh_min_interval", 300.0) or 300.0):
                self._last_stock_refresh_at = now_stock
                self._refresh_stock()
        except Exception:
            self._refresh_stock()

    def _refresh_dashboard_batch(self, start, end):
        self._dashboard_loading_start("Ana dashboard yükleniyor")
        started = time.perf_counter()
        cache_key = (start.strftime("%Y-%m-%d %H:%M:%S"), end.strftime("%Y-%m-%d %H:%M:%S"))

        # Aynı tarih aralığında kısa süreli cache: manuel/otomatik çakışmalarda SQL'i tekrar yorma.
        try:
            cached = getattr(self, "_dashboard_batch_cache", {}).get(cache_key)
            if cached and (time.monotonic() - float(cached.get("ts", 0.0))) <= 90.0:
                data = cached.get("data") or {}
                self._safe_after(lambda d=data: (self._batch_guncelle(d), self._dashboard_loading_stop("Ana dashboard cache'den yüklendi ✓")))
                return
        except Exception:
            pass

        def task():
            if self._is_closing:
                return
            try:
                def db_task(conn, cur):
                    return self._batch_sorgula(cur, start, end)

                data = self._run_db_task(
                    db_task,
                    error_label="Dashboard",
                    read_only=True,
                    read_uncommitted=True,
                    query_timeout=30,
                )
                if self._is_closing:
                    return
                elapsed = time.perf_counter() - started
                try:
                    self._dashboard_batch_cache = {cache_key: {"ts": time.monotonic(), "data": data or {}}}
                    logger.info("Ana dashboard batch tamamlandı: %.2f sn", elapsed)
                except Exception:
                    pass

                def _apply_dashboard_result(d=data, sec=elapsed):
                    self._batch_guncelle(d or {})
                    self._dashboard_loading_stop(f"Ana dashboard güncellendi ✓ ({sec:.1f} sn)")

                self._safe_after(_apply_dashboard_result)
            except Exception as exc:
                err = str(exc)[:80]
                self._safe_after(lambda m=err: self._dashboard_loading_stop(f"Ana dashboard hatası: {m}"))
                raise

        self._run_dashboard_worker(task)

    def _batch_sorgula(self, cur, start, end):
        """Tüm ana dashboard kart verilerini tek connection'da topla."""
        siparis_tarih_expr = self._siparis_tarih_expr(cur)
        onay_var_expr = self._onay_var_expr(cur)
        onay_status_expr = self._onay_status_expr(cur)
        total_adet_expr = self._total_adet_expr(cur)
        kesim_expr = self._stage_datetime_expr(cur, "KESIM_Tarih", "KESIM")
        etiket_expr = self._stage_datetime_expr(cur, "ETIKETTARIH_Tarih", "ETIKETTARIH")
        tutkal_expr = self._stage_datetime_expr(cur, "TUTKAL_Tarih", "TUTKAL")
        membran_expr = self._stage_datetime_expr(cur, "MEMBRAN_Tarih", "MEMBRAN")
        paket_expr = self._stage_datetime_expr(cur, "PAKETLEME_Tarih", "PAKETLEME")
        sevk_expr = self._stage_datetime_expr(cur, "SEVKTARIHI_Tarih", "SEVKTARIHI")
        package_count_expr = self._package_count_expr(cur)
        kargo_case_expr = self._kargo_case_expr(cur)
        kargo_condition = f"{kargo_case_expr}=1"
        fab_condition = f"{kargo_case_expr}=0"
        m2_expr = "ISNULL(TOPLAMM2,ISNULL(M2,0))"
        not_cancelled = "(IPTAL IS NULL OR IPTAL = '' OR LTRIM(RTRIM(IPTAL)) = '')"
        baski_skip = "UPPER(ISNULL(LTRIM(RTRIM(BASKI)),'')) = 'BASILMICAK'"
        result = {}

        try:
            onay_date_fast_expr = self._onay_date_expr(cur)
            where_onay = """
                (((""" + onay_date_fast_expr + """ >= ? AND """ + onay_date_fast_expr + """ < ?)
                OR ((""" + onay_date_fast_expr + """ IS NULL OR """ + onay_date_fast_expr + """ < '1900-01-02')
                    AND """ + onay_status_expr + """
                    AND """ + siparis_tarih_expr + """ >= ? AND """ + siparis_tarih_expr + """ < ?))
                AND (IPTAL IS NULL OR IPTAL = '' OR LTRIM(RTRIM(IPTAL)) = ''))
            """
            cur.execute("""
                SELECT COUNT(*),
                       ISNULL(SUM(ISNULL(TOPLAMM2, ISNULL(M2, 0))), 0),
                       ISNULL(SUM(CASE
                           WHEN ISNULL(DDSDAHILTOPLAM, 0) > 0 THEN DDSDAHILTOPLAM
                           ELSE ISNULL(TOPFIYAT, 0)
                       END), 0),
                       ISNULL(SUM(""" + total_adet_expr + """), 0)
                FROM SIPARISLER
                WHERE """ + where_onay, (start, end, start, end))
            r = cur.fetchone()
            o_adet = int(r[0] or 0)
            o_m2 = float(r[1] or 0)
            o_fiyat = float(r[2] or 0)
            o_kapak = int(float(r[3] or 0))
            o_days = self._count_active_days(cur, onay_date_fast_expr, where_onay, (start, end, start, end))
            o_hiz = self._hourly_speed(o_m2, o_days)

            cur.execute("""
                SELECT ISNULL(SUM(""" + total_adet_expr + """), 0)
                FROM SIPARISLER
                WHERE """ + onay_var_expr + """
                  AND """ + not_cancelled + """
            """)
            rt1 = cur.fetchone()
            cur.execute("""
                SELECT ISNULL(SUM(""" + m2_expr + """), 0),
                       ISNULL(SUM(ISNULL(TOPFIYAT, 0)), 0)
                FROM SIPARISLER
                WHERE """ + onay_var_expr + """
                  AND """ + not_cancelled + """
            """)
            rt2 = cur.fetchone()

            result["onay"] = {
                "adet": format_siparis_kapak_hiz(o_adet, o_kapak, o_hiz),
                "m2": format_m2(o_m2),
                "fiyat": format_currency(o_fiyat),
            }
            result["onay_totals"] = {
                "kapak": format_adet(int(float(rt1[0] or 0))),
                "m2": format_m2(float(rt2[0] or 0)),
                "ucret": format_currency(float(rt2[1] or 0)),
            }
        except Exception as e:
            logger.debug("Batch onay hatası: %s", e)

        try:
            where_kesim = (
                kesim_expr + " IS NOT NULL AND " + kesim_expr + " >= ? AND " + kesim_expr + " < ? AND " + not_cancelled
            )
            cur.execute("""
                SELECT COUNT(*), ISNULL(SUM(""" + m2_expr + """), 0),
                       ISNULL(SUM(""" + total_adet_expr + """), 0)
                FROM SIPARISLER
                WHERE """ + where_kesim, (start, end))
            r = cur.fetchone()
            c_m2 = float(r[1] or 0)
            c_kapak = int(float(r[2] or 0))
            c_days = self._count_active_days(cur, kesim_expr, where_kesim, (start, end))
            c_hiz = self._hourly_speed(c_m2, c_days)

            cur.execute("""
                SELECT COUNT(*), ISNULL(SUM(""" + m2_expr + """), 0)
                FROM SIPARISLER
                WHERE """ + kesim_expr + """ IS NULL
                  AND """ + onay_var_expr + """
                  AND """ + not_cancelled + """
                  AND """ + sevk_expr + """ IS NULL
                  AND """ + siparis_tarih_expr + """ >= '2026-01-01'
            """)
            rb = cur.fetchone()

            result["cnc"] = {
                "adet": format_siparis_kapak_hiz(int(r[0] or 0), c_kapak, c_hiz),
                "m2": format_m2(c_m2),
                "bekleyen_adet": str(int(rb[0] or 0)) if rb else "0",
                "bekleyen": format_m2(float(rb[1] or 0)) if rb else "0 m²",
            }
        except Exception as e:
            logger.debug("Batch cnc hatası: %s", e)

        try:
            where_etiket = (
                etiket_expr + " IS NOT NULL AND " + etiket_expr + " >= ? AND " + etiket_expr + " < ? AND " + not_cancelled
            )
            cur.execute("""
                SELECT COUNT(*), ISNULL(SUM(""" + m2_expr + """), 0),
                       ISNULL(SUM(""" + total_adet_expr + """), 0)
                FROM SIPARISLER
                WHERE """ + where_etiket, (start, end))
            r = cur.fetchone()
            cur.execute("""
                SELECT COUNT(*), ISNULL(SUM(""" + m2_expr + """), 0)
                FROM SIPARISLER
                WHERE """ + kesim_expr + """ IS NOT NULL
                  AND """ + etiket_expr + """ IS NULL
                  AND """ + sevk_expr + """ IS NULL
                  AND """ + not_cancelled + """
                  AND """ + siparis_tarih_expr + """ >= '2026-01-01'
            """)
            rb = cur.fetchone()
            e_days = self._count_active_days(cur, etiket_expr, where_etiket, (start, end))
            result["etiket"] = {
                "adet": format_siparis_kapak_hiz(int(r[0] or 0), int(float(r[2] or 0)), self._hourly_speed(float(r[1] or 0), e_days)),
                "m2": format_m2(float(r[1] or 0)),
                "bekleyen_adet": str(int(rb[0] or 0)) if rb else "0",
                "bekleyen": format_m2(float(rb[1] or 0)) if rb else "0 m²",
            }
        except Exception as e:
            logger.debug("Batch etiket hatası: %s", e)

        try:
            where_membran = (
                membran_expr + " IS NOT NULL AND " + membran_expr + " >= ? AND " + membran_expr + " < ? AND " + not_cancelled
            )
            cur.execute("""
                SELECT COUNT(*), ISNULL(SUM(""" + m2_expr + """), 0),
                       ISNULL(SUM(""" + total_adet_expr + """), 0)
                FROM SIPARISLER
                WHERE """ + where_membran, (start, end))
            r = cur.fetchone()
            cur.execute("""
                SELECT COUNT(*), ISNULL(SUM(""" + m2_expr + """), 0)
                FROM SIPARISLER
                WHERE """ + kesim_expr + """ IS NOT NULL
                  AND """ + etiket_expr + """ IS NOT NULL
                  AND """ + tutkal_expr + """ IS NOT NULL
                  AND """ + membran_expr + """ IS NULL
                  AND """ + sevk_expr + """ IS NULL
                  AND NOT (""" + baski_skip + """)
                  AND """ + not_cancelled + """
                  AND """ + siparis_tarih_expr + """ >= '2026-01-01'
            """)
            rb = cur.fetchone()
            m_days = self._count_active_days(cur, membran_expr, where_membran, (start, end))
            result["membran"] = {
                "adet": format_siparis_kapak_hiz(int(r[0] or 0), int(float(r[2] or 0)), self._hourly_speed(float(r[1] or 0), m_days)),
                "m2": format_m2(float(r[1] or 0)),
                "bekleyen_adet": str(int(rb[0] or 0)) if rb else "0",
                "bekleyen": format_m2(float(rb[1] or 0)) if rb else "0 m²",
            }
        except Exception as e:
            logger.debug("Batch membran hatası: %s", e)

        try:
            where_paket = (
                paket_expr + " IS NOT NULL AND " + paket_expr + " >= ? AND " + paket_expr + " < ? AND " + not_cancelled
            )
            cur.execute("""
                SELECT
                    SUM(CASE WHEN """ + kargo_condition + """ THEN 1 ELSE 0 END),
                    SUM(CASE WHEN """ + kargo_condition + """ THEN """ + m2_expr + """ ELSE 0 END),
                    SUM(CASE WHEN """ + kargo_condition + """ THEN """ + total_adet_expr + """ ELSE 0 END),
                    SUM(CASE WHEN """ + kargo_condition + """ THEN """ + package_count_expr + """ ELSE 0 END),
                    SUM(CASE WHEN """ + fab_condition + """ THEN 1 ELSE 0 END),
                    SUM(CASE WHEN """ + fab_condition + """ THEN """ + m2_expr + """ ELSE 0 END),
                    SUM(CASE WHEN """ + fab_condition + """ THEN """ + total_adet_expr + """ ELSE 0 END),
                    SUM(CASE WHEN """ + fab_condition + """ THEN """ + package_count_expr + """ ELSE 0 END)
                FROM SIPARISLER
                WHERE """ + where_paket, (start, end))
            rp = cur.fetchone()
            p_days = self._count_active_days(cur, paket_expr, where_paket, (start, end))
            k_hiz = self._hourly_speed(float(rp[1] or 0), p_days)
            f_hiz = self._hourly_speed(float(rp[5] or 0), p_days)

            cur.execute("""
                SELECT
                    SUM(CASE WHEN """ + kargo_condition + """ THEN ISNULL(KAPAKADET,1) ELSE 0 END),
                    SUM(CASE WHEN """ + kargo_condition + """ THEN """ + m2_expr + """ ELSE 0 END),
                    SUM(CASE WHEN """ + fab_condition + """ THEN ISNULL(KAPAKADET,1) ELSE 0 END),
                    SUM(CASE WHEN """ + fab_condition + """ THEN """ + m2_expr + """ ELSE 0 END)
                FROM SIPARISLER
                WHERE """ + etiket_expr + """ IS NOT NULL
                  AND (""" + membran_expr + """ IS NOT NULL OR """ + baski_skip + """)
                  AND """ + paket_expr + """ IS NULL
                  AND """ + sevk_expr + """ IS NULL
                  AND """ + not_cancelled + """
                  AND """ + siparis_tarih_expr + """ >= '2026-01-01'
            """)
            rb = cur.fetchone()

            result["paket"] = {
                "kargo": format_m2_siparis_kapak_paket(rp[1] or 0, rp[0] or 0, rp[2] or 0, rp[3] or 0, k_hiz),
                "fabrika": format_m2_siparis_kapak_paket(rp[5] or 0, rp[4] or 0, rp[6] or 0, rp[7] or 0, f_hiz),
                "bekleyen_adet": str(int((rb[0] or 0) + (rb[2] or 0))) if rb else "0",
                "bekleyen_m2": format_m2(float((rb[1] or 0) + (rb[3] or 0))) if rb else "0 m²",
                "kargo_bekleyen_m2": format_m2(float(rb[1] or 0)) if rb else "0 m²",
                "fabrika_bekleyen_m2": format_m2(float(rb[3] or 0)) if rb else "0 m²",
            }
        except Exception as e:
            logger.debug("Batch paket hatası: %s", e)

        try:
            where_sevk = (
                sevk_expr + " >= ? AND " + sevk_expr + " < ? AND " + not_cancelled
            )
            cur.execute("""
                SELECT COUNT(*), ISNULL(SUM(""" + m2_expr + """), 0),
                       ISNULL(SUM(""" + total_adet_expr + """), 0),
                       ISNULL(SUM(""" + package_count_expr + """), 0)
                FROM SIPARISLER
                WHERE """ + where_sevk + """ AND """ + kargo_condition + """
            """, (start, end))
            r_k = cur.fetchone()
            cur.execute("""
                SELECT COUNT(*), ISNULL(SUM(""" + m2_expr + """), 0),
                       ISNULL(SUM(""" + total_adet_expr + """), 0),
                       ISNULL(SUM(""" + package_count_expr + """), 0)
                FROM SIPARISLER
                WHERE """ + where_sevk + """ AND """ + fab_condition + """
            """, (start, end))
            r_f = cur.fetchone()
            s_days = self._count_active_days(cur, sevk_expr, where_sevk, (start, end))
            k_hiz = self._hourly_speed(float(r_k[1] or 0), s_days)
            f_hiz = self._hourly_speed(float(r_f[1] or 0), s_days)

            try:
                ready_days = max(1, int(os.getenv("MODEKS_TESLIME_HAZIR_GUN", "90")))
            except Exception:
                ready_days = 90
            ready_cutoff = (date.today() - timedelta(days=ready_days)).strftime("%Y-%m-%d")
            ready_where = (
                paket_expr + " IS NOT NULL"
                " AND " + paket_expr + " >= '" + ready_cutoff + "'"
                " AND " + sevk_expr + " IS NULL"
                " AND " + not_cancelled +
                " AND (" + siparis_tarih_expr + " IS NULL OR " + siparis_tarih_expr + " >= '" + ready_cutoff + "')"
            )
            cur.execute("""
                SELECT COUNT(*), ISNULL(SUM(""" + m2_expr + """), 0),
                       ISNULL(SUM(""" + total_adet_expr + """), 0),
                       ISNULL(SUM(""" + package_count_expr + """), 0)
                FROM SIPARISLER
                WHERE """ + ready_where + """ AND """ + kargo_condition + """
            """)
            rbk = cur.fetchone()
            cur.execute("""
                SELECT COUNT(*), ISNULL(SUM(""" + m2_expr + """), 0),
                       ISNULL(SUM(""" + total_adet_expr + """), 0),
                       ISNULL(SUM(""" + package_count_expr + """), 0)
                FROM SIPARISLER
                WHERE """ + ready_where + """ AND """ + fab_condition + """
            """)
            rbf = cur.fetchone()

            result["teslimat"] = {
                "kargo": format_m2_siparis_kapak_paket(r_k[1] or 0, r_k[0] or 0, r_k[2] or 0, r_k[3] or 0, k_hiz),
                "fabrika": format_m2_siparis_kapak_paket(r_f[1] or 0, r_f[0] or 0, r_f[2] or 0, r_f[3] or 0, f_hiz),
                "kargo_adet": str(int(r_k[0] or 0)),
                "kargo_m2": format_m2(float(r_k[1] or 0)),
                "fabrika_adet": str(int(r_f[0] or 0)),
                "fabrika_m2": format_m2(float(r_f[1] or 0)),
                "kargo_bekleyen": format_m2_siparis_kapak_paket(rbk[1] or 0, rbk[0] or 0, rbk[2] or 0, rbk[3] or 0),
                "fabrika_bekleyen": format_m2_siparis_kapak_paket(rbf[1] or 0, rbf[0] or 0, rbf[2] or 0, rbf[3] or 0),
                "kargo_bekleyen_adet": str(int(rbk[0] or 0)),
                "kargo_bekleyen_m2": format_m2(float(rbk[1] or 0)),
                "fabrika_bekleyen_adet": str(int(rbf[0] or 0)),
                "fabrika_bekleyen_m2": format_m2(float(rbf[1] or 0)),
            }
        except Exception as e:
            logger.debug("Batch teslimat hatası: %s", e)

        try:
            onay_date_expr = self._onay_effective_date_expr(cur)
            cur.execute("""
                SELECT
                    ISNULL(SUM(ISNULL(KARGOFIYATI,0)), 0),
                    ISNULL(SUM(ISNULL(ACILFIYATI,0)), 0),
                    ISNULL(SUM(ISNULL(M2KAPAKFARKI,0)), 0)
                FROM SIPARISLER
                WHERE """ + onay_date_expr + """ >= ?
                  AND """ + onay_date_expr + """ < ?
                  AND """ + onay_var_expr + """
                  AND (IPTAL IS NULL OR IPTAL = '')
            """, (start, end))
            r1 = cur.fetchone()
            cur.execute("""
                SELECT
                    ISNULL(SUM(ISNULL(KARGOFIYATI,0)), 0),
                    ISNULL(SUM(ISNULL(ACILFIYATI,0)), 0),
                    ISNULL(SUM(ISNULL(M2KAPAKFARKI,0)), 0)
                FROM SIPARISLER
                WHERE """ + onay_var_expr + """
                  AND (IPTAL IS NULL OR IPTAL = '')
            """)
            r2 = cur.fetchone()
            def fmt(row, i): return float(row[i] or 0) if row else 0.0
            result["extra"] = (fmt(r1,0), fmt(r1,1), fmt(r1,2), fmt(r2,0), fmt(r2,1), fmt(r2,2))
        except Exception as e:
            logger.debug("Batch extra hatası: %s", e)

        return result



    def _update_bottleneck_sound_button(self):
        """Dashboard üzerindeki ses aç/kapat bilgisini yeniler."""
        try:
            enabled = _mds_sync_bottleneck_sound_from_db(self.db_manager, default=True)
            if hasattr(self, "_bottleneck_sound_btn") and self._bottleneck_sound_btn is not None and self._bottleneck_sound_btn.winfo_exists():
                _mds_update_sound_button(self._bottleneck_sound_btn)
            if hasattr(self, "_bottleneck_sound_info_lbl") and self._bottleneck_sound_info_lbl.winfo_exists():
                self._bottleneck_sound_info_lbl.config(
                    text="🔊 Ses açık (admin)" if enabled else "🔇 Ses kapalı (admin)",
                    fg="#bbf7d0" if enabled else "#fecaca",
                )
        except Exception:
            pass

    def _toggle_bottleneck_sound(self):
        """Sesli okumayı ve sesli uyarıları admin global olarak aç/kapatır."""
        try:
            if str(getattr(self, "rol", "")).lower() != "admin":
                if self.lbl_status_bottom is not None:
                    self.lbl_status_bottom.config(text="Ses kontrolü sadece admin yetkisinde.")
                return

            current = _mds_db_read_bottleneck_sound_enabled(self.db_manager, default=True)
            _mds_db_write_bottleneck_sound_enabled(self.db_manager, not current)
            self._update_bottleneck_sound_button()
            durum = "AÇIK" if _mds_is_bottleneck_sound_enabled() else "KAPALI"
            if self.lbl_status_bottom is not None:
                self.lbl_status_bottom.config(text=f"Sesli okuma ve uyarılar global: {durum}")
        except Exception:
            logger.debug("Darboğaz ses butonu güncellenemedi", exc_info=True)


    def _send_bottleneck_sound_test(self):
        """Admin: tüm açık ekranlara saat aralığına göre ses testi yollar."""
        try:
            if str(getattr(self, "rol", "")).lower() != "admin":
                if self.lbl_status_bottom is not None:
                    self.lbl_status_bottom.config(text="Ses testi sadece admin yetkisinde.")
                return

            # Test sırasında ses ayarı kapalıysa aç; test duyulsun.
            try:
                _mds_db_write_bottleneck_sound_enabled(self.db_manager, True)
                self._update_bottleneck_sound_button()
            except Exception:
                pass

            msg = _mds_time_based_sound_test_message()
            test_id = _mds_send_global_sound_test(self.db_manager, msg)
            self._last_sound_test_id = test_id
            _mds_speak_text_turkish(msg, beep=True)

            if self.lbl_status_bottom is not None:
                self.lbl_status_bottom.config(text="Ses testi gönderildi: tüm açık operatör ekranları duyacak.")
        except Exception:
            logger.exception("Ses testi gönderilemedi")
            try:
                messagebox.showerror("Ses Testi", "Ses testi gönderilemedi. Logları kontrol edin.", parent=self.root)
            except Exception:
                pass

    def _poll_bottleneck_sound_test(self):
        """Tüm istemciler: adminin gönderdiği ses testini SQL'den yakalar."""
        if getattr(self, "_is_closing", False):
            return

        try:
            test_id = _mds_db_read_setting(self.db_manager, "DARBOGAZ_SES_TEST_ID", "")
            if test_id and test_id != getattr(self, "_last_sound_test_id", ""):
                self._last_sound_test_id = test_id
                msg = _mds_db_read_setting(self.db_manager, "DARBOGAZ_SES_TEST_MESSAGE", "")
                if not msg:
                    msg = _mds_time_based_sound_test_message()
                if _mds_sync_bottleneck_sound_from_db(self.db_manager, default=True):
                    _mds_speak_text_turkish(msg, beep=True)
                if self.lbl_status_bottom is not None:
                    self.lbl_status_bottom.config(text="Admin ses testi alındı.")
        except Exception:
            logger.debug("Ses testi polling hatası", exc_info=True)

        try:
            self.root.after(12000, self._poll_bottleneck_sound_test)
        except Exception:
            pass

    def _open_admin_warning_dialog(self):
        """Admin: tüm birimlere veya tek birime yazılı/sesli uyarı gönderme ekranı."""
        try:
            if str(getattr(self, "rol", "")).lower() != "admin":
                messagebox.showwarning("Yetki", "Uyarı gönderme sadece admin yetkisindedir.", parent=self.root)
                return

            win = tk.Toplevel(self.root)
            win.title("📢 Operatör Uyarısı Gönder")
            win.configure(bg="#111827")
            win.geometry("560x360")
            win.resizable(False, False)
            try:
                win.transient(self.root)
                win.grab_set()
                win.lift()
                win.focus_force()
            except Exception:
                pass

            tk.Label(
                win,
                text="📢 Operatörlere Uyarı Gönder",
                font=("Segoe UI", 16, "bold"),
                fg="#ffffff",
                bg="#111827",
                anchor="w",
            ).pack(fill="x", padx=18, pady=(16, 6))

            tk.Label(
                win,
                text="Hedef birim:",
                font=("Segoe UI", 10, "bold"),
                fg="#cbd5e1",
                bg="#111827",
                anchor="w",
            ).pack(fill="x", padx=18, pady=(8, 2))

            target_items = _mds_admin_warning_targets()
            label_to_key = {label: key for key, label in target_items}
            target_var = tk.StringVar(value="Tüm Birimler")
            target_combo = ttk.Combobox(
                win,
                textvariable=target_var,
                values=[label for _key, label in target_items],
                state="readonly",
                font=("Segoe UI", 11),
                width=28,
            )
            target_combo.pack(fill="x", padx=18, pady=(0, 10))

            tk.Label(
                win,
                text="Mesaj:",
                font=("Segoe UI", 10, "bold"),
                fg="#cbd5e1",
                bg="#111827",
                anchor="w",
            ).pack(fill="x", padx=18, pady=(2, 2))

            txt = tk.Text(
                win,
                height=6,
                font=("Segoe UI", 12),
                bg="#1f2937",
                fg="#ffffff",
                insertbackground="#ffffff",
                relief="flat",
                wrap="word",
                padx=10,
                pady=8,
            )
            txt.pack(fill="both", expand=True, padx=18, pady=(0, 12))
            txt.insert("1.0", "Dikkat arkadaşlar. Lütfen üretim akışını kontrol edelim.")

            btn_row = tk.Frame(win, bg="#111827")
            btn_row.pack(fill="x", padx=18, pady=(0, 16))

            def _send():
                msg = txt.get("1.0", "end").strip()
                if not msg:
                    messagebox.showwarning("Mesaj boş", "Gönderilecek mesajı yaz kral.", parent=win)
                    return

                label = target_var.get()
                target = label_to_key.get(label, "all")
                sender = self._get_sidebar_user_name() if hasattr(self, "_get_sidebar_user_name") else "Admin"
                _mds_send_admin_warning(self.db_manager, target, msg, sender=sender)

                # Admin PC'de de test gibi duyulsun; sıraya girer.
                _mds_speak_text_turkish(f"{_mds_admin_target_label(target)} için uyarı. {msg}", beep=True)

                if self.lbl_status_bottom is not None:
                    self.lbl_status_bottom.config(text=f"Uyarı gönderildi: {_mds_admin_target_label(target)}")
                try:
                    win.destroy()
                except Exception:
                    pass

            tk.Button(
                btn_row,
                text="📢 Gönder",
                command=_send,
                font=("Segoe UI", 11, "bold"),
                bg="#dc2626",
                fg="white",
                activebackground="#b91c1c",
                activeforeground="white",
                relief="flat",
                padx=18,
                pady=8,
                cursor="hand2",
            ).pack(side="right", padx=(8, 0))

            tk.Button(
                btn_row,
                text="Vazgeç",
                command=win.destroy,
                font=("Segoe UI", 10, "bold"),
                bg="#374151",
                fg="#e5e7eb",
                activebackground="#4b5563",
                activeforeground="#ffffff",
                relief="flat",
                padx=16,
                pady=8,
                cursor="hand2",
            ).pack(side="right")
        except Exception:
            logger.exception("Admin uyarı ekranı açılamadı")

    def _show_admin_warning_message(self, message: str, target: str = "all", sender: str = "Admin"):
        """Operatör ekranında admin mesajını büyük kırmızı uyarı olarak gösterir."""
        try:
            msg = str(message or "").strip()
            if not msg:
                return

            try:
                old = getattr(self, "_admin_warning_win", None)
                if old is not None and old.winfo_exists():
                    old.destroy()
            except Exception:
                pass

            win = tk.Toplevel(self.root)
            self._admin_warning_win = win
            win.title("📢 ADMIN UYARISI")
            win.configure(bg="#7f1d1d")
            win.geometry("780x260+80+80")
            try:
                win.attributes("-topmost", True)
                win.lift()
            except Exception:
                pass

            header = f"📢 ADMIN UYARISI — {_mds_admin_target_label(target).upper()}"
            tk.Label(
                win,
                text=header,
                font=("Segoe UI", 20, "bold"),
                bg="#7f1d1d",
                fg="#ffffff",
                padx=18,
                pady=12,
                anchor="w",
            ).pack(fill="x")

            tk.Label(
                win,
                text=msg,
                font=("Segoe UI", 16, "bold"),
                bg="#991b1b",
                fg="#ffffff",
                padx=18,
                pady=18,
                wraplength=720,
                justify="left",
                anchor="w",
            ).pack(fill="both", expand=True, padx=14, pady=(0, 10))

            bottom = tk.Frame(win, bg="#7f1d1d")
            bottom.pack(fill="x", padx=14, pady=(0, 12))

            tk.Label(
                bottom,
                text=f"Gönderen: {sender}",
                font=("Segoe UI", 10, "bold"),
                bg="#7f1d1d",
                fg="#fecaca",
            ).pack(side="left")

            tk.Button(
                bottom,
                text="Anladım",
                command=win.destroy,
                font=("Segoe UI", 10, "bold"),
                bg="#111827",
                fg="white",
                activebackground="#1f2937",
                activeforeground="white",
                relief="flat",
                padx=18,
                pady=7,
                cursor="hand2",
            ).pack(side="right")

            try:
                win.after(90000, lambda: win.destroy() if win.winfo_exists() else None)
            except Exception:
                pass

            # Görsel uyarı da yanıp sönsün.
            try:
                _mds_apply_blink(win, [win], True, "#7f1d1d", alt_bg="#dc2626", interval_ms=500)
            except Exception:
                pass
        except Exception:
            logger.debug("Admin mesaj penceresi gösterilemedi", exc_info=True)

    def _poll_admin_warning_message(self):
        """Tüm istemciler: adminin yazılı uyarısını SQL'den alır."""
        if getattr(self, "_is_closing", False):
            return

        try:
            msg_id = _mds_db_read_setting(self.db_manager, "ADMIN_WARNING_ID", "")
            if msg_id and msg_id != getattr(self, "_last_admin_warning_id", ""):
                target  = _mds_db_read_setting(self.db_manager, "ADMIN_WARNING_TARGET", "all")
                message = _mds_db_read_setting(self.db_manager, "ADMIN_WARNING_MESSAGE", "")
                sender  = _mds_db_read_setting(self.db_manager, "ADMIN_WARNING_SENDER", "Admin")
                self._last_admin_warning_id = msg_id

                if _mds_should_receive_admin_warning(getattr(self, "rol", ""), target):
                    # Kayar yazı olarak üretim formlarına gönder
                    self._push_warning_to_tickers(message, sender, target)
                    # Sesli okuma
                    if _mds_sync_bottleneck_sound_from_db(self.db_manager, default=True):
                        spoken = f"Dikkat dikkat. Yönetim uyarısı. {message}"
                        _mds_speak_text_turkish(spoken, beep=True)
                    if self.lbl_status_bottom is not None:
                        self.lbl_status_bottom.config(text=f"Yönetim mesajı: {message[:60]}")
        except Exception:
            logger.debug("Admin uyarı polling hatası", exc_info=True)

        try:
            self.root.after(10000, self._poll_admin_warning_message)
        except Exception:
            pass

    def _push_warning_to_tickers(self, message: str, sender: str, target: str):
        """Yönetim mesajını açık üretim formlarının kayar yazı şeridine iletir."""
        ticker_text = f"⚠ YÖNETİM ({sender}): {message}   ●   ⚠ YÖNETİM ({sender}): {message}"

        # Hedef → form adı eşleşmesi
        form_map = {
            "all":       ["cnc", "etiket", "membran", "paketleme"],
            "cnc":       ["cnc"],
            "etiket":    ["etiket"],
            "membran":   ["membran"],
            "paketleme": ["paketleme"],
        }
        form_names = form_map.get(str(target).lower(), ["cnc", "etiket", "membran", "paketleme"])

        for form_name in form_names:
            try:
                form = self.form_manager.get_active_form(form_name)
                if form is None:
                    continue
                updater = getattr(form, "_update_ticker_messages", None)
                if callable(updater):
                    form.after(0, lambda f=form, t=ticker_text: f._update_ticker_messages([t]))
            except Exception:
                logger.debug("Ticker güncellenemedi: %s", form_name, exc_info=True)

    def _open_admin_music_dialog(self):
        """Admin: ödül müziği seçip tüm veya seçili birimlere çaldırır."""
        try:
            if str(getattr(self, "rol", "")).lower() != "admin":
                messagebox.showwarning("Yetki", "Müzik yayını sadece admin yetkisindedir.", parent=self.root)
                return

            from tkinter import filedialog

            win = tk.Toplevel(self.root)
            win.title("🎵 Ödül Müziği Yayını")
            win.configure(bg="#111827")
            win.geometry("640x430")
            win.resizable(False, False)
            try:
                win.transient(self.root)
                win.grab_set()
                win.lift()
                win.focus_force()
            except Exception:
                pass

            tk.Label(
                win,
                text="🎵 Ödül Müziği Yayını",
                font=("Segoe UI", 17, "bold"),
                fg="#ffffff",
                bg="#111827",
                anchor="w",
            ).pack(fill="x", padx=18, pady=(16, 6))

            tk.Label(
                win,
                text="Not: Seçilen müzik dosyası operatör PC'lerinde de aynı proje klasöründe assets/music içinde bulunmalı.",
                font=("Segoe UI", 9, "bold"),
                fg="#fbbf24",
                bg="#111827",
                wraplength=590,
                justify="left",
                anchor="w",
            ).pack(fill="x", padx=18, pady=(0, 12))

            target_items = _mds_admin_warning_targets()
            label_to_key = {label: key for key, label in target_items}
            target_var = tk.StringVar(value="Tüm Birimler")

            row1 = tk.Frame(win, bg="#111827")
            row1.pack(fill="x", padx=18, pady=(0, 10))
            tk.Label(row1, text="Hedef:", font=("Segoe UI", 10, "bold"), fg="#cbd5e1", bg="#111827", width=12, anchor="w").pack(side="left")
            ttk.Combobox(
                row1,
                textvariable=target_var,
                values=[label for _key, label in target_items],
                state="readonly",
                font=("Segoe UI", 11),
                width=28,
            ).pack(side="left", fill="x", expand=True)

            file_var = tk.StringVar(value="")
            row2 = tk.Frame(win, bg="#111827")
            row2.pack(fill="x", padx=18, pady=(0, 10))
            tk.Label(row2, text="Müzik:", font=("Segoe UI", 10, "bold"), fg="#cbd5e1", bg="#111827", width=12, anchor="w").pack(side="left")
            file_entry = tk.Entry(row2, textvariable=file_var, font=("Segoe UI", 10), bg="#1f2937", fg="#ffffff", insertbackground="#ffffff", relief="flat")
            file_entry.pack(side="left", fill="x", expand=True, ipady=7, padx=(0, 8))

            def _choose_file():
                music_dir = _mds_music_folder()
                path = filedialog.askopenfilename(
                    parent=win,
                    title="Ödül müziği seç",
                    initialdir=music_dir,
                    filetypes=[
                        ("Müzik dosyaları", "*.mp3 *.wav *.wma *.m4a"),
                        ("MP3", "*.mp3"),
                        ("WAV", "*.wav"),
                        ("Tüm dosyalar", "*.*"),
                    ],
                )
                if path:
                    file_var.set(_mds_make_music_relative(path))

            tk.Button(
                row2,
                text="Seç",
                command=_choose_file,
                font=("Segoe UI", 10, "bold"),
                bg="#2563eb",
                fg="white",
                relief="flat",
                padx=12,
                pady=6,
                cursor="hand2",
            ).pack(side="left")

            duration_map = {
                "10 dk": 10 * 60,
                "30 dk": 30 * 60,
                "60 dk": 60 * 60,
                "180 dk": 180 * 60,
            }
            duration_var = tk.StringVar(value="10 dk")
            row3 = tk.Frame(win, bg="#111827")
            row3.pack(fill="x", padx=18, pady=(0, 10))
            tk.Label(row3, text="Süre:", font=("Segoe UI", 10, "bold"), fg="#cbd5e1", bg="#111827", width=12, anchor="w").pack(side="left")
            ttk.Combobox(
                row3,
                textvariable=duration_var,
                values=list(duration_map.keys()),
                state="readonly",
                font=("Segoe UI", 11),
                width=20,
            ).pack(side="left")

            example = tk.Text(win, height=5, font=("Segoe UI", 10), bg="#0f172a", fg="#cbd5e1", relief="flat", wrap="word", padx=10, pady=8)
            example.pack(fill="both", expand=True, padx=18, pady=(6, 12))
            example.insert("1.0", "Öneri:\n1) Proje klasöründe assets/music klasörü oluştur.\n2) Telifsiz mp3 dosyalarını buraya koy.\n3) Admin buradan seçip ilgili birime çaldırır.\n4) Darboğaz/anons gelirse müzik otomatik durur.")
            example.configure(state="disabled")

            btn_row = tk.Frame(win, bg="#111827")
            btn_row.pack(fill="x", padx=18, pady=(0, 16))

            def _selected_target():
                return label_to_key.get(target_var.get(), "all")

            def _play():
                path = file_var.get().strip()
                resolved = _mds_resolve_music_path(path)
                if not path or not os.path.exists(resolved):
                    messagebox.showwarning(
                        "Müzik bulunamadı",
                        "Müzik dosyası bulunamadı. Dosyayı proje klasöründeki assets/music içine koyup tekrar seç kral.",
                        parent=win,
                    )
                    return

                try:
                    target = _selected_target()
                    seconds = duration_map.get(duration_var.get(), 120)
                    sender = self._get_sidebar_user_name() if hasattr(self, "_get_sidebar_user_name") else "Admin"
                    try:
                        msg_id = _mds_send_admin_music(self.db_manager, target, "start", path, seconds, sender=sender)
                        self._last_admin_music_id = msg_id
                    except Exception:
                        pass
                    if _mds_should_receive_music(getattr(self, "rol", ""), target):
                        _mds_start_music_local(path, seconds=seconds, volume=70)
                    try:
                        if self.lbl_status_bottom is not None:
                            self.lbl_status_bottom.config(text=f"Ödül müziği gönderildi: {_mds_admin_target_label(target)}")
                    except Exception:
                        pass
                except Exception:
                    pass

            def _stop():
                try:
                    target = _selected_target()
                    sender = self._get_sidebar_user_name() if hasattr(self, "_get_sidebar_user_name") else "Admin"
                    try:
                        msg_id = _mds_send_admin_music(self.db_manager, target, "stop", "", 0, sender=sender)
                        self._last_admin_music_id = msg_id
                    except Exception:
                        pass
                    if _mds_should_receive_music(getattr(self, "rol", ""), target):
                        _mds_stop_music_local()
                    try:
                        if self.lbl_status_bottom is not None:
                            self.lbl_status_bottom.config(text=f"Müzik durdurma gönderildi: {_mds_admin_target_label(target)}")
                    except Exception:
                        pass
                except Exception:
                    pass

            tk.Button(
                btn_row,
                text="⏹ Müziği Durdur",
                command=_stop,
                font=("Segoe UI", 10, "bold"),
                bg="#4b5563",
                fg="#ffffff",
                activebackground="#374151",
                activeforeground="#ffffff",
                relief="flat",
                padx=16,
                pady=8,
                cursor="hand2",
            ).pack(side="left")

            tk.Button(
                btn_row,
                text="🎵 Çal",
                command=_play,
                font=("Segoe UI", 11, "bold"),
                bg="#0f766e",
                fg="white",
                activebackground="#0d9488",
                activeforeground="white",
                relief="flat",
                padx=22,
                pady=8,
                cursor="hand2",
            ).pack(side="right")

            tk.Button(
                btn_row,
                text="Vazgeç",
                command=win.destroy,
                font=("Segoe UI", 10, "bold"),
                bg="#374151",
                fg="#e5e7eb",
                activebackground="#4b5563",
                activeforeground="#ffffff",
                relief="flat",
                padx=16,
                pady=8,
                cursor="hand2",
            ).pack(side="right", padx=(0, 8))
        except Exception:
            logger.exception("Müzik paneli açılamadı")

    def _poll_admin_music_broadcast(self):
        """Tüm istemciler: admin ödül müziği komutlarını SQL'den alır."""
        if getattr(self, "_is_closing", False):
            return

        try:
            msg_id = _mds_db_read_setting(self.db_manager, "ADMIN_MUSIC_ID", "")
            if msg_id and msg_id != getattr(self, "_last_admin_music_id", ""):
                self._last_admin_music_id = msg_id
                target = _mds_db_read_setting(self.db_manager, "ADMIN_MUSIC_TARGET", "all")
                action = _mds_db_read_setting(self.db_manager, "ADMIN_MUSIC_ACTION", "start")
                path = _mds_db_read_setting(self.db_manager, "ADMIN_MUSIC_PATH", "")
                seconds_txt = _mds_db_read_setting(self.db_manager, "ADMIN_MUSIC_SECONDS", "600")
                try:
                    seconds = int(seconds_txt or "600")
                except Exception:
                    seconds = 600

                if _mds_should_receive_music(getattr(self, "rol", ""), target):
                    if str(action).lower() == "stop":
                        _mds_stop_music_local()
                        if self.lbl_status_bottom is not None:
                            self.lbl_status_bottom.config(text="Admin müziği durdurdu.")
                    else:
                        def _modeks_music_intro_worker(_path=path, _seconds=seconds):
                            try:
                                _mds_speak_text_turkish(
                                    "Ödül müziği başlıyor. Tebrikler arkadaşlar.",
                                    beep=False,
                                    stop_music=False,
                                    blocking=True,
                                )
                            except Exception:
                                pass
                            try:
                                _mds_start_music_local(_path, seconds=_seconds, volume=70)
                            except Exception:
                                logger.debug("Ödül müziği arka plan başlatma hatası", exc_info=True)

                        Thread(target=_modeks_music_intro_worker, daemon=True).start()
                        ok = True
                        if self.lbl_status_bottom is not None:
                            self.lbl_status_bottom.config(
                                text="Ödül müziği başladı." if ok else "Müzik dosyası bu PC'de bulunamadı."
                            )
        except Exception:
            logger.debug("Müzik yayını polling hatası", exc_info=True)

        try:
            self.root.after(10000, self._poll_admin_music_broadcast)
        except Exception:
            pass


    def _ensure_tts_dictionary_button(self):
        """Üst barda veya sağ üstte Ses Sözlüğü butonunu kesin ekler."""
        try:
            if getattr(self, "_mds_tts_dict_button_installed", False):
                return

            import tkinter as _tk

            parent = None
            candidates = []

            def walk(w, depth=0):
                if depth > 10:
                    return
                try:
                    for child in w.winfo_children():
                        try:
                            txt = str(child.cget("text") or "")
                        except Exception:
                            txt = ""
                        if "Ses Testi" in txt or "Ses Açık" in txt or "Ses Kapalı" in txt or "Asistan" in txt:
                            try:
                                candidates.append(child.master)
                            except Exception:
                                pass
                        walk(child, depth + 1)
                except Exception:
                    pass

            walk(self.root)
            if candidates:
                parent = candidates[0]
            else:
                parent = self.root

            btn = _tk.Button(
                parent,
                text="📖 Ses Sözlüğü",
                bg="#7c3aed",
                fg="white",
                activebackground="#6d28d9",
                activeforeground="white",
                relief="flat",
                font=("Segoe UI", 9, "bold"),
                padx=10,
                pady=6,
                cursor="hand2",
                command=self._open_tts_abbreviation_form,
            )

            placed = False
            try:
                btn.pack(side="left", padx=4, pady=4)
                placed = True
            except Exception:
                pass

            if not placed:
                try:
                    btn.place(relx=1.0, x=-170, y=48, anchor="ne")
                    placed = True
                except Exception:
                    pass

            self._mds_tts_dict_button_installed = True
            self._mds_tts_dict_button = btn
        except Exception:
            pass


    def _open_tts_abbreviation_form(self):
        """Admin/operator TTS kısaltma sözlüğü düzenleme formu."""
        try:
            from ui.tts_abbreviation_form import open_tts_abbreviation_form, apply_rules_to_text

            def _speak_preview(text):
                try:
                    _mds_speak_text_turkish(apply_rules_to_text(text), beep=False, stop_music=False, blocking=False)
                except Exception:
                    _mds_speak_text_turkish(str(text or ""), beep=False, stop_music=False, blocking=False)

            win = open_tts_abbreviation_form(self.root, speak_callback=_speak_preview)
            try:
                win.lift()
                win.focus_force()
            except Exception:
                pass
            return win
        except Exception as exc:
            logger.exception("Ses okuma sözlüğü formu açılamadı")
            try:
                messagebox.showerror("Ses Okuma Sözlüğü", f"Form açılamadı:\n{exc}", parent=self.root)
            except Exception:
                pass
            return None


    def _open_tts_voice_selector(self):
        """Admin: Türkçe Neural ses seçimi."""
        try:
            if str(getattr(self, "rol", "")).lower() != "admin":
                return

            win = tk.Toplevel(self.root)
            win.title("Seslendirici Seç")
            win.configure(bg="#111827")
            win.resizable(False, False)
            win.transient(self.root)
            win.grab_set()

            tk.Label(
                win,
                text="Türkçe Neural Ses Seçimi",
                font=("Segoe UI", 15, "bold"),
                bg="#111827",
                fg="#f8fafc",
            ).pack(fill="x", padx=22, pady=(18, 6))

            tk.Label(
                win,
                text="Ses Testi, Uyarı Gönder ve Darboğaz sesleri bu seçimle okunur.",
                font=("Segoe UI", 9),
                bg="#111827",
                fg="#cbd5e1",
                wraplength=430,
                justify="left",
            ).pack(fill="x", padx=22, pady=(0, 12))

            current_voice = _mds_get_tts_voice(self.db_manager)
            voice_var = tk.StringVar(value=current_voice)

            body = tk.Frame(win, bg="#111827")
            body.pack(fill="both", expand=True, padx=22, pady=6)

            for label, voice in _mds_tts_voice_options():
                rb = tk.Radiobutton(
                    body,
                    text=f"{label}  ({voice})",
                    variable=voice_var,
                    value=voice,
                    bg="#111827",
                    fg="#e5e7eb",
                    selectcolor="#1f2937",
                    activebackground="#111827",
                    activeforeground="#ffffff",
                    font=("Segoe UI", 10, "bold"),
                    anchor="w",
                )
                rb.pack(fill="x", pady=4)

            btns = tk.Frame(win, bg="#111827")
            btns.pack(fill="x", padx=22, pady=(14, 18))

            def _test():
                voice = _mds_set_tts_voice(self.db_manager, voice_var.get())
                _mds_speak_text_turkish(
                    f"MODEKS ses testi. Seçilen ses: {_mds_tts_voice_label(voice)}.",
                    beep=False,
                )

            def _save():
                voice = _mds_set_tts_voice(self.db_manager, voice_var.get())
                try:
                    if self.lbl_status_bottom is not None:
                        self.lbl_status_bottom.config(text=f"Seslendirici seçildi: {_mds_tts_voice_label(voice)}")
                except Exception:
                    pass
                messagebox.showinfo("Ses Seçimi", f"Seçilen ses:\\n{_mds_tts_voice_label(voice)}\\n{voice}", parent=win)
                win.destroy()

            tk.Button(
                btns,
                text="🔊 Test Et",
                command=_test,
                bg="#2563eb",
                fg="white",
                relief="flat",
                padx=14,
                pady=7,
                font=("Segoe UI", 10, "bold"),
            ).pack(side="left")

            tk.Button(
                btns,
                text="Kaydet",
                command=_save,
                bg="#16a34a",
                fg="white",
                relief="flat",
                padx=18,
                pady=7,
                font=("Segoe UI", 10, "bold"),
            ).pack(side="right", padx=(8, 0))

            tk.Button(
                btns,
                text="Kapat",
                command=win.destroy,
                bg="#4b5563",
                fg="white",
                relief="flat",
                padx=14,
                pady=7,
                font=("Segoe UI", 10, "bold"),
            ).pack(side="right")

            try:
                win.update_idletasks()
                x = self.root.winfo_x() + 160
                y = self.root.winfo_y() + 120
                win.geometry(f"+{x}+{y}")
            except Exception:
                pass

        except Exception:
            logger.debug("Seslendirici seçim penceresi açılamadı", exc_info=True)

    def _update_bottleneck_alarm_button(self):
        """Admin üst barındaki darboğaz açık/kapalı butonunu günceller."""
        try:
            enabled = _mds_db_read_bottleneck_alarm_enabled(self.db_manager, default=True)
            btn = getattr(self, "_bottleneck_alarm_toggle_btn", None)
            if btn is not None and btn.winfo_exists():
                if enabled:
                    btn.config(text="🚨 Darboğaz Açık", bg="#dc2626", activebackground="#b91c1c")
                else:
                    btn.config(text="🔕 Darboğaz Kapalı", bg="#4b5563", activebackground="#374151")
        except Exception:
            pass

    def _toggle_bottleneck_alarm_enabled(self):
        """Admin: darboğaz uyarı sistemini global aç/kapat."""
        try:
            if str(getattr(self, "rol", "")).lower() != "admin":
                return
            current = _mds_db_read_bottleneck_alarm_enabled(self.db_manager, default=True)
            _mds_db_write_bottleneck_alarm_enabled(self.db_manager, not current)
            self._update_bottleneck_alarm_button()
            durum = "AÇIK" if not current else "KAPALI"
            if self.lbl_status_bottom is not None:
                self.lbl_status_bottom.config(text=f"Darboğaz uyarı sistemi global: {durum}")
            self._refresh_all_cards()
        except Exception:
            logger.debug("Darboğaz uyarı aç/kapat hatası", exc_info=True)

    def _open_bottleneck_limits_dialog(self):
        """Admin: tüm alanlar için m² darboğaz limitlerini ayarlar."""
        try:
            if str(getattr(self, "rol", "")).lower() != "admin":
                messagebox.showwarning("Yetki", "Darboğaz limit ayarı sadece admin yetkisindedir.", parent=self.root)
                return

            win = tk.Toplevel(self.root)
            win.title("⚙️ Darboğaz Limit Ayarları")
            win.configure(bg="#111827")
            win.geometry("560x520")
            win.resizable(False, False)
            try:
                win.transient(self.root)
                win.grab_set()
                win.lift()
                win.focus_force()
            except Exception:
                pass

            tk.Label(
                win,
                text="⚙️ Darboğaz Limit Ayarları",
                font=("Segoe UI", 17, "bold"),
                fg="#ffffff",
                bg="#111827",
                anchor="w",
            ).pack(fill="x", padx=18, pady=(16, 6))

            tk.Label(
                win,
                text="Her alan için m² limiti gir. Örnek: Paketleme 100 ise 100 m² üstünde kırmızı darboğaz uyarısı aktif olur.",
                font=("Segoe UI", 10, "bold"),
                fg="#fbbf24",
                bg="#111827",
                wraplength=510,
                justify="left",
                anchor="w",
            ).pack(fill="x", padx=18, pady=(0, 12))

            alarm_var = tk.BooleanVar(value=_mds_db_read_bottleneck_alarm_enabled(self.db_manager, default=True))
            chk = tk.Checkbutton(
                win,
                text="Darboğaz uyarı sistemi aktif",
                variable=alarm_var,
                font=("Segoe UI", 12, "bold"),
                bg="#111827",
                fg="#ffffff",
                selectcolor="#1f2937",
                activebackground="#111827",
                activeforeground="#ffffff",
                cursor="hand2",
            )
            chk.pack(fill="x", padx=18, pady=(0, 12))

            form = tk.Frame(win, bg="#111827")
            form.pack(fill="both", expand=True, padx=18, pady=(0, 12))

            entries = {}
            for row, (key, label) in enumerate(_mds_bottleneck_stage_labels()):
                tk.Label(
                    form,
                    text=label,
                    font=("Segoe UI", 11, "bold"),
                    fg="#e5e7eb",
                    bg="#111827",
                    anchor="w",
                ).grid(row=row, column=0, sticky="ew", pady=6)

                var = tk.StringVar(value=str(int(round(_mds_db_read_bottleneck_limit(self.db_manager, key)))))
                ent = tk.Entry(
                    form,
                    textvariable=var,
                    font=("Segoe UI", 11, "bold"),
                    bg="#1f2937",
                    fg="#ffffff",
                    insertbackground="#ffffff",
                    relief="flat",
                    justify="right",
                    width=10,
                )
                ent.grid(row=row, column=1, sticky="e", padx=(10, 6), pady=6, ipady=5)

                tk.Label(
                    form,
                    text="m²",
                    font=("Segoe UI", 11, "bold"),
                    fg="#93c5fd",
                    bg="#111827",
                ).grid(row=row, column=2, sticky="w", pady=6)

                entries[key] = var

            form.columnconfigure(0, weight=1)

            btn_row = tk.Frame(win, bg="#111827")
            btn_row.pack(fill="x", padx=18, pady=(0, 16))

            def _save():
                try:
                    _mds_db_write_bottleneck_alarm_enabled(self.db_manager, bool(alarm_var.get()))
                    for key, var in entries.items():
                        raw = var.get().strip().replace(",", ".")
                        value = float(raw)
                        if value <= 0:
                            raise ValueError
                        _mds_db_write_bottleneck_limit(self.db_manager, key, value)

                    self._update_bottleneck_alarm_button()
                    if self.lbl_status_bottom is not None:
                        self.lbl_status_bottom.config(text="Darboğaz limitleri kaydedildi.")
                    try:
                        win.destroy()
                    except Exception:
                        pass
                    self._refresh_all_cards()
                except Exception:
                    messagebox.showerror(
                        "Limit hatası",
                        "Limitler pozitif sayı olmalı. Örnek: 100 veya 75,5",
                        parent=win,
                    )

            def _defaults():
                for key, var in entries.items():
                    var.set(str(int(round(_mds_default_bottleneck_limit(key)))))

            tk.Button(
                btn_row,
                text="Varsayılan",
                command=_defaults,
                font=("Segoe UI", 10, "bold"),
                bg="#374151",
                fg="#e5e7eb",
                activebackground="#4b5563",
                activeforeground="#ffffff",
                relief="flat",
                padx=16,
                pady=8,
                cursor="hand2",
            ).pack(side="left")

            tk.Button(
                btn_row,
                text="Kaydet",
                command=_save,
                font=("Segoe UI", 11, "bold"),
                bg="#16a34a",
                fg="white",
                activebackground="#15803d",
                activeforeground="white",
                relief="flat",
                padx=22,
                pady=8,
                cursor="hand2",
            ).pack(side="right")

            tk.Button(
                btn_row,
                text="Vazgeç",
                command=win.destroy,
                font=("Segoe UI", 10, "bold"),
                bg="#4b5563",
                fg="#e5e7eb",
                activebackground="#374151",
                activeforeground="#ffffff",
                relief="flat",
                padx=16,
                pady=8,
                cursor="hand2",
            ).pack(side="right", padx=(0, 8))
        except Exception:
            logger.exception("Darboğaz limit ayar ekranı açılamadı")

    def _open_current_bottleneck_form(self):
        """Darboğaz panelindeki ilgili üretim formunu aç."""
        key = getattr(self, "_current_bottleneck_key", None)
        try:
            if key == "cnc":
                self._open_cnc()
            elif key == "etiket":
                self._open_etiket()
            elif key == "membran":
                self._open_membran()
            elif key == "paketleme":
                self._open_paketleme()
            elif key in ("kargo", "fabrika"):
                self._open_teslime_hazir()
        except Exception:
            logger.exception("Darboğaz form yönlendirme hatası")

    def _update_bottleneck_panel(self, data):
        """Ana dashboard üzerinde en büyük bekleyen işi tek uyarı panelinde göster."""
        try:
            self._update_bottleneck_sound_button()
            self._update_bottleneck_alarm_button()
            alarm_enabled = _mds_db_read_bottleneck_alarm_enabled(self.db_manager, default=True)
            if not alarm_enabled:
                if hasattr(self, "_bottleneck_panel"):
                    self._current_bottleneck_key = None
                    self.card_vars["bottleneck_text"].set("🔕 Darboğaz uyarı sistemi kapalı (admin). Limitler kaydedildi, alarm devre dışı.")
                    self.card_vars["bottleneck_detail"].set("Admin panelinden tekrar açılabilir")
                    self._bottleneck_panel.config(bg="#374151", highlightthickness=0)
                    self._bottleneck_title_lbl.config(bg="#374151", fg="#e5e7eb")
                    self._bottleneck_detail_lbl.config(bg="#374151", fg="#cbd5e1")
                    try:
                        _mds_apply_blink(
                            self._bottleneck_panel,
                            [self._bottleneck_panel, self._bottleneck_title_lbl, self._bottleneck_detail_lbl],
                            False,
                            "#374151",
                        )
                        _mds_stop_bottleneck_voice(None)
                    except Exception:
                        pass
                return
            candidates = []

            def add(stage_key, title, count_value, m2_value):
                count = _mds_to_int(count_value)
                m2 = _mds_to_float(m2_value)
                limit = _mds_db_read_bottleneck_limit(self.db_manager, stage_key)
                ratio = (float(m2) / max(float(limit), 1.0)) if (m2 > 0 or count > 0) else 0.0
                if count > 0 or m2 > 0:
                    candidates.append({
                        "key": stage_key,
                        "title": title,
                        "count": count,
                        "m2": m2,
                        "limit": limit,
                        "ratio": ratio,
                        "score": ratio + (float(count) * 0.005),
                    })

            if "cnc" in data:
                add("cnc", "CNC Kesim", data["cnc"].get("bekleyen_adet"), data["cnc"].get("bekleyen"))
            if "etiket" in data:
                add("etiket", "Etiket / Palet", data["etiket"].get("bekleyen_adet"), data["etiket"].get("bekleyen"))
            if "membran" in data:
                add("membran", "Membran", data["membran"].get("bekleyen_adet"), data["membran"].get("bekleyen"))
            if "paket" in data:
                add("paketleme", "Paketleme", data["paket"].get("bekleyen_adet"), data["paket"].get("bekleyen_m2"))
            if "teslimat" in data:
                add("kargo", "Kargo Teslim", data["teslimat"].get("kargo_bekleyen_adet"), data["teslimat"].get("kargo_bekleyen_m2"))
                add("fabrika", "Fabrika Teslim", data["teslimat"].get("fabrika_bekleyen_adet"), data["teslimat"].get("fabrika_bekleyen_m2"))

            if not hasattr(self, "_bottleneck_panel"):
                return

            if not candidates:
                self._current_bottleneck_key = None
                self.card_vars["bottleneck_text"].set("✅ Darboğaz yok — üretim akışı dengeli görünüyor.")
                self.card_vars["bottleneck_detail"].set("Bekleyen kritik hat yok")
                self._bottleneck_panel.config(bg="#14532d", highlightthickness=0)
                self._bottleneck_title_lbl.config(bg="#14532d", fg="#dcfce7")
                self._bottleneck_detail_lbl.config(bg="#14532d", fg="#bbf7d0")
                try:
                    _mds_apply_blink(
                        self._bottleneck_panel,
                        [self._bottleneck_panel, self._bottleneck_title_lbl, self._bottleneck_detail_lbl],
                        False,
                        "#14532d",
                    )
                    _mds_stop_bottleneck_voice(None)
                except Exception:
                    pass
                try:
                    self._bottleneck_go_btn.pack_forget()
                except Exception:
                    pass
                return

            candidates.sort(key=lambda x: (x["score"], x["m2"], x["count"]), reverse=True)
            top = candidates[0]
            level = _mds_level_for_backlog(top["count"], top["m2"], limit_m2=top.get("limit"))
            self._current_bottleneck_key = top["key"]

            if level == "critical":
                bg, fg, dfg = "#7f1d1d", "#ffffff", "#fecaca"
                prefix = "🚨 DARBOĞAZ VAR"
                action = "Öncelik bu hatta. Ekip desteği verilsin; boş beklemek yok."
            elif level == "warning":
                bg, fg, dfg = "#92400e", "#fff7ed", "#fed7aa"
                prefix = "⚠️ YOĞUNLUK ARTIYOR"
                action = "Planı sıkı tutalım, iş bekletmeyelim."
            else:
                bg, fg, dfg = "#1e3a8a", "#dbeafe", "#bfdbfe"
                prefix = "ℹ️ TAKİPTE"
                action = "Akış var ama kontrol edilmeli."

            due_text = ""
            try:
                due_count, due_m2, _due_kapak, due_min_days = _mds_fetch_stage_due_soon(self.db_manager, top["key"], days=5)
                if due_count > 0:
                    days_txt = "BUGÜN" if due_min_days == 0 else (f"{due_min_days} gün" if due_min_days is not None else "5 gün")
                    due_text = f"  ⏰ Teslimine {days_txt} kalan {due_count} iş / {_mds_fmt_m2(due_m2)} var."
                    if level in ("normal", "watch"):
                        level = "warning"
                        bg, fg, dfg = "#92400e", "#fff7ed", "#fed7aa"
                        prefix = "⚠️ TESLİM UYARISI"
                    if due_min_days is not None and due_min_days <= 1:
                        level = "critical"
                        bg, fg, dfg = "#7f1d1d", "#ffffff", "#fecaca"
                        prefix = "🚨 ACİL TESLİM UYARISI"
            except Exception:
                due_text = ""

            self.card_vars["bottleneck_text"].set(
                f"{prefix}: {top['title']} — {top['count']} iş / {_mds_fmt_m2(top['m2'])}. "
                f"Limit: {_mds_fmt_m2(top.get('limit', 0))}. {action}{due_text}"
            )

            top3 = candidates[:3]
            detail = "  |  ".join(
                f"{i+1}) {x['title']}: {_mds_fmt_m2(x['m2'])} / limit {_mds_fmt_m2(x.get('limit', 0))}"
                for i, x in enumerate(top3)
            )
            self.card_vars["bottleneck_detail"].set(detail)

            self._bottleneck_panel.config(bg=bg, highlightthickness=3, highlightbackground=("#ff0000" if level == "critical" else "#f97316" if level == "warning" else bg))
            self._bottleneck_title_lbl.config(bg=bg, fg=fg)
            self._bottleneck_detail_lbl.config(bg=bg, fg=dfg)
            try:
                if level in ("critical", "warning"):
                    _mds_apply_blink(
                        self._bottleneck_panel,
                        [self._bottleneck_panel, self._bottleneck_title_lbl, self._bottleneck_detail_lbl],
                        True,
                        bg,
                        alt_bg=("#dc2626" if level == "critical" else "#ea580c"),
                        interval_ms=500,
                    )
                    _mds_beep_and_speak(top["title"], level, top["count"], top["m2"], db_manager=self.db_manager)
                else:
                    _mds_apply_blink(
                        self._bottleneck_panel,
                        [self._bottleneck_panel, self._bottleneck_title_lbl, self._bottleneck_detail_lbl],
                        False,
                        bg,
                    )
            except Exception:
                pass
            try:
                if not self._bottleneck_go_btn.winfo_ismapped():
                    self._bottleneck_go_btn.pack(side="right", padx=(6, 0), pady=0)
            except Exception:
                pass
        except Exception:
            logger.debug("Darboğaz paneli güncellenemedi", exc_info=True)


    def _batch_guncelle(self, data):
        """Tüm kartları tek seferde güncelle"""
        try:
            if "onay" in data:
                for k, v in [("onay_adet", data["onay"]["adet"]), ("onay_m2", data["onay"]["m2"]), ("onay_fiyat", data["onay"]["fiyat"])]:
                    if k in self.card_vars:
                        self.card_vars[k].set(v)
            if "onay_totals" in data:
                for k, v in [
                    ("onay_tum_kapak", data["onay_totals"]["kapak"]),
                    ("onay_tum_m2", data["onay_totals"]["m2"]),
                    ("onay_tum_ucret", data["onay_totals"]["ucret"]),
                ]:
                    if k in self.card_vars:
                        self.card_vars[k].set(v)
            if "cnc" in data:
                for k, v in [("cnc_kesilen_adet", data["cnc"]["adet"]), ("cnc_kesilen_m2", data["cnc"]["m2"])]:
                    if k in self.card_vars:
                        self.card_vars[k].set(v)
                if "cnc_bekleyen_adet" in self.card_vars and "bekleyen_adet" in data["cnc"]:
                    self.card_vars["cnc_bekleyen_adet"].set(data["cnc"]["bekleyen_adet"])
                if "cnc_bekleyen_m2" in self.card_vars and "bekleyen" in data["cnc"]:
                    self.card_vars["cnc_bekleyen_m2"].set(data["cnc"]["bekleyen"])
            if "etiket" in data:
                for k, v in [("etk_yapilan_adet", data["etiket"]["adet"]), ("etk_yapilan_m2", data["etiket"]["m2"])]:
                    if k in self.card_vars:
                        self.card_vars[k].set(v)
                if "etk_bekleyen_adet" in self.card_vars and "bekleyen_adet" in data["etiket"]:
                    self.card_vars["etk_bekleyen_adet"].set(data["etiket"]["bekleyen_adet"])
                if "etk_bekleyen_m2" in self.card_vars and "bekleyen" in data["etiket"]:
                    self.card_vars["etk_bekleyen_m2"].set(data["etiket"]["bekleyen"])
            if "membran" in data:
                for k, v in [("mem_yapilan_adet", data["membran"]["adet"]), ("mem_yapilan_m2", data["membran"]["m2"])]:
                    if k in self.card_vars:
                        self.card_vars[k].set(v)
                if "mem_bekleyen_adet" in self.card_vars and "bekleyen_adet" in data["membran"]:
                    self.card_vars["mem_bekleyen_adet"].set(data["membran"]["bekleyen_adet"])
                if "mem_bekleyen_m2" in self.card_vars and "bekleyen" in data["membran"]:
                    self.card_vars["mem_bekleyen_m2"].set(data["membran"]["bekleyen"])
            if "paket" in data:
                for k, v in [("pkt_kargo_ozet", data["paket"]["kargo"]), ("pkt_fabrika_ozet", data["paket"]["fabrika"])]:
                    if k in self.card_vars:
                        self.card_vars[k].set(v)
                for k, dk in [
                    ("pkt_bekleyen_adet", "bekleyen_adet"),
                    ("pkt_bekleyen_m2", "bekleyen_m2"),
                    ("pkt_kargo_bekleyen_m2", "kargo_bekleyen_m2"),
                    ("pkt_fabrika_bekleyen_m2", "fabrika_bekleyen_m2"),
                ]:
                    if k in self.card_vars and dk in data["paket"]:
                        self.card_vars[k].set(data["paket"][dk])
            if "teslimat" in data:
                for k, v in [("kargo_teslim_ozet", data["teslimat"]["kargo"]), ("fabrika_teslim_ozet", data["teslimat"]["fabrika"])]:
                    if k in self.card_vars:
                        self.card_vars[k].set(v)
                for k, dk in [
                    ("kargo_teslim_adet", "kargo_adet"),
                    ("kargo_teslim_m2", "kargo_m2"),
                    ("fabrika_teslim_adet", "fabrika_adet"),
                    ("fabrika_teslim_m2", "fabrika_m2"),
                    ("kargo_bekleyen_ozet", "kargo_bekleyen"),
                    ("fabrika_bekleyen_ozet", "fabrika_bekleyen"),
                    ("kargo_bekleyen_adet", "kargo_bekleyen_adet"),
                    ("kargo_bekleyen_m2", "kargo_bekleyen_m2"),
                    ("fabrika_bekleyen_adet", "fabrika_bekleyen_adet"),
                    ("fabrika_bekleyen_m2", "fabrika_bekleyen_m2"),
                ]:
                    if k in self.card_vars and dk in data["teslimat"]:
                        self.card_vars[k].set(data["teslimat"][dk])
            if "extra" in data:
                self._set_extra(*data["extra"])
            self._update_bottleneck_panel(data or {})
        except Exception as e:
            logger.debug("Batch güncelleme hatası: %s", e)

    def _run_query(self, sql, params, on_result, error_label=""):
        def task():
            if self._is_closing:
                return

            def db_task(conn, cur):
                cur.execute(sql, params)
                return cur.fetchone()

            row = self._run_db_task(
                db_task,
                error_label=error_label,
                read_only=True,
                read_uncommitted=True,
            )
            if self._is_closing:
                return
            self._safe_after(lambda r=row: on_result(r))
        self._run_worker(task, error_label)

    def _refresh_extra(self, start, end):
        def task():
            if self._is_closing:
                return

            def db_task(conn, cur):
                onay_date_expr = self._onay_effective_date_expr(cur)
                onay_var_expr = self._onay_var_expr(cur)
                cur.execute("""
                    SELECT
                        ISNULL(SUM(ISNULL(KARGOFIYATI,0)), 0),
                        ISNULL(SUM(ISNULL(ACILFIYATI,0)), 0),
                        ISNULL(SUM(ISNULL(M2KAPAKFARKI,0)), 0)
                    FROM SIPARISLER
                    WHERE """ + onay_date_expr + """ >= ?
                      AND """ + onay_date_expr + """ < ?
                      AND """ + onay_var_expr + """
                      AND (IPTAL IS NULL OR IPTAL = '')
                """, (start, end))
                r1 = cur.fetchone()
                cur.execute("""
                    SELECT
                        ISNULL(SUM(ISNULL(KARGOFIYATI,0)), 0),
                        ISNULL(SUM(ISNULL(ACILFIYATI,0)), 0),
                        ISNULL(SUM(ISNULL(M2KAPAKFARKI,0)), 0)
                    FROM SIPARISLER
                    WHERE """ + onay_var_expr + """
                      AND (IPTAL IS NULL OR IPTAL = '')
                """)
                r2 = cur.fetchone()
                return r1, r2

            r1, r2 = self._run_db_task(
                db_task,
                error_label="Ek ücret",
                read_only=True,
                read_uncommitted=True,
            )
            if self._is_closing:
                return
            def upd(r1=r1, r2=r2):
                if self._is_closing:
                    return
                def fmt(row, i): return float(row[i] or 0) if row else 0.0
                self._set_extra(fmt(r1,0), fmt(r1,1), fmt(r1,2), fmt(r2,0), fmt(r2,1), fmt(r2,2))
            self._safe_after(upd)
        self._run_worker(task, "Ek ücret")

    def _refresh_onay(self, start, end):
        # --- Ana kart: hızlı, tarih filtreli ---
        def task():
            if self._is_closing:
                return

            def db_task(conn, cur):
                onay_effective_date_expr = self._onay_effective_date_expr(cur)
                onay_var_expr = self._onay_var_expr(cur)
                onay_status_expr = self._onay_status_expr(cur)
                siparis_tarih_expr = self._siparis_tarih_expr(cur)
                total_adet_expr = self._total_adet_expr(cur)
                where_done = """
                    (
                        (ONAY_DT >= ? AND ONAY_DT < ?)
                        OR (
                            ONAY_DT IS NULL
                            AND """ + onay_status_expr + """
                            AND """ + siparis_tarih_expr + """ >= ?
                            AND """ + siparis_tarih_expr + """ < ?
                        )
                    )
                    AND (IPTAL IS NULL OR IPTAL = '' OR LTRIM(RTRIM(IPTAL)) = '')
                    AND """ + onay_var_expr + """
                """
                params_done = (start, end, start, end)
                cur.execute("""
                    SELECT COUNT(*),
                           ISNULL(SUM(ISNULL(TOPLAMM2, ISNULL(M2, 0))), 0),
                           ISNULL(SUM(CASE
                           WHEN ISNULL(DDSDAHILTOPLAM, 0) > 0 THEN DDSDAHILTOPLAM
                           ELSE ISNULL(TOPFIYAT, 0)
                       END), 0),
                           ISNULL(SUM(""" + total_adet_expr + """), 0)
                    FROM SIPARISLER
                    WHERE """ + where_done, params_done)
                row = cur.fetchone()
                adet = int(row[0] or 0) if row else 0
                m2 = float(row[1] or 0) if row else 0.0
                fiyat = float(row[2] or 0) if row else 0.0
                kapak = int(float(row[3] or 0)) if row else 0
                active_days = self._count_active_days(cur, onay_effective_date_expr, where_done, params_done)
                hiz = self._hourly_speed(m2, active_days)
                return adet, kapak, hiz, m2, fiyat

            adet, kapak, hiz, m2, fiyat = self._run_db_task(
                db_task, error_label="Onay", read_only=True, read_uncommitted=True,
            )
            if self._is_closing:
                return

            def upd(a=adet, ka=kapak, hz=hiz, m=m2, f=fiyat):
                if self._is_closing:
                    return
                for k, v in [
                    ("onay_adet",  format_siparis_kapak_hiz(a, ka, hz)),
                    ("onay_m2",    format_m2(m)),
                    ("onay_fiyat", format_currency(f)),
                ]:
                    if k in self.card_vars:
                        self.card_vars[k].set(v)
            self._safe_after(upd)

        self._run_worker(task, "Onay")

        # --- Toplam (arka plan, kartı bloklamaz) ---
        def task_totals():
            if self._is_closing:
                return

            def db_task_totals(conn, cur):
                onay_var_expr = self._onay_var_expr(cur, alias="s")
                total_adet_expr = self._total_adet_expr(cur, alias="s")
                cur.execute("""
                    SELECT ISNULL(SUM(""" + total_adet_expr + """), 0)
                    FROM SIPARISLER s
                    WHERE """ + onay_var_expr + """
                      AND (s.IPTAL IS NULL OR s.IPTAL = '')
                """)
                r2 = cur.fetchone()
                tum_kapak = int(r2[0]) if r2 and r2[0] else 0

                cur.execute("""
                    SELECT ISNULL(SUM(ISNULL(s.TOPLAMM2, ISNULL(s.M2, 0))), 0),
                           ISNULL(SUM(ISNULL(s.TOPFIYAT, 0)), 0)
                    FROM SIPARISLER s
                    WHERE """ + onay_var_expr + """
                      AND (s.IPTAL IS NULL OR s.IPTAL = '')
                """)
                r3 = cur.fetchone()
                return tum_kapak, float(r3[0] or 0), float(r3[1] or 0)

            tum_kapak, tum_m2, tum_ucret = self._run_db_task(
                db_task_totals, error_label="Onay-toplam", read_only=True, read_uncommitted=True,
            )
            if self._is_closing:
                return

            def upd_totals(tk=tum_kapak, tm=tum_m2, tu=tum_ucret):
                if self._is_closing:
                    return
                for k, v in [
                    ("onay_tum_kapak", format_adet(tk)),
                    ("onay_tum_m2",    format_m2(tm)),
                    ("onay_tum_ucret", format_currency(tu)),
                ]:
                    if k in self.card_vars:
                        self.card_vars[k].set(v)
            self._safe_after(upd_totals)

        self._run_worker(task_totals, "Onay-toplam")

    def _refresh_cnc(self, start, end):
        def task():
            if self._is_closing:
                return

            def db_task(conn, cur):
                onay_var_expr = self._onay_var_expr(cur)
                siparis_tarih_expr = self._siparis_tarih_expr(cur)
                total_adet_expr = self._total_adet_expr(cur)
                date_expr = self._stage_datetime_expr(cur, "KESIM_Tarih", "KESIM")
                sevk_expr = self._stage_datetime_expr(cur, "SEVKTARIHI_Tarih", "SEVKTARIHI")
                where_done = """
                    """ + date_expr + """ >= ?
                    AND """ + date_expr + """ < ?
                    AND (IPTAL IS NULL OR IPTAL = '')
                """
                cur.execute("""
                    SELECT COUNT(*),
                           ISNULL(SUM(ISNULL(TOPLAMM2,ISNULL(M2,0))),0),
                           ISNULL(SUM(""" + total_adet_expr + """), 0)
                    FROM SIPARISLER
                    WHERE """ + where_done, (start, end))
                r1 = cur.fetchone()
                active_days = self._count_active_days(cur, date_expr, where_done, (start, end))
                hiz = self._hourly_speed(float(r1[1] or 0), active_days)

                cur.execute("""
                    SELECT COUNT(*), ISNULL(SUM(ISNULL(TOPLAMM2,ISNULL(M2,0))),0)
                    FROM SIPARISLER
                    WHERE """ + onay_var_expr + """
                      AND """ + date_expr + """ IS NULL
                      AND """ + sevk_expr + """ IS NULL
                      AND (IPTAL IS NULL OR IPTAL = '')
                      AND """ + siparis_tarih_expr + """ >= '2026-01-01'
                """)
                r2 = cur.fetchone()
                return r1, r2, hiz

            r1, r2, hiz = self._run_db_task(
                db_task,
                error_label="CNC",
                read_only=True,
                read_uncommitted=True,
            )

            if self._is_closing:
                return

            def upd(
                a1=int(r1[0] or 0),
                m1=float(r1[1] or 0),
                k1=int(float(r1[2] or 0)),
                hz=float(hiz or 0),
                a2=int(r2[0] or 0),
                m2=float(r2[1] or 0),
            ):
                if self._is_closing:
                    return
                for k, v in [
                    ("cnc_kesilen_adet",  format_siparis_kapak_hiz(a1, k1, hz)),
                    ("cnc_kesilen_m2",    format_m2(m1)),
                    ("cnc_bekleyen_adet", str(a2)),
                    ("cnc_bekleyen_m2",   format_m2(m2)),
                ]:
                    if k in self.card_vars:
                        self.card_vars[k].set(v)
            self._safe_after(upd)
        self._run_worker(task, "CNC")

    def _refresh_etiket(self, start, end):
        def task():
            if self._is_closing:
                return

            def db_task(conn, cur):
                siparis_tarih_expr = self._siparis_tarih_expr(cur)
                total_adet_expr = self._total_adet_expr(cur)
                kesim_expr = self._stage_datetime_expr(cur, "KESIM_Tarih", "KESIM")
                date_expr = self._stage_datetime_expr(cur, "ETIKETTARIH_Tarih", "ETIKETTARIH")
                sevk_expr = self._stage_datetime_expr(cur, "SEVKTARIHI_Tarih", "SEVKTARIHI")
                where_done = """
                    """ + date_expr + """ >= ?
                    AND """ + date_expr + """ < ?
                    AND (IPTAL IS NULL OR IPTAL = '')
                """
                cur.execute("""
                    SELECT COUNT(*),
                           ISNULL(SUM(ISNULL(TOPLAMM2,ISNULL(M2,0))),0),
                           ISNULL(SUM(""" + total_adet_expr + """), 0)
                    FROM SIPARISLER
                    WHERE """ + where_done, (start, end))
                r1 = cur.fetchone()
                active_days = self._count_active_days(cur, date_expr, where_done, (start, end))
                hiz = self._hourly_speed(float(r1[1] or 0), active_days)

                cur.execute("""
                    SELECT COUNT(*), ISNULL(SUM(ISNULL(TOPLAMM2,ISNULL(M2,0))),0)
                    FROM SIPARISLER
                    WHERE """ + kesim_expr + """ IS NOT NULL
                      AND """ + date_expr + """ IS NULL
                      AND """ + sevk_expr + """ IS NULL
                      AND (IPTAL IS NULL OR IPTAL = '')
                      AND """ + siparis_tarih_expr + """ >= '2026-01-01'
                """)
                r2 = cur.fetchone()
                return r1, r2, hiz

            r1, r2, hiz = self._run_db_task(
                db_task,
                error_label="Etiket",
                read_only=True,
                read_uncommitted=True,
            )

            if self._is_closing:
                return

            def upd(
                a1=int(r1[0] or 0),
                m1=float(r1[1] or 0),
                k1=int(float(r1[2] or 0)),
                hz=float(hiz or 0),
                a2=int(r2[0] or 0),
                m2=float(r2[1] or 0),
            ):
                if self._is_closing:
                    return
                for k, v in [
                    ("etk_yapilan_adet",  format_siparis_kapak_hiz(a1, k1, hz)),
                    ("etk_yapilan_m2",    format_m2(m1)),
                    ("etk_bekleyen_adet", str(a2)),
                    ("etk_bekleyen_m2",   format_m2(m2)),
                ]:
                    if k in self.card_vars:
                        self.card_vars[k].set(v)
            self._safe_after(upd)
        self._run_worker(task, "Etiket")

    def _refresh_membran(self, start, end):
        def task():
            if self._is_closing:
                return

            def db_task(conn, cur):
                siparis_tarih_expr = self._siparis_tarih_expr(cur)
                total_adet_expr = self._total_adet_expr(cur)
                kesim_expr = self._stage_datetime_expr(cur, "KESIM_Tarih", "KESIM")
                etiket_expr = self._stage_datetime_expr(cur, "ETIKETTARIH_Tarih", "ETIKETTARIH")
                tutkal_expr = self._stage_datetime_expr(cur, "TUTKAL_Tarih", "TUTKAL")
                date_expr = self._stage_datetime_expr(cur, "MEMBRAN_Tarih", "MEMBRAN")
                sevk_expr = self._stage_datetime_expr(cur, "SEVKTARIHI_Tarih", "SEVKTARIHI")
                where_done = """
                    """ + date_expr + """ >= ?
                    AND """ + date_expr + """ < ?
                    AND (IPTAL IS NULL OR IPTAL = '')
                """
                cur.execute("""
                    SELECT COUNT(*),
                           ISNULL(SUM(ISNULL(TOPLAMM2,ISNULL(M2,0))),0),
                           ISNULL(SUM(""" + total_adet_expr + """), 0)
                    FROM SIPARISLER
                    WHERE """ + where_done, (start, end))
                r1 = cur.fetchone()
                active_days = self._count_active_days(cur, date_expr, where_done, (start, end))
                hiz = self._hourly_speed(float(r1[1] or 0), active_days)

                cur.execute("""
                    SELECT COUNT(*), ISNULL(SUM(ISNULL(TOPLAMM2,ISNULL(M2,0))),0)
                    FROM SIPARISLER
                    WHERE """ + kesim_expr + """ IS NOT NULL
                      AND """ + etiket_expr + """ IS NOT NULL
                      AND """ + tutkal_expr + """ IS NOT NULL
                      AND """ + date_expr + """ IS NULL
                      AND """ + sevk_expr + """ IS NULL
                      AND (IPTAL IS NULL OR IPTAL = '')
                      AND ISNULL(LTRIM(RTRIM(BASKI)),'') <> 'BASILMICAK'
                      AND """ + siparis_tarih_expr + """ >= '2026-01-01'
                """)
                r2 = cur.fetchone()
                return r1, r2, hiz

            r1, r2, hiz = self._run_db_task(
                db_task,
                error_label="Membran",
                read_only=True,
                read_uncommitted=True,
            )

            if self._is_closing:
                return

            def upd(
                a1=int(r1[0] or 0),
                m1=float(r1[1] or 0),
                k1=int(float(r1[2] or 0)),
                hz=float(hiz or 0),
                a2=int(r2[0] or 0),
                m2=float(r2[1] or 0),
            ):
                if self._is_closing:
                    return
                for k, v in [
                    ("mem_yapilan_adet",  format_siparis_kapak_hiz(a1, k1, hz)),
                    ("mem_yapilan_m2",    format_m2(m1)),
                    ("mem_bekleyen_adet", str(a2)),
                    ("mem_bekleyen_m2",   format_m2(m2)),
                ]:
                    if k in self.card_vars:
                        self.card_vars[k].set(v)
            self._safe_after(upd)
        self._run_worker(task, "Membran")

    def _refresh_paket(self, start, end):
        def task():
            if self._is_closing:
                return

            def db_task(conn, cur):
                siparis_tarih_expr = self._siparis_tarih_expr(cur)
                package_count_expr = self._package_count_expr(cur)
                total_adet_expr = self._total_adet_expr(cur)
                kargo_case_expr = self._kargo_case_expr(cur)
                paket_kargo_condition = f"{kargo_case_expr}=1"
                paket_fab_condition = f"{kargo_case_expr}=0"
                etiket_expr = self._stage_datetime_expr(cur, "ETIKETTARIH_Tarih", "ETIKETTARIH")
                membran_expr = self._stage_datetime_expr(cur, "MEMBRAN_Tarih", "MEMBRAN")
                paketleme_date_expr = self._stage_datetime_expr(cur, "PAKETLEME_Tarih", "PAKETLEME")
                sevk_expr = self._stage_datetime_expr(cur, "SEVKTARIHI_Tarih", "SEVKTARIHI")
                where_done = (
                    paketleme_date_expr + " >= ?"
                    + " AND " + paketleme_date_expr + " < ?"
                    + " AND (IPTAL IS NULL OR IPTAL = '')"
                    + " AND " + paketleme_date_expr + " IS NOT NULL"
                )
                cur.execute("""
                    SELECT
                        SUM(CASE WHEN """ + paket_kargo_condition + """ THEN 1 ELSE 0 END),
                        SUM(CASE WHEN """ + paket_kargo_condition + """ THEN ISNULL(TOPLAMM2,ISNULL(M2,0)) ELSE 0 END),
                        SUM(CASE WHEN """ + paket_kargo_condition + """ THEN """ + total_adet_expr + """ ELSE 0 END),
                        SUM(CASE WHEN """ + paket_kargo_condition + """ THEN """ + package_count_expr + """ ELSE 0 END),
                        SUM(CASE WHEN """ + paket_fab_condition + """ THEN 1 ELSE 0 END),
                        SUM(CASE WHEN """ + paket_fab_condition + """ THEN ISNULL(TOPLAMM2,ISNULL(M2,0)) ELSE 0 END),
                        SUM(CASE WHEN """ + paket_fab_condition + """ THEN """ + total_adet_expr + """ ELSE 0 END),
                        SUM(CASE WHEN """ + paket_fab_condition + """ THEN """ + package_count_expr + """ ELSE 0 END)
                    FROM SIPARISLER
                    WHERE """ + where_done, (start, end))
                r1 = cur.fetchone()
                kargo_days = self._count_active_days(
                    cur,
                    paketleme_date_expr,
                    where_done + " AND " + paket_kargo_condition,
                    (start, end),
                )
                fab_days = self._count_active_days(
                    cur,
                    paketleme_date_expr,
                    where_done + " AND " + paket_fab_condition,
                    (start, end),
                )
                kargo_hiz = self._hourly_speed(float(r1[1] or 0), kargo_days)
                fab_hiz = self._hourly_speed(float(r1[5] or 0), fab_days)

                cur.execute("""
                    SELECT
                        SUM(CASE WHEN """ + paket_kargo_condition + """ THEN ISNULL(KAPAKADET,1) ELSE 0 END),
                        SUM(CASE WHEN """ + paket_kargo_condition + """ THEN ISNULL(TOPLAMM2,ISNULL(M2,0)) ELSE 0 END),
                        SUM(CASE WHEN """ + paket_fab_condition + """ THEN ISNULL(KAPAKADET,1) ELSE 0 END),
                        SUM(CASE WHEN """ + paket_fab_condition + """ THEN ISNULL(TOPLAMM2,ISNULL(M2,0)) ELSE 0 END)
                    FROM SIPARISLER
                    WHERE """ + etiket_expr + """ IS NOT NULL
                      AND (""" + membran_expr + """ IS NOT NULL OR UPPER(ISNULL(LTRIM(RTRIM(BASKI)),'')) = 'BASILMICAK')
                      AND """ + paketleme_date_expr + """ IS NULL
                      AND """ + sevk_expr + """ IS NULL
                      AND (IPTAL IS NULL OR IPTAL = '')
                      AND """ + siparis_tarih_expr + """ >= '2026-01-01'
                """)
                r2 = cur.fetchone()
                return r1, r2, kargo_hiz, fab_hiz

            r1, r2, kargo_hiz, fab_hiz = self._run_db_task(
                db_task,
                error_label="Paket",
                read_only=True,
                read_uncommitted=True,
            )

            if self._is_closing:
                return

            def upd(
                ks1=int(r1[0] or 0),
                km1=float(r1[1] or 0),
                ka1=int(float(r1[2] or 0)),
                kp1=int(r1[3] or 0),
                fs1=int(r1[4] or 0),
                fm1=float(r1[5] or 0),
                fa1=int(float(r1[6] or 0)),
                fp1=int(r1[7] or 0),
                kh=float(kargo_hiz or 0),
                fh=float(fab_hiz or 0),
                ka2=int(r2[0] or 0),
                km2=float(r2[1] or 0),
                fa2=int(r2[2] or 0),
                fm2=float(r2[3] or 0),
            ):
                if self._is_closing:
                    return
                for k, v in [
                    ("pkt_kargo_ozet", format_m2_siparis_kapak_paket(km1, ks1, ka1, kp1, kh)),
                    ("pkt_fabrika_ozet", format_m2_siparis_kapak_paket(fm1, fs1, fa1, fp1, fh)),
                    ("pkt_bekleyen_adet", str(ka2 + fa2)),
                    ("pkt_bekleyen_m2",   format_m2(km2 + fm2)),
                    ("pkt_kargo_bekleyen_m2", format_m2(km2)),
                    ("pkt_fabrika_bekleyen_m2", format_m2(fm2)),
                ]:
                    if k in self.card_vars:
                        self.card_vars[k].set(v)
            self._safe_after(upd)
        self._run_worker(task, "Paket")

    def _refresh_teslimat(self, start, end):
        def task():
            if self._is_closing:
                return

            def db_task(conn, cur):
                siparis_tarih_expr = self._siparis_tarih_expr(cur)
                total_adet_expr = self._total_adet_expr(cur)
                _KARGO_CASE = self._kargo_case_expr(cur)
                sevk_date_expr = _nullify_fake_date_expr(
                    _build_datetime_expr_from_columns(
                        self._siparisler_columns(cur),
                        ("SEVKTARIHI_Tarih", "SEVKTARIHI_TARIH", "SEVKTARIHI"),
                    )
                )
                sevk_where = """
                    """ + sevk_date_expr + """ >= ? AND
                    """ + sevk_date_expr + """ < ?
                    AND (IPTAL IS NULL OR IPTAL = '')
                """

                cur.execute(
                    f"SELECT COUNT(*), ISNULL(SUM(ISNULL(TOPLAMM2,ISNULL(M2,0))),0), "
                    f"ISNULL(SUM({total_adet_expr}),0), SUM(ISNULL(PKADET,0)) "
                    f"FROM SIPARISLER WHERE {sevk_where} AND {_KARGO_CASE}=1",
                    (start, end)
                )
                rk = cur.fetchone()
                kargo_days = self._count_active_days(
                    cur,
                    sevk_date_expr,
                    f"{sevk_where} AND {_KARGO_CASE}=1",
                    (start, end),
                )
                kargo_hiz = self._hourly_speed(float(rk[1] or 0), kargo_days)

                cur.execute(
                    f"SELECT COUNT(*), ISNULL(SUM(ISNULL(TOPLAMM2,ISNULL(M2,0))),0), "
                    f"ISNULL(SUM({total_adet_expr}),0), SUM(ISNULL(PKADET,0)) "
                    f"FROM SIPARISLER WHERE {sevk_where} AND {_KARGO_CASE}=0",
                    (start, end)
                )
                rf = cur.fetchone()
                fab_days = self._count_active_days(
                    cur,
                    sevk_date_expr,
                    f"{sevk_where} AND {_KARGO_CASE}=0",
                    (start, end),
                )
                fab_hiz = self._hourly_speed(float(rf[1] or 0), fab_days)

                paket_date_expr = self._stage_datetime_expr(cur, "PAKETLEME_Tarih", "PAKETLEME")
                try:
                    ready_days = max(1, int(os.getenv("MODEKS_TESLIME_HAZIR_GUN", "90")))
                except Exception:
                    ready_days = 90
                ready_cutoff = (date.today() - timedelta(days=ready_days)).strftime("%Y-%m-%d")
                bek_where = (
                    paket_date_expr + " IS NOT NULL"
                    " AND " + paket_date_expr + " >= '" + ready_cutoff + "'"
                    " AND " + sevk_date_expr + " IS NULL"
                    " AND (IPTAL IS NULL OR IPTAL = '')"
                    " AND (" + siparis_tarih_expr + " IS NULL OR " + siparis_tarih_expr
                    + " >= '" + ready_cutoff + "')"
                )

                cur.execute(
                    f"SELECT COUNT(*), ISNULL(SUM(ISNULL(TOPLAMM2,ISNULL(M2,0))),0), "
                    f"ISNULL(SUM({total_adet_expr}),0), SUM(ISNULL(PKADET,0)) "
                    f"FROM SIPARISLER WHERE {bek_where} AND {_KARGO_CASE}=1"
                )
                rbk = cur.fetchone()

                cur.execute(
                    f"SELECT COUNT(*), ISNULL(SUM(ISNULL(TOPLAMM2,ISNULL(M2,0))),0), "
                    f"ISNULL(SUM({total_adet_expr}),0), SUM(ISNULL(PKADET,0)) "
                    f"FROM SIPARISLER WHERE {bek_where} AND {_KARGO_CASE}=0"
                )
                rbf = cur.fetchone()
                return rk, rf, rbk, rbf, kargo_hiz, fab_hiz

            rk, rf, rbk, rbf, kargo_hiz, fab_hiz = self._run_db_task(
                db_task,
                error_label="Teslimat",
                read_only=True,
                read_uncommitted=True,
            )

            if self._is_closing:
                return

            def upd(rk=rk, rf=rf, rbk=rbk, rbf=rbf, kh=kargo_hiz, fh=fab_hiz):
                if self._is_closing:
                    return
                for k, v in [
                    ("kargo_teslim_ozet", format_m2_siparis_kapak_paket(rk[1] or 0, rk[0] or 0, rk[2] or 0, rk[3] or 0, kh)),
                    ("fabrika_teslim_ozet", format_m2_siparis_kapak_paket(rf[1] or 0, rf[0] or 0, rf[2] or 0, rf[3] or 0, fh)),
                    ("kargo_bekleyen_ozet", format_m2_siparis_kapak_paket(rbk[1] or 0, rbk[0] or 0, rbk[2] or 0, rbk[3] or 0)),
                    ("fabrika_bekleyen_ozet", format_m2_siparis_kapak_paket(rbf[1] or 0, rbf[0] or 0, rbf[2] or 0, rbf[3] or 0)),
                    ("kargo_teslim_adet",     str(int(rk[0] or 0))),
                    ("kargo_teslim_m2",       format_m2(rk[1] or 0)),
                    ("fabrika_teslim_adet",   str(int(rf[0] or 0))),
                    ("fabrika_teslim_m2",     format_m2(rf[1] or 0)),
                    ("kargo_bekleyen_adet",   str(int(rbk[0] or 0))),
                    ("kargo_bekleyen_m2",     format_m2(rbk[1] or 0)),
                    ("fabrika_bekleyen_adet", str(int(rbf[0] or 0))),
                    ("fabrika_bekleyen_m2",   format_m2(rbf[1] or 0)),
                ]:
                    if k in self.card_vars:
                        self.card_vars[k].set(v)
            self._safe_after(upd)
        self._run_worker(task, "Teslimat")

    def _auto_cancel_expired_approvals(self):
        """10 iş günü geçmiş ve onaylanmamış siparişleri otomatik iptal et."""
        def task():
            if self._is_closing:
                return
            import datetime
            cancelled = []

            def is_business_day(d):
                return d.weekday() < 5  # Pazartesi–Cuma

            def business_days_between(start_date, end_date):
                count = 0
                cur = start_date
                while cur < end_date:
                    if is_business_day(cur):
                        count += 1
                    cur += datetime.timedelta(days=1)
                return count

            try:
                def db_task(conn, cur):
                    cancelled = []
                    siparis_tarih_expr = self._siparis_tarih_expr(cur)
                    onay_var_expr = self._onay_var_expr(cur)
                    onay_date_expr = self._onay_date_expr(cur)
                    cur.execute("SET DEADLOCK_PRIORITY LOW")
                    cur.execute("SET LOCK_TIMEOUT 5000")
                    # Onay bekleyen, iptal edilmemiş, en az 10 iş günü önce girilmiş siparişler
                    cur.execute("""
                        SELECT SIPARISNO,
                               """ + siparis_tarih_expr + """ AS sip_dt
                        FROM SIPARISLER WITH (READCOMMITTEDLOCK, ROWLOCK)
                        WHERE NOT """ + onay_var_expr + """
                          AND """ + onay_date_expr + """ IS NULL
                          AND (IPTAL IS NULL OR IPTAL = '')
                          AND """ + siparis_tarih_expr + """ IS NOT NULL
                          AND """ + siparis_tarih_expr + """ <= DATEADD(day, -14, GETDATE())
                    """)
                    rows = cur.fetchall()
                    today = datetime.date.today()
                    for sipno, sip_dt in rows:
                        if self._is_closing:
                            return cancelled
                        if sip_dt is None:
                            continue
                        sip_date = sip_dt.date() if hasattr(sip_dt, 'date') else sip_dt
                        bd = business_days_between(sip_date, today)
                        if bd < 10:
                            continue
                        cur.execute(
                            "UPDATE SIPARISLER SET IPTAL = ? WHERE SIPARISNO = ? AND (IPTAL IS NULL OR IPTAL = '')",
                            ("OTOMATİK İPTAL - 10 İŞ GÜNÜ AŞILDI", sipno)
                        )
                        if cur.rowcount:
                            cancelled.append(sipno)
                    return cancelled

                cancelled = self._run_db_task(
                    db_task,
                    error_label="Otomatik iptal",
                    read_only=False,
                    read_uncommitted=False,
                )

                if cancelled:
                    logger.info("Otomatik iptal edildi (%d sipariş): %s", len(cancelled), cancelled)
            except Exception as e:
                if self._is_lock_timeout_error(e):
                    logger.debug("Otomatik iptal atlandı (lock timeout): %s", e)
                else:
                    logger.error("Otomatik iptal hatası: %s", e)

            if cancelled and not self._is_closing:
                msg = f"{len(cancelled)} sipariş 10 iş günü geçtiği için otomatik iptal edildi."
                self._safe_after(lambda m=msg: messagebox.showinfo("Otomatik İptal", m, parent=self.root)
                                 if not self._is_closing else None)

        self._run_worker(task, "Otomatik İptal")

    def _refresh_stock(self):
        def task():
            if self._is_closing:
                return
            ozet = self.stock_manager.get_stock_summary()
            if self._is_closing:
                return
            self._safe_after(lambda: None if self._is_closing else self._set_stock(ozet))
        self._run_worker(task, "Stok")

    # Form Openers
    def _open_siparis_takip(self):
        from ui.siparis_takip import SiparisTakipWidget
        return self.form_manager.open_form("siparis_takip", SiparisTakipWidget,
            kullanici=self.kullanici, ad_soyad=self.ad_soyad, rol=self.rol)

    def _open_yeni_siparis(self):
        from ui.siparis_form import SiparisForm
        self.form_manager.open_form("siparis", SiparisForm,
            kullanici=self.kullanici, ad_soyad=self.ad_soyad, rol=self.rol)

    def _open_siparis_ozeti(self):
        from ui.siparis_ozet_form import SiparisOzetForm
        self.form_manager.open_form("siparis_ozeti", SiparisOzetForm)

    def _open_teslime_hazir(self):
        from ui.siparis_teslim_form import SiparisTeslimForm
        existing = self.form_manager.get_active_form("teslime_hazir")
        if existing is not None and not isinstance(existing, SiparisTeslimForm):
            try:
                existing.destroy()
            except Exception:
                pass
            self.form_manager.active_forms["teslime_hazir"] = None
        self.form_manager.open_form("teslime_hazir", SiparisTeslimForm)

    def _open_stok(self):
        from ui.stok_takip_form import StokTakipForm
        self.form_manager.open_form("stok_takip", StokTakipForm)

    def _open_cnc(self):
        from ui.cnc_form import CNCForm
        form = self.form_manager.open_form("cnc", CNCForm,
            kullanici=self.kullanici, ad_soyad=self.ad_soyad, rol=self.rol)
        self._voice_set_active_production_form("cnc", form)

    def _open_etiket(self):
        from ui.etiket_palet_form import EtiketPaletForm
        form = self.form_manager.open_form("etiket", EtiketPaletForm,
            kullanici=self.kullanici, ad_soyad=self.ad_soyad, rol=self.rol)
        self._voice_set_active_production_form("etiket", form)

    def _open_membran(self):
        from ui.membran_form import MembranForm
        form = self.form_manager.open_form("membran", MembranForm,
            kullanici=self.kullanici, ad_soyad=self.ad_soyad, rol=self.rol)
        self._voice_set_active_production_form("membran", form)

    def _open_paketleme(self):
        from ui.paketleme_form import PaketlemeForm
        form = self.form_manager.open_form("paketleme", PaketlemeForm,
            kullanici=self.kullanici, ad_soyad=self.ad_soyad, rol=self.rol)
        self._voice_set_active_production_form("paketleme", form)

    def _open_ayar(self):
        from ui.ayar_form import AyarForm
        self.form_manager.open_form("ayar", AyarForm)

    def _on_theme_change_dashboard(self, event=None):
        selected_name = self._theme_combo.get()
        new_theme = self._theme_name_to_key.get(selected_name, "dark")

        if new_theme == self._theme_var.get():
            return

        try:
            from ui.theme import save_theme
            save_theme(new_theme)

            answer = messagebox.askyesno(
                "Tema Değişir",
                f"Tema '{selected_name}' olarak değiştirilecek.\n\n"
                "Program yeniden başlatılacak.\n\nDevam et?",
                parent=self.root
            )
            if answer:
                import sys
                self.root.quit()
                import os
                os.execv(sys.executable, [sys.executable] + sys.argv)
            else:
                for i, name in enumerate(self._theme_combo["values"]):
                    if self._theme_name_to_key.get(name, "") == self._theme_var.get():
                        self._theme_combo.current(i)
                        break
        except Exception as e:
            logger.error(f"Tema değiştirme hatası: {e}")

    def _open_model_renk(self):
        from ui.model_renk_form import ModelRenkForm
        self.form_manager.open_form("model_renk", ModelRenkForm)

    def _open_kullanicilar(self):
        from ui.kullanici_form import KullaniciForm
        self.form_manager.open_form("kullanicilar", KullaniciForm)

    def _open_yetki_yonetimi(self):
        from ui.yetki_form import YetkiForm
        self.form_manager.open_form("yetki_yonetimi", YetkiForm)

    def _yetki_yukle(self):
        from ui.yetki_form import VARSAYILAN_YETKI
        if self.rol == "admin":
            self._yetki = VARSAYILAN_YETKI.copy()
            return
        try:
            conn = self.db_manager.get_sql_conn()
            cur  = conn.cursor()
            try:
                cur.execute(
                    "SELECT ISNULL(YETKI,'') FROM KULLANICILAR WHERE KULLANICI=?",
                    (self.kullanici,)
                )
                row = cur.fetchone()
            except Exception as e:
                logger.debug("Yetki sorgu hatası: %s", e)
                row = None
            cur.close()

            if row and row[0] and row[0].strip():
                self._yetki = {k.strip() for k in row[0].split(",") if k.strip()}
            else:
                self._yetki = VARSAYILAN_YETKI.copy()
        except Exception as e:
            logger.debug("Yetki yükleme hatası: %s", e)
            self._yetki = VARSAYILAN_YETKI.copy()

    def _open_gunluk(self):
        from ui.gunluk_form import GunlukForm
        self.form_manager.open_form("gunluk_rapor", GunlukForm)

    def _open_backup_take(self):
        from ui.backup_take_form import BackupTakeForm
        self.form_manager.open_form("backup_take", BackupTakeForm,
            firebird_path=self.BACKUP_FIREBIRD_PATH)

    def _open_backup_restore(self):
        from ui.backup_restore_form import BackupRestoreForm
        self.form_manager.open_form("backup_restore", BackupRestoreForm,
            firebird_path=self.BACKUP_FIREBIRD_PATH)

    def _run_old_data_fix(self):
        if not messagebox.askyesno("Eski Veri Düzelt",
            "2025 ve öncesi siparişlerde:\n"
            "• Herhangi bir aşama (kesim/etiket/membran/paket/sevk) doluysa\n"
            "  önceki boş aşamalar otomatik doldurulacak.\n\n"
            "Bu işlem GERİ ALINAMAZ. Devam edilsin mi?",
            parent=self.root):
            return

        def _do():
            try:
                conn = self.db_manager.get_sql_conn()
                cur = conn.cursor()
                sql = """
                SET NOCOUNT ON;
                DECLARE @cutoff DATETIME = '2026-01-01';
                DECLARE @guncellenen INT = 0;
                ;WITH ref AS (
                    SELECT s.SIPARISNO,
                        COALESCE(s.KESIM_Tarih, s.ETIKETTARIH_Tarih, s.TUTKAL_Tarih,
                                 s.MEMBRAN_Tarih, s.PAKETLEME_Tarih, s.SEVKTARIHI_Tarih,
                                 TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(s.ONAYTARIHI AS NVARCHAR(50)))), ''), 104),
                                 TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(s.ONAYTARIHI AS NVARCHAR(50)))), ''), 120),
                                 s.SIPARISTARIHI_Tarih,
                                 TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(s.SIPARISTARIHI AS NVARCHAR(50)))), ''), 104),
                                 TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(s.SIPARISTARIHI AS NVARCHAR(50)))), ''), 120)) AS ref_dt
                    FROM SIPARISLER s
                    WHERE COALESCE(s.SIPARISTARIHI_Tarih,
                                 TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(s.SIPARISTARIHI AS NVARCHAR(50)))), ''), 104),
                                 TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(s.SIPARISTARIHI AS NVARCHAR(50)))), ''), 120)) < @cutoff
                      AND (s.KESIM_Tarih IS NOT NULL OR s.ETIKETTARIH_Tarih IS NOT NULL OR s.TUTKAL_Tarih IS NOT NULL
                           OR s.MEMBRAN_Tarih IS NOT NULL OR s.PAKETLEME_Tarih IS NOT NULL OR s.SEVKTARIHI_Tarih IS NOT NULL
                           OR TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(s.ONAYTARIHI AS NVARCHAR(50)))), ''), 104) IS NOT NULL
                           OR TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(s.ONAYTARIHI AS NVARCHAR(50)))), ''), 120) IS NOT NULL)
                      AND TRY_CONVERT(BIGINT, NULLIF(LTRIM(RTRIM(CAST(s.SIPARISNO AS NVARCHAR(100)))), '')) IS NOT NULL
                )
                UPDATE s SET
                    KESIM_Tarih = CASE WHEN s.KESIM_Tarih IS NULL AND (s.ETIKETTARIH_Tarih IS NOT NULL OR s.TUTKAL_Tarih IS NOT NULL
                                       OR s.MEMBRAN_Tarih IS NOT NULL OR s.PAKETLEME_Tarih IS NOT NULL OR s.SEVKTARIHI_Tarih IS NOT NULL)
                                       THEN COALESCE(s.ETIKETTARIH_Tarih, s.TUTKAL_Tarih, s.MEMBRAN_Tarih, s.PAKETLEME_Tarih, s.SEVKTARIHI_Tarih, r.ref_dt)
                                       ELSE s.KESIM_Tarih END,
                    KESIM = CASE WHEN (s.KESIM IS NULL OR LTRIM(RTRIM(s.KESIM))='')
                                 AND (s.ETIKETTARIH_Tarih IS NOT NULL OR s.TUTKAL_Tarih IS NOT NULL
                                      OR s.MEMBRAN_Tarih IS NOT NULL OR s.PAKETLEME_Tarih IS NOT NULL OR s.SEVKTARIHI_Tarih IS NOT NULL)
                                 THEN FORMAT(COALESCE(s.ETIKETTARIH_Tarih, s.TUTKAL_Tarih, s.MEMBRAN_Tarih, s.PAKETLEME_Tarih, s.SEVKTARIHI_Tarih, r.ref_dt), 'dd.MM.yyyy HH:mm')
                                 ELSE s.KESIM END,
                    ETIKETTARIH_Tarih = CASE WHEN s.ETIKETTARIH_Tarih IS NULL AND (s.MEMBRAN_Tarih IS NOT NULL OR s.PAKETLEME_Tarih IS NOT NULL OR s.SEVKTARIHI_Tarih IS NOT NULL)
                                             THEN COALESCE(s.MEMBRAN_Tarih, s.PAKETLEME_Tarih, s.SEVKTARIHI_Tarih, r.ref_dt)
                                             ELSE s.ETIKETTARIH_Tarih END,
                    ETIKETTARIH = CASE WHEN (s.ETIKETTARIH IS NULL OR LTRIM(RTRIM(s.ETIKETTARIH))='')
                                       AND (s.MEMBRAN_Tarih IS NOT NULL OR s.PAKETLEME_Tarih IS NOT NULL OR s.SEVKTARIHI_Tarih IS NOT NULL)
                                       THEN FORMAT(COALESCE(s.MEMBRAN_Tarih, s.PAKETLEME_Tarih, s.SEVKTARIHI_Tarih, r.ref_dt), 'dd.MM.yyyy HH:mm')
                                       ELSE s.ETIKETTARIH END,
                    MEMBRAN_Tarih = CASE WHEN s.MEMBRAN_Tarih IS NULL AND (s.PAKETLEME_Tarih IS NOT NULL OR s.SEVKTARIHI_Tarih IS NOT NULL)
                                         THEN COALESCE(s.PAKETLEME_Tarih, s.SEVKTARIHI_Tarih, r.ref_dt)
                                         ELSE s.MEMBRAN_Tarih END,
                    MEMBRAN = CASE WHEN (s.MEMBRAN IS NULL OR LTRIM(RTRIM(s.MEMBRAN))='')
                                   AND (s.PAKETLEME_Tarih IS NOT NULL OR s.SEVKTARIHI_Tarih IS NOT NULL)
                                   THEN FORMAT(COALESCE(s.PAKETLEME_Tarih, s.SEVKTARIHI_Tarih, r.ref_dt), 'dd.MM.yyyy HH:mm')
                                   ELSE s.MEMBRAN END,
                    PAKETLEME_Tarih = CASE WHEN s.PAKETLEME_Tarih IS NULL AND s.SEVKTARIHI_Tarih IS NOT NULL
                                           THEN COALESCE(s.SEVKTARIHI_Tarih, r.ref_dt)
                                           ELSE s.PAKETLEME_Tarih END,
                    PAKETLEME = CASE WHEN (s.PAKETLEME IS NULL OR LTRIM(RTRIM(s.PAKETLEME))='')
                                      AND s.SEVKTARIHI_Tarih IS NOT NULL
                                      THEN FORMAT(COALESCE(s.SEVKTARIHI_Tarih, r.ref_dt), 'dd.MM.yyyy HH:mm')
                                      ELSE s.PAKETLEME END
                FROM SIPARISLER s INNER JOIN ref r ON r.SIPARISNO = s.SIPARISNO;
                SET @guncellenen = @@ROWCOUNT;
                SELECT @guncellenen AS guncellenen;
                """
                cur.execute(sql)
                row = None
                while True:
                    if cur.description:
                        row = cur.fetchone()
                        break
                    if not cur.nextset():
                        break
                conn.commit()
                guncellenen = int(row[0]) if row else 0
                cur.close()
                self.root.after(0, lambda n=guncellenen: messagebox.showinfo("Tamamlandı",
                    f"{n} sipariş kaydı güncellendi.\n2025 ve öncesi siparişlerde boş aşamalar dolduruldu.", parent=self.root))
            except Exception as e:
                logger.exception("Eski veri düzeltme hatası: %s", e)
                self.root.after(0, lambda err=e: messagebox.showerror("Hata", f"Güncelleme sırasında hata:\n{err}", parent=self.root))

        from threading import Thread
        Thread(target=_do, daemon=True).start()

    def _open_admin_stage_reset(self):
        from ui.admin_stage_reset_form import AdminStageResetForm
        self.form_manager.open_form("admin_stage_reset", AdminStageResetForm)

    def _open_smart_dashboard(self):
        from ui.smart_dashboard_integrated import SmartDashboard
        if self.form_manager.is_form_open("smart_dashboard"):
            dash = self.form_manager.get_active_form("smart_dashboard")
            if dash and dash.winfo_exists():
                dash.lift(); dash.focus_force(); return
        self.form_manager.open_form("smart_dashboard", SmartDashboard)

    def _open_istatistik_dashboard(self, initial_tab=None):
        from ui.istatistik_dashboard import IstatistikDashboard
        if self.form_manager.is_form_open("istatistik_dashboard"):
            dash = self.form_manager.get_active_form("istatistik_dashboard")
            if dash and dash.winfo_exists():
                dash.lift()
                dash.focus_force()
                if initial_tab and hasattr(dash, "select_tab"):
                    try:
                        dash.select_tab(initial_tab)
                    except Exception:
                        pass
                return
        self.form_manager.open_form("istatistik_dashboard", IstatistikDashboard, initial_tab=initial_tab)

    def _open_unified_dashboard(self):
        from ui.unified_dashboard import UnifiedDashboard
        if self.form_manager.is_form_open("unified_dashboard"):
            dash = self.form_manager.get_active_form("unified_dashboard")
            if dash and dash.winfo_exists():
                dash.lift(); dash.focus_force(); return
        self.form_manager.open_form("unified_dashboard", UnifiedDashboard)

    def _open_grafik_dashboard(self):
        from ui.grafik_dashboard import GrafikDashboard
        if self.form_manager.is_form_open("grafik_dashboard"):
            dash = self.form_manager.get_active_form("grafik_dashboard")
            if dash and dash.winfo_exists():
                dash.lift(); dash.focus_force(); return
        self.form_manager.open_form("grafik_dashboard", GrafikDashboard)

    def _open_paket_rapor(self):
        from ui.paket_rapor_form import PaketRaporForm
        if self.form_manager.is_form_open("paket_rapor"):
            dash = self.form_manager.get_active_form("paket_rapor")
            if dash and dash.winfo_exists():
                dash.lift(); dash.focus_force(); return
        self.form_manager.open_form("paket_rapor", PaketRaporForm)

    def _open_dashboard_perf_monitor(self):
        from ui.dashboard_perf_monitor import DashboardPerfMonitor
        if self.form_manager.is_form_open("dashboard_perf"):
            dash = self.form_manager.get_active_form("dashboard_perf")
            if dash and dash.winfo_exists():
                dash.lift(); dash.focus_force(); return
        self.form_manager.open_form("dashboard_perf", DashboardPerfMonitor)

    def _open_siparis_dokum(self, stage_key, stage_title):
        start, end = self._parse_dates()
        if not start or not end:
            return
        self.SiparisDokumDialog(self.root, self, stage_key, stage_title, start, end)

    # DB write guard
    def _database_connection_state(self):
        """SQL ve Firebird bağlantı durumunu tek yerden döndürür."""
        try:
            sql_ok = getattr(self.db_manager, "_sql_conn_obj", None) is not None
        except Exception:
            sql_ok = False

        try:
            fb_ok = getattr(self.db_manager, "_firebird_conn_obj", None) is not None
        except Exception:
            fb_ok = False

        return bool(sql_ok), bool(fb_ok)

    def is_database_write_safe(self) -> bool:
        """
        Yazma izni:
        - SQL bağlı olmalı
        - Firebird bağlı olmalı
        Herhangi biri kopuksa INSERT/UPDATE/DELETE vb. engellenir.
        """
        sql_ok, fb_ok = self._database_connection_state()
        return bool(sql_ok and fb_ok)

    def _show_database_write_blocked(self, reason: str = ""):
        """Yazma bloklandı uyarısını ana thread üzerinden gösterir."""
        try:
            now = time.monotonic()
            if now - getattr(self, "_last_db_write_block_popup_at", 0.0) < 3.0:
                return
            self._last_db_write_block_popup_at = now
        except Exception:
            pass

        msg = str(reason or "").strip() or (
            "FB veya SQL bağlantısı kopuk. Kayıt veritabanına yazılmadı."
        )

        def _ui():
            try:
                messagebox.showwarning(
                    "Bağlantı Sorunu - Kayıt Engellendi",
                    msg + "\n\nLütfen Admin'e haber verin.",
                    parent=self.root,
                )
            except Exception:
                pass
            try:
                if hasattr(self, "_update_status_labels"):
                    self._update_status_labels()
            except Exception:
                pass

        try:
            self.root.after(0, _ui)
        except Exception:
            pass

    def _install_database_write_guard(self):
        """DatabaseManager üzerinden yapılan veri yazmalarını bağlantı sağlığına bağlar."""
        try:
            from core.db_write_guard import install_db_write_guard
            install_db_write_guard(
                self.db_manager,
                health_provider=self.is_database_write_safe,
                on_block=self._show_database_write_blocked,
            )
            logger.info("DB write guard aktif: FB ve SQL bağlı değilse veri yazma engellenecek.")
        except Exception as exc:
            logger.warning("DB write guard kurulamadı: %s", exc)

    # Status / timers
    def _schedule_status_update(self):
        if self._is_closing:
            return
        self._update_status_labels()
        job = self.root.after(15000, self._schedule_status_update)
        self._refresh_jobs.append(job)

    def _update_status_labels(self):
        sql_ok, fb_ok = self._database_connection_state()

        connected = self._tr("common.connected", default="BAĞLI")
        disconnected = self._tr("common.disconnected", default="KOPUK")
        sql_text  = f"SQL: {connected}" if sql_ok else f"SQL: {disconnected}"
        fb_text   = f"FB: {connected}" if fb_ok else f"FB: {disconnected}"
        sql_color = COLORS['success'] if sql_ok else COLORS['error']
        fb_color  = COLORS['success'] if fb_ok  else COLORS['error']

        for lbl in (self.lbl_status_sql_top, self.lbl_status_sql_bottom):
            if lbl: lbl.config(text=sql_text, fg=sql_color)
        for lbl in (self.lbl_status_firebird_top, self.lbl_status_firebird_bottom):
            if lbl: lbl.config(text=fb_text, fg=fb_color)
        if self.lbl_status_bottom:
            self.lbl_status_bottom.config(text=self._tr('common.system_ready', default='Sistem Hazır'))

        try:
            self._update_connection_health_banner(sql_ok, fb_ok)
        except Exception:
            pass

    def _stop_connection_health_blink(self):
        # Bağlantı sağlık bannerı yanıp sönmesini durdurur.
        job = getattr(self, "_conn_banner_blink_job", None)
        if job:
            try:
                self.root.after_cancel(job)
            except Exception:
                pass
        self._conn_banner_blink_job = None
        self._conn_banner_blink_state = False

    def _blink_connection_health_banner(self):
        # FB veya SQL kopuksa kırmızı bannerı yanıp söndürür.
        try:
            if getattr(self, "_is_closing", False):
                self._conn_banner_blink_job = None
                return

            lbl = getattr(self, "lbl_connection_health_banner", None)
            host = getattr(self, "conn_health_banner_host", None)
            if lbl is None:
                self._conn_banner_blink_job = None
                return

            self._conn_banner_blink_state = not bool(getattr(self, "_conn_banner_blink_state", False))
            bg = "#dc2626" if self._conn_banner_blink_state else "#7f1d1d"

            try:
                lbl.config(bg=bg, fg="#ffffff")
            except Exception:
                pass
            try:
                if host:
                    host.config(bg=bg)
            except Exception:
                pass

            self._conn_banner_blink_job = self.root.after(550, self._blink_connection_health_banner)
        except Exception:
            self._conn_banner_blink_job = None

    def _update_connection_health_banner(self, sql_ok: bool, fb_ok: bool):
        # Üst orta alana bağlantı sağlık mesajı basar.
        # - FB ve SQL ikisi de bağlıysa yeşil zemin / beyaz yazı.
        # - Herhangi biri kopuksa kırmızı yanıp sönen uyarı.
        lbl = getattr(self, "lbl_connection_health_banner", None)
        host = getattr(self, "conn_health_banner_host", None)
        if lbl is None:
            return

        sql_ok = bool(sql_ok)
        fb_ok = bool(fb_ok)

        if sql_ok and fb_ok:
            self._stop_connection_health_blink()
            text = "✅ SORUN YOK, HER ŞEY KONTROL ALTINDA KAYITTADIR"
            bg = "#15803d"
            fg = "#ffffff"
            lbl.config(text=text, bg=bg, fg=fg)
            try:
                if host:
                    host.config(bg=COLORS.get("card_bg", "#111827"))
            except Exception:
                pass
            return

        sql_text = "BAĞLI" if sql_ok else "KOPUK"
        fb_text = "BAĞLI" if fb_ok else "KOPUK"
        lbl.config(
            text=f"🚨 SORUN VAR! ADMIN'E SORUNUZ  |  FB: {fb_text}  SQL: {sql_text}",
            fg="#ffffff",
        )

        if not getattr(self, "_conn_banner_blink_job", None):
            self._blink_connection_health_banner()

    def _schedule_refresh(self):
        if self._is_closing:
            return
        job = self.root.after(self.REFRESH_INTERVAL, self._auto_refresh)
        self._refresh_jobs.append(job)

    def _auto_refresh(self):
        if self._is_closing:
            return
        self._refresh_all_cards()
        self._schedule_refresh()

    def _on_all_forms_closed(self):
        if self._is_closing:
            return
        self._voice_active_form_instances = {}
        self._last_active_production_form = ""
        if str((getattr(self, "_voice_context", {}) or {}).get("last_target", "")).strip().lower() in self._PRODUCTION_ROLES:
            self._voice_set_context(last_target="dashboard")
        try:
            self.root.deiconify()
            self.root.lift()
            self.root.focus_force()
        except Exception as e:
            logger.debug("Root deiconify/lift hatası: %s", e)

    def _start_idle_timer(self):
        import time as _time
        self._last_activity = _time.monotonic()
        self._idle_job = None

        def _reset_idle(event=None):
            self._last_activity = _time.monotonic()

        try:
            self.root.bind_all("<Motion>",    _reset_idle, add="+")
            self.root.bind_all("<KeyPress>",  _reset_idle, add="+")
            self.root.bind_all("<ButtonPress>", _reset_idle, add="+")
        except Exception as e:
            logger.debug("Idle bind hatası: %s", e)

        try:
            self.root.bind_all("<Button-1>", self._on_click_speak, add="+")
        except Exception:
            pass

        self._schedule_idle_check()

    def _schedule_idle_check(self):
        if self._is_closing:
            return
        self._idle_job = self.root.after(30_000, self._check_idle)
        self._refresh_jobs.append(self._idle_job)

    def _check_idle(self):
        if self._is_closing:
            return
        import time as _time
        elapsed_ms = (_time.monotonic() - self._last_activity) * 1000
        if elapsed_ms >= self.IDLE_TIMEOUT_MS:
            logger.info("30 dakika hareketsizlik — login ekranına dönülüyor")
            self._do_logout(reason="idle")
        else:
            self._schedule_idle_check()

    def _logout_button_clicked(self):
        if self._is_closing:
            return
        try:
            if not messagebox.askyesno(
                "Çıkış Yap",
                "Oturumu kapatıp giriş ekranına dönmek istiyor musunuz?",
                parent=self.root,
            ):
                return
        except Exception as exc:
            logger.warning("Çıkış onayı gösterilemedi, logout iptal edildi: %s", exc)
            return
        self._do_logout(reason="button")

    def _do_logout(self, reason="manual"):
        if self._is_closing:
            return
        if os.getenv("MODEKS_DEBUG_STEPS", "").strip().lower() in {"1", "true", "yes", "on", "debug"}:
            import traceback
            logger.debug("_do_logout çağrı izi reason=%s:\n%s", reason, "".join(traceback.format_stack(limit=10)))
        self._is_closing = True
        try:
            _mds_stop_music_local()
        except Exception:
            pass

        for job in list(self._refresh_jobs):
            try:
                self.root.after_cancel(job)
            except Exception as e:
                logger.debug("Job cancel hatası: %s", e)
        self._refresh_jobs.clear()

        try:
            self.reconnect_manager.stop()
        except Exception as e:
            logger.debug("Reconnect manager stop hatası: %s", e)
        try:
            if self.backup_scheduler:
                self.backup_scheduler.stop()
        except Exception as e:
            logger.debug("Backup scheduler stop hatası: %s", e)
        try:
            self.form_manager.close_all_forms()
        except Exception as e:
            logger.debug("Form manager close_all hatası: %s", e)

        def _go_login():
            try:
                for w in list(self.root.winfo_children()):
                    try:
                        w.destroy()
                    except Exception as e:
                        logger.debug("Widget destroy hatası: %s", e)
            except Exception as e:
                logger.debug("Widget temizleme hatası: %s", e)
            if self._on_logout:
                try:
                    self._on_logout()
                except Exception as e:
                    logger.debug("on_logout callback hatası: %s", e)

        try:
            self.root.after(100, _go_login)
        except Exception as e:
            logger.debug("root.after hatası: %s", e)
            _go_login()


    def _open_siparis_items_window(self, siparis_no, musteri="", parent=None):
        """Ana dashboard döküm penceresinden çift tıklanınca SIPAYRINTI içeriğini açar."""
        if not siparis_no:
            return
        detail_win = tk.Toplevel(parent or self.root)
        detail_win.title(f"SİPARİŞ İÇERİĞİ - {siparis_no}")
        detail_win.geometry("1100x620")
        detail_win.minsize(850, 450)

        header = tk.Frame(detail_win, bg="#334155", height=60)
        header.pack(fill="x")
        header.pack_propagate(False)
        tk.Label(header, text=f"Sipariş No: {siparis_no}", font=("Segoe UI", 15, "bold"), fg="white", bg="#334155").pack(side="left", padx=18, pady=14)
        tk.Label(header, text=f"Müşteri: {musteri or ''}", font=("Segoe UI", 12), fg="#cbd5e1", bg="#334155").pack(side="left", padx=18, pady=14)
        tk.Button(header, text="Kapat", bg="#dc2626", fg="white", relief="flat", padx=12, command=detail_win.destroy).pack(side="right", padx=12, pady=14)

        box = tk.Frame(detail_win)
        box.pack(fill="both", expand=True, padx=10, pady=10)
        cols = ("MODEL", "RENK", "BOY", "EN", "ADET", "M2", "ACIKLAMA")
        tree = ttk.Treeview(box, columns=cols, show="headings")
        vsb = ttk.Scrollbar(box, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=vsb.set)
        for col, title, width in zip(cols, ["Model", "Renk", "Boy", "En", "Adet", "M²", "Açıklama"], [220, 220, 80, 80, 80, 100, 260]):
            tree.heading(col, text=title)
            tree.column(col, width=width, anchor="e" if col == "M2" else ("center" if col in ("BOY", "EN", "ADET") else "w"))
        tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        footer = tk.Label(detail_win, text="Yükleniyor...", bg="#f1f5f9", fg="#334155", font=("Segoe UI", 10, "bold"))
        footer.pack(fill="x")

        def _qcol(name):
            return "[" + str(name or "").replace("]", "]]") + "]"

        def worker():
            cur = None
            try:
                conn = self.db_manager.get_sql_conn()
                if not conn:
                    raise Exception("SQL bağlantısı yok")
                cur = conn.cursor()
                try:
                    if hasattr(self.db_manager, "configure_cursor_timeout"):
                        self.db_manager.configure_cursor_timeout(cur)
                except Exception:
                    pass
                cur.execute("SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME='SIPAYRINTI'")
                cols_db = {str(r[0]).strip().upper(): str(r[0]).strip() for r in cur.fetchall() if r and r[0]}
                if "SIPARISNO" not in cols_db:
                    raise Exception("SIPAYRINTI.SIPARISNO kolonu bulunamadı")
                def expr(name, fallback="CAST('' AS NVARCHAR(255))"):
                    col = cols_db.get(name.upper())
                    return _qcol(col) if col else fallback
                siparis_no_raw = str(siparis_no or "").strip()
                siparis_no_digits = "".join(ch for ch in siparis_no_raw if ch.isdigit())
                siparisno_expr = "LTRIM(RTRIM(CAST(" + _qcol(cols_db['SIPARISNO']) + " AS NVARCHAR(100))))"

                sql = f"""
                    SELECT {expr('MODEL')}, {expr('RENK')}, {expr('BOY', '0')}, {expr('EN', '0')},
                           {expr('ADET', '0')}, {expr('M2', '0')}, {expr('ACIKLAMA')}
                    FROM SIPAYRINTI WITH (NOLOCK)
                    WHERE {siparisno_expr} = ?
                       OR (? <> '' AND {siparisno_expr} = ?)
                """
                cur.execute(sql, (siparis_no_raw, siparis_no_digits, siparis_no_digits))
                rows = cur.fetchall()
                def apply():
                    try:
                        tree.delete(*tree.get_children())
                    except Exception:
                        pass
                    total_adet = 0
                    total_m2 = 0.0
                    for r in rows:
                        try: adet = int(float(r[4] or 0))
                        except Exception: adet = 0
                        try: m2 = float(r[5] or 0)
                        except Exception: m2 = 0.0
                        total_adet += adet
                        total_m2 += m2
                        m2s = f"{m2:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
                        tree.insert("", "end", values=(r[0] or "", r[1] or "", r[2] or "", r[3] or "", adet, m2s, r[6] or ""))
                    total_m2s = f"{total_m2:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
                    footer.config(text=f"TOPLAM: {total_adet} ADET | {total_m2s} m²")
                try:
                    detail_win.after(0, apply)
                except Exception:
                    pass
            except Exception as e:
                logger.exception("Sipariş içerik penceresi hatası: %s", e)
                try:
                    detail_win.after(0, lambda err=e: messagebox.showerror("Sipariş İçeriği", f"İçerik açılamadı:\n{err}", parent=detail_win))
                except Exception:
                    pass
            finally:
                if cur is not None:
                    try: cur.close()
                    except Exception: pass
        Thread(target=worker, daemon=True).start()

    class SiparisDokumDialog:
        """Ana dashboard kartına tıklayınca açılan sipariş döküm penceresi.
        Tamamlanan ve Bekleyen sekmeleri içerir."""

        def __init__(self, parent, main_app, stage_key, stage_title, start, end):
            self.main_app = main_app
            self.stage_key = stage_key
            self.stage_title = stage_title
            self.start = start
            self.end = end
            self._is_closed = False
            self._load_token = 0

            self.top = tk.Toplevel(parent)
            self.top.title(f"{stage_title} — Sipariş Dökümü")
            self.top.configure(bg="#f1f5f9")
            self.top.geometry("1200x700")
            self.top.minsize(900, 500)

            # Ekran ortala
            try:
                sw = self.top.winfo_screenwidth()
                sh = self.top.winfo_screenheight()
                x = (sw - 1200) // 2
                y = (sh - 700) // 2
                self.top.geometry(f"1200x700+{x}+{y}")
            except Exception:
                pass

            self._build_ui()
            self._load_data()

        def _build_ui(self):
            hdr = tk.Frame(self.top, bg="#1e293b", height=52)
            hdr.pack(fill="x")
            hdr.pack_propagate(False)

            tk.Label(hdr, text=f"📋 {self.stage_title} — Sipariş Dökümü",
                     font=("Segoe UI", 13, "bold"), fg="white", bg="#1e293b").pack(side="left", padx=14, pady=12)

            tk.Button(hdr, text="✖ Kapat", font=("Segoe UI", 10, "bold"),
                      bg="#c0392b", fg="white", relief="flat", padx=12, pady=5,
                      command=self._close).pack(side="right", padx=(0, 10), pady=10)

            tk.Button(hdr, text="🔄 Yenile", font=("Segoe UI", 10, "bold"),
                      bg="#3498db", fg="white", relief="flat", padx=12, pady=5,
                      command=self._refresh).pack(side="right", padx=4, pady=10)

            self.notebook = ttk.Notebook(self.top)
            self.notebook.pack(fill="both", expand=True, padx=8, pady=(6, 8))

            self.tab_tamamlanan = tk.Frame(self.notebook, bg="#f8fafc")
            self.tab_bekleyen = tk.Frame(self.notebook, bg="#f8fafc")

            self.notebook.add(self.tab_tamamlanan, text="Tamamlanan")
            self.notebook.add(self.tab_bekleyen, text="Bekleyen")

            self.tree_tamamlanan, self.lbl_info_tamamlanan = self._build_tree_tab(self.tab_tamamlanan)
            self.tree_bekleyen, self.lbl_info_bekleyen = self._build_tree_tab(self.tab_bekleyen)

            self.top.protocol("WM_DELETE_WINDOW", self._close)
            self.top.grab_set()

        def _build_tree_tab(self, parent):
            frame = tk.Frame(parent, bg="#f8fafc")
            frame.pack(fill="both", expand=True, padx=6, pady=6)
            frame.grid_rowconfigure(0, weight=1)
            frame.grid_columnconfigure(0, weight=1)

            cols = ("sip_no", "model", "renk", "musteri", "adet", "m2", "tarih")
            tree = ttk.Treeview(frame, columns=cols, show="headings", selectmode="browse")
            tree.heading("sip_no", text="SipNo")
            tree.heading("model", text="Model")
            tree.heading("renk", text="Renk")
            tree.heading("musteri", text="Müşteri")
            tree.heading("adet", text="Adet")
            tree.heading("m2", text="m²")
            tree.heading("tarih", text="Tarih")

            tree.column("sip_no", width=90, anchor="center")
            tree.column("model", width=100, anchor="center")
            tree.column("renk", width=120, anchor="center")
            tree.column("musteri", width=200, anchor="w")
            tree.column("adet", width=70, anchor="center")
            tree.column("m2", width=80, anchor="center")
            tree.column("tarih", width=110, anchor="center")

            vsb = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
            tree.configure(yscrollcommand=vsb.set)

            tree.grid(row=0, column=0, sticky="nsew")
            vsb.grid(row=0, column=1, sticky="ns")

            tree.bind("<Double-1>", lambda e, t=tree: self._on_double_click(e, t))

            lbl = tk.Label(parent, text="Yükleniyor...", font=("Segoe UI", 9, "bold"),
                           bg="#f8fafc", fg="#475569", anchor="w")
            lbl.pack(fill="x", padx=10, pady=(0, 6))

            return tree, lbl

        def _load_data(self):
            self._load_token += 1
            token = self._load_token
            Thread(target=self._worker, args=(token,), daemon=True).start()

        def _worker(self, token):
            try:
                conn = self.main_app.db_manager.get_sql_conn()
                cur = conn.cursor()
                start_str = self.start.strftime("%Y-%m-%d")
                end_str = self.end.strftime("%Y-%m-%d")

                siparis_tarih_expr = self.main_app._siparis_tarih_expr(cur)
                onay_var_expr = self.main_app._onay_var_expr(cur)
                onay_status_expr = self.main_app._onay_status_expr(cur)
                onay_date_fast_expr = self.main_app._onay_date_expr(cur)
                kesim_expr = self.main_app._stage_datetime_expr(cur, "KESIM_Tarih", "KESIM")
                etiket_expr = self.main_app._stage_datetime_expr(cur, "ETIKETTARIH_Tarih", "ETIKETTARIH")
                tutkal_expr = self.main_app._stage_datetime_expr(cur, "TUTKAL_Tarih", "TUTKAL")
                membran_expr = self.main_app._stage_datetime_expr(cur, "MEMBRAN_Tarih", "MEMBRAN")
                paket_expr = self.main_app._stage_datetime_expr(cur, "PAKETLEME_Tarih", "PAKETLEME")
                sevk_expr = self.main_app._stage_datetime_expr(cur, "SEVKTARIHI_Tarih", "SEVKTARIHI")
                kargo_case_expr = self.main_app._kargo_case_expr(cur)
                kargo_condition = f"{kargo_case_expr}=1"
                fab_condition = f"{kargo_case_expr}=0"
                not_cancelled = "(IPTAL IS NULL OR IPTAL = '' OR LTRIM(RTRIM(IPTAL)) = '')"
                baski_skip = "UPPER(ISNULL(LTRIM(RTRIM(BASKI)),'')) = 'BASILMICAK'"
                m2_expr = "ISNULL(TOPLAMM2,ISNULL(M2,0))"

                stage = self.stage_key
                rows_tamamlanan = []
                rows_bekleyen = []
                date_col_tamamlanan = ""
                date_col_bekleyen = ""

                if stage == "onay":
                    date_col_tamamlanan = onay_date_fast_expr
                    where_t = f"""((({onay_date_fast_expr} >= ? AND {onay_date_fast_expr} < ?)
                    OR (({onay_date_fast_expr} IS NULL OR {onay_date_fast_expr} < '1900-01-02')
                        AND {onay_status_expr}
                        AND {siparis_tarih_expr} >= ? AND {siparis_tarih_expr} < ?))
                    AND {not_cancelled})"""
                    cur.execute(f"""SELECT TOP 5000 SIPARISNO, MODEL, RENK, MUSTERI, ADET, {m2_expr},
                        ISNULL({onay_date_fast_expr}, '1900-01-01') AS TARIH
                        FROM SIPARISLER WITH (NOLOCK) WHERE {where_t}
                        ORDER BY TARIH DESC""", (start_str, end_str, start_str, end_str))
                    rows_tamamlanan = cur.fetchall()

                    where_b = f"""{onay_var_expr} AND {not_cancelled}
                    AND ({onay_date_fast_expr} IS NULL OR {onay_date_fast_expr} < '1900-01-02')"""
                    cur.execute(f"""SELECT TOP 5000 SIPARISNO, MODEL, RENK, MUSTERI, ADET, {m2_expr},
                        ISNULL({siparis_tarih_expr}, '1900-01-01') AS TARIH
                        FROM SIPARISLER WITH (NOLOCK) WHERE {where_b}
                        ORDER BY TARIH DESC""")
                    rows_bekleyen = cur.fetchall()

                elif stage == "cnc":
                    date_col_tamamlanan = kesim_expr
                    where_t = f"{kesim_expr} IS NOT NULL AND {kesim_expr} >= ? AND {kesim_expr} < ? AND {not_cancelled}"
                    cur.execute(f"""SELECT TOP 5000 SIPARISNO, MODEL, RENK, MUSTERI, ADET, {m2_expr},
                        ISNULL({kesim_expr}, '1900-01-01') AS TARIH
                        FROM SIPARISLER WITH (NOLOCK) WHERE {where_t}
                        ORDER BY TARIH DESC""", (start_str, end_str))
                    rows_tamamlanan = cur.fetchall()

                    where_b = f"""{kesim_expr} IS NULL AND {onay_var_expr} AND {not_cancelled}
                    AND {sevk_expr} IS NULL AND {siparis_tarih_expr} >= '2026-01-01'"""
                    cur.execute(f"""SELECT TOP 5000 SIPARISNO, MODEL, RENK, MUSTERI, ADET, {m2_expr},
                        ISNULL({siparis_tarih_expr}, '1900-01-01') AS TARIH
                        FROM SIPARISLER WITH (NOLOCK) WHERE {where_b}
                        ORDER BY TARIH DESC""")
                    rows_bekleyen = cur.fetchall()

                elif stage == "etiket":
                    date_col_tamamlanan = etiket_expr
                    where_t = f"{etiket_expr} IS NOT NULL AND {etiket_expr} >= ? AND {etiket_expr} < ? AND {not_cancelled}"
                    cur.execute(f"""SELECT TOP 5000 SIPARISNO, MODEL, RENK, MUSTERI, ADET, {m2_expr},
                        ISNULL({etiket_expr}, '1900-01-01') AS TARIH
                        FROM SIPARISLER WITH (NOLOCK) WHERE {where_t}
                        ORDER BY TARIH DESC""", (start_str, end_str))
                    rows_tamamlanan = cur.fetchall()

                    where_b = f"""{kesim_expr} IS NOT NULL AND {etiket_expr} IS NULL AND {sevk_expr} IS NULL
                    AND {not_cancelled} AND {siparis_tarih_expr} >= '2026-01-01'"""
                    cur.execute(f"""SELECT TOP 5000 SIPARISNO, MODEL, RENK, MUSTERI, ADET, {m2_expr},
                        ISNULL({siparis_tarih_expr}, '1900-01-01') AS TARIH
                        FROM SIPARISLER WITH (NOLOCK) WHERE {where_b}
                        ORDER BY TARIH DESC""")
                    rows_bekleyen = cur.fetchall()

                elif stage == "membran":
                    date_col_tamamlanan = membran_expr
                    where_t = f"{membran_expr} IS NOT NULL AND {membran_expr} >= ? AND {membran_expr} < ? AND {not_cancelled}"
                    cur.execute(f"""SELECT TOP 5000 SIPARISNO, MODEL, RENK, MUSTERI, ADET, {m2_expr},
                        ISNULL({membran_expr}, '1900-01-01') AS TARIH
                        FROM SIPARISLER WITH (NOLOCK) WHERE {where_t}
                        ORDER BY TARIH DESC""", (start_str, end_str))
                    rows_tamamlanan = cur.fetchall()

                    where_b = f"""{kesim_expr} IS NOT NULL AND {etiket_expr} IS NOT NULL
                    AND {tutkal_expr} IS NOT NULL AND {membran_expr} IS NULL
                    AND {sevk_expr} IS NULL AND NOT ({baski_skip})
                    AND {not_cancelled} AND {siparis_tarih_expr} >= '2026-01-01'"""
                    cur.execute(f"""SELECT TOP 5000 SIPARISNO, MODEL, RENK, MUSTERI, ADET, {m2_expr},
                        ISNULL({siparis_tarih_expr}, '1900-01-01') AS TARIH
                        FROM SIPARISLER WITH (NOLOCK) WHERE {where_b}
                        ORDER BY TARIH DESC""")
                    rows_bekleyen = cur.fetchall()

                elif stage == "paket":
                    date_col_tamamlanan = paket_expr
                    where_t = f"{paket_expr} IS NOT NULL AND {paket_expr} >= ? AND {paket_expr} < ? AND {not_cancelled}"
                    cur.execute(f"""SELECT TOP 5000 SIPARISNO, MODEL, RENK, MUSTERI, ADET, {m2_expr},
                        ISNULL({paket_expr}, '1900-01-01') AS TARIH,
                        CASE WHEN {kargo_condition} THEN 'Kargo' ELSE 'Fab.Tes' END AS TIP
                        FROM SIPARISLER WITH (NOLOCK) WHERE {where_t}
                        ORDER BY TARIH DESC""", (start_str, end_str))
                    rows_tamamlanan = cur.fetchall()

                    where_b = f"""{etiket_expr} IS NOT NULL AND ({membran_expr} IS NOT NULL OR ({baski_skip}))
                    AND {paket_expr} IS NULL AND {sevk_expr} IS NULL
                    AND {not_cancelled} AND {siparis_tarih_expr} >= '2026-01-01'"""
                    cur.execute(f"""SELECT TOP 5000 SIPARISNO, MODEL, RENK, MUSTERI, ADET, {m2_expr},
                        ISNULL({siparis_tarih_expr}, '1900-01-01') AS TARIH,
                        CASE WHEN {kargo_condition} THEN 'Kargo' ELSE 'Fab.Tes' END AS TIP
                        FROM SIPARISLER WITH (NOLOCK) WHERE {where_b}
                        ORDER BY TARIH DESC""")
                    rows_bekleyen = cur.fetchall()

                elif stage == "kargo":
                    date_col_tamamlanan = sevk_expr
                    where_t = f"{sevk_expr} >= ? AND {sevk_expr} < ? AND {kargo_condition} AND {not_cancelled}"
                    cur.execute(f"""SELECT TOP 5000 SIPARISNO, MODEL, RENK, MUSTERI, ADET, {m2_expr},
                        ISNULL({sevk_expr}, '1900-01-01') AS TARIH
                        FROM SIPARISLER WITH (NOLOCK) WHERE {where_t}
                        ORDER BY TARIH DESC""", (start_str, end_str))
                    rows_tamamlanan = cur.fetchall()

                    # MODEKS FIX: Gereksiz tekrarlanan import kaldırıldı (date/timedelta zaten import edilmiş)
                    try:
                        ready_days = max(1, int(os.getenv("MODEKS_TESLIME_HAZIR_GUN", "90")))
                    except Exception:
                        ready_days = 90
                    ready_cutoff = (date.today() - timedelta(days=ready_days)).strftime("%Y-%m-%d")
                    # MODEKS FIX: ready_cutoff'u f-string yerine parametre olarak geç
                    where_b = f"""{paket_expr} IS NOT NULL AND {sevk_expr} IS NULL
                    AND {kargo_condition} AND {not_cancelled}
                    AND ({siparis_tarih_expr} IS NULL OR {siparis_tarih_expr} >= ?)"""
                    cur.execute(f"""SELECT TOP 5000 SIPARISNO, MODEL, RENK, MUSTERI, ADET, {m2_expr},
                        ISNULL({paket_expr}, '1900-01-01') AS TARIH
                        FROM SIPARISLER WITH (NOLOCK) WHERE {where_b}
                        ORDER BY TARIH DESC""", (ready_cutoff,))
                    rows_bekleyen = cur.fetchall()

                elif stage == "fabrika":
                    date_col_tamamlanan = sevk_expr
                    where_t = f"{sevk_expr} >= ? AND {sevk_expr} < ? AND {fab_condition} AND {not_cancelled}"
                    cur.execute(f"""SELECT TOP 5000 SIPARISNO, MODEL, RENK, MUSTERI, ADET, {m2_expr},
                        ISNULL({sevk_expr}, '1900-01-01') AS TARIH
                        FROM SIPARISLER WITH (NOLOCK) WHERE {where_t}
                        ORDER BY TARIH DESC""", (start_str, end_str))
                    rows_tamamlanan = cur.fetchall()

                    # MODEKS FIX: Gereksiz tekrarlanan import kaldırıldı (date/timedelta zaten import edilmiş)
                    try:
                        ready_days = max(1, int(os.getenv("MODEKS_TESLIME_HAZIR_GUN", "90")))
                    except Exception:
                        ready_days = 90
                    ready_cutoff = (date.today() - timedelta(days=ready_days)).strftime("%Y-%m-%d")
                    # MODEKS FIX: ready_cutoff'u f-string yerine parametre olarak geç
                    where_b = f"""{paket_expr} IS NOT NULL AND {sevk_expr} IS NULL
                    AND {fab_condition} AND {not_cancelled}
                    AND ({siparis_tarih_expr} IS NULL OR {siparis_tarih_expr} >= ?)"""
                    cur.execute(f"""SELECT TOP 5000 SIPARISNO, MODEL, RENK, MUSTERI, ADET, {m2_expr},
                        ISNULL({paket_expr}, '1900-01-01') AS TARIH
                        FROM SIPARISLER WITH (NOLOCK) WHERE {where_b}
                        ORDER BY TARIH DESC""", (ready_cutoff,))
                    rows_bekleyen = cur.fetchall()

                # MODEKS FIX: cursor her durumda kapatılsın
                try:
                    cur.close()
                except Exception:
                    pass

                if token != self._load_token:
                    return

                def _update():
                    if self._is_closed:
                        return
                    # MODEKS FIX: Widget yok edilmişse erken çık
                    try:
                        if not self.top.winfo_exists():
                            return
                    except Exception:
                        return
                    self._fill_tree(self.tree_tamamlanan, rows_tamamlanan, self.lbl_info_tamamlanan, has_tip=(stage == "paket"))
                    self._fill_tree(self.tree_bekleyen, rows_bekleyen, self.lbl_info_bekleyen, has_tip=(stage == "paket"))

                try:
                    if self.top.winfo_exists():
                        self.top.after(0, _update)
                except Exception:
                    pass

            except Exception as e:
                err_msg = str(e)
                logger.exception("Sipariş dökümü yükleme hatası: %s", err_msg)
                def _err(msg=err_msg):
                    if self._is_closed:
                        return
                    try:
                        if not self.top.winfo_exists():
                            return
                        self.lbl_info_tamamlanan.config(text=f"Hata: {msg}")
                        self.lbl_info_bekleyen.config(text=f"Hata: {msg}")
                    except Exception:
                        pass
                try:
                    if self.top.winfo_exists():
                        self.top.after(0, _err)
                except Exception:
                    pass

        def _fill_tree(self, tree, rows, lbl_info, has_tip=False):
            # MODEKS FIX: Widget yok edilmişse erken çık
            try:
                if not tree.winfo_exists():
                    return
            except Exception:
                return
            try:
                tree.delete(*tree.get_children())
            except Exception:
                try:
                    for item in tree.get_children():
                        tree.delete(item)
                except Exception:
                    pass
            total_m2 = 0.0
            for row in rows:
                try:
                    if not tree.winfo_exists():
                        return
                    sip_no = str(row[0] or "")
                    model = str(row[1] or "")
                    renk = str(row[2] or "")
                    musteri = str(row[3] or "")
                    adet = str(row[4] or "")
                    m2 = float(row[5] or 0)
                    tarih = str(row[6] or "")[:10]
                    if tarih == "1900-01-01":
                        tarih = ""
                    total_m2 += m2
                    vals = (sip_no, model, renk, musteri, adet, f"{m2:.2f}", tarih)
                    tree.insert("", "end", values=vals)
                except Exception:
                    continue
            try:
                if lbl_info.winfo_exists():
                    lbl_info.config(text=f"Toplam: {len(rows)} sipariş | {total_m2:,.1f} m²")
            except Exception:
                pass

        def _on_double_click(self, event, tree):
            selection = tree.selection()
            if not selection:
                return
            item = tree.item(selection[0])
            vals = item.get("values", [])
            sip_no = vals[0] if vals else ""
            musteri = vals[3] if len(vals) > 3 else ""
            if not sip_no:
                return
            try:
                self.main_app._open_siparis_items_window(sip_no, musteri, parent=self.top)
            except Exception as err:
                logger.exception("Sipariş içerik açma hatası: %s", err)
                messagebox.showerror("Hata", f"Sipariş içeriği açılamadı:\n{err}", parent=self.top)

        def _refresh(self):
            self._load_data()

        def _close(self):
            self._is_closed = True
            try:
                self.top.grab_release()
            except Exception:
                pass
            try:
                self.top.destroy()
            except Exception:
                pass

    def on_close(self):
        if self._is_closing:
            return

        self._is_closing = True
        global _MDS_TTS_STOP
        _MDS_TTS_STOP = True
        logger.info("Program kapatılıyor...")
        if os.getenv("MODEKS_DEBUG_STEPS", "").strip().lower() in {"1", "true", "yes", "on", "debug"}:
            import traceback
            logger.debug("on_close çağrı izi:\n%s", "".join(traceback.format_stack(limit=8)))

        for job in list(self._refresh_jobs):
            try:
                self.root.after_cancel(job)
            except Exception:
                pass
        self._refresh_jobs.clear()

        try:
            self.reconnect_manager.stop()
        except Exception:
            pass

        try:
            if self.backup_scheduler:
                self.backup_scheduler.stop()
        except Exception:
            pass

        try:
            self.form_manager.close_all_forms()
        except Exception:
            pass

        try:
            self.db_manager.close_all()
            logger.info("DB bağlantıları kapatıldı")
        except Exception as e:
            logger.debug("DB close hatası: %s", e)

        try:
            self.root._modeks_allow_exit = True
            self.root.destroy()
            logger.info("Pencere kapatıldı")
        except Exception as e:
            logger.debug("Destroy hatası: %s", e)

# === MODEKS SAGLIK KONTROL PATCH ===
def _mds_open_saglik_kontrol(self):
    try:
        old = getattr(self, "_saglik_window", None)
        if old is not None and old.winfo_exists():
            old.lift()
            old.focus_force()
            return
    except Exception:
        pass
    try:
        from ui.system_health_dashboard import SystemHealthDashboard
        self._saglik_window = SystemHealthDashboard(self.root, self.db_manager)
        try:
            self._saglik_window.lift()
            self._saglik_window.focus_force()
        except Exception:
            pass
    except Exception as e:
        try:
            messagebox.showerror(
                "Sistem Sağlık Kontrolü",
                "Sağlık kontrol modülü açılamadı:\n" + str(e),
                parent=self.root,
            )
        except Exception:
            logger.warning("Sağlık kontrol modülü açılamadı: %s", e)

MDSCRMApp._open_saglik_kontrol = _mds_open_saglik_kontrol
# === /MODEKS SAGLIK KONTROL PATCH ===


# ============================================================
# MODEKS FORCE SES SEC BUTTON PATCH
# Admin üst barında 🎙 Ses Seç butonunu runtime'da zorla ekler.
# ============================================================

def _modeks_force_voice_normalize(value: str) -> str:
    try:
        raw = str(value or "").strip()
    except Exception:
        raw = ""

    if raw == "tr-TR-EmelNeural" or "emel" in raw.lower():
        return "tr-TR-EmelNeural"

    return "tr-TR-AhmetNeural"


def _modeks_force_voice_file_path():
    try:
        return os.path.join(_mds_project_root(), "MDS_TTS_VOICE.txt")
    except Exception:
        try:
            return os.path.join(os.getcwd(), "MDS_TTS_VOICE.txt")
        except Exception:
            return "MDS_TTS_VOICE.txt"


def _modeks_force_voice_read():
    try:
        if "_mds_get_tts_voice" in globals():
            return _modeks_force_voice_normalize(_mds_get_tts_voice(None))
    except Exception:
        pass

    try:
        path = _modeks_force_voice_file_path()
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                return _modeks_force_voice_normalize(f.read())
    except Exception:
        pass

    try:
        return _modeks_force_voice_normalize(os.environ.get("MDS_EDGE_TTS_VOICE", ""))
    except Exception:
        pass

    return "tr-TR-AhmetNeural"


def _modeks_force_voice_save(app, voice):
    voice = _modeks_force_voice_normalize(voice)

    try:
        os.environ["MDS_EDGE_TTS_VOICE"] = voice
    except Exception:
        pass

    try:
        with open(_modeks_force_voice_file_path(), "w", encoding="utf-8") as f:
            f.write(voice)
    except Exception:
        pass

    try:
        dbm = getattr(app, "db_manager", None)
        if "_mds_set_tts_voice" in globals():
            _mds_set_tts_voice(dbm, voice)
        elif "_mds_db_write_setting" in globals() and dbm is not None:
            _mds_db_write_setting(dbm, "MDS_TTS_VOICE", voice)
    except Exception:
        pass

    return voice


def _modeks_force_voice_label(voice):
    voice = _modeks_force_voice_normalize(voice)
    if voice == "tr-TR-EmelNeural":
        return "Emel - Kadın Türkçe"
    return "Ahmet - Erkek Türkçe"


def _modeks_force_voice_test(app, voice):
    voice = _modeks_force_voice_save(app, voice)
    msg = "MODEKS ses testi. Seçilen ses: " + _modeks_force_voice_label(voice) + "."

    try:
        if "_mds_speak_text_turkish" in globals():
            try:
                _mds_speak_text_turkish(msg, beep=False, stop_music=False)
            except TypeError:
                try:
                    _mds_speak_text_turkish(msg, beep=False)
                except TypeError:
                    _mds_speak_text_turkish(msg)
            return
    except Exception:
        pass

    try:
        messagebox.showinfo("Ses Testi", "Ses fonksiyonu bulunamadi ama seçim kaydedildi.", parent=getattr(app, "root", None))
    except Exception:
        pass


def _modeks_open_voice_selector_popup(app):
    try:
        if str(getattr(app, "rol", "")).lower() != "admin":
            return

        win = tk.Toplevel(app.root)
        win.title("Seslendirici Seç")
        win.configure(bg="#111827")
        win.resizable(False, False)
        win.transient(app.root)
        win.grab_set()

        current = _modeks_force_voice_read()
        var = tk.StringVar(value=current)

        tk.Label(
            win,
            text="🎙 Türkçe Neural Ses Seçimi",
            bg="#111827",
            fg="#f8fafc",
            font=("Segoe UI", 15, "bold"),
        ).pack(fill="x", padx=22, pady=(18, 8))

        tk.Label(
            win,
            text="Ses Testi, Uyarı Gönder, Darboğaz ve Sipariş Takip seslerinde bu seçim kullanılır.",
            bg="#111827",
            fg="#cbd5e1",
            font=("Segoe UI", 9),
            wraplength=440,
            justify="left",
        ).pack(fill="x", padx=22, pady=(0, 12))

        body = tk.Frame(win, bg="#111827")
        body.pack(fill="both", expand=True, padx=22, pady=6)

        options = [
            ("Ahmet - Erkek Türkçe", "tr-TR-AhmetNeural"),
            ("Emel - Kadın Türkçe", "tr-TR-EmelNeural"),
        ]

        for label, voice in options:
            tk.Radiobutton(
                body,
                text=f"{label}  ({voice})",
                variable=var,
                value=voice,
                bg="#111827",
                fg="#e5e7eb",
                selectcolor="#1f2937",
                activebackground="#111827",
                activeforeground="#ffffff",
                font=("Segoe UI", 10, "bold"),
                anchor="w",
            ).pack(fill="x", pady=4)

        btns = tk.Frame(win, bg="#111827")
        btns.pack(fill="x", padx=22, pady=(14, 18))

        def _test():
            _modeks_force_voice_test(app, var.get())

        def _save():
            voice = _modeks_force_voice_save(app, var.get())
            try:
                if getattr(app, "lbl_status_bottom", None) is not None:
                    app.lbl_status_bottom.config(text="Seslendirici seçildi: " + _modeks_force_voice_label(voice))
            except Exception:
                pass
            messagebox.showinfo(
                "Ses Seçimi",
                "Seçilen ses:\n" + _modeks_force_voice_label(voice) + "\n" + voice,
                parent=win,
            )
            win.destroy()

        tk.Button(
            btns,
            text="🔊 Test Et",
            command=_test,
            bg="#2563eb",
            fg="white",
            relief="flat",
            padx=14,
            pady=7,
            font=("Segoe UI", 10, "bold"),
            cursor="hand2",
        ).pack(side="left")

        tk.Button(
            btns,
            text="Kaydet",
            command=_save,
            bg="#16a34a",
            fg="white",
            relief="flat",
            padx=18,
            pady=7,
            font=("Segoe UI", 10, "bold"),
            cursor="hand2",
        ).pack(side="right", padx=(8, 0))

        tk.Button(
            btns,
            text="Kapat",
            command=win.destroy,
            bg="#4b5563",
            fg="white",
            relief="flat",
            padx=14,
            pady=7,
            font=("Segoe UI", 10, "bold"),
            cursor="hand2",
        ).pack(side="right")

        try:
            win.update_idletasks()
            x = app.root.winfo_x() + 180
            y = app.root.winfo_y() + 130
            win.geometry(f"+{x}+{y}")
        except Exception:
            pass

    except Exception:
        try:
            logger.debug("Ses seçici popup açılamadı", exc_info=True)
        except Exception:
            pass


def _modeks_widget_text(widget):
    try:
        return str(widget.cget("text") or "")
    except Exception:
        return ""


def _modeks_walk_widgets(widget):
    try:
        yield widget
        for child in widget.winfo_children():
            yield from _modeks_walk_widgets(child)
    except Exception:
        return


def _modeks_parent_has_button(parent, needle):
    try:
        for child in parent.winfo_children():
            if needle.lower() in _modeks_widget_text(child).lower():
                return True
    except Exception:
        pass
    return False


def _modeks_place_button_in_parent(parent, btn):
    try:
        managers = set()
        for child in parent.winfo_children():
            try:
                mgr = child.winfo_manager()
                if mgr:
                    managers.add(mgr)
            except Exception:
                pass

        if "grid" in managers:
            max_col = 0
            for child in parent.winfo_children():
                try:
                    info = child.grid_info()
                    if info:
                        max_col = max(max_col, int(info.get("column", 0)))
                except Exception:
                    pass
            btn.grid(row=0, column=max_col + 1, padx=4, pady=2, sticky="e")
        else:
            btn.pack(side="left", padx=(4, 0), pady=2)

        return True

    except Exception:
        return False


def _modeks_force_install_voice_button(app, attempt=0):
    try:
        if str(getattr(app, "rol", "")).lower() != "admin":
            return

        root = getattr(app, "root", None)
        if root is None:
            return

        try:
            if not root.winfo_exists():
                return
        except Exception:
            return

        # Zaten varsa tekrar ekleme.
        for w in _modeks_walk_widgets(root):
            if "ses seç" in _modeks_widget_text(w).lower():
                return

        target_parent = None
        priority_words = ["Ses Testi", "Uyarı Gönder", "Ödül Müziği", "Perf Log", "Darboğaz"]

        for word in priority_words:
            for w in _modeks_walk_widgets(root):
                if word.lower() in _modeks_widget_text(w).lower():
                    try:
                        target_parent = w.master
                    except Exception:
                        target_parent = None
                    if target_parent is not None:
                        break
            if target_parent is not None:
                break

        if target_parent is None:
            # UI geç kuruluyorsa tekrar dene.
            if attempt < 8:
                root.after(800, lambda a=attempt + 1: _modeks_force_install_voice_button(app, a))
            return

        if _modeks_parent_has_button(target_parent, "Ses Seç"):
            return

        btn = tk.Button(
            target_parent,
            text="🎙 Ses Seç",
            command=lambda a=app: _modeks_open_voice_selector_popup(a),
            font=("Segoe UI", 9, "bold"),
            bg="#7c3aed",
            fg="white",
            activebackground="#6d28d9",
            activeforeground="white",
            relief="flat",
            padx=9,
            pady=5,
            cursor="hand2",
        )

        ok = _modeks_place_button_in_parent(target_parent, btn)
        if not ok:
            try:
                btn.destroy()
            except Exception:
                pass
            if attempt < 8:
                root.after(800, lambda a=attempt + 1: _modeks_force_install_voice_button(app, a))
            return

        try:
            if getattr(app, "lbl_status_bottom", None) is not None:
                app.lbl_status_bottom.config(text="Ses Seç butonu eklendi.")
        except Exception:
            pass

    except Exception:
        try:
            logger.debug("Ses Seç butonu eklenemedi", exc_info=True)
        except Exception:
            pass


try:
    if not getattr(MDSCRMApp, "_modeks_force_voice_button_patch", False):
        _modeks_old_mdscrmapp_init = MDSCRMApp.__init__

        def _modeks_new_mdscrmapp_init(self, *args, **kwargs):
            _modeks_old_mdscrmapp_init(self, *args, **kwargs)
            try:
                self.root.after(500, lambda: _modeks_force_install_voice_button(self, 0))
                self.root.after(1800, lambda: _modeks_force_install_voice_button(self, 0))
                self.root.after(4000, lambda: _modeks_force_install_voice_button(self, 0))
            except Exception:
                pass

        MDSCRMApp.__init__ = _modeks_new_mdscrmapp_init
        MDSCRMApp._modeks_force_voice_button_patch = True
except Exception:
    pass

# ============================================================
# /MODEKS FORCE SES SEC BUTTON PATCH
# ============================================================

# ============================================================
# MODEKS_COKLU_ODUL_MUZIGI_RUNTIME_PATCH_V4
# Eski tek dosyalı Ödül Müziği panelini runtime'da çoklu seçimli playlist paneliyle değiştirir.
# ============================================================

try:
    import os as _modeks_os
    import json as _modeks_json
    import subprocess as _modeks_subprocess
except Exception:
    pass

_MODEKS_PLAYLIST_PREFIX_V4 = "MODEKS_PLAYLIST_JSON:"


def _modeks_music_is_playlist_v4(value):
    try:
        return str(value or "").strip().startswith(_MODEKS_PLAYLIST_PREFIX_V4)
    except Exception:
        return False


def _modeks_music_folder_v4():
    try:
        return _mds_music_folder()
    except Exception:
        try:
            return _modeks_os.path.join(_mds_project_root(), "assets", "music")
        except Exception:
            return _modeks_os.path.join(_modeks_os.getcwd(), "assets", "music")


def _modeks_music_relative_v4(path):
    raw = str(path or "").strip().strip('"')
    if not raw:
        return ""
    try:
        folder = _modeks_os.path.abspath(_modeks_music_folder_v4())
        abs_path = _modeks_os.path.abspath(raw)
        if abs_path.lower().startswith(folder.lower()):
            return _modeks_os.path.relpath(abs_path, folder)
    except Exception:
        pass
    try:
        if _modeks_os.path.isabs(raw):
            return _modeks_os.path.basename(raw)
    except Exception:
        pass
    return raw


def _modeks_music_resolve_v4(path):
    raw = str(path or "").strip().strip('"')
    if not raw:
        return ""
    try:
        if _modeks_os.path.exists(raw):
            return _modeks_os.path.abspath(raw)
    except Exception:
        pass
    try:
        p2 = _modeks_os.path.join(_modeks_music_folder_v4(), raw)
        if _modeks_os.path.exists(p2):
            return _modeks_os.path.abspath(p2)
    except Exception:
        pass
    try:
        p3 = _modeks_os.path.join(_modeks_music_folder_v4(), _modeks_os.path.basename(raw))
        if _modeks_os.path.exists(p3):
            return _modeks_os.path.abspath(p3)
    except Exception:
        pass
    return raw


def _modeks_music_files_v4():
    try:
        folder = _modeks_music_folder_v4()
        _modeks_os.makedirs(folder, exist_ok=True)
        exts = {".mp3", ".wav", ".m4a", ".wma", ".aac", ".flac", ".ogg"}
        out = []
        for name in sorted(_modeks_os.listdir(folder), key=lambda x: x.lower()):
            p = _modeks_os.path.join(folder, name)
            if _modeks_os.path.isfile(p) and _modeks_os.path.splitext(name)[1].lower() in exts:
                out.append(_modeks_os.path.abspath(p))
        return out
    except Exception:
        return []


def _modeks_playlist_encode_v4(files, mode="sequence"):
    clean = []
    for item in files or []:
        rel = _modeks_music_relative_v4(item)
        if rel and rel not in clean:
            clean.append(rel)

    data = {
        "mode": "random" if str(mode or "").lower() == "random" else "sequence",
        "files": clean,
    }
    try:
        return _MODEKS_PLAYLIST_PREFIX_V4 + _modeks_json.dumps(data, ensure_ascii=False)
    except Exception:
        return ""


def _modeks_playlist_decode_v4(payload):
    raw = str(payload or "").strip()
    if not _modeks_music_is_playlist_v4(raw):
        return {"mode": "sequence", "files": [raw] if raw else []}
    try:
        data = _modeks_json.loads(raw[len(_MODEKS_PLAYLIST_PREFIX_V4):])
        mode = "random" if str(data.get("mode") or "").lower() == "random" else "sequence"
        files = [str(x or "").strip() for x in (data.get("files") or []) if str(x or "").strip()]
        return {"mode": mode, "files": files}
    except Exception:
        return {"mode": "sequence", "files": []}


try:
    if not callable(globals().get("_modeks_orig_start_music_local_v4", None)):
        _modeks_orig_start_music_local_v4 = _mds_start_music_local
except Exception:
    _modeks_orig_start_music_local_v4 = None


def _modeks_playlist_start_local_v4(payload, seconds=600, volume=70):
    try:
        info = _modeks_playlist_decode_v4(payload)
        mode = info.get("mode", "sequence")
        files = []

        for item in info.get("files", []):
            resolved = _modeks_music_resolve_v4(item)
            if resolved and _modeks_os.path.exists(resolved):
                files.append(_modeks_os.path.abspath(resolved))

        if not files:
            try:
                logger.warning("Playlist boş veya dosyalar yok: %s", payload)
            except Exception:
                pass
            return False

        try:
            seconds = max(5, min(int(seconds or 600), 10800))
        except Exception:
            seconds = 600

        try:
            volume = max(0, min(int(volume or 70), 100))
        except Exception:
            volume = 70

        try:
            _mds_stop_music_local()
        except Exception:
            pass

        ps_files = ", ".join("'" + f.replace("'", "''") + "'" for f in files)
        ps_random = "$true" if mode == "random" else "$false"

        ps = f"""
$ErrorActionPreference = 'SilentlyContinue'
$files = @({ps_files})
$duration = {seconds}
$volume = {volume}
$randomMode = {ps_random}
$end = (Get-Date).AddSeconds($duration)
$idx = 0
$player = New-Object -ComObject WMPlayer.OCX
$player.settings.volume = $volume

while ((Get-Date) -lt $end) {{
    if ($files.Count -le 0) {{ break }}

    if ($randomMode) {{
        $path = Get-Random -InputObject $files
    }} else {{
        $path = $files[$idx % $files.Count]
        $idx = $idx + 1
    }}

    if (-not (Test-Path $path)) {{
        Start-Sleep -Milliseconds 250
        continue
    }}

    $player.URL = $path
    $player.controls.play()
    Start-Sleep -Milliseconds 800

    while ((Get-Date) -lt $end) {{
        Start-Sleep -Milliseconds 400
        if ($player.playState -eq 1 -or $player.playState -eq 8 -or $player.playState -eq 10) {{
            break
        }}
    }}

    try {{ $player.controls.stop() }} catch {{}}
}}
try {{ $player.controls.stop() }} catch {{}}
"""
        flags = 0
        try:
            flags = _modeks_subprocess.CREATE_NO_WINDOW
        except Exception:
            flags = 0

        global _MDS_MUSIC_PROCESS

        try:
            with _MDS_MUSIC_LOCK:
                _MDS_MUSIC_PROCESS = _modeks_subprocess.Popen(
                    ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
                    stdout=_modeks_subprocess.DEVNULL,
                    stderr=_modeks_subprocess.DEVNULL,
                    creationflags=flags,
                )
        except Exception:
            _modeks_subprocess.Popen(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
                stdout=_modeks_subprocess.DEVNULL,
                stderr=_modeks_subprocess.DEVNULL,
                creationflags=flags,
            )

        return True

    except Exception:
        try:
            logger.exception("Çoklu ödül müziği başlatılamadı")
        except Exception:
            pass
        return False


def _modeks_start_music_local_v4(file_path, seconds=600, volume=70):
    if _modeks_music_is_playlist_v4(file_path):
        return _modeks_playlist_start_local_v4(file_path, seconds=seconds, volume=volume)
    if callable(_modeks_orig_start_music_local_v4):
        return _modeks_orig_start_music_local_v4(file_path, seconds=seconds, volume=volume)
    return False


def _modeks_multi_music_dialog_v4(self):
    try:
        if str(getattr(self, "rol", "")).lower() != "admin":
            messagebox.showwarning("Yetki", "Müzik yayını sadece admin yetkisindedir.", parent=self.root)
            return

        from tkinter import filedialog

        playlist = []

        win = tk.Toplevel(self.root)
        win.title("🎵 Ödül Müziği Yayını")
        win.configure(bg="#111827")
        win.geometry("800x610")
        win.resizable(False, False)

        try:
            win.transient(self.root)
            win.grab_set()
            win.lift()
            win.focus_force()
        except Exception:
            pass

        tk.Label(
            win,
            text="🎵 Ödül Müziği Yayını",
            font=("Segoe UI", 17, "bold"),
            fg="#ffffff",
            bg="#111827",
            anchor="w",
        ).pack(fill="x", padx=18, pady=(16, 6))

        tk.Label(
            win,
            text="Not: Operatör PC'lerinde de aynı dosyalar proje klasöründeki assets/music içinde bulunmalı.",
            font=("Segoe UI", 9, "bold"),
            fg="#fbbf24",
            bg="#111827",
            wraplength=740,
            justify="left",
            anchor="w",
        ).pack(fill="x", padx=18, pady=(0, 12))

        target_items = _mds_admin_warning_targets()
        label_to_key = {label: key for key, label in target_items}
        target_var = tk.StringVar(value="Tüm Birimler")

        row_target = tk.Frame(win, bg="#111827")
        row_target.pack(fill="x", padx=18, pady=(0, 10))

        tk.Label(row_target, text="Hedef:", font=("Segoe UI", 10, "bold"),
                 fg="#cbd5e1", bg="#111827", width=12, anchor="w").pack(side="left")

        ttk.Combobox(
            row_target,
            textvariable=target_var,
            values=[label for _key, label in target_items],
            state="readonly",
            font=("Segoe UI", 11),
            width=52,
        ).pack(side="left", fill="x", expand=True)

        list_wrap = tk.Frame(win, bg="#111827")
        list_wrap.pack(fill="both", expand=True, padx=18, pady=(0, 8))

        tk.Label(list_wrap, text="Müzikler:", font=("Segoe UI", 10, "bold"),
                 fg="#cbd5e1", bg="#111827", anchor="w").pack(fill="x", pady=(0, 4))

        list_host = tk.Frame(list_wrap, bg="#111827")
        list_host.pack(fill="both", expand=True)

        listbox = tk.Listbox(
            list_host,
            height=11,
            bg="#1f2937",
            fg="#e5e7eb",
            selectbackground="#2563eb",
            selectforeground="#ffffff",
            font=("Segoe UI", 10),
            activestyle="none",
            relief="flat",
            selectmode=tk.EXTENDED,
        )
        listbox.pack(side="left", fill="both", expand=True)

        sb = tk.Scrollbar(list_host, command=listbox.yview)
        sb.pack(side="right", fill="y")
        listbox.config(yscrollcommand=sb.set)

        status_var = tk.StringVar(value="Liste boş. Dosya Ekle veya Klasörden Al kullan.")

        def _refresh():
            listbox.delete(0, tk.END)
            for i, f in enumerate(playlist, start=1):
                listbox.insert(tk.END, f"{i}. {_modeks_music_relative_v4(f)}")
            status_var.set(f"{len(playlist)} müzik listede.")

        def _add_files(files):
            added = 0
            for f in files or []:
                raw = str(f or "").strip()
                if raw and raw not in playlist:
                    playlist.append(raw)
                    added += 1
            _refresh()
            if added:
                status_var.set(f"{added} müzik eklendi. Toplam: {len(playlist)}")
            elif files:
                status_var.set("Seçilen dosyalar zaten listede.")

        def _choose_files():
            files = filedialog.askopenfilenames(
                parent=win,
                title="Bir veya daha fazla ödül müziği seç",
                initialdir=_modeks_music_folder_v4(),
                filetypes=[
                    ("Müzik Dosyaları", "*.mp3 *.wav *.m4a *.wma *.aac *.flac *.ogg"),
                    ("MP3", "*.mp3"),
                    ("WAV", "*.wav"),
                    ("Tüm Dosyalar", "*.*"),
                ],
            )
            _add_files(files)

        def _scan_folder():
            files = _modeks_music_files_v4()
            if not files:
                messagebox.showinfo("Müzik", "assets/music klasöründe müzik dosyası bulunamadı.", parent=win)
                return
            _add_files(files)

        def _remove_selected():
            sel = list(listbox.curselection())
            if not sel:
                return
            for idx in reversed(sel):
                try:
                    playlist.pop(idx)
                except Exception:
                    pass
            _refresh()

        def _clear():
            playlist.clear()
            _refresh()

        def _move(delta):
            sel = list(listbox.curselection())
            if len(sel) != 1:
                status_var.set("Sıralama için tek müzik seç.")
                return
            i = sel[0]
            j = i + delta
            if j < 0 or j >= len(playlist):
                return
            playlist[i], playlist[j] = playlist[j], playlist[i]
            _refresh()
            listbox.selection_set(j)
            listbox.see(j)

        tool = tk.Frame(win, bg="#111827")
        tool.pack(fill="x", padx=18, pady=(0, 10))

        tk.Button(tool, text="➕ Dosya Ekle", command=_choose_files, font=("Segoe UI", 9, "bold"),
                  bg="#2563eb", fg="white", relief="flat", padx=10, pady=6, cursor="hand2").pack(side="left", padx=(0, 6))
        tk.Button(tool, text="📁 Klasörden Al", command=_scan_folder, font=("Segoe UI", 9, "bold"),
                  bg="#0f766e", fg="white", relief="flat", padx=10, pady=6, cursor="hand2").pack(side="left", padx=(0, 6))
        tk.Button(tool, text="↑", command=lambda: _move(-1), font=("Segoe UI", 9, "bold"),
                  bg="#374151", fg="white", relief="flat", padx=10, pady=6, cursor="hand2").pack(side="left", padx=(0, 4))
        tk.Button(tool, text="↓", command=lambda: _move(1), font=("Segoe UI", 9, "bold"),
                  bg="#374151", fg="white", relief="flat", padx=10, pady=6, cursor="hand2").pack(side="left", padx=(0, 6))
        tk.Button(tool, text="Seçileni Sil", command=_remove_selected, font=("Segoe UI", 9, "bold"),
                  bg="#dc2626", fg="white", relief="flat", padx=10, pady=6, cursor="hand2").pack(side="left", padx=(0, 6))
        tk.Button(tool, text="Temizle", command=_clear, font=("Segoe UI", 9, "bold"),
                  bg="#4b5563", fg="white", relief="flat", padx=10, pady=6, cursor="hand2").pack(side="left")

        opts = tk.Frame(win, bg="#111827")
        opts.pack(fill="x", padx=18, pady=(0, 10))

        duration_map = {
            "10 dk": 10 * 60,
            "30 dk": 30 * 60,
            "60 dk": 60 * 60,
            "180 dk": 180 * 60,
        }

        duration_var = tk.StringVar(value="10 dk")
        mode_var = tk.StringVar(value="Sırayla")

        tk.Label(opts, text="Süre:", font=("Segoe UI", 10, "bold"),
                 fg="#cbd5e1", bg="#111827", width=12, anchor="w").pack(side="left")
        ttk.Combobox(opts, textvariable=duration_var, values=list(duration_map.keys()),
                     state="readonly", font=("Segoe UI", 11), width=14).pack(side="left", padx=(0, 12))

        tk.Label(opts, text="Çalma:", font=("Segoe UI", 10, "bold"),
                 fg="#cbd5e1", bg="#111827", width=10, anchor="w").pack(side="left")
        ttk.Combobox(opts, textvariable=mode_var, values=["Sırayla", "Rastgele"],
                     state="readonly", font=("Segoe UI", 11), width=14).pack(side="left")

        tk.Label(win, textvariable=status_var, font=("Segoe UI", 9, "bold"),
                 fg="#93c5fd", bg="#111827", anchor="w").pack(fill="x", padx=18, pady=(0, 8))

        note = tk.Text(win, height=4, font=("Segoe UI", 10), bg="#0f172a", fg="#cbd5e1",
                       relief="flat", wrap="word", padx=10, pady=8)
        note.pack(fill="x", padx=18, pady=(0, 12))
        note.insert("1.0",
                    "Öneri:\n"
                    "1) assets/music klasörüne birden fazla MP3/WAV koy.\n"
                    "2) Klasörden Al ile hepsini listeye ekle.\n"
                    "3) Sırayla veya Rastgele seç.\n"
                    "4) Playlist Çal ile hedef birime yayınla.")
        note.configure(state="disabled")

        bottom = tk.Frame(win, bg="#111827")
        bottom.pack(fill="x", padx=18, pady=(0, 16))

        def _selected_target():
            return label_to_key.get(target_var.get(), "all")

        def _play():
            if not playlist:
                messagebox.showwarning("Müzik seçilmedi", "Listeye en az bir müzik ekle kral.", parent=win)
                return

            try:
                target = _selected_target()
                seconds = duration_map.get(duration_var.get(), 600)
                mode = "random" if mode_var.get() == "Rastgele" else "sequence"
                payload = _modeks_playlist_encode_v4(playlist, mode=mode)

                sender = self._get_sidebar_user_name() if hasattr(self, "_get_sidebar_user_name") else "Admin"
                try:
                    msg_id = _mds_send_admin_music(self.db_manager, target, "start", payload, seconds, sender=sender)
                    self._last_admin_music_id = msg_id
                except Exception:
                    pass

                if _mds_should_receive_music(getattr(self, "rol", ""), target):
                    _mds_start_music_local(payload, seconds=seconds, volume=70)

                try:
                    if self.lbl_status_bottom is not None:
                        self.lbl_status_bottom.config(
                            text=f"Ödül playlist gönderildi: {_mds_admin_target_label(target)} | {len(playlist)} müzik"
                        )
                except Exception:
                    pass

                status_var.set(f"▶ Çalıyor: {len(playlist)} müzik | {duration_var.get()} | {mode_var.get()}")
            except Exception as _e:
                status_var.set(f"Hata: {str(_e)[:80]}")

        def _stop():
            try:
                target = _selected_target()
                sender = self._get_sidebar_user_name() if hasattr(self, "_get_sidebar_user_name") else "Admin"
                try:
                    msg_id = _mds_send_admin_music(self.db_manager, target, "stop", "", 0, sender=sender)
                    self._last_admin_music_id = msg_id
                except Exception:
                    pass

                if _mds_should_receive_music(getattr(self, "rol", ""), target):
                    _mds_stop_music_local()

                try:
                    if self.lbl_status_bottom is not None:
                        self.lbl_status_bottom.config(text=f"Müzik durdurma gönderildi: {_mds_admin_target_label(target)}")
                except Exception:
                    pass

                status_var.set("⏹ Durduruldu.")
            except Exception as _e:
                status_var.set(f"Hata: {str(_e)[:80]}")

        tk.Button(bottom, text="⏹ Müziği Durdur", command=_stop, font=("Segoe UI", 10, "bold"),
                  bg="#4b5563", fg="#ffffff", activebackground="#374151", activeforeground="#ffffff",
                  relief="flat", padx=16, pady=8, cursor="hand2").pack(side="left")

        tk.Button(bottom, text="🎵 Playlist Çal", command=_play, font=("Segoe UI", 11, "bold"),
                  bg="#0f766e", fg="white", activebackground="#0d9488", activeforeground="white",
                  relief="flat", padx=22, pady=8, cursor="hand2").pack(side="right")

        tk.Button(bottom, text="Vazgeç", command=win.destroy, font=("Segoe UI", 10, "bold"),
                  bg="#374151", fg="#e5e7eb", activebackground="#4b5563", activeforeground="#ffffff",
                  relief="flat", padx=16, pady=8, cursor="hand2").pack(side="right", padx=(0, 8))

        _scan_folder()

    except Exception:
        try:
            logger.exception("Çoklu ödül müziği paneli açılamadı")
        except Exception:
            pass


try:
    _mds_start_music_local = _modeks_start_music_local_v4
    MDSCRMApp._open_admin_music_dialog = _modeks_multi_music_dialog_v4
except Exception:
    pass

# ============================================================
# /MODEKS_COKLU_ODUL_MUZIGI_RUNTIME_PATCH_V4
# ============================================================

# ============================================================
# MODEKS_PLAYLIST_MUSIC_HELPER_INSTALL_V5
# Çoklu Ödül Müziği paneli ve pygame playlist çalma motoru.
# ============================================================
try:
    from ui.modeks_playlist_music import install as _modeks_playlist_music_install
    _modeks_playlist_music_install(globals())
except Exception:
    try:
        logger.exception("MODEKS playlist music helper kurulamadı")
    except Exception:
        pass
# ============================================================
# /MODEKS_PLAYLIST_MUSIC_HELPER_INSTALL_V5
# ============================================================


# ─────────────────────────────────────────────────────────────
# MODEKS FINAL TTS OKUMA DÜZELTME + KULLANICI SÖZLÜĞÜ
# Seslendirme yapılmadan hemen önce MDS_TTS_ABBREVIATIONS.json kurallarını uygular.
# ─────────────────────────────────────────────────────────────

def _modeks_final_tts_text_fix(_message):
    original = str(_message or "")
    try:
        # Kullanıcının formdan düzenlediği sözlük önce uygulanır.
        try:
            from ui.tts_abbreviation_form import apply_rules_to_text
            fixed = apply_rules_to_text(original)
        except Exception:
            fixed = original

        # Gömülü son garanti: dosya bozulsa bile en kritik olanlar okunsun.
        try:
            import re as _re
            txt = str(fixed or original)
            txt = txt.replace("–", "-").replace("—", "-").replace("→", " ")
            txt = txt.replace("㎡", " m2 ").replace("㎥", " m3 ")

            txt = _re.sub(
                r"(?i)(^|[^A-ZÇĞİÖŞÜ0-9])C\s*[\.\-_/ ]?\s*N\s*[\.\-_/ ]?\s*C(?=$|[^A-ZÇĞİÖŞÜ0-9])",
                r"\1si en si",
                txt,
            )
            txt = _re.sub(r"(?i)(\d+(?:[.,]\d+)?)\s*m\s*[²2]\s*/\s*saat", r"\1 metre kare saat", txt)
            txt = _re.sub(r"(?i)(\d+(?:[.,]\d+)?)\s*m\s*[²2]\s*/\s*sa", r"\1 metre kare saat", txt)
            txt = _re.sub(r"(?i)(\d+(?:[.,]\d+)?)\s*m\s*[²2]", r"\1 metre kare", txt)
            txt = _re.sub(r"(?i)\bm\s*[²2]\s*/\s*saat\b", "metre kare saat", txt)
            txt = _re.sub(r"(?i)\bm\s*[²2]\s*/\s*sa\b", "metre kare saat", txt)
            txt = _re.sub(r"(?i)\bm\s*[²2]\b", "metre kare", txt)

            pairs = [
                (r"(?i)\bSQL\s*SERVER\b", "es kü el server"),
                (r"(?i)\bSQL\b", "es kü el"),
                (r"(?i)\bODBC\b", "o di bi si"),
                (r"(?i)\bPDF\b", "pi di ef"),
                (r"(?i)\bQR\b", "kü ar"),
                (r"(?i)\bAPI\b", "ey pi ay"),
                (r"(?i)\bTTS\b", "ti ti es"),
                (r"(?i)\bSTT\b", "es ti ti"),
                (r"(?i)\bRDP\b", "ar di pi"),
                (r"(?i)\bEXE\b", "egze"),
                (r"(?i)\bCSV\b", "si es vi"),
                (r"(?i)\bDB\b", "veri tabanı"),
                (r"(?i)\bFB\b", "Firebird"),
                (r"(?i)\bPC\b", "pi si"),
                (r"(?i)\bUSB\b", "yu es bi"),
                (r"(?i)\bMDS\b", "em de es"),
                (r"(?i)\bCRM\b", "si ar em"),
            ]
            for pat, repl in pairs:
                txt = _re.sub(pat, repl, txt)
            return _re.sub(r"\s+", " ", txt).strip() or original
        except Exception:
            return fixed or original
    except Exception:
        return original


try:
    _MODEKS_ORIGINAL_TTS_SPEAK = _mds_speak_text_turkish

    def _mds_speak_text_turkish(message: str, beep: bool = True, stop_music: bool = False, blocking: bool = False):
        fixed_message = _modeks_final_tts_text_fix(message)
        return _MODEKS_ORIGINAL_TTS_SPEAK(
            fixed_message,
            beep=beep,
            stop_music=stop_music,
            blocking=blocking,
        )
except Exception:
    pass

# /MODEKS FINAL TTS OKUMA DÜZELTME + KULLANICI SÖZLÜĞÜ


# ============================================================
# MODEKS FORCE SES SOZLUGU BUTTON PATCH
# "🎙 Ses Seç" butonu görünüyorsa aynı satıra "📖 Ses Sözlüğü" butonunu kesin ekler.
# F9 kısa yolu da formu açar.
# ============================================================

def _modeks_force_install_tts_dictionary_button(app, attempt=0):
    try:
        root = getattr(app, "root", None)
        if root is None:
            return

        try:
            if not root.winfo_exists():
                return
        except Exception:
            return

        # Zaten varsa tekrar ekleme.
        try:
            for w in _modeks_walk_widgets(root):
                if "ses sözlüğü" in _modeks_widget_text(w).lower() or "ses sozlugu" in _modeks_widget_text(w).lower():
                    return
        except Exception:
            pass

        target_parent = None

        # En garanti yer: mevcut "Ses Seç" butonunun bulunduğu parent.
        priority_words = ["Ses Seç", "Ses Testi", "Ses Açık", "Ses Kapalı", "Asistan", "Uyarı Gönder", "Ödül Müziği", "Darboğaz"]

        for word in priority_words:
            try:
                widgets = _modeks_walk_widgets(root)
            except Exception:
                widgets = []
            for w in widgets:
                try:
                    if word.lower() in _modeks_widget_text(w).lower():
                        target_parent = w.master
                        break
                except Exception:
                    pass
            if target_parent is not None:
                break

        if target_parent is None:
            if attempt < 12:
                root.after(700, lambda a=attempt + 1: _modeks_force_install_tts_dictionary_button(app, a))
            return

        try:
            if _modeks_parent_has_button(target_parent, "Ses Sözlüğü"):
                return
        except Exception:
            pass

        btn = tk.Button(
            target_parent,
            text="📖 Ses Sözlüğü",
            command=lambda a=app: a._open_tts_abbreviation_form(),
            font=("Segoe UI", 9, "bold"),
            bg="#7c3aed",
            fg="white",
            activebackground="#6d28d9",
            activeforeground="white",
            relief="flat",
            padx=9,
            pady=5,
            cursor="hand2",
        )

        try:
            ok = _modeks_place_button_in_parent(target_parent, btn)
        except Exception:
            ok = False

        if not ok:
            try:
                btn.pack(side="left", padx=4, pady=4)
                ok = True
            except Exception:
                ok = False

        if not ok:
            try:
                btn.destroy()
            except Exception:
                pass
            if attempt < 12:
                root.after(700, lambda a=attempt + 1: _modeks_force_install_tts_dictionary_button(app, a))
            return

        try:
            if getattr(app, "lbl_status_bottom", None) is not None:
                app.lbl_status_bottom.config(text="Ses Sözlüğü butonu eklendi.")
        except Exception:
            pass

    except Exception:
        try:
            logger.debug("Ses Sözlüğü butonu eklenemedi", exc_info=True)
        except Exception:
            pass


try:
    if not getattr(MDSCRMApp, "_modeks_force_tts_dictionary_button_patch", False):
        _modeks_old_mdscrmapp_init_tts_dict = MDSCRMApp.__init__

        def _modeks_new_mdscrmapp_init_tts_dict(self, *args, **kwargs):
            _modeks_old_mdscrmapp_init_tts_dict(self, *args, **kwargs)
            try:
                self.root.bind("<F9>", lambda _e: self._open_tts_abbreviation_form(), add="+")
            except Exception:
                pass
            try:
                self.root.after(700, lambda: _modeks_force_install_tts_dictionary_button(self, 0))
                self.root.after(1800, lambda: _modeks_force_install_tts_dictionary_button(self, 0))
                self.root.after(4000, lambda: _modeks_force_install_tts_dictionary_button(self, 0))
                self.root.after(7000, lambda: _modeks_force_install_tts_dictionary_button(self, 0))
            except Exception:
                pass

        MDSCRMApp.__init__ = _modeks_new_mdscrmapp_init_tts_dict
        MDSCRMApp._modeks_force_tts_dictionary_button_patch = True
except Exception:
    pass

# ============================================================
# /MODEKS FORCE SES SOZLUGU BUTTON PATCH
# ============================================================

