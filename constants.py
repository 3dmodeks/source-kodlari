"""Uygulama sabitleri."""


# constants.py — v4 (mdks2026_v2)

# ── Bayi Ayarları ────────────────────────────────────────────────────
DEALER_CUSTOMER_NAME = "ANGEL DICHEV"   # Bayi müşteri adı
DEALER_DISCOUNT_PCT  = 15.0             # Bayi iskontosu (%)

# Kısa alias'lar (utils.py uyumluluğu için)
BAYI_MUSTERI_NAME = DEALER_CUSTOMER_NAME
BAYI_ISKONTO_PCT  = DEALER_DISCOUNT_PCT

# ── KDV / Fiyatlandırma ──────────────────────────────────────────────
DEFAULT_VAT_RATE = 0.20   # %20 KDV

# ── Sipariş Günleri ──────────────────────────────────────────────────
NORMAL_ORDER_DAYS = 15   # Normal sipariş teslim süresi (iş günü)
URGENT_ORDER_DAYS = 5    # Acil sipariş teslim süresi (iş günü)

# Kısa alias'lar (siparis_form.py uyumluluğu için)
NORMAL_SIPARIS_GUN = NORMAL_ORDER_DAYS
ACIL_SIPARIS_GUN   = URGENT_ORDER_DAYS
DEFAULT_KDV_ORAN   = DEFAULT_VAT_RATE

# ── Uygulama Versiyonu ───────────────────────────────────────────────
APP_VERSION   = "4.2.0"
APP_NAME      = "MODEKS Sipariş Yönetim Sistemi"

# ── Aşama Sırası (üretim akışı) ─────────────────────────────────────
STAGE_ORDER = ["ONAY", "KESIM", "ETIKET", "PALET", "TUTKAL", "MEMBRAN", "PAKETLEME", "SEVK"]

# ── Sipariş No Alt Limiti ────────────────────────────────────────────
SIP_MIN = 145000
# ── BGN / EUR Sabit Paritesi ─────────────────────────────────
BGN_EUR_KURU = 1.95583   # 1 EUR = 1.95583 BGN (sabit parite)
