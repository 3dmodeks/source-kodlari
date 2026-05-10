# telegram_bot_service.py — MODEKS Telegram Bot Servisi

import threading
import urllib.request
import urllib.parse
import urllib.error
import json
import time
import logging
from datetime import datetime, timedelta, date

logger = logging.getLogger("telegram_bot")

# ─── Ayarlar ───────────────────────────────────────────────
def _load_tg_config():
    try:
        from config import Config
        token   = getattr(Config, "TELEGRAM_BOT_TOKEN", "") or ""
        chat_id = getattr(Config, "TELEGRAM_CHAT_ID", "") or ""
    except Exception:
        import os
        token   = os.getenv("TELEGRAM_BOT_TOKEN", "") or ""
        chat_id = os.getenv("TELEGRAM_CHAT_ID", "") or ""
    return token, chat_id

TG_TOKEN, TG_CHAT_ID  = _load_tg_config()
RAPOR_SAATI           = 17   # Günlük rapor saati
SABAH_RAPOR_SAATI     = 8    # Geciken siparişler sabah raporu
TESLIMAT_UYARI_SAATI  = 9    # Bugün/yarın teslim edilecekler sabah raporu
DARBOGAZ_ESIK         = 15   # Bu sayının üstünde bekleyen varsa darboğaz bildirimi
KONTROL_ARALIK_SN     = 120  # Anlık bildirim kontrol aralığı (saniye)
KRITIK_HATA_COOLDOWN  = 300  # Aynı hatayı en fazla 5 dakikada bir gönder (sn)
# ───────────────────────────────────────────────────────────

KOMUTLAR = (
    "*MODEKS Bot Komutlari*\n"
    "================================\n"
    "*Gunluk Raporlar*\n"
    "/rapor      \\- Tam gunluk rapor\n"
    "/onay       \\- Onaylananlar\n"
    "/cnc        \\- CNC Kesim\n"
    "/etiket     \\- Etiket / Palet\n"
    "/tutkal     \\- Tutkal\n"
    "/membran    \\- Membran\n"
    "/paket      \\- Paketleme\n"
    "/sevk       \\- Sevk / Teslim\n"
    "/ekucret    \\- Ek Ucretler\n"
    "/satis      \\- Satislar\n"
    "\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\n"
    "*Siparis Sorgulama*\n"
    "/siparis \\<no\\>   \\- Siparis detay\n"
    "/musteri \\<ad\\>   \\- Musteri siparisleri\n"
    "/acil           \\- Acil siparisler\n"
    "/geciken        \\- Geciken siparisler\n"
    "\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\n"
    "*Uretim & Stok*\n"
    "/darb       \\- Darbogaz analizi\n"
    "/stok       \\- Stok durumu\n"
    "\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\\-\n"
    "*Mesaj*\n"
    "Komut olmayan mesaj → personel\n"
    "ekranlarinda kayar yazi olarak\n"
    "gosterilir\\.\n"
    "================================\n"
    "/yardim     \\- Bu menu"
)


# ─── Telegram Gonderici ─────────────────────────────────────

def tg_gonder(mesaj, parse_mode="Markdown"):
    if not TG_TOKEN or not TG_CHAT_ID:
        logger.debug("Telegram kapalı: token/chat_id ayarlı değil.")
        return
    try:
        url  = f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage"
        data = urllib.parse.urlencode({
            "chat_id"    : TG_CHAT_ID,
            "text"       : mesaj,
            "parse_mode" : parse_mode,
        }).encode("utf-8")
        req  = urllib.request.Request(
            url, data=data,
            headers={"Content-Type": "application/x-www-form-urlencoded; charset=utf-8"}
        )
        resp = urllib.request.urlopen(req, timeout=10)
        logger.info("Telegram gonderim OK: %s", resp.read().decode()[:100])
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace") if e.fp else ""
        logger.error("Telegram HTTP %s: %s", e.code, body[:300])
    except Exception as e:
        logger.error("Telegram gonderim hatasi: %s", e)


# ─── Kritik Hata Bildirimi ──────────────────────────────────

_son_hata_zamani: dict = {}   # hata_mesaji_hash → son gönderim timestamp


def tg_hata_bildir(baslik: str, detay: str = "") -> None:
    """
    Kritik bir uygulama hatası oluştuğunda Telegram'a bildirim gönderir.
    Aynı hata KRITIK_HATA_COOLDOWN saniye içinde tekrar gönderilmez.

    Kullanım (herhangi bir modülden):
        import telegram_bot_service as tg_bot
        tg_bot.tg_hata_bildir("DB bağlantı hatası", str(exc))
    """
    import hashlib
    simdi = time.time()
    ozet  = (baslik + detay[:80]).encode("utf-8", errors="replace")
    anahtar = hashlib.md5(ozet).hexdigest()
    if simdi - _son_hata_zamani.get(anahtar, 0) < KRITIK_HATA_COOLDOWN:
        return  # Spam önleme — çok sık gönderme
    _son_hata_zamani[anahtar] = simdi

    mesaj = (
        f"🔴 *MODEKS KRİTİK HATA*\n"
        f"⏰ {datetime.now().strftime('%d.%m.%Y %H:%M:%S')}\n"
        f"*{_tg_escape(baslik)}*"
    )
    if detay:
        mesaj += f"\n```\n{detay[:400]}\n```"
    tg_gonder(mesaj, parse_mode="MarkdownV2")


def _tg_escape(metin: str) -> str:
    """MarkdownV2 için özel karakterleri kaçış işaretiyle gizle."""
    for ch in r"_*[]()~`>#+-=|{}.!":
        metin = metin.replace(ch, f"\\{ch}")
    return metin


class _TelegramHataHandler(logging.Handler):
    """
    Python logging sistemine bağlı otomatik hata bildirici.
    CRITICAL seviyesindeki logları Telegram'a iletir.
    baslat() içinde kök logger'a eklenir.
    """

    def emit(self, record: logging.LogRecord) -> None:
        try:
            baslik = f"[{record.name}] {record.getMessage()}"
            detay  = ""
            if record.exc_info:
                import traceback
                detay = "".join(traceback.format_exception(*record.exc_info))
            tg_hata_bildir(baslik, detay)
        except Exception:
            pass  # Handler hiçbir zaman exception fırlatmamalı


