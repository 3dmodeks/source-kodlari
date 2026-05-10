from __future__ import annotations
# ui/paket_rapor_form.py
# MODEKS — Bölüm Aşamaları Raporu  (VBA UserForm5 → Python/Tkinter)
# Veritabanı: SQL Server  (db_manager.get_sql_conn())

import tkinter as tk
from tkinter import ttk, messagebox
from datetime import datetime, timedelta, date
from threading import Thread
import logging
import time
import re

logger = logging.getLogger("paket_rapor_form")

from ui.report_exporter import export_report_excel, export_report_pdf, print_report_pdf, treeview_to_section

try:
    from ui.date_widgets import create_tr_date_widget, get_date_widget_value, set_date_widget_value
    _HAS_DATE_WGT = True
except Exception:
    _HAS_DATE_WGT = False

# ── Ortak SQL ifadeleri (grafik_dashboard.py ile birebir aynı) ────────
TOTAL_M2_EXPR   = "ISNULL(TOPLAMM2, ISNULL(M2, 0))"
TOTAL_ADET_EXPR = "ISNULL(KAPAKADET, ISNULL(ADET, 0))"
NON_CANCELLED   = "(IPTAL IS NULL OR IPTAL = '' OR LTRIM(RTRIM(IPTAL)) = '')"

_SIPARIS_TARIH_EXPR = (
    "COALESCE(SIPARISTARIHI_Tarih, "
    "TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL(SIPARISTARIHI,'') AS NVARCHAR(50)))), ''), 104), "
    "TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL(SIPARISTARIHI,'') AS NVARCHAR(50)))), ''), 120))"
)
_ONAY_DATE_EXPR = (
    "COALESCE("
    "ONAY_DT, "
    "TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL(ONAYTARIHI,'') AS NVARCHAR(50)))), ''), 104), "
    "TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(CAST(ISNULL(ONAYTARIHI,'') AS NVARCHAR(50)))), ''), 120)"
    ")"
)
_ONAY_VAR_EXPR = (
    "(UPPER(LTRIM(RTRIM(CAST(ISNULL(ONAY,'') AS NVARCHAR(50))))) "
    "IN ('ONAYLANDI', 'TAMAM', 'ONAY', '1', 'EVET') "
    f"OR {_ONAY_DATE_EXPR} IS NOT NULL)"
)
_ONAY_EFFECTIVE_DATE_EXPR = (
    "COALESCE("
    f"{_ONAY_DATE_EXPR}, "
    "CASE WHEN UPPER(LTRIM(RTRIM(CAST(ISNULL(ONAY,'') AS NVARCHAR(50))))) "
    "IN ('ONAYLANDI', 'TAMAM', 'ONAY', '1', 'EVET') "
    f"THEN {_SIPARIS_TARIH_EXPR} END)"
)

# Aşama → (tercihli_dt_kolon, _Tarih_kolonu, metin_kolonu) eşlemesi
_STAGE_CANDIDATES = {
    "KESIM":   ("DASH_KESIM_DT",   "KESIM_Tarih",       "KESIM"),
    "ETIKET":  ("DASH_ETIKET_DT",  "ETIKETTARIH_Tarih", "ETIKETTARIH"),
    "MEMBRAN": ("DASH_MEMBRAN_DT", "MEMBRAN_Tarih",     "MEMBRAN"),
    "PAKET":   ("DASH_PAKET_DT",   "PAKETLEME_Tarih",   "PAKETLEME"),
    "SEVK":    ("DASH_SEVK_DT",    "SEVKTARIHI_Tarih",  "SEVKTARIHI"),
}


def _col_to_dt(col: str) -> str:
    """Kolon adını DATETIME SQL ifadesine dönüştür."""
    cu = col.upper()
    if cu.endswith("_DT") or cu.endswith("_TARIH"):
        return col  # zaten DATETIME, direkt kullan
    # Metin kolon — TRY_CAST ile güvenli NVARCHAR dönüşümü (INT kolon olsa bile patlamaz)
    _v = f"ISNULL(TRY_CAST({col} AS NVARCHAR(50)), '')"
    return f"TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM({_v})), ''), 104)"


def _first_existing(cols: set, *names: str) -> str | None:
    """Kolon setinde ilk bulunan kolonu, sorguda kullanılacak isimle döndürür."""
    upper_cols = {str(c).upper() for c in cols}
    for name in names:
        if str(name).upper() in upper_cols:
            return name
    return None


_COL_HAS_DATA_CACHE: dict[str, bool] = {}


def _quote_col(col: str) -> str:
    """Basit SQL Server kolon kaçış yardımcı fonksiyonu."""
    c = str(col or "").strip().replace("]", "]]")
    return f"[{c}]"


def _column_has_real_date_data(cur, col: str) -> bool:
    """
    *_Tarih / *_DT kolonu var ama tamamen boşsa direkt o kolonu seçmek raporu 0 gösterir.
    Bu yüzden direkt indexli kolonu sadece içinde gerçek tarih varsa tercih ediyoruz.
    """
    key = str(col or "").upper()
    if key in _COL_HAS_DATA_CACHE:
        return _COL_HAS_DATA_CACHE[key]
    try:
        qcol = _quote_col(col)
        cur.execute(
            f"SELECT TOP 1 1 FROM SIPARISLER WITH (NOLOCK) "
            f"WHERE {qcol} IS NOT NULL AND TRY_CONVERT(DATE, {qcol}) >= '1900-01-02'"
        )
        ok = cur.fetchone() is not None
    except Exception:
        ok = False
    _COL_HAS_DATA_CACHE[key] = ok
    return ok


def _safe_text_date_expr(col: str) -> str:
    _v = f"ISNULL(TRY_CAST({_quote_col(col)} AS NVARCHAR(50)), '')"
    return (
        "COALESCE("
        f"TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM({_v})), ''), 104), "
        f"TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM({_v})), ''), 120), "
        f"TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM({_v})), ''), 103)"
        ")"
    )


def _best_date_expr(cur, cols: set, direct_candidates: tuple[str, ...], text_candidates: tuple[str, ...]) -> str:
    """
    Hız + doğru sonuç dengesi.

    Önemli: SQL Server bazı kurulumlarda case-sensitive olabilir.
    Bu yüzden INFORMATION_SCHEMAdan gelen gerçek kolon adını koruruz;
    örn. SIPARISTARIHI_Tarih varken SIPARISTARIHI_TARIH yazarsak
    Invalid column name hatası verebilir.
    """
    actual_map = {str(c).upper(): str(c) for c in cols if c}
    existing_direct = [actual_map[c.upper()] for c in direct_candidates if c.upper() in actual_map]
    existing_text = [actual_map[c.upper()] for c in text_candidates if c.upper() in actual_map]

    all_parts: list[str] = []
    for col in existing_direct:
        all_parts.append(_quote_col(col))
    for col in existing_text:
        all_parts.append(_safe_text_date_expr(col))

    if not all_parts:
        return "NULL"
    if len(all_parts) == 1:
        return all_parts[0]
    return "COALESCE(" + ", ".join(all_parts) + ")"


def _siparis_date_expr(cur, cols: set) -> str:
    """Sipariş tarihi için index varsa hızlı, yoksa metin fallbackli güvenli ifade."""
    return _best_date_expr(
        cur,
        cols,
        ("SIPARISTARIHI_Tarih", "SIPARISTARIHI_TARIH", "SIPARIS_Tarih", "SIPARIS_TARIH"),
        ("SIPARISTARIHI", "SIPARIS_TARIHI", "SIPARIS_TARIH"),
    )


