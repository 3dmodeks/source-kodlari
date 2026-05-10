# core/stock_manager.py — v3 (STOK FORMAT 2 HANE ONDALIK ENTEGRE)

import logging
from typing import List, Dict, Any, Optional
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from utils import to_float_local as _as_float

logger = logging.getLogger(__name__)


def _as_decimal(value: Any) -> Decimal:
    """Gelen değeri güvenli Decimal'e çevirir."""
    if value in (None, "", "-", "None"):
        return Decimal("0")

    if isinstance(value, Decimal):
        return value

    if isinstance(value, (int, float)):
        return Decimal(str(value))

    s = str(value).strip()
    if not s:
        return Decimal("0")

    # 1.234,56 -> 1234.56
    if "." in s and "," in s:
        s = s.replace(".", "").replace(",", ".")
    # 123,45 -> 123.45
    elif "," in s:
        s = s.replace(",", ".")

    try:
        return Decimal(s)
    except (InvalidOperation, ValueError, TypeError):
        return Decimal("0")


def _fmt_tr_decimal(value: Any, digits: int = 2) -> str:
    """100 -> 100,00 | 1250.5 -> 1.250,50"""
    num = _as_decimal(value)
    q = Decimal("1." + ("0" * digits))
    num = num.quantize(q, rounding=ROUND_HALF_UP)

    s = f"{num:,.{digits}f}"  # 1,234.56
    s = s.replace(",", "__TMP__").replace(".", ",").replace("__TMP__", ".")
    return s


def _fetch_scalar(cur, sql: str, params=()) -> int:
    cur.execute(sql, params)
    row = cur.fetchone()
    if not row:
        return 0
    try:
        return int(row[0] or 0)
    except Exception:
        return 0


