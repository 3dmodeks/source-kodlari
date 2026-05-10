"""Paylaşılan yardımcı fonksiyonlar — cnc_form, membran_form, paketleme_form tarafından kullanılır."""

from datetime import date, datetime
from typing import Any, List, Dict, Callable, Optional, Tuple

# ── ACİL kontrol sabitleri ───────────────────────────────────
import unicodedata

_ACIL_KEYS = ("acil", "speshno", "spesno", "spešno", "спеш", "urgent", "express")

def _normalize_text(s: Any) -> str:
    if s is None:
        return ""
    s = str(s)
    s = (
        s.replace("ı", "i").replace("İ", "i")
         .replace("ş", "s").replace("Ş", "s")
         .replace("š", "s").replace("Š", "s")
    )
    s = unicodedata.normalize("NFKD", s.casefold())
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return " ".join(s.split())

def is_acil_text(*parts: Any) -> bool:
    haystack = " ".join(_normalize_text(p) for p in parts if p not in (None, ""))
    return any(k in haystack for k in _ACIL_KEYS)

def is_acil(row: Any) -> bool:
    """Bir satır sözlüğünden veya düz metinden ACİL kontrolü yapar."""
    if isinstance(row, dict):
        return is_acil_text(
            row.get("renk2", ""),
            row.get("siparisturu", ""),
            row.get("siparis_turu", ""),
            row.get("turu", ""),
        )
    return is_acil_text(row)


def acil_sort_key(renk2: str, siparisturu: str):
    """Sıralama için acil flag döndürür."""
    flag = is_acil_text(renk2, siparisturu)
    return (0 if flag else 1,)


# ── Teslim tarihi yaklaşan uyarıları ────────────────────────
_YAKLASAN_GUN = 5
_FAR_FUTURE_DATE = date(9999, 12, 31)


def teslim_sort_date(value: Any, fallback: Optional[date] = None) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return fallback or _FAR_FUTURE_DATE


def parse_delivery_date(value: Any) -> Optional[date]:
    if not value:
        return None
    try:
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        text = str(value).strip()
        if not text:
            return None
        samples = [text, text[:19], text[:16], text[:10]]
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


def format_delivery_eta(value: Any, *, today: Optional[date] = None, empty: str = "Teslim tarihi yok") -> str:
    teslim_date = parse_delivery_date(value)
    if not teslim_date:
        return empty

    ref_day = today or date.today()
    kalan = (teslim_date - ref_day).days
    if kalan < 0:
        return f"{abs(kalan)} gün geçti"
    if kalan == 0:
        return "Bugün teslim"
    return f"{kalan} gün kaldı"


def renk_grup_anahtari(*parts: Any, fallback: str = "") -> str:
    for part in parts:
        key = _normalize_text(part).upper()
        if key:
            return key
    return _normalize_text(fallback).upper()


def sort_rows_by_color_delivery_group(
    rows: List[Any],
    *,
    color_key_getter: Callable[[Any], Any],
    delivery_getter: Callable[[Any], Any],
    urgent_getter: Optional[Callable[[Any], bool]] = None,
    row_priority_getter: Optional[Callable[[Any], Any]] = None,
    row_tiebreaker_getter: Optional[Callable[[Any], Any]] = None,
) -> Tuple[List[Any], Dict[str, int]]:
    prepared = []
    group_min_due: Dict[str, date] = {}
    group_has_urgent: Dict[str, bool] = {}
    group_first_index: Dict[str, int] = {}

    for idx, row in enumerate(rows):
        color_key = str(color_key_getter(row) or "").strip() or f"__ROW__{idx}"
        due_date = teslim_sort_date(delivery_getter(row))
        urgent = bool(urgent_getter(row)) if urgent_getter else False

        prepared.append((idx, row, color_key, due_date, urgent))
        group_min_due[color_key] = min(group_min_due.get(color_key, _FAR_FUTURE_DATE), due_date)
        group_has_urgent[color_key] = group_has_urgent.get(color_key, False) or urgent
        group_first_index.setdefault(color_key, idx)

    ordered_group_keys = sorted(
        group_min_due.keys(),
        key=lambda key: (
            group_min_due[key],
            0 if group_has_urgent.get(key) else 1,
            group_first_index.get(key, 0),
            key,
        ),
    )
    group_order = {key: pos for pos, key in enumerate(ordered_group_keys)}

    prepared.sort(
        key=lambda item: (
            group_order.get(item[2], 999999),
            item[3],
            row_priority_getter(item[1]) if row_priority_getter else 0,
            0 if item[4] else 1,
            row_tiebreaker_getter(item[1]) if row_tiebreaker_getter else item[0],
        )
    )
    return [item[1] for item in prepared], group_order


def uyari_metinleri(
    meta_liste: List[Dict[str, Any]],
    yaklasan_gun: int = _YAKLASAN_GUN,
) -> tuple:
    """
    Sipariş meta listesinden ACİL ve yaklaşan teslim uyarıları üretir.

    Parametreler:
        meta_liste: [{"sipno": ..., "musteri": ..., "renk2": ..., "tes_t": ...}, ...]
        yaklasan_gun: kaç gün kala uyarı gösterilsin (varsayılan 5)

    Döndürür:
        (acil_list, yaklasan_list)  — her ikisi de str listesidir
    """
    acil_list = []
    yaklasan_list = []
    bugun = date.today()

    for m in meta_liste:
        sipno   = str(m.get("sipno", "") or "")
        musteri = str(m.get("musteri", "") or "")[:25]
        renk2   = str(m.get("renk2", "") or "")
        turu    = str(m.get("siparisturu", "") or "")
        tes_t   = m.get("tes_t")

        if is_acil({"renk2": renk2, "siparisturu": turu}):
            acil_list.append(f"⚡ ACİL: #{sipno} {musteri}")

        if tes_t:
            try:
                tes_date = tes_t.date() if isinstance(tes_t, datetime) else tes_t
                kalan = (tes_date - bugun).days
                if 0 <= kalan <= yaklasan_gun:
                    yaklasan_list.append(
                        f"⏰ #{sipno} → {kalan} gün kaldı"
                    )
                elif kalan < 0:
                    yaklasan_list.append(
                        f"🔴 #{sipno} → {abs(kalan)} gün GECİKTİ"
                    )
            except Exception:
                pass

    return acil_list, yaklasan_list