def _onay_date_expr_fast(cur, cols: set) -> str:
    """Onay tarihi için mümkünse dolu direkt kolon, değilse metin fallback."""
    return _best_date_expr(
        cur,
        cols,
        ("DASH_ONAY_DT", "ONAY_DT", "ONAYTARIHI_Tarih", "ONAYTARIHI_TARIH", "ONAY_TARIH"),
        ("ONAYTARIHI",),
    )


def _onay_var_expr_fast(cur, cols: set) -> str:
    """Onay var mı kontrolü: ONAY metni + güvenli tarih fallback."""
    onay_date = _onay_date_expr_fast(cur, cols)
    return (
        "(UPPER(LTRIM(RTRIM(CAST(ISNULL(ONAY,'') AS NVARCHAR(50))))) "
        "IN ('ONAYLANDI', 'TAMAM', 'ONAY', '1', 'EVET') "
        f"OR ({onay_date}) IS NOT NULL)"
    )


def _stage_date_expr(cur, cols: set, stage: str) -> str:
    """
    Mevcut kolonlara göre aşama tarih ifadesi üretir.
    Direkt *_Tarih kolonu doluysa indexli hızlı yol, boşsa eski metin kolondan fallback.
    """
    if stage == "ONAY":
        onay_date = _onay_date_expr_fast(cur, cols)
        if onay_date != "NULL":
            return onay_date
        return _ONAY_EFFECTIVE_DATE_EXPR

    # Hesaplanmış DASH_*_DT kolonları persisted + indexli olduğu için aralık
    # sorgularında COALESCE/TRY_CAST fallback yolundan çok daha hızlıdır.
    actual_map = {str(c).upper(): str(c) for c in cols if c}
    dash_col = actual_map.get(f"DASH_{stage}_DT")
    if dash_col:
        return _quote_col(dash_col)

    preferred = {
        "KESIM":   (("DASH_KESIM_DT", "KESIM_Tarih", "KESIM_TARIH"), ("KESIM", "KESIMTARIHI", "KESIM_TARIHI")),
        "ETIKET":  (("DASH_ETIKET_DT", "ETIKETTARIH_Tarih", "ETIKETTARIH_TARIH"), ("ETIKETTARIH", "ETIKET", "ETIKET_TARIHI")),
        "MEMBRAN": (("DASH_MEMBRAN_DT", "MEMBRAN_Tarih", "MEMBRAN_TARIH"), ("MEMBRAN", "MEMBRANTARIHI", "MEMBRAN_TARIHI")),
        "PAKET":   (("DASH_PAKET_DT", "PAKETLEME_Tarih", "PAKETLEME_TARIH"), ("PAKETLEME", "PAKETTARIHI", "PAKET_TARIHI")),
        "SEVK":    (("DASH_SEVK_DT", "SEVKTARIHI_Tarih", "SEVKTARIHI_TARIH"), ("SEVKTARIHI", "SEVK", "SEVK_TARIHI")),
    }.get(stage)

    if not preferred:
        return "NULL"
    direct_candidates, text_candidates = preferred
    return _best_date_expr(cur, cols, direct_candidates, text_candidates)


def _get_columns(cur, table: str) -> set:
    cur.execute(
        "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME = ?",
        (table,),
    )
    # Gerçek kolon adını/case bilgisini koru. Karşılaştırmalar gerektiğinde .upper() ile yapılıyor.
    return {str(r[0]).strip() for r in cur.fetchall() if r and r[0]}


def _qident(name: str) -> str:
    """SQL Server identifier güvenli köşeli parantez."""
    return "[" + str(name).replace("]", "]]" ) + "]"


def _safe_index_name(*parts: str) -> str:
    raw = "_".join(str(p or "") for p in parts)
    raw = re.sub(r"[^0-9A-Za-z_]+", "_", raw).strip("_")
    if not raw.upper().startswith("IX_"):
        raw = "IX_" + raw
    return raw[:120]


def _get_table_schema(cur, table_name: str = "SIPARISLER") -> str:
    try:
        cur.execute(
            """
            SELECT TOP 1 TABLE_SCHEMA
            FROM INFORMATION_SCHEMA.TABLES
            WHERE TABLE_NAME = ?
            ORDER BY CASE WHEN TABLE_SCHEMA = 'dbo' THEN 0 ELSE 1 END, TABLE_SCHEMA
            """,
            (table_name,),
        )
        row = cur.fetchone()
        if row and row[0]:
            return str(row[0])
    except Exception:
        pass
    return "dbo"


def _get_column_map(cur, table: str = "SIPARISLER") -> dict[str, str]:
    cur.execute(
        "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME = ?",
        (table,),
    )
    return {str(r[0]).strip().upper(): str(r[0]).strip() for r in cur.fetchall() if r and r[0]}


def _index_exists(cur, object_name: str, index_name: str) -> bool:
    cur.execute(
        """
        SELECT 1
        FROM sys.indexes
        WHERE object_id = OBJECT_ID(?)
          AND name = ?
        """,
        (object_name, index_name),
    )
    return cur.fetchone() is not None


def _create_index_if_missing(cur, schema: str, table: str, columns: list[str]) -> tuple[str, str]:
    """Verilen kolon(lar) için index yoksa oluşturur. Dönen: (index_adi, durum)."""
    object_name = f"{schema}.{table}"
    idx_name = _safe_index_name("IX_MDS", table, *columns)
    if _index_exists(cur, object_name, idx_name):
        return idx_name, "zaten var"

    col_sql = ", ".join(_qident(c) for c in columns)
    sql = f"CREATE NONCLUSTERED INDEX {_qident(idx_name)} ON {_qident(schema)}.{_qident(table)} ({col_sql})"
    cur.execute(sql)
    return idx_name, "oluşturuldu"


def _create_cover_index_if_missing(
    cur, schema: str, table: str, key_columns: list[str], include_columns: list[str]
) -> tuple[str, str]:
    """
    Rapor sorguları için covering index oluşturur.
    Date seek + SUM alanları aynı index'ten okunur; key lookup ciddi azalır.
    """
    object_name = f"{schema}.{table}"
    idx_name = _safe_index_name("IX_MDS_FAST", table, *key_columns)
    if _index_exists(cur, object_name, idx_name):
        return idx_name, "zaten var"

    key_upper = {c.upper() for c in key_columns}
    inc = []
    seen = set()
    for col in include_columns:
        cu = col.upper()
        if cu in key_upper or cu in seen:
            continue
        seen.add(cu)
        inc.append(col)

    key_sql = ", ".join(_qident(c) for c in key_columns)
    include_sql = ""
    if inc:
        include_sql = " INCLUDE (" + ", ".join(_qident(c) for c in inc) + ")"

    sql = (
        f"CREATE NONCLUSTERED INDEX {_qident(idx_name)} "
        f"ON {_qident(schema)}.{_qident(table)} ({key_sql}){include_sql}"
    )
    cur.execute(sql)
    return idx_name, "oluşturuldu"


