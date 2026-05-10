import logging
import re
import threading
import unicodedata
from typing import Optional, Dict, Any

logger = logging.getLogger(__name__)


class PriceCalculator:
    """
    Ürün fiyatlarını hesaplayan sınıf (SQL Server).
    MODELLER tablosunu önbelleğe alır ve model/renk/özellik bilgisinden
    birim fiyat üretir.
    """

    OZELLIK_MAP = {
        "CAM": "Alan8",
        "CAM2": "Alan9",
        "CAM4": "Alan10",
        "CAM6": "Alan11",
        "CAM8": "Alan12",
        "CAM10": "Alan13",
    }

    def __init__(self, db_manager):
        self.db_manager = db_manager
        self._cache: Dict[str, Dict[str, float]] = {}
        self._exact_to_norm: Dict[str, str] = {}
        self._cache_lock = threading.RLock()
        self._load_cache()

    @staticmethod
    def _norm_text(value: Any) -> str:
        if value is None:
            return ""
        text = str(value)
        text = unicodedata.normalize("NFKD", text)
        text = "".join(ch for ch in text if not unicodedata.combining(ch))
        text = text.upper().strip()
        text = re.sub(r"[\s\-_/\\.]+", "", text)
        return text

    def _load_cache(self):
        cur = None
        try:
            conn = self.db_manager.get_sql_conn()
            if not conn:
                logger.error("PriceCalculator: SQL baglantisi yok")
                return

            cur = conn.cursor()
            cur.execute(
                "SELECT Alan1, Alan3, Alan4, Alan5, Alan6, Alan7, "
                "Alan8, Alan9, Alan10, Alan11, Alan12, Alan13 "
                "FROM MODELLER"
            )
            rows = cur.fetchall()

            new_cache: Dict[str, Dict[str, float]] = {}
            new_exact: Dict[str, str] = {}

            for row in rows:
                raw_model = str(row[0]).strip() if row[0] else ""
                if not raw_model:
                    continue
                norm_model = self._norm_text(raw_model)
                if not norm_model:
                    continue
                new_exact[raw_model.upper()] = norm_model
                new_cache[norm_model] = {
                    "RAW_MODEL": raw_model,
                    "Alan3": self._to_float(row[1]),
                    "Alan4": self._to_float(row[2]),
                    "Alan5": self._to_float(row[3]),
                    "Alan6": self._to_float(row[4]),
                    "Alan7": self._to_float(row[5]),
                    "Alan8": self._to_float(row[6]),
                    "Alan9": self._to_float(row[7]),
                    "Alan10": self._to_float(row[8]),
                    "Alan11": self._to_float(row[9]),
                    "Alan12": self._to_float(row[10]),
                    "Alan13": self._to_float(row[11]),
                }

            with self._cache_lock:
                self._cache = new_cache
                self._exact_to_norm = new_exact

            logger.debug("PriceCalculator: %s model onbellege alindi", len(new_cache))

        except Exception:
            logger.exception("PriceCalculator onbellek yukleme hatasi")
        finally:
            if cur is not None:
                try:
                    cur.close()
                except Exception:
                    pass

    def reload_cache(self):
        self._load_cache()

    def calculate_unit_price(self, model: str, renk: str, ozellik: Optional[str] = None) -> float:
        try:
            temel_fiyat = self._get_temel_fiyat(model, renk)
            if temel_fiyat <= 0:
                logger.warning(
                    "Temel fiyat bulunamadi: model=%r renk=%r ozellik=%r",
                    model,
                    renk,
                    ozellik,
                )
                return 0.0

            if ozellik and ozellik.strip() and ozellik.upper().strip() not in ("-", ""):
                if ozellik.upper().strip() == "TASARIM":
                    return 0.0
                ozellik_yuzde = self._get_ozellik_yuzdesi(model, ozellik)
                if ozellik_yuzde > 0:
                    return temel_fiyat * (1 + ozellik_yuzde / 100.0)

            return temel_fiyat

        except Exception:
            logger.exception("Fiyat hesaplama hatasi: %r - %r - %r", model, renk, ozellik)
            return 0.0

    def _get_temel_fiyat(self, model: str, renk: str) -> float:
        model_key = self._norm_text(model)

        with self._cache_lock:
            if not self._cache:
                pass  # lock dışında yükle
            cache_snapshot = self._cache

        if not cache_snapshot:
            self._load_cache()
            with self._cache_lock:
                cache_snapshot = self._cache

        if model_key not in cache_snapshot:
            logger.warning("Model onbellekte yok: raw=%r norm=%r", model, model_key)
            return 0.0

        alan_adi = self._get_fiyat_sutunu(model, renk)
        veriler = cache_snapshot[model_key]
        fiyat = veriler.get(alan_adi, 0.0)

        if fiyat <= 0:
            for fb in ["Alan3", "Alan7", "Alan4", "Alan5", "Alan6"]:
                if fb == alan_adi:
                    continue
                fiyat = veriler.get(fb, 0.0)
                if fiyat > 0:
                    logger.debug(
                        "Fallback fiyat: model=%r renk=%r secilen=%s fallback=%s fiyat=%s",
                        model,
                        renk,
                        alan_adi,
                        fb,
                        fiyat,
                    )
                    break

        return fiyat

    def _get_fiyat_sutunu(self, model: str, renk: str) -> str:
        renk_n = self._norm_text(renk)
        model_n = self._norm_text(model)

        if renk_n.startswith("HG"):
            if model_n.startswith("RSM"):
                return "Alan4"
            if model_n.startswith("ULTRASOFT"):
                return "Alan6"
            if model_n.startswith("SOFT"):
                return "Alan5"
            return "Alan7"

        if renk_n.startswith("SOFT"):
            return "Alan5"

        if renk_n.startswith("RSM"):
            return "Alan4"

        return "Alan3"

    def _get_ozellik_yuzdesi(self, model: str, ozellik: str) -> float:
        clean = self._norm_text(ozellik)

        if clean == "METAL":
            return 10.0

        alan_adi = self.OZELLIK_MAP.get(clean)
        if not alan_adi:
            return 0.0

        model_key = self._norm_text(model)
        if model_key not in self._cache:
            return 0.0

        return self._cache[model_key].get(alan_adi, 0.0)

    @staticmethod
    def _to_float(val) -> float:
        if val is None:
            return 0.0
        try:
            f = float(val)
            return f if f > 0 else 0.0
        except (TypeError, ValueError):
            return 0.0