# ─── Tarih Yardımcıları ──────────────────────────────────────

def _bugun_aralik():
    bugun = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    return bugun, bugun + timedelta(days=1)


def _fmt_date(val):
    if val is None:
        return "-"
    try:
        if isinstance(val, (datetime, date)):
            return val.strftime("%d.%m.%Y")
        s = str(val).strip()[:10]
        return s if s else "-"
    except Exception:
        return str(val)


# ─── SQL Bağlantısı ─────────────────────────────────────────

def _sql_conn(db):
    return db.get_sql_conn()


def _sql_exec(db, sql, params=()):
    try:
        conn = _sql_conn(db)
        cur  = conn.cursor()
        cur.execute(sql, params)
        rows = cur.fetchall()
        cur.close()
        return rows
    except Exception as e:
        logger.error("SQL hatasi: %s | %s", sql[:80], e)
        return []


# ─── Mevcut Aşama Özetleri ──────────────────────────────────

def _stage_ozet(db, date_expr, extra_where=""):
    bugun, yarin = _bugun_aralik()
    sql = f"""
        SELECT COUNT(*), ISNULL(SUM(ISNULL(TOPLAMM2, ISNULL(M2, 0))), 0)
        FROM SIPARISLER
        WHERE {date_expr} >= ? AND {date_expr} < ?
          AND (IPTAL IS NULL OR IPTAL = '') {extra_where}
    """
    rows = _sql_exec(db, sql, (bugun, yarin))
    if rows:
        return int(rows[0][0] or 0), float(rows[0][1] or 0)
    return 0, 0.0


def ozet_onay(db):
    bugun, yarin = _bugun_aralik()
    expr = """COALESCE(ONAY_DT, ONAYTARIHI_Tarih,
        TRY_CONVERT(DATETIME, NULLIF(LEFT(LTRIM(RTRIM(ISNULL(ONAYTARIHI,''))),10),''), 104),
        SIPARISTARIHI_Tarih)"""
    sql = f"""
        SELECT COUNT(*),
               ISNULL(SUM(ISNULL(TOPLAMM2, ISNULL(M2,0))), 0),
               ISNULL(SUM(ISNULL(DDSDAHILTOPLAM, ISNULL(TOPFIYAT,0))), 0)
        FROM SIPARISLER
        WHERE {expr} >= ? AND {expr} < ?
          AND (ONAY IS NOT NULL AND LTRIM(RTRIM(ONAY)) <> '')
          AND (IPTAL IS NULL OR IPTAL = '')
    """
    rows = _sql_exec(db, sql, (bugun, yarin))
    if rows:
        return int(rows[0][0] or 0), float(rows[0][1] or 0), float(rows[0][2] or 0)
    return 0, 0.0, 0.0


def ozet_cnc(db):
    expr = """COALESCE(KESIM_Tarih,
        TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(ISNULL(KESIM,''))), ''), 104))"""
    return _stage_ozet(db, expr)


def ozet_etiket(db):
    expr = """COALESCE(ETIKETTARIH_Tarih,
        TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(ISNULL(ETIKETTARIH,''))), ''), 104))"""
    return _stage_ozet(db, expr)


def ozet_tutkal(db):
    expr = """COALESCE(TUTKAL_Tarih, TUTKAL1_Tarih,
        TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(ISNULL(TUTKAL,''))), ''), 104))"""
    return _stage_ozet(db, expr)


def ozet_membran(db):
    expr = """COALESCE(MEMBRAN_Tarih,
        TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(ISNULL(MEMBRAN,''))), ''), 104))"""
    return _stage_ozet(db, expr)


def ozet_paket(db):
    bugun, yarin = _bugun_aralik()
    expr = """COALESCE(PAKETLEME_Tarih,
        TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(ISNULL(PAKETLEME,''))), ''), 104))"""
    sql = f"""
        SELECT ISNULL(TOPLAMM2, ISNULL(M2,0)),
               ISNULL(PKADET, 0),
               ISNULL(KARGO, ISNULL(TESLIMSEKLI,''))
        FROM SIPARISLER
        WHERE {expr} >= ? AND {expr} < ?
          AND (IPTAL IS NULL OR IPTAL = '')
    """
    rows = _sql_exec(db, sql, (bugun, yarin))
    km2 = kp = fm2 = fp = 0.0
    for r in rows:
        m2 = float(r[0] or 0)
        pk = int(float(r[1] or 0))
        if "KARGO" in str(r[2] or "").upper():
            km2 += m2; kp += pk
        else:
            fm2 += m2; fp += pk
    return km2, int(kp), fm2, int(fp)


def ozet_sevk(db):
    expr = """COALESCE(SEVKTARIHI_Tarih,
        TRY_CONVERT(DATETIME, NULLIF(LTRIM(RTRIM(ISNULL(SEVKTARIHI,''))), ''), 104))"""
    return _stage_ozet(db, expr)


def ozet_ekucret(db):
    bugun, yarin = _bugun_aralik()
    onay = """COALESCE(ONAY_DT,
        TRY_CONVERT(DATETIME, NULLIF(LEFT(LTRIM(RTRIM(ISNULL(ONAYTARIHI,''))),10),''), 104))"""
    sql = f"""
        SELECT ISNULL(SUM(ISNULL(TOPLAMM2,ISNULL(M2,0))),0),
               ISNULL(SUM(ISNULL(ACILFIYATI,0)),0),
               ISNULL(SUM(ISNULL(KARGOFIYATI,0)),0),
               ISNULL(SUM(ISNULL(M2KAPAKFARKI,0)),0),
               ISNULL(SUM(ISNULL(DDSDAHILTOPLAM,ISNULL(TOPFIYAT,0))),0)
        FROM SIPARISLER
        WHERE (ONAY_DT IS NOT NULL OR NULLIF(LTRIM(RTRIM(ISNULL(ONAYTARIHI,''))), '') IS NOT NULL)
          AND (IPTAL IS NULL OR IPTAL = '')
          AND (ISNULL(ACILFIYATI,0)>0 OR ISNULL(KARGOFIYATI,0)>0 OR ISNULL(M2KAPAKFARKI,0)>0)
          AND {onay} >= ? AND {onay} < ?
    """
    rows = _sql_exec(db, sql, (bugun, yarin))
    if rows:
        r = rows[0]
        return (float(r[0] or 0), float(r[1] or 0),
                float(r[2] or 0), float(r[3] or 0), float(r[4] or 0))
    return 0.0, 0.0, 0.0, 0.0, 0.0


