"""Offline Turkish voice command assistant helpers.

This module intentionally contains no Tkinter code.  It records a short
push-to-talk audio sample, transcribes it with Vosk, and maps the resulting
Turkish text to a small allow-listed command set.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import io
import json
import logging
import os
import queue
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.request
import uuid
import wave
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def _load_voice_env() -> None:
    try:
        from dotenv import load_dotenv
    except Exception:
        return
    env_paths = [
        Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "MODEKS" / ".env",
    ]
    if getattr(sys, "frozen", False):
        env_paths.append(Path(sys.executable).resolve().parent / ".env")
    env_paths.extend([
        Path(__file__).resolve().parents[1] / ".env",
        Path.cwd() / ".env",
    ])
    for env_path in env_paths:
        try:
            if env_path.exists():
                load_dotenv(env_path, override=False)
                return
        except Exception:
            continue


_load_voice_env()

from core.assistant_memory import extract_memory_note
from core.web_research import extract_web_query


DEFAULT_SAMPLE_RATE = 16_000
DEFAULT_LISTEN_SECONDS = 5.0
DEFAULT_WAKE_LISTEN_SECONDS = 2.0
DEFAULT_WAKE_WORDS = ("asistan", "asistanım", "modeks asistan", "hey asistan",
                      "modeks", "asistani", "asistana", "asistanda", "sistani",
                      "ates", "asistan.", "asistaan", "tanim", "tanimla")
DEFAULT_GROQ_STT_MODEL = "whisper-large-v3-turbo"
DEFAULT_GROQ_STT_PROMPT = (
    "MODEKS sipariş yönetim sistemi için Türkçe komut transkripsiyonu. "
    "Sık geçen kelimeler: sipariş, stok, CNC, etiket, membran, paketleme, "
    "dashboard, darboğaz, limitler, müşteri, yedek, yetki. "
    "Sipariş numaralarını rakam olarak yaz."
)
# Whisper'ın "önceki transkript" olarak gördüğü prompt —
# Ses "asistan" içeriyorsa modeli doğru kelimeye kilitler, hallucination azaltır.
_GROQ_WAKE_PROMPT = "Asistan."

DEFAULT_OPENAI_STT_MODEL = "gpt-4o-mini-transcribe"
DEFAULT_OPENAI_STT_PROMPT = (
    "MODEKS sipariş yönetim sistemi için Türkçe komut transkripsiyonu. "
    "Sık geçen kelimeler: sipariş, stok, CNC, etiket, membran, paketleme, "
    "dashboard, darboğaz, limitler, müşteri, yedek, yetki. "
    "Sipariş numaralarını rakam olarak yaz."
)
_OPENAI_WAKE_PROMPT = "Asistan."


@dataclass(frozen=True)
class VoiceAssistantCommand:
    intent: str
    target: str = ""
    query: str = ""
    raw_text: str = ""
    display_name: str = ""
    response: str = ""
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class VoiceAssistantAvailability:
    ok: bool
    message: str


class SilentAudioError(RuntimeError):
    """Kayıt yapıldı ama ses sinyali algılanamadı (sessiz/boş audio)."""


FORM_COMMANDS: dict[str, dict[str, Any]] = {
    "siparis_takip": {
        "display": "Sipariş Takibi",
        "permission": "siparis_takip",
        "roles": {"admin", "ofis"},
        "phrases": (
            "siparis takip",
            "siparis taki",
            "siparis takibi",
            "siparis takibini",
            "siparis durum",
            "siparis durum takibi",
            "siparis durum takibini",
            "uretim takip",
        ),
    },
    "yeni_siparis": {
        "display": "Yeni Sipariş",
        "permission": "yeni_siparis",
        "roles": {"admin", "ofis"},
        "phrases": ("siparis", "yeni siparis", "yeni sipari", "siparis olustur", "siparis gir", "yeni kayit", "kayit ac"),
    },
    "siparis_ozet": {
        "display": "Sipariş Özeti",
        "permission": "siparis_ozet",
        "roles": {"admin", "ofis"},
        "phrases": ("siparis ozet", "siparis ozeti", "ozet ekran", "siparis rapor"),
    },
    "teslime_hazir": {
        "display": "Teslime Hazır",
        "permission": "teslime_hazir",
        "roles": {"admin", "ofis"},
        "phrases": ("teslime hazir", "teslim hazir", "teslim ekran", "sevkiyat ekran", "sevkiyat", "kargo ekran"),
    },
    "stok": {
        "display": "Stok Takip",
        "permission": "stok",
        "roles": {"admin", "ofis"},
        "phrases": ("stok", "sitok", "s tok", "stok takip", "stok takibi", "stok ekran", "stoklari ac"),
    },
    "cnc": {
        "display": "Siensi Kesim",
        "permission": "cnc",
        "roles": {"admin", "ofis", "cnc"},
        "phrases": ("cnc", "c n c", "sensi", "siensi", "cnc kesim", "siensi kesim", "cnc kesin", "kesim ekran", "kesim", "kesin"),
    },
    "etiket": {
        "display": "Etiket / Palet",
        "permission": "etiket",
        "roles": {"admin", "ofis", "etiket"},
        "phrases": ("etiket", "palet", "etiket palet", "etiket paleti", "etiket ekran", "etiked"),
    },
    "membran": {
        "display": "Membran",
        "permission": "membran",
        "roles": {"admin", "ofis", "membran"},
        "phrases": ("membran", "membrane", "memran", "tutkal", "pres", "presleme", "membran ekran", "pres ekran"),
    },
    "paketleme": {
        "display": "Paketleme",
        "permission": "paketleme",
        "roles": {"admin", "ofis", "paketleme"},
        "phrases": ("paketleme", "paket", "paket ekran", "paketleme ekran", "paket ac"),
    },
    "unified_dashboard": {
        "display": "Dashboard Pro",
        "permission": "unified_dash",
        "roles": {"admin", "ofis"},
        "phrases": ("dashboard pro", "pro dashboard", "ana dashboard", "gelismis dashboard"),
    },
    "smart_dashboard": {
        "display": "Smart Dashboard",
        "permission": "smart_dash",
        "roles": {"admin", "ofis"},
        "phrases": ("smart dashboard", "akilli dashboard", "smart ekran", "dashboard"),
    },
    "grafik_dashboard": {
        "display": "Grafik Dashboard",
        "permission": "grafik_dash",
        "roles": {"admin", "ofis"},
        "phrases": ("grafik dashboard", "grafik", "grafikleri ac", "grafik ekran"),
    },
    "istatistik_dashboard": {
        "display": "İstatistik Dashboard",
        "permission": "istatistik",
        "roles": {"admin", "ofis"},
        "phrases": ("istatistik", "istatistik dashboard", "istatistik ekran", "istatistikleri ac"),
    },
    "paket_rapor": {
        "display": "Bölüm Aşamaları Raporu",
        "permission": "paket_rapor",
        "roles": {"admin", "ofis"},
        "phrases": ("bolum asamalari", "asama raporu", "bolum raporu", "paket rapor", "surec raporu"),
    },
    "gunluk": {
        "display": "Günlük Rapor",
        "permission": "gunluk",
        "roles": {"admin", "ofis"},
        "phrases": ("gunluk rapor", "gunluk", "bugun raporu", "gunluk ekran"),
    },
    "saglik": {
        "display": "Sistem Sağlık Kontrolü",
        "permission": "saglik",
        "roles": {"admin", "ofis"},
        "phrases": ("saglik", "sistem saglik", "saglik kontrol", "sistem kontrol", "baglanti kontrol"),
    },
    "perf_log": {
        "display": "Performans Log",
        "permission": "admin",
        "roles": {"admin"},
        "phrases": ("perf log", "performans log", "performans ekran", "dashboard performans"),
    },
    "bottleneck_limits": {
        "display": "Darboğaz Limitleri",
        "permission": "admin",
        "roles": {"admin"},
        "phrases": ("limitler", "darbogaz limit", "darbogaz limitleri", "limit ayari", "limit ekrani"),
    },
    "admin_warning": {
        "display": "Uyarı Gönder",
        "permission": "admin",
        "roles": {"admin"},
        "phrases": ("uyari gonder", "operatorlere uyari", "mesaj gonder", "duyuru gonder"),
    },
    "admin_music": {
        "display": "Ödül Müziği",
        "permission": "admin",
        "roles": {"admin"},
        "phrases": ("odul muzigi", "muzik yayin", "muzik gonder", "sarki gonder"),
    },
    "tts_voice": {
        "display": "Ses Seçimi",
        "permission": "admin",
        "roles": {"admin"},
        "phrases": ("ses sec", "ses secimi", "asistan sesi", "tts sesi", "ses ayari"),
    },
    "ayar": {
        "display": "Ayarlar",
        "permission": "ayar",
        "roles": {"admin"},
        "phrases": ("ayar", "ayarlar", "ayar ekrani", "program ayarlari"),
    },
    "model_renk": {
        "display": "Model Renk",
        "permission": "model_renk",
        "roles": {"admin"},
        "phrases": ("model renk", "model ve renk", "renk modelleri", "model renk ekrani"),
    },
    "kullanicilar": {
        "display": "Kullanıcılar",
        "permission": "users",
        "roles": {"admin"},
        "phrases": ("kullanicilar", "kullanici", "kullanici yonetimi", "personel kullanici"),
    },
    "yetki_yonetimi": {
        "display": "Yetki Yönetimi",
        "permission": "yetki",
        "roles": {"admin"},
        "phrases": ("yetki", "yetkiler", "yetki yonetimi", "rol ayarlari", "kullanici yetki"),
    },
    "backup_take": {
        "display": "Yedek Al",
        "permission": "backup",
        "roles": {"admin"},
        "phrases": ("yedek al", "backup al", "veri yedekle", "yedekleme"),
    },
    "backup_restore": {
        "display": "Yedekten Dön",
        "permission": "restore_backup",
        "roles": {"admin"},
        "phrases": ("yedekten don", "yedek geri yukle", "backup restore", "yedek yukle"),
    },
    "admin_stage_reset": {
        "display": "Aşama Reset",
        "permission": "stage_reset",
        "roles": {"admin"},
        "phrases": ("asama reset", "asama sifirla", "uretim asama reset", "asama duzelt"),
    },
}

_SUMMARY_PHRASES = (
    "bugunku durum",
    "bugun durum",
    "bugun ne var",
    "bugun",
    "durum",
    "durum ne",
    "durumu oku",
    "durum oku",
    "dashboard oku",
    "uretim ozeti",
    "uretim oku",
    "akisi oku",
    "akis oku",
    "sesli oku",
    "sesli okuma",
    "alanlari oku",
    "kartlari oku",
    "formu oku",
    "ekrandaki alanlari oku",
    "ekrandaki kartlari oku",
    "ozet oku",
    "ozet",
    "rapor",
    "ne durumdayiz",
    "isler nasil",
)

_BOTTLENECK_PHRASES = (
    "darbogaz",
    "dar bogaz",
    "darbogaz var mi",
    "var mi",
    "ne var",
    "yogunluk",
    "yogunluk var mi",
    "hangi bolum yogun",
    "kritik hat",
    "sikisiklik",
    "sikinti var mi",
    "bekleyen var mi",
    "daralan var mi",
)

_STAGE_ALIASES: dict[str, tuple[str, ...]] = {
    "cnc": ("cnc", "c n c", "sensi", "siensi", "siensi kesim", "kesim", "kesin", "kesilecek", "kesilecekler", "kesilen", "kesilenler"),
    "etiket": ("etiket", "etiked", "palet", "etiketlenecek", "etiketlenecekler", "etiketlenen", "etiketlenenler"),
    "membran": ("membran", "membrane", "memran", "pres", "presleme", "tutkal", "preslenecek", "preslenecekler", "preslenen", "preslenenler"),
    "paketleme": ("paketleme", "paket", "paketleme bolumu", "paketlenecek", "paketlenecekler", "paketlenen", "paketlenenler"),
    "kargo": ("kargo", "kargoya", "kargo teslim"),
    "fabrika": ("fabrika", "fabrika teslim", "fab teslim", "fab tes"),
}

_STAGE_STATUS_PHRASES = (
    "ne var",
    "var mi",
    "kac is var",
    "kac tane",
    "bekleyen",
    "bekleyen var mi",
    "durum",
    "durumu",
    "nasil",
    "ne durumda",
    "hangi isler",
)

_STOCK_PHRASES = (
    "stok nasil",
    "stok durumu",
    "stok ne durumda",
    "stok oku",
    "stok ozet",
    "stokta ne var",
    "mdf ne kadar",
    "mdf kac",
    "tutkal ne kadar",
    "pvc ne kadar",
)

_ORDER_STATUS_PHRASES = (
    "hangi asama",
    "hangi asamada",
    "asama",
    "asamada",
    "durumu",
    "ne durumda",
    "nerede",
    "nerde",
    "nerede kaldi",
    "islemde mi",
)

_REFRESH_PHRASES = (
    "yenile",
    "dashboard yenile",
    "ekrani yenile",
    "verileri yenile",
    "tekrar yukle",
    "guncelle",
)

_CONTEXT_ORDER_DETAIL_PHRASES = (
    "detayini ac",
    "detay ac",
    "onu ac",
    "siparisi ac",
    "son siparisi ac",
)

_CONTEXT_ORDER_STATUS_PHRASES = (
    "durumunu oku",
    "durumu oku",
    "nerede oku",
    "hangi asamada",
    "son siparis durumu",
)

_SMALLTALK_PHRASES = (
    "merhaba",
    "selam",
    "gunaydin",
    "iyi aksamlar",
    "nasilsin",
    "sen kimsin",
    "ne yapiyorsun",
)

_CAPABILITY_PHRASES = (
    "ne yapabilirsin",
    "neler yapabilirsin",
    "programda ne var",
    "hangi ekranlar var",
    "tum komutlar",
    "komut listesi",
    "programi anlat",
    "yardim et",
)

_GUIDE_PHRASES = (
    "nasil yaparim",
    "nasil yapilir",
    "nasil aranir",
    "nasil ararim",
    "nasil bakarim",
    "nereden yapilir",
    "nereden acilir",
    "nasil acarim",
    "yardimci ol",
)

_WEB_RESEARCH_PHRASES = (
    "internette ara",
    "internetten ara",
    "internette arastir",
    "internetten bak",
    "internet aramasi yap",
    "webde ara",
    "webde arastir",
    "web aramasi yap",
    "google da ara",
    "google ara",
    "google da bak",
    "arastir",
    "arastirma yap",
)

_MEMORY_RECALL_PHRASES = (
    "ne hatirliyorsun",
    "hatirliyor musun",
    "hafizanda ne var",
    "hafizayi oku",
    "notlari oku",
)

_MEMORY_CLEAR_PHRASES = (
    "hafizayi temizle",
    "hafizayi sil",
    "notlari sil",
)

_CLOSE_ALL_PHRASES = (
    "hepsini kapat",
    "tumunu kapat",
    "tum ekranlari kapat",
    "tum pencereleri kapat",
    "ekranlari kapat",
)

_CLOSE_PHRASES = (
    "kapat",
    "ekrani kapat",
    "pencereyi kapat",
    "formu kapat",
    "ekrani kapat",
)


_TR_UNITS = {
    "sifir": 0,
    "bir": 1,
    "iki": 2,
    "uc": 3,
    "dort": 4,
    "bes": 5,
    "alti": 6,
    "yedi": 7,
    "sekiz": 8,
    "dokuz": 9,
}

_TR_TENS = {
    "on": 10,
    "yirmi": 20,
    "otuz": 30,
    "kirk": 40,
    "elli": 50,
    "altmis": 60,
    "yetmis": 70,
    "seksen": 80,
    "doksan": 90,
}

_TR_NUMBER_WORDS = set(_TR_UNITS) | set(_TR_TENS) | {"yuz", "bin"}

_ACTION_WORDS = {
    "ac",
    "acar",
    "acalim",
    "acik",
    "ara",
    "arar",
    "arayalim",
    "bul",
    "goster",
    "gosterir",
    "git",
    "bak",
    "bakalim",
    "oku",
    "soyle",
}


def _vosk_command_grammar() -> list[str]:
    number_words = [
        "sıfır", "bir", "iki", "üç", "dört", "beş", "altı", "yedi", "sekiz", "dokuz",
        "on", "yirmi", "otuz", "kırk", "elli", "altmış", "yetmiş", "seksen", "doksan",
        "yüz", "bin",
    ]
    phrases = [
        *(phrase for info in FORM_COMMANDS.values() for phrase in info.get("phrases", ())),
        *_SUMMARY_PHRASES,
        *_BOTTLENECK_PHRASES,
        *_STAGE_STATUS_PHRASES,
        *_STOCK_PHRASES,
        *_ORDER_STATUS_PHRASES,
        *_REFRESH_PHRASES,
        *_CONTEXT_ORDER_DETAIL_PHRASES,
        *_CONTEXT_ORDER_STATUS_PHRASES,
        *_SMALLTALK_PHRASES,
        *_CAPABILITY_PHRASES,
        *_GUIDE_PHRASES,
        *_WEB_RESEARCH_PHRASES,
        *_MEMORY_RECALL_PHRASES,
        *_MEMORY_CLEAR_PHRASES,
        *(phrase for phrases in _STAGE_ALIASES.values() for phrase in phrases),
        "yardım",
        "komutlar",
        *DEFAULT_WAKE_WORDS,
        "sipariş ara",
        "sipariş numara ara",
        "müşteri ara",
        "müşteri bul",
    ]
    # Keep unknown words possible, but bias the recognizer toward command words.
    return phrases + number_words + [
        "sipariş", "müşteri", "dashboard", "rapor", "ayar", "yetki",
        "internet", "web", "araştır", "hafıza", "hatırla",
        "ara", "aç", "bul", "göster", "oku", "anlat", "[unk]",
    ]


def _vosk_wake_grammar() -> list[str]:
    return [
        *DEFAULT_WAKE_WORDS,
        "asistan", "asistanım", "asistana", "asistani", "asistanda",
        "sistani", "sistanım",
        "modeks", "hey", "yardım", "[unk]",
    ]


def normalize_turkish(text: str) -> str:
    """Lowercase, strip accents, and collapse whitespace for command matching."""
    value = str(text or "").strip().lower()
    value = value.replace("ı", "i")
    value = unicodedata.normalize("NFKD", value)
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    value = re.sub(r"[^a-z0-9\s]", " ", value)
    return " ".join(value.split())


def is_wake_word(text: str) -> bool:
    normalized = normalize_turkish(text)
    if not normalized:
        return False
    if _has_any(normalized, tuple(normalize_turkish(word) for word in DEFAULT_WAKE_WORDS)):
        return True
    tokens = normalized.split()
    # Düşük eşikli benzerlik kontrolü
    if any(len(token) >= 4 and _similarity(token, "asistan") >= 0.55 for token in tokens):
        return True
    # Önek eşleşmesi: "asi..." ile başlayan token (asistan, asistanim, asistar vb.)
    if any(token.startswith("asi") and len(token) >= 4 for token in tokens):
        return True
    # "stan" ile biten token (mstan, asistan sonu gibi)
    if any(token.endswith("stan") and len(token) >= 4 for token in tokens):
        return True
    return False


def _has_any(text: str, phrases: tuple[str, ...]) -> bool:
    padded = f" {text} "
    return any(f" {normalize_turkish(phrase)} " in padded for phrase in phrases)


def _has_action(text: str) -> bool:
    tokens = set(normalize_turkish(text).split())
    return bool(tokens & _ACTION_WORDS)


def _similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, normalize_turkish(a), normalize_turkish(b)).ratio()


def _has_fuzzy_phrase(text: str, phrases: tuple[str, ...], threshold: float = 0.82) -> bool:
    normalized = normalize_turkish(text)
    if _has_any(normalized, phrases):
        return True
    tokens = normalized.split()
    for phrase in phrases:
        p_tokens = normalize_turkish(phrase).split()
        if not p_tokens:
            continue
        width = len(p_tokens)
        for i in range(0, max(1, len(tokens) - width + 1)):
            window = " ".join(tokens[i:i + width])
            if _similarity(window, phrase) >= threshold:
                return True
    return False


def _parse_turkish_number_words(words: list[str]) -> int | None:
    clean = [normalize_turkish(w) for w in words if normalize_turkish(w)]
    if not clean or any(w not in _TR_NUMBER_WORDS for w in clean):
        return None

    # Sipariş numarası bazen "bir dört sekiz beş..." gibi tek tek okunur.
    if len(clean) >= 3 and all(w in _TR_UNITS for w in clean):
        return int("".join(str(_TR_UNITS[w]) for w in clean))

    total = 0
    current = 0
    used_scale = False
    for word in clean:
        if word in _TR_UNITS:
            current += _TR_UNITS[word]
        elif word in _TR_TENS:
            current += _TR_TENS[word]
        elif word == "yuz":
            current = max(current, 1) * 100
            used_scale = True
        elif word == "bin":
            total += max(current, 1) * 1000
            current = 0
            used_scale = True

    value = total + current
    if value <= 0:
        return None
    if not used_scale and value < 100:
        return None
    return value


def _extract_spoken_order_number(normalized: str) -> str:
    tokens = normalize_turkish(normalized).split()
    best: tuple[int, int, int] | None = None  # token_count, value, start
    i = 0
    while i < len(tokens):
        if tokens[i] not in _TR_NUMBER_WORDS:
            i += 1
            continue
        j = i
        while j < len(tokens) and tokens[j] in _TR_NUMBER_WORDS:
            j += 1
        words = tokens[i:j]
        value = _parse_turkish_number_words(words)
        if value is not None and value >= 100:
            candidate = (len(words), value, i)
            if best is None or candidate[0] > best[0]:
                best = candidate
        i = j
    return str(best[1]) if best else ""


def _extract_order_number(normalized: str) -> str:
    text = normalize_turkish(normalized)
    for pattern in (
        r"\b(?:siparis|siparis no|siparis numara|no|numara)\s*(\d{3,})\b",
        r"\b(\d{5,})\b",
    ):
        match = re.search(pattern, text)
        if match:
            return match.group(1)
    return _extract_spoken_order_number(text)


def _stage_target_from_text(normalized: str) -> str:
    text = normalize_turkish(normalized)
    tokens = text.split()
    if any(token.startswith(("paketlenecek", "paketlenen")) for token in tokens):
        return "paketleme"
    if any(token.startswith(("preslenecek", "preslenen")) for token in tokens):
        return "membran"
    if any(token.startswith(("etiketlenecek", "etiketlenen")) for token in tokens) or "palet" in tokens:
        return "etiket"
    if any(token.startswith(("kesilecek", "kesilen")) for token in tokens):
        return "cnc"
    for target, aliases in _STAGE_ALIASES.items():
        if _has_fuzzy_phrase(text, aliases, threshold=0.76):
            return target
    return ""


def _stock_target_from_text(normalized: str) -> str:
    text = normalize_turkish(normalized)
    if _has_fuzzy_phrase(text, ("mdf", "sunta", "levha"), threshold=0.78):
        return "mdf"
    if _has_fuzzy_phrase(text, ("tutkal", "yapistirici"), threshold=0.78):
        return "tutkal"
    if _has_fuzzy_phrase(text, ("pvc", "p v c", "kenar bandi", "bant"), threshold=0.78):
        return "pvc"
    return "all"


def _extract_customer_query(normalized: str) -> str:
    text = normalize_turkish(normalized)
    patterns = (
        r"\bmusteri\s+(.+?)\s+(?:ara|bul|goster|ac)\b",
        r"\b(.+?)\s+musteri(?:si|sini)?\s+(?:ara|bul|goster|ac)\b",
        r"\b(.+?)\s+(?:cari|firma)\s+(?:ara|bul|goster|ac)\b",
    )
    for pattern in patterns:
        match = re.search(pattern, text)
        if not match:
            continue
        query = re.sub(r"\b(?:musteri|cari|firma|siparis|ara|bul|goster|ac)\b", " ", match.group(1))
        query = " ".join(query.split())
        if len(query) >= 2 and not query.isdigit():
            return query
    return ""


def _best_form_match(normalized: str) -> tuple[str, dict[str, Any], float] | None:
    best: tuple[str, dict[str, Any], float] | None = None
    text_tokens = set(normalized.split())
    for target, info in FORM_COMMANDS.items():
        phrases = tuple(info.get("phrases") or ())
        if _has_any(normalized, phrases):
            matched_lengths = [
                len(normalize_turkish(phrase).split())
                for phrase in phrases
                if f" {normalize_turkish(phrase)} " in f" {normalized} "
            ]
            score = 1.0 + (max(matched_lengths, default=1) * 0.01)
        else:
            fuzzy_score = max((_similarity(normalized, phrase) for phrase in phrases), default=0.0)
            overlap_score = 0.0
            for phrase in phrases:
                p_tokens = set(normalize_turkish(phrase).split())
                if not p_tokens:
                    continue
                overlap_score = max(overlap_score, len(text_tokens & p_tokens) / len(p_tokens))
            score = max(fuzzy_score, overlap_score)
        if best is None or score > best[2]:
            best = (target, info, score)
    return best


def _command_suggestions(normalized: str, limit: int = 3) -> list[str]:
    scored: list[tuple[float, str]] = []
    for info in FORM_COMMANDS.values():
        display = str(info.get("display") or "")
        phrases = tuple(info.get("phrases") or ())
        score = max((_similarity(normalized, phrase) for phrase in phrases), default=0.0)
        token_score = 0.0
        text_tokens = set(normalized.split())
        for phrase in phrases:
            p_tokens = set(normalize_turkish(phrase).split())
            if p_tokens:
                token_score = max(token_score, len(text_tokens & p_tokens) / len(p_tokens))
        score = max(score, token_score)
        if display and score >= 0.28:
            scored.append((score, display))
    scored.sort(reverse=True)
    result: list[str] = []
    for _, display in scored:
        if display not in result:
            result.append(display)
        if len(result) >= limit:
            break
    return result


def _capability_response() -> str:
    groups = (
        "Sipariş: takip, yeni sipariş, sipariş özeti, teslime hazır, müşteri ve sipariş arama.",
        "Üretim: CNC, etiket, membran, paketleme, bölüm durumları ve darboğaz özeti.",
        "Rapor: dashboard pro, smart dashboard, grafik, istatistik, bölüm aşamaları ve günlük rapor.",
        "Yönetim: kullanıcılar, yetkiler, ayarlar, sağlık, limitler, uyarı, müzik ve yedekleme ekranları.",
    )
    return "Program haritasını biliyorum. " + " ".join(groups)


def _guide_response(target: str = "") -> str:
    guides = {
        "siparis_takip": "Sipariş aramak için sipariş takibini aç veya sipariş numarasını söyle. Örneğin: sipariş 148525 ara.",
        "yeni_siparis": "Yeni kayıt için yeni sipariş aç diyebilirsin. Form açılır, kayıt elle girilir.",
        "stok": "Stok için stok nasıl, MDF ne kadar, PVC ne kadar veya stok takibi aç diyebilirsin.",
        "cnc": "CNC için CNC ekranını aç veya CNC'de ne var diyebilirsin.",
        "etiket": "Etiket için etiket ekranını aç veya etikette kaç iş var diyebilirsin.",
        "membran": "Membran için membran ekranını aç veya membranda ne var diyebilirsin.",
        "paketleme": "Paketleme için paketleme ekranını aç veya paketleme bekleyen var mı diyebilirsin.",
        "bottleneck_limits": "Darboğaz limitlerini düzenlemek için limitler ekranını aç diyebilirsin. Bu admin işlemidir.",
        "admin_warning": "Operatörlere duyuru için uyarı gönder ekranını aç diyebilirsin. Mesajı panelden onaylayarak gönderirsin.",
        "admin_music": "Müzik yayını için ödül müziği ekranını aç diyebilirsin. Yayını panelden seçip başlatırsın.",
        "kullanicilar": "Kullanıcı eklemek veya düzenlemek için kullanıcılar ekranını aç diyebilirsin.",
        "yetki_yonetimi": "Rol ve menü izinleri için yetki yönetimi ekranını aç diyebilirsin.",
        "backup_take": "Yedek almak için yedek al ekranını aç diyebilirsin.",
        "backup_restore": "Yedekten dönmek için yedekten dön ekranını aç diyebilirsin. Bu kritik admin işlemidir.",
    }
    return guides.get(target, "Ne yapmak istediğini söyle; uygun ekranı açabilir, sipariş arayabilir, stok veya üretim durumunu okuyabilirim.")


def _looks_like_web_research_request(normalized: str) -> bool:
    tokens = set(normalize_turkish(normalized).split())
    web_tokens = {"internet", "internette", "internetten", "web", "webde", "google", "googleda"}
    if tokens & web_tokens:
        return True
    return bool((tokens & {"arastir", "arastirma"}) and not (tokens & {"siparis", "musteri", "cari", "firma"}))


def _personal_assistant_query(raw: str, normalized: str) -> str:
    text = normalize_turkish(normalized)
    if not text:
        return ""
    cleaned = re.sub(
        r"^(?:asistan|modeks asistan|groq|kral|bana)\s+",
        " ",
        text,
    ).strip()
    cleaned = re.sub(
        r"^(?:sor|cevapla|anlat|yardim et|fikir ver|oner|tavsiye ver)\s+",
        " ",
        cleaned,
    ).strip()
    cleaned = re.sub(
        r"\s+(?:sor|cevapla|anlat|yardim et|fikir ver|oner|tavsiye ver)$",
        " ",
        cleaned,
    ).strip()

    tokens = set(text.split())
    question_tokens = {
        "ne", "nedir", "nasil", "neden", "niye", "kim", "kime", "nerede",
        "nerden", "hangi", "kac", "olur", "olurmu", "mi", "mu", "miyim",
        "misin", "musun", "fikir", "tavsiye", "oner", "anlat",
    }
    direct_tokens = {
        "groq", "cevapla", "anlat", "fikir", "tavsiye", "oner", "yorumla",
        "yaz", "hazirla", "olustur", "duzenle", "cevir", "hesapla", "planla",
        "planlayayim", "planlayalim",
    }
    program_tokens = {
        "siparis", "stok", "cnc", "kesim", "etiket", "palet", "membran",
        "pres", "paket", "paketleme", "dashboard", "darbogaz", "limit",
        "limitler", "musteri", "cari",
    }
    if tokens & {"internet", "web", "webde", "google", "arastir", "arastirma"}:
        return ""
    if tokens & question_tokens or tokens & direct_tokens:
        return cleaned or raw.strip()
    if len(cleaned.split()) >= 4 and not (tokens & program_tokens and tokens & _ACTION_WORDS):
        return cleaned or raw.strip()
    return ""


def parse_voice_command(text: str) -> VoiceAssistantCommand:
    raw = str(text or "").strip()
    normalized = normalize_turkish(raw)
    if not normalized:
        return VoiceAssistantCommand(
            intent="unknown",
            raw_text=raw,
            response="Komutu anlayamadım. Tekrar dener misin?",
        )

    best_for_context = _best_form_match(normalized)

    memory_note = extract_memory_note(raw)
    if memory_note:
        return VoiceAssistantCommand(
            intent="memory_remember",
            query=memory_note,
            raw_text=raw,
            display_name="Hafızaya Al",
            response="Bunu hafızaya alıyorum.",
        )

    if _has_fuzzy_phrase(normalized, _MEMORY_CLEAR_PHRASES, threshold=0.82):
        return VoiceAssistantCommand(
            intent="memory_clear",
            raw_text=raw,
            display_name="Hafızayı Temizle",
            response="Hafıza temizleniyor.",
        )

    if _has_any(normalized, ("alanlari oku", "kartlari oku", "formu oku", "ekrandaki alanlari oku", "ekrandaki kartlari oku")):
        stage_target = _stage_target_from_text(normalized)
        if stage_target:
            labels = {
                "cnc": "Siensi kesim",
                "etiket": "Etiket",
                "membran": "Membran",
                "paketleme": "Paketleme",
                "kargo": "Kargo Teslim",
                "fabrika": "Fabrika Teslim",
            }
            return VoiceAssistantCommand(
                intent="read_stage_status",
                target=stage_target,
                raw_text=raw,
                display_name=f"{labels.get(stage_target, stage_target)} Alanları",
                response=f"{labels.get(stage_target, stage_target)} alanları okunuyor.",
            )
        return VoiceAssistantCommand(
            intent="read_today_summary",
            raw_text=raw,
            display_name="Form Alanları",
            response="Form alanları okunuyor.",
        )

    if _has_fuzzy_phrase(normalized, _MEMORY_RECALL_PHRASES, threshold=0.78) and not _stage_target_from_text(normalized):
        return VoiceAssistantCommand(
            intent="memory_recall",
            query=normalized,
            raw_text=raw,
            display_name="Hafıza",
            response="Hafızaya bakıyorum.",
        )

    web_query = extract_web_query(raw)
    if web_query:
        return VoiceAssistantCommand(
            intent="web_research",
            query=web_query,
            raw_text=raw,
            display_name="Web Araştırma",
            response=f"{web_query} için internette araştırıyorum.",
        )
    if _looks_like_web_research_request(normalized):
        return VoiceAssistantCommand(
            intent="assistant_chat",
            raw_text=raw,
            display_name="Web Araştırma",
            response="İnternette neyi araştıracağımı tam alamadım. Örnek: internetten MDF fiyatı ara veya Google'da PVC kenar bandı bak.",
        )

    if _has_any(normalized, _CLOSE_ALL_PHRASES):
        return VoiceAssistantCommand(
            intent="close_all_forms",
            raw_text=raw,
            display_name="Tümünü Kapat",
            response="Tüm açık ekranlar kapatılıyor.",
        )

    if _has_any(normalized, _CLOSE_PHRASES):
        best = _best_form_match(normalized)
        if best is not None and best[2] >= 0.40:
            target, info, _ = best
            display = str(info["display"])
            return VoiceAssistantCommand(
                intent="close_form",
                target=target,
                raw_text=raw,
                display_name=f"{display} Kapat",
                response=f"{display} kapatılıyor.",
            )
        return VoiceAssistantCommand(
            intent="close_form",
            target="",
            raw_text=raw,
            display_name="Ekranı Kapat",
            response="Aktif ekran kapatılıyor.",
        )

    if _has_fuzzy_phrase(normalized, _SMALLTALK_PHRASES, threshold=0.78):
        return VoiceAssistantCommand(
            intent="assistant_chat",
            raw_text=raw,
            display_name="Sohbet",
            response="Buradayım kral. Program ekranlarını açabilir, sipariş arayabilir, stok ve üretim durumunu okuyabilirim.",
        )

    if _has_fuzzy_phrase(normalized, _CAPABILITY_PHRASES, threshold=0.76):
        return VoiceAssistantCommand(
            intent="assistant_chat",
            raw_text=raw,
            display_name="Program Haritası",
            response=_capability_response(),
        )

    if _has_fuzzy_phrase(normalized, _GUIDE_PHRASES, threshold=0.76):
        target = best_for_context[0] if best_for_context and best_for_context[2] >= 0.32 else ""
        return VoiceAssistantCommand(
            intent="assistant_guide",
            target=target,
            raw_text=raw,
            display_name="Yol Tarifi",
            response=_guide_response(target),
        )

    if _has_any(normalized, ("yardim", "ne diyebilirim", "komutlar", "asistan yardim")):
        return VoiceAssistantCommand(
            intent="help",
            raw_text=raw,
            display_name="Yardım",
            response=(
                "Komutlar: sipariş takibini aç, yeni sipariş aç, stok takibi aç, "
                "CNC ekranını aç, sipariş numarası ara, sipariş hangi aşamada, "
                "CNC'de ne var, stok nasıl, müşteri ara, bugünkü durum, darboğaz var mı."
            ),
        )

    if normalized == "siparis" or _has_fuzzy_phrase(
        normalized,
        ("yeni siparis", "siparis ac", "siparis gir", "siparis olustur", "yeni kayit"),
        threshold=0.74,
    ):
        return VoiceAssistantCommand(
            intent="open_form",
            target="yeni_siparis",
            raw_text=raw,
            display_name="Yeni Sipariş",
            response="Yeni Sipariş açılıyor.",
        )

    if _has_fuzzy_phrase(normalized, _REFRESH_PHRASES, threshold=0.84) and not _has_any(normalized, ("siparis", "kayit")):
        return VoiceAssistantCommand(
            intent="refresh_dashboard",
            raw_text=raw,
            display_name="Dashboard Yenile",
            response="Dashboard yenileniyor.",
        )

    order_number = _extract_order_number(normalized)
    order_status_requested = bool(order_number and _has_fuzzy_phrase(normalized, _ORDER_STATUS_PHRASES, threshold=0.74))
    if order_status_requested:
        return VoiceAssistantCommand(
            intent="read_order_status",
            query=order_number,
            raw_text=raw,
            display_name=f"Sipariş {order_number} Durumu",
            response=f"Sipariş {order_number} durumu okunuyor.",
        )

    if order_number and _has_any(normalized, ("ara", "bul", "goster", "ac", "bak", "siparis")):
        return VoiceAssistantCommand(
            intent="search_order",
            target="siparis_takip",
            query=order_number,
            raw_text=raw,
            display_name=f"Sipariş {order_number}",
            response=f"Sipariş {order_number} aranıyor.",
        )

    if _has_fuzzy_phrase(normalized, _CONTEXT_ORDER_DETAIL_PHRASES, threshold=0.78):
        return VoiceAssistantCommand(
            intent="context_order_detail",
            target="siparis_takip",
            raw_text=raw,
            display_name="Son Sipariş Detayı",
            response="Son sipariş açılıyor.",
        )

    if (
        _has_fuzzy_phrase(normalized, _CONTEXT_ORDER_STATUS_PHRASES, threshold=0.78)
        and not _has_any(normalized, ("bugun", "bugunku", "dashboard", "ozet", "rapor"))
    ):
        return VoiceAssistantCommand(
            intent="context_order_status",
            raw_text=raw,
            display_name="Son Sipariş Durumu",
            response="Son sipariş durumu okunuyor.",
        )

    customer_query = _extract_customer_query(normalized)
    if customer_query:
        return VoiceAssistantCommand(
            intent="search_customer",
            target="siparis_takip",
            query=customer_query,
            raw_text=raw,
            display_name=f"Müşteri {customer_query}",
            response=f"{customer_query} müşterisi aranıyor.",
        )

    if _has_fuzzy_phrase(normalized, _STOCK_PHRASES, threshold=0.74):
        return VoiceAssistantCommand(
            intent="read_stock_summary",
            target="stok",
            query=_stock_target_from_text(normalized),
            raw_text=raw,
            display_name="Stok Durumu",
            response="Stok durumu okunuyor.",
        )

    if _has_any(normalized, (
        "uretim ozeti",
        "uretim oku",
        "akisi oku",
        "akis oku",
        "sesli oku",
        "sesli okuma",
        "alanlari oku",
        "kartlari oku",
        "formu oku",
        "ekrandaki alanlari oku",
        "ekrandaki kartlari oku",
    )):
        return VoiceAssistantCommand(
            intent="read_today_summary",
            raw_text=raw,
            display_name="Üretim Özeti",
            response="Üretim özeti okunuyor.",
        )

    stage_target = _stage_target_from_text(normalized)
    if stage_target and (
        _has_fuzzy_phrase(normalized, _STAGE_STATUS_PHRASES, threshold=0.72)
        or (_has_any(normalized, ("oku", "soyle", "bak")) and not _has_any(normalized, ("ac", "ekran", "ekrani")))
    ):
        labels = {
            "cnc": "Siensi kesim",
            "etiket": "Etiket",
            "membran": "Membran",
            "paketleme": "Paketleme",
            "kargo": "Kargo Teslim",
            "fabrika": "Fabrika Teslim",
        }
        return VoiceAssistantCommand(
            intent="read_stage_status",
            target=stage_target,
            raw_text=raw,
            display_name=f"{labels.get(stage_target, stage_target)} Durumu",
            response=f"{labels.get(stage_target, stage_target)} durumu okunuyor.",
        )

    if best_for_context is not None and _has_any(normalized, ("ac", "acar", "acalim", "goster", "git", "ekran", "ekrani")):
        target, info, score = best_for_context
        if score >= 0.54:
            display = str(info["display"])
            return VoiceAssistantCommand(
                intent="open_form",
                target=target,
                raw_text=raw,
                display_name=display,
                response=f"{display} açılıyor.",
                meta={"early_form_match": True, "fuzzy_score": round(score, 3)},
            )

    if _has_fuzzy_phrase(normalized, _SUMMARY_PHRASES, threshold=0.76) and not _has_any(
        normalized,
        ("planla", "planlayayim", "planlayalim", "yaz", "hazirla", "olustur", "oner", "tavsiye", "fikir"),
    ):
        return VoiceAssistantCommand(
            intent="read_today_summary",
            raw_text=raw,
            display_name="Bugünkü Durum",
            response="Bugünkü durum okunuyor.",
        )

    if _has_fuzzy_phrase(normalized, _BOTTLENECK_PHRASES, threshold=0.72):
        return VoiceAssistantCommand(
            intent="read_bottleneck",
            raw_text=raw,
            display_name="Darboğaz Durumu",
            response="Darboğaz durumu okunuyor.",
            meta={"contextual": normalized in {"var mi", "ne var"}},
        )

    if normalized in {"takip", "takibi", "durum takip"}:
        return VoiceAssistantCommand(
            intent="open_form",
            target="siparis_takip",
            raw_text=raw,
            display_name="Sipariş Takibi",
            response="Sipariş Takibi açılıyor.",
            meta={"generic_tracking": True},
        )

    for target, info in FORM_COMMANDS.items():
        phrase_match = _has_any(normalized, info["phrases"])
        action_match = _has_any(normalized, ("ac", "goster", "git", "ekran", "ekrani")) or _has_action(normalized)
        bare_form_match = any(normalized == normalize_turkish(phrase) for phrase in info["phrases"])
        if phrase_match and (action_match or bare_form_match):
            display = str(info["display"])
            return VoiceAssistantCommand(
                intent="open_form",
                target=target,
                raw_text=raw,
                display_name=display,
                response=f"{display} açılıyor.",
            )

    best = best_for_context
    if best is not None:
        target, info, score = best
        action_match = _has_action(normalized)
        # Be forgiving when Vosk drops suffixes or slightly distorts one word.
        if score >= 0.54 and (action_match or len(normalized.split()) <= 5):
            display = str(info["display"])
            return VoiceAssistantCommand(
                intent="open_form",
                target=target,
                raw_text=raw,
                display_name=display,
                response=f"{display} açılıyor.",
                meta={"fuzzy_score": round(score, 3)},
            )

    personal_query = _personal_assistant_query(raw, normalized)
    if personal_query:
        return VoiceAssistantCommand(
            intent="assistant_chat",
            raw_text=raw,
            display_name="Kişisel Asistan",
            response="Bu serbest soru gibi görünüyor. Karışmaması için bunu üst bardaki Kişisel Asistan butonundan sorabilirsin.",
            meta={"personal_redirect": True},
        )

    if _has_action(normalized):
        suggestions = _command_suggestions(normalized)
        suggestion_text = " Yakın bulduklarım: " + ", ".join(suggestions) + "." if suggestions else ""
        return VoiceAssistantCommand(
            intent="unknown",
            raw_text=raw,
            response="Hangi ekranı açacağımı anlayamadım." + suggestion_text + " Daha kısa söyleyebilirsin: stok, CNC, limitler, kullanıcılar gibi.",
        )

    suggestions = _command_suggestions(normalized)
    if suggestions:
        return VoiceAssistantCommand(
            intent="assistant_chat",
            raw_text=raw,
            display_name="Öneri",
            response="Bunu komut gibi duydum. Şunlardan birini mi istedin: " + ", ".join(suggestions) + "?",
            meta={"suggestions": suggestions},
        )

    return VoiceAssistantCommand(
        intent="unknown",
        raw_text=raw,
        response="Komutu anlayamadım. Yardım, programı anlat veya hangi ekranlar var diyebilirsin.",
    )


def is_command_allowed(command: VoiceAssistantCommand, role: str, permissions: set[str] | None = None) -> bool:
    """Mirror the visible menu's coarse role/permission rules."""
    role_key = str(role or "").lower().strip()
    perms = set(permissions or set())

    if command.intent in {
        "help",
        "assistant_chat",
        "assistant_guide",
        "web_research",
        "memory_remember",
        "memory_recall",
        "memory_clear",
        "close_form",
        "close_all_forms",
    }:
        return True

    if command.intent in {
        "read_today_summary",
        "read_bottleneck",
        "read_order_status",
        "search_customer",
        "refresh_dashboard",
        "context_order_status",
    }:
        return role_key in {"admin", "ofis"}

    if command.intent == "read_stock_summary":
        command = VoiceAssistantCommand(intent="open_form", target="stok")

    if command.intent == "read_stage_status":
        if command.target in {"kargo", "fabrika"}:
            return role_key in {"admin", "ofis"}
        command = VoiceAssistantCommand(intent="open_form", target=command.target)

    target = command.target
    if command.intent in {"search_order", "context_order_detail"}:
        target = "siparis_takip"

    info = FORM_COMMANDS.get(target)
    if not info:
        return False
    if role_key not in set(info.get("roles", set())):
        return False
    if role_key == "admin":
        return True
    return str(info.get("permission") or target) in perms


