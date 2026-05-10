"""
ui/theme.py
MODEKS Tema Yönetimi — Dark / Light / System
"""

import json
import logging
import threading
from pathlib import Path

logger = logging.getLogger("mds_theme")

_THEME_FILE = Path(__file__).parent.parent / "theme_settings.json"

_cached_theme = None
_cached_colors = None
_theme_lock = threading.Lock()

_theme_change_listeners = []
_listeners_lock = threading.Lock()


def add_theme_change_listener(callback):
    with _listeners_lock:
        _theme_change_listeners.append(callback)


def remove_theme_change_listener(callback):
    with _listeners_lock:
        if callback in _theme_change_listeners:
            _theme_change_listeners.remove(callback)


def notify_theme_change(theme_key, colors):
    with _listeners_lock:
        listeners = list(_theme_change_listeners)
    for cb in listeners:
        try:
            cb(theme_key, colors)
        except Exception as e:
            logger.warning("Theme listener error: %s", e)


# ── Tema paletleri ─────────────────────────────────────────────────────────

THEMES = {
    "dark": {
        "name": "Karanlık",
        "colors": {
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
        },
    },
    "light": {
        "name": "Beyaz",
        "colors": {
            'dark_bg': '#f5f5f5',
            'card_bg': '#ffffff',
            'sidebar_bg': '#e8e8e8',
            'input_bg': '#ffffff',
            'border': '#d0d0d0',
            'accent': '#1976d2',
            'accent_hover': '#1565c0',
            'accent_dim': '#90caf9',
            'success': '#2e7d32',
            'error': '#d32f2f',
            'warning': '#f9a825',
            'text_primary': '#212121',
            'text_secondary': '#616161',
            'text_muted': '#9e9e9e',
            'hover_bg': '#eeeeee',
            'active_bg': '#e0e0e0',
        },
    },
    "system": {
        "name": "Sistem",
        # Renkler çalışma zamanında _resolve_system_theme() ile belirlenir.
        "colors": {},
    },
}


# ── Sistem teması algılama ─────────────────────────────────────────────────

def _os_prefers_dark() -> bool:
    """
    Windows kayıt defterinden sistem temasını okur.
    AppsUseLightTheme = 0  →  karanlık mod
    AppsUseLightTheme = 1  →  açık mod
    Kayıt defterine erişilemezse karanlık mod döner.
    """
    try:
        import winreg
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        )
        value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
        winreg.CloseKey(key)
        return value == 0  # 0 → dark
    except Exception:
        pass

    # darkdetect varsa (pip install darkdetect) onu kullan
    try:
        import darkdetect
        return darkdetect.isDark()
    except Exception:
        pass

    return True  # varsayılan: karanlık


def _resolve_system_theme() -> str:
    """Sistem tercihine göre 'dark' veya 'light' döner."""
    return "dark" if _os_prefers_dark() else "light"


# ── Tema yükleme / kaydetme ────────────────────────────────────────────────

def load_theme() -> str:
    """Kaydedilmiş temayı yükle."""
    global _cached_theme
    with _theme_lock:
        if _cached_theme:
            return _cached_theme
        try:
            if _THEME_FILE.exists():
                data = json.loads(_THEME_FILE.read_text(encoding="utf-8"))
                theme = data.get("theme", "dark")
                if theme in THEMES:
                    _cached_theme = theme
                    return theme
        except Exception as e:
            logger.warning("Tema yüklenemedi: %s", e)
        _cached_theme = "dark"
        return "dark"


def save_theme(theme: str):
    """Temayı kaydet ve listener'lara bildir."""
    global _cached_theme, _cached_colors
    if theme not in THEMES:
        logger.warning("Bilinmeyen tema: %s", theme)
        return
    try:
        _THEME_FILE.parent.mkdir(parents=True, exist_ok=True)
        _THEME_FILE.write_text(
            json.dumps({"theme": theme}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        with _theme_lock:
            _cached_theme = theme
            _cached_colors = None
        notify_theme_change(theme, get_colors(theme))
    except Exception as e:
        logger.error("Tema kaydedilemedi: %s", e)


# ── Renk erişimi ───────────────────────────────────────────────────────────

def get_colors(theme: str = None) -> dict:
    """
    Tema renklerini döner.
    'system' geçilirse OS tercihine göre 'dark' veya 'light' renkleri döner.
    """
    if theme is None:
        theme = load_theme()

    if theme == "system":
        theme = _resolve_system_theme()

    entry = THEMES.get(theme)
    if entry is None or not entry.get("colors"):
        entry = THEMES["dark"]
    return entry["colors"]


def get_theme_name(theme: str = None) -> str:
    """Tema görünen adını döner."""
    if theme is None:
        theme = load_theme()
    entry = THEMES.get(theme)
    if entry:
        return entry["name"]
    return "Karanlık"


# ── Widget'a tema uygula ──────────────────────────────────────────────────

def apply_theme(widget, theme: str = None):
    """Bir widget ve tüm alt elemanlarına temayı uygula."""
    colors = get_colors(theme)
    try:
        widget.configure(bg=colors.get('dark_bg', '#0d1117'))
    except Exception:
        pass
    for child in widget.winfo_children():
        try:
            _apply_color_to_widget(child, colors)
        except Exception:
            pass


def _apply_color_to_widget(widget, colors: dict):
    try:
        cfg = widget.configure()
    except Exception:
        return

    widget_type = widget.winfo_class()

    if widget_type in ('TFrame', 'Frame'):
        if 'bg' in cfg:
            widget.configure(bg=colors.get('card_bg', '#161b22'))
    elif widget_type in ('TLabel', 'Label', 'TButton', 'Button'):
        if 'bg' in cfg:
            bg = widget.cget('bg')
            if bg.lower() not in ('systembuttonface', 'systemwindow', 'systemscrollbar'):
                try:
                    widget.configure(bg=colors.get('card_bg', '#161b22'))
                except Exception:
                    pass
        if 'fg' in cfg:
            try:
                widget.configure(fg=colors.get('text_primary', '#f0f6fc'))
            except Exception:
                pass


# ── Listeleme ──────────────────────────────────────────────────────────────

def list_themes() -> list:
    """Mevcut temaları listele."""
    return [
        {"key": key, "name": data["name"]}
        for key, data in THEMES.items()
    ]


def get_theme_list() -> list:
    """Tema görünen adları listesi."""
    return [data["name"] for data in THEMES.values()]
