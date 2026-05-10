"""Ucretsiz web arama modulu — DuckDuckGo (API key gerekmez).

Groq/Gemini gibi LLM'lere gercek zamanli internet verisi saglar.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field


DEFAULT_TIMEOUT   = 10
MAX_RESULTS       = 5
DDG_INSTANT_URL   = "https://api.duckduckgo.com/"
DDG_SEARCH_URL    = "https://html.duckduckgo.com/html/"


@dataclass
class SearchResult:
    title: str
    snippet: str
    url: str = ""


@dataclass
class WebSearchResponse:
    ok: bool
    query: str
    results: list[SearchResult] = field(default_factory=list)
    abstract: str = ""
    error: str = ""

    def as_context(self, max_chars: int = 2000) -> str:
        """LLM'e gecirmeye hazir ozet metin."""
        parts = []
        if self.abstract:
            parts.append(f"Ozet: {self.abstract}")
        for i, r in enumerate(self.results, 1):
            parts.append(f"{i}. {r.title}: {r.snippet}")
            if len("\n".join(parts)) > max_chars:
                break
        return "\n".join(parts)[:max_chars]


def search(query: str, *, timeout: int = DEFAULT_TIMEOUT, max_results: int = MAX_RESULTS) -> WebSearchResponse:
    """
    DuckDuckGo Instant Answer API ile arama yapar.
    Hicbir API key gerektirmez, tamamen ucretsizdir.
    """
    q = str(query or "").strip()
    if not q:
        return WebSearchResponse(False, q, error="Bos sorgu")

    # --- Adim 1: Instant Answer API (ozet, bilgi kutusu) ---
    params = urllib.parse.urlencode({
        "q": q,
        "format": "json",
        "no_html": "1",
        "skip_disambig": "1",
        "t": "MODEKS_CRM",
    })
    url = f"{DDG_INSTANT_URL}?{params}"
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "MODEKS-CRM/1.0 (web search; contact: 3dmodeks@gmail.com)"},
    )

    abstract = ""
    results: list[SearchResult] = []

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        data = json.loads(raw or "{}")

        abstract = str(data.get("AbstractText") or data.get("Answer") or "").strip()

        # Related topics -> sonuc listesi
        for topic in (data.get("RelatedTopics") or [])[:max_results]:
            if isinstance(topic, dict) and topic.get("Text"):
                results.append(SearchResult(
                    title=str(topic.get("Text", "")[:80]),
                    snippet=str(topic.get("Text", "")[:200]),
                    url=str(topic.get("FirstURL") or ""),
                ))

        # Infobox
        if not abstract:
            infobox = data.get("Infobox") or {}
            content = infobox.get("content") or []
            bits = [str(c.get("value", "")) for c in content if c.get("value")]
            if bits:
                abstract = " | ".join(bits[:3])

    except Exception:
        pass  # Instant API basarisiz olabilir, devam et

    # --- Adim 2: HTML arama sayfasını parse et (basit, robust) ---
    if not results and not abstract:
        try:
            form_data = urllib.parse.urlencode({"q": q, "b": "", "kl": "tr-tr"}).encode()
            html_req = urllib.request.Request(
                DDG_SEARCH_URL,
                data=form_data,
                method="POST",
                headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Accept-Language": "tr-TR,tr;q=0.9",
                },
            )
            with urllib.request.urlopen(html_req, timeout=timeout) as resp:
                html = resp.read().decode("utf-8", errors="replace")

            # Basit regex ile snippet'leri cek (BeautifulSoup gerektirmez)
            import re
            snippets = re.findall(
                r'class="result__snippet"[^>]*>(.*?)</a>',
                html,
                re.DOTALL,
            )
            titles = re.findall(
                r'class="result__title"[^>]*>.*?<a[^>]*>(.*?)</a>',
                html,
                re.DOTALL,
            )
            clean = lambda s: re.sub(r"<[^>]+>", "", s).strip()
            for t, s in zip(titles[:max_results], snippets[:max_results]):
                results.append(SearchResult(title=clean(t)[:80], snippet=clean(s)[:200]))

        except Exception:
            pass

    if not abstract and not results:
        return WebSearchResponse(False, q, error="Arama sonucu bulunamadi.")

    return WebSearchResponse(True, q, results=results[:max_results], abstract=abstract)
