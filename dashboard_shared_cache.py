from __future__ import annotations
# core/dashboard_shared_cache.py
# Process'ler arası paylaşımlı cache — JSON dosyası üzerinden.
# 10 farklı RDP kullanıcısı aynı cache dosyasını okur/yazar.
# API mevcut kodla %100 uyumlu — hiçbir dashboard dosyasına dokunmana gerek yok.

import json
import os
import hashlib
import tempfile
import threading
import time
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

# ── Ayarlar ────────────────────────────────────────────────────────────────
# Cache dosyası: tüm kullanıcıların erişebildiği ortak bir klasör olmalı.
# Örnek: sunucuda "C:\modeks_cache" gibi bir klasör oluştur ve buraya yaz.
# Varsayılan: uygulamanın yanındaki "cache" klasörü (RDP'de tüm kullanıcılar
# aynı path'i kullanıyorsa bu yeterli).
_BASE_DIR = Path(__file__).resolve().parent.parent
_CACHE_DIR = _BASE_DIR / "cache"
_CACHE_FILE = _CACHE_DIR / "dashboard_shared_cache.json"

# Process içi bellek cache — dosyaya her sorgu için gitmeyelim.
# Her process kendi kopyasını tutar, TTL dolunca dosyadan tazer.
_MEM_CACHE: dict[str, tuple[datetime, Any]] = {}
_MEM_LOCK = threading.RLock()

# Dosyaya yazma kilidi (aynı process içindeki thread'ler için)
_FILE_LOCK = threading.Lock()

# Dosyadan okuma sıklığı — her X saniyede bir dosyayı kontrol et
_FILE_CHECK_INTERVAL = 10  # saniye
_last_file_check: dict[str, datetime] = {}

_MAX_ITEMS = 128  # cache'de tutulacak max anahtar sayısı
_LOCK_STALE_SECONDS = 180


def _key_to_str(key) -> str:
    """Tuple key'i JSON-safe stringe dönüştür."""
    return json.dumps(list(key), ensure_ascii=False, sort_keys=True)


def _ensure_cache_dir():
    _CACHE_DIR.mkdir(parents=True, exist_ok=True)


def _lock_path_for_key(cache_key: str) -> Path:
    digest = hashlib.sha1(cache_key.encode("utf-8", errors="ignore")).hexdigest()
    return _CACHE_DIR / f"{digest}.lock"


def _acquire_process_lock(cache_key: str) -> Path | None:
    """Aynı cache key için process'ler arası basit dosya kilidi al."""
    try:
        _ensure_cache_dir()
        path = _lock_path_for_key(cache_key)
        if path.exists():
            try:
                age = time.time() - path.stat().st_mtime
                if age > _LOCK_STALE_SECONDS:
                    path.unlink(missing_ok=True)
            except Exception:
                pass
        fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(f"{os.getpid()};{datetime.now().isoformat()}")
        return path
    except FileExistsError:
        return None
    except Exception:
        return None


def _release_process_lock(path: Path | None):
    if path is None:
        return
    try:
        path.unlink(missing_ok=True)
    except Exception:
        pass


