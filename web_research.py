"""Small dependency-free web research helper for the voice assistant."""

from __future__ import annotations

from dataclasses import dataclass
from html import unescape
from html.parser import HTMLParser
import re
import unicodedata
import urllib.parse
import urllib.request


DEFAULT_TIMEOUT = 8


@dataclass(frozen=True)
class WebResult:
    title: str
    url: str
    snippet: str = ""


@dataclass(frozen=True)
class WebResearchAnswer:
    ok: bool
    query: str
    answer: str
    results: list[WebResult]
    error: str = ""


class _DuckDuckGoParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.results: list[WebResult] = []
        self._in_title = False
        self._in_snippet = False
        self._current_href = ""
        self._title_parts: list[str] = []
        self._snippet_parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        attrs_dict = dict(attrs or [])
        classes = attrs_dict.get("class", "")
        if tag == "a" and "result__a" in classes:
            self._in_title = True
            self._current_href = attrs_dict.get("href", "")
            self._title_parts = []
            self._snippet_parts = []
        elif tag in {"a", "div"} and "result__snippet" in classes:
            self._in_snippet = True

    def handle_endtag(self, tag):
        if tag == "a" and self._in_title:
            self._in_title = False
            title = _clean(" ".join(self._title_parts))
            url = _clean_result_url(self._current_href)
            if title and url:
                self.results.append(WebResult(title=title, url=url))
        elif tag in {"a", "div"} and self._in_snippet:
            self._in_snippet = False
            snippet = _clean(" ".join(self._snippet_parts))
            if snippet and self.results:
                last = self.results[-1]
                if not last.snippet:
                    self.results[-1] = WebResult(last.title, last.url, snippet)

    def handle_data(self, data):
        if self._in_title:
            self._title_parts.append(data)
        if self._in_snippet:
            self._snippet_parts.append(data)


def _clean(value: str) -> str:
    text = unescape(str(value or ""))
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _clean_result_url(url: str) -> str:
    value = unescape(str(url or "").strip())
    if value.startswith("//duckduckgo.com/l/?"):
        value = "https:" + value
    if "duckduckgo.com/l/?" in value:
        parsed = urllib.parse.urlparse(value)
        query = urllib.parse.parse_qs(parsed.query)
        uddg = query.get("uddg", [""])[0]
        if uddg:
            return urllib.parse.unquote(uddg)
    return value


def _fetch(url: str, timeout: int = DEFAULT_TIMEOUT) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 MODEKS-VoiceAssistant/1.0",
            "Accept-Language": "tr-TR,tr;q=0.9,en;q=0.6",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        charset = resp.headers.get_content_charset() or "utf-8"
        return resp.read().decode(charset, errors="replace")


def search_web(query: str, max_results: int = 5, timeout: int = DEFAULT_TIMEOUT) -> list[WebResult]:
    q = str(query or "").strip()
    if not q:
        return []
    url = "https://duckduckgo.com/html/?" + urllib.parse.urlencode({"q": q, "kl": "tr-tr"})
    html = _fetch(url, timeout=timeout)
    parser = _DuckDuckGoParser()
    parser.feed(html)
    results = []
    seen = set()
    for item in parser.results:
        key = item.url.lower()
        if key in seen:
            continue
        seen.add(key)
        results.append(item)
        if len(results) >= max_results:
            break
    return results


def research_web(query: str, max_results: int = 4, timeout: int = DEFAULT_TIMEOUT) -> WebResearchAnswer:
    q = str(query or "").strip()
    if not q:
        return WebResearchAnswer(False, q, "Araştırılacak konu bulunamadı.", [], "empty query")
    try:
        results = search_web(q, max_results=max_results, timeout=timeout)
    except Exception as exc:
        return WebResearchAnswer(
            False,
            q,
            "İnternet araştırması yapılamadı. Bağlantıyı veya erişimi kontrol et.",
            [],
            str(exc)[:300],
        )
    if not results:
        return WebResearchAnswer(False, q, f"{q} için web sonucu bulunamadı.", [], "no results")

    lines = [f"İnternet araştırması: {q}."]
    if results[0].snippet:
        lines.append(f"Kısa cevap: {results[0].snippet}")
    lines.append("Öne çıkan kaynaklar:")
    for idx, item in enumerate(results, start=1):
        snippet = f" - {item.snippet}" if item.snippet else ""
        lines.append(f"{idx}. {item.title}{snippet}")
    lines.append("Kaynak linkleri: " + " | ".join(item.url for item in results[:3]))
    lines.append("Not: Web sonuçları dış kaynaklardan gelir; kritik karar öncesi kaynakları açıp doğrulamak iyi olur.")
    return WebResearchAnswer(True, q, " ".join(lines), results)


