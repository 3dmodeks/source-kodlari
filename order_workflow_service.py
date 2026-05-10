from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List, Optional

from core.order_status_manager import (
    MDF_KATSAYI,
    MDF_URUN_KODU,
    PVC_M_PER_M2,
    TUTKAL_KG_PER_M2,
    TUTKAL_URUN_KODU,
    OrderStatusManager,
)
from core.stock_manager import StockManager
from utils import to_float_local as _to_float_local, fmt_qty as _fmt_qty

logger = logging.getLogger(__name__)


def _to_int_local(val: Any, default: int = 0) -> int:
    try:
        if val is None:
            return default
        if isinstance(val, bool):
            return int(val)
        if isinstance(val, int):
            return val
        if isinstance(val, float):
            return int(round(val))
        text = str(val).strip()
        if not text:
            return default
        return int(round(_to_float_local(text, float(default))))
    except Exception:
        return default


class OrderWorkflowError(RuntimeError):
    pass


@dataclass
class InsufficientStockError(OrderWorkflowError):
    siparis_no: str
    musteri: str
    grouped_items: List[Dict[str, Any]]

    def __str__(self) -> str:
        lines = [
            "Sipariş onaylanmadı.",
            "",
            f"Sipariş No: {self.siparis_no}",
            f"Müşteri: {self.musteri}",
            "",
            "Eksik stoklar:",
        ]
        for item in self.grouped_items:
            kod = str(item.get("urun_kodu") or "").strip()
            gosterim = str(item.get("gosterim_adi") or kod).strip() or kod
            gerekli = item.get("gerekli", 0)
            mevcut = item.get("mevcut", 0)
            lines.append(
                f"- {gosterim} | gerekli: {_fmt_qty(gerekli)} | mevcut: {_fmt_qty(mevcut)}"
            )
        lines.extend(["", "Stok eklemek / güncellemek istiyor musunuz?"])
        return "\n".join(lines)


def _fmt_text_dt(dt: datetime) -> str:
    return dt.strftime("%d.%m.%Y %H:%M")


def _fmt_date_only_dt(dt: datetime) -> str:
    return dt.strftime("%d.%m.%Y")


def _already_delivered_message(siparis_no: str, sevk_tarih: Optional[datetime], teslimat: str) -> str:
    teslimat_text = str(teslimat or "TESLİM").strip().upper()
    if sevk_tarih:
        return f"Bu sipariş {_fmt_date_only_dt(sevk_tarih)} tarihinde {teslimat_text} şeklinde zaten teslim edilmiştir."
    return f"Bu sipariş {teslimat_text} şeklinde zaten teslim edilmiştir."