class OfflineTurkishSpeechRecognizer:
    """Speech recognizer used by the Tkinter panel.

    Wake-word listening records short WAV windows.  Command transcription can
    use Groq or OpenAI cloud STT, with optional Vosk fallback.
    """

    @staticmethod
    def _resource_root() -> Path:
        if getattr(sys, "frozen", False):
            meipass = getattr(sys, "_MEIPASS", "")
            if meipass:
                return Path(meipass)
            return Path(sys.executable).resolve().parent
        return Path(__file__).resolve().parents[1]

    @classmethod
    def _embedded_model_candidates(cls) -> list[Path]:
        root = cls._resource_root()
        return [
            root / "assets" / "vosk" / "vosk-model-small-tr-0.3",
            root / "vosk-model-small-tr-0.3",
        ]

    @classmethod
    def _resolve_model_path(cls, configured_path: str | os.PathLike[str] | None) -> str:
        configured = str(configured_path or "").strip()
        if configured:
            path = Path(configured).expanduser()
            if cls._validate_vosk_model_path(path) is None:
                return str(path)

        for candidate in cls._embedded_model_candidates():
            if cls._validate_vosk_model_path(candidate) is None:
                return str(candidate)

        return configured

    def __init__(self, model_path: str | os.PathLike[str] | None = None, sample_rate: int = DEFAULT_SAMPLE_RATE):
        configured_model_path = model_path or os.getenv("MODEKS_VOSK_MODEL_PATH", "")
        self.model_path = self._resolve_model_path(configured_model_path)
        self.sample_rate = int(sample_rate or DEFAULT_SAMPLE_RATE)
        self.input_device: int | None = None  # panel tarafından set edilir
        self.provider = str(os.getenv("MODEKS_STT_PROVIDER", "groq") or "groq").strip().lower()

        self.groq_model = str(os.getenv("MODEKS_GROQ_STT_MODEL", DEFAULT_GROQ_STT_MODEL) or DEFAULT_GROQ_STT_MODEL).strip()
        self.groq_prompt = str(os.getenv("MODEKS_GROQ_STT_PROMPT", DEFAULT_GROQ_STT_PROMPT) or DEFAULT_GROQ_STT_PROMPT)
        self.groq_fallback_vosk = str(os.getenv("MODEKS_GROQ_STT_FALLBACK_VOSK", "1")).strip().lower() in {"1", "true", "yes", "on"}

        self.openai_model = str(os.getenv("MODEKS_OPENAI_STT_MODEL", DEFAULT_OPENAI_STT_MODEL) or DEFAULT_OPENAI_STT_MODEL).strip()
        self.openai_prompt = str(os.getenv("MODEKS_OPENAI_STT_PROMPT", DEFAULT_OPENAI_STT_PROMPT) or DEFAULT_OPENAI_STT_PROMPT)
        self.openai_fallback_vosk = str(os.getenv("MODEKS_OPENAI_STT_FALLBACK_VOSK", "1")).strip().lower() in {"1", "true", "yes", "on"}

        self._model = None

    # -----------------------------
    # Provider / availability
    # -----------------------------

    @staticmethod
    def _groq_api_key() -> str:
        return str(os.getenv("GROQ_API_KEY", "") or "").strip()

    @staticmethod
    def _openai_api_key() -> str:
        return str(os.getenv("OPENAI_API_KEY", "") or "").strip()

    def _provider_name(self) -> str:
        if self.provider in {"groq", "cloud"} and self._groq_api_key():
            return "groq"
        if self.provider in {"openai", "oai"} and self._openai_api_key():
            return "openai"
        if self.provider == "cloud":
            if self._groq_api_key():
                return "groq"
            if self._openai_api_key():
                return "openai"
        return self.provider

    def _fallback_vosk_enabled(self) -> bool:
        if self.provider in {"groq", "cloud"}:
            return bool(self.groq_fallback_vosk)
        if self.provider in {"openai", "oai"}:
            return bool(self.openai_fallback_vosk)
        return True

    def availability(self) -> VoiceAssistantAvailability:
        try:
            import sounddevice  # noqa: F401
        except Exception as exc:
            return VoiceAssistantAvailability(
                False,
                "sounddevice paketi eksik. Kurulum: pip install sounddevice. "
                f"Detay: {str(exc)[:120]}",
            )

        provider = self._provider_name()
        if provider == "groq":
            if not self._groq_api_key():
                return self._cloud_missing_key_availability("GROQ_API_KEY", "Groq")
            return VoiceAssistantAvailability(True, f"Hazır (Groq Whisper: {self.groq_model})")

        if provider in {"openai", "oai"}:
            if not self._openai_api_key():
                return self._cloud_missing_key_availability("OPENAI_API_KEY", "OpenAI")
            return VoiceAssistantAvailability(True, f"Hazır (OpenAI Transcribe: {self.openai_model})")

        return self._vosk_availability()

    def _cloud_missing_key_availability(self, key_name: str, label: str) -> VoiceAssistantAvailability:
        if self._fallback_vosk_enabled():
            local = self._vosk_availability()
            if local.ok:
                return VoiceAssistantAvailability(True, f"{key_name} yok; Vosk yedeğiyle hazır.")
        return VoiceAssistantAvailability(False, f"{key_name} ayarlı değil. {label} API key'i .env dosyasına eklenmeli.")

    @staticmethod
    def _validate_vosk_model_path(path: Path) -> str | None:
        if not path.exists():
            return f"Vosk model klasörü bulunamadı: {path}"
        if not path.is_dir():
            return f"Vosk model yolu klasör değil: {path}"

        directory_model_dirs = ("am", "conf", "graph")
        flat_model_files = ("final.mdl", "HCLr.fst", "Gr.fst", "mfcc.conf")
        has_directory_layout = all((path / name).is_dir() for name in directory_model_dirs)
        has_flat_layout = all((path / name).is_file() for name in flat_model_files)
        if not has_directory_layout and not has_flat_layout:
            missing_dirs = [name for name in directory_model_dirs if not (path / name).is_dir()]
            missing_files = [name for name in flat_model_files if not (path / name).is_file()]
            missing_parts = []
            if missing_dirs:
                missing_parts.append("klasörler: " + ", ".join(missing_dirs))
            if missing_files:
                missing_parts.append("dosyalar: " + ", ".join(missing_files))
            missing_text = "; ".join(missing_parts)
            return (
                f"Vosk model klasörü eksik/bozuk: {path}. "
                f"Eksik {missing_text}. "
                "Türkçe modeli yeniden indirip tam klasörü MODEKS_VOSK_MODEL_PATH olarak gösterin."
            )

        if has_directory_layout and not any((path / "am").glob("*.mdl")):
            return (
                f"Vosk model klasörü eksik/bozuk: {path}. "
                "am klasöründe model dosyası bulunamadı."
            )

        return None

    def _vosk_availability(self) -> VoiceAssistantAvailability:
        try:
            import vosk  # noqa: F401
            import sounddevice  # noqa: F401
        except Exception as exc:
            return VoiceAssistantAvailability(
                False,
                "Sesli asistan paketleri eksik. Kurulum: pip install vosk sounddevice. "
                f"Detay: {str(exc)[:120]}",
            )

        if not self.model_path:
            return VoiceAssistantAvailability(
                False,
                "Türkçe Vosk model yolu ayarlı değil. MODEKS_VOSK_MODEL_PATH değerini .env dosyasına ekleyin.",
            )

        path = Path(self.model_path).expanduser()
        model_error = self._validate_vosk_model_path(path)
        if model_error:
            return VoiceAssistantAvailability(False, model_error)

        return VoiceAssistantAvailability(True, "Hazır (Vosk)")

    # -----------------------------
    # Audio recording / local Vosk
    # -----------------------------

    def _load_model(self):
        try:
            from vosk import SetLogLevel
            SetLogLevel(-1)
        except Exception:
            pass
        if self._model is None:
            from vosk import Model
            path = Path(self.model_path).expanduser()
            model_error = self._validate_vosk_model_path(path)
            if model_error:
                raise RuntimeError(model_error)
            try:
                self._model = Model(str(path))
            except Exception as exc:
                raise RuntimeError(f"Vosk modeli yüklenemedi: {path}. Detay: {str(exc)[:160]}") from exc
        return self._model

    def _record_wav_bytes(self, seconds: float) -> bytes:
        import sounddevice as sd

        audio_queue: queue.Queue[bytes] = queue.Queue()
        seconds = max(0.8, min(float(seconds or DEFAULT_LISTEN_SECONDS), 12.0))

        def _callback(indata, frames, time_info, status):
            audio_queue.put(bytes(indata))

        chunks: list[bytes] = []
        started = time.monotonic()
        _dev = self.input_device if (self.input_device is not None and self.input_device >= 0) else None
        with sd.RawInputStream(
            samplerate=self.sample_rate,
            blocksize=8000,
            device=_dev,
            dtype="int16",
            channels=1,
            callback=_callback,
        ):
            while time.monotonic() - started < seconds:
                try:
                    chunks.append(audio_queue.get(timeout=0.25))
                except queue.Empty:
                    continue

        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(self.sample_rate)
            wav.writeframes(b"".join(chunks))
        return buffer.getvalue()

    def _listen_vosk_text(self, seconds: float, grammar: list[str] | None = None) -> str:
        availability = self._vosk_availability()
        if not availability.ok:
            raise RuntimeError(availability.message)

        import sounddevice as sd
        from vosk import KaldiRecognizer, SetLogLevel
        SetLogLevel(-1)

        model = self._load_model()
        recognizer = KaldiRecognizer(model, self.sample_rate)
        audio_queue: queue.Queue[bytes] = queue.Queue()
        seconds = max(0.8, min(float(seconds or DEFAULT_LISTEN_SECONDS), 12.0))

        import struct

        total_sq = 0.0
        total_n = 0

        def _callback(indata, frames, time_info, status):
            audio_queue.put(bytes(indata))

        started = time.monotonic()
        _dev = self.input_device if (self.input_device is not None and self.input_device >= 0) else None
        with sd.RawInputStream(
            samplerate=self.sample_rate,
            blocksize=8000,
            device=_dev,
            dtype="int16",
            channels=1,
            callback=_callback,
        ):
            while time.monotonic() - started < seconds:
                try:
                    data = audio_queue.get(timeout=0.25)
                except queue.Empty:
                    continue
                n = len(data) // 2
                if n > 0:
                    samples = struct.unpack(f"<{n}h", data)
                    total_sq += sum(s * s for s in samples)
                    total_n += n
                recognizer.AcceptWaveform(data)

        rms = (total_sq / total_n) ** 0.5 if total_n > 0 else 0.0
        if rms < 80.0:
            raise SilentAudioError(
                f"Mikrofon sessiz (RMS={rms:.1f}). "
                "Ses sinyali alınamadı — sanal/loopback cihaz gerçek ses yakalamıyor. "
                "RDP > Yerel Kaynaklar > Uzak ses > Uzaktan ses kaydı: "
                "'Bu bilgisayardan kaydet' seçin veya gerçek mikrofon bağlayın."
            )

        result = json.loads(recognizer.FinalResult() or "{}")
        return str(result.get("text") or "").strip()

    def _transcribe_wav_vosk(self, wav_bytes: bytes, grammar: list[str] | None = None) -> str:
        availability = self._vosk_availability()
        if not availability.ok:
            raise RuntimeError(availability.message)

        from vosk import KaldiRecognizer, SetLogLevel
        SetLogLevel(-1)

        with wave.open(io.BytesIO(wav_bytes), "rb") as wav:
            sample_rate = wav.getframerate() or self.sample_rate
            model = self._load_model()
            recognizer = KaldiRecognizer(model, sample_rate)
            while True:
                data = wav.readframes(4000)
                if not data:
                    break
                recognizer.AcceptWaveform(data)
        result = json.loads(recognizer.FinalResult() or "{}")
        return str(result.get("text") or "").strip()

    # -----------------------------
    # Cloud transcription
    # -----------------------------

    @staticmethod
    def _add_multipart_field(parts: list[bytes], boundary: str, name: str, value: str):
        parts.append(f"--{boundary}\r\n".encode("utf-8"))
        parts.append(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8"))
        parts.append(str(value).encode("utf-8"))
        parts.append(b"\r\n")

    @staticmethod
    def _add_multipart_file(parts: list[bytes], boundary: str, name: str, filename: str, content: bytes, content_type: str):
        parts.append(f"--{boundary}\r\n".encode("utf-8"))
        parts.append(
            (
                f'Content-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'
                f"Content-Type: {content_type}\r\n\r\n"
            ).encode("utf-8")
        )
        parts.append(content)
        parts.append(b"\r\n")

    def _post_transcription(self, *, url: str, api_key: str, model: str, wav_bytes: bytes,
                            prompt: str | None, temperature: float | None = None) -> str:
        boundary = "----MODEKSSTTBoundary" + uuid.uuid4().hex
        parts: list[bytes] = []
        self._add_multipart_field(parts, boundary, "model", model)
        self._add_multipart_field(parts, boundary, "language", "tr")
        self._add_multipart_field(parts, boundary, "response_format", "json")
        if prompt:
            self._add_multipart_field(parts, boundary, "prompt", prompt[:500])
        if temperature is not None:
            self._add_multipart_field(parts, boundary, "temperature", str(temperature))
        self._add_multipart_file(parts, boundary, "file", "modeks-command.wav", wav_bytes, "audio/wav")
        parts.append(f"--{boundary}--\r\n".encode("utf-8"))
        body = b"".join(parts)

        req = urllib.request.Request(
            url,
            data=body,
            method="POST",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                # Groq tarafında Cloudflare 403 / error 1010 yememek için User-Agent şart.
                "User-Agent": "MODEKS-CRM-VoiceAssistant/1.0 (Python urllib)",
                "Accept": "application/json",
                "Connection": "close",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                payload = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:700]
            raise RuntimeError(f"STT HTTP {exc.code}: {detail}. Eğer Groq 403 / error code 1010 ise API key, model izni veya User-Agent/Cloudflare engeli kontrol edin.") from exc
        data = json.loads(payload or "{}")
        return str(data.get("text") or "").strip()

    def _groq_transcribe_wav(self, wav_bytes: bytes, prompt: str | None = None, temperature: float | None = None) -> str:
        api_key = self._groq_api_key()
        if not api_key:
            raise RuntimeError("GROQ_API_KEY ayarlı değil. GroqCloud'dan ücretsiz key alıp .env'e ekleyin.")
        return self._post_transcription(
            url="https://api.groq.com/openai/v1/audio/transcriptions",
            api_key=api_key,
            model=self.groq_model,
            wav_bytes=wav_bytes,
            prompt=prompt if prompt is not None else self.groq_prompt,
            temperature=temperature,
        )

    def _openai_transcribe_wav(self, wav_bytes: bytes, prompt: str | None = None, temperature: float | None = None) -> str:
        api_key = self._openai_api_key()
        if not api_key:
            raise RuntimeError("OPENAI_API_KEY ayarlı değil. OpenAI API key'i .env'e ekleyin.")
        return self._post_transcription(
            url="https://api.openai.com/v1/audio/transcriptions",
            api_key=api_key,
            model=self.openai_model,
            wav_bytes=wav_bytes,
            prompt=prompt if prompt is not None else self.openai_prompt,
            temperature=temperature,
        )

    def _cloud_transcribe_wav(self, wav_bytes: bytes, prompt: str | None = None, temperature: float | None = None) -> str:
        provider = self._provider_name()
        if provider == "groq":
            return self._groq_transcribe_wav(wav_bytes, prompt=prompt, temperature=temperature)
        if provider in {"openai", "oai"}:
            return self._openai_transcribe_wav(wav_bytes, prompt=prompt, temperature=temperature)
        if self._groq_api_key():
            return self._groq_transcribe_wav(wav_bytes, prompt=prompt, temperature=temperature)
        if self._openai_api_key():
            return self._openai_transcribe_wav(wav_bytes, prompt=prompt, temperature=temperature)
        raise RuntimeError("Cloud STT için GROQ_API_KEY veya OPENAI_API_KEY bulunamadı.")

    def _listen_cloud_text(self, seconds: float = DEFAULT_LISTEN_SECONDS) -> str:
        wav_bytes = self._record_wav_bytes(seconds)
        if not self._wav_has_speech(wav_bytes):
            return ""
        return self._cloud_transcribe_wav(wav_bytes)

    def listen_once(self, seconds: float = DEFAULT_LISTEN_SECONDS) -> str:
        provider = self._provider_name()
        if provider in {"groq", "openai", "oai", "cloud"}:
            wav_bytes = self._record_wav_bytes(seconds)
            if not self._wav_has_speech(wav_bytes):
                rms = self._wav_rms(wav_bytes)
                if rms < 80.0:
                    raise SilentAudioError(
                        f"Mikrofon sessiz (RMS={rms:.1f}). "
                        "Ses sinyali alınamadı — CABLE Output loopback cihazından ses gelmiyor. "
                        "Gerçek bir mikrofon bağlayın veya RDP > Yerel Kaynaklar > "
                        "Uzak ses > Uzaktan ses kaydı: 'Bu bilgisayardan kaydet' seçin."
                    )
                return ""
            try:
                return self._cloud_transcribe_wav(wav_bytes)
            except Exception:
                if not self._fallback_vosk_enabled():
                    raise
                return self._transcribe_wav_vosk(wav_bytes)
        return self._listen_vosk_text(seconds)

    # -----------------------------
    # Speech gate / wake word
    # -----------------------------

    @staticmethod
    def _env_float(name: str, default: float) -> float:
        try:
            return float(str(os.getenv(name, str(default))).replace(",", "."))
        except Exception:
            return float(default)

    def _wav_rms(self, wav_bytes: bytes) -> float:
        try:
            import struct
            with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
                raw = wf.readframes(wf.getnframes())
            n = len(raw) // 2
            if n == 0:
                return 0.0
            samples = struct.unpack(f"<{n}h", raw)
            return (sum(s * s for s in samples) / n) ** 0.5
        except Exception:
            return 0.0

    def _wav_has_speech(self, wav_bytes: bytes, frame_rms_threshold: float | None = None,
                        min_speech_ratio: float | None = None) -> bool:
        """Simple VAD.  Filters fan/keyboard/background noise before cloud STT."""
        frame_rms_threshold = float(frame_rms_threshold if frame_rms_threshold is not None else self._env_float("MODEKS_WAKE_FRAME_RMS", 650.0))
        min_speech_ratio = float(min_speech_ratio if min_speech_ratio is not None else self._env_float("MODEKS_WAKE_SPEECH_RATIO", 0.16))
        try:
            import struct
            with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
                rate = wf.getframerate() or DEFAULT_SAMPLE_RATE
                raw = wf.readframes(wf.getnframes())

            chunk_frames = max(1, rate // 50)  # 20 ms
            chunk_bytes = chunk_frames * 2
            total = active = 0
            for i in range(0, len(raw) - chunk_bytes, chunk_bytes):
                chunk = raw[i : i + chunk_bytes]
                n = len(chunk) // 2
                if n <= 0:
                    continue
                samples = struct.unpack(f"<{n}h", chunk)
                rms = (sum(s * s for s in samples) / n) ** 0.5
                total += 1
                if rms > frame_rms_threshold:
                    active += 1
            return total > 0 and (active / total) >= min_speech_ratio
        except Exception:
            return False

    def listen_for_wake(self, seconds: float = DEFAULT_WAKE_LISTEN_SECONDS) -> tuple[bool, str]:
        """Return (wake_detected, raw_text).  Used by VoiceAssistantPanel."""
        try:
            wav_bytes = self._record_wav_bytes(seconds)
        except Exception:
            text = self._listen_vosk_text(seconds)
            return is_wake_word(text), text

        # Fast gate: if window is basically silent, do not call cloud STT.
        wake_rms_min = self._env_float("MODEKS_WAKE_RMS_MIN", 350.0)
        if self._wav_rms(wav_bytes) < wake_rms_min:
            return False, ""

        if not self._wav_has_speech(wav_bytes):
            return False, ""

        provider = self._provider_name()
        if provider in {"groq", "openai", "oai", "cloud"}:
            try:
                prompt = _GROQ_WAKE_PROMPT if provider == "groq" else _OPENAI_WAKE_PROMPT
                text = self._cloud_transcribe_wav(wav_bytes, prompt=prompt, temperature=0)
                return is_wake_word(text), text
            except Exception as exc:
                logger.debug("Cloud wake transkripsiyon hatası: %s", exc)
                if not self._fallback_vosk_enabled():
                    raise

        text = self._transcribe_wav_vosk(wav_bytes)
        return is_wake_word(text), text
