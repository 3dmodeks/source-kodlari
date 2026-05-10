# core/model_loader.py
# MODELLER tablosundan model listesini okuyan yardımcı sınıf

import logging
logger = logging.getLogger(__name__)


class ModelLoader:
    """
    MODELLER tablosundan model adlarını okur (SQL Server).
    Uygulama açılışında bir kez yükler, sonra önbellekten döner.

    Kullanım:
        self.model_loader = ModelLoader(db_manager.sql_conn)
    """

    def __init__(self, sql_conn):
        self.conn = sql_conn
        self._models_cache = None

    def get_all_models(self):
        """Benzersiz model listesini döner (alfabetik)."""
        if self._models_cache is None:
            try:
                self._build_cache()
            except Exception as e:
                logger.exception("Model listesi oluşturulurken hata: %s", e)
                self._models_cache = []
        return self._models_cache

    def reload(self):
        """Fiyat/model güncellemesinden sonra yeniden yükle."""
        self._models_cache = None
        self._build_cache()

    def _build_cache(self):
        # self.conn: ya doğrudan pyodbc.Connection ya da DatabaseManager nesnesi olabilir
        conn = self.conn
        if conn is None:
            logger.error("ModelLoader: SQL bağlantısı yok")
            self._models_cache = []
            return
        # DatabaseManager nesnesi ise get_sql_conn() çağır
        if hasattr(conn, "get_sql_conn"):
            conn = conn.get_sql_conn()
        if conn is None:
            logger.error("ModelLoader: SQL bağlantısı alınamadı")
            self._models_cache = []
            return

        cur = conn.cursor()
        try:
            # Sadece model adı sütununu çek — SELECT * yerine
            # ORG-04 FIX: ORDER BY Alan1 DB'de sırala → models.sort() gereksiz, tutarlı sonuç
            cur.execute("SELECT Alan1 FROM MODELLER WHERE Alan1 IS NOT NULL ORDER BY Alan1")
            rows = cur.fetchall()
        except Exception as e:
            logger.exception("ModelLoader sorgu hatası: %s", e)
            self._models_cache = []
            return
        finally:
            cur.close()

        models = []
        seen = set()
        for row in rows:
            val = row[0]
            if not val:
                continue
            name = str(val).strip()
            if name and name not in seen:
                seen.add(name)
                models.append(name)

        # ORG-04 FIX: ORDER BY Alan1 ile DB sıralaması kullanılıyor, sort() gereksiz
        logger.info("ModelLoader: %d model yüklendi", len(models))
        self._models_cache = models