_WEB_MARKERS = {
    "internet",
    "internette",
    "internetde",
    "internetten",
    "web",
    "webde",
    "webden",
    "google",
    "googleda",
    "googleden",
    "googlea",
}

_WEB_ACTIONS = {
    "ara",
    "arat",
    "arattir",
    "arastir",
    "arastirma",
    "arastirmasi",
    "aramasi",
    "bak",
    "bul",
    "sorgula",
}

_QUERY_FILLERS = {
    "asistan",
    "lutfen",
    "lutfem",
    "bir",
    "bi",
    "bana",
    "icin",
    "hakkinda",
    "ile",
    "ilgili",
    "musun",
    "misin",
    "eder",
    "ederim",
    "olur",
    "yap",
    "yapar",
    "yaparim",
    "da",
    "de",
}


def _normalize_for_query(text: str) -> str:
    value = str(text or "").strip().lower().replace("ı", "i")
    value = unicodedata.normalize("NFKD", value)
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    value = re.sub(r"[^a-z0-9\s]", " ", value)
    return " ".join(value.split())


def _looks_like_local_program_search(normalized: str) -> bool:
    tokens = set(normalized.split())
    if tokens & {"internet", "internette", "internetde", "internetten", "web", "webde", "webden", "google", "googleda"}:
        return False
    if "arastir" in tokens or "arastirma" in tokens:
        return False
    return bool((tokens & {"siparis", "musteri", "cari", "firma"}) and (tokens & {"ara", "bul", "goster", "ac"}))


def _strip_web_query_words(normalized: str) -> str:
    normalized = re.sub(r"\b(?:hey\s+)?modeks\s+asistan(?:im|im)?\b", " asistan ", normalized)
    tokens = []
    for token in normalized.split():
        if token in _WEB_MARKERS or token in _WEB_ACTIONS or token in _QUERY_FILLERS:
            continue
        tokens.append(token)
    query = " ".join(tokens)
    query = re.sub(r"\b(?:arama|arastirma)\s+(?:yap|yapar|yapalim)\b", " ", query)
    query = _clean(query)
    if query in {"ne", "nedir", "nasil", "mi", "midir", "mu"}:
        return ""
    return query


def _is_vague_web_query(query: str) -> bool:
    normalized = _normalize_for_query(query)
    return normalized in {"", "ne", "nedir", "nasil", "mi", "midir", "mu"}


def extract_web_query(text: str) -> str:
    raw = str(text or "").strip()
    normalized = _normalize_for_query(raw)
    if not normalized or _looks_like_local_program_search(normalized):
        return ""

    tokens = set(normalized.split())
    has_web_marker = bool(tokens & _WEB_MARKERS)
    has_research_action = bool(tokens & _WEB_ACTIONS)
    has_web_phrase = bool(
        re.search(
            r"\b(?:internet|web|google)\s+(?:aramasi|arastirmasi|ara|arastir|bak|sorgula)\b",
            normalized,
        )
    )

    if has_web_marker and (has_research_action or has_web_phrase):
        query = _strip_web_query_words(normalized)
        if len(query) >= 2:
            return query

    if "arastir" in tokens or "arastirma" in tokens:
        query = _strip_web_query_words(normalized)
        if len(query) >= 2:
            return query

    patterns = (
        r"^(?:internette|internetde|internetten|webde|web'de|google'da|googleda)\s+(.+?)\s+(?:ara|araştır|arastir|bak)$",
        r"^(?:internette|internetde|internetten|webde|web'de|google'da|googleda)\s+(?:ara|araştır|arastir|bak)\s+(.+)$",
        r"^(?:araştır|arastir|web ara|internette ara|internetten bak|google ara|google'da ara|googleda ara)\s+(.+)$",
        r"^(.+?)\s+(?:internette|internetde|webde)\s+(?:ara|araştır|arastir|bak)$",
    )
    for pattern in patterns:
        match = re.search(pattern, raw, flags=re.IGNORECASE)
        if match:
            query = re.sub(r"\b(asistan|lütfen|lutfen)\b", " ", match.group(1), flags=re.IGNORECASE)
            query = _clean(query)
            return "" if _is_vague_web_query(query) else query
    return ""