def _fetch_dicts(cur, sql: str, params=()) -> List[Dict[str, Any]]:
    cur.execute(sql, params)
    cols = [desc[0] for desc in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


class StockManager:
    def __init__(self, db_manager):
        self.db = db_manager

    def _list_products_raw(self) -> List[Dict[str, Any]]:
        """Ham sayısal veriyi döndürür. Hesaplamalarda bunu kullan."""
        conn = self.db.get_sql_conn()
        if not conn:
            return []

        cur = conn.cursor()
        try:
            cur.execute("""
                SELECT
                    ID,
                    URUN_KODU,
                    URUN_ADI,
                    TIP,
                    RENK,
                    BIRIM,
                    STOK_MIKTAR,
                    GIRIS_TOPLAM,
                    CIKIS_TOPLAM,
                    KRITIK_SEVIYE,
                    SON_GUNCELLEME
                FROM STOK_KART
                ORDER BY URUN_KODU
            """)
            cols = [desc[0] for desc in cur.description]
            rows = cur.fetchall()
            return [dict(zip(cols, row)) for row in rows]
        finally:
            cur.close()

    def list_products(self) -> List[Dict[str, Any]]:
        """
        Ekran/liste için formatlanmış veri döndürür.
        STOK_MIKTAR, GIRIS_TOPLAM, CIKIS_TOPLAM, KRITIK_SEVIYE alanları
        2 hane ondalık ve TR formatında gelir: 100,00
        Ayrıca *_RAW alanları da bırakılır.
        """
        raw_products = self._list_products_raw()
        formatted_products: List[Dict[str, Any]] = []

        numeric_fields = (
            "STOK_MIKTAR",
            "GIRIS_TOPLAM",
            "CIKIS_TOPLAM",
            "KRITIK_SEVIYE",
        )

        for row in raw_products:
            item = dict(row)
            for field in numeric_fields:
                raw_val = item.get(field)
                item[f"{field}_RAW"] = _as_float(raw_val)
                item[field] = _fmt_tr_decimal(raw_val, 2)
            formatted_products.append(item)

        return formatted_products

    def add_product(
        self,
        urun_kodu: str,
        urun_adi: str,
        birim: str,
        tip: str,
        renk: str = "",
        baslangic_miktar: float = 0.0,
        giris_toplam: Optional[float] = None,
        cikis_toplam: Optional[float] = None,
        kritik_seviye: float = 0.0,
    ):
        conn = self.db.get_sql_conn()
        if not conn:
            raise RuntimeError("SQL Server bağlantısı yok")

        now = datetime.now()
        cur = conn.cursor()
        try:
            cur.execute(
                "SELECT ID, GIRIS_TOPLAM, CIKIS_TOPLAM FROM STOK_KART WHERE URUN_KODU = ?",
                (urun_kodu,),
            )
            row = cur.fetchone()

            if row:
                mevcut_giris = _as_float(row[1])
                mevcut_cikis = _as_float(row[2])
                g_top = mevcut_giris if giris_toplam is None else _as_float(giris_toplam)
                c_top = mevcut_cikis if cikis_toplam is None else _as_float(cikis_toplam)

                cur.execute("""
                    UPDATE STOK_KART
                    SET URUN_ADI = ?, TIP = ?, RENK = ?, BIRIM = ?,
                        STOK_MIKTAR = ?, GIRIS_TOPLAM = ?, CIKIS_TOPLAM = ?,
                        KRITIK_SEVIYE = ?, SON_GUNCELLEME = ?
                    WHERE URUN_KODU = ?
                """, (
                    urun_adi, tip, renk, birim,
                    _as_float(baslangic_miktar), g_top, c_top,
                    _as_float(kritik_seviye), now,
                    urun_kodu,
                ))
            else:
                if giris_toplam is None:
                    giris_toplam = _as_float(baslangic_miktar)
                if cikis_toplam is None:
                    cikis_toplam = 0.0

                cur.execute("""
                    INSERT INTO STOK_KART
                        (URUN_KODU, URUN_ADI, TIP, RENK, BIRIM,
                         STOK_MIKTAR, GIRIS_TOPLAM, CIKIS_TOPLAM,
                         KRITIK_SEVIYE, SON_GUNCELLEME)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    urun_kodu, urun_adi, tip, renk, birim,
                    _as_float(baslangic_miktar), _as_float(giris_toplam), _as_float(cikis_toplam),
                    _as_float(kritik_seviye), now,
                ))
            conn.commit()
        finally:
            cur.close()

    def list_renk_malzeme(self) -> List[Dict[str, Any]]:
        conn = self.db.get_sql_conn()
        if not conn:
            return []

        cur = conn.cursor()
        try:
            cur.execute("""
                SELECT RENKADI
                FROM RENKLER
                ORDER BY RENKADI
            """)
            cols = [desc[0] for desc in cur.description]
            rows = cur.fetchall()
            return [dict(zip(cols, row)) for row in rows]
        finally:
            cur.close()

    def get_stock_summary(self) -> Dict[str, Any]:
        """
        Hesaplar için ham veri kullanılır.
        Ayrıca ekrana basmak için *_FMT alanları da döner.
        """
        summary = {
            "MDF_m2": 0.0,
            "TUTKAL_kg": 0.0,
            "RENKLER": {}
        }

        products = self._list_products_raw()

        for p in products:
            tip = (p.get("TIP") or "").upper()
            birim = (p.get("BIRIM") or "").lower()
            stok = _as_float(p.get("STOK_MIKTAR"))

            renk = p.get("RENK") or ""
            kod = p.get("URUN_KODU") or ""

            kod_upper = kod.upper()
            is_tutkal = "TUTKAL" in tip or "YAPISTIRICI" in tip or kod_upper == "TUTKAL"
            is_mdf = "MDF" in tip or (not tip and "MDF" in kod_upper)
            is_pvc = "PVC" in tip or birim == "m" or (not tip and not is_mdf and not is_tutkal)

            if is_tutkal:
                summary["TUTKAL_kg"] += stok
            elif is_mdf:
                summary["MDF_m2"] += stok
            elif is_pvc:
                if renk:
                    summary["RENKLER"][renk] = stok
                else:
                    summary["RENKLER"][kod] = stok

        summary["MDF_m2"] = round(summary["MDF_m2"], 2)
        summary["TUTKAL_kg"] = round(summary["TUTKAL_kg"], 2)

        pvc_toplam_tum = sum(summary["RENKLER"].values())
        pvc_cesit = len(summary["RENKLER"])
        summary["RENKLER"] = {
            k: round(v, 2)
            for k, v in sorted(summary["RENKLER"].items())
            if v > 0
        }
        summary["PVC_toplam_m"] = round(pvc_toplam_tum, 2)
        summary["PVC_cesit"] = pvc_cesit

        mdf_detay = {}
        for p in products:
            tip = (p.get("TIP") or "").upper()
            kod = (p.get("URUN_KODU") or "").upper()
            adi = (p.get("URUN_ADI") or p.get("URUN_KODU") or "").strip()
            stok = _as_float(p.get("STOK_MIKTAR"))
            is_mdf = "MDF" in tip or (not tip and "MDF" in kod)
            if is_mdf:
                mdf_detay[adi] = round(stok, 2)

        summary["MDF_DETAY"] = mdf_detay

        # Ekranda direkt kullanmak için formatlı alanlar
        summary["MDF_m2_FMT"] = _fmt_tr_decimal(summary["MDF_m2"], 2)
        summary["TUTKAL_kg_FMT"] = _fmt_tr_decimal(summary["TUTKAL_kg"], 2)
        summary["PVC_toplam_m_FMT"] = _fmt_tr_decimal(summary["PVC_toplam_m"], 2)
        summary["RENKLER_FMT"] = {
            k: _fmt_tr_decimal(v, 2) for k, v in summary["RENKLER"].items()
        }
        summary["MDF_DETAY_FMT"] = {
            k: _fmt_tr_decimal(v, 2) for k, v in summary["MDF_DETAY"].items()
        }

        return summary

    def manual_entry(
        self,
        urun_kodu: str,
        miktar: float,
        is_giris: bool,
        aciklama: str = "",
        tarih: Optional[datetime] = None,
        kullanici: str = "",
        siparis_no: Optional[str] = None,
    ):
        tip = "GIRIS" if is_giris else "CIKIS"
        signed = abs(_as_float(miktar)) if is_giris else -abs(_as_float(miktar))
        self._change_stock(urun_kodu, signed, tip, aciklama, siparis_no, tarih, kullanici)

    def _change_stock(
        self,
        urun_kodu: str,
        miktar: float,
        islem_tip: str,
        aciklama: str = "",
        siparis_no: Optional[str] = None,
        tarih: Optional[datetime] = None,
        kullanici: str = "",
    ):
        conn = self.db.get_sql_conn()
        if not conn:
            raise RuntimeError("SQL Server bağlantısı yok")

        now = tarih if tarih else datetime.now()
        if siparis_no is not None:
            siparis_no = str(siparis_no).strip() or None
        cur = conn.cursor()
        try:
            # Sipariş bazlı otomatik düşümlerde mükerrer işlem varsa stok kartını da değiştirme.
            if siparis_no:
                try:
                    cur.execute("""
                        SELECT COUNT(*) FROM STOK_HAREKET
                        WHERE SIPARISNO = ? AND URUN_KODU = ? AND ISLEM_TIP = ?
                    """, (siparis_no, urun_kodu, islem_tip))
                    if cur.fetchone()[0] > 0:
                        logger.warning(
                            "Çift kayıt engellendi: SIPARISNO=%s URUN_KODU=%s ISLEM_TIP=%s",
                            siparis_no, urun_kodu, islem_tip
                        )
                        return
                except Exception as dup_err:
                    logger.warning("Çift kayıt kontrolü başarısız (devam ediliyor): %s", dup_err)

            cur.execute(
                "SELECT ID, STOK_MIKTAR, GIRIS_TOPLAM, CIKIS_TOPLAM FROM STOK_KART WHERE URUN_KODU = ?",
                (urun_kodu,),
            )
            row = cur.fetchone()
            if not row:
                cur.execute("""
                    INSERT INTO STOK_KART
                        (URUN_KODU, URUN_ADI, TIP, RENK, BIRIM,
                         STOK_MIKTAR, GIRIS_TOPLAM, CIKIS_TOPLAM,
                         KRITIK_SEVIYE, SON_GUNCELLEME)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (urun_kodu, urun_kodu, "", "", "", 0.0, 0.0, 0.0, 0.0, now))
                stok = 0.0
                giris_top = 0.0
                cikis_top = 0.0
            else:
                stok = _as_float(row[1])
                giris_top = _as_float(row[2])
                cikis_top = _as_float(row[3])

            miktar = _as_float(miktar)
            yeni_stok = stok + miktar

            if miktar >= 0:
                giris_top += miktar
            else:
                cikis_top += abs(miktar)

            cur.execute("""
                UPDATE STOK_KART
                SET STOK_MIKTAR = ?, GIRIS_TOPLAM = ?, CIKIS_TOPLAM = ?, SON_GUNCELLEME = ?
                WHERE URUN_KODU = ?
            """, (yeni_stok, giris_top, cikis_top, now, urun_kodu))

            try:
                cur.execute("""
                    SELECT COUNT(*) FROM INFORMATION_SCHEMA.COLUMNS
                    WHERE TABLE_NAME='STOK_HAREKET' AND COLUMN_NAME='KULLANICI'
                """)
                has_kul = cur.fetchone()[0] > 0
            except Exception:
                has_kul = False

            if has_kul:
                cur.execute("""
                    INSERT INTO STOK_HAREKET
                        (TARIH, URUN_KODU, MIKTAR, ISLEM_TIP, ACIKLAMA, SIPARISNO, KULLANICI)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                """, (now, urun_kodu, miktar, islem_tip, aciklama, siparis_no, kullanici or None))
            else:
                cur.execute("""
                    INSERT INTO STOK_HAREKET
                        (TARIH, URUN_KODU, MIKTAR, ISLEM_TIP, ACIKLAMA, SIPARISNO)
                    VALUES (?, ?, ?, ?, ?, ?)
                """, (now, urun_kodu, miktar, islem_tip, aciklama, siparis_no))

            conn.commit()
            logger.info("Stok güncellendi: %s  %+0.2f => %0.2f", urun_kodu, miktar, yeni_stok)
        finally:
            cur.close()

    def audit_legacy_consistency(self, sample_limit: int = 8) -> Dict[str, Any]:
        conn = self.db.get_sql_conn()
        if not conn:
            raise RuntimeError("SQL Server bağlantısı yok")

        limit = max(1, min(int(sample_limit or 8), 50))
        cur = conn.cursor()
        try:
            processed_without_history_count = _fetch_scalar(cur, """
                WITH hist AS (
                    SELECT CAST(SIPARISNO AS NVARCHAR(50)) AS SIPNO, COUNT(*) AS CNT
                    FROM STOK_HAREKET
                    WHERE ISLEM_TIP = 'CIKIS'
                      AND NULLIF(LTRIM(RTRIM(CAST(SIPARISNO AS NVARCHAR(50)))), '') IS NOT NULL
                    GROUP BY CAST(SIPARISNO AS NVARCHAR(50))
                )
                SELECT COUNT(*)
                FROM SIPARISLER s
                LEFT JOIN hist ON hist.SIPNO = CAST(s.SIPARISNO AS NVARCHAR(50))
                WHERE ISNULL(s.ONAY_ISLENDI, 0) = 1
                  AND ISNULL(hist.CNT, 0) = 0
                  AND s.ONAY IN ('ONAYLANDI', 'TAMAM')
            """)
            processed_without_history = _fetch_dicts(cur, f"""
                WITH hist AS (
                    SELECT CAST(SIPARISNO AS NVARCHAR(50)) AS SIPNO, COUNT(*) AS CNT
                    FROM STOK_HAREKET
                    WHERE ISLEM_TIP = 'CIKIS'
                      AND NULLIF(LTRIM(RTRIM(CAST(SIPARISNO AS NVARCHAR(50)))), '') IS NOT NULL
                    GROUP BY CAST(SIPARISNO AS NVARCHAR(50))
                )
                SELECT TOP {limit}
                    CAST(s.SIPARISNO AS NVARCHAR(50)) AS SIPARISNO,
                    ISNULL(s.MUSTERI, '') AS MUSTERI,
                    ISNULL(s.MODEL, '') AS MODEL,
                    ISNULL(s.TOPLAMM2, ISNULL(s.M2, 0)) AS TOPLAM_M2,
                    ISNULL(hist.CNT, 0) AS HAREKET_SAYISI
                FROM SIPARISLER s
                LEFT JOIN hist ON hist.SIPNO = CAST(s.SIPARISNO AS NVARCHAR(50))
                WHERE ISNULL(s.ONAY_ISLENDI, 0) = 1
                  AND ISNULL(hist.CNT, 0) = 0
                  AND s.ONAY IN ('ONAYLANDI', 'TAMAM')
                ORDER BY CAST(s.SIPARISNO AS NVARCHAR(50)) DESC
            """)

            history_without_processed_count = _fetch_scalar(cur, """
                WITH hist AS (
                    SELECT CAST(SIPARISNO AS NVARCHAR(50)) AS SIPNO, COUNT(*) AS CNT
                    FROM STOK_HAREKET
                    WHERE ISLEM_TIP = 'CIKIS'
                      AND NULLIF(LTRIM(RTRIM(CAST(SIPARISNO AS NVARCHAR(50)))), '') IS NOT NULL
                    GROUP BY CAST(SIPARISNO AS NVARCHAR(50))
                )
                SELECT COUNT(*)
                FROM SIPARISLER s
                INNER JOIN hist ON hist.SIPNO = CAST(s.SIPARISNO AS NVARCHAR(50))
                WHERE ISNULL(s.ONAY_ISLENDI, 0) = 0
                  AND s.ONAY IN ('ONAYLANDI', 'TAMAM')
            """)
            history_without_processed = _fetch_dicts(cur, f"""
                WITH hist AS (
                    SELECT CAST(SIPARISNO AS NVARCHAR(50)) AS SIPNO, COUNT(*) AS CNT, MAX(TARIH) AS SON_TARIH
                    FROM STOK_HAREKET
                    WHERE ISLEM_TIP = 'CIKIS'
                      AND NULLIF(LTRIM(RTRIM(CAST(SIPARISNO AS NVARCHAR(50)))), '') IS NOT NULL
                    GROUP BY CAST(SIPARISNO AS NVARCHAR(50))
                )
                SELECT TOP {limit}
                    CAST(s.SIPARISNO AS NVARCHAR(50)) AS SIPARISNO,
                    ISNULL(s.MUSTERI, '') AS MUSTERI,
                    ISNULL(s.MODEL, '') AS MODEL,
                    ISNULL(s.TOPLAMM2, ISNULL(s.M2, 0)) AS TOPLAM_M2,
                    ISNULL(hist.CNT, 0) AS HAREKET_SAYISI,
                    hist.SON_TARIH
                FROM SIPARISLER s
                INNER JOIN hist ON hist.SIPNO = CAST(s.SIPARISNO AS NVARCHAR(50))
                WHERE ISNULL(s.ONAY_ISLENDI, 0) = 0
                  AND s.ONAY IN ('ONAYLANDI', 'TAMAM')
                ORDER BY hist.SON_TARIH DESC, CAST(s.SIPARISNO AS NVARCHAR(50)) DESC
            """)

            duplicate_order_moves_count = _fetch_scalar(cur, """
                SELECT COUNT(*)
                FROM (
                    SELECT 1
                    FROM STOK_HAREKET
                    WHERE ISLEM_TIP = 'CIKIS'
                      AND NULLIF(LTRIM(RTRIM(CAST(SIPARISNO AS NVARCHAR(50)))), '') IS NOT NULL
                    GROUP BY CAST(SIPARISNO AS NVARCHAR(50)), URUN_KODU, ISLEM_TIP
                    HAVING COUNT(*) > 1
                ) q
            """)
            duplicate_order_moves = _fetch_dicts(cur, f"""
                SELECT TOP {limit}
                    CAST(SIPARISNO AS NVARCHAR(50)) AS SIPARISNO,
                    URUN_KODU,
                    COUNT(*) AS KAYIT_SAYISI,
                    SUM(ABS(ISNULL(MIKTAR, 0))) AS TOPLAM_MIKTAR,
                    MAX(TARIH) AS SON_TARIH
                FROM STOK_HAREKET
                WHERE ISLEM_TIP = 'CIKIS'
                  AND NULLIF(LTRIM(RTRIM(CAST(SIPARISNO AS NVARCHAR(50)))), '') IS NOT NULL
                GROUP BY CAST(SIPARISNO AS NVARCHAR(50)), URUN_KODU, ISLEM_TIP
                HAVING COUNT(*) > 1
                ORDER BY COUNT(*) DESC, MAX(TARIH) DESC
            """)

            stock_balance_mismatch_count = _fetch_scalar(cur, """
                SELECT COUNT(*)
                FROM STOK_KART
                WHERE ABS(
                    ISNULL(STOK_MIKTAR, 0) -
                    (ISNULL(GIRIS_TOPLAM, 0) - ISNULL(CIKIS_TOPLAM, 0))
                ) > 0.01
            """)
            stock_balance_mismatch = _fetch_dicts(cur, f"""
                SELECT TOP {limit}
                    URUN_KODU,
                    ISNULL(URUN_ADI, '') AS URUN_ADI,
                    ISNULL(STOK_MIKTAR, 0) AS STOK_MIKTAR,
                    ISNULL(GIRIS_TOPLAM, 0) AS GIRIS_TOPLAM,
                    ISNULL(CIKIS_TOPLAM, 0) AS CIKIS_TOPLAM,
                    ISNULL(GIRIS_TOPLAM, 0) - ISNULL(CIKIS_TOPLAM, 0) AS HESAPLANAN_STOK,
                    ISNULL(STOK_MIKTAR, 0) -
                    (ISNULL(GIRIS_TOPLAM, 0) - ISNULL(CIKIS_TOPLAM, 0)) AS FARK
                FROM STOK_KART
                WHERE ABS(
                    ISNULL(STOK_MIKTAR, 0) -
                    (ISNULL(GIRIS_TOPLAM, 0) - ISNULL(CIKIS_TOPLAM, 0))
                ) > 0.01
                ORDER BY ABS(
                    ISNULL(STOK_MIKTAR, 0) -
                    (ISNULL(GIRIS_TOPLAM, 0) - ISNULL(CIKIS_TOPLAM, 0))
                ) DESC, URUN_KODU
            """)

            unlogged_outflow_count = _fetch_scalar(cur, """
                WITH mov AS (
                    SELECT
                        URUN_KODU,
                        SUM(CASE WHEN ISLEM_TIP = 'CIKIS' THEN ABS(ISNULL(MIKTAR, 0)) ELSE 0 END) AS LOG_CIKIS
                    FROM STOK_HAREKET
                    GROUP BY URUN_KODU
                )
                SELECT COUNT(*)
                FROM STOK_KART k
                LEFT JOIN mov ON mov.URUN_KODU = k.URUN_KODU
                WHERE ISNULL(k.CIKIS_TOPLAM, 0) - ISNULL(mov.LOG_CIKIS, 0) > 0.01
            """)
            unlogged_outflow = _fetch_dicts(cur, f"""
                WITH mov AS (
                    SELECT
                        URUN_KODU,
                        SUM(CASE WHEN ISLEM_TIP = 'CIKIS' THEN ABS(ISNULL(MIKTAR, 0)) ELSE 0 END) AS LOG_CIKIS
                    FROM STOK_HAREKET
                    GROUP BY URUN_KODU
                )
                SELECT TOP {limit}
                    k.URUN_KODU,
                    ISNULL(k.URUN_ADI, '') AS URUN_ADI,
                    ISNULL(k.CIKIS_TOPLAM, 0) AS KART_CIKIS,
                    ISNULL(mov.LOG_CIKIS, 0) AS LOG_CIKIS,
                    ISNULL(k.CIKIS_TOPLAM, 0) - ISNULL(mov.LOG_CIKIS, 0) AS FARK
                FROM STOK_KART k
                LEFT JOIN mov ON mov.URUN_KODU = k.URUN_KODU
                WHERE ISNULL(k.CIKIS_TOPLAM, 0) - ISNULL(mov.LOG_CIKIS, 0) > 0.01
                ORDER BY ISNULL(k.CIKIS_TOPLAM, 0) - ISNULL(mov.LOG_CIKIS, 0) DESC, k.URUN_KODU
            """)

            return {
                "processed_without_history_count": processed_without_history_count,
                "processed_without_history": processed_without_history,
                "history_without_processed_count": history_without_processed_count,
                "history_without_processed": history_without_processed,
                "duplicate_order_moves_count": duplicate_order_moves_count,
                "duplicate_order_moves": duplicate_order_moves,
                "stock_balance_mismatch_count": stock_balance_mismatch_count,
                "stock_balance_mismatch": stock_balance_mismatch,
                "unlogged_outflow_count": unlogged_outflow_count,
                "unlogged_outflow": unlogged_outflow,
            }
        finally:
            cur.close()

    def apply_legacy_consistency_fixes(self) -> Dict[str, int]:
        conn = self.db.get_sql_conn()
        if not conn:
            raise RuntimeError("SQL Server bağlantısı yok")

        cur = conn.cursor()
        try:
            reset_processed_count = _fetch_scalar(cur, """
                WITH hist AS (
                    SELECT CAST(SIPARISNO AS NVARCHAR(50)) AS SIPNO, COUNT(*) AS CNT
                    FROM STOK_HAREKET
                    WHERE ISLEM_TIP = 'CIKIS'
                      AND NULLIF(LTRIM(RTRIM(CAST(SIPARISNO AS NVARCHAR(50)))), '') IS NOT NULL
                    GROUP BY CAST(SIPARISNO AS NVARCHAR(50))
                )
                SELECT COUNT(*)
                FROM SIPARISLER s
                LEFT JOIN hist ON hist.SIPNO = CAST(s.SIPARISNO AS NVARCHAR(50))
                WHERE ISNULL(s.ONAY_ISLENDI, 0) = 1
                  AND ISNULL(hist.CNT, 0) = 0
                  AND s.ONAY IN ('ONAYLANDI', 'TAMAM')
            """)
            if reset_processed_count:
                cur.execute("""
                    WITH hist AS (
                        SELECT CAST(SIPARISNO AS NVARCHAR(50)) AS SIPNO, COUNT(*) AS CNT
                        FROM STOK_HAREKET
                        WHERE ISLEM_TIP = 'CIKIS'
                          AND NULLIF(LTRIM(RTRIM(CAST(SIPARISNO AS NVARCHAR(50)))), '') IS NOT NULL
                        GROUP BY CAST(SIPARISNO AS NVARCHAR(50))
                    )
                    UPDATE s
                    SET ONAY_ISLENDI = 0
                    FROM SIPARISLER s
                    LEFT JOIN hist ON hist.SIPNO = CAST(s.SIPARISNO AS NVARCHAR(50))
                    WHERE ISNULL(s.ONAY_ISLENDI, 0) = 1
                      AND ISNULL(hist.CNT, 0) = 0
                      AND s.ONAY IN ('ONAYLANDI', 'TAMAM')
                """)

            mark_processed_count = _fetch_scalar(cur, """
                WITH hist AS (
                    SELECT CAST(SIPARISNO AS NVARCHAR(50)) AS SIPNO, COUNT(*) AS CNT
                    FROM STOK_HAREKET
                    WHERE ISLEM_TIP = 'CIKIS'
                      AND NULLIF(LTRIM(RTRIM(CAST(SIPARISNO AS NVARCHAR(50)))), '') IS NOT NULL
                    GROUP BY CAST(SIPARISNO AS NVARCHAR(50))
                )
                SELECT COUNT(*)
                FROM SIPARISLER s
                INNER JOIN hist ON hist.SIPNO = CAST(s.SIPARISNO AS NVARCHAR(50))
                WHERE ISNULL(s.ONAY_ISLENDI, 0) = 0
                  AND s.ONAY IN ('ONAYLANDI', 'TAMAM')
            """)
            if mark_processed_count:
                cur.execute("""
                    WITH hist AS (
                        SELECT CAST(SIPARISNO AS NVARCHAR(50)) AS SIPNO, COUNT(*) AS CNT
                        FROM STOK_HAREKET
                        WHERE ISLEM_TIP = 'CIKIS'
                          AND NULLIF(LTRIM(RTRIM(CAST(SIPARISNO AS NVARCHAR(50)))), '') IS NOT NULL
                        GROUP BY CAST(SIPARISNO AS NVARCHAR(50))
                    )
                    UPDATE s
                    SET ONAY_ISLENDI = 1
                    FROM SIPARISLER s
                    INNER JOIN hist ON hist.SIPNO = CAST(s.SIPARISNO AS NVARCHAR(50))
                    WHERE ISNULL(s.ONAY_ISLENDI, 0) = 0
                      AND s.ONAY IN ('ONAYLANDI', 'TAMAM')
                """)

            stock_balance_fixed_count = _fetch_scalar(cur, """
                SELECT COUNT(*)
                FROM STOK_KART
                WHERE ABS(
                    ISNULL(STOK_MIKTAR, 0) -
                    (ISNULL(GIRIS_TOPLAM, 0) - ISNULL(CIKIS_TOPLAM, 0))
                ) > 0.01
            """)
            if stock_balance_fixed_count:
                cur.execute("""
                    UPDATE STOK_KART
                    SET STOK_MIKTAR = ISNULL(GIRIS_TOPLAM, 0) - ISNULL(CIKIS_TOPLAM, 0),
                        SON_GUNCELLEME = GETDATE()
                    WHERE ABS(
                        ISNULL(STOK_MIKTAR, 0) -
                        (ISNULL(GIRIS_TOPLAM, 0) - ISNULL(CIKIS_TOPLAM, 0))
                    ) > 0.01
                """)

            conn.commit()
            return {
                "reset_processed_without_history": reset_processed_count,
                "mark_processed_from_history": mark_processed_count,
                "recalculated_stock_balance": stock_balance_fixed_count,
            }
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            raise
        finally:
            cur.close()

    def sync_renk_to_stok_kart(self) -> int:
        conn = self.db.get_sql_conn()
        if not conn:
            raise RuntimeError("SQL Server bağlantısı yok")

        cur = conn.cursor()
        eklenen = 0
        try:
            try:
                cur.execute("SELECT RENKADI FROM RENKLER ORDER BY RENKADI")
                renkler = [row[0] for row in cur.fetchall() if row[0]]
            except Exception as e:
                logger.warning("RENKLER tablosu okunamadı: %s", e)
                renkler = []

            if not renkler:
                logger.warning("RENKLER tablosu boş veya okunamadı.")
                return 0

            now = datetime.now()

            for renkadi in renkler:
                if not renkadi or not str(renkadi).strip():
                    continue

                renkadi = str(renkadi).strip()
                urun_kodu = renkadi[:50]

                cur.execute(
                    "SELECT ID FROM STOK_KART WHERE URUN_KODU = ?",
                    (urun_kodu,)
                )
                if cur.fetchone():
                    continue

                radi = renkadi.upper()
                if any(k in radi for k in ("HG ", "HG-", "RSM", "SOFT", "ULTRA")):
                    tip = "PVC"
                    birim = "m"
                elif "MDF" in radi:
                    tip = "MDF"
                    birim = "m2"
                elif "TUTKAL" in radi or "YAPIŞTIRICI" in radi:
                    tip = "TUTKAL"
                    birim = "kg"
                else:
                    tip = "PVC"
                    birim = "m"

                cur.execute("""
                    INSERT INTO STOK_KART
                        (URUN_KODU, URUN_ADI, TIP, RENK, BIRIM,
                         STOK_MIKTAR, GIRIS_TOPLAM, CIKIS_TOPLAM,
                         KRITIK_SEVIYE, SON_GUNCELLEME)
                    VALUES (?, ?, ?, ?, ?, 0, 0, 0, 0, ?)
                """, (urun_kodu, renkadi, tip, renkadi, birim, now))
                eklenen += 1

            conn.commit()
            logger.info("sync_renk_to_stok_kart: %d yeni kayıt eklendi.", eklenen)
            return eklenen

        except Exception:
            logger.exception("sync_renk_to_stok_kart hatası")
            try:
                conn.rollback()
            except Exception:
                pass
            raise
        finally:
            cur.close()
