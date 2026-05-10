# db_manager.py — v4 (Firebird timeout hatası düzeltildi)

from __future__ import annotations

from contextlib import contextmanager
import logging
import os
import threading
import time
from typing import Dict, Iterator, Optional, List, Set, Any
from dataclasses import dataclass, field
from collections import deque

try:
    import pyodbc  # type: ignore
except Exception as exc:
    pyodbc = None
    _pyodbc_import_error = exc
else:
    _pyodbc_import_error = None

try:
    import fdb  # type: ignore
except Exception:
    fdb = None

logger = logging.getLogger('core.db_manager')

# ============================================================
# KONFİGÜRASYON
# ============================================================

SQL_DRIVER_CANDIDATES = [
    # MODEKS SAFE FIX:
    # Sadece gerçek SQL Server driverları.
    # Access / Excel / dBASE / Firebird ODBC driverları SQL Server için ASLA denenmez.
    # Eski SQL Server kurulumlarında 17 genelde daha stabil olduğu için önce denenir.
    'ODBC Driver 17 for SQL Server',
    'ODBC Driver 18 for SQL Server',
    'ODBC Driver 13.1 for SQL Server',
    'ODBC Driver 13 for SQL Server',
    'SQL Server Native Client 11.0',
    'SQL Server',
]

DEFAULT_SQL_TIMEOUT = 30
DEFAULT_SQL_QUERY_TIMEOUT = 120
DEFAULT_FIREBIRD_TIMEOUT = 30
MAX_CONNECTION_AGE = 600  # 10 dakika
CONNECTION_POOL_SIZE = 15


# ============================================================
# DATA CLASSES
# ============================================================

@dataclass
class ConnectionMetrics:
    """Bağlantı metrikleri"""
    created_at: float = field(default_factory=time.time)
    last_used: float = field(default_factory=time.time)
    query_count: int = 0
    error_count: int = 0
    
    @property
    def age(self) -> float:
        return time.time() - self.created_at
    
    @property
    def idle_time(self) -> float:
        return time.time() - self.last_used


@dataclass
class PooledConnection:
    """Havuzdaki bağlantı wrapper'ı"""
    conn: Any
    metrics: ConnectionMetrics
    in_use: bool = False
    thread_id: Optional[int] = None


# ============================================================
# YARDIMCI FONKSİYONLAR
# ============================================================

def _cfg(name: str, default=None):
    """Konfigürasyon değeri al"""
    try:
        from config import Config
        return getattr(Config, name, default)
    except Exception:
        return os.getenv(name, default)


def _cfg_bool(name: str, default: bool = False) -> bool:
    """Bool konfigürasyon değeri al"""
    value = _cfg(name, None)
    if value in (None, ''):
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {'1', 'true', 'yes', 'on'}


def _normalize_driver_name(name: str | None) -> str:
    """Driver adını normalize et"""
    value = str(name or '').strip()
    if value.startswith('{') and value.endswith('}'):
        value = value[1:-1].strip()
    return value


def _expand_driver_alias(name: str | None) -> List[str]:
    """Driver alias'ını genişlet"""
    value = _normalize_driver_name(name)
    if not value:
        return []
    
    alias_map = {
        '18': 'ODBC Driver 18 for SQL Server',
        '17': 'ODBC Driver 17 for SQL Server',
        '13': 'ODBC Driver 13 for SQL Server',
        '13.1': 'ODBC Driver 13.1 for SQL Server',
    }
    
    if value in alias_map:
        return [alias_map[value], value]
    return [value]


def _is_real_sql_server_driver(name: str | None) -> bool:
    """
    Sadece gerçek SQL Server ODBC driverlarını kabul eder.
    Access / Excel / dBASE / Firebird gibi driverlar SQL bağlantı denemesinde kullanılmaz.
    """
    n = _normalize_driver_name(name).lower()
    if not n:
        return False

    bad_words = (
        'access', 'excel', 'text', 'csv', 'dbase', 'dbf',
        'firebird', 'interbase', 'mysql', 'postgres', 'postgresql',
        'sqlite', 'oracle', 'mariadb',
    )
    if any(bad in n for bad in bad_words):
        return False

    good_exact = {
        'odbc driver 18 for sql server',
        'odbc driver 17 for sql server',
        'odbc driver 13.1 for sql server',
        'odbc driver 13 for sql server',
        'sql server native client 11.0',
        'sql server',
    }
    return n in good_exact


