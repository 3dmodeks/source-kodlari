# core/backup_manager.py
# MDS CRM - Backup / Restore Manager
from __future__ import annotations

import os
import re
import shutil
import logging  # EKLENDİ (auto_backup için gerekli)
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Iterable, List, Optional

try:
    from config import Config
except Exception:
    Config = None


@dataclass
class BackupEntry:
    db_type: str
    file_name: str
    file_path: str
    timestamp: str
    size_bytes: int


ProgressCallback = Optional[Callable[[int, str], None]]


class BackupManager:
    """
    Desteklenen tipler:
      - sqlserver
      - firebird
    """

    def __init__(self, base_backup_dir: Optional[str] = None):
        resolved_base_dir = (
            base_backup_dir
            or getattr(Config, "BACKUP_FOLDER", None)
            or os.getenv("BACKUP_FOLDER")
            or r"C:\MDS_Backups"
        )
        self.base_backup_dir = os.path.abspath(resolved_base_dir)
        self.sql_backup_dir = os.path.join(self.base_backup_dir, "sqlserver")
        self.firebird_backup_dir = os.path.join(self.base_backup_dir, "firebird")
        self._ensure_dirs()

    # ------------------------------------------------------------------
    # Dizin hazırlığı
    # ------------------------------------------------------------------
    def _ensure_dirs(self):
        os.makedirs(self.base_backup_dir, exist_ok=True)
        os.makedirs(self.sql_backup_dir, exist_ok=True)
        os.makedirs(self.firebird_backup_dir, exist_ok=True)

    def _get_dir_for_type(self, db_type: str) -> str:
        db_type = (db_type or "").strip().lower()
        if db_type == "sqlserver":
            return self.sql_backup_dir
        if db_type == "firebird":
            return self.firebird_backup_dir
        raise ValueError(f"Desteklenmeyen db_type: {db_type}")

    def _iter_candidate_dirs(self, db_type: str) -> Iterable[str]:
        primary = self._get_dir_for_type(db_type)
        seen: set[str] = set()
        for folder in (primary, self.base_backup_dir):
            norm = os.path.normcase(os.path.abspath(folder))
            if norm in seen:
                continue
            seen.add(norm)
            yield folder

    def _matches_backup_extension(self, db_type: str, file_name: str) -> bool:
        low = (file_name or "").lower()
        if db_type == "sqlserver":
            return low.endswith(".bak") or low.endswith(".backup")
        if db_type == "firebird":
            return (
                low.endswith(".fdb")
                or low.endswith(".fbk")
                or low.endswith(".gbk")
                or low.endswith(".zip")
            )
        return False

    def _resolve_output_dir(self, db_type: str) -> str:
        primary = self._get_dir_for_type(db_type)
        try:
            has_legacy_files = any(
                os.path.isfile(os.path.join(self.base_backup_dir, name))
                and self._matches_backup_extension(db_type, name)
                for name in os.listdir(self.base_backup_dir)
            )
        except Exception:
            has_legacy_files = False
        return self.base_backup_dir if has_legacy_files else primary

    # ------------------------------------------------------------------
    # Yardımcılar
    # ------------------------------------------------------------------
    def _now_stamp(self) -> str:
        return datetime.now().strftime("%Y%m%d_%H%M%S")

    def _human_timestamp_from_file(self, file_path: str) -> str:
        file_name = os.path.basename(file_path)
        base = os.path.splitext(file_name)[0]
        parts = base.split("_")

        if len(parts) >= 3:
            maybe_date = parts[-2]
            maybe_time = parts[-1]
            try:
                dt = datetime.strptime(f"{maybe_date}_{maybe_time}", "%Y%m%d_%H%M%S")
                return dt.strftime("%d.%m.%Y %H:%M:%S")
            except Exception:
                pass

        try:
            ts = os.path.getmtime(file_path)
            return datetime.fromtimestamp(ts).strftime("%d.%m.%Y %H:%M:%S")
        except Exception:
            return ""

    def _make_backup_entry(self, db_type: str, file_path: str) -> BackupEntry:
        file_name = os.path.basename(file_path)
        size_bytes = os.path.getsize(file_path) if os.path.exists(file_path) else 0
        timestamp = self._human_timestamp_from_file(file_path)
        return BackupEntry(
            db_type=db_type,
            file_name=file_name,
            file_path=file_path,
            timestamp=timestamp,
            size_bytes=size_bytes,
        )

    def _drain_sql_results(self, cursor) -> None:
        if cursor is None:
            return
        while True:
            try:
                has_next = cursor.nextset()
            except Exception:
                break
            if not has_next:
                break

    def _wait_for_file(self, file_path: str, *, min_size: int = 1, timeout_seconds: float = 30.0) -> bool:
        deadline = time.time() + max(timeout_seconds, 0.1)
        last_size = -1
        stable_reads = 0

        while time.time() < deadline:
            if os.path.exists(file_path):
                try:
                    size = os.path.getsize(file_path)
                except OSError:
                    size = -1
                if size >= min_size:
                    if size == last_size:
                        stable_reads += 1
                    else:
                        stable_reads = 0
                    last_size = size
                    if stable_reads >= 2:
                        return True
            time.sleep(0.5)

        return os.path.exists(file_path) and os.path.getsize(file_path) >= min_size

    def _run_backup_sql(self, cursor, db_name: str, backup_file: str, backup_set_name: str) -> None:
        sql = f"""
        BACKUP DATABASE [{db_name}]
        TO DISK = ?
        WITH INIT, FORMAT, NAME = ?, SKIP, NOREWIND, NOUNLOAD, STATS = 10
        """
        cursor.execute(sql, (backup_file, backup_set_name))
        self._drain_sql_results(cursor)

    def _is_backup_access_denied(self, exc: Exception) -> bool:
        text = str(exc).lower()
        return (
            "cannot open backup device" in text
            and "access is denied" in text
            and ("(3201)" in text or "operating system error 5" in text)
        )

    def _get_sql_default_backup_dir(self, cursor) -> str:
        cursor.execute("SELECT CAST(SERVERPROPERTY('InstanceDefaultBackupPath') AS nvarchar(4000))")
        row = cursor.fetchone()
        value = str(row[0]).strip() if row and row[0] else ""
        if not value:
            raise RuntimeError("SQL Server varsayılan backup klasörü bulunamadı.")
        return value

    def _copy_backup_to_target(self, source_file: str, target_file: str) -> str:
        os.makedirs(os.path.dirname(target_file), exist_ok=True)
        shutil.copy2(source_file, target_file)
        if not self._wait_for_file(target_file):
            raise RuntimeError(f"Kopyalanan SQL backup dosyası oluşmadı: {target_file}")
        return target_file

    def _emit_progress(self, progress_callback: ProgressCallback, percent: int, message: str) -> None:
        if progress_callback is None:
            return
        try:
            progress_callback(max(0, min(100, int(percent))), str(message or "").strip())
        except Exception:
            pass

    def _copy_file_with_progress(
        self,
        source_file: str,
        target_file: str,
        *,
        progress_callback: ProgressCallback = None,
        start_percent: int = 0,
        end_percent: int = 100,
        status_prefix: str = "",
        chunk_size: int = 4 * 1024 * 1024,
    ) -> str:
        if not source_file or not os.path.isfile(source_file):
            raise FileNotFoundError(f"Kaynak dosya bulunamadı: {source_file}")

        os.makedirs(os.path.dirname(target_file), exist_ok=True)
        total_size = max(0, int(os.path.getsize(source_file)))
        range_size = max(0, int(end_percent) - int(start_percent))
        prefix = str(status_prefix or "").strip()

        self._emit_progress(progress_callback, start_percent, prefix or "Kopyalama hazırlanıyor")

        if total_size <= 0:
            shutil.copy2(source_file, target_file)
            if not self._wait_for_file(target_file):
                raise RuntimeError(f"Kopyalanan dosya oluşmadı: {target_file}")
            self._emit_progress(progress_callback, end_percent, f"{prefix} tamamlandı".strip())
            return target_file

        copied = 0
        with open(source_file, "rb") as src, open(target_file, "wb") as dst:
            while True:
                chunk = src.read(chunk_size)
                if not chunk:
                    break
                dst.write(chunk)
                copied += len(chunk)
                ratio = copied / total_size if total_size else 1.0
                percent = start_percent + int(range_size * ratio)
                if prefix:
                    message = f"{prefix} %{max(0, min(100, int(ratio * 100)))}"
                else:
                    message = f"Kopyalanıyor %{max(0, min(100, int(ratio * 100)))}"
                self._emit_progress(progress_callback, percent, message)
            dst.flush()

        shutil.copystat(source_file, target_file)
        if not self._wait_for_file(target_file):
            raise RuntimeError(f"Kopyalanan dosya oluşmadı: {target_file}")
        self._emit_progress(progress_callback, end_percent, f"{prefix} tamamlandı".strip())
        return target_file

    # ------------------------------------------------------------------
    # Listeleme
    # ------------------------------------------------------------------
    def list_backups(self, db_type: str) -> List[BackupEntry]:
        items: List[BackupEntry] = []
        seen_paths: set[str] = set()

        for folder in self._iter_candidate_dirs(db_type):
            if not os.path.isdir(folder):
                continue

            for name in os.listdir(folder):
                path = os.path.join(folder, name)
                if not os.path.isfile(path):
                    continue

                if not self._matches_backup_extension(db_type, name):
                    continue

                norm_path = os.path.normcase(os.path.abspath(path))
                if norm_path in seen_paths:
                    continue
                seen_paths.add(norm_path)
                items.append(self._make_backup_entry(db_type, path))

        try:
            items.sort(
                key=lambda x: os.path.getmtime(x.file_path) if os.path.exists(x.file_path) else 0,
                reverse=True,
            )
        except Exception:
            items.sort(key=lambda x: x.file_name.lower(), reverse=True)

        return items

    # ------------------------------------------------------------------
    # SQL bağlantısı (autocommit)
    # ------------------------------------------------------------------
    def _get_sql_autocommit_conn(self, db_manager, database: Optional[str] = None):
        if db_manager is None:
            raise ValueError("db_manager gerekli")

        conn = None

        # Öncelik: veritabanı seçilebilen, bağımsız raw bağlantı üret.
        if hasattr(db_manager, "_connect_sql_with_driver") and hasattr(db_manager, "_resolve_sql_driver"):
            try:
                conn = db_manager._connect_sql_with_driver(
                    db_manager._resolve_sql_driver(),
                    autocommit=True,
                    database=database,
                    mars=False,
                )
            except Exception:
                conn = None

        if conn is None and not hasattr(db_manager, "get_sql_conn"):
            raise RuntimeError("db_manager.get_sql_conn bulunamadı")

        # Bazı db_manager sürümlerinde autocommit parametresi destekleniyor.
        if conn is None:
            try:
                conn = db_manager.get_sql_conn(autocommit=True)
            except TypeError:
                conn = db_manager.get_sql_conn()

        if conn is None:
            raise RuntimeError("SQL bağlantısı alınamadı")

        try:
            conn.autocommit = True
        except Exception:
            pass

        return conn

    # ------------------------------------------------------------------
    # SQL SERVER BACKUP
    # ------------------------------------------------------------------
    def backup_sqlserver_db(
        self,
        db_manager,
        sql_db_name: Optional[str] = None,
        backup_name_prefix: Optional[str] = None,
        progress_callback: ProgressCallback = None,
    ) -> str:
        """
        SQL Server veritabanı yedeği alır.
        BACKUP DATABASE transaction içinde çalışmaz; autocommit=True gerekir.
        """
        if db_manager is None:
            raise ValueError("db_manager gerekli")

        db_name = sql_db_name or getattr(db_manager, "sql_database", None) or "movedb"
        if not re.match(r'^[A-Za-z0-9_\-\.]+$', db_name):
            raise ValueError(f"Geçersiz veritabanı adı: {db_name!r}")
        prefix = backup_name_prefix or db_name
        stamp = self._now_stamp()
        backup_dir = self._resolve_output_dir("sqlserver")
        os.makedirs(backup_dir, exist_ok=True)
        backup_file = os.path.join(backup_dir, f"{prefix}_{stamp}.bak")
        self._emit_progress(progress_callback, 5, "SQL yedeği hazırlanıyor")

        conn = None
        cur = None
        try:
            self._emit_progress(progress_callback, 18, "SQL bağlantısı açılıyor")
            conn = self._get_sql_autocommit_conn(db_manager)
            cur = conn.cursor()

            backup_set_name = f"{db_name}_full_backup_{stamp}"
            try:
                self._emit_progress(progress_callback, 35, "SQL backup komutu çalıştırılıyor")
                self._run_backup_sql(cur, db_name, backup_file, backup_set_name)
            except Exception as exc:
                if not self._is_backup_access_denied(exc):
                    raise

                logger = logging.getLogger(__name__)
                sql_default_dir = self._get_sql_default_backup_dir(cur)
                fallback_file = os.path.join(sql_default_dir, f"{prefix}_{stamp}.bak")
                logger.warning(
                    "SQL backup hedef dizinine yazılamadı, varsayılan SQL backup klasörüne düşülüyor: %s",
                    sql_default_dir,
                )
                self._emit_progress(progress_callback, 48, "SQL varsayılan backup klasörüne yazılıyor")
                self._run_backup_sql(cur, db_name, fallback_file, backup_set_name)

                if not self._wait_for_file(fallback_file):
                    raise RuntimeError(f"SQL backup dosyası SQL varsayılan klasöründe oluşmadı: {fallback_file}")

                try:
                    copied_file = self._copy_file_with_progress(
                        fallback_file,
                        backup_file,
                        progress_callback=progress_callback,
                        start_percent=76,
                        end_percent=98,
                        status_prefix="SQL yedek dosyası kopyalanıyor",
                    )
                    self._emit_progress(progress_callback, 100, "SQL yedeği tamamlandı")
                    return copied_file
                finally:
                    try:
                        os.remove(fallback_file)
                    except Exception:
                        pass

            self._emit_progress(progress_callback, 82, "SQL backup dosyası doğrulanıyor")
            if not self._wait_for_file(backup_file):
                raise RuntimeError(f"SQL backup dosyası oluşmadı: {backup_file}")

            self._emit_progress(progress_callback, 100, "SQL yedeği tamamlandı")
            return backup_file

        finally:
            try:
                if cur is not None:
                    cur.close()
            except Exception:
                pass
            try:
                if conn is not None:
                    conn.close()
            except Exception:
                pass

    # ------------------------------------------------------------------
    # SQL SERVER RESTORE
    # ------------------------------------------------------------------
    def restore_sqlserver_db(
        self,
        db_manager,
        backup_file_path: str,
        sql_db_name: Optional[str] = None,
        progress_callback: ProgressCallback = None,
    ) -> None:
        """
        SQL Server veritabanını .bak dosyasından geri yükler.
        RESTORE DATABASE de transaction içinde çalışmaz; autocommit=True gerekir.
        """
        if not backup_file_path or not os.path.isfile(backup_file_path):
            raise FileNotFoundError(f"Backup dosyası bulunamadı: {backup_file_path}")

        if db_manager is None:
            raise ValueError("db_manager gerekli")

        db_name = sql_db_name or getattr(db_manager, "sql_database", None) or "movedb"
        if not re.match(r'^[A-Za-z0-9_\-\.]+$', db_name):
            raise ValueError(f"Geçersiz veritabanı adı: {db_name!r}")

        conn = None
        cur = None
        conn_ctx = None
        temp_restore_file = None
        try:
            self._emit_progress(progress_callback, 5, "SQL geri yükleme hazırlanıyor")
            try:
                if hasattr(db_manager, "close_all"):
                    db_manager.close_all()
            except Exception:
                pass

            self._emit_progress(progress_callback, 15, "SQL bağlantıları kapatılıyor")
            if hasattr(db_manager, "sql_conn"):
                conn_ctx = db_manager.sql_conn(autocommit=True, database="master")
                conn = conn_ctx.__enter__()
            else:
                conn = self._get_sql_autocommit_conn(db_manager, database="master")
            cur = conn.cursor()
            cur.execute("USE [master]")
            self._drain_sql_results(cur)
            self._emit_progress(progress_callback, 28, "SQL master veritabanına geçildi")
            cur.execute("SELECT DB_NAME()")
            current_db = cur.fetchone()
            current_db_name = str(current_db[0]).strip().lower() if current_db and current_db[0] else ""
            if current_db_name != "master":
                raise RuntimeError(
                    f"RESTORE için 'master' bağlantısı gerekli, mevcut bağlantı: {current_db_name or '(bos)'}"
                )

            self._emit_progress(progress_callback, 40, "Hedef veritabanı tek kullanıcı moduna alınıyor")
            cur.execute(f"ALTER DATABASE [{db_name}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE")
            self._drain_sql_results(cur)

            restore_sql = f"""
            RESTORE DATABASE [{db_name}]
            FROM DISK = ?
            WITH REPLACE, RECOVERY, STATS = 10
            """
            try:
                self._emit_progress(progress_callback, 58, "SQL geri yükleme komutu çalıştırılıyor")
                cur.execute(restore_sql, (backup_file_path,))
                self._drain_sql_results(cur)
            except Exception as exc:
                if not self._is_backup_access_denied(exc):
                    raise

                logger = logging.getLogger(__name__)
                sql_default_dir = self._get_sql_default_backup_dir(cur)
                temp_restore_file = os.path.join(sql_default_dir, os.path.basename(backup_file_path))
                logger.warning(
                    "SQL restore kaynak dosyasına erişemedi, dosya varsayılan SQL backup klasörüne kopyalanıyor: %s",
                    sql_default_dir,
                )
                self._copy_file_with_progress(
                    backup_file_path,
                    temp_restore_file,
                    progress_callback=progress_callback,
                    start_percent=62,
                    end_percent=80,
                    status_prefix="Restore dosyası SQL klasörüne kopyalanıyor",
                )
                if not self._wait_for_file(temp_restore_file):
                    raise RuntimeError(f"Restore için geçici SQL backup dosyası oluşmadı: {temp_restore_file}")
                self._emit_progress(progress_callback, 82, "SQL geri yükleme komutu çalıştırılıyor")
                cur.execute(restore_sql, (temp_restore_file,))
                self._drain_sql_results(cur)

            self._emit_progress(progress_callback, 92, "Veritabanı çok kullanıcılı moda alınıyor")
            cur.execute(f"ALTER DATABASE [{db_name}] SET MULTI_USER")
            self._drain_sql_results(cur)

            try:
                if hasattr(db_manager, "reconnect_sql"):
                    db_manager.reconnect_sql()
            except Exception:
                pass
            self._emit_progress(progress_callback, 100, "SQL geri yükleme tamamlandı")

        finally:
            # restore patlasa bile multi_user'a dönmeyi bir kez daha dene
            try:
                if cur is not None:
                    cur.execute(f"ALTER DATABASE [{db_name}] SET MULTI_USER")
                    self._drain_sql_results(cur)
            except Exception:
                pass

            try:
                if cur is not None:
                    cur.close()
            except Exception:
                pass
            try:
                if temp_restore_file and os.path.exists(temp_restore_file):
                    os.remove(temp_restore_file)
            except Exception:
                pass
            try:
                if conn is not None:
                    conn.close()
            except Exception:
                pass
            try:
                if conn_ctx is not None:
                    conn_ctx.__exit__(None, None, None)
            except Exception:
                pass

    # ------------------------------------------------------------------
    # FIREBIRD BACKUP
    # ------------------------------------------------------------------
    def backup_firebird_db(
        self,
        original_path: str,
        backup_name_prefix: str = "firebird",
        progress_callback: ProgressCallback = None,
    ) -> str:
        """
        Firebird için basit dosya kopyası yedeği alır.
        """
        if not original_path or not os.path.isfile(original_path):
            raise FileNotFoundError(f"Firebird kaynak dosyası bulunamadı: {original_path}")

        stamp = self._now_stamp()
        ext = os.path.splitext(original_path)[1] or ".fdb"
        backup_dir = self._resolve_output_dir("firebird")
        os.makedirs(backup_dir, exist_ok=True)
        backup_file = os.path.join(backup_dir, f"{backup_name_prefix}_{stamp}{ext}")
        self._emit_progress(progress_callback, 5, "Firebird yedeği hazırlanıyor")
        return self._copy_file_with_progress(
            original_path,
            backup_file,
            progress_callback=progress_callback,
            start_percent=10,
            end_percent=100,
            status_prefix="Firebird yedeği alınıyor",
        )

    # ------------------------------------------------------------------
    # FIREBIRD RESTORE
    # ------------------------------------------------------------------
    def restore_firebird_db(
        self,
        backup_file_path: str,
        original_path: str,
        make_safety_copy: bool = True,
        progress_callback: ProgressCallback = None,
    ) -> None:
        """
        Firebird veritabanını seçilen yedek dosyasıyla değiştirir.
        """
        if not backup_file_path or not os.path.isfile(backup_file_path):
            raise FileNotFoundError(f"Backup dosyası bulunamadı: {backup_file_path}")

        if not original_path:
            raise ValueError("original_path gerekli")

        target_dir = os.path.dirname(original_path)
        if target_dir:
            os.makedirs(target_dir, exist_ok=True)
        self._emit_progress(progress_callback, 5, "Firebird geri yükleme hazırlanıyor")

        if make_safety_copy and os.path.exists(original_path):
            stamp = self._now_stamp()
            safety_file = f"{original_path}.pre_restore_{stamp}"
            self._copy_file_with_progress(
                original_path,
                safety_file,
                progress_callback=progress_callback,
                start_percent=10,
                end_percent=38,
                status_prefix="Mevcut Firebird dosyası yedekleniyor",
            )

        self._copy_file_with_progress(
            backup_file_path,
            original_path,
            progress_callback=progress_callback,
            start_percent=42,
            end_percent=100,
            status_prefix="Firebird geri yükleniyor",
        )

        if not os.path.exists(original_path):
            raise RuntimeError(f"Firebird restore başarısız: {original_path}")

    # ------------------------------------------------------------------
    # Genel backup
    # ------------------------------------------------------------------
    def create_backup(
        self,
        db_type: str,
        db_manager=None,
        original_path: str = "",
        sql_db_name: Optional[str] = None,
        progress_callback: ProgressCallback = None,
    ) -> str:
        db_type = (db_type or "").strip().lower()

        if db_type == "sqlserver":
            return self.backup_sqlserver_db(
                db_manager=db_manager,
                sql_db_name=sql_db_name,
                progress_callback=progress_callback,
            )

        if db_type == "firebird":
            return self.backup_firebird_db(
                original_path=original_path,
                progress_callback=progress_callback,
            )

        raise ValueError(f"Desteklenmeyen db_type: {db_type}")

    # ------------------------------------------------------------------
    # Genel restore
    # ------------------------------------------------------------------
    def restore_backup(
        self,
        db_type: str,
        backup_file_path: str,
        original_path: str = "",
        make_safety_copy: bool = True,
        db_manager=None,
        sql_db_name: Optional[str] = None,
        progress_callback: ProgressCallback = None,
    ) -> None:
        db_type = (db_type or "").strip().lower()

        if db_type == "sqlserver":
            self.restore_sqlserver_db(
                db_manager=db_manager,
                backup_file_path=backup_file_path,
                sql_db_name=sql_db_name,
                progress_callback=progress_callback,
            )
            return

        if db_type == "firebird":
            self.restore_firebird_db(
                backup_file_path=backup_file_path,
                original_path=original_path,
                make_safety_copy=make_safety_copy,
                progress_callback=progress_callback,
            )
            return

        raise ValueError(f"Desteklenmeyen db_type: {db_type}")

    # ------------------------------------------------------------------
    # Dışarı aktarma
    # ------------------------------------------------------------------
    def export_backup(self, backup_file_path: str, destination_dir: str) -> str:
        if not backup_file_path or not os.path.isfile(backup_file_path):
            raise FileNotFoundError(f"Yedek dosyası bulunamadı: {backup_file_path}")

        if not destination_dir:
            raise ValueError("destination_dir gerekli")

        os.makedirs(destination_dir, exist_ok=True)

        dst = os.path.join(destination_dir, os.path.basename(backup_file_path))
        shutil.copy2(backup_file_path, dst)

        if not os.path.exists(dst):
            raise RuntimeError(f"Dışa aktarma başarısız: {dst}")

        return dst

    # ------------------------------------------------------------------
    # İçeri aktarma
    # ------------------------------------------------------------------
    def import_backup(self, db_type: str, source_file_path: str) -> str:
        if not source_file_path or not os.path.isfile(source_file_path):
            raise FileNotFoundError(f"Kaynak dosya bulunamadı: {source_file_path}")

        folder = self._get_dir_for_type(db_type)
        os.makedirs(folder, exist_ok=True)

        dst = os.path.join(folder, os.path.basename(source_file_path))
        shutil.copy2(source_file_path, dst)

        if not os.path.exists(dst):
            raise RuntimeError(f"İçe aktarma başarısız: {dst}")

        return dst

    # ------------------------------------------------------------------
    # Otomatik Yedekleme (Auto Backup) - EKLENDİ
    # ------------------------------------------------------------------
    def backup_all(
        self,
        db_manager,
        sql_db_name: str,
        firebird_path: str,
        progress_callback: ProgressCallback = None,
    ) -> dict:
        """
        Hem SQL Server hem Firebird yedeği al (Otomatik yedekleme için)
        
        Args:
            db_manager: SQL bağlantı yöneticisi
            sql_db_name: SQL Server veritabanı adı
            firebird_path: Firebird .fdb dosya yolu
            
        Returns:
            dict: {"sqlserver": bool/str, "firebird": bool/str, "error": str|None}
                  sqlserver/firebird değerleri başarılı ise dosya yolu, 
                  başarısız ise False olur
        """
        results = {
            "sqlserver": False,
            "firebird": False,
            "error": None
        }
        
        logger = logging.getLogger(__name__)
        
        try:
            self._emit_progress(progress_callback, 0, "Toplu yedek hazırlanıyor")
            # 1. SQL Server Yedeği
            try:
                sql_file = self.backup_sqlserver_db(
                    db_manager=db_manager,
                    sql_db_name=sql_db_name,
                    progress_callback=(
                        (lambda p, m: self._emit_progress(progress_callback, min(49, int(p * 0.49)), f"SQL Server - {m}"))
                        if progress_callback else None
                    ),
                )
                results["sqlserver"] = sql_file
                logger.info("Otomatik SQL yedeği alındı: %s", sql_file)
            except Exception as e:
                results["sqlserver"] = False
                logger.error("SQL Server otomatik yedekleme hatası: %s", e)
            
            # 2. Firebird Yedeği
            try:
                if firebird_path and os.path.exists(firebird_path):
                    fb_file = self.backup_firebird_db(
                        original_path=firebird_path,
                        backup_name_prefix="firebird_auto",
                        progress_callback=(
                            (lambda p, m: self._emit_progress(progress_callback, 50 + min(49, int(p * 0.49)), f"Firebird - {m}"))
                            if progress_callback else None
                        ),
                    )
                    results["firebird"] = fb_file
                    logger.info("Otomatik Firebird yedeği alındı: %s", fb_file)
                else:
                    results["firebird"] = False
                    logger.warning("Firebird dosyası bulunamadı: %s", firebird_path)
            except Exception as e:
                results["firebird"] = False
                logger.error("Firebird otomatik yedekleme hatası: %s", e)
            
            # Hata kontrolü
            if not results["sqlserver"] and not results["firebird"]:
                results["error"] = "SQL Server ve Firebird yedeklemeleri başarısız oldu"
            elif not results["sqlserver"]:
                results["error"] = "SQL Server yedekleme başarısız (Firebird OK)"
            elif not results["firebird"]:
                results["error"] = "Firebird yedekleme başarısız (SQL Server OK)"
            else:
                results["error"] = None
                self._emit_progress(progress_callback, 100, "Toplu yedek tamamlandı")

        except Exception as e:
            results["error"] = str(e)
            logger.exception("backup_all genel hatası")
            
        return results
