from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import secrets
from typing import Optional

logger = logging.getLogger(__name__)


def _get_config_attr(attr_name, default=None):
    try:
        from config import Config
        return getattr(Config, attr_name, default)
    except Exception:
        return default


def legacy_sha256_hash(password: str) -> str:
    return hashlib.sha256((password or "").strip().encode("utf-8")).hexdigest()


def pbkdf2_hash(password: str, *, rounds: Optional[int] = None, salt: Optional[bytes] = None) -> str:
    rounds = int(rounds or _get_config_attr("PASSWORD_HASH_ROUNDS", 390000))
    salt = salt or secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", (password or "").strip().encode("utf-8"), salt, rounds)
    s_salt = base64.urlsafe_b64encode(salt).decode("ascii").rstrip("=")
    s_hash = base64.urlsafe_b64encode(dk).decode("ascii").rstrip("=")
    return f"pbkdf2_sha256${rounds}${s_salt}${s_hash}"


def hash_password(password: str) -> str:
    scheme = str(_get_config_attr("PASSWORD_HASH_SCHEME", "pbkdf2_sha256")).lower()
    if scheme == "sha256":
        return legacy_sha256_hash(password)
    return pbkdf2_hash(password)


def verify_password(stored_value: str, plain_password: str) -> bool:
    stored = str(stored_value or "").strip()
    plain = (plain_password or "").strip()
    if not stored or not plain:
        return False
    if stored.startswith("pbkdf2_sha256$"):
        try:
            _, rounds_s, salt_s, _hash = stored.split("$", 3)
            rounds = int(rounds_s)
            salt = base64.urlsafe_b64decode(salt_s + "=" * (-len(salt_s) % 4))
            candidate = pbkdf2_hash(plain, rounds=rounds, salt=salt)
            return hmac.compare_digest(candidate, stored)
        except Exception:
            return False
    # Sadece legacy SHA-256 hash karşılaştırması — plaintext karşılaştırma kaldırıldı
    return hmac.compare_digest(stored.lower(), legacy_sha256_hash(plain).lower())


def migrate_password_if_needed(conn, username: str, plain_password: str) -> bool:
    """
    Eski plaintext veya SHA-256 sifreleri dogrulama sonrasi pbkdf2_sha256'ya yukseltir.
    """
    cur = None
    try:
        cur = conn.cursor()
        cur.execute("SELECT SIFRE FROM KULLANICILAR WHERE KULLANICI = ?", (username,))
        row = cur.fetchone()
        if not row:
            return False
        current = str(row[0] or "").strip()
        if not current or not (plain_password or "").strip():
            return False
        if current.startswith("pbkdf2_sha256$"):
            return False
        if len(current) == 64 and all(c in "0123456789abcdef" for c in current.lower()):
            # Legacy SHA-256 hash kontrolü
            if not hmac.compare_digest(current.lower(), legacy_sha256_hash(plain_password).lower()):
                return False
        else:
            # Bilinmeyen format — migration yapma
            return False

        cur.execute(
            "UPDATE KULLANICILAR SET SIFRE = ? WHERE KULLANICI = ?",
            (hash_password(plain_password), username),
        )
        conn.commit()
        logger.info("Sifre migration yapildi: %s", username)
        return True
    except Exception as exc:
        logger.warning("Sifre migration hatasi: %s", exc)
        return False
    finally:
        if cur:
            try:
                cur.close()
            except Exception as exc:
                logger.debug("Cursor kapatma hatasi: %s", exc)
