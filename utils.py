"""Genel yardımcı fonksiyonlar ve ortak sabitler."""

from datetime import datetime
from typing import Optional, Any


def to_float_local(val: Any, default: float = 0.0) -> float:
    """Türkçe veya standart sayı formatını güvenli float'a çevirir.
    '1.234,56' -> 1234.56  |  '123,45' -> 123.45
    """
    if val is None:
        return default
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip()
    if not s:
        return default
    if "." in s and "," in s:
        s = s.replace(".", "").replace(",", ".")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return float(s)
    except Exception:
        return default


def parse_tr_number(s: Any, default: float = 0.0) -> float:
    """Türkçe sayı formatını float'a çevirir."""
    if s is None:
        return default
    try:
        text = str(s).strip()
        if not text:
            return default
        text = text.replace(".", "").replace(",", ".")
        return float(text)
    except Exception:
        return default


def safe_float(value: Any, default: float = 0.0) -> float:
    """Güvenli float dönüşümü."""
    return to_float_local(value, default)


def safe_int(value: Any, default: int = 0) -> int:
    """Güvenli int dönüşümü."""
    try:
        num = to_float_local(value, float(default))
        return int(round(num))
    except Exception:
        return default


def format_currency(value: Any, no_symbol: bool = False) -> str:
    if value is None:
        value = 0
    try:
        val = float(value)
    except Exception:
        val = 0.0
    s = f"{val:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return s


def format_date(dt: Optional[datetime]) -> str:
    """Tarih formatla."""
    if dt is None:
        return ""
    try:
        if isinstance(dt, datetime):
            return dt.strftime("%d.%m.%Y %H:%M")
        return str(dt)
    except Exception:
        return ""


def format_number(value: Any, decimals: int = 2) -> str:
    """Türkçe sayı formatı: 1.234,56"""
    try:
        val = float(value)
    except Exception:
        val = 0.0
    return f"{val:,.{decimals}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def format_m2(value: Any) -> str:
    """Türkçe m² formatı: 1.234,56 m²"""
    return f"{format_number(value)} m²"


def format_adet(value: Any) -> str:
    """Türkçe adet formatı: 1.234"""
    try:
        val = int(round(float(value)))
    except Exception:
        val = 0
    return f"{val:,}".replace(",", ".")


def fmt_qty(val: Any) -> str:
    """Türkçe miktar formatı: 1.234,56"""
    return format_number(to_float_local(val, 0.0))
