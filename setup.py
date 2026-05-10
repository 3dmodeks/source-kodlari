# core/setup.py
# Tablo oluşturma, kolon ekleme ve veri düzeltme migrasyonları.
# main.py'de connect_all()'dan sonra bir kez çağrılır.

import logging
import re
logger = logging.getLogger(__name__)
from core.db_migrations import get_migrations

_VALID_IDENTIFIER = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')


def run_database_setup(db_manager) -> bool:
    conn = db_manager.get_sql_conn()
    if not conn:
        logger.error("setup: SQL bağlantısı yok.")
        return False

    migrations = get_migrations()

    # ORG-06 FIX: Trigger disable/enable — hata durumunda disabled_triggers listesi
    # korunuyor; re-enable bloğu disabled_triggers'a göre çalışır, bayrak üzerinden değil.
    cur = None
    triggers_disabled = False
    disabled_triggers_list = []
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT name FROM sys.triggers
            WHERE parent_id = OBJECT_ID('SIPARISLER') AND is_disabled = 0
        """)
        active_triggers = [row[0] for row in cur.fetchall()]
        if active_triggers:
            for tr in active_triggers:
                if not _VALID_IDENTIFIER.match(tr):
                    logger.warning("Geçersiz trigger adı atlandı: %r", tr)
                    continue
                try:
                    cur.execute(f"DISABLE TRIGGER [{tr}] ON SIPARISLER")
                    disabled_triggers_list.append(tr)
                    logger.debug("Trigger devre dışı: %s", tr)
                except Exception as tr_err:
                    logger.warning("Trigger devre dışı bırakılamadı [%s]: %s", tr, tr_err)
            if disabled_triggers_list:
                triggers_disabled = True
        conn.commit()
    except Exception as e:
        logger.warning("Tetikleyici devre dışı bırakma hatası: %s", e)
    finally:
        if cur is not None:
            try:
                cur.close()
            except Exception:
                pass
        cur = None

    ok = 0
    fail = 0
    for name, sql in migrations:
        try:
            # Cursor her seferinde yeni oluşturulmalı, eski kullanılmamalı
            cur = conn.cursor()
            cur.execute(sql.strip())
            conn.commit()
            logger.info("✓ %s", name)
            ok += 1
        except Exception as e:
            msg = str(e).lower()
            if any(x in msg for x in ("already", "duplicate", "zaten", "exists")):
                logger.debug("Atlandı (zaten var): %s", name)
                ok += 1
            else:
                logger.warning("Migration hatası [%s]: %s", name, e)
                fail += 1
        finally:
            if cur is not None:
                try:
                    cur.close()
                except Exception as e:
                    logger.debug("Cursor kapatma hatası: %s", e)

    # ORG-06 FIX: Tetikleyicileri yeniden aktif et — DB sorgusu yerine
    # başlangıçta disable ettiğimiz listeyi kullan (daha güvenli).
    if triggers_disabled and disabled_triggers_list:
        cur = None
        try:
            cur = conn.cursor()
            for tr in disabled_triggers_list:
                if not _VALID_IDENTIFIER.match(tr):
                    logger.warning("Geçersiz trigger adı atlandı: %r", tr)
                    continue
                try:
                    cur.execute(f"ENABLE TRIGGER [{tr}] ON SIPARISLER")
                    logger.debug("Trigger aktif: %s", tr)
                except Exception as tr_err:
                    logger.warning("Trigger aktif edilemedi [%s]: %s", tr, tr_err)
            conn.commit()
        except Exception as e:
            logger.warning("Tetikleyici yeniden aktif etme hatası: %s", e)
        finally:
            if cur is not None:
                try:
                    cur.close()
                except Exception:
                    pass

    logger.info("DB setup: %d başarılı, %d hatalı", ok, fail)
    return fail == 0