# ─── Firebird ───────────────────────────────────────────────

_fb_lock = threading.Lock()

def _fb_conn(db):
    try:
        import fdb
        with _fb_lock:
            return fdb.connect(
                dsn=db.firebird_path, user=db.firebird_user,
                password=db.firebird_password, charset=db.firebird_charset,
            )
    except Exception as e:
        logger.error("Firebird baglanti hatasi: %s", e)
        return None


def ozet_satis(db):
    bugun, yarin = _bugun_aralik()
    s1 = bugun.strftime("%Y-%m-%d 00:00:00")
    s2 = yarin.strftime("%Y-%m-%d 00:00:00")
    conn = None
    try:
        conn = _fb_conn(db)
        if conn is None:
            return 0.0, 0.0
        cur = conn.cursor()
        cur.execute(
            "SELECT COALESCE(SUM(ADET),0), COALESCE(SUM(TOPLAM),0) "
            "FROM SATISLAR WHERE TUR='SATIS' AND TARIH >= ? AND TARIH < ?",
            (s1, s2)
        )
        row = cur.fetchone()
        cur.close()
        return float(row[0] or 0), float(row[1] or 0)
    except Exception as e:
        logger.error("Satis ozet hatasi: %s", e)
        return 0.0, 0.0
    finally:
        try:
            if conn: conn.close()
        except Exception:
            pass


# ─── YENİ: Sipariş Sorgulama ────────────────────────────────

def siparis_detay(db, sip_no):
    sip_no = sip_no.strip()
    sql = """
        SELECT TOP 1
            CAST(SIPARISNO AS NVARCHAR(50)) AS no,
            ISNULL(MUSTERI,'')              AS musteri,
            ISNULL(TOPLAMM2, ISNULL(M2,0)) AS m2,
            NULLIF(LTRIM(RTRIM(ISNULL(ONAY,''))),  '') AS onay,
            CASE WHEN KESIM_Tarih IS NOT NULL THEN '✅' ELSE '⏳' END AS cnc,
            CASE WHEN ETIKETTARIH_Tarih IS NOT NULL THEN '✅' ELSE '⏳' END AS etiket,
            CASE WHEN TUTKAL_Tarih IS NOT NULL THEN '✅' ELSE '⏳' END AS tutkal,
            CASE WHEN MEMBRAN_Tarih IS NOT NULL THEN '✅' ELSE '⏳' END AS membran,
            CASE WHEN PAKETLEME_Tarih IS NOT NULL THEN '✅' ELSE '⏳' END AS paket,
            CASE WHEN SEVKTARIHI_Tarih IS NOT NULL THEN '✅' ELSE '⏳' END AS sevk,
            ISNULL(TESLIMTARIHI,'')         AS teslim,
            ISNULL(IPTAL,'')                AS iptal,
            ISNULL(PKADET,0)                AS pkadet,
            ISNULL(KARGO, ISNULL(TESLIMSEKLI,'')) AS teslimsekli,
            ISNULL(ACIL,'')                 AS acil
        FROM SIPARISLER
        WHERE CAST(SIPARISNO AS NVARCHAR(50)) = ?
    """
    rows = _sql_exec(db, sql, (sip_no,))
    if not rows:
        return f"❌ Siparis bulunamadi: *{sip_no}*"
    r = rows[0]
    iptal_str = f"\n⛔ *IPTAL*: {r[11]}" if str(r[11]).strip() else ""
    acil_str  = "\n🔴 *ACİL SİPARİŞ*" if str(r[14]).strip() else ""
    return (
        f"📦 *Siparis #{r[0]}*{acil_str}{iptal_str}\n"
        f"👤 Musteri : {r[1]}\n"
        f"📐 M2      : {float(r[2]):.2f}\n"
        f"📅 Teslim  : {_fmt_date(r[10])}\n"
        f"🚚 Sekil   : {r[13]}\n"
        f"📦 Paket   : {r[12]} adet\n"
        f"{'─'*26}\n"
        f"*Asama Durumu:*\n"
        f"  Onay    : {'✅' if r[3] else '⏳'}\n"
        f"  CNC     : {r[4]}\n"
        f"  Etiket  : {r[5]}\n"
        f"  Tutkal  : {r[6]}\n"
        f"  Membran : {r[7]}\n"
        f"  Paket   : {r[8]}\n"
        f"  Sevk    : {r[9]}"
    )


def musteri_siparisleri(db, musteri_ad):
    musteri_ad = musteri_ad.strip()
    sql = """
        SELECT TOP 10
            CAST(SIPARISNO AS NVARCHAR(50)),
            ISNULL(MUSTERI,''),
            ISNULL(TOPLAMM2,ISNULL(M2,0)),
            ISNULL(TESLIMTARIHI,''),
            CASE
                WHEN SEVKTARIHI_Tarih IS NOT NULL THEN 'Teslim'
                WHEN PAKETLEME_Tarih IS NOT NULL  THEN 'Hazir'
                WHEN MEMBRAN_Tarih IS NOT NULL     THEN 'Membran'
                WHEN TUTKAL_Tarih IS NOT NULL      THEN 'Tutkal'
                WHEN ETIKETTARIH_Tarih IS NOT NULL THEN 'Etiket'
                WHEN KESIM_Tarih IS NOT NULL       THEN 'CNC'
                WHEN NULLIF(LTRIM(RTRIM(ISNULL(ONAY,''))),  '') IS NOT NULL THEN 'Onay'
                ELSE 'Bekliyor'
            END AS asama,
            ISNULL(IPTAL,'')
        FROM SIPARISLER
        WHERE MUSTERI LIKE ? AND (IPTAL IS NULL OR IPTAL = '')
        ORDER BY SIPARISTARIHI_Tarih DESC
    """
    rows = _sql_exec(db, sql, (f"%{musteri_ad}%",))
    if not rows:
        return f"❌ *{musteri_ad}* adli musteriye siparis bulunamadi."
    satirlar = [f"👤 *{musteri_ad}* siparisleri (son 10):"]
    for r in rows:
        satirlar.append(
            f"  📦 #{r[0]} | {float(r[2]):.1f}m² | {_fmt_date(r[3])} | {r[4]}"
        )
    return "\n".join(satirlar)


