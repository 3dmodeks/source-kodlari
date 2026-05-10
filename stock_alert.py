# core/stock_alert.py — YENİ MODÜL
# Kritik stok seviyesi kontrolü ve uyarı yönetimi.
#
# Kullanım (main_app.py içinde):
#
#   from core.stock_alert import StockAlertChecker
#   self.stock_alert = StockAlertChecker()
#
#   # _refresh_stock() içine ekle:
#   alerts = self.stock_alert.check(self.stock_manager)
#   if alerts:
#       self.root.after(0, lambda a=alerts: self._show_stock_alert(a))

import logging
from datetime import date
from typing import List, Dict, Any

logger = logging.getLogger(__name__)


class StockAlertChecker:
    """
    STOK_KART tablosunda kritik seviyenin altına düşmüş ürünleri tespit eder.
    Aynı gün içinde aynı ürün için birden fazla uyarı göndermez (throttle).
    """

    def __init__(self):
        # {urun_kodu: date} — bugün zaten uyarıldıysa tekrar uyarma
        self._alerted_today: Dict[str, date] = {}

    def check(self, stock_manager) -> List[Dict[str, Any]]:
        """
        Kritik seviyenin altındaki ürünleri döner.
        Bugün zaten uyarılanlar listenin dışında tutulur.

        Dönüş: [{"urun_kodu": ..., "urun_adi": ..., "stok": ..., "kritik": ..., "birim": ...}, ...]
        """
        try:
            products = stock_manager.list_products()
        except Exception as e:
            logger.error("StockAlertChecker: Ürün listesi alınamadı: %s", e)
            return []

        today = date.today()
        alerts = []

        for p in products:
            kod = p.get("URUN_KODU") or ""
            stok = self._to_float(p.get("STOK_MIKTAR"))
            kritik = self._to_float(p.get("KRITIK_SEVIYE"))

            if kritik <= 0:
                continue  # Kritik seviye tanımlanmamış — atla

            if stok >= kritik:
                # Kritik geçildi, throttle sıfırla
                self._alerted_today.pop(kod, None)
                continue

            # Bugün zaten uyarıldıysa tekrar ekleme
            if self._alerted_today.get(kod) == today:
                continue

            self._alerted_today[kod] = today
            alerts.append({
                "urun_kodu": kod,
                "urun_adi":  p.get("URUN_ADI") or kod,
                "stok":      stok,
                "kritik":    kritik,
                "birim":     p.get("BIRIM") or "",
                "tip":       p.get("TIP") or "",
            })
            logger.warning(
                "KRİTİK STOK: %s — %.2f %s (kritik: %.2f)",
                kod, stok, p.get("BIRIM") or "", kritik
            )

        return alerts

    def reset(self):
        """Test veya manuel tetiklemeler için throttle sıfırla."""
        self._alerted_today.clear()

    @staticmethod
    def _to_float(val) -> float:
        try:
            return float(val or 0)
        except (TypeError, ValueError):
            return 0.0


def build_alert_message(alerts: List[Dict[str, Any]]) -> str:
    """
    Alert listesinden kullanıcıya gösterilecek mesaj metnini üretir.
    """
    lines = ["⚠️  KRİTİK STOK UYARISI\n"]
    for a in alerts:
        lines.append(
            f"  • {a['urun_adi']} ({a['urun_kodu']}): "
            f"{a['stok']:.2f} {a['birim']}  "
            f"[Kritik: {a['kritik']:.2f} {a['birim']}]"
        )
    lines.append("\nStok Takip ekranından giriş yapabilirsiniz.")
    return "\n".join(lines)