def _ensure_siparisler_report_indexes(cur, progress_cb=None) -> list[str]:
    """
    Bölüm aşamaları/dashboard sorgularını hızlandırmak için *_Tarih / *_DT kolonlarına index açar.
    Kolon yoksa atlar, index varsa tekrar oluşturmaz.
    """
    table = "SIPARISLER"
    schema = _get_table_schema(cur, table)
    cmap = _get_column_map(cur, table)

    wanted_groups = [
        ("SIPARISTARIHI_TARIH", "SIPARISTARIHI_Tarih"),
        ("ONAY_DT",),
        ("ONAYTARIHI_TARIH", "ONAYTARIHI_Tarih"),
        ("KESIM_TARIH", "KESIM_Tarih"),
        ("ETIKETTARIH_TARIH", "ETIKETTARIH_Tarih"),
        ("TUTKAL_TARIH", "TUTKAL_Tarih"),
        ("MEMBRAN_TARIH", "MEMBRAN_Tarih"),
        ("PAKETLEME_TARIH", "PAKETLEME_Tarih"),
        ("SEVKTARIHI_TARIH", "SEVKTARIHI_Tarih"),
        ("TESLIMTARIHI_TARIH", "TESLIMTARIHI_Tarih"),
        ("DASH_KESIM_DT",),
        ("DASH_ETIKET_DT",),
        ("DASH_MEMBRAN_DT",),
        ("DASH_PAKET_DT",),
        ("DASH_SEVK_DT",),
    ]

    date_cols: list[str] = []
    seen = set()
    for group in wanted_groups:
        actual = None
        for cand in group:
            actual = cmap.get(str(cand).upper())
            if actual:
                break
        if actual and actual.upper() not in seen:
            seen.add(actual.upper())
            date_cols.append(actual)

    results: list[str] = []
    for col in date_cols:
        try:
            if progress_cb:
                progress_cb(f"Index kontrol: {col}")
            idx, status = _create_index_if_missing(cur, schema, table, [col])
            results.append(f"✓ {idx}: {status}")
        except Exception as exc:
            results.append(f"✗ {col}: {exc}")

    # Paket/Sevk sorgularında KARGO ile gruplanıyor; varsa birleşik index ekle.
    kargo_col = cmap.get("KARGO")
    for base_key in ("PAKETLEME_TARIH", "SEVKTARIHI_TARIH"):
        base_col = cmap.get(base_key)
        if base_col and kargo_col:
            try:
                if progress_cb:
                    progress_cb(f"Index kontrol: {base_col}+{kargo_col}")
                idx, status = _create_index_if_missing(cur, schema, table, [base_col, kargo_col])
                results.append(f"✓ {idx}: {status}")
            except Exception as exc:
                results.append(f"✗ {base_col}+{kargo_col}: {exc}")

    # Hız V2: sadece tarih indexi yetmez; SUM/GROUP BY alanları için covering index ekle.
    include_candidates = [
        "IPTAL", "TOPLAMM2", "M2", "KAPAKADET", "ADET",
        "TOPFIYAT", "PKADET", "KARGO", "ONAY", "ONAY_DT",
        "ONAYTARIHI", "ONAYTARIHI_Tarih", "ONAYTARIHI_TARIH",
    ]
    include_cols = []
    seen_inc = set()
    for cand in include_candidates:
        actual = cmap.get(str(cand).upper())
        if actual and actual.upper() not in seen_inc:
            seen_inc.add(actual.upper())
            include_cols.append(actual)

    fast_date_groups = [
        ("SIPARISTARIHI_TARIH", "SIPARISTARIHI_Tarih"),
        ("KESIM_TARIH", "KESIM_Tarih"),
        ("ETIKETTARIH_TARIH", "ETIKETTARIH_Tarih"),
        ("MEMBRAN_TARIH", "MEMBRAN_Tarih"),
        ("PAKETLEME_TARIH", "PAKETLEME_Tarih"),
        ("SEVKTARIHI_TARIH", "SEVKTARIHI_Tarih"),
    ]
    for group in fast_date_groups:
        base_col = None
        for cand in group:
            base_col = cmap.get(str(cand).upper())
            if base_col:
                break
        if not base_col:
            continue
        try:
            if progress_cb:
                progress_cb(f"Hız indexi: {base_col}")
            idx, status = _create_cover_index_if_missing(cur, schema, table, [base_col], include_cols)
            results.append(f"⚡ {idx}: {status}")
        except Exception as exc:
            results.append(f"✗ hız indexi {base_col}: {exc}")

    # Paket/Sevk raporları KARGO'ya göre ayrıştığı için date+KARGO covering index ciddi hızlandırır.
    kargo_col = cmap.get("KARGO")
    if kargo_col:
        for group in (("PAKETLEME_TARIH", "PAKETLEME_Tarih"), ("SEVKTARIHI_TARIH", "SEVKTARIHI_Tarih")):
            base_col = None
            for cand in group:
                base_col = cmap.get(str(cand).upper())
                if base_col:
                    break
            if not base_col:
                continue
            try:
                if progress_cb:
                    progress_cb(f"Hız indexi: {base_col}+{kargo_col}")
                idx, status = _create_cover_index_if_missing(cur, schema, table, [base_col, kargo_col], include_cols)
                results.append(f"⚡ {idx}: {status}")
            except Exception as exc:
                results.append(f"✗ hız indexi {base_col}+{kargo_col}: {exc}")

    try:
        if progress_cb:
            progress_cb("İstatistikler güncelleniyor…")
        cur.execute(f"UPDATE STATISTICS {_qident(schema)}.{_qident(table)}")
        results.append("✓ SQL istatistikleri güncellendi")
    except Exception as exc:
        results.append(f"⚠ İstatistik güncelleme atlandı: {exc}")

    if not results:
        results.append("Index açılacak uygun tarih kolonu bulunamadı.")
    return results

# ── Renkler ──────────────────────────────────────────────────────────
BG       = "#1a1a2e"
BG_HDR   = "#16213e"
BG_PANEL = "#0f3460"
BG_ROW   = "#1e2a3a"
ACCENT   = "#e94560"
WHITE    = "#ecf0f1"
TEXT_DIM = "#95a5a6"
BLUE     = "#3498db"
GREEN    = "#2ecc71"
ORANGE   = "#f39c12"
RED_LBL  = "#e74c3c"

# ── Bölüm tanımları ──────────────────────────────────────────────────
# (key, sol_etiket, tarih_kolonu, kargo_filtre, fiyat_mi)
_SECTIONS = [
    ("onayli",      "ONAYLI SİPARİŞ",                    None,                 None,    True),
    ("kesim",       "CNC DE KESİLEN  M2 VE ADET",         "KESIM_Tarih",        None,    False),
    ("etiket",      "ETİKET PALET  YAPILAN M2 ADET",      "ETIKETTARIH_Tarih",  None,    False),
    ("membran",     "MEMBRAN PRES  BASILAN",               "MEMBRAN_Tarih",      None,    False),
    ("paket_kargo", "YAPILAN KARGO  PAKETİ M2 ADET",      "PAKETLEME_Tarih",    "kargo", False),
    ("paket_fab",   "YAPILAN FAB.TESLİM  PAKETİ M2 ADET", "PAKETLEME_Tarih",    "fab",   False),
    ("sevk_kargo",  "TESLİM EDİLEN  KARGO M2 ADET",       "SEVKTARIHI_Tarih",   "kargo", False),
    ("sevk_fab",    "TESLİM EDİLEN  FAB.TESLİM M2 ADET",  "SEVKTARIHI_Tarih",   "fab",   False),
]

# Bölüm başlık renkleri (sırayla)
_SECTION_COLORS = [
    "#f59e0b",  # onayli      — amber
    "#3b82f6",  # kesim       — mavi
    "#8b5cf6",  # etiket      — mor
    "#f59e0b",  # membran     — amber
    "#06b6d4",  # paket_kargo — cyan
    "#10b981",  # paket_fab   — yeşil
    "#14b8a6",  # sevk_kargo  — teal
    "#6366f1",  # sevk_fab    — indigo
]


def _fmt_m2(v) -> str:
    try:
        return f"{float(v or 0):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    except Exception:
        return "0,00"


def _fmt_int(v) -> str:
    try:
        return f"{int(round(float(v or 0))):,}".replace(",", ".")
    except Exception:
        return "0"


def _fmt_oran(v) -> str:
    try:
        return f"{float(v or 0):.2f}".replace(".", ",")
    except Exception:
        return "0,00"


def _make_entry(parent, width=12):
    """Fallback düz Entry (takvim widget'ı yoksa)."""
    ent = tk.Entry(
        parent, font=("Segoe UI", 13, "bold"), width=width,
        bg="#2c3e50", fg=WHITE, insertbackground=WHITE,
        relief="flat", highlightthickness=2,
        highlightbackground=BG_PANEL, highlightcolor=BLUE,
    )
    return ent