def _dedupe_preserve_order(items: List[str]) -> List[str]:
    seen: Set[str] = set()
    result: List[str] = []
    for item in items:
        value = _normalize_driver_name(item)
        if not value:
            continue
        key = value.lower()
        if key in seen:
            continue
        seen.add(key)
        result.append(value)
    return result


# ============================================================
# CONNECTION POOL
# ============================================================

class SQLConnectionPool:
    """Thread-safe SQL Server bağlantı havuzu"""
    
    def __init__(self, db_manager: 'DatabaseManager', max_size: int = CONNECTION_POOL_SIZE):
        self.db_manager = db_manager
        self.max_size = max_size
        self._pool: deque[PooledConnection] = deque()
        self._lock = threading.RLock()
        self._condition = threading.Condition(self._lock)
        self._total_created = 0
        self._total_reused = 0
        self._total_active = 0  # idle + in-use toplam bağlantı sayısı
        self._closed = False
        
    def _create_connection(self) -> PooledConnection:
        """Yeni bağlantı oluştur"""
        conn = self.db_manager._connect_sql_with_driver(
            self.db_manager._resolve_sql_driver(),
            autocommit=False,
            database=None,
            mars=True
        )
        self._total_created += 1
        self._total_active += 1
        return PooledConnection(
            conn=conn,
            metrics=ConnectionMetrics()
        )
    
    def acquire(self, timeout: float = 3.0) -> PooledConnection:
        """Havuzdan bağlantı al"""
        with self._condition:
            if self._closed:
                raise RuntimeError("Connection pool is closed")
            
            deadline = time.time() + timeout
            
            while True:
                # Mevcut boş bağlantıları kontrol et
                # MODEKS FIX: deque.remove() O(n); index-based pop() kullan
                found_idx = -1
                for i, pc in enumerate(self._pool):
                    if not pc.in_use and pc.metrics.age < MAX_CONNECTION_AGE:
                        found_idx = i
                        break
                
                if found_idx >= 0:
                    pc = self._pool[found_idx]
                    # Bağlantı sağlık kontrolü
                    if self.db_manager._is_sql_alive(pc.conn):
                        pc.in_use = True
                        pc.thread_id = threading.get_ident()
                        pc.metrics.last_used = time.time()
                        self._total_reused += 1
                        # Havuzdan çıkar, kullanımda tut
                        del self._pool[found_idx]
                        return pc
                    else:
                        # Ölü bağlantı, kapat
                        self._close_connection(pc)
                        del self._pool[found_idx]
                        continue
                
                # Yeni bağlantı oluştur (toplam aktif < max_size ise)
                if self._total_active < self.max_size:
                    pc = self._create_connection()
                    pc.in_use = True
                    pc.thread_id = threading.get_ident()
                    return pc
                
                # Bekle (timeout varsa)
                remaining = deadline - time.time()
                if remaining <= 0:
                    raise TimeoutError("Connection pool timeout")
                
                self._condition.wait(timeout=remaining)
    
    def release(self, pc: PooledConnection, is_broken: bool = False):
        """Bağlantıyı havuza geri ver"""
        with self._condition:
            if self._closed or is_broken:
                self._close_connection(pc)
                return
            
            pc.in_use = False
            pc.thread_id = None
            pc.metrics.last_used = time.time()
            self._pool.append(pc)
            self._condition.notify()
    
    def _close_connection(self, pc: PooledConnection):
        """Bağlantıyı kapat"""
        try:
            pc.conn.close()
        except Exception as e:
            logger.debug("Bağlantı kapatma hatası: %s", e)
        finally:
            self._total_active = max(0, self._total_active - 1)
    
    def close_all(self):
        """Tüm bağlantıları kapat"""
        with self._lock:
            self._closed = True
            for pc in list(self._pool):
                self._close_connection(pc)
            self._pool.clear()
    
    def get_stats(self) -> Dict[str, Any]:
        """Havuz istatistikleri"""
        with self._lock:
            idle = len(self._pool)
            return {
                'pool_size': idle,
                'max_size': self.max_size,
                'total_created': self._total_created,
                'total_reused': self._total_reused,
                'available': idle,
                'in_use': self._total_active - idle,
                'total_active': self._total_active,
            }