def _read_file_cache() -> dict:
    """Dosyadaki tüm cache'i oku. Hata olursa boş dict döner."""
    try:
        if not _CACHE_FILE.exists():
            return {}
        with _CACHE_FILE.open("r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write_file_cache(data: dict):
    """Cache'i dosyaya atomik olarak yaz (geçici dosya → rename)."""
    try:
        _ensure_cache_dir()
        # Atomik yazma: önce geçici dosya, sonra rename
        fd, tmp_path = tempfile.mkstemp(dir=_CACHE_DIR, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, default=str)
            os.replace(tmp_path, _CACHE_FILE)
        except Exception:
            try:
                os.unlink(tmp_path)
            except Exception:
                pass
            raise
    except Exception:
        pass  # Cache yazma hatası sessizce geçilir


def _serialize_value(value: Any) -> Any:
    """Python nesnesini JSON-safe formata dönüştür."""
    try:
        # Önce direkt JSON serializasyonunu dene
        json.dumps(value)
        return value
    except (TypeError, ValueError):
        # datetime ve diğer tipler için str'ye dönüştür
        return _deep_serialize(value)


def _deep_serialize(obj):
    if isinstance(obj, datetime):
        return {"__datetime__": obj.isoformat()}
    if isinstance(obj, dict):
        return {k: _deep_serialize(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_deep_serialize(i) for i in obj]
    try:
        json.dumps(obj)
        return obj
    except (TypeError, ValueError):
        return str(obj)


def _deep_deserialize(obj):
    if isinstance(obj, dict):
        if "__datetime__" in obj:
            try:
                return datetime.fromisoformat(obj["__datetime__"])
            except Exception:
                return obj
        return {k: _deep_deserialize(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_deep_deserialize(i) for i in obj]
    return obj


# ── Public API (mevcut kodla birebir uyumlu) ────────────────────────────────

def get_dashboard_cache(key, ttl_seconds: int | float | None = None):
    """Cache'den değer oku. Yoksa veya TTL dolmuşsa None döner."""
    cache_key = _key_to_str(tuple(key))
    now = datetime.now()

    # 1) Önce process içi bellek cache'ine bak
    with _MEM_LOCK:
        item = _MEM_CACHE.get(cache_key)
        if item is not None:
            created_at, value = item
            age = (now - created_at).total_seconds()
            if ttl_seconds is None or age <= float(ttl_seconds):
                return deepcopy(value)
            else:
                _MEM_CACHE.pop(cache_key, None)

    # 2) Dosyadan oku (her _FILE_CHECK_INTERVAL saniyede bir)
    last_check = _last_file_check.get(cache_key)
    if last_check is None or (now - last_check).total_seconds() > _FILE_CHECK_INTERVAL:
        _last_file_check[cache_key] = now
        file_data = _read_file_cache()
        entry = file_data.get(cache_key)
        if entry:
            try:
                created_at = datetime.fromisoformat(entry["created_at"])
                age = (now - created_at).total_seconds()
                if ttl_seconds is None or age <= float(ttl_seconds):
                    value = _deep_deserialize(entry["value"])
                    # Bellek cache'ine de al
                    with _MEM_LOCK:
                        _MEM_CACHE[cache_key] = (created_at, value)
                    return deepcopy(value)
            except Exception:
                pass

    return None


def set_dashboard_cache(key, value):
    """Değeri hem bellek hem dosya cache'ine yaz."""
    cache_key = _key_to_str(tuple(key))
    now = datetime.now()
    serialized = _serialize_value(value)

    # Bellek cache'ine yaz
    with _MEM_LOCK:
        _MEM_CACHE[cache_key] = (now, deepcopy(value))
        # Max item kontrolü
        if len(_MEM_CACHE) > _MAX_ITEMS:
            oldest = min(_MEM_CACHE, key=lambda k: _MEM_CACHE[k][0])
            _MEM_CACHE.pop(oldest, None)

    # Dosyaya yaz
    with _FILE_LOCK:
        file_data = _read_file_cache()
        file_data[cache_key] = {
            "created_at": now.isoformat(),
            "value": serialized,
        }
        # Max item kontrolü
        if len(file_data) > _MAX_ITEMS:
            oldest_key = min(
                file_data,
                key=lambda k: file_data[k].get("created_at", ""),
            )
            file_data.pop(oldest_key, None)
        _write_file_cache(file_data)


def clear_dashboard_cache(prefix=None):
    """Cache'i temizle (tüm veya prefix ile başlayanları)."""
    with _MEM_LOCK:
        if prefix is None:
            _MEM_CACHE.clear()
        else:
            prefix_str = _key_to_str(tuple(prefix))[:20]  # prefix eşleşmesi için
            for k in list(_MEM_CACHE.keys()):
                if k.startswith(prefix_str[:10]):
                    _MEM_CACHE.pop(k, None)

    with _FILE_LOCK:
        if prefix is None:
            _write_file_cache({})
        else:
            file_data = _read_file_cache()
            prefix_str = _key_to_str(tuple(prefix))[:20]
            for k in list(file_data.keys()):
                if k.startswith(prefix_str[:10]):
                    file_data.pop(k, None)
            _write_file_cache(file_data)


# Single-flight: aynı anda sadece bir process/thread hesaplasın
_INFLIGHT: dict[str, threading.Event] = {}
_INFLIGHT_LOCK = threading.Lock()


def get_or_compute_dashboard_cache(
    key,
    producer: Callable[[], Any],
    ttl_seconds: int | float | None = None,
    wait_timeout: float = 45.0,
) -> tuple[Any, str]:
    """
    Paylaşımlı cache ile single-flight hesaplama.

    1) Bellek veya dosya cache'inde varsa döner (cache_hit)
    2) Başka bir thread/process hesaplıyorsa bekler (shared_wait)
    3) Hiçbiri yoksa producer'ı çalıştırır (computed)
    """
    cache_key = _key_to_str(tuple(key))

    # Önce cache'e bak
    cached = get_dashboard_cache(key, ttl_seconds)
    if cached is not None:
        return cached, "cache"

    # Single-flight: bu process içinde aynı key hesaplanıyorsa bekle
    created_here = False
    with _INFLIGHT_LOCK:
        ev = _INFLIGHT.get(cache_key)
        if ev is None:
            ev = threading.Event()
            _INFLIGHT[cache_key] = ev
            created_here = True

    if not created_here:
        # Başka thread hesaplıyor, bekle
        ev.wait(wait_timeout)
        cached = get_dashboard_cache(key, ttl_seconds)
        if cached is not None:
            return cached, "shared_wait"
        # Timeout veya hata — kendimiz hesapla

    process_lock = _acquire_process_lock(cache_key)
    if process_lock is None:
        deadline = time.time() + float(wait_timeout)
        while time.time() < deadline:
            time.sleep(0.35)
            with _MEM_LOCK:
                _MEM_CACHE.pop(cache_key, None)
            _last_file_check.pop(cache_key, None)
            cached = get_dashboard_cache(key, ttl_seconds)
            if cached is not None:
                with _INFLIGHT_LOCK:
                    ev = _INFLIGHT.pop(cache_key, None)
                    if ev:
                        ev.set()
                return cached, "process_wait"
        process_lock = _acquire_process_lock(cache_key)

    try:
        value = producer()
        set_dashboard_cache(key, value)
        return deepcopy(value), "computed"
    finally:
        _release_process_lock(process_lock)
        with _INFLIGHT_LOCK:
            ev = _INFLIGHT.pop(cache_key, None)
            if ev:
                ev.set()