def _set_date_value(widget, value: date):
    """TR tarih widget'ı varsa onunla, yoksa düz Entry ile güvenli tarih yazar."""
    if _HAS_DATE_WGT:
        try:
            set_date_widget_value(widget, value)
            return
        except Exception:
            pass
    try:
        widget.delete(0, tk.END)
        widget.insert(0, value.strftime("%d.%m.%Y"))
    except Exception:
        pass


class PaketRaporForm(tk.Toplevel):
    """SQL Server üzerinden bölüm aşamaları raporu."""

    _mds_has_own_close = True

    def __init__(self, parent, db_manager=None):
        super().__init__(parent)
        try:
            self.withdraw()
        except Exception:
            pass
        self.db_manager = db_manager
        self.title("MODEKS — Bölüm Aşamaları Raporu")
        self.configure(bg=BG)
        try:
            self.state("zoomed")
        except Exception:
            self.geometry("1400x900")
        self.minsize(960, 640)
        self.protocol("WM_DELETE_WINDOW", self.destroy)

        self._trees: dict[str, ttk.Treeview] = {}
        self._loading = False
        self._destroyed = False
        self._wheel_bindings: list[tuple[tk.Misc, str, str]] = []
        self._date_auto_after_id = None
        self._suppress_date_auto_refresh = False

        self._setup_styles()
        self._build_header()
        self._bind_date_auto_refresh()
        self._build_content()
        # İlk yükleme — 80 ms sonra tetikle
        self._safe_after(80, self._hesapla_getir)

    # ── TTK stilleri ────────────────────────────────────────────────
    def _setup_styles(self):
        s = ttk.Style(self)
        s.theme_use("clam")
        s.configure("Loading.Horizontal.TProgressbar",
                     troughcolor="#1e2a3a", background=BLUE, thickness=8)
        s.configure("Report.Treeview",
                     background=BG_ROW, foreground=WHITE,
                     fieldbackground=BG_ROW,
                     font=("Consolas", 12),
                     rowheight=30)
        s.configure("Report.Treeview.Heading",
                     background=BG_PANEL, foreground=WHITE,
                     font=("Segoe UI", 10, "bold"),
                     relief="flat")
        s.map("Report.Treeview",
              background=[("selected", "#1e40af")],
              foreground=[("selected", WHITE)])

    # ── Header ──────────────────────────────────────────────────────
    def _build_header(self):
        hdr = tk.Frame(self, bg=BG_HDR)
        hdr.pack(fill="x")
        tk.Frame(hdr, bg=ACCENT, height=3).pack(fill="x", side="bottom")

        # Kapat butonu — sağ üst
        tk.Button(
            hdr, text="✕ Kapat",
            font=("Segoe UI", 10, "bold"),
            bg="#ef4444", fg=WHITE, activebackground="#dc2626",
            relief="flat", padx=14, pady=6, cursor="hand2",
            command=self.destroy,
        ).pack(side="right", padx=14, pady=10)

        inner = tk.Frame(hdr, bg=BG_HDR)
        inner.pack(side="left", padx=20, pady=10)

        # Başlık
        tk.Label(
            inner, text="📋  BÖLÜM AŞAMALARI RAPORU",
            font=("Segoe UI", 14, "bold"), fg=WHITE, bg=BG_HDR,
        ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 6))

        # Başlangıç tarihi
        tk.Label(inner, text="Başlangıç", font=("Segoe UI", 9),
                 fg=TEXT_DIM, bg=BG_HDR).grid(row=1, column=0, sticky="w")
        self._bas_wgt = self._make_date_widget(inner)
        self._bas_wgt.grid(row=2, column=0, padx=(0, 8), ipady=3)
        _set_date_value(self._bas_wgt, date.today().replace(day=1))

        # Bitiş tarihi
        tk.Label(inner, text="Bitiş", font=("Segoe UI", 9),
                 fg=TEXT_DIM, bg=BG_HDR).grid(row=1, column=1, sticky="w")
        self._bit_wgt = self._make_date_widget(inner)
        self._bit_wgt.grid(row=2, column=1, padx=(0, 20), ipady=3)
        _set_date_value(self._bit_wgt, date.today())

        # Hızlı butonlar
        btn_fr = tk.Frame(inner, bg=BG_HDR)
        btn_fr.grid(row=2, column=2, padx=(0, 16))
        for lbl, cmd in [
            ("Bugün",    self._set_bugun),
            ("Bu Hafta", self._set_hafta),
            ("Bu Ay",    self._set_ay),
        ]:
            tk.Button(
                btn_fr, text=lbl, font=("Segoe UI", 9, "bold"),
                bg="#1e3a5f", fg=WHITE, activebackground="#2563eb",
                relief="flat", padx=10, pady=5, cursor="hand2",
                command=cmd,
            ).pack(side="left", padx=2)

        # Hesapla butonu
        self.btn_hesapla = tk.Button(
            inner, text="  Hesapla ve Getir  ",
            font=("Segoe UI", 12, "bold"),
            bg=BLUE, fg=WHITE, activebackground="#2471a3",
            relief="flat", padx=20, pady=7, cursor="hand2",
            command=self._hesapla_getir,
        )
        self.btn_hesapla.grid(row=2, column=3, padx=(0, 14))

        # Tarih Güncelle butonu
        self.btn_tarih = tk.Button(
            inner, text="📅 Tarih Güncelle",
            font=("Segoe UI", 10, "bold"),
            bg="#475569", fg=WHITE, activebackground="#334155",
            relief="flat", padx=12, pady=7, cursor="hand2",
            command=self._tarih_guncelle,
        )
        self.btn_tarih.grid(row=2, column=4, padx=(0, 8))

        # Index Oluştur / Hızlandır butonu
        self.btn_index = tk.Button(
            inner, text="⚡ Index Aç",
            font=("Segoe UI", 10, "bold"),
            bg="#16a34a", fg=WHITE, activebackground="#15803d",
            relief="flat", padx=12, pady=7, cursor="hand2",
            command=self._index_olustur,
        )
        self.btn_index.grid(row=2, column=5, padx=(0, 8))

        tk.Button(
            inner, text="📊 Excel",
            font=("Segoe UI", 10, "bold"),
            bg="#16a34a", fg=WHITE, activebackground="#15803d",
            relief="flat", padx=10, pady=7, cursor="hand2",
            command=self._export_report_excel,
        ).grid(row=2, column=6, padx=(0, 6))

        tk.Button(
            inner, text="📄 PDF",
            font=("Segoe UI", 10, "bold"),
            bg="#dc2626", fg=WHITE, activebackground="#b91c1c",
            relief="flat", padx=10, pady=7, cursor="hand2",
            command=self._export_report_pdf,
        ).grid(row=2, column=7, padx=(0, 6))

        tk.Button(
            inner, text="🖨 Yazdır",
            font=("Segoe UI", 10, "bold"),
            bg="#334155", fg=WHITE, activebackground="#1e293b",
            relief="flat", padx=10, pady=7, cursor="hand2",
            command=self._print_report,
        ).grid(row=2, column=8, padx=(0, 8))

        # Progress bar
        self._pbar = ttk.Progressbar(
            inner, mode="indeterminate", length=140,
            style="Loading.Horizontal.TProgressbar"
        )
        self._pbar.grid(row=2, column=9, padx=(10, 0))
        self._pbar.grid_remove()  # başlangıçta gizli

        # Durum
        self.lbl_durum = tk.Label(inner, text="", font=("Segoe UI", 10),
                                   fg=TEXT_DIM, bg=BG_HDR)
        self.lbl_durum.grid(row=2, column=10, padx=(8, 0))

        self._timer_id_p: str | None = None
        self._timer_start_p: float = 0.0

    def _make_date_widget(self, parent):
        if _HAS_DATE_WGT:
            try:
                return create_tr_date_widget(
                    parent,
                    width=12, font=("Segoe UI", 13, "bold"),
                    on_change=lambda e=None: self._schedule_date_auto_refresh(),
                    entry_bg="#2c3e50", entry_fg=WHITE,
                    entry_border=BG_PANEL,
                    focus_border=BLUE,
                    calendar_bg="#1e293b", calendar_fg=WHITE,
                    header_bg=BLUE, header_fg=WHITE,
                    select_bg="#14b8a6", select_fg=WHITE,
                )
            except Exception as e:
                logger.debug("date_widget fallback: %s", e)
        return _make_entry(parent)

    def _bind_date_auto_refresh(self):
        for widget in (getattr(self, "_bas_wgt", None), getattr(self, "_bit_wgt", None)):
            if widget is None:
                continue
            for event_name in ("<KeyRelease>", "<FocusOut>", "<Return>", "<<ModeksDateChanged>>"):
                try:
                    widget.bind(event_name, lambda e: self._schedule_date_auto_refresh(), add="+")
                except Exception:
                    pass

    def _schedule_date_auto_refresh(self):
        if self._destroyed or self._suppress_date_auto_refresh:
            return
        if self._date_auto_after_id is not None:
            try:
                self.after_cancel(self._date_auto_after_id)
            except Exception:
                pass
        self._date_auto_after_id = self._safe_after(450, self._run_date_auto_refresh)

    def _run_date_auto_refresh(self):
        self._date_auto_after_id = None
        try:
            start_text = str(self._bas_wgt.get()).strip()
            end_text = str(self._bit_wgt.get()).strip()
        except Exception:
            return
        if len(start_text) != 10 or len(end_text) != 10:
            return
        self._hesapla_getir()

    # ── Hızlı tarih seçiciler ────────────────────────────────────────
    def _set_bugun(self):
        today = date.today()
        self._suppress_date_auto_refresh = True
        try:
            _set_date_value(self._bas_wgt, today)
            _set_date_value(self._bit_wgt, today)
        finally:
            self._suppress_date_auto_refresh = False
        self._hesapla_getir()

    def _set_hafta(self):
        today = date.today()
        start = today - timedelta(days=today.weekday())
        self._suppress_date_auto_refresh = True
        try:
            _set_date_value(self._bas_wgt, start)
            _set_date_value(self._bit_wgt, today)
        finally:
            self._suppress_date_auto_refresh = False
        self._hesapla_getir()

    def _set_ay(self):
        today = date.today()
        start = today.replace(day=1)
        self._suppress_date_auto_refresh = True
        try:
            _set_date_value(self._bas_wgt, start)
            _set_date_value(self._bit_wgt, today)
        finally:
            self._suppress_date_auto_refresh = False
        self._hesapla_getir()

    def _report_title(self):
        return f"MODEKS Bölüm Aşamaları Raporu - {self._get_date(self._bas_wgt).strftime('%d.%m.%Y')} / {self._get_date(self._bit_wgt).strftime('%d.%m.%Y')}"

    def _report_summary(self):
        return {
            "Başlangıç": self._get_date(self._bas_wgt).strftime("%d.%m.%Y"),
            "Bitiş": self._get_date(self._bit_wgt).strftime("%d.%m.%Y"),
        }

    def _report_sections(self):
        sections = []
        for key, label, *_rest in _SECTIONS:
            tree = self._trees.get(key)
            if tree is not None:
                sections.append(treeview_to_section(tree, label))
        return sections

    def _export_report_excel(self):
        export_report_excel(self, self._report_title(), self._report_sections(), summary=self._report_summary())

    def _export_report_pdf(self):
        export_report_pdf(self, self._report_title(), self._report_sections(), summary=self._report_summary())

    def _print_report(self):
        print_report_pdf(self, self._report_title(), self._report_sections(), summary=self._report_summary())

    # ── İçerik alanı (kaydırılabilir) ───────────────────────────────
    def _build_content(self):
        container = tk.Frame(self, bg=BG)
        container.pack(fill="both", expand=True)

        self._canvas = tk.Canvas(container, bg=BG, highlightthickness=0)
        vsb = tk.Scrollbar(container, orient="vertical", command=self._canvas.yview)
        self._canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        self._canvas.pack(side="left", fill="both", expand=True)

        self._scroll_frame = tk.Frame(self._canvas, bg=BG)
        self._scroll_win = self._canvas.create_window(
            (0, 0), window=self._scroll_frame, anchor="nw"
        )

        self._scroll_frame.bind("<Configure>", self._on_scroll_frame_configure, add="+")
        self._canvas.bind("<Configure>", self._on_canvas_configure, add="+")

        # 2 sütun grid: 8 bölüm → 4 satır × 2 sütun
        for col in range(2):
            self._scroll_frame.columnconfigure(col, weight=1, uniform="col")

        for idx, (key, label, _, _, has_fiyat) in enumerate(_SECTIONS):
            row_idx = idx // 2
            col_idx = idx % 2
            self._build_section(
                self._scroll_frame, key, label, has_fiyat,
                _SECTION_COLORS[idx], row_idx, col_idx
            )

        # Eski bind_all yerine: sadece bu formun widget'larına güvenli mousewheel.
        # Form kapanınca canvas kalmadığı için invalid command name hatası üretmez.
        self._install_safe_mousewheel()

    # ── Güvenli widget / mousewheel yardımcıları ─────────────────────
    def _is_alive(self, widget=None) -> bool:
        try:
            widget = widget or self
            return bool(widget.winfo_exists()) and not getattr(self, "_destroyed", False)
        except Exception:
            return False

    def _safe_after(self, delay_ms: int, callback=None, *args):
        """Pencere kapanmışsa after planlamayı sessizce pas geçer."""
        try:
            if not self._is_alive():
                return None
            if callback is None:
                return self.after(delay_ms)

            def _guarded_callback():
                if not self._is_alive():
                    return None
                return callback(*args)

            return self.after(delay_ms, _guarded_callback)
        except Exception:
            return None

    def _on_scroll_frame_configure(self, event=None):
        try:
            canvas = getattr(self, "_canvas", None)
            if not self._is_alive(canvas):
                return
            canvas.configure(scrollregion=canvas.bbox("all"))
        except Exception:
            pass

    def _on_canvas_configure(self, event=None):
        try:
            canvas = getattr(self, "_canvas", None)
            if not self._is_alive(canvas):
                return
            canvas.itemconfig(self._scroll_win, width=event.width)
        except Exception:
            pass

    def _iter_widgets(self, widget):
        """Verilen widget ve tüm çocuklarını güvenli şekilde dolaşır."""
        try:
            yield widget
            for child in widget.winfo_children():
                yield from self._iter_widgets(child)
        except Exception:
            return

    def _install_safe_mousewheel(self):
        """
        bind_all kullanmadan sadece bu formdaki widget'lara mousewheel bağlar.
        Böylece form/canvas kapanınca global callback çalışıp TclError üretmez.
        """
        self._cleanup_mousewheel()
        targets = []
        try:
            targets.append(self._canvas)
            targets.append(self._scroll_frame)
            targets.extend(list(self._iter_widgets(self._scroll_frame)))
        except Exception:
            pass

        seen = set()
        for widget in targets:
            try:
                key = str(widget)
                if key in seen or not widget.winfo_exists():
                    continue
                seen.add(key)
                for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
                    funcid = widget.bind(seq, self._on_safe_mousewheel, add="+")
                    if funcid:
                        self._wheel_bindings.append((widget, seq, funcid))
            except Exception:
                continue

    def _cleanup_mousewheel(self):
        """Bu forma ait mousewheel bind kayıtlarını temizler; global bind bozmaz."""
        bindings = list(getattr(self, "_wheel_bindings", []))
        self._wheel_bindings = []
        for widget, seq, funcid in bindings:
            try:
                if widget.winfo_exists():
                    widget.unbind(seq, funcid)
            except Exception:
                pass

    def _on_safe_mousewheel(self, event):
        try:
            canvas = getattr(self, "_canvas", None)
            if not self._is_alive(canvas):
                return "break"

            delta = getattr(event, "delta", 0)
            if delta:
                units = int(-1 * (delta / 120))
            else:
                num = getattr(event, "num", None)
                if num == 4:
                    units = -1
                elif num == 5:
                    units = 1
                else:
                    units = 0

            if units:
                canvas.yview_scroll(units, "units")
            return "break"
        except Exception:
            return "break"

    def destroy(self):
        """Form kapanırken timer ve mousewheel bağlantılarını güvenli temizle."""
        if getattr(self, "_destroyed", False):
            try:
                return super().destroy()
            except Exception:
                return

        self._destroyed = True
        self._loading = False
        try:
            if getattr(self, "_timer_id_p", None):
                self.after_cancel(self._timer_id_p)
                self._timer_id_p = None
        except Exception:
            pass
        self._cleanup_mousewheel()
        try:
            super().destroy()
        except Exception:
            pass

    def _build_section(self, parent, key, label, has_fiyat, color, row, col):
        outer = tk.Frame(parent, bg=BG_HDR, bd=0, relief="flat")
        outer.grid(row=row, column=col, padx=10, pady=8, sticky="nsew")

        # Başlık şeridi
        title_fr = tk.Frame(outer, bg=color)
        title_fr.pack(fill="x")
        tk.Label(
            title_fr, text=label,
            font=("Segoe UI", 11, "bold"),
            fg="#0f172a", bg=color, anchor="w", padx=10, pady=6,
        ).pack(fill="x")

        # Treeview
        tree_host = tk.Frame(outer, bg=BG_PANEL)
        tree_host.pack(fill="both", expand=True)

        if has_fiyat:
            cols    = ("isim", "m2", "adet", "adet_m2", "topfiyat")
            heads   = ("", "M2", "ADET", "ADET/M2", "TOPLAM FİYAT")
            widths  = (0, 120, 100, 100, 180)
            anchors = ("w", "e", "e", "e", "e")
        else:
            cols    = ("isim", "m2", "adet", "adet_m2", "pkadet")
            heads   = ("", "M2", "ADET", "ADET/M2", "PKADET")
            widths  = (0, 120, 100, 100, 100)
            anchors = ("w", "e", "e", "e", "e")

        tree = ttk.Treeview(tree_host, columns=cols, show="headings",
                             height=2, style="Report.Treeview")
        for c, head, w, anc in zip(cols, heads, widths, anchors):
            tree.heading(c, text=head)
            tree.column(c, width=w, anchor=anc, stretch=(c == "isim"))

        tree.pack(fill="both", expand=True, padx=1, pady=(0, 1))
        self._trees[key] = tree

    # ── Index Oluştur / Hızlandır (SQL Server) ────────────────────────
    def _set_index_buttons_state(self, state: str):
        try:
            self.btn_index.config(state=state)
        except Exception:
            pass
        try:
            self.btn_tarih.config(state=state)
        except Exception:
            pass

    def _index_olustur(self):
        if self._loading:
            return
        if not messagebox.askyesno(
            "Index Aç / Hızlandır",
            "SIPARISLER tablosundaki _Tarih ve _DT kolonlarına index açılacak.\n\n"
            "Bu işlem ilk çalışmada birkaç dakika sürebilir.\n"
            "Indexler zaten varsa tekrar oluşturulmaz.\n\nİlk çalıştırma birkaç dakika sürebilir. Devam edilsin mi?",
            parent=self,
        ):
            return
        self._loading = True
        self._set_index_buttons_state("disabled")
        try:
            self.btn_hesapla.config(state="disabled", text="  Index açılıyor…  ")
        except Exception:
            pass
        self._loading_start()
        self.lbl_durum.config(text="Indexler kontrol ediliyor…", fg=ORANGE)
        Thread(target=self._index_olustur_bg, daemon=True).start()

    def _index_olustur_bg(self):
        try:
            with self.db_manager.sql_conn(autocommit=True) as conn:
                try:
                    conn.timeout = 1800
                except Exception:
                    pass
                cur = conn.cursor()

                def _progress(msg):
                    self._safe_after(0, lambda m=msg: self._is_alive() and self.lbl_durum.config(text=m, fg=ORANGE))

                sonuclar = _ensure_siparisler_report_indexes(cur, progress_cb=_progress)

            ozet = "\n".join(sonuclar)
            self._safe_after(0, lambda m=ozet: self._is_alive() and self._index_olustur_bitti(m))
        except Exception as exc:
            _msg = str(exc)
            self._safe_after(0, lambda m=_msg: self._is_alive() and self._index_olustur_hata(m))

    def _index_olustur_bitti(self, ozet: str):
        self._loading = False
        self._loading_stop()
        self._set_index_buttons_state("normal")
        try:
            self.btn_hesapla.config(state="normal", text="  Hesapla ve Getir  ")
        except Exception:
            pass
        self.lbl_durum.config(text="Indexler hazır ✓", fg=GREEN)
        messagebox.showinfo(
            "Index İşlemi Tamamlandı",
            f"{ozet}\n\nBundan sonra _Tarih kolonlu sorgular daha hızlı çalışır.",
            parent=self,
        )

    def _index_olustur_hata(self, mesaj: str):
        self._loading = False
        self._loading_stop()
        self._set_index_buttons_state("normal")
        try:
            self.btn_hesapla.config(state="normal", text="  Hesapla ve Getir  ")
        except Exception:
            pass
        self.lbl_durum.config(text="Index hatası!", fg=RED_LBL)
        messagebox.showerror("Index Hatası", mesaj, parent=self)

    # ── Tarih Güncelle (SQL Server) ──────────────────────────────────
    def _tarih_guncelle(self):
        if not messagebox.askyesno(
            "Tarih Güncelle",
            "SIPARISLER tablosundaki metin tarih alanları\n"
            "_Tarih DATE kolonlarına aktarılacak.\n\n"
            "Bu işlem tek seferlik çalıştırılır, sonraki sorgular\n"
            "çok daha hızlı olur.\n\nDevam edilsin mi?",
            parent=self,
        ):
            return
        self.btn_tarih.config(state="disabled", text="Güncelleniyor…")
        try:
            self.btn_index.config(state="disabled")
        except Exception:
            pass
        self.lbl_durum.config(text="Tarih güncelleniyor…", fg=ORANGE)
        Thread(target=self._tarih_guncelle_bg, daemon=True).start()

    def _tarih_guncelle_bg(self):
        try:
            with self.db_manager.sql_conn(autocommit=True) as conn:
                try:
                    conn.timeout = 600
                except Exception:
                    pass
                cur = conn.cursor()

                # Otomatik keşif: tabloda hangi kolonlar için (kaynak → _Tarih) çifti var?
                # Kaynak: DATETIME olmayan (metin/int vb.), Hedef: DATETIME tipinde _Tarih kolonu
                cur.execute("""
                    SELECT a.COLUMN_NAME AS metin_kol,
                           b.COLUMN_NAME AS tarih_kol
                    FROM INFORMATION_SCHEMA.COLUMNS a
                    JOIN INFORMATION_SCHEMA.COLUMNS b
                        ON  b.TABLE_NAME  = a.TABLE_NAME
                        AND UPPER(b.COLUMN_NAME) = UPPER(a.COLUMN_NAME) + '_TARIH'
                        AND b.DATA_TYPE IN ('datetime','date','datetime2','smalldatetime')
                    WHERE a.TABLE_NAME = 'SIPARISLER'
                      AND a.DATA_TYPE NOT IN ('datetime','date','datetime2','smalldatetime')
                    ORDER BY a.COLUMN_NAME
                """)
                esleme = [(r[0], r[1]) for r in cur.fetchall()]
                logger.info("Otomatik keşif → %d çift: %s", len(esleme), esleme)

                if not esleme:
                    self._safe_after(0, lambda: self._tarih_guncelle_bitti(
                        "Yeni güncellenecek (_Tarih) kolonu bulunamadı.\n"
                        "Bu normal olabilir: kolonlar zaten dolu ya da metin→_Tarih eşleşmesi yok."
                    ))
                    return

                sonuclar = []
                for metin_kol, tarih_kol in esleme:
                    _v = f"ISNULL(TRY_CAST({metin_kol} AS NVARCHAR(50)), '')"
                    _conv = (
                        f"COALESCE("
                        f"TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM({_v})), ''), 104), "
                        f"TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM({_v})), ''), 120), "
                        f"TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM({_v})), ''), 103)"
                        f")"
                    )
                    sql = (
                        f"UPDATE SIPARISLER "
                        f"SET {tarih_kol} = {_conv} "
                        f"WHERE {tarih_kol} IS NULL AND {_conv} IS NOT NULL"
                    )
                    try:
                        cur.execute(sql)
                        etkilenen = cur.rowcount
                        sonuclar.append(f"✓ {tarih_kol}: {etkilenen} satır")
                        logger.info("TARIH GUNCELLE: %s → %d satır", tarih_kol, etkilenen)
                        _lbl = f"{tarih_kol} → {etkilenen} satır"
                        self._safe_after(0, lambda m=_lbl: (
                            self._is_alive() and
                            self.lbl_durum.config(text=m, fg=ORANGE)
                        ))
                    except Exception as col_exc:
                        sonuclar.append(f"✗ {tarih_kol}: {col_exc}")
                        logger.warning("TARIH GUNCELLE hata: %s → %s", tarih_kol, col_exc)

                # Tarih güncelleme sonrası otomatik index kontrol/oluşturma
                try:
                    sonuclar.append("\n--- Index kontrolü ---")

                    def _idx_progress(msg):
                        self._safe_after(0, lambda m=msg: (
                            self._is_alive() and self.lbl_durum.config(text=m, fg=ORANGE)
                        ))

                    sonuclar.extend(_ensure_siparisler_report_indexes(cur, progress_cb=_idx_progress))
                except Exception as idx_exc:
                    sonuclar.append(f"⚠ Index kontrolü atlandı: {idx_exc}")

            PaketRaporForm._cols_cache = None
            PaketRaporForm._result_cache.clear()
            try:
                from core.dashboard_shared_cache import clear_dashboard_cache
                clear_dashboard_cache()
            except Exception:
                pass

            ozet = "\n".join(sonuclar) if sonuclar else "Güncellenecek satır bulunamadı."
            self._safe_after(0, lambda m=ozet: self._is_alive() and self._tarih_guncelle_bitti(m))

        except Exception as exc:
            _msg = str(exc)
            self._safe_after(0, lambda m=_msg: self._is_alive() and (
                self.btn_tarih.config(state="normal", text="📅 Tarih Güncelle"),
                getattr(self, "btn_index", None) and self.btn_index.config(state="normal"),
                self.lbl_durum.config(text="Güncelleme hatası!", fg=RED_LBL),
                messagebox.showerror("Hata", f"Bağlantı kurulamadı:\n{m}", parent=self),
            ))

    def _tarih_guncelle_bitti(self, ozet: str):
        if not self._is_alive():
            return
        self.btn_tarih.config(state="normal", text="📅 Tarih Güncelle")
        try:
            self.btn_index.config(state="normal")
        except Exception:
            pass
        self.lbl_durum.config(text="Tarihler ve indexler hazır ✓", fg=GREEN)
        messagebox.showinfo(
            "Tarih Güncelleme Tamamlandı",
            f"{ozet}\n\n_Tarih kolonları ve indexler hazır. Artık Hesapla ve Getir çok daha hızlı çalışacak.",
            parent=self,
        )
        # Güncelleme sonrası hemen sorgula
        self._hesapla_getir()

    # ── Loading progress ─────────────────────────────────────────────
    def _loading_start(self):
        if not self._is_alive():
            return
        self._timer_start_p = time.time()
        try:
            self._pbar.grid()
            self._pbar.start(12)
        except Exception:
            pass
        self.lbl_durum.config(text="Yükleniyor…  0s", fg=ORANGE)
        self._tick_p()

    def _tick_p(self):
        if not self._loading or not self._is_alive():
            return
        elapsed = int(time.time() - self._timer_start_p)
        self.lbl_durum.config(text=f"Yükleniyor…  {elapsed}s", fg=ORANGE)
        self._timer_id_p = self._safe_after(500, self._tick_p)

    def _loading_stop(self):
        if self._timer_id_p:
            try:
                self.after_cancel(self._timer_id_p)
            except Exception:
                pass
            self._timer_id_p = None
        try:
            self._pbar.stop()
            self._pbar.grid_remove()
        except Exception:
            pass

    # ── Tarih okuma ─────────────────────────────────────────────────
    def _get_date(self, widget) -> date:
        if _HAS_DATE_WGT:
            try:
                return get_date_widget_value(widget)
            except Exception:
                pass
        # Fallback: düz Entry
        text = widget.get().strip()
        for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d/%m/%Y"):
            try:
                return datetime.strptime(text, fmt).date()
            except ValueError:
                continue
        raise ValueError(f"Geçersiz tarih: «{text}»")

    # ── Hesapla ve Getir ─────────────────────────────────────────────
    def _hesapla_getir(self):
        if not self._is_alive():
            return
        if self._loading:
            return
        try:
            start = self._get_date(self._bas_wgt)
            end   = self._get_date(self._bit_wgt)
        except ValueError as exc:
            messagebox.showerror("Tarih Hatası", str(exc), parent=self)
            return

        self._loading = True
        try:
            self.btn_hesapla.config(state="disabled", text="  Yükleniyor…  ")
        except Exception:
            self._loading = False
            return
        self._loading_start()
        Thread(target=self._fetch_bg, args=(start, end), daemon=True).start()

    # Kolon seti önbelleği — tekrar tekrar INFORMATION_SCHEMA çekmemek için
    _cols_cache: set | None = None
    _CACHE_VERSION = "v4_dash_direct"
    _CACHE_TTL_SECONDS = 90
    _result_cache: dict[tuple, tuple[float, dict[str, list]]] = {}

    def _fetch_bg(self, start: date, end: date):
        try:
            cache_key = (PaketRaporForm._CACHE_VERSION, start.isoformat(), end.isoformat())
            cached = PaketRaporForm._result_cache.get(cache_key)
            if cached and (time.time() - cached[0]) <= PaketRaporForm._CACHE_TTL_SECONDS:
                res = cached[1]
                self._safe_after(0, lambda r=res: self._is_alive() and self._populate(r))
                return

            conn = self.db_manager.get_sql_conn()
            cur  = conn.cursor()

            # Kolon seti — önbellekte yoksa bir kez çek
            if PaketRaporForm._cols_cache is None:
                PaketRaporForm._cols_cache = _get_columns(cur, "SIPARISLER")
            cols = PaketRaporForm._cols_cache

            # Aşama tarih ifadeleri — var olan kolonlara göre otomatik seçim
            kesim_expr   = _stage_date_expr(cur, cols, "KESIM")
            etiket_expr  = _stage_date_expr(cur, cols, "ETIKET")
            membran_expr = _stage_date_expr(cur, cols, "MEMBRAN")
            paket_expr   = _stage_date_expr(cur, cols, "PAKET")
            sevk_expr    = _stage_date_expr(cur, cols, "SEVK")

            # Sipariş tarihi / onay filtresi: mümkünse direkt indexli kolonları kullan
            siparis_expr = _siparis_date_expr(cur, cols)
            onay_var_expr = _onay_var_expr_fast(cur, cols)

            sd = start.strftime("%Y-%m-%d 00:00:00")
            ed = (end + timedelta(days=1)).strftime("%Y-%m-%d 00:00:00")
            _s = f"CONVERT(DATETIME, '{sd}', 120)"
            _e = f"CONVERT(DATETIME, '{ed}', 120)"

            def _in_range(expr):
                # Basit kolon adıysa ([KESIM_Tarih] gibi) TRY_CAST sarma → index kullanır.
                expr_s = str(expr or "").strip()
                is_simple_col = (
                    expr_s.startswith("[") and expr_s.endswith("]")
                ) or (" " not in expr_s and "(" not in expr_s and "," not in expr_s)
                if is_simple_col:
                    return f"{expr_s} >= {_s} AND {expr_s} < {_e}"
                return (
                    f"TRY_CAST(({expr_s}) AS DATETIME) >= {_s} "
                    f"AND TRY_CAST(({expr_s}) AS DATETIME) < {_e}"
                )

            def _q(expr):
                return (
                    f"SELECT SUM({TOTAL_M2_EXPR}), SUM({TOTAL_ADET_EXPR}) "
                    f"FROM SIPARISLER WITH (NOLOCK) "
                    f"WHERE {NON_CANCELLED} AND {_in_range(expr)}"
                )

            res: dict[str, list] = {}

            # 1 — Onaylı siparişler: VBA mantığı → SİPARİŞ TARİHİ aralığı + ONAY filtresi
            cur.execute(
                f"SELECT SUM({TOTAL_M2_EXPR}), SUM({TOTAL_ADET_EXPR}), "
                f"SUM(ISNULL(TOPFIYAT, 0)) "
                f"FROM SIPARISLER WITH (NOLOCK) "
                f"WHERE {NON_CANCELLED} AND {onay_var_expr} "
                f"AND {_in_range(siparis_expr)}"
            )
            row = cur.fetchone()
            tm2 = float(row[0] or 0); tadet = float(row[1] or 0); tfiyat = float(row[2] or 0)
            logger.info("onayli → m2=%.2f adet=%.0f fiyat=%.2f", tm2, tadet, tfiyat)
            res["onayli"] = [("TOPLAM", tm2, tadet, tadet / tm2 if tm2 else 0, tfiyat)]

            # 2-4 — CNC Kesim, Etiket, Membran
            for key, expr in [
                ("kesim",   kesim_expr),
                ("etiket",  etiket_expr),
                ("membran", membran_expr),
            ]:
                if expr == "NULL":
                    res[key] = []
                    continue
                cur.execute(_q(expr))
                row = cur.fetchone()
                tm2 = float(row[0] or 0); tadet = float(row[1] or 0)
                logger.info("%s → m2=%.2f adet=%.0f", key, tm2, tadet)
                res[key] = [("Toplam", tm2, tadet, tadet / tm2 if tm2 else 0, 0)]

            # 5-6 — Paketleme (Kargo / FAB) — tek sorgu, KARGO'ya göre ayrıştır
            km2 = kadet = kpk = fm2 = fadet = fpk = 0.0
            if paket_expr != "NULL":
                cur.execute(
                    f"SELECT KARGO, SUM({TOTAL_M2_EXPR}), SUM({TOTAL_ADET_EXPR}), "
                    f"SUM(ISNULL(PKADET, 0)) "
                    f"FROM SIPARISLER WITH (NOLOCK) "
                    f"WHERE {NON_CANCELLED} AND {_in_range(paket_expr)} "
                    f"GROUP BY KARGO"
                )
                for r in cur.fetchall():
                    tm2 = float(r[1] or 0); tadet = float(r[2] or 0); tpk = float(r[3] or 0)
                    if r[0] and str(r[0]).strip():
                        km2 += tm2; kadet += tadet; kpk += tpk
                    else:
                        fm2 += tm2; fadet += tadet; fpk += tpk
            logger.info("paket kargo=%.2f fab=%.2f", km2, fm2)
            res["paket_kargo"] = [("Toplam", km2, kadet, kadet / km2 if km2 else 0, kpk)]
            res["paket_fab"]   = [("Toplam", fm2, fadet, fadet / fm2 if fm2 else 0, fpk)]

            # 7-8 — Sevk (Kargo / FAB) — tek sorgu, KARGO'ya göre ayrıştır
            km2 = kadet = kpk = fm2 = fadet = fpk = 0.0
            if sevk_expr != "NULL":
                cur.execute(
                    f"SELECT KARGO, SUM({TOTAL_M2_EXPR}), SUM({TOTAL_ADET_EXPR}), "
                    f"SUM(ISNULL(PKADET, 0)) "
                    f"FROM SIPARISLER WITH (NOLOCK) "
                    f"WHERE {NON_CANCELLED} AND {_in_range(sevk_expr)} "
                    f"GROUP BY KARGO"
                )
                for r in cur.fetchall():
                    tm2 = float(r[1] or 0); tadet = float(r[2] or 0); tpk = float(r[3] or 0)
                    if r[0] and str(r[0]).strip():
                        km2 += tm2; kadet += tadet; kpk += tpk
                    else:
                        fm2 += tm2; fadet += tadet; fpk += tpk
            logger.info("sevk kargo=%.2f fab=%.2f", km2, fm2)
            res["sevk_kargo"] = [("Sevk Tarihli Toplam", km2, kadet, kadet / km2 if km2 else 0, kpk)]
            res["sevk_fab"]   = [("Sevk Tarihli Toplam", fm2, fadet, fadet / fm2 if fm2 else 0, fpk)]

            PaketRaporForm._result_cache[cache_key] = (time.time(), res)
            self._safe_after(0, lambda r=res: self._is_alive() and self._populate(r))

        except Exception as exc:
            logger.exception("paket_rapor sorgu hatası")
            _msg = str(exc)
            self._safe_after(0, lambda m=_msg: self._is_alive() and (
                self.lbl_durum.config(text="Hata!", fg=RED_LBL),
                messagebox.showerror("Sorgu Hatası", m, parent=self),
            ))
        finally:
            self._safe_after(0, self._reset_btn)

    def _reset_btn(self):
        if not self._is_alive():
            return
        self._loading = False
        self._loading_stop()
        elapsed = time.time() - self._timer_start_p
        try:
            self.btn_hesapla.config(state="normal", text="  Hesapla ve Getir  ")
        except Exception:
            return
        if not self.lbl_durum.cget("text").startswith("Hata"):
            self.lbl_durum.config(
                text=f"Güncellendi ✓  ({elapsed:.1f}s)", fg=GREEN
            )

    # ── Treeview doldur ──────────────────────────────────────────────
    def _populate(self, results: dict):
        if not self._is_alive():
            return
        for key, label, _, _, has_fiyat in _SECTIONS:
            tree = self._trees.get(key)
            if tree is None:
                continue
            for iid in tree.get_children():
                tree.delete(iid)
            for isim, m2, adet, oran, extra in results.get(key, []):
                if m2 + adet == 0:
                    continue
                last_col = (
                    f"{extra:,.0f}".replace(",", ".") if has_fiyat
                    else _fmt_int(extra)
                )
                tree.insert("", "end", values=(
                    isim,
                    _fmt_m2(m2),
                    _fmt_int(adet),
                    _fmt_oran(oran),
                    last_col,
                ))
        pass  # durum _reset_btn tarafından güncellenir