def geciken_siparisler(db):
    bugun = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    sql = """
        SELECT TOP 15
            CAST(SIPARISNO AS NVARCHAR(50)),
            ISNULL(MUSTERI,''),
            ISNULL(TOPLAMM2,ISNULL(M2,0)),
            ISNULL(TESLIMTARIHI,''),
            CASE
                WHEN PAKETLEME_Tarih IS NOT NULL  THEN 'Teslime Hazir'
                WHEN MEMBRAN_Tarih IS NOT NULL     THEN 'Membran'
                WHEN TUTKAL_Tarih IS NOT NULL      THEN 'Tutkal'
                WHEN ETIKETTARIH_Tarih IS NOT NULL THEN 'Etiket'
                WHEN KESIM_Tarih IS NOT NULL       THEN 'CNC'
                ELSE 'Onay/Bekliyor'
            END
        FROM SIPARISLER
        WHERE SEVKTARIHI_Tarih IS NULL
          AND (IPTAL IS NULL OR IPTAL = '')
          AND TESLIMTARIHI_Tarih IS NOT NULL
          AND TESLIMTARIHI_Tarih < ?
        ORDER BY TESLIMTARIHI_Tarih ASC
    """
    rows = _sql_exec(db, sql, (bugun,))
    if not rows:
        return "✅ Geciken siparis yok."
    satirlar = [f"⚠️ *Geciken Siparisler* ({len(rows)} adet):"]
    for r in rows:
        satirlar.append(
            f"  🔴 #{r[0]} | {r[1][:12]} | {_fmt_date(r[3])} | {r[4]}"
        )
    return "\n".join(satirlar)


def yaklashan_teslimat(db):
    """
    Bugün ve yarın teslim edilmesi gereken (henüz sevk edilmemiş) siparişleri döner.
    Zamanlayıcı thread'den 09:xx'da çağrılır.
    """
    bugun = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    yarin_son = bugun + timedelta(days=2)
    sql = """
        SELECT TOP 20
            CAST(SIPARISNO AS NVARCHAR(50)),
            ISNULL(MUSTERI,''),
            ISNULL(TOPLAMM2, ISNULL(M2,0)),
            TESLIMTARIHI_Tarih,
            CASE
                WHEN PAKETLEME_Tarih IS NOT NULL  THEN 'Teslime Hazir ✅'
                WHEN MEMBRAN_Tarih IS NOT NULL     THEN 'Membran'
                WHEN TUTKAL_Tarih IS NOT NULL      THEN 'Tutkal'
                WHEN ETIKETTARIH_Tarih IS NOT NULL THEN 'Etiket'
                WHEN KESIM_Tarih IS NOT NULL       THEN 'CNC'
                ELSE 'Uretimde'
            END
        FROM SIPARISLER
        WHERE (IPTAL IS NULL OR IPTAL = '')
          AND SEVKTARIHI_Tarih IS NULL
          AND TESLIMTARIHI_Tarih IS NOT NULL
          AND TESLIMTARIHI_Tarih >= ? AND TESLIMTARIHI_Tarih < ?
        ORDER BY TESLIMTARIHI_Tarih ASC
    """
    rows = _sql_exec(db, sql, (bugun, yarin_son))
    if not rows:
        return None  # Bildirim gönderme — önemsiz

    bugun_d  = bugun.date()
    yarin_d  = (bugun + timedelta(days=1)).date()
    bugun_satirlar = []
    yarin_satirlar = []
    for r in rows:
        sip_no  = r[0]
        musteri = str(r[1])[:14]
        m2      = float(r[2] or 0)
        t_tarih = r[3]
        asama   = r[4]
        t_date  = t_tarih.date() if hasattr(t_tarih, 'date') else None
        satir   = f"  #{sip_no} | {musteri} | {m2:.1f}m² | {asama}"
        if t_date == bugun_d:
            bugun_satirlar.append(satir)
        elif t_date == yarin_d:
            yarin_satirlar.append(satir)

    parcalar = ["📦 *Teslim Yaklasan Siparisler*"]
    if bugun_satirlar:
        parcalar.append(f"\n🔴 *Bugün teslim* ({len(bugun_satirlar)} siparis):")
        parcalar.extend(bugun_satirlar)
    if yarin_satirlar:
        parcalar.append(f"\n🟡 *Yarin teslim* ({len(yarin_satirlar)} siparis):")
        parcalar.extend(yarin_satirlar)
    return "\n".join(parcalar)


def acil_siparisler(db):
    sql = """
        SELECT TOP 10
            CAST(SIPARISNO AS NVARCHAR(50)),
            ISNULL(MUSTERI,''),
            ISNULL(TOPLAMM2,ISNULL(M2,0)),
            ISNULL(TESLIMTARIHI,''),
            CASE
                WHEN PAKETLEME_Tarih IS NOT NULL  THEN 'Teslime Hazir'
                WHEN MEMBRAN_Tarih IS NOT NULL     THEN 'Membran'
                WHEN TUTKAL_Tarih IS NOT NULL      THEN 'Tutkal'
                WHEN ETIKETTARIH_Tarih IS NOT NULL THEN 'Etiket'
                WHEN KESIM_Tarih IS NOT NULL       THEN 'CNC'
                ELSE 'Bekliyor'
            END
        FROM SIPARISLER
        WHERE (IPTAL IS NULL OR IPTAL = '')
          AND SEVKTARIHI_Tarih IS NULL
          AND (
              ISNULL(ACILFIYATI,0) > 0
              OR UPPER(ISNULL(ACIL,'')) IN ('1','EVET','ACIL','YES','TRUE')
          )
        ORDER BY TESLIMTARIHI_Tarih ASC
    """
    rows = _sql_exec(db, sql, ())
    if not rows:
        return "✅ Aktif acil siparis yok."
    satirlar = [f"🔴 *Acil Siparisler* ({len(rows)} adet):"]
    for r in rows:
        satirlar.append(
            f"  ⚡ #{r[0]} | {r[1][:12]} | {_fmt_date(r[3])} | {r[4]}"
        )
    return "\n".join(satirlar)


