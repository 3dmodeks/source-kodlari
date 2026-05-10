"""Groq-backed personal assistant for MODEKS — DuckDuckGo web arama destekli.

Guncel sorularda (doviz, hava, haberler) DuckDuckGo'dan veri ceker,
sonucu Groq Llama modeline baglamsal olarak verir.
Hicbir ek API key gerekmez; tamamen ucretsizdir.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import sys
import urllib.error
import urllib.request


DEFAULT_GROQ_CHAT_MODEL = "llama-3.3-70b-versatile"
DEFAULT_TIMEOUT = 35

# Guncel bilgi gerektiren anahtar kelimeler (Turkce + Ingilizce)
_SEARCH_KEYWORDS = (
    "bugün", "bugun", "hava", "dolar", "euro", "fiyat", "kur",
    "haberler", "son dakika", "kaç", "kac", "ne kadar",
    "today", "weather", "price", "news", "latest",
    "borsa", "altın", "altin", "parite", "enflasyon",
)


@dataclass(frozen=True)
class GroqAssistantAnswer:
    ok: bool
    answer: str
    error: str = ""
    model: str = ""
    used_search: bool = False


def _load_env() -> None:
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


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value in (None, ""):
        return default
    return str(value).strip().lower() in {"1", "true", "yes", "on", "evet"}


def groq_chat_available() -> tuple[bool, str]:
    _load_env()
    if not _env_bool("MODEKS_ASSISTANT_GROQ_CHAT", True):
        return False, "Groq kişisel asistan ayarlardan kapalı."
    if not str(os.getenv("GROQ_API_KEY", "") or "").strip():
        return False, "GROQ_API_KEY ayarlı değil."
    return True, "Hazır"


def _needs_web_search(question: str) -> bool:
    q_low = str(question or "").lower()
    return any(kw in q_low for kw in _SEARCH_KEYWORDS)


def ask_groq_personal_assistant(
    question: str,
    *,
    memory: str = "",
    user: str = "",
    role: str = "",
    program_context: str = "",
    timeout: int = DEFAULT_TIMEOUT,
) -> GroqAssistantAnswer:
    _load_env()
    enabled, reason = groq_chat_available()
    if not enabled:
        return GroqAssistantAnswer(False, reason, reason)

    q = str(question or "").strip()
    if not q:
        return GroqAssistantAnswer(False, "Soruyu alamadım. Tekrar söyler misin?", "empty question")

    api_key = str(os.getenv("GROQ_API_KEY", "") or "").strip()
    model = str(os.getenv("MODEKS_GROQ_CHAT_MODEL", DEFAULT_GROQ_CHAT_MODEL) or DEFAULT_GROQ_CHAT_MODEL).strip()
    temperature = float(str(os.getenv("MODEKS_GROQ_CHAT_TEMPERATURE", "0.35") or "0.35").replace(",", "."))
    max_tokens = int(str(os.getenv("MODEKS_GROQ_CHAT_MAX_TOKENS", "800") or "800"))

    # --- Web araması (guncel sorular icin) ---
    web_context = ""
    used_search = False
    search_enabled = _env_bool("MODEKS_GROQ_WEB_SEARCH", True)
    if search_enabled and _needs_web_search(q):
        try:
            from core.web_search import search as _web_search
            result = _web_search(q, timeout=8)
            if result.ok:
                web_context = result.as_context(max_chars=1500)
                used_search = True
        except Exception:
            pass

    system_prompt = (
        "Sen MODEKS Sipariş Yönetim Sistemi içinde çalışan Türkçe kişisel asistansın. "
        "Kullanıcıya sıcak, net, makul ve uygulanabilir cevap ver. "
        "Program içi veri değiştirme, sipariş silme, kayıt güncelleme veya yetki aşma işlemi yaptığını asla iddia etme. "
        "Ekran açma/sipariş arama gibi işler ayrı güvenli komutlarla yapılır. "
        "Web arama sonucu verilmişse onu öncelikli kullan ve kaynağı belirt. "
        "Cevapları genelde 3-7 cümlede tut; gerekirse kısa maddeler kullan."
    )

    context_lines = []
    if user or role:
        context_lines.append(f"Kullanıcı: {user or '-'} | Rol: {role or '-'}")
    if program_context:
        context_lines.append("Program bağlamı: " + str(program_context)[:1000])
    if memory:
        context_lines.append("Önceki konuşmalar: " + str(memory)[:1200])
    if web_context:
        context_lines.append("🌐 Web arama sonucu:\n" + web_context)

    messages = [{"role": "system", "content": system_prompt}]
    if context_lines:
        messages.append({"role": "system", "content": "\n".join(context_lines)})
    messages.append({"role": "user", "content": q})

    payload = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    req = urllib.request.Request(
        "https://api.groq.com/openai/v1/chat/completions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "MODEKS-CRM-PersonalAssistant/1.0",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        data = json.loads(raw or "{}")
        answer = str(data.get("choices", [{}])[0].get("message", {}).get("content") or "").strip()
        if not answer:
            return GroqAssistantAnswer(False, "Groq cevap üretemedi.", "empty response", model)
        return GroqAssistantAnswer(True, answer, "", model, used_search)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:500]
        return GroqAssistantAnswer(False, f"Groq cevap veremedi: HTTP {exc.code}", detail, model)
    except Exception as exc:
        return GroqAssistantAnswer(False, "Groq kişisel asistanına ulaşılamadı.", str(exc)[:500], model)
