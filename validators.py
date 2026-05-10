"""Sipariş formları için doğrulama fonksiyonları."""

import logging
logger = logging.getLogger(__name__)
from typing import List, Optional, Any


def _is_empty(value: Optional[str]) -> bool:
    """Değerin boş olup olmadığını kontrol eder."""
    return value is None or str(value).strip() == ""


def validate_siparis_no(value: Any) -> bool:
    """Sipariş numarası geçerli mi."""
    if _is_empty(value):
        return False
    try:
        num = int(str(value).strip())
        return num >= 0
    except (ValueError, TypeError):
        return False


def validate_telefon(value: Any) -> bool:
    """Telefon numarası geçerli mi (basit kontrol)."""
    if _is_empty(value):
        return False
    cleaned = str(value).strip().replace(" ", "").replace("-", "").replace("(", "").replace(")", "")
    return cleaned.isdigit() and len(cleaned) >= 10


class SiparisValidator:
    """
    UI'dan gelen alanların iş kurallarına göre kontrolünü yapar.
    Şu an sadece sipariş detay satırı için kullanılıyor:

        validate_detay_fields(
            model=self.cmb_model.get(),
            renk=self.cmb_renk.get(),
            boy=self.ent_boy.get(),
            en=self.ent_en.get(),
            adet=self.ent_adet.get(),
            birim_fiyat=self.ent_birim_fiyat.get()
        )
    """

    # --------------------------------------------------------------
    # DETAY SATIRI DOĞRULAMA
    # --------------------------------------------------------------
    def validate_detay_fields(
        self,
        model: str,
        renk: str,
        boy: str,
        en: str,
        adet: str,
        birim_fiyat: str
    ) -> List[str]:
        """
        Ürün detay satırındaki alanları kontrol eder.
        Hata yoksa boş liste döner, aksi halde hata mesaj listesi döner.
        """
        errors: List[str] = []

        # MODEL
        if _is_empty(model):
            errors.append("Model seçilmedi")

        # RENK
        if _is_empty(renk):
            errors.append("Renk seçilmedi")

        # BOY
        if _is_empty(boy):
            errors.append("Boy değeri girilmedi")
        else:
            try:
                boy_val = float(str(boy).replace(",", "."))
                if boy_val <= 0:
                    errors.append("Boy değeri 0'dan büyük olmalıdır")
            except Exception:
                errors.append("Boy değeri sayısal olmalıdır")

        # EN
        if _is_empty(en):
            errors.append("En değeri girilmedi")
        else:
            try:
                en_val = float(str(en).replace(",", "."))
                if en_val <= 0:
                    errors.append("En değeri 0'dan büyük olmalıdır")
            except Exception:
                errors.append("En değeri sayısal olmalıdır")

        # ADET
        if _is_empty(adet):
            errors.append("Adet girilmedi")
        else:
            try:
                adet_val = int(str(adet).strip())
                if adet_val <= 0:
                    errors.append("Adet 0'dan büyük olmalıdır")
            except Exception:
                errors.append("Adet değeri tam sayı olmalıdır")

        # BİRİM FİYAT
        if _is_empty(birim_fiyat):
            errors.append("Birim fiyat girilmedi")
        else:
            try:
                fiyat_val = float(str(birim_fiyat).replace(",", "."))
                if fiyat_val < 0:
                    errors.append("Birim fiyat eksi olamaz")
            except Exception:
                errors.append("Birim fiyat sayısal olmalıdır")

        if errors:
            logger.debug("Detay doğrulama hataları: %s", errors)

        return errors

    # --------------------------------------------------------------
    # İLERİDE GENİŞLER: SİPARİŞ BAŞLIK DOĞRULAMA vs.
    # --------------------------------------------------------------
    def validate_header_basic(
        self,
        musteri_id,
        musteri_adi: str,
        teslim_sekli: str,
        siparis_turu: str
    ) -> List[str]:
        """
        Gerekirse kullanmak üzere basit başlık kontrolleri.
        Şu anda zorunlu değil ama geleceğe hazırlık.
        """
        errors: List[str] = []

        if not musteri_id and _is_empty(musteri_adi):
            errors.append("Müşteri seçilmedi")

        if _is_empty(teslim_sekli):
            errors.append("Teslim şekli seçilmedi")

        if _is_empty(siparis_turu):
            errors.append("Sipariş türü seçilmedi")

        if errors:
            logger.debug("Başlık doğrulama hataları: %s", errors)

        return errors