def darbogaz_analizi(db):
    sql = """
        SELECT
            SUM(CASE WHEN KESIM_Tarih IS NULL
                      AND NULLIF(LTRIM(RTRIM(ISNULL(ONAY,''))), '') IS NOT NULL
                      AND (IPTAL IS NULL OR IPTAL='') THEN 1 ELSE 0 END) AS bk_cnc,
            SUM(CASE WHEN ETIKETTARIH_Tarih IS NULL AND KESIM_Tarih IS NOT NULL
                      AND (IPTAL IS NULL OR IPTAL='') THEN 1 ELSE 0 END) AS bk_etiket,
            SUM(CASE WHEN TUTKAL_Tarih IS NULL AND ETIKETTARIH_Tarih IS NOT NULL
                      AND (IPTAL IS NULL OR IPTAL='') THEN 1 ELSE 0 END) AS bk_tutkal,
            SUM(CASE WHEN MEMBRAN_Tarih IS NULL AND TUTKAL_Tarih IS NOT NULL
                      AND (IPTAL IS NULL OR IPTAL='') THEN 1 ELSE 0 END) AS bk_membran,
            SUM(CASE WHEN PAKETLEME_Tarih IS NULL AND MEMBRAN_Tarih IS NOT NULL
                      AND (IPTAL IS NULL OR IPTAL='') THEN 1 ELSE 0 END) AS bk_paket,
            SUM(CASE WHEN SEVKTARIHI_Tarih IS NULL AND PAKETLEME_Tarih IS NOT NULL
                      AND (IPTAL IS NULL OR IPTAL='') THEN 1 ELSE 0 END) AS bk_sevk
        FROM SIPARISLER
    """
    rows = _sql_exec(db, sql, ())
    if not rows:
        return "❌ Darbogaz verisi alinamadi."
    r = rows[0]
    cnc, etiket, tutkal, membran, paket, sevk = (int(x or 0) for x in r)

    def _bar(n):
        filled = min(n // 3, 10)
        return "█" * filled + "░" * (10 - filled) + f" {n}"

    darlar = []
    if cnc     >= DARBOGAZ_ESIK: darlar.append("CNC")
    if etiket  >= DARBOGAZ_ESIK: darlar.append("Etiket")
    if tutkal  >= DARBOGAZ_ESIK: darlar.append("Tutkal")
    if membran >= DARBOGAZ_ESIK: darlar.append("Membran")
    if paket   >= DARBOGAZ_ESIK: darlar.append("Paket")

    uyari = f"\n🚨 *Darbogaz:* {', '.join(darlar)}" if darlar else "\n✅ Kritik darbogaz yok."

    return (
        f"📊 *Uretim Darbogaz Analizi*\n"
        f"{'─'*28}\n"
        f"CNC bekleme  : {_bar(cnc)}\n"
        f"Etiket bklm  : {_bar(etiket)}\n"
        f"Tutkal bklm  : {_bar(tutkal)}\n"
        f"Membran bklm : {_bar(membran)}\n"
        f"Paket bklm   : {_bar(paket)}\n"
        f"Sevk bklm    : {_bar(sevk)}"
        f"{uyari}"
    )


def stok_durumu(db):
    sql = """
        SELECT TOP 20
            ISNULL(k.URUN_ADI, k.URUN_KODU),
            ISNULL(k.STOK_MIKTAR, 0),
            ISNULL(k.BIRIM, 'adet'),
            ISNULL(k.KRITIK_SEVIYE, 0)
        FROM STOK_KART k
        ORDER BY
            CASE WHEN ISNULL(k.KRITIK_SEVIYE,0) > 0
                      AND ISNULL(k.STOK_MIKTAR,0) <= ISNULL(k.KRITIK_SEVIYE,0)
                 THEN 0 ELSE 1 END,
            k.URUN_ADI
    """
    rows = _sql_exec(db, sql, ())
    if not rows:
        return "❌ Stok tablosu okunamadi veya bos."
    kritik = [r for r in rows if float(r[3] or 0) > 0 and float(r[1] or 0) <= float(r[3] or 0)]
    normal = [r for r in rows if r not in kritik][:8]

    satirlar = ["📦 *Stok Durumu*", "─"*26]
    if kritik:
        satirlar.append("🔴 *Kritik Seviye:*")
        for r in kritik:
            satirlar.append(f"  ⚠️ {r[0][:20]}: {float(r[1]):.1f} {r[2]} (min:{float(r[3]):.0f})")
    if normal:
        satirlar.append("✅ *Diger:*")
        for r in normal:
            satirlar.append(f"  {r[0][:20]}: {float(r[1]):.1f} {r[2]}")
    return "\n".join(satirlar)


# ─── Mesaj Olusturucular ────────────────────────────────────

def rapor_mesaji(db):
    tarih = datetime.now().strftime("%d.%m.%Y")
    saat  = datetime.now().strftime("%H:%M")
    onay_adet, onay_m2, onay_tutar = ozet_onay(db)
    cnc_adet,  cnc_m2              = ozet_cnc(db)
    et_adet,   et_m2               = ozet_etiket(db)
    tk_adet,   tk_m2               = ozet_tutkal(db)
    mb_adet,   mb_m2               = ozet_membran(db)
    km2, kp, fm2, fp               = ozet_paket(db)
    sv_adet,   sv_m2               = ozet_sevk(db)
    ek_m2, ek_acil, ek_kargo, ek_kap, ek_genel = ozet_ekucret(db)
    fb_m2, fb_tutar                = ozet_satis(db)
    return (
        f"*MODEKS Gunluk Rapor - {tarih} {saat}*\n"
        f"{'=' * 32}\n"
        f"*ONAYLANANLAR*\n"
        f"  Adet: {onay_adet}  |  M2: {onay_m2:.2f}  |  Tutar: {onay_tutar:,.2f}\n"
        f"{'-' * 32}\n"
        f"*CNC KESIM*\n"
        f"  Adet: {cnc_adet}  |  M2: {cnc_m2:.2f}\n"
        f"*ETIKET / PALET*\n"
        f"  Adet: {et_adet}  |  M2: {et_m2:.2f}\n"
        f"*TUTKAL*\n"
        f"  Adet: {tk_adet}  |  M2: {tk_m2:.2f}\n"
        f"*MEMBRAN*\n"
        f"  Adet: {mb_adet}  |  M2: {mb_m2:.2f}\n"
        f"{'-' * 32}\n"
        f"*PAKETLEME*\n"
        f"  Kargo: {km2:.2f} m2 / {kp} paket\n"
        f"  Fab  : {fm2:.2f} m2 / {fp} paket\n"
        f"*SEVK / TESLIM*\n"
        f"  Adet: {sv_adet}  |  M2: {sv_m2:.2f}\n"
        f"{'-' * 32}\n"
        f"*EK UCRETLER*\n"
        f"  M2: {ek_m2:.2f}  |  Acil: {ek_acil:,.2f}  |  Kargo: {ek_kargo:,.2f}\n"
        f"  Kpk: {ek_kap:,.2f}  |  Genel: {ek_genel:,.2f}\n"
        f"{'-' * 32}\n"
        f"*SATISLAR (Firebird)*\n"
        f"  M2: {fb_m2:.2f}  |  Tutar: {fb_tutar:,.2f}\n"
        f"{'=' * 32}\n"
        f"_MODEKS Otomatik Rapor_"
    )


def bolum_mesaji(db, bolum):
    if bolum == "onay":
        a, m, t = ozet_onay(db)
        return f"*ONAYLANANLAR*\nAdet: {a}  |  M2: {m:.2f}  |  Tutar: {t:,.2f}"
    elif bolum == "cnc":
        a, m = ozet_cnc(db)
        return f"*CNC KESIM*\nAdet: {a}  |  M2: {m:.2f}"
    elif bolum == "etiket":
        a, m = ozet_etiket(db)
        return f"*ETIKET / PALET*\nAdet: {a}  |  M2: {m:.2f}"
    elif bolum == "tutkal":
        a, m = ozet_tutkal(db)
        return f"*TUTKAL*\nAdet: {a}  |  M2: {m:.2f}"
    elif bolum == "membran":
        a, m = ozet_membran(db)
        return f"*MEMBRAN*\nAdet: {a}  |  M2: {m:.2f}"
    elif bolum == "paket":
        km2, kp, fm2, fp = ozet_paket(db)
        return f"*PAKETLEME*\nKargo: {km2:.2f} m2 / {kp} paket\nFab: {fm2:.2f} m2 / {fp} paket"
    elif bolum == "sevk":
        a, m = ozet_sevk(db)
        return f"*SEVK / TESLIM*\nAdet: {a}  |  M2: {m:.2f}"
    elif bolum == "ekucret":
        m, ac, ka, kp2, ge = ozet_ekucret(db)
        return f"*EK UCRETLER*\nM2: {m:.2f}  |  Acil: {ac:,.2f}\nKargo: {ka:,.2f}  |  Kpk: {kp2:,.2f}  |  Genel: {ge:,.2f}"
    elif bolum == "satis":
        m, t = ozet_satis(db)
        return f"*SATISLAR (Firebird)*\nM2: {m:.2f}  |  Tutar: {t:,.2f}"
    return ""


# ─── Komut İşleyici ─────────────────────────────────────────

def komut_isle(db, metin):
    parcalar = metin.strip().split(None, 1)
    cmd      = parcalar[0].lower() if parcalar else ""
    arg      = parcalar[1].strip() if len(parcalar) > 1 else ""

    if cmd in ("/rapor", "/start"):
        return rapor_mesaji(db)
    elif cmd == "/onay":
        return bolum_mesaji(db, "onay")
    elif cmd == "/cnc":
        return bolum_mesaji(db, "cnc")
    elif cmd == "/etiket":
        return bolum_mesaji(db, "etiket")
    elif cmd == "/tutkal":
        return bolum_mesaji(db, "tutkal")
    elif cmd == "/membran":
        return bolum_mesaji(db, "membran")
    elif cmd == "/paket":
        return bolum_mesaji(db, "paket")
    elif cmd == "/sevk":
        return bolum_mesaji(db, "sevk")
    elif cmd == "/ekucret":
        return bolum_mesaji(db, "ekucret")
    elif cmd == "/satis":
        return bolum_mesaji(db, "satis")
    # Yeni komutlar
    elif cmd == "/siparis":
        if not arg:
            return "❌ Kullanim: /siparis 148905"
        return siparis_detay(db, arg)
    elif cmd == "/musteri":
        if not arg:
            return "❌ Kullanim: /musteri Ahmet"
        return musteri_siparisleri(db, arg)
    elif cmd == "/geciken":
        return geciken_siparisler(db)
    elif cmd == "/acil":
        return acil_siparisler(db)
    elif cmd == "/darb":
        return darbogaz_analizi(db)
    elif cmd == "/stok":
        return stok_durumu(db)
    elif cmd in ("/yardim", "/help"):
        return KOMUTLAR
    else:
        return f"Bilinmeyen komut: {cmd}\n\n/yardim yazin."


# ─── Ticker'a Mesaj Gönderme ────────────────────────────────

def _ticker_mesaj_gonder(db, mesaj, gonderen="Telegram"):
    """Telegram'dan gelen düz metni personel ekranlarının ticker'ına yaz.
    MODEKS FIX: MDS_APP_SETTINGS tablosunu kullan (MODEKS_SETTINGS yerine).
    Tablo yoksa sessizce atla."""
    try:
        msg_id = datetime.now().strftime("%Y%m%d%H%M%S%f")
        conn   = _sql_conn(db)
        cur    = conn.cursor()
        # Önce tablonun varlığını kontrol et
        cur.execute("""
            IF OBJECT_ID(N'dbo.MDS_APP_SETTINGS', N'U') IS NOT NULL
                SELECT 1 ELSE SELECT 0
        """)
        if not cur.fetchone() or cur.fetchone()[0] != 1:
            logger.warning("MDS_APP_SETTINGS tablosu bulunamadi, ticker mesaji yazilamadi.")
            cur.close()
            return
        for key, val in [
            ("ADMIN_WARNING_ID",      msg_id),
            ("ADMIN_WARNING_TARGET",  "all"),
            ("ADMIN_WARNING_MESSAGE", mesaj),
            ("ADMIN_WARNING_SENDER",  gonderen),
        ]:
            cur.execute("""
                MERGE dbo.MDS_APP_SETTINGS AS target
                USING (SELECT ? AS SETTING_KEY, ? AS SETTING_VALUE) AS src
                   ON target.SETTING_KEY = src.SETTING_KEY
                WHEN MATCHED THEN
                    UPDATE SET SETTING_VALUE = src.SETTING_VALUE, UPDATED_AT = SYSDATETIME()
                WHEN NOT MATCHED THEN
                    INSERT (SETTING_KEY, SETTING_VALUE, UPDATED_AT)
                    VALUES (src.SETTING_KEY, src.SETTING_VALUE, SYSDATETIME());
            """, (key, val))
        conn.commit()
        cur.close()
        logger.info("Ticker mesaji yazildi: %s", mesaj[:60])
    except Exception as e:
        logger.error("Ticker mesaj yazma hatasi: %s", e)


# ─── Yedek Takibi (auto_backup.py tarafından çağrılır) ─────────

def tg_yedek_tamam(sql_dosya: str = "", fb_dosya: str = "") -> None:
    """
    Otomatik yedek başarıyla tamamlandığında Telegram'a bildir.
    auto_backup.py._do_backup() tarafından çağrılır.
    """
    import os as _os
    parcalar = [
        f"💾 *Otomatik Yedek Tamamlandi*",
        f"📅 {datetime.now().strftime('%d.%m.%Y %H:%M')}",
    ]
    if sql_dosya:
        try:
            boyut = _os.path.getsize(sql_dosya) / (1024 * 1024)
            parcalar.append(f"✅ SQL Server: {_os.path.basename(sql_dosya)} ({boyut:.1f} MB)")
        except Exception:
            parcalar.append(f"✅ SQL Server: {_os.path.basename(sql_dosya)}")
    if fb_dosya:
        try:
            boyut = _os.path.getsize(fb_dosya) / (1024 * 1024)
            parcalar.append(f"✅ Firebird: {_os.path.basename(fb_dosya)} ({boyut:.1f} MB)")
        except Exception:
            parcalar.append(f"✅ Firebird: {_os.path.basename(fb_dosya)}")
    tg_gonder("\n".join(parcalar))


def tg_yedek_hata(hata: str, sql_ok: bool = False, fb_ok: bool = False) -> None:
    """
    Otomatik yedek başarısız olduğunda Telegram'a uyarı gönder.
    auto_backup.py._do_backup() tarafından çağrılır.
    """
    parcalar = [
        f"⚠️ *Yedek Hatasi!*",
        f"📅 {datetime.now().strftime('%d.%m.%Y %H:%M')}",
        f"SQL Server: {'✅ OK' if sql_ok else '❌ HATA'}",
        f"Firebird:   {'✅ OK' if fb_ok else '❌ HATA'}",
    ]
    if hata:
        parcalar.append(f"Detay: {hata[:200]}")
    tg_gonder("\n".join(parcalar))


# ─── Anlık Bildirim İzleyicisi ───────────────────────────────

class _AnlikIzleyici:
    """Teslim, darboğaz ve kritik stok değişimlerini izler."""

    def __init__(self):
        self._son_sevk_sayisi = -1
        self._son_darbogaz    = set()
        self._son_kritik_stok = set()

    def kontrol_et(self, db):
        self._teslim_kontrol(db)
        self._darbogaz_kontrol(db)
        self._stok_kontrol(db)

    def _teslim_kontrol(self, db):
        bugun, yarin = _bugun_aralik()
        rows = _sql_exec(db, """
            SELECT COUNT(*) FROM SIPARISLER
            WHERE SEVKTARIHI_Tarih >= ? AND SEVKTARIHI_Tarih < ?
              AND (IPTAL IS NULL OR IPTAL='')
        """, (bugun, yarin))
        if not rows:
            return
        sayi = int(rows[0][0] or 0)
        if self._son_sevk_sayisi == -1:
            self._son_sevk_sayisi = sayi
            return
        if sayi > self._son_sevk_sayisi:
            yeni = sayi - self._son_sevk_sayisi
            tg_gonder(f"✅ *{yeni} siparis teslim edildi!*\nBugunku toplam teslim: {sayi}")
            self._son_sevk_sayisi = sayi

    def _darbogaz_kontrol(self, db):
        rows = _sql_exec(db, """
            SELECT
                SUM(CASE WHEN KESIM_Tarih IS NULL
                          AND NULLIF(LTRIM(RTRIM(ISNULL(ONAY,''))), '') IS NOT NULL
                          AND (IPTAL IS NULL OR IPTAL='') THEN 1 ELSE 0 END),
                SUM(CASE WHEN ETIKETTARIH_Tarih IS NULL AND KESIM_Tarih IS NOT NULL
                          AND (IPTAL IS NULL OR IPTAL='') THEN 1 ELSE 0 END),
                SUM(CASE WHEN TUTKAL_Tarih IS NULL AND ETIKETTARIH_Tarih IS NOT NULL
                          AND (IPTAL IS NULL OR IPTAL='') THEN 1 ELSE 0 END),
                SUM(CASE WHEN MEMBRAN_Tarih IS NULL AND TUTKAL_Tarih IS NOT NULL
                          AND (IPTAL IS NULL OR IPTAL='') THEN 1 ELSE 0 END),
                SUM(CASE WHEN PAKETLEME_Tarih IS NULL AND MEMBRAN_Tarih IS NOT NULL
                          AND (IPTAL IS NULL OR IPTAL='') THEN 1 ELSE 0 END)
            FROM SIPARISLER
        """, ())
        if not rows:
            return
        etiketler = ["CNC", "Etiket", "Tutkal", "Membran", "Paketleme"]
        yeni_darb = set()
        for i, ad in enumerate(etiketler):
            if int(rows[0][i] or 0) >= DARBOGAZ_ESIK:
                yeni_darb.add(ad)
        yeni_olusanlar = yeni_darb - self._son_darbogaz
        if yeni_olusanlar:
            tg_gonder(
                f"🚨 *Darbogaz Uyarisi!*\n"
                f"Tikanma tespit edildi: *{', '.join(sorted(yeni_olusanlar))}*\n"
                f"Detay icin /darb yazin."
            )
        self._son_darbogaz = yeni_darb

    def _stok_kontrol(self, db):
        rows = _sql_exec(db, """
            SELECT ISNULL(k.URUN_ADI, k.URUN_KODU),
                   ISNULL(k.STOK_MIKTAR, 0),
                   ISNULL(k.KRITIK_SEVIYE, 0)
            FROM STOK_KART k
            WHERE ISNULL(k.KRITIK_SEVIYE, 0) > 0
              AND ISNULL(k.STOK_MIKTAR, 0) <= ISNULL(k.KRITIK_SEVIYE, 0)
        """, ())
        yeni_kritik = {str(r[0]) for r in rows}
        yeni_olusanlar = yeni_kritik - self._son_kritik_stok
        if yeni_olusanlar and self._son_kritik_stok != set():
            malzemeler = "\n".join(f"  ⚠️ {ad}" for ad in sorted(yeni_olusanlar))
            tg_gonder(f"📦 *Kritik Stok Uyarisi!*\n{malzemeler}\n\nDetay icin /stok yazin.")
        self._son_kritik_stok = yeni_kritik


_izleyici = _AnlikIzleyici()


# ─── Bot Polling ────────────────────────────────────────────

def _polling_thread(db, stop_event):
    if not TG_TOKEN or not TG_CHAT_ID:
        logger.info("Telegram token/chat_id ayarlanmamis, polling baslatilmadi.")
        return
    offset = 0
    logger.info("Telegram bot polling basladi.")
    while not stop_event.is_set():
        try:
            url  = f"https://api.telegram.org/bot{TG_TOKEN}/getUpdates?offset={offset}&timeout=30"
            r    = urllib.request.urlopen(url, timeout=35)
            data = json.loads(r.read())
            for update in data.get("result", []):
                offset = update["update_id"] + 1
                msg    = update.get("message", {})
                chat   = str(msg.get("chat", {}).get("id", ""))
                metin  = msg.get("text", "").strip()
                if chat != TG_CHAT_ID or not metin:
                    continue
                if metin.startswith("/"):
                    # Komut
                    logger.info("Komut alindi: %s", metin)
                    cevap = komut_isle(db, metin)
                    tg_gonder(cevap)
                else:
                    # Düz metin → personel ekranlarına ticker mesajı
                    gonderen = msg.get("from", {}).get("first_name", "Telegram")
                    logger.info("Ticker mesaji alindi: %s", metin[:60])
                    _ticker_mesaj_gonder(db, metin, gonderen)
                    tg_gonder(f"✅ Mesajiniz personel ekranlarinda gosterildi:\n_{metin[:100]}_")
        except urllib.error.URLError:
            time.sleep(5)
        except Exception as e:
            logger.error("Polling hatasi: %s", e)
            time.sleep(5)


# ─── Zamanlayıcı & Anlık Bildirim Threadi ───────────────────

def _zamanlayici_thread(db, stop_event):
    rapor_gonderildi    = False
    sabah_gonderildi    = False
    teslimat_gonderildi = False
    son_anlik_kontrol   = 0
    logger.info("Telegram zamanlayici basladi.")

    while not stop_event.is_set():
        simdi = datetime.now()

        # Günlük rapor (akşam)
        if simdi.hour == RAPOR_SAATI and simdi.minute == 0 and not rapor_gonderildi:
            try:
                tg_gonder(rapor_mesaji(db))
                rapor_gonderildi = True
                logger.info("Gunluk rapor gonderildi.")
            except Exception as e:
                logger.error("Rapor hatasi: %s", e)

        # Sabah geciken raporu (08:00)
        if simdi.hour == SABAH_RAPOR_SAATI and simdi.minute == 0 and not sabah_gonderildi:
            try:
                geciken = geciken_siparisler(db)
                if "yok" not in geciken:
                    tg_gonder(f"🌅 *Sabah Raporu*\n{geciken}")
                sabah_gonderildi = True
            except Exception as e:
                logger.error("Sabah rapor hatasi: %s", e)

        # Teslim yaklaşıyor uyarısı (09:00)
        if simdi.hour == TESLIMAT_UYARI_SAATI and simdi.minute == 0 and not teslimat_gonderildi:
            try:
                mesaj = yaklashan_teslimat(db)
                if mesaj:
                    tg_gonder(mesaj)
                teslimat_gonderildi = True
                logger.info("Teslimat uyarisi gonderildi.")
            except Exception as e:
                logger.error("Teslimat uyari hatasi: %s", e)

        # Gece sıfırla
        if simdi.hour == 0 and simdi.minute == 0:
            rapor_gonderildi = sabah_gonderildi = teslimat_gonderildi = False

        # Anlık bildirim kontrolü
        if time.time() - son_anlik_kontrol >= KONTROL_ARALIK_SN:
            try:
                _izleyici.kontrol_et(db)
            except Exception as e:
                logger.debug("Anlik kontrol hatasi: %s", e)
            son_anlik_kontrol = time.time()

        time.sleep(30)


# ─── Servis Başlatıcı ───────────────────────────────────────

_stop_event = threading.Event()


def baslat(db):
    global _stop_event
    if not TG_TOKEN or not TG_CHAT_ID:
        logger.info("Telegram bot kapalı: token/chat_id ayarlı değil.")
        return
    _stop_event = threading.Event()

    threading.Thread(target=_polling_thread,    args=(db, _stop_event),
                     daemon=True, name="TelegramPolling").start()
    threading.Thread(target=_zamanlayici_thread, args=(db, _stop_event),
                     daemon=True, name="TelegramZamanlayici").start()

    # Kritik hata handler'ı kök logger'a ekle (sadece bir kez)
    _kök_logger = logging.getLogger()
    _tg_handler_ekli = any(
        isinstance(h, _TelegramHataHandler) for h in _kök_logger.handlers
    )
    if not _tg_handler_ekli and TG_TOKEN and TG_CHAT_ID:
        _h = _TelegramHataHandler()
        _h.setLevel(logging.CRITICAL)
        _kök_logger.addHandler(_h)
        logger.info("Telegram kritik hata handler eklendi.")

    logger.info("Telegram bot servisi baslatildi.")

    def _startup_msg():
        msg = (
            f"✅ *MODEKS sistemi acildi*\n"
            f"📅 {datetime.now().strftime('%d.%m.%Y %H:%M')}\n"
            f"Komutlar icin /yardim yazin.\n"
            f"Duz metin yazarsaniz personel ekranlarinda gosterilir."
        )
        tg_gonder(msg)

    threading.Thread(target=_startup_msg, daemon=True, name="TelegramStartup").start()


def durdur():
    _stop_event.set()
    logger.info("Telegram bot servisi durduruldu.")
