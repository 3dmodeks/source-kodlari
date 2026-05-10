# core/auto_backup.py
# MDS CRM — Otomatik Gece Yedekleme Zamanlayıcısı
# main_app.py'de MDSCRMApp.__init__() içinde başlatılır.

import threading
import logging
from datetime import datetime, date
from typing import Optional

logger = logging.getLogger(__name__)


class AutoBackupScheduler:
    """
    Her gece belirtilen saatte SQL Server + Firebird yedeğini otomatik alır.
    Daemon thread olarak çalışır — uygulama kapanınca durur.

    Kullanım (main_app.py MDSCRMApp.__init__ içinde):
        from core.auto_backup import AutoBackupScheduler
        from core.backup_manager import BackupManager
        self.backup_scheduler = AutoBackupScheduler(
            db_manager=self.db_manager,
            firebird_path=self.BACKUP_FIREBIRD_PATH,
            backup_hour=23,   # her gece 23:00
        )
        self.backup_scheduler.start()

    on_close() içinde:
        self.backup_scheduler.stop()
    """

    def __init__(
        self,
        db_manager,
        firebird_path: str,
        backup_hour: int = 23,
        backup_minute: int = 0,
        base_backup_dir: Optional[str] = None,
    ):
        self.db_manager      = db_manager
        self.firebird_path   = firebird_path
        self.backup_hour     = backup_hour
        self.backup_minute   = backup_minute
        self.base_backup_dir = base_backup_dir

        self._stop_event      = threading.Event()
        self._thread          = None
        self._lock            = threading.Lock()
        self._done_today      = False
        self._last_check_date = date.today()

        # BackupManager'ı lazy import et (pyodbc/fdb bağımlılığı)
        self._bm = None

    def _get_bm(self):
        if self._bm is None:
            from core.backup_manager import BackupManager
            self._bm = BackupManager(base_backup_dir=self.base_backup_dir)
        return self._bm

    def start(self):
        """Arka plan thread'ini başlat."""
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._loop,
            name="AutoBackupThread",
            daemon=True,
        )
        self._thread.start()
        logger.debug(
            "AutoBackupScheduler başladı — her gece %02d:%02d",
            self.backup_hour, self.backup_minute
        )

    def stop(self):
        """Thread'i durdur."""
        logger.debug("AutoBackupScheduler durduruluyor...")
        self._stop_event.set()

    def run_now(self) -> dict:
        """
        Manuel olarak hemen yedek al (UI butonundan çağrılabilir).
        Döner: backup_all() sonucu sözlüğü
        """
        return self._do_backup()

    # ─── İÇ DÖNGÜ ───────────────────────────────────────────────────────

    def _loop(self):
        """Her dakika kontrol et, doğru saatte yedek al."""
        while not self._stop_event.is_set():
            try:
                now = datetime.now()
                today = now.date()

                with self._lock:
                    # Gün değiştiyse "bugün yedek alındı" bayrağını sıfırla
                    if today != self._last_check_date:
                        self._done_today      = False
                        self._last_check_date = today
                        logger.debug("AutoBackup: yeni gün, bayrak sıfırlandı")

                    # Hedef saatteyiz ve henüz yedek almadık
                    should_backup = (
                        now.hour == self.backup_hour
                        and now.minute == self.backup_minute
                        and not self._done_today
                    )

                if should_backup:
                    logger.info("Otomatik yedek başlıyor (%s)...", now.strftime("%H:%M"))
                    self._do_backup()
                    with self._lock:
                        self._done_today = True

            except Exception as e:
                logger.error("AutoBackupScheduler döngü hatası: %s", e)

            # Her 60 saniyede bir kontrol et
            self._stop_event.wait(60)

    def _do_backup(self) -> dict:
        """Gerçek yedekleme işlemi."""
        results = {"sqlserver": None, "firebird": None, "error": None}
        try:
            bm = self._get_bm()
            results = bm.backup_all(
                db_manager=self.db_manager,
                sql_db_name="movedb",
                firebird_path=self.firebird_path,
            )
            sql_ok = bool(results.get("sqlserver"))
            fb_ok  = bool(results.get("firebird"))
            logger.info(
                "Otomatik yedek tamamlandı: SQL=%s | FB=%s",
                "✓" if sql_ok else "✗",
                "✓" if fb_ok else "✗",
            )

            # Telegram bildirimi
            try:
                import telegram_bot_service as _tg
                hata = results.get("error")
                if hata:
                    _tg.tg_yedek_hata(hata, sql_ok=sql_ok, fb_ok=fb_ok)
                else:
                    _tg.tg_yedek_tamam(
                        sql_dosya=results.get("sqlserver") or "",
                        fb_dosya=results.get("firebird") or "",
                    )
            except Exception as tg_err:
                logger.debug("Yedek Telegram bildirimi gönderilemedi: %s", tg_err)

        except Exception as e:
            results["error"] = str(e)
            logger.error("Otomatik yedek HATASI: %s", e)
            try:
                import telegram_bot_service as _tg
                _tg.tg_yedek_hata(str(e))
            except Exception:
                pass
        return results
