import re
import unicodedata
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Iterable, Mapping


def _normalize_text(value: Any) -> str:
    if value is None:
        return ""

    text = str(value).strip()
    if not text or text == "-":
        return ""

    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.upper().replace("-", " ")
    text = text.replace("_", " ").replace(",", " ")
    return re.sub(r"\s+", " ", text).strip()


def _to_cnc_measure(value: Any) -> int:
    if value in (None, ""):
        return 0

    try:
        dec = Decimal(str(value).strip().replace(",", "."))
    except (InvalidOperation, ValueError):
        return 0

    return int((dec * Decimal("10")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _build_label(model: Any, ozellik: Any = None) -> str:
    model_text = _normalize_text(model)
    ozellik_text = _normalize_text(ozellik)

    base = model_text
    if not base:
        return ""
    if ozellik_text:
        return f"{base} {ozellik_text}"
    return f"{base} KAPAK"


def build_cnc_csv_lines(siparis_no: Any, rows: Iterable[Mapping[str, Any]]) -> list[str]:
    siparis_no_text = str(siparis_no or "").strip()
    satirlar: list[str] = []

    for i, row in enumerate(rows, start=1):
        etiket = _build_label(
            row.get("model", ""),
            row.get("ozellik", ""),
        )
        boy = _to_cnc_measure(row.get("boy", 0))
        en = _to_cnc_measure(row.get("en", 0))
        adet = int(float(row.get("adet", 0) or 0))
        sira = str(i).zfill(2)
        satirlar.append(f"{etiket},{boy},{en},{adet},{siparis_no_text}{sira}")

    return satirlar
