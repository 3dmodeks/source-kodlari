"""Persistent local memory for the MODEKS voice assistant.

The memory is intentionally local-only.  It stores short interaction and note
records as JSON Lines so the assistant can remember context between restarts
without requiring a server.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import json
import os
import re
import unicodedata
from pathlib import Path
from typing import Any


DEFAULT_MEMORY_PATH = Path("logs") / "voice_assistant_memory.jsonl"
MAX_MEMORY_ROWS = 800


@dataclass(frozen=True)
class MemoryRecord:
    kind: str
    text: str
    ts: str
    meta: dict[str, Any]


def _normalize(text: str) -> str:
    value = str(text or "").strip().lower().replace("ı", "i")
    value = unicodedata.normalize("NFKD", value)
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    value = re.sub(r"[^a-z0-9\s]", " ", value)
    return " ".join(value.split())


def _tokens(text: str) -> set[str]:
    stop = {
        "ben", "bana", "beni", "bir", "bu", "su", "ve", "ile", "icin", "mi", "mu",
        "ne", "nasil", "nerede", "asistan", "hatirla", "hatirliyor", "musun",
    }
    return {t for t in _normalize(text).split() if len(t) >= 3 and t not in stop}


class AssistantMemoryStore:
    def __init__(self, path: str | os.PathLike[str] = DEFAULT_MEMORY_PATH):
        self.path = Path(path)

    def add(self, kind: str, text: str, **meta) -> None:
        clean = str(text or "").strip()
        if not clean:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "kind": str(kind or "note"),
            "text": clean[:2000],
            "ts": datetime.now().isoformat(timespec="seconds"),
            "meta": meta,
        }
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(payload, ensure_ascii=False) + "\n")
        self._trim()

    def recent(self, limit: int = 8) -> list[MemoryRecord]:
        rows = self._load()
        return rows[-max(1, int(limit or 8)):]

    def search(self, query: str, limit: int = 5) -> list[MemoryRecord]:
        q_tokens = _tokens(query)
        if not q_tokens:
            return self.recent(limit)
        scored: list[tuple[int, MemoryRecord]] = []
        for row in self._load():
            score = len(q_tokens & _tokens(row.text))
            if score:
                scored.append((score, row))
        scored.sort(key=lambda item: (item[0], item[1].ts), reverse=True)
        return [row for _, row in scored[:max(1, int(limit or 5))]]

    def summary(self, query: str = "", limit: int = 5) -> str:
        rows = self.search(query, limit=limit) if query else self.recent(limit)
        if not rows:
            return "Hafızada kayıt bulamadım."
        parts = []
        for row in rows:
            label = "Not" if row.kind == "note" else "Kayıt"
            parts.append(f"{label}: {row.text}")
        return "Hatırladıklarım. " + " ".join(parts)

    def clear(self) -> None:
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass

    def _load(self) -> list[MemoryRecord]:
        if not self.path.exists():
            return []
        rows: list[MemoryRecord] = []
        try:
            with self.path.open("r", encoding="utf-8") as fh:
                for line in fh:
                    try:
                        data = json.loads(line)
                    except Exception:
                        continue
                    rows.append(
                        MemoryRecord(
                            kind=str(data.get("kind") or "note"),
                            text=str(data.get("text") or ""),
                            ts=str(data.get("ts") or ""),
                            meta=dict(data.get("meta") or {}),
                        )
                    )
        except Exception:
            return []
        return rows

    def _trim(self) -> None:
        rows = self._load()
        if len(rows) <= MAX_MEMORY_ROWS:
            return
        keep = rows[-MAX_MEMORY_ROWS:]
        with self.path.open("w", encoding="utf-8") as fh:
            for row in keep:
                fh.write(
                    json.dumps(
                        {"kind": row.kind, "text": row.text, "ts": row.ts, "meta": row.meta},
                        ensure_ascii=False,
                    )
                    + "\n"
                )


def extract_memory_note(text: str) -> str:
    normalized = str(text or "").strip()
    patterns = (
        r"^(?:bunu|şunu|sunu)?\s*hatırla[:\s]+(.+)$",
        r"^(?:bunu|şunu|sunu)?\s*hatirla[:\s]+(.+)$",
        r"^not al[:\s]+(.+)$",
        r"^aklında tut[:\s]+(.+)$",
        r"^aklinda tut[:\s]+(.+)$",
    )
    for pattern in patterns:
        match = re.search(pattern, normalized, flags=re.IGNORECASE)
        if match:
            return match.group(1).strip()
    return ""

