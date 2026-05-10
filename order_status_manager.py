# core/order_status_manager.py

import logging
from typing import Any, Dict, List, Tuple

from constants import STAGE_ORDER
from utils import to_float_local as _to_float_local

logger = logging.getLogger(__name__)

MDF_URUN_KODU = "MDF"
TUTKAL_URUN_KODU = "TUTKAL"

# 1 m² iş için gerekli miktarlar
MDF_KATSAYI = 1.25
TUTKAL_KG_PER_M2 = 0.250
PVC_M_PER_M2 = 2.00

_STAGE_INDEX = {s: i for i, s in enumerate(STAGE_ORDER)}


def get_stage_index(stage_name: str) -> int:
    return _STAGE_INDEX.get(str(stage_name or "").upper(), -1)


def is_valid_next_stage(current: str, next_stage: str) -> bool:
    ci = get_stage_index(current)
    ni = get_stage_index(next_stage)
    return ci >= 0 and ni == ci + 1


class OrderStatusManager:
    def __init__(self, db_manager, stock_manager=None):
        self.db = db_manager
        self.stock_manager = stock_manager
        self._ensure_onay_islendi_column()

    # ---------------------------------------------------------
    # yardımcılar
    # ---------------------------------------------------------
    def _is_approved_status(self, value: Any) -> bool:
        text = str(value or "").strip().upper()
        return text in {"ONAYLANDI", "TAMAM", "ONAY", "1", "EVET"} or text.startswith("TAMAM")

    def _normalize_toplam_m2(self, siparis_no: str, raw_m2: float) -> float:
        """
        TOPLAMM2 için güvenlik katmanı.
        - <= 0 ise geçersiz
        - 1000..100000 arası ise x100 şişmiş kabul edilip /100 düzeltilir
        - 100000 üstü anormal kabul edilip reddedilir
        """
        m2 = _to_float_local(raw_m2, 0.0)

        if m2 <= 0:
            return 0.0

        # ör: 2280 -> 22.80
        if 1000 < m2 <= 100000:
            fixed = round(m2 / 100.0, 4)
            logger.warning(
                "TOPLAMM2 x100 normalize edildi: sipariş=%s raw=%s -> %s",
                siparis_no, m2, fixed
            )
            return fixed

        # ör: 5.7e16 gibi saçmalıklar
        if m2 > 100000:
            logger.error(
                "TOPLAMM2 anormal büyük: sipariş=%s raw=%s",
                siparis_no, m2
            )
            return 0.0

        return round(m2, 4)

    def _get_order_header_info(self, siparis_no: str) -> Dict[str, Any]:
        conn = self.db.get_sql_conn()
        cur = conn.cursor()
        try:
            cur.execute(
                """
                SELECT TOP 1
                    SIPARISNO,
                    MUSTERI,
                    MODEL,
                    RENK,
                    RENK2,
                    TOPLAMM2,
                    M2,
                    ADET,
                    ONAY,
                    ONAY_DT,
                    BASKI,
                    KESIM_Tarih,
                    ETIKETTARIH_Tarih,
                    TUTKAL_Tarih,
                    MEMBRAN_Tarih,
                    PAKETLEME_Tarih,
                    SEVKTARIHI_Tarih
                FROM SIPARISLER
                WHERE SIPARISNO = ?
                """,
                (siparis_no,),
            )
            row = cur.fetchone()
            if not row:
                return {}

            cols = [c[0].upper() for c in cur.description]
            return dict(zip(cols, row))
        finally:
            cur.close()

    def _get_toplam_m2_from_header(self, siparis_no: str) -> float:
        d = self._get_order_header_info(siparis_no)
        if not d:
            return 0.0

        toplam_m2 = _to_float_local(d.get("TOPLAMM2"), 0.0)
        if toplam_m2 <= 0:
            toplam_m2 = _to_float_local(d.get("M2"), 0.0)

        return self._normalize_toplam_m2(siparis_no, toplam_m2)

    def _get_pvc_stock_code_from_header(self, siparis_no: str) -> str:
        d = self._get_order_header_info(siparis_no)
        if not d:
            return ""

        renk = str(d.get("RENK") or "").strip()
        if renk:
            return renk

        renk2 = str(d.get("RENK2") or "").strip()
        return renk2

    # ---------------------------------------------------------
    # kolon / trigger
    # ---------------------------------------------------------
    def _ensure_onay_islendi_column(self) -> None:
        cur = None
        try:
            conn = self.db.get_sql_conn()
            cur = conn.cursor()

            cur.execute(
                """
                IF NOT EXISTS (
                    SELECT 1 FROM INFORMATION_SCHEMA.COLUMNS
                    WHERE TABLE_NAME = 'SIPARISLER' AND COLUMN_NAME = 'ONAY_ISLENDI'
                )
                ALTER TABLE SIPARISLER ADD ONAY_ISLENDI BIT DEFAULT 0
                """
            )
            conn.commit()

            try:
                cur.execute(
                    "SELECT OBJECT_DEFINITION(OBJECT_ID('TRG_SIPARIS_ONAY_QUEUE'))"
                )
                row = cur.fetchone()
                needs_update = (
                    not row
                    or not row[0]
                    or "ISNULL(i.ONAY, 0) = 1" in row[0]
                    or "ONAY_ISLENDI" not in (row[0] or "")
                    or "TAMAM" not in (row[0] or "")
                )
                if needs_update:
                    cur.execute(
                        """
                        ALTER TRIGGER dbo.TRG_SIPARIS_ONAY_QUEUE
                        ON dbo.SIPARISLER
                        AFTER INSERT, UPDATE
                        AS
                        BEGIN
                            SET NOCOUNT ON;
                            IF TRIGGER_NESTLEVEL() > 1 RETURN;
                            IF OBJECT_ID('dbo.PRODUCTION_QUEUE', 'U') IS NULL RETURN;

                            INSERT INTO dbo.PRODUCTION_QUEUE
                            (
                                SIPARISNO, STAGE_CODE, PRIORITY_NO,
                                MUSTERI, MODEL, RENK, M2, ADET, SOURCE_DATE
                            )
                            SELECT
                                i.SIPARISNO, 'KESIM', 1,
                                i.MUSTERI, i.MODEL, i.RENK, i.M2, i.ADET, GETDATE()
                            FROM inserted i
                            LEFT JOIN dbo.PRODUCTION_QUEUE q
                                ON q.SIPARISNO = i.SIPARISNO
                               AND q.STAGE_CODE = 'KESIM'
                            WHERE i.ONAY IN ('ONAYLANDI', 'TAMAM')
                              AND q.QUEUE_ID IS NULL
                              AND ISNULL(i.ONAY_ISLENDI, 0) = 0;
                        END
                        """
                    )
                    conn.commit()
                    logger.info("TRG_SIPARIS_ONAY_QUEUE trigger otomatik düzeltildi.")
            except Exception as trg_err:
                logger.warning("Trigger düzeltme atlandı: %s", trg_err)

        except Exception as e:
            logger.warning("ONAY_ISLENDI kolon kontrolü başarısız: %s", e)
        finally:
            if cur is not None:
                try:
                    cur.close()
                except Exception:
                    pass

    # ---------------------------------------------------------
    # ana işlem
    # ---------------------------------------------------------
    def process_on_approval(self, siparis_no: str) -> Dict[str, Any]:
        result: Dict[str, Any] = {
            "success": False,
            "already_done": False,
            "stages_set": [],
            "stock_deducted": [],
            "errors": [],
        }

        if not siparis_no:
            result["errors"].append("Sipariş numarası boş olamaz.")
            return result

        try:
            if self._is_already_processed(siparis_no):
                logger.info("process_on_approval: zaten işlenmiş, atlandı (%s)", siparis_no)
                result["already_done"] = True
                result["success"] = True
                return result

            if self.stock_manager:
                deductions, stok_errors = self._deduct_all_stocks_from_header(siparis_no)
                result["stock_deducted"].extend(deductions)
                result["errors"].extend(stok_errors)

                if stok_errors:
                    logger.warning(
                        "Stok düşümü başarısız, işlenmiş işaretlenmedi: %s | %s",
                        siparis_no,
                        stok_errors,
                    )
                    return result

            self._mark_processed(siparis_no)

            result["success"] = True
            logger.info("process_on_approval OK: sipariş=%s | stok=%s", siparis_no, result["stock_deducted"])
        except Exception as e:
            msg = f"process_on_approval beklenmedik hata ({siparis_no}): {e}"
            logger.exception(msg)
            result["errors"].append(msg)

        return result

    def _is_already_processed(self, siparis_no: str) -> bool:
        conn = self.db.get_sql_conn()
        cur = conn.cursor()
        try:
            cur.execute(
                "SELECT ONAY_ISLENDI FROM SIPARISLER WHERE SIPARISNO = ?",
                (siparis_no,),
            )
            row = cur.fetchone()
            return bool(row and row[0])
        except Exception:
            return False
        finally:
            cur.close()

    def _stok_dusuldu_mu(self, siparis_no: str) -> bool:
        cur = None
        try:
            conn = self.db.get_sql_conn()
            cur = conn.cursor()
            # Tablo var mı kontrol et
            cur.execute(
                "SELECT COUNT(*) FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_NAME = 'STOK_HAREKET'"
            )
            tablo_row = cur.fetchone()
            if not tablo_row or not tablo_row[0]:
                return True  # Tablo yoksa stok kontrolü atla
            cur.execute(
                "SELECT COUNT(*) FROM STOK_HAREKET WHERE SIPARISNO = ? AND ISLEM_TIP = 'CIKIS'",
                (siparis_no,),
            )
            row = cur.fetchone()
            return bool(row and row[0] > 0)
        except Exception:
            return True  # Hata durumunda engelleme
        finally:
            if cur is not None:
                try:
                    cur.close()
                except Exception:
                    pass

    def _reset_processed(self, siparis_no: str) -> None:
        logger.warning("_reset_processed çağrıldı ama devre dışı: %s", siparis_no)

    def _mark_processed(self, siparis_no: str) -> None:
        conn = self.db.get_sql_conn()
        cur = conn.cursor()
        try:
            try:
                cur.execute(
                    """
                    IF NOT EXISTS (
                        SELECT 1 FROM dbo.PRODUCTION_QUEUE
                        WHERE SIPARISNO = ? AND STAGE_CODE = 'KESIM'
                    )
                    BEGIN
                        INSERT INTO dbo.PRODUCTION_QUEUE
                            (SIPARISNO, STAGE_CODE, PRIORITY_NO, MUSTERI, MODEL, RENK, M2, ADET, SOURCE_DATE)
                        SELECT TOP 1
                            SIPARISNO, 'KESIM', 1, MUSTERI, MODEL, RENK,
                            ISNULL(TOPLAMM2, M2), ISNULL(ADET, 1), GETDATE()
                        FROM SIPARISLER WHERE SIPARISNO = ?
                    END
                    """,
                    (siparis_no, siparis_no),
                )
            except Exception:
                pass

            cur.execute(
                "UPDATE SIPARISLER SET ONAY_ISLENDI = 1 WHERE SIPARISNO = ?",
                (siparis_no,),
            )
            conn.commit()
        except Exception as e:
            logger.warning("_mark_processed hatası (%s): %s", siparis_no, e)
        finally:
            try:
                cur.close()
            except Exception:
                pass

    # ---------------------------------------------------------
    # geriye uyumluluk
    # ---------------------------------------------------------
    def _get_detay(self, siparis_no: str) -> List[Dict[str, Any]]:
        """
        Eski kodlar çağırıyorsa boş dönmesin diye tutuldu.
        Artık stok hesabında SIPAYRINTI kullanılmıyor.
        """
        conn = self.db.get_sql_conn()
        cur = conn.cursor()
        try:
            cur.execute(
                "SELECT MODEL, RENK, BOY, EN, ADET, M2 FROM SIPAYRINTI WHERE SIPARISNO = ?",
                (siparis_no,),
            )
            rows = cur.fetchall()
        finally:
            cur.close()

        detay: List[Dict[str, Any]] = []
        for row in rows:
            detay.append(
                {
                    "MODEL": str(row[0] or "").strip(),
                    "RENK": str(row[1] or "").strip(),
                    "BOY": _to_float_local(row[2], 0.0),
                    "EN": _to_float_local(row[3], 0.0),
                    "ADET": int(_to_float_local(row[4], 0.0)),
                    "M2": _to_float_local(row[5], 0.0),
                }
            )
        return detay

    # ---------------------------------------------------------
    # stok düşümü
    # ---------------------------------------------------------
    def _deduct_all_stocks_from_header(self, siparis_no: str) -> Tuple[List[Tuple[str, float]], List[str]]:
        deducted: List[Tuple[str, float]] = []
        errors: List[str] = []

        aciklama = f"Sipariş onayı – {siparis_no}"
        toplam_m2 = self._get_toplam_m2_from_header(siparis_no)
        pvc_kodu = self._get_pvc_stock_code_from_header(siparis_no)

        def safe_entry(urun_kodu: str, miktar: float, tip_label: str) -> None:
            try:
                self.stock_manager.manual_entry(
                    urun_kodu,
                    miktar,
                    is_giris=False,
                    aciklama=aciklama,
                    siparis_no=siparis_no,
                )
                deducted.append((urun_kodu, miktar))
            except Exception as e:
                err_str = str(e)
                if "duplicate" in err_str.lower() or "23000" in err_str or "unique" in err_str.lower():
                    logger.warning(
                        "Stok zaten düşülmüş (duplicate key), atlandı: %s / sipariş=%s",
                        urun_kodu,
                        siparis_no,
                    )
                    deducted.append((urun_kodu, miktar))
                else:
                    errors.append(f"{tip_label} stok hatası: {e}")

        if toplam_m2 <= 0:
            errors.append(f"TOPLAMM2 geçersiz: {siparis_no}")
            logger.error("TOPLAMM2 geçersiz, stok düşülmedi: %s", siparis_no)
            return deducted, errors

        safe_entry(MDF_URUN_KODU, round(toplam_m2 * MDF_KATSAYI, 4), "MDF")
        safe_entry(TUTKAL_URUN_KODU, round(toplam_m2 * TUTKAL_KG_PER_M2, 4), "TUTKAL")

        if pvc_kodu:
            safe_entry(pvc_kodu, round(toplam_m2 * PVC_M_PER_M2, 4), f"PVC ({pvc_kodu})")
        else:
            logger.warning("PVC renk kodu bulunamadı: %s", siparis_no)

        return deducted, errors

    # ---------------------------------------------------------
    # aşama sırası
    # ---------------------------------------------------------
    def _is_basilmicak(self, siparis_no: str) -> bool:
        cur = None
        try:
            conn = self.db.get_sql_conn()
            cur = conn.cursor()
            cur.execute("SELECT BASKI FROM SIPARISLER WHERE SIPARISNO=?", (siparis_no,))
            row = cur.fetchone()
            if row and row[0]:
                return str(row[0]).strip().upper() == "BASILMICAK"
        except Exception as e:
            logger.debug("_is_basilmicak hatası (%s): %s", siparis_no, e)
        finally:
            if cur is not None:
                try:
                    cur.close()
                except Exception:
                    pass
        return False

    def onceki_asama_dolu_mu(self, siparis_no: str, hedef_asama: str) -> dict:
        _basilmicak = self._is_basilmicak(siparis_no)
        ASAMA_KOLONLARI = {
            "ONAY": ("ONAY_DT", None),
            "KESIM": ("KESIM_Tarih", "ONAY_DT"),
            "ETIKET": ("ETIKETTARIH_Tarih", "KESIM_Tarih"),
            "TUTKAL": ("TUTKAL_Tarih", "ETIKETTARIH_Tarih"),
            "MEMBRAN": ("MEMBRAN_Tarih", "TUTKAL_Tarih"),
            "PAKETLEME": ("PAKETLEME_Tarih", "ETIKETTARIH_Tarih" if _basilmicak else "MEMBRAN_Tarih"),
            "SEVK": ("SEVKTARIHI_Tarih", "PAKETLEME_Tarih"),
        }
        ASAMA_ADI = {
            "ONAY_DT": "Onay",
            "KESIM_Tarih": "CNC Kesim",
            "ETIKETTARIH_Tarih": "Etiket/Palet",
            "TUTKAL_Tarih": "Tutkal/Palet Gönder",
            "MEMBRAN_Tarih": "Membran",
            "PAKETLEME_Tarih": "Paketleme",
            "SEVKTARIHI_Tarih": "Sevk",
        }

        hedef = str(hedef_asama or "").upper()
        if hedef not in ASAMA_KOLONLARI:
            return {"ok": True}

        _, onceki_kolon = ASAMA_KOLONLARI[hedef]
        if onceki_kolon is None:
            return {"ok": True}

        cur = None
        try:
            conn = self.db.get_sql_conn()
            cur = conn.cursor()
            if onceki_kolon == "ONAY_DT":
                cur.execute(
                    """
                    SELECT ONAY_DT, ONAYTARIHI, ONAY
                    FROM SIPARISLER
                    WHERE SIPARISNO = ?
                    """,
                    (siparis_no,),
                )
            else:
                # Savunma: onceki_kolon yalnızca ASAMA_KOLONLARI'ndaki bilinen kolon adlarından gelebilir.
                # Yine de allowlist kontrolü yapılır.
                _known_cols = {v for pair in ASAMA_KOLONLARI.values() for v in pair if v}
                if onceki_kolon not in _known_cols:
                    return {"ok": False, "eksik": onceki_kolon, "mesaj": f"Geçersiz kolon adı: {onceki_kolon}"}
                cur.execute(f"SELECT {onceki_kolon} FROM SIPARISLER WHERE SIPARISNO = ?", (siparis_no,))
            row = cur.fetchone()

            if not row:
                return {"ok": False, "eksik": onceki_kolon, "mesaj": f"Sipariş bulunamadı: {siparis_no}"}

            eksik_onceki = row[0] is None
            if onceki_kolon == "ONAY_DT":
                onaytarihi_text = row[1] if len(row) > 1 else None
                onay_value = row[2] if len(row) > 2 else None
                eksik_onceki = (
                    row[0] is None
                    and not str(onaytarihi_text or "").strip()
                    and not self._is_approved_status(onay_value)
                )

            if eksik_onceki:
                ad = ASAMA_ADI.get(onceki_kolon, onceki_kolon)
                return {
                    "ok": False,
                    "eksik": onceki_kolon,
                    "mesaj": (
                        f"⚠ Önceki aşama tamamlanmamış!\n\n"
                        f"Sipariş #{siparis_no} için önce:\n"
                        f"  → {ad} aşaması tamamlanmalı\n\n"
                        f"Lütfen önce o bölümde okutun."
                    ),
                }
            return {"ok": True}
        except Exception as e:
            logger.warning("onceki_asama_dolu_mu hatası (%s): %s", siparis_no, e)
            return {"ok": True}
        finally:
            if cur is not None:
                try:
                    cur.close()
                except Exception:
                    pass
