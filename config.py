"""Merkezi yapılandırma.

Varsayılanlar eski kurulumla uyumludur; istenirse ortam değişkenleri ile
override edilebilir. Böylece proje farklı bilgisayarlara taşındığında kodu
düzenlemeden çalıştırmak kolaylaşır.

.env dosyası varsa otomatik yüklenir (python-dotenv opsiyonel).
"""

from __future__ import annotations

import os
from pathlib import Path

# .env dosyasını yükle (python-dotenv kuruluysa)
try:
    from dotenv import load_dotenv
    import sys

    _env_paths = []

    # 1. C:\ProgramData\MODEKS\.env  — kurulum paketi buraya yazar, kısıtlama yok
    _env_paths.append(Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "MODEKS" / ".env")

    # 2. PyInstaller EXE'nin yanındaki .env
    if getattr(sys, 'frozen', False):
        _env_paths.append(Path(sys.executable).resolve().parent / ".env")

    # 3. Kaynak kodun yanındaki .env (geliştirme ortamı)
    _env_paths.append(Path(__file__).resolve().parent / ".env")

    # 4. Çalışma dizinindeki .env
    _env_paths.append(Path.cwd() / ".env")

    for _env_file in _env_paths:
        if _env_file.exists():
            load_dotenv(_env_file, override=True)
            break
except ImportError:
    pass


def _env(name: str, default: str | int | None = None):
    val = os.getenv(name)
    return default if val in (None, "") else val


def _env_bool(name: str, default: bool = False) -> bool:
    val = os.getenv(name)
    if val in (None, ""):
        return default
    return str(val).strip().lower() in {"1", "true", "yes", "on"}


def _root() -> Path:
    return Path(__file__).resolve().parent


def _appdata_root() -> Path:
    base = os.getenv("MDS_DATA_ROOT")
    if base:
        return Path(base).expanduser()
    if os.name == "nt":
        return Path(r"C:\MDSABLON_BG")
    return _root() / "runtime_data"


APP_ROOT = _root()
DATA_ROOT = _appdata_root()