# ============================================================
# SQL CONN PROXY (Backward Compatible)
# ============================================================

class _SqlConnProxy:
    """
    Aynı isimle hem property hem function davranışı sağlar:
      - db.sql_conn.cursor()     -> mevcut thread bağlantısı
      - with db.sql_conn() as c  -> kısa ömürlü ayrı bağlantı (havuzdan)
    """
    def __init__(self, owner: 'DatabaseManager'):
        self.owner = owner

    def __call__(self, *, autocommit: bool = False, database: Optional[str] = None):
        return self.owner._sql_conn_context(autocommit=autocommit, database=database)

    def __getattr__(self, item):
        conn = self.owner.get_sql_conn()
        return getattr(conn, item)


# ============================================================
# MAIN DATABASE MANAGER
# ============================================================

class DatabaseManager:
    def __init__(self, use_pooling: bool = False):
        # SQL Server config
        self.server = _cfg('SQL_SERVER', r'.\SQLEXPRESS')
        self.database = _cfg('SQL_DATABASE', 'movedb')
        self.sql_driver = _normalize_driver_name(_cfg('SQL_DRIVER', 'ODBC Driver 17 for SQL Server'))
        self.sql_user = str(_cfg('SQL_USER', '') or '').strip()
        self.sql_password = str(_cfg('SQL_PASSWORD', '') or '')
        default_windows_auth = not bool(self.sql_user)
        self.use_windows_auth = _cfg_bool(
            'SQL_USE_WINDOWS_AUTH',
            _cfg_bool('SQL_TRUSTED', default_windows_auth),
        )
        self.sql_timeout = int(_cfg('SQL_CONNECT_TIMEOUT', _cfg('SQL_TIMEOUT', DEFAULT_SQL_TIMEOUT)) or DEFAULT_SQL_TIMEOUT)
        self.sql_query_timeout = int(
            _cfg('SQL_QUERY_TIMEOUT', max(DEFAULT_SQL_QUERY_TIMEOUT, self.sql_timeout)) or
            max(DEFAULT_SQL_QUERY_TIMEOUT, self.sql_timeout)
        )

        # Firebird config
        self.firebird_path = _cfg('FIREBIRD_DB_PATH', r'C:\MDSABLON_BG\VERESIYE\VERESIYEDATA.FDB')
        self.firebird_user = _cfg('FIREBIRD_USER', 'SYSDBA')
        self.firebird_password = _cfg('FIREBIRD_PASSWORD', 'masterkey')
        self.firebird_charset = _cfg('FIREBIRD_CHARSET', 'WIN1254')
        # Firebird timeout kullanılmıyor - fdb modülü desteklemiyor
        self.firebird_timeout = 30  # Bilgi amaçlı

        # Threading
        self._lock = threading.RLock()
        self._thread_local = threading.local()
        self._thread_sql_conns: Dict[int, Any] = {}
        self._sql_conn_obj = None
        
        # Connection pooling
        self._use_pooling = use_pooling
        self._pool: Optional[SQLConnectionPool] = SQLConnectionPool(self) if use_pooling else None
        
        # Firebird (not thread-safe, main thread only)
        self._firebird_conn_obj = None
        self._firebird_lock = threading.RLock()
        self.firebird_conn = None

        # Caching
        self._available_drivers_cache: Optional[List[str]] = None
        self._resolved_sql_driver: Optional[str] = None
        self._logged_sql_driver: Optional[str] = None
        
        # Monitoring
        self._query_times: deque = deque(maxlen=100)
        self._error_counts: Dict[str, int] = {}

        # Public API
        self.sql_conn = _SqlConnProxy(self)

    # ------------------------------------------------------------------
    # PYODBC / DRIVER MANAGEMENT
    # ------------------------------------------------------------------
    def _require_pyodbc(self):
        if pyodbc is None:
            raise RuntimeError(
                "pyodbc modülü bulunamadı. Lütfen `pip install pyodbc` kurun."
            ) from _pyodbc_import_error

    def _available_sql_drivers(self) -> List[str]:
        if self._available_drivers_cache is None:
            self._require_pyodbc()
            try:
                raw = list(pyodbc.drivers())
            except Exception:
                raw = []
            self._available_drivers_cache = [_normalize_driver_name(x) for x in raw if str(x).strip()]
        return self._available_drivers_cache

    def _driver_candidates(self) -> List[str]:
        """
        SQL Server bağlantısı için denenecek driver listesi.

        MODEKS SAFE FIX:
        - Kurulu ODBC driverları içinde Access / Excel / dBASE / Firebird görünebilir.
        - Bunlar SQL Server driverı değildir.
        - Bu fonksiyon artık sadece gerçek SQL Server driverlarını döndürür.
        """
        available = self._available_sql_drivers_safe()
        available_map = {
            _normalize_driver_name(x).lower(): _normalize_driver_name(x)
            for x in available
            if _normalize_driver_name(x)
        }

        candidates: List[str] = []

        # 1) .env / Config içindeki SQL_DRIVER önce denenir ama sadece gerçek SQL driver ise.
        for item in _expand_driver_alias(self.sql_driver):
            normalized = _normalize_driver_name(item)
            if not normalized:
                continue

            key = normalized.lower()
            if _is_real_sql_server_driver(normalized):
                candidates.append(available_map.get(key, normalized))
            else:
                logger.warning(
                    "SQL_DRIVER='%s' SQL Server driver degil, atlandi.",
                    normalized,
                )

        # 2) Tercihli SQL Server driver sırası.
        for item in SQL_DRIVER_CANDIDATES:
            normalized = _normalize_driver_name(item)
            if not _is_real_sql_server_driver(normalized):
                continue
            key = normalized.lower()
            if key in available_map:
                candidates.append(available_map[key])

        # 3) Kurulu listede tercih listesi dışında kalan gerçek SQL driver varsa ekle.
        for item in available:
            normalized = _normalize_driver_name(item)
            if _is_real_sql_server_driver(normalized):
                candidates.append(normalized)

        candidates = _dedupe_preserve_order(candidates)

        if not candidates:
            logger.error(
                "Hic SQL Server ODBC driver bulunamadi. Kurulu ODBC driverlar: %s",
                ", ".join(available) if available else "(bos)",
            )

        return candidates

    def _available_sql_drivers_safe(self) -> List[str]:
        try:
            return self._available_sql_drivers() or []
        except Exception:
            return []

    def _resolve_sql_driver(self, force: bool = False) -> str:
        """
        Kullanılacak SQL Server driverını çöz.
        Sadece gerçek SQL Server driverları arasından seçim yapar.
        """
        if self._resolved_sql_driver and not force:
            return self._resolved_sql_driver

        candidates = self._driver_candidates()
        if candidates:
            self._resolved_sql_driver = candidates[0]
            return self._resolved_sql_driver

        raise RuntimeError(
            "SQL Server ODBC driver bulunamadi. "
            "ODBC Driver 17 for SQL Server veya ODBC Driver 18 for SQL Server kurulmali."
        )

    # ------------------------------------------------------------------
    # CONNECTION STRING & BUILDERS
    # ------------------------------------------------------------------
    def _build_sql_conn_str(
        self,
        driver_name: Optional[str] = None,
        database: Optional[str] = None,
        mars: bool = True
    ) -> str:
        driver = _normalize_driver_name(driver_name or self._resolve_sql_driver())
        if not _is_real_sql_server_driver(driver):
            raise RuntimeError(f"SQL Server driver olmayan ODBC driver reddedildi: {driver}")

        driver_part = '{' + driver + '}'
        parts = [
            f'DRIVER={driver_part}',
            f'SERVER={self.server}',
            f'DATABASE={database or self.database}',
        ]

        if self.use_windows_auth or not self.sql_user:
            parts.append('Trusted_Connection=yes')
        else:
            parts.append(f'UID={self.sql_user}')
            parts.append(f'PWD={self.sql_password}')

        if mars:
            parts.append('MARS_Connection=yes')

        # ODBC Driver 18 varsayılan Encrypt=yes davranışı yüzünden eski SQL Serverlarda
        # sertifika hatası verebilir. .env ile yönetilebilir; varsayılan no.
        encrypt_value = str(_cfg('SQL_ENCRYPT', 'no') or 'no').strip().lower()
        trust_cert = str(_cfg('SQL_TRUST_SERVER_CERTIFICATE', 'yes') or 'yes').strip().lower()

        if encrypt_value in {'1', 'true', 'yes', 'on', 'mandatory'}:
            parts.append('Encrypt=yes')
        elif encrypt_value in {'strict'}:
            parts.append('Encrypt=strict')
        else:
            parts.append('Encrypt=no')

        if trust_cert in {'1', 'true', 'yes', 'on'}:
            parts.append('TrustServerCertificate=yes')

        return ';'.join(parts) + ';'


    def _connect_sql_with_driver(
        self,
        driver_name: str,
        *,
        autocommit: bool = False,
        database: Optional[str] = None,
        mars: bool = True
    ):
        """Raw connection oluştur (pooling dışı)"""
        self._require_pyodbc()
        return pyodbc.connect(
            self._build_sql_conn_str(driver_name=driver_name, database=database, mars=mars),
            timeout=self.sql_timeout,
            autocommit=autocommit,
        )

    # ------------------------------------------------------------------
    # CONNECTION HEALTH & MONITORING
    # ------------------------------------------------------------------
    _SQL_ALIVE_CACHE_TTL = 30  # saniye

    def _is_sql_alive(self, conn) -> bool:
        if conn is None:
            return False
        cache_entry = getattr(self._thread_local, '_sql_alive_cache', None)
        if cache_entry is not None:
            cached_conn, cached_result, cached_time = cache_entry
            if cached_conn is conn and (time.time() - cached_time) < self._SQL_ALIVE_CACHE_TTL:
                return cached_result
        try:
            cur = conn.cursor()
            cur.execute('SELECT 1')
            cur.fetchone()
            cur.close()
            result = True
        except Exception:
            result = False
        self._thread_local._sql_alive_cache = (conn, result, time.time())
        return result

    def _record_query_time(self, duration: float, operation: str):
        """Sorgu süresini kaydet"""
        self._query_times.append({
            'duration': duration,
            'operation': operation,
            'timestamp': time.time()
        })

    def _record_error(self, error_type: str):
        """Hata sayacını artır"""
        self._error_counts[error_type] = self._error_counts.get(error_type, 0) + 1

    # ------------------------------------------------------------------
    # SQL SERVER CONNECTION (Thread-Safe with Pooling)
    # ------------------------------------------------------------------
    def connect_sql_server(self, force: bool = False) -> Any:
        """
        Thread-safe SQL Server bağlantısı al.
        Pooling aktifse havuzdan, değilse yeni bağlantı oluşturur.
        """
        # Thread-local kontrol
        current = getattr(self._thread_local, 'sql_conn', None)
        if current is not None and not force and self._is_sql_alive(current):
            return current
        
        # Eski bağlantıyı temizle
        if current is not None:
            self._cleanup_thread_connection()
        
        # Pooling aktif mi?
        if self._use_pooling and self._pool:
            try:
                pc = self._pool.acquire(timeout=3.0)
                # Pooled connection'ı thread-local'a kaydet
                self._register_thread_conn(pc.conn)
                # Geri verme mekanizması için pool reference kaydet
                self._thread_local._pooled_conn = pc
                return pc.conn
            except TimeoutError:
                logger.warning("Connection pool timeout, falling back to direct connection")
        
        # Direkt bağlantı (fallback)
        return self._connect_direct_sql()

    def _connect_direct_sql(self) -> Any:
        """Direkt yeni bağlantı oluştur"""
        self._require_pyodbc()
        
        last_error = None
        for driver_name in self._driver_candidates():
            try:
                logger.debug(
                    'SQL Server bağlantı denemesi: server=%s db=%s driver=%s',
                    self.server, self.database, driver_name
                )
                
                conn = self._connect_sql_with_driver(driver_name, autocommit=False)
                
                # Timeout ayarı
                try:
                    conn.timeout = max(self.sql_query_timeout, self.sql_timeout)
                except Exception as e:
                    logger.debug("Bağlantı timeout ayarlanamadı: %s", e)
                
                self._resolved_sql_driver = driver_name
                
                # Logging (bir kere)
                if self._logged_sql_driver != driver_name:
                    logger.info(
                        'SQL Server bağlantısı: driver=%s, connect_timeout=%ss, query_timeout=%ss',
                        driver_name, self.sql_timeout, self.sql_query_timeout
                    )
                    self._logged_sql_driver = driver_name
                
                return self._register_thread_conn(conn)
                
            except Exception as exc:
                last_error = exc
                logger.debug('Driver denemesi başarısız: %s', driver_name, exc_info=True)
                continue
        
        raise RuntimeError(
            f'SQL Server bağlantısı kurulamadı. Denenen: {", ".join(self._driver_candidates())}'
        ) from last_error

    def _register_thread_conn(self, conn) -> Any:
        """Bağlantıyı thread-local olarak kaydet"""
        key = threading.get_ident()
        self._thread_local.sql_conn = conn
        with self._lock:
            self._thread_sql_conns[key] = conn
            if threading.current_thread() is threading.main_thread():
                self._sql_conn_obj = conn
        return conn

    def _cleanup_thread_connection(self):
        """Thread-local bağlantıyı temizle"""
        current = getattr(self._thread_local, 'sql_conn', None)
        pooled = getattr(self._thread_local, '_pooled_conn', None)

        if pooled and self._pool:
            is_broken = not self._is_sql_alive(current)
            self._pool.release(pooled, is_broken)
            self._thread_local._pooled_conn = None
        elif current:
            try:
                current.close()
            except Exception as e:
                logger.debug("Thread bağlantısı kapatma hatası: %s", e)

        with self._lock:
            self._thread_sql_conns.pop(threading.get_ident(), None)
        self._thread_local.sql_conn = None

    def get_sql_conn(self) -> Any:
        """Mevcut thread için SQL bağlantısı al"""
        return self.connect_sql_server(force=False)

    def configure_cursor_timeout(self, cursor, timeout: Optional[int] = None):
        """Cursor için sorgu zaman aşımı uygula."""
        try:
            cursor.timeout = int(timeout or self.sql_query_timeout)
        except Exception as e:
            logger.debug("Cursor timeout ayarlanamadı: %s", e)
        return cursor

    def get_sql_connection(self) -> Any:
        """Alias for get_sql_conn"""
        return self.get_sql_conn()

    def reconnect_sql(self) -> Any:
        """SQL bağlantısını yenile"""
        return self.connect_sql_server(force=True)

    def ping_sql(self) -> bool:
        """SQL bağlantı sağlık kontrolü"""
        try:
            conn = self.connect_sql_server(force=False)
            return self._is_sql_alive(conn)
        except Exception:
            logger.exception('SQL ping başarısız')
            return False

    def is_sql_connected(self) -> bool:
        """Bağlantı aktif mi?"""
        try:
            conn = getattr(self._thread_local, 'sql_conn', None)
            return self._is_sql_alive(conn)
        except Exception:
            return False

    # ------------------------------------------------------------------
    # FIREBIRD CONNECTION (Main Thread Only - Not Thread-Safe)
    # ------------------------------------------------------------------
    def connect_firebird(self, force: bool = False) -> Optional[Any]:
        """
        Firebird bağlantısı (main thread only).
        fdb modülü thread-safe değildir!
        """
        if fdb is None:
            logger.warning('Firebird driver (fdb) yüklü değil.')
            return None
        
        # Sadece main thread!
        if threading.current_thread() is not threading.main_thread():
            logger.warning('Firebird bağlantısı sadece main thread\'de kullanılabilir!')
            return None

        with self._firebird_lock:
            # Mevcut bağlantıyı kontrol et
            if self._firebird_conn_obj is not None and not force:
                try:
                    cur = self._firebird_conn_obj.cursor()
                    cur.execute('SELECT 1 FROM RDB$DATABASE')
                    cur.fetchone()
                    cur.close()
                    self.firebird_conn = self._firebird_conn_obj
                    return self._firebird_conn_obj
                except Exception:
                    self._cleanup_firebird()

            # Yeni bağlantı
            self._cleanup_firebird()
            
            logger.info('Firebird bağlantısı: %s', self.firebird_path)
            
            if not os.path.exists(self.firebird_path):
                logger.warning('Firebird dosyası bulunamadı: %s', self.firebird_path)
                return None

            try:
                # 🔴 TIMEOUT PARAMETRESİ KALDIRILDI - fdb desteklemiyor
                self._firebird_conn_obj = fdb.connect(
                    dsn=self.firebird_path,
                    user=self.firebird_user,
                    password=self.firebird_password,
                    charset=self.firebird_charset,
                    # timeout=self.firebird_timeout,  # KALDIRILDI
                )
                self.firebird_conn = self._firebird_conn_obj
                logger.info('Firebird bağlantısı kuruldu.')
                return self._firebird_conn_obj
                
            except Exception as e:
                logger.error('Firebird bağlantı hatası: %s', e)
                return None

    def _cleanup_firebird(self):
        """Firebird bağlantısını temizle"""
        try:
            if self._firebird_conn_obj:
                self._firebird_conn_obj.close()
        except Exception:
            pass
        finally:
            self._firebird_conn_obj = None
            self.firebird_conn = None

    def get_firebird_conn(self) -> Optional[Any]:
        """Firebird bağlantısı al"""
        return self.connect_firebird(force=False)

    def get_firebird_connection(self) -> Optional[Any]:
        """Alias for get_firebird_conn"""
        return self.get_firebird_conn()

    def reconnect_firebird(self) -> Optional[Any]:
        """Firebird bağlantısını yenile"""
        return self.connect_firebird(force=True)

    def ping_firebird(self) -> bool:
        """Firebird sağlık kontrolü - SADECE main thread"""
        if fdb is None:
            return False
        
        # 🔴 Sadece main thread'de çalıştır
        if threading.current_thread() is not threading.main_thread():
            logger.debug("Firebird ping atlandı (main thread değil)")
            return True  # Varsayalım ki sağlıklı
        
        try:
            conn = self.connect_firebird(force=False)
            if conn is None:
                return False
            cur = conn.cursor()
            cur.execute('SELECT 1 FROM RDB$DATABASE')
            cur.fetchone()
            cur.close()
            return True
        except Exception:
            logger.exception('Firebird ping başarısız')
            return False

    def is_firebird_connected(self) -> bool:
        """Firebird bağlı mı?"""
        return self.ping_firebird()

    # ------------------------------------------------------------------
    # CONTEXT MANAGERS
    # ------------------------------------------------------------------
    @contextmanager
    def _sql_conn_context(
        self,
        *,
        autocommit: bool = False,
        database: Optional[str] = None
    ) -> Iterator[Any]:
        """
        Kısa ömürlü SQL bağlantı context manager'ı.
        Havuz kullanmaz, her zaman yeni bağlantı oluşturur.
        """
        self._require_pyodbc()
        
        conn = None
        last_error = None
        
        for driver_name in self._driver_candidates():
            try:
                conn = self._connect_sql_with_driver(
                    driver_name,
                    autocommit=autocommit,
                    database=database,
                    mars=False
                )
                self._resolved_sql_driver = driver_name
                try:
                    conn.timeout = 60
                except Exception:
                    pass
                break
                
            except Exception as exc:
                last_error = exc
                logger.debug('Kısa ömürlü bağlantı başarısız: %s', driver_name, exc_info=True)
        
        if conn is None:
            raise RuntimeError(
                f'Kısa ömürlü SQL bağlantısı kurulamadı: {", ".join(self._driver_candidates())}'
            ) from last_error

        start_time = time.time()
        try:
            yield conn
            if not autocommit:
                conn.commit()
            self._record_query_time(time.time() - start_time, 'context_manager')
            
        except Exception as e:
            if not autocommit:
                try:
                    conn.rollback()
                except Exception:
                    pass
            self._record_error(type(e).__name__)
            raise
            
        finally:
            try:
                conn.close()
            except Exception:
                pass

    @contextmanager
    def sql_cursor(
        self,
        *,
        autocommit: bool = False,
        database: Optional[str] = None
    ) -> Iterator[Any]:
        """Cursor context manager'ı"""
        with self.sql_conn(autocommit=autocommit, database=database) as conn:
            cur = self.configure_cursor_timeout(conn.cursor())
            try:
                yield cur
            finally:
                try:
                    cur.close()
                except Exception:
                    pass

    # ------------------------------------------------------------------
    # LIFECYCLE
    # ------------------------------------------------------------------
    def connect_all(self):
        """Tüm bağlantıları başlat"""
        self.connect_sql_server()
        self.connect_firebird()
        return self

    def close_all(self):
        """Tüm bağlantıları kapat"""
        with self._lock:
            # SQL connections
            if self._pool:
                self._pool.close_all()
            
            for key, conn in list(self._thread_sql_conns.items()):
                try:
                    conn.close()
                except Exception:
                    pass
                finally:
                    self._thread_sql_conns.pop(key, None)
            
            self._thread_local.sql_conn = None
            self._sql_conn_obj = None
            
            # Firebird
            self._cleanup_firebird()

    def get_stats(self) -> Dict[str, Any]:
        """Veritabanı yöneticisi istatistikleri"""
        stats = {
            'sql': {
                'connected': self.is_sql_connected(),
                'driver': self._resolved_sql_driver,
                'pooling': self._use_pooling,
            },
            'firebird': {
                'connected': self.is_firebird_connected(),
                'path': self.firebird_path,
            },
            'errors': dict(self._error_counts),
        }
        
        if self._pool:
            stats['sql']['pool'] = self._pool.get_stats()
        
        if self._query_times:
            times = [x['duration'] for x in self._query_times]
            stats['performance'] = {
                'avg_query_time': sum(times) / len(times),
                'max_query_time': max(times),
                'min_query_time': min(times),
                'total_queries': len(times),
            }
        
        return stats

    # BUG-06 FIX: backup_restore_form ve backup_take_form getattr(db, 'sql_database')
    # kullanıyor; DatabaseManager'da self.database var ama sql_database yok → alias ekle.
    @property
    def sql_database(self) -> str:
        """self.database için geriye dönük uyumlu alias (BUG-06 fix)."""
        return self.database

    @sql_database.setter
    def sql_database(self, value: str):
        self.database = value


