from __future__ import annotations

AVATAR_SIZE = 140
CLOCK_SIZE = 140
LOGIN_TOP_BAR_HEIGHT = 180

COLORS = {
    'dark_bg': '#0d1117',
    'card_bg': '#161b22',
    'input_bg': '#21262d',
    'border': '#30363d',
    'accent': '#58a6ff',
    'accent_hover': '#79c0ff',
    'success': '#3fb950',
    'error': '#f85149',
    'warning': '#d29922',
    'text_primary': '#f0f6fc',
    'text_secondary': '#8b949e',
    'text_muted': '#6e7681',
}

ROLE_COLORS = {
    "admin": "#f85149",
    "ofis": "#58a6ff",
    "cnc": "#3fb950",
    "etiket": "#a371f7",
    "membran": "#f0883e",
    "paketleme": "#56d4dd",
}

ROLE_CARDS = [
    {"key": "admin", "bg": "#b62324", "hover": "#8b1a1b", "icon": "⚙"},
    {"key": "ofis", "bg": "#1f6feb", "hover": "#1558b5", "icon": "🖥"},
    {"key": "cnc", "bg": "#238636", "hover": "#196c2e", "icon": "⚙"},
    {"key": "etiket", "bg": "#8957e5", "hover": "#6e40c9", "icon": "🏷"},
    {"key": "membran", "bg": "#bd561d", "hover": "#9a4516", "icon": "🔧"},
    {"key": "paketleme", "bg": "#2ea043", "hover": "#238636", "icon": "📦"},
]

# Geriye donuk uyumluluk: login_form icindeki eski isimler.
_AV_SIZE = AVATAR_SIZE
_CLK_SIZE = CLOCK_SIZE
_LOGIN_TOP_BAR_HEIGHT = LOGIN_TOP_BAR_HEIGHT
ROL_RENK = ROLE_COLORS
ROL_BILGI = ROLE_CARDS