class OrderWorkflowService:
    def __init__(self, db_manager):
        self.db = db_manager
        self.stock_manager = StockManager(db_manager)
        self.order_status_mgr = OrderStatusManager(db_manager, stock_manager=self.stock_manager)
        self.enforce_shortage = False
        try:
            from config import Config
            self.enforce_shortage = bool(getattr(Config, "ENFORCE_STOCK_SHORTAGE", False))
        except Exception:
            self.enforce_shortage = False

    def _conn(self):
        return self.db.get_sql_conn()

    @staticmethod
    def _sql_stage_datetime_expr(datetime_col: str, text_col: str) -> str:
        raw_text = (
            f"NULLIF(LTRIM(RTRIM(CAST(ISNULL({text_col}, '') AS NVARCHAR(255)))), '')"
        )
        parsed_text = (
            "COALESCE("
            f"TRY_CONVERT(DATETIME, {raw_text}, 104), "
            f"TRY_CONVERT(DATETIME, {raw_text}, 120), "
            f"TRY_CONVERT(DATETIME, {raw_text}, 121), "
            f"TRY_CONVERT(DATETIME, {raw_text}, 126), "
            f"TRY_CONVERT(DATETIME, {raw_text})"
            ")"
        )
        return (
            "COALESCE("
            f"CASE WHEN TRY_CONVERT(DATE, {datetime_col}) = '1900-01-01' THEN NULL ELSE {datetime_col} END, "
            f"CASE WHEN TRY_CONVERT(DATE, {parsed_text}) = '1900-01-01' THEN NULL ELSE {parsed_text} END"
            ")"
        )

    def _get_order_row(self, siparis_no: str) -> Optional[Dict[str, Any]]:
        conn = self._conn()
        cur = conn.cursor()
        try:
            onay_expr = self._sql_stage_datetime_expr("ONAY_DT", "ONAYTARIHI")
            kesim_expr = self._sql_stage_datetime_expr("KESIM_Tarih", "KESIM")
            etiket_expr = self._sql_stage_datetime_expr("ETIKETTARIH_Tarih", "ETIKETTARIH")
            tutkal_expr = self._sql_stage_datetime_expr("TUTKAL_Tarih", "TUTKAL")
            membran_expr = self._sql_stage_datetime_expr("MEMBRAN_Tarih", "MEMBRAN")
            paket_expr = self._sql_stage_datetime_expr("PAKETLEME_Tarih", "PAKETLEME")
            sevk_expr = self._sql_stage_datetime_expr("SEVKTARIHI_Tarih", "SEVKTARIHI")
            cur.execute(f"""
                SELECT *,
                    {onay_expr} AS ONAY_NORMALIZE,
                    {kesim_expr} AS KESIM_NORMALIZE,
                    {etiket_expr} AS ETIKETTARIH_NORMALIZE,
                    {tutkal_expr} AS TUTKAL_NORMALIZE,
                    {membran_expr} AS MEMBRAN_NORMALIZE,
                    {paket_expr} AS PAKETLEME_NORMALIZE,
                    {sevk_expr} AS SEVK_NORMALIZE
                FROM SIPARISLER WHERE SIPARISNO = ?
            """, (siparis_no,))
            row = cur.fetchone()
            if not row:
                return None
            cols = [c[0].upper() for c in cur.description]
            d = dict(zip(cols, row))
            for base_key, normalized_key in (
                ("ONAY_DT", "ONAY_NORMALIZE"),
                ("KESIM_TARIH", "KESIM_NORMALIZE"),
                ("ETIKETTARIH_TARIH", "ETIKETTARIH_NORMALIZE"),
                ("TUTKAL_TARIH", "TUTKAL_NORMALIZE"),
                ("MEMBRAN_TARIH", "MEMBRAN_NORMALIZE"),
                ("PAKETLEME_TARIH", "PAKETLEME_NORMALIZE"),
                ("SEVKTARIHI_TARIH", "SEVK_NORMALIZE"),
            ):
                if not d.get(base_key):
                    d[base_key] = d.get(normalized_key)
            return d
        finally:
            cur.close()

    def _coerce_datetime(self, value: Any) -> Optional[datetime]:
        if value is None:
            return None
        if isinstance(value, datetime):
            return None if (value.year, value.month, value.day) == (1900, 1, 1) else value
        if hasattr(value, "year") and hasattr(value, "month") and hasattr(value, "day"):
            try:
                dt = datetime(value.year, value.month, value.day)
                return None if (dt.year, dt.month, dt.day) == (1900, 1, 1) else dt
            except Exception:
                return None

        text = str(value).strip()
        if not text:
            return None

        for fmt in (
            "%d.%m.%Y %H:%M:%S",
            "%d.%m.%Y %H:%M",
            "%d.%m.%Y",
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%d %H:%M",
            "%Y-%m-%d",
        ):
            try:
                dt = datetime.strptime(text, fmt)
                return None if (dt.year, dt.month, dt.day) == (1900, 1, 1) else dt
            except ValueError:
                continue
        return None

    def _is_approved_status(self, value: Any) -> bool:
        text = str(value or "").strip().upper()
        return text in {"ONAYLANDI", "TAMAM", "ONAY", "1", "EVET"} or text.startswith("TAMAM")

    def _stage_datetime(self, order: Dict[str, Any], *keys: str) -> Optional[datetime]:
        for key in keys:
            for candidate in (key, key.upper(), key.lower(), key.title()):
                value = order.get(candidate)
                dt = self._coerce_datetime(value)
                if dt is not None:
                    return dt
        return None

    def _resolve_approval_datetime(self, order: Dict[str, Any]) -> Optional[datetime]:
        onay_tarih = self._stage_datetime(order, "ONAY_NORMALIZE", "ONAY_DT", "ONAYTARIHI")
        if onay_tarih is not None:
            return onay_tarih
        if not self._is_approved_status(order.get("ONAY")):
            return None
        return self._stage_datetime(
            order,
            "SIPARISTARIHI_Tarih",
            "SIPARISTARIHI",
            "KESIM_NORMALIZE",
            "ETIKETTARIH_NORMALIZE",
            "TUTKAL_NORMALIZE",
            "MEMBRAN_NORMALIZE",
            "PAKETLEME_NORMALIZE",
            "SEVK_NORMALIZE",
        )

    def _normalize_toplam_m2(self, siparis_no: str, raw_m2: float) -> float:
        m2 = _to_float_local(raw_m2, 0.0)

        if m2 <= 0:
            return 0.0

        if 1000 < m2 <= 100000:
            fixed = round(m2 / 100.0, 4)
            logger.warning(
                "TOPLAMM2 x100 normalize edildi: sipariş=%s raw=%s -> %s",
                siparis_no, m2, fixed
            )
            return fixed

        if m2 > 100000:
            logger.error("TOPLAMM2 anormal büyük: sipariş=%s raw=%s", siparis_no, m2)
            return 0.0

        return round(m2, 4)

    def _get_order_toplam_m2(self, siparis_no: str) -> float:
        order = self._get_order_row(siparis_no)
        if not order:
            return 0.0

        toplam_m2 = _to_float_local(order.get("TOPLAMM2"), 0.0)
        if toplam_m2 <= 0:
            toplam_m2 = _to_float_local(order.get("M2"), 0.0)

        return self._normalize_toplam_m2(siparis_no, toplam_m2)

    def _get_order_pvc_kodu(self, siparis_no: str) -> str:
        order = self._get_order_row(siparis_no)
        if not order:
            return ""

        renk = str(order.get("RENK") or "").strip()
        if renk:
            return renk

        renk2 = str(order.get("RENK2") or "").strip()
        return renk2

    def _required_stock_items(self, siparis_no: str) -> List[Dict[str, Any]]:
        toplam_m2 = self._get_order_toplam_m2(siparis_no)
        pvc_kodu = self._get_order_pvc_kodu(siparis_no)

        req: List[Dict[str, Any]] = []
        if toplam_m2 <= 0:
            return req

        req.append({
            "urun_kodu": MDF_URUN_KODU,
            "gosterim_adi": "MDF",
            "gerekli": round(toplam_m2 * MDF_KATSAYI, 4),
        })
        req.append({
            "urun_kodu": TUTKAL_URUN_KODU,
            "gosterim_adi": "TUTKAL",
            "gerekli": round(toplam_m2 * TUTKAL_KG_PER_M2, 4),
        })

        if pvc_kodu:
            req.append({
                "urun_kodu": pvc_kodu,
                "gosterim_adi": pvc_kodu,
                "gerekli": round(toplam_m2 * PVC_M_PER_M2, 4),
            })

        return req

    def _get_stock_map(self) -> Dict[str, float]:
        try:
            products = self.stock_manager.list_products()
        except Exception as exc:
            logger.warning("Stok kartı okunamadı: %s", exc)
            return {}

        stock: Dict[str, float] = {}
        for p in products:
            kod = str(p.get("URUN_KODU") or "").strip()
            if not kod:
                continue

            raw_val = p.get("STOK_MIKTAR_RAW", p.get("STOK_MIKTAR"))
            stock[kod] = _to_float_local(raw_val, 0.0)

        return stock

    def _check_shortages(self, siparis_no: str, musteri: str) -> None:
        needs = self._required_stock_items(siparis_no)
        if not needs:
            return

        stock = self._get_stock_map()
        if not stock:
            return

        grouped: List[Dict[str, Any]] = []
        any_real_match = False

        for item in needs:
            kod = str(item.get("urun_kodu") or "").strip()
            gosterim_adi = str(item.get("gosterim_adi") or kod).strip() or kod
            gerekli = round(_to_float_local(item.get("gerekli"), 0.0), 4)
            mevcut = round(_to_float_local(stock.get(kod), 0.0), 4)

            if kod in stock:
                any_real_match = True

            if mevcut + 1e-9 < gerekli:
                grouped.append({
                    "urun_kodu": kod,
                    "gosterim_adi": gosterim_adi,
                    "gerekli": round(gerekli, 2),
                    "mevcut": round(mevcut, 2),
                    "eksik": round(max(0.0, gerekli - mevcut), 2),
                })

        if grouped and (self.enforce_shortage or any_real_match):
            raise InsufficientStockError(
                siparis_no=siparis_no,
                musteri=musteri,
                grouped_items=grouped,
            )

    def _insert_log(self, siparis_no: str, asama: str, islem: str, kullanici: str = "", aciklama: str = "") -> None:
        conn = self._conn()
        cur = conn.cursor()
        try:
            cur.execute(
                """
                IF OBJECT_ID('SIPARIS_LOG', 'U') IS NOT NULL
                INSERT INTO SIPARIS_LOG (SIPARISNO, ASAMA, ISLEM, KULLANICI, TARIH, ACIKLAMA)
                VALUES (?, ?, ?, ?, GETDATE(), ?)
                """,
                (siparis_no, asama, islem, kullanici or None, aciklama or None),
            )
            conn.commit()
        except Exception as exc:
            logger.debug("SIPARIS_LOG yazılamadı (%s/%s): %s", siparis_no, asama, exc)
            try:
                conn.rollback()
            except Exception:
                pass
        finally:
            cur.close()

    def _normalize_delivery_type(self, value: Any, fallback: str = "FABRİKA TESLİM") -> str:
        text = str(value or "").strip().upper().replace("İ", "I")
        if not text:
            return fallback
        if "KARGO" in text:
            return "KARGO"
        if "FAB" in text:
            return "FABRİKA TESLİM"
        return fallback

    def _normalize_order_type(self, value: Any, fallback: str = "NORMALNO") -> str:
        raw = str(value or "").strip()
        normalized = raw.upper().replace("İ", "I")
        if not normalized or normalized == "NORMAL":
            return fallback
        if normalized == "NORMALNO":
            return "NORMALNO"
        return raw

    def _resolve_delivery_type(self, order: Dict[str, Any]) -> str:
        mevcut = self._normalize_delivery_type(order.get("TESLIMAT"), fallback="")
        if mevcut:
            return mevcut

        kargo = str(order.get("KARGO") or "").strip()
        musteri = str(order.get("MUSTERI") or "").strip()
        teslim_sekli = str(order.get("TESLIMSEKLI") or "").strip()
        combined = f"{musteri} {teslim_sekli} {order.get('TESLIMAT') or ''}".upper().replace("İ", "I")
        is_angel = "ANGEL DICHEV" in combined
        return "KARGO" if (kargo or "KARGO" in combined or is_angel) else "FABRİKA TESLİM"

    def _resolve_delivery_shape(self, order: Dict[str, Any]) -> str:
        raw = str(order.get("TESLIMSEKLI") or "").strip()
        return self._normalize_delivery_type(raw, fallback=self._resolve_delivery_type(order))

    def get_delivery_snapshot(self, siparis_no: str) -> Dict[str, Any]:
        siparis_no = str(siparis_no or "").strip()
        if not siparis_no:
            raise OrderWorkflowError("Sipariş numarası boş olamaz.")

        order = self._get_order_row(siparis_no)
        if not order:
            raise OrderWorkflowError(f"Sipariş bulunamadı: {siparis_no}")

        paketleme_tarih = self._stage_datetime(
            order, "PAKETLEME_NORMALIZE", "PAKETLEME_TARIH", "PAKETLEME_Tarih", "PAKETLEME"
        )
        sevk_tarih = self._stage_datetime(
            order, "SEVK_NORMALIZE", "SEVKTARIHI_TARIH", "SEVKTARIHI_Tarih", "SEVKTARIHI"
        )
        planlanan_teslim = self._stage_datetime(order, "TESLIMTARIHI_Tarih", "TESLIMTARIHI")

        raw_toplam_m2 = _to_float_local(order.get("TOPLAMM2"), 0.0)
        if raw_toplam_m2 <= 0:
            raw_toplam_m2 = _to_float_local(order.get("M2"), 0.0)
        toplam_m2 = self._normalize_toplam_m2(siparis_no, raw_toplam_m2)

        paket_adet = _to_int_local(order.get("PKADET"), 0)
        adet = _to_int_local(order.get("ADET"), 0)
        teslimat = self._resolve_delivery_type(order)
        teslim_sekli = self._resolve_delivery_shape(order)
        siparis_turu = self._normalize_order_type(order.get("SIPARISTURU"))

        durum = "TESLİM EDİLDİ" if sevk_tarih else "TESLİME HAZIR" if paketleme_tarih else "PAKETLEME BEKLİYOR"
        teslim_blok = ""
        if sevk_tarih:
            teslim_blok = _already_delivered_message(siparis_no, sevk_tarih, teslimat)
        elif not paketleme_tarih:
            teslim_blok = "Paketleme tarihi olmadan teslim/sevk yapılamaz."

        # Aktif aşama tespiti
        onay_dt = self._resolve_approval_datetime(order)
        kesim_dt = self._stage_datetime(order, "KESIM_NORMALIZE", "KESIM_TARIH", "KESIM_Tarih", "KESIM")
        etiket_dt = self._stage_datetime(order, "ETIKETTARIH_NORMALIZE", "ETIKETTARIH_TARIH", "ETIKETTARIH_Tarih", "ETIKETTARIH")
        tutkal_dt = self._stage_datetime(order, "TUTKAL_NORMALIZE", "TUTKAL_TARIH", "TUTKAL_Tarih", "TUTKAL")
        membran_dt = self._stage_datetime(order, "MEMBRAN_NORMALIZE", "MEMBRAN_TARIH", "MEMBRAN_Tarih", "MEMBRAN")
        _stage_pipeline = [
            (onay_dt,       "Onay"),
            (kesim_dt,      "Kesim"),
            (etiket_dt,     "Etiket"),
            (tutkal_dt,     "Tutkal Press"),
            (membran_dt,    "Membran"),
            (paketleme_tarih, "Paketleme"),
            (sevk_tarih,    "Sevk/Teslim"),
        ]
        aktif_asama = "Teslim Edildi"
        for _sdt, _sname in _stage_pipeline:
            if not _sdt:
                aktif_asama = _sname
                break

        # Teslim tarihine kalan gün
        teslim_gun_kalan: int | None = None
        if planlanan_teslim:
            try:
                from datetime import date as _date_cls
                teslim_gun_kalan = (planlanan_teslim.date() - _date_cls.today()).days
            except Exception:
                pass

        return {
            "siparis_no": siparis_no,
            "musteri": str(order.get("MUSTERI") or "").strip(),
            "model": str(order.get("MODEL") or "").strip(),
            "renk": str(order.get("RENK") or "").strip(),
            "renk2": str(order.get("RENK2") or "").strip(),
            "ozellik": str(order.get("OZELLIK") or "").strip(),
            "siparis_turu": siparis_turu,
            "teslim_sekli": teslim_sekli,
            "teslimat": teslimat,
            "paket_adet": paket_adet,
            "adet": adet,
            "toplam_m2": toplam_m2,
            "paketleme_tarih": paketleme_tarih,
            "sevk_tarih": sevk_tarih,
            "planlanan_teslim_tarih": planlanan_teslim,
            "baski": str(order.get("BASKI") or "").strip(),
            "aciklama": str(order.get("ACIKLAMA") or "").strip(),
            "durum": durum,
            "deliverable": not teslim_blok,
            "deliverable_reason": teslim_blok,
            "aktif_asama": aktif_asama,
            "teslim_gun_kalan": teslim_gun_kalan,
        }

    def mark_approved(
        self,
        siparis_no: str,
        *,
        siparis_turu: str = "",
        teslim_sekli: str = "",
        teslim_dt: Optional[datetime] = None,
        actor: str = "",
    ) -> Dict[str, Any]:
        siparis_no = str(siparis_no or "").strip()
        if not siparis_no:
            raise OrderWorkflowError("Sipariş numarası boş olamaz.")

        order = self._get_order_row(siparis_no)
        if not order:
            raise OrderWorkflowError(f"Sipariş bulunamadı: {siparis_no}")

        musteri = str(order.get("MUSTERI") or "").strip()
        if not siparis_turu:
            siparis_turu = str(order.get("SIPARISTURU") or "").strip()
        if not teslim_sekli:
            teslim_sekli = str(order.get("TESLIMSEKLI") or "").strip()

        now = datetime.now()
        teslim_dt = teslim_dt or now

        self._check_shortages(siparis_no, musteri)

        conn = self._conn()
        cur = conn.cursor()
        try:
            cur.execute(
                """
                UPDATE SIPARISLER
                SET ONAY = ?,
                    ONAYTARIHI = ?,
                    ONAY_DT = ?,
                    TESLIMTARIHI = ?,
                    TESLIMTARIHI_Tarih = ?,
                    SIPARISTURU = ?,
                    TESLIMSEKLI = ?
                WHERE SIPARISNO = ?
                """,
                (
                    "ONAYLANDI",
                    now,
                    now,
                    _fmt_text_dt(teslim_dt),
                    teslim_dt,
                    siparis_turu or None,
                    teslim_sekli or None,
                    siparis_no,
                ),
            )
            if cur.rowcount == 0:
                raise OrderWorkflowError(f"Güncellenecek sipariş bulunamadı: {siparis_no}")
            conn.commit()
        except Exception:
            try:
                conn.rollback()
            except Exception as rb_err:
                logger.debug("Rollback hatası: %s", rb_err)
            raise
        finally:
            cur.close()

        osm_result = self.order_status_mgr.process_on_approval(siparis_no)
        self._insert_log(siparis_no, "ONAY", "UPDATE", actor, "Sipariş onaylandı")
        return {
            "siparis_no": siparis_no,
            "musteri": musteri,
            "onay_dt": now,
            "teslim_dt": teslim_dt,
            "stock_result": osm_result,
        }

    def mark_membran(self, siparis_no: str, *, actor: str = "") -> Dict[str, Any]:
        siparis_no = str(siparis_no or "").strip()
        if not siparis_no:
            raise OrderWorkflowError("Sipariş numarası boş olamaz.")

        order = self._get_order_row(siparis_no)
        if not order:
            raise OrderWorkflowError(f"Sipariş bulunamadı: {siparis_no}")

        onay_tarih = self._resolve_approval_datetime(order)
        if not onay_tarih:
            raise OrderWorkflowError("Sipariş onaylanmamış! Membrana gönderilemez.")

        kesim_tarih = self._stage_datetime(order, "KESIM_NORMALIZE", "KESIM_TARIH", "KESIM_Tarih", "KESIM")
        etikettarih = self._stage_datetime(order, "ETIKETTARIH_NORMALIZE", "ETIKETTARIH_TARIH", "ETIKETTARIH_Tarih", "ETIKETTARIH")
        tutkal_tarih = self._stage_datetime(order, "TUTKAL_NORMALIZE", "TUTKAL_TARIH", "TUTKAL_Tarih", "TUTKAL")
        membran_tarih = self._stage_datetime(order, "MEMBRAN_NORMALIZE", "MEMBRAN_TARIH", "MEMBRAN_Tarih", "MEMBRAN")

        if not kesim_tarih:
            raise OrderWorkflowError("CNC kesim tarihi olmadan membrana gönderilemez.")
        if not etikettarih:
            raise OrderWorkflowError("Etiket/Palet tamamlanmamış! ETİKET formundan PALETİ GÖNDER yapın.")
        if not tutkal_tarih:
            raise OrderWorkflowError("Tutkal aşaması eksik! ETİKET formundan PALETİ GÖNDER yapın.")
        if membran_tarih:
            raise OrderWorkflowError(f"{siparis_no} zaten membran tamamlanmış.")

        now = datetime.now()
        conn = self._conn()
        cur = conn.cursor()
        try:
            cur.execute(
                "UPDATE SIPARISLER SET MEMBRAN = ?, MEMBRAN_Tarih = ? WHERE SIPARISNO = ?",
                (_fmt_text_dt(now), now, siparis_no),
            )
            if cur.rowcount == 0:
                raise OrderWorkflowError(f"Güncelleme yapılamadı: {siparis_no}")
            conn.commit()
        except Exception:
            try:
                conn.rollback()
            except Exception as rb_err:
                logger.debug("Rollback hatası: %s", rb_err)
            raise
        finally:
            cur.close()

        self._insert_log(siparis_no, "MEMBRAN", "UPDATE", actor, "Membran tamamlandı")
        return {
            "siparis_no": siparis_no,
            "when": now,
            "musteri": str(order.get("MUSTERI") or "").strip(),
            "palet": str(order.get("PALET") or "").strip(),
        }

    def mark_packaged(self, siparis_no: str, paket_adet: int, *, actor: str = "") -> Dict[str, Any]:
        siparis_no = str(siparis_no or "").strip()
        if not siparis_no:
            raise OrderWorkflowError("Sipariş numarası boş olamaz.")
        try:
            paket_adet = int(paket_adet)
        except Exception as e:
            raise OrderWorkflowError("Paket adedi sayısal olmalı.") from e
        if paket_adet <= 0:
            raise OrderWorkflowError("Paket adedi sıfır veya negatif olamaz!")

        order = self._get_order_row(siparis_no)
        if not order:
            raise OrderWorkflowError(f"Sipariş bulunamadı: {siparis_no}")

        onay_tarih = self._resolve_approval_datetime(order)
        if not onay_tarih:
            raise OrderWorkflowError("Sipariş onaylanmamış! Paketlenemez.")

        kesim_tarih = self._stage_datetime(order, "KESIM_NORMALIZE", "KESIM_TARIH", "KESIM_Tarih", "KESIM")
        etikettarih = self._stage_datetime(order, "ETIKETTARIH_NORMALIZE", "ETIKETTARIH_TARIH", "ETIKETTARIH_Tarih", "ETIKETTARIH")
        tutkal_tarih = self._stage_datetime(order, "TUTKAL_NORMALIZE", "TUTKAL_TARIH", "TUTKAL_Tarih", "TUTKAL")
        membran_t = self._stage_datetime(order, "MEMBRAN_NORMALIZE", "MEMBRAN_TARIH", "MEMBRAN_Tarih", "MEMBRAN")
        paketleme_tarih = self._stage_datetime(order, "PAKETLEME_NORMALIZE", "PAKETLEME_TARIH", "PAKETLEME_Tarih", "PAKETLEME")

        if not kesim_tarih:
            raise OrderWorkflowError("CNC kesim tarihi olmadan paketlenemez.")
        if not etikettarih:
            raise OrderWorkflowError("Etiket/Palet tamamlanmamış! Paketlenemez.")
        if not tutkal_tarih:
            raise OrderWorkflowError("Tutkal aşaması eksik! Paketlenemez.")

        basilmicak = str(order.get("BASKI") or "").strip().upper() == "BASILMICAK"
        if not basilmicak and not membran_t:
            raise OrderWorkflowError("Membran baskısı tamamlanmamış! Paketlenemez.")
        if paketleme_tarih:
            raise OrderWorkflowError(f"{siparis_no} zaten paketlenmiş.")

        now = datetime.now()
        musteri = str(order.get("MUSTERI") or "").strip()
        teslim_tip = self._resolve_delivery_type(order)

        conn = self._conn()
        cur = conn.cursor()
        try:
            cur.execute(
                """
                UPDATE SIPARISLER
                SET PAKETLEME = ?,
                    PAKETLEME_Tarih = ?,
                    PKADET = ?
                WHERE SIPARISNO = ?
                """,
                (_fmt_text_dt(now), now, paket_adet, siparis_no),
            )
            if cur.rowcount == 0:
                raise OrderWorkflowError(f"Güncelleme yapılamadı: {siparis_no}")
            conn.commit()
        except Exception:
            try:
                conn.rollback()
            except Exception as rb_err:
                logger.debug("Rollback hatası: %s", rb_err)
            raise
        finally:
            cur.close()

        self._insert_log(siparis_no, "PAKETLEME", "UPDATE", actor, f"Paket adedi: {paket_adet}")
        return {
            "siparis_no": siparis_no,
            "when": now,
            "paket_adet": paket_adet,
            "teslim_tip": teslim_tip,
            "musteri": musteri,
        }

    def mark_delivered(
        self,
        siparis_no: str,
        *,
        sevk_dt: Optional[datetime] = None,
        teslimat: str = "",
        paket_adet: Optional[int] = None,
        actor: str = "",
    ) -> Dict[str, Any]:
        siparis_no = str(siparis_no or "").strip()
        if not siparis_no:
            raise OrderWorkflowError("Sipariş numarası boş olamaz.")

        order = self._get_order_row(siparis_no)
        if not order:
            raise OrderWorkflowError(f"Sipariş bulunamadı: {siparis_no}")

        paketleme_tarih = self._stage_datetime(
            order, "PAKETLEME_NORMALIZE", "PAKETLEME_TARIH", "PAKETLEME_Tarih", "PAKETLEME"
        )
        if not paketleme_tarih:
            raise OrderWorkflowError("Paketleme tarihi olmadan teslim/sevk yapılamaz.")

        sevk_tarih = self._stage_datetime(
            order, "SEVK_NORMALIZE", "SEVKTARIHI_TARIH", "SEVKTARIHI_Tarih", "SEVKTARIHI"
        )
        teslimat_final = self._normalize_delivery_type(
            teslimat,
            fallback=self._resolve_delivery_type(order),
        )

        if sevk_tarih:
            raise OrderWorkflowError(_already_delivered_message(siparis_no, sevk_tarih, teslimat_final))
        paket_adet_final = _to_int_local(
            order.get("PKADET") if paket_adet is None else paket_adet,
            default=0,
        )
        if paket_adet is not None and paket_adet_final < 0:
            raise OrderWorkflowError("Paket adedi negatif olamaz.")

        sevk_dt = sevk_dt or datetime.now()
        musteri = str(order.get("MUSTERI") or "").strip()

        conn = self._conn()
        cur = conn.cursor()
        try:
            cur.execute(
                """
                UPDATE SIPARISLER
                SET SEVKTARIHI = ?,
                    SEVKTARIHI_Tarih = ?,
                    PKADET = ?,
                    TESLIMAT = ?
                WHERE SIPARISNO = ?
                """,
                (
                    _fmt_text_dt(sevk_dt),
                    sevk_dt,
                    paket_adet_final,
                    teslimat_final,
                    siparis_no,
                ),
            )
            if cur.rowcount == 0:
                raise OrderWorkflowError(f"Güncelleme yapılamadı: {siparis_no}")
            conn.commit()
        except Exception:
            try:
                conn.rollback()
            except Exception as rb_err:
                logger.debug("Rollback hatası: %s", rb_err)
            raise
        finally:
            cur.close()

        self._insert_log(
            siparis_no,
            "SEVK",
            "UPDATE",
            actor,
            f"Teslim türü: {teslimat_final} | Paket adedi: {paket_adet_final}",
        )
        return {
            "siparis_no": siparis_no,
            "when": sevk_dt,
            "paket_adet": paket_adet_final,
            "teslimat": teslimat_final,
            "musteri": musteri,
        }