class Config:
    # SQL Server
    SQL_SERVER = _env("SQL_SERVER", r".\SQLEXPRESS")
    SQL_DATABASE = _env("SQL_DATABASE", "movedb")
    SQL_DRIVER = _env("SQL_DRIVER", "ODBC Driver 17 for SQL Server")
    SQL_USER = _env("SQL_USER", "")
    SQL_PASSWORD = _env("SQL_PASSWORD", "")
    SQL_TRUSTED = _env("SQL_TRUSTED", "no" if SQL_USER else "yes")
    SQL_USE_WINDOWS_AUTH = _env_bool(
        "SQL_USE_WINDOWS_AUTH",
        str(SQL_TRUSTED).strip().lower() in {"1", "true", "yes", "on"},
    )
    SQL_CONNECT_TIMEOUT = int(_env("SQL_CONNECT_TIMEOUT", 5) or 5)
    SQL_QUERY_TIMEOUT = int(_env("SQL_QUERY_TIMEOUT", 120) or 120)

    # Firebird
    FIREBIRD_DB_PATH = _env("FIREBIRD_DB_PATH", str(DATA_ROOT / "VERESIYE" / "VERESIYEDATA.FDB"))
    FIREBIRD_USER = _env("FIREBIRD_USER", "SYSDBA")
    # ORG-05 FIX: Üretim ortamında .env dosyasında FIREBIRD_PASSWORD ayarlanmalı.
    # Fallback "masterkey" yalnızca geliştirme/test için geçerlidir.
    _fb_password = _env("FIREBIRD_PASSWORD", None)
    if _fb_password is None:
        if os.getenv("APP_ENV", "dev").lower() == "production":
            raise RuntimeError(
                "Üretim ortamında FIREBIRD_PASSWORD .env dosyasında ayarlanmalıdır! "
                "APP_ENV=production olarak ayarlandı ancak FIREBIRD_PASSWORD eksik."
            )
        _fb_password = "masterkey"  # yalnızca geliştirme/test için
    FIREBIRD_PASSWORD = _fb_password
    FIREBIRD_CHARSET = _env("FIREBIRD_CHARSET", "WIN1254")
    FIREBIRD_CONNECT_TIMEOUT = int(_env("FIREBIRD_CONNECT_TIMEOUT", 5) or 5)

    # Dosya yolları
    LOGO_PATH = _env("LOGO_PATH", str(DATA_ROOT / "LOGO" / "logo.png"))
    BACKUP_FOLDER = _env("BACKUP_FOLDER", str(DATA_ROOT / "YEDEKLER"))
    TEMPLATE_FOLDER = _env("TEMPLATE_FOLDER", str(DATA_ROOT / "SABLONLAR"))
    CSV_FOLDER = _env("CSV_FOLDER", str(DATA_ROOT / "CSV"))
    LOG_DIR = _env("LOG_DIR", str(APP_ROOT / "logs"))

    # Şifre / SMTP
    PASSWORD_HASH_SCHEME = _env("PASSWORD_HASH_SCHEME", "pbkdf2_sha256")
    PASSWORD_HASH_ROUNDS = int(_env("PASSWORD_HASH_ROUNDS", 390000) or 390000)

    SMTP_HOST = _env("SMTP_HOST", "smtp.gmail.com")
    SMTP_PORT = int(_env("SMTP_PORT", 587) or 587)

    SMTP_USER = _env("SMTP_USER", "") or _env("MAIL_USER", "")
    # SMTP_APP_PASSWORD öncelikli; yoksa SMTP_PASSWORD kullanılır.
    SMTP_APP_PASSWORD = _env("SMTP_APP_PASSWORD", "") or _env("SMTP_PASSWORD", "") or _env("MAIL_PASSWORD", "")
    SMTP_PASSWORD = SMTP_APP_PASSWORD  # geriye dönük uyumluluk

    GONDEREN = _env("GONDEREN", "") or _env("MAIL_FROM", "") or SMTP_USER
    ADMIN_MAIL = _env("ADMIN_MAIL", "") or _env("MAIL_TO", "") or SMTP_USER

    SMTP_TLS = True
    SMTP_USE_TLS = True

    # Telegram Bot
    TELEGRAM_BOT_TOKEN = _env("TELEGRAM_BOT_TOKEN", "") or _env("MODEKS_TELEGRAM_TOKEN", "")
    TELEGRAM_CHAT_ID = _env("TELEGRAM_CHAT_ID", "") or _env("MODEKS_TELEGRAM_CHAT_ID", "")

    # İşleyiş bayrakları
    ENFORCE_STOCK_SHORTAGE = str(_env("ENFORCE_STOCK_SHORTAGE", "0")).strip().lower() in {"1", "true", "yes"}
    MODEKS_VOICE_ASSISTANT = _env_bool("MODEKS_VOICE_ASSISTANT", True)
    MODEKS_VOSK_MODEL_PATH = _env("MODEKS_VOSK_MODEL_PATH", "")
    MODEKS_STT_PROVIDER = _env("MODEKS_STT_PROVIDER", "vosk")
    MODEKS_GROQ_STT_MODEL = _env("MODEKS_GROQ_STT_MODEL", "whisper-large-v3-turbo")
    MODEKS_GROQ_STT_PROMPT = _env("MODEKS_GROQ_STT_PROMPT", "")
    MODEKS_GROQ_STT_FALLBACK_VOSK = _env_bool("MODEKS_GROQ_STT_FALLBACK_VOSK", True)
    MODEKS_OPENAI_STT_MODEL = _env("MODEKS_OPENAI_STT_MODEL", "gpt-4o-mini-transcribe")
    MODEKS_OPENAI_STT_PROMPT = _env("MODEKS_OPENAI_STT_PROMPT", "")
    MODEKS_OPENAI_STT_FALLBACK_VOSK = _env_bool("MODEKS_OPENAI_STT_FALLBACK_VOSK", True)
    MODEKS_WAKE_AUTO_START = _env_bool("MODEKS_WAKE_AUTO_START", False)
    MODEKS_ASSISTANT_WEB_RESEARCH = _env_bool("MODEKS_ASSISTANT_WEB_RESEARCH", True)
    MODEKS_ASSISTANT_MEMORY = _env_bool("MODEKS_ASSISTANT_MEMORY", True)
    MODEKS_ASSISTANT_GROQ_CHAT = _env_bool("MODEKS_ASSISTANT_GROQ_CHAT", True)
    MODEKS_GROQ_CHAT_MODEL = _env("MODEKS_GROQ_CHAT_MODEL", "llama-3.3-70b-versatile")
    MODEKS_GROQ_CHAT_TEMPERATURE = _env("MODEKS_GROQ_CHAT_TEMPERATURE", "0.35")
    MODEKS_GROQ_CHAT_MAX_TOKENS = int(_env("MODEKS_GROQ_CHAT_MAX_TOKENS", 650) or 650)

    # BPlanner verisi yalnızca yerel offline arşivden okunur.
    BPLANNER_OFFLINE_DIR = _env(
        "BPLANNER_OFFLINE_DIR",
        r"C:\Users\3dmod\OneDrive\Desktop\MODEKS_BPLANNER_OFFLINE_EXPORT",
    )

    # Sistem ayarları
    RECONNECT_INTERVAL = int(_env("RECONNECT_INTERVAL", 8000) or 8000)
    DB_RETRY_COUNT = int(_env("DB_RETRY_COUNT", 3) or 3)
    DB_RETRY_DELAY = int(_env("DB_RETRY_DELAY", 2) or 2)


for _folder in [
    Path(Config.BACKUP_FOLDER),
    Path(Config.TEMPLATE_FOLDER),
    Path(Config.CSV_FOLDER),
    Path(Config.LOG_DIR),
]:
    try:
        _folder.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass


def _warn_missing_envs() -> None:
    """Warn if critical environment variables are not set.

    This is a fast-win to surface potential secret/config issues without
    hard-failing at runtime.
    """
    # Sadece production ortamında ve sadece gerçekten kritik secret'lar için uyar.
    if os.getenv("APP_ENV", "dev").lower() != "production":
        return
    required = [
        "FIREBIRD_PASSWORD",
    ]
    missing = [v for v in required if not os.getenv(v)]
    if missing:
        import warnings
        warnings.warn(
            "Missing environment variables (potential secrets): {}".format(
                ", ".join(missing)
            )
        )


_warn_missing_envs()
