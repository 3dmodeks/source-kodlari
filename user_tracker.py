# core/user_tracker.py
"""Sipariş kayıtlarına kullanıcı bilgisi ekler/günceller."""

import logging
import re

logger = logging.getLogger(__name__)


class UserTracker:
    """Sipariş ve Firebird kayıtlarına kullanıcı izleme bilgisi yazar."""

    def __init__(self, db_manager):
        self.db = db_manager

    @staticmethod
    def safe_trim(v) -> str:
        return str(v or "").strip()

    def infer_user_info(self, form) -> dict:
        kul = self.safe_trim(getattr(form, "kullanici", ""))
        ad  = self.safe_trim(getattr(form, "ad_soyad", ""))
        rol = self.safe_trim(getattr(form, "rol", "")) or "ofis"
        if kul:
            return {"kullanici": kul, "ad_soyad": ad, "rol": rol}
        try:
            _conn = self.db.get_sql_conn()
            if _conn is None:
                raise RuntimeError("SQL bağlantısı yok")
            cur = _conn.cursor()
            cur.execute("""
                SELECT TOP 1 ISNULL(KULLANICI,''), ISNULL(AD_SOYAD,''), ISNULL(ROL,'ofis')
                FROM KULLANICILAR
                WHERE AKTIF = 1
                ORDER BY ISNULL(SON_GIRIS, '1900-01-01') DESC, ID DESC
            """)
            row = cur.fetchone()
            try:
                cur.close()
            except Exception as e:
                logger.debug("Cursor kapatma hatası: %s", e)
            if row:
                kul = self.safe_trim(row[0])
                ad  = self.safe_trim(row[1])
                rol = self.safe_trim(row[2]) or rol
                if kul:
                    try:
                        form.kullanici = kul
                        form.ad_soyad  = ad
                        form.rol       = rol
                    except Exception as e:
                        logger.debug("Form kullanıcı bilgisi yazılamadı: %s", e)
                    return {"kullanici": kul, "ad_soyad": ad, "rol": rol}
        except Exception as e:
            logger.debug("infer_user_info SQL hatası: %s", e)
        return {"kullanici": kul, "ad_soyad": ad, "rol": rol}

    def user_display(self, form) -> str:
        info = self.infer_user_info(form)
        kul = self.safe_trim(info.get("kullanici"))
        ad  = self.safe_trim(info.get("ad_soyad"))
        if ad and kul:
            return f"{kul} / {ad}"
        return ad or kul or "-"

    def ensure_sql_order_user_columns(self) -> bool:
        try:
            conn = self.db.get_sql_conn()
            cur  = conn.cursor()
            cur.execute("""
                IF COL_LENGTH('SIPARISLER','KULLANICI') IS NULL
                    ALTER TABLE SIPARISLER ADD KULLANICI NVARCHAR(50);
                IF COL_LENGTH('SIPARISLER','KULLANICI_ADSOYAD') IS NULL
                    ALTER TABLE SIPARISLER ADD KULLANICI_ADSOYAD NVARCHAR(100);
                IF COL_LENGTH('SIPARISLER','ONAY_KULLANICI') IS NULL
                    ALTER TABLE SIPARISLER ADD ONAY_KULLANICI NVARCHAR(50);
                IF COL_LENGTH('SIPARISLER','ONAY_ADSOYAD') IS NULL
                    ALTER TABLE SIPARISLER ADD ONAY_ADSOYAD NVARCHAR(100);
            """)
            conn.commit()
            try:
                cur.close()
            except Exception:
                pass
            return True
        except Exception as e:
            logger.debug("SIPARISLER kullanıcı kolonları garanti altına alınamadı: %s", e)
            return False

    def write_user_to_orders(self, form, siparis_nolar=None, approved: bool = False) -> bool:
        siparis_nolar = [
            self.safe_trim(x) for x in (siparis_nolar or []) if self.safe_trim(x)
        ]
        if not siparis_nolar:
            return False
        if not self.ensure_sql_order_user_columns():
            return False

        info = self.infer_user_info(form)
        kul  = self.safe_trim(info.get("kullanici"))
        ad   = self.safe_trim(info.get("ad_soyad"))
        if not (kul or ad):
            return False

        conn = self.db.get_sql_conn()
        cur  = conn.cursor()
        try:
            for sip_no in siparis_nolar:
                cur.execute(
                    "UPDATE SIPARISLER SET KULLANICI=?, KULLANICI_ADSOYAD=? WHERE SIPARISNO=?",
                    (kul or None, ad or None, sip_no),
                )
                if approved:
                    cur.execute(
                        "UPDATE SIPARISLER SET ONAY_KULLANICI=?, ONAY_ADSOYAD=? WHERE SIPARISNO=?",
                        (kul or None, ad or None, sip_no),
                    )
            conn.commit()
            return True
        except Exception as e:
            try:
                conn.rollback()
            except Exception:
                pass
            logger.warning("Sipariş kullanıcı bilgisi SQL'e yazılamadı: %s", e)
            return False
        finally:
            try:
                cur.close()
            except Exception:
                pass

    @staticmethod
    def merge_user_note(base_text: str, user_display: str) -> str:
        base    = str(base_text or "").strip()
        display = str(user_display or "").strip()
        if not display:
            return base
        note    = f"KULLANICI: {display}"
        cleaned = re.sub(r"\s*\|\s*KULLANICI:\s*[^|]+", "", base, flags=re.IGNORECASE).strip(" |")
        return f"{cleaned} | {note}" if cleaned else note

    @staticmethod
    def get_firebird_columns(fb_conn, table_name: str = "SATISLAR") -> set:
        cols = set()
        try:
            cur = fb_conn.cursor()
            cur.execute(
                """
                SELECT TRIM(RDB$FIELD_NAME)
                FROM RDB$RELATION_FIELDS
                WHERE TRIM(RDB$RELATION_NAME) = ?
                """,
                (table_name.upper(),),
            )
            for row in cur.fetchall() or []:
                try:
                    cols.add(str(row[0] or "").strip().upper())
                except Exception:
                    pass
            try:
                cur.close()
            except Exception:
                pass
        except Exception as e:
            logger.debug("Firebird kolon listesi okunamadı (%s): %s", table_name, e)
        return cols

    def apply_user_to_firebird_record(self, form, base_result=None) -> dict:
        fb     = getattr(self.db, "firebird_conn", None)
        sip_no = self.safe_trim(getattr(form, "current_siparis_no", ""))
        if not fb or not sip_no:
            return base_result or {"ok": False, "message": "Firebird bağlantısı veya sipariş no yok."}

        info    = self.infer_user_info(form)
        kul     = self.safe_trim(info.get("kullanici"))
        ad      = self.safe_trim(info.get("ad_soyad"))
        display = self.user_display(form)

        _sql_conn = self.db.get_sql_conn()
        d = {}
        if _sql_conn is not None:
            sql_cur = _sql_conn.cursor()
            try:
                sql_cur.execute("SELECT * FROM SIPARISLER WHERE SIPARISNO = ?", (sip_no,))
                row = sql_cur.fetchone()
                if row:
                    d = dict(zip([c[0].upper() for c in sql_cur.description], row))
            except Exception as e:
                logger.debug("Sipariş verisi okunamadı (%s): %s", sip_no, e)
                d = {}
            finally:
                try:
                    sql_cur.close()
                except Exception as e:
                    logger.debug("Cursor kapatma hatası: %s", e)

        base_aciklama = f"{sip_no} - {self.safe_trim(d.get('ACIKLAMA'))}" if d else sip_no
        aciklama      = self.merge_user_note(base_aciklama, display)

        cols          = self.get_firebird_columns(fb, "SATISLAR")
        username_cols = [c for c in ("KULLANICI", "KULLANICI_ADI", "KULLANICIADI", "EKLEYEN") if c in cols]
        fullname_cols = [c for c in ("AD_SOYAD", "ADSOYAD", "KULLANICI_ADSOYAD") if c in cols]
        approver_cols = [c for c in ("ONAYLAYAN", "SATIS_TEMSILCISI", "PERSONEL") if c in cols]

        _valid_col = re.compile(r'^[A-Z_][A-Z0-9_]*$')
        assignments = ["ACIKLAMA = ?"]
        params      = [aciklama]
        for col in username_cols:
            if _valid_col.match(col):
                assignments.append(f"{col} = ?"); params.append(kul or None)
        for col in fullname_cols:
            if _valid_col.match(col):
                assignments.append(f"{col} = ?"); params.append(ad or None)
        for col in approver_cols:
            if _valid_col.match(col):
                assignments.append(f"{col} = ?"); params.append((ad or kul) or None)
        params.append(sip_no)

        fbc = None
        try:
            fbc = fb.cursor()
            fbc.execute(
                f"UPDATE SATISLAR SET {', '.join(assignments)} WHERE SATIS_NO = ?",
                tuple(params),
            )
            fb.commit()
        except Exception as e:
            logger.warning("Firebird kullanıcı bilgisi yazılamadı: %s", e)
        finally:
            if fbc is not None:
                try:
                    fbc.close()
                except Exception as e:
                    logger.debug("Firebird cursor kapatma hatası: %s", e)

        result = dict(base_result or {})
        result["kullanici"]         = kul
        result["kullanici_adsoyad"] = ad
        result["kullanici_display"] = display
        result["firebird_aciklama"] = aciklama
        return result
