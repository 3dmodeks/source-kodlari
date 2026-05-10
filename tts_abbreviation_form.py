# -*- coding: utf-8 -*-
"""
MODEKS — Ses Okuma Sözlüğü Formu

Bu form, TTS seslendirmede kısaltmaların nasıl okunacağını düzenler.
Kayıt dosyası:
    MDS_TTS_ABBREVIATIONS.json

Örnek:
    CNC -> si en si
    m²  -> metre kare
    SQL -> es kü el
"""

from __future__ import annotations

import json
import os
import re
import sys
import tkinter as tk
from tkinter import ttk, messagebox
from pathlib import Path
from typing import Callable, List, Dict, Any


DEFAULT_TTS_ABBREVIATIONS = [
    {"find": "CNC", "speak": "si en si", "enabled": True, "regex": False},
    {"find": "C.N.C", "speak": "si en si", "enabled": True, "regex": False},
    {"find": "C-N-C", "speak": "si en si", "enabled": True, "regex": False},
    {"find": "m²", "speak": "metre kare", "enabled": True, "regex": False},
    {"find": "m2", "speak": "metre kare", "enabled": True, "regex": False},
    {"find": "m²/saat", "speak": "metre kare saat", "enabled": True, "regex": False},
    {"find": "m2/saat", "speak": "metre kare saat", "enabled": True, "regex": False},
    {"find": "SQL Server", "speak": "es kü el server", "enabled": True, "regex": False},
    {"find": "SQL", "speak": "es kü el", "enabled": True, "regex": False},
    {"find": "ODBC", "speak": "o di bi si", "enabled": True, "regex": False},
    {"find": "PDF", "speak": "pi di ef", "enabled": True, "regex": False},
    {"find": "QR", "speak": "kü ar", "enabled": True, "regex": False},
    {"find": "API", "speak": "ey pi ay", "enabled": True, "regex": False},
    {"find": "TTS", "speak": "ti ti es", "enabled": True, "regex": False},
    {"find": "STT", "speak": "es ti ti", "enabled": True, "regex": False},
    {"find": "RDP", "speak": "ar di pi", "enabled": True, "regex": False},
    {"find": "EXE", "speak": "egze", "enabled": True, "regex": False},
    {"find": "CSV", "speak": "si es vi", "enabled": True, "regex": False},
    {"find": "DB", "speak": "veri tabanı", "enabled": True, "regex": False},
    {"find": "FB", "speak": "Firebird", "enabled": True, "regex": False},
    {"find": "PC", "speak": "pi si", "enabled": True, "regex": False},
    {"find": "USB", "speak": "yu es bi", "enabled": True, "regex": False},
    {"find": "GB", "speak": "gigabayt", "enabled": True, "regex": False},
    {"find": "MB", "speak": "megabayt", "enabled": True, "regex": False},
    {"find": "ID", "speak": "kimlik", "enabled": True, "regex": False},
    {"find": "NO", "speak": "numara", "enabled": True, "regex": False},
    {"find": "SN", "speak": "sıra numarası", "enabled": True, "regex": False},
    {"find": "MDS", "speak": "em de es", "enabled": True, "regex": False},
    {"find": "CRM", "speak": "si ar em", "enabled": True, "regex": False},
]


def project_root() -> Path:
    try:
        if getattr(sys, "frozen", False):
            exe_dir = Path(sys.executable).resolve().parent
            for cand in (exe_dir, exe_dir / "_internal"):
                if (cand / "assets").exists() or (cand / "main.py").exists():
                    return cand
            return exe_dir
    except Exception:
        pass

    try:
        return Path(__file__).resolve().parents[1]
    except Exception:
        return Path.cwd()


def abbrev_file_path() -> Path:
    return project_root() / "MDS_TTS_ABBREVIATIONS.json"