# ============================================================
# PERFORMANS İYİLEŞTİRMELERİ
# ============================================================

class QueryCache:
    """Basit SQL sorgu sonucu önbelleği"""
    def __init__(self, ttl_seconds: float = 30.0):
        self._cache: dict[tuple, tuple] = {}
        self._ttl = ttl_seconds

    def get(self, key: tuple) -> tuple | None:
        if key in self._cache:
            result, timestamp = self._cache[key]
            if time.time() - timestamp < self._ttl:
                return result
            del self._cache[key]
        return None

    def set(self, key: tuple, result: tuple):
        self._cache[key] = (result, time.time())

    def clear(self):
        self._cache.clear()


_query_cache = QueryCache(ttl_seconds=15.0)


def cache_query_result(cache_key: tuple, query_func, *args, **kwargs):
    """Önbelleklenmiş sorgu çalıştır"""
    cached = _query_cache.get(cache_key)
    if cached is not None:
        return cached

    result = query_func(*args, **kwargs)
    _query_cache.set(cache_key, (result,))
    return result


def invalidate_query_cache():
    """Önbelleği temizle"""
    _query_cache.clear()


# ============================================================
# BACKWARD COMPATIBLE API
# ============================================================

def create_db_manager(use_pooling: bool = False) -> DatabaseManager:
    """Factory fonksiyonu"""
    return DatabaseManager(use_pooling=use_pooling)
