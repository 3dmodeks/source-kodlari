"""
core/auto_reconnect.py

Veritabanı bağlantılarını belli aralıklarla kontrol edip
koptuysa tekrar bağlanmayı deneyen basit yönetici.

NOT: Firebird kontrolü sadece main thread'de yapılabilir!
     Bu yüzden auto-reconnect sadece SQL Server kontrol eder.
"""

import logging
import threading
from typing import Optional

logger = logging.getLogger(__name__)


class AutoReconnectManager:
    def __init__(self, db_manager, interval_seconds: int = 60):
        """
        db_manager: core.db_manager.DatabaseManager örneği
        interval_seconds: kaç saniyede bir bağlantı kontrol edilsin
        """
        self.db_manager = db_manager
        self.interval_seconds = interval_seconds

        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    # ------------------------------------------------------------------
    # KAMU METODLAR
    # ------------------------------------------------------------------
    def start(self):
        """Arka planda bağlantı kontrol döngüsünü başlat."""
        if self._thread is not None and self._thread.is_alive():
            # Zaten çalışıyor
            return

        logger.debug("AutoReconnect başladı")
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._check_loop,
            name="AutoReconnectThread",
            daemon=True,
        )
        self._thread.start()

    def stop(self):
        """Döngüyü durdur."""
        logger.debug("AutoReconnect durduruluyor...")
        self._stop_event.set()

    # ------------------------------------------------------------------
    # İÇ DÖNGÜ
    # ------------------------------------------------------------------
    def _check_loop(self):
        """Belirli aralıklarla bağlantı kontrolü yapan döngü."""
        while not self._stop_event.is_set():
            try:
                # SQL Server kontrolü — thread'de güvenli
                sql_ok = self.db_manager.ping_sql()

                # DUS-03 FIX: Firebird fdb modülü thread-safe değil, sadece
                # main thread'de kullanılabilir. Bu yüzden burada kontrol edilemez.
                # Firebird durumu main_app.py'deki periyodik ping ile izlenir.
                # firebird_ok = True yorumu yanıltıcıydı — kaldırıldı.

                if not sql_ok:
                    logger.warning(
                        "SQL Server bağlantısı koptu görünüyor. "
                        "Yeniden bağlanmayı deniyorum..."
                    )
                    try:
                        self.db_manager.reconnect_sql()
                        logger.info("SQL Server bağlantısı yeniden kuruldu")
                    except Exception as e:
                        logger.error("SQL reconnect hatası: %s", e)
                else:
                    logger.debug("SQL Server bağlantısı sağlıklı")

            except Exception as e:
                logger.error("AutoReconnect kontrol hatası: %s", e)

            # Belirlenen süre kadar bekle; stop_event set olursa erken çıkar
            self._stop_event.wait(self.interval_seconds)