def normalize_rule(rule: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "find": str(rule.get("find", "") or "").strip(),
        "speak": str(rule.get("speak", "") or "").strip(),
        "enabled": bool(rule.get("enabled", True)),
        "regex": bool(rule.get("regex", False)),
    }


def load_rules() -> List[Dict[str, Any]]:
    path = abbrev_file_path()
    try:
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data = data.get("rules", [])
            if isinstance(data, list):
                rules = [normalize_rule(x) for x in data if isinstance(x, dict)]
                rules = [r for r in rules if r["find"] and r["speak"]]
                if rules:
                    return rules
    except Exception:
        pass
    return [dict(x) for x in DEFAULT_TTS_ABBREVIATIONS]


def save_rules(rules: List[Dict[str, Any]]) -> None:
    path = abbrev_file_path()
    clean = [normalize_rule(r) for r in rules]
    clean = [r for r in clean if r["find"] and r["speak"]]
    payload = {
        "version": 1,
        "note": "MODEKS TTS ses okuma sözlüğü",
        "rules": clean,
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def apply_rules_to_text(text: str, rules: List[Dict[str, Any]] | None = None) -> str:
    """Kural listesini metne uygular. Bu fonksiyon güvenlidir, hata olursa metni aynen döndürür."""
    original = str(text or "")
    try:
        out = original
        rules = rules if rules is not None else load_rules()

        # Uzun ifadeler önce değişsin: SQL Server, SQL'den önce.
        rules_sorted = sorted(
            [normalize_rule(r) for r in rules if normalize_rule(r)["enabled"]],
            key=lambda r: len(r["find"]),
            reverse=True,
        )

        for rule in rules_sorted:
            find = rule["find"]
            speak = rule["speak"]
            if not find or not speak:
                continue

            if rule.get("regex"):
                try:
                    out = re.sub(find, speak, out, flags=re.IGNORECASE)
                except re.error:
                    continue
            else:
                # Harf/rakam içeren normal kısaltmalar kelime sınırıyla değişsin.
                # m² gibi sembollü olanlarda direkt replace yapılır.
                if re.search(r"[A-Za-zÇĞİÖŞÜçğıöşü0-9]", find) and find.replace(".", "").replace("-", "").replace("_", "").isalnum():
                    pattern = r"(?i)(?<![A-ZÇĞİÖŞÜ0-9])" + re.escape(find) + r"(?![A-ZÇĞİÖŞÜ0-9])"
                    out = re.sub(pattern, speak, out)
                else:
                    out = out.replace(find, speak)

        # Ek garanti: kullanıcı silse bile ölçü sembolleri çok bozuk okunmasın.
        out = re.sub(r"(?i)(\d+(?:[.,]\d+)?)\s*m\s*[²2]\s*/\s*saat", r"\1 metre kare saat", out)
        out = re.sub(r"(?i)(\d+(?:[.,]\d+)?)\s*m\s*[²2]", r"\1 metre kare", out)
        out = re.sub(r"(?i)\bm\s*[²2]\b", "metre kare", out)

        return re.sub(r"\s+", " ", out).strip() or original
    except Exception:
        return original


class TTSAbbreviationForm(tk.Toplevel):
    def __init__(self, parent=None, speak_callback: Callable[[str], None] | None = None):
        super().__init__(parent)
        self.parent = parent
        self.speak_callback = speak_callback
        self.title("MODEKS — Ses Okuma Sözlüğü")
        self.geometry("980x620+120+80")
        self.minsize(880, 560)
        self.configure(bg="#0f172a")

        self.rules: List[Dict[str, Any]] = load_rules()

        self.var_find = tk.StringVar()
        self.var_speak = tk.StringVar()
        self.var_enabled = tk.BooleanVar(value=True)
        self.var_regex = tk.BooleanVar(value=False)
        self.var_test = tk.StringVar(value="CNC Kesim 91,79 m². SQL Server bağlı.")
        self.var_status = tk.StringVar(value=f"Kayıt dosyası: {abbrev_file_path()}")

        self._build_ui()
        self._refresh_tree()

        try:
            self.transient(parent)
        except Exception:
            pass
        try:
            self.lift()
            self.focus_force()
        except Exception:
            pass

    def _build_ui(self):
        header = tk.Frame(self, bg="#111827")
        header.pack(fill="x", padx=12, pady=(12, 8))

        tk.Label(
            header,
            text="🔊 MODEKS Ses Okuma Sözlüğü",
            bg="#111827",
            fg="#f8fafc",
            font=("Segoe UI", 18, "bold"),
        ).pack(side="left", padx=14, pady=14)

        tk.Button(
            header,
            text="✕ Kapat",
            bg="#dc2626",
            fg="white",
            activebackground="#b91c1c",
            activeforeground="white",
            relief="flat",
            font=("Segoe UI", 10, "bold"),
            padx=14,
            pady=8,
            command=self.destroy,
        ).pack(side="right", padx=10)

        body = tk.Frame(self, bg="#0f172a")
        body.pack(fill="both", expand=True, padx=12, pady=8)
        body.columnconfigure(0, weight=3)
        body.columnconfigure(1, weight=2)
        body.rowconfigure(0, weight=1)

        left = tk.Frame(body, bg="#111827")
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        left.rowconfigure(0, weight=1)
        left.columnconfigure(0, weight=1)

        columns = ("find", "speak", "enabled", "regex")
        self.tree = ttk.Treeview(left, columns=columns, show="headings", height=18)
        self.tree.heading("find", text="Yazıda Geçen")
        self.tree.heading("speak", text="Nasıl Okunsun")
        self.tree.heading("enabled", text="Aktif")
        self.tree.heading("regex", text="Regex")
        self.tree.column("find", width=180, anchor="w")
        self.tree.column("speak", width=260, anchor="w")
        self.tree.column("enabled", width=70, anchor="center")
        self.tree.column("regex", width=70, anchor="center")
        self.tree.grid(row=0, column=0, sticky="nsew", padx=10, pady=10)

        sb = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview)
        sb.grid(row=0, column=1, sticky="ns", pady=10)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.tree.bind("<Double-1>", lambda _e: self._load_selected())

        right = tk.Frame(body, bg="#111827")
        right.grid(row=0, column=1, sticky="nsew")
        right.columnconfigure(1, weight=1)

        tk.Label(right, text="Yazıda Geçen", bg="#111827", fg="#cbd5e1", font=("Segoe UI", 10, "bold")).grid(
            row=0, column=0, sticky="w", padx=12, pady=(18, 8)
        )
        tk.Entry(right, textvariable=self.var_find, font=("Segoe UI", 11)).grid(
            row=0, column=1, sticky="ew", padx=(0, 12), pady=(18, 8)
        )

        tk.Label(right, text="Nasıl Okunsun", bg="#111827", fg="#cbd5e1", font=("Segoe UI", 10, "bold")).grid(
            row=1, column=0, sticky="w", padx=12, pady=8
        )
        tk.Entry(right, textvariable=self.var_speak, font=("Segoe UI", 11)).grid(
            row=1, column=1, sticky="ew", padx=(0, 12), pady=8
        )

        tk.Checkbutton(
            right,
            text="Aktif",
            variable=self.var_enabled,
            bg="#111827",
            fg="#f8fafc",
            selectcolor="#111827",
            activebackground="#111827",
            activeforeground="#f8fafc",
            font=("Segoe UI", 10, "bold"),
        ).grid(row=2, column=0, sticky="w", padx=12, pady=8)

        tk.Checkbutton(
            right,
            text="Regex olarak kullan",
            variable=self.var_regex,
            bg="#111827",
            fg="#f8fafc",
            selectcolor="#111827",
            activebackground="#111827",
            activeforeground="#f8fafc",
            font=("Segoe UI", 10, "bold"),
        ).grid(row=2, column=1, sticky="w", padx=(0, 12), pady=8)

        btns = tk.Frame(right, bg="#111827")
        btns.grid(row=3, column=0, columnspan=2, sticky="ew", padx=12, pady=(10, 8))

        self._btn(btns, "➕ Ekle", "#16a34a", self._add_rule).pack(side="left", padx=(0, 6))
        self._btn(btns, "💾 Güncelle", "#2563eb", self._update_rule).pack(side="left", padx=6)
        self._btn(btns, "🗑 Sil", "#dc2626", self._delete_rule).pack(side="left", padx=6)
        self._btn(btns, "🧹 Temizle", "#475569", self._clear_inputs).pack(side="left", padx=6)

        ttk.Separator(right, orient="horizontal").grid(row=4, column=0, columnspan=2, sticky="ew", padx=12, pady=14)

        tk.Label(right, text="Test Metni", bg="#111827", fg="#cbd5e1", font=("Segoe UI", 10, "bold")).grid(
            row=5, column=0, sticky="w", padx=12, pady=8
        )
        tk.Entry(right, textvariable=self.var_test, font=("Segoe UI", 10)).grid(
            row=5, column=1, sticky="ew", padx=(0, 12), pady=8
        )

        test_btns = tk.Frame(right, bg="#111827")
        test_btns.grid(row=6, column=0, columnspan=2, sticky="ew", padx=12, pady=8)

        self._btn(test_btns, "👁 Dönüştür", "#7c3aed", self._preview_test).pack(side="left", padx=(0, 6))
        self._btn(test_btns, "🔊 Sesli Test", "#0f766e", self._speak_test).pack(side="left", padx=6)

        self.lbl_preview = tk.Label(
            right,
            text="",
            bg="#1f2937",
            fg="#f8fafc",
            font=("Segoe UI", 10),
            justify="left",
            anchor="nw",
            wraplength=360,
            padx=10,
            pady=10,
        )
        self.lbl_preview.grid(row=7, column=0, columnspan=2, sticky="ew", padx=12, pady=8)

        bottom = tk.Frame(self, bg="#0f172a")
        bottom.pack(fill="x", padx=12, pady=(0, 12))

        self._btn(bottom, "💾 Kaydet", "#16a34a", self._save).pack(side="left", padx=(0, 8))
        self._btn(bottom, "↩ Varsayılanları Yükle", "#f59e0b", self._load_defaults).pack(side="left", padx=8)
        self._btn(bottom, "🔄 Yenile", "#2563eb", self._reload).pack(side="left", padx=8)

        tk.Label(
            bottom,
            textvariable=self.var_status,
            bg="#0f172a",
            fg="#94a3b8",
            font=("Segoe UI", 9),
            anchor="w",
        ).pack(side="left", padx=14)

    def _btn(self, parent, text, bg, cmd):
        return tk.Button(
            parent,
            text=text,
            bg=bg,
            fg="white",
            activebackground=bg,
            activeforeground="white",
            relief="flat",
            font=("Segoe UI", 9, "bold"),
            padx=10,
            pady=7,
            command=cmd,
            cursor="hand2",
        )

    def _refresh_tree(self):
        for item in self.tree.get_children():
            self.tree.delete(item)
        for idx, rule in enumerate(self.rules):
            r = normalize_rule(rule)
            self.tree.insert(
                "",
                "end",
                iid=str(idx),
                values=(
                    r["find"],
                    r["speak"],
                    "Evet" if r["enabled"] else "Hayır",
                    "Evet" if r["regex"] else "Hayır",
                ),
            )

    def _selected_index(self):
        sel = self.tree.selection()
        if not sel:
            return None
        try:
            return int(sel[0])
        except Exception:
            return None

    def _on_select(self, _event=None):
        self._load_selected()

    def _load_selected(self):
        idx = self._selected_index()
        if idx is None or idx < 0 or idx >= len(self.rules):
            return
        r = normalize_rule(self.rules[idx])
        self.var_find.set(r["find"])
        self.var_speak.set(r["speak"])
        self.var_enabled.set(r["enabled"])
        self.var_regex.set(r["regex"])

    def _current_rule(self):
        find = self.var_find.get().strip()
        speak = self.var_speak.get().strip()
        if not find or not speak:
            messagebox.showwarning("Eksik Bilgi", "Yazıda geçen ve nasıl okunsun alanları boş olamaz.", parent=self)
            return None
        return {
            "find": find,
            "speak": speak,
            "enabled": bool(self.var_enabled.get()),
            "regex": bool(self.var_regex.get()),
        }

    def _add_rule(self):
        r = self._current_rule()
        if not r:
            return
        self.rules.append(r)
        self._refresh_tree()
        self._save(silent=True)
        self.var_status.set("Yeni kural eklendi ve kaydedildi.")

    def _update_rule(self):
        idx = self._selected_index()
        if idx is None:
            messagebox.showinfo("Seçim Yok", "Güncellenecek satırı seçin.", parent=self)
            return
        r = self._current_rule()
        if not r:
            return
        self.rules[idx] = r
        self._refresh_tree()
        self.tree.selection_set(str(idx))
        self._save(silent=True)
        self.var_status.set("Kural güncellendi ve kaydedildi.")

    def _delete_rule(self):
        idx = self._selected_index()
        if idx is None:
            messagebox.showinfo("Seçim Yok", "Silinecek satırı seçin.", parent=self)
            return
        r = normalize_rule(self.rules[idx])
        if not messagebox.askyesno("Sil", f"Bu kural silinsin mi?\n\n{r['find']} → {r['speak']}", parent=self):
            return
        del self.rules[idx]
        self._refresh_tree()
        self._save(silent=True)
        self.var_status.set("Kural silindi ve kaydedildi.")

    def _clear_inputs(self):
        self.var_find.set("")
        self.var_speak.set("")
        self.var_enabled.set(True)
        self.var_regex.set(False)

    def _save(self, silent=False):
        try:
            save_rules(self.rules)
            self.var_status.set(f"Kaydedildi: {abbrev_file_path()}")
            if not silent:
                messagebox.showinfo("Kaydedildi", "Ses okuma sözlüğü kaydedildi.", parent=self)
        except Exception as exc:
            messagebox.showerror("Hata", f"Kaydedilemedi:\n{exc}", parent=self)

    def _reload(self):
        self.rules = load_rules()
        self._refresh_tree()
        self.var_status.set("Dosyadan yeniden yüklendi.")

    def _load_defaults(self):
        if not messagebox.askyesno(
            "Varsayılanlar",
            "Mevcut liste varsayılan MODEKS kısaltmalarıyla değiştirilsin mi?",
            parent=self,
        ):
            return
        self.rules = [dict(x) for x in DEFAULT_TTS_ABBREVIATIONS]
        self._refresh_tree()
        self._save(silent=True)
        self.var_status.set("Varsayılan kısaltmalar yüklendi ve kaydedildi.")

    def _preview_test(self):
        original = self.var_test.get()
        converted = apply_rules_to_text(original, self.rules)
        self.lbl_preview.config(text=f"Önce:\n{original}\n\nOkunacak:\n{converted}")

    def _speak_test(self):
        original = self.var_test.get()
        converted = apply_rules_to_text(original, self.rules)
        self.lbl_preview.config(text=f"Okunacak:\n{converted}")
        try:
            if callable(self.speak_callback):
                self.speak_callback(converted)
            else:
                messagebox.showinfo("Ses Testi", converted, parent=self)
        except Exception as exc:
            messagebox.showerror("Ses Hatası", f"Ses testi yapılamadı:\n{exc}", parent=self)


def open_tts_abbreviation_form(parent=None, speak_callback=None):
    return TTSAbbreviationForm(parent=parent, speak_callback=speak_callback)
