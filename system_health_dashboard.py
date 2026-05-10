# -*- coding: utf-8 -*-
"""
MODEKS CRM - Sistem Sağlık Kontrolü Dashboard
SQL, Firebird, disk, kritik tablo/kolon, trigger, backup ve performans günlüklerini kontrol eder.
"""
from __future__ import annotations

import csv
import importlib
import logging
import os
import shutil
import sys
import traceback
from datetime import datetime
from pathlib import Path
from threading import Thread
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from typing import Any

try:
    from config import Config
except Exception:
    Config = None

logger = logging.getLogger("modeks_health")

DARK_BG = "#0f172a"
PANEL_BG = "#1e293b"
SURFACE = "#0b1220"
CARD_BG = "#111827"
BORDER = "#334155"
TEXT = "#f8fafc"
MUTED = "#94a3b8"
ACCENT = "#2563eb"
SUCCESS = "#10b981"
WARNING = "#f59e0b"
DANGER = "#ef4444"
CYAN = "#22d3ee"


def _fmt_bytes(value: int | float | None) -> str:
    try:
        v = float(value or 0)
    except Exception:
        v = 0.0
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if v < 1024 or unit == "TB":
            return f"{v:,.1f} {unit}".replace(",", "X").replace(".", ",").replace("X", ".")
        v /= 1024
    return str(value)


class SystemHealthDashboard(tk.Toplevel):
    _mds_has_own_close = True

    def __init__(self, parent, db_manager):
        super().__init__(parent)
        try:
            self.withdraw()
        except Exception:
            pass
        self.parent = parent
        self.db_manager = db_manager
        self._is_closing = False
        self._rows: list[tuple[str, str, str, str]] = []
        self.title("MODEKS SİSTEM SAĞLIK KONTROLÜ")
        self.geometry("1220x760")
        self.minsize(980, 620)
        self.configure(bg=DARK_BG)
        try:
            self.state("zoomed")
        except Exception:
            pass
        self.protocol("WM_DELETE_WINDOW", self.on_closing)
        self._setup_style()
        self._build_ui()
        self.after(10, self._show_no_flash)
        self.after(250, self.refresh)

    def _show_no_flash(self):
        try:
            self.update_idletasks()
        except Exception:
            pass
        try:
            self.deiconify()
        except Exception:
            pass
        try:
            self.lift()
            self.focus_force()
        except Exception:
            pass

    def on_closing(self):
        self._is_closing = True
        try:
            self.destroy()
        except Exception:
            pass

    def _setup_style(self):
        try:
            style = ttk.Style(self)
            try:
                style.theme_use("clam")
            except Exception:
                pass
            style.configure("Health.Treeview", background=SURFACE, foreground=TEXT, fieldbackground=SURFACE, rowheight=30, font=("Segoe UI", 9), borderwidth=0)
            style.map("Health.Treeview", background=[("selected", ACCENT)], foreground=[("selected", "#ffffff")])
            style.configure("Health.Treeview.Heading", background="#182235", foreground="#e2e8f0", relief="flat", font=("Segoe UI", 9, "bold"))
            style.configure("Horizontal.TProgressbar", troughcolor="#020617", background=CYAN, bordercolor="#020617")
        except Exception:
            pass

    def _build_ui(self):
        header = tk.Frame(self, bg=PANEL_BG, height=84, highlightbackground=BORDER, highlightthickness=1)
        header.pack(fill="x", padx=8, pady=8)
        header.pack_propagate(False)
        left = tk.Frame(header, bg=PANEL_BG)
        left.pack(side="left", padx=18, pady=12)
        tk.Label(left, text="🩺 MODEKS SİSTEM SAĞLIK KONTROLÜ", bg=PANEL_BG, fg=TEXT, font=("Segoe UI", 20, "bold")).pack(anchor="w")
        tk.Label(left, text="SQL • Firebird • Disk • Tablo/Kolon • Trigger • Backup • Performans kontrol paneli", bg=PANEL_BG, fg=MUTED, font=("Segoe UI", 9)).pack(anchor="w", pady=(4, 0))
        right = tk.Frame(header, bg=PANEL_BG)
        right.pack(side="right", padx=14, pady=16)
        self._btn(right, "YENİLE", self.refresh, ACCENT).pack(side="left", padx=4)
        self._btn(right, "RAPOR AKTAR", self.export_report, "#475569").pack(side="left", padx=4)
        self._btn(right, "KAPAT", self.on_closing, DANGER).pack(side="left", padx=4)

        summary = tk.Frame(self, bg=DARK_BG)
        summary.pack(fill="x", padx=8, pady=(0, 8))
        self.kpi_vars = {}
        for i, (key, title, icon, color) in enumerate((
            ("ok", "Sağlam", "✅", SUCCESS),
            ("warn", "Uyarı", "⚠", WARNING),
            ("err", "Hata", "❌", DANGER),
            ("disk", "Disk", "💾", CYAN),
            ("last", "Son Kontrol", "⏱", "#a855f7"),
        )):
            card = tk.Frame(summary, bg=CARD_BG, highlightbackground=BORDER, highlightthickness=1)
            card.grid(row=0, column=i, sticky="nsew", padx=5)
            summary.columnconfigure(i, weight=1)
            tk.Label(card, text=f"{icon} {title}", bg=CARD_BG, fg=MUTED, font=("Segoe UI", 8, "bold")).pack(anchor="w", padx=12, pady=(8, 0))
            var = tk.StringVar(value="...")
            self.kpi_vars[key] = var
            tk.Label(card, textvariable=var, bg=CARD_BG, fg=color, font=("Segoe UI", 17, "bold")).pack(anchor="e", padx=12, pady=(3, 9))

        body = tk.Frame(self, bg=DARK_BG)
        body.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        cols = ("Durum", "Kategori", "Kontrol", "Detay")
        self.tree = ttk.Treeview(body, columns=cols, show="headings", style="Health.Treeview")
        vsb = ttk.Scrollbar(body, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        widths = (90, 150, 260, 660)
        for col, width in zip(cols, widths):
            self.tree.heading(col, text=col)
            self.tree.column(col, width=width, anchor="center" if col == "Durum" else "w")
        self.tree.tag_configure("ok", background="#052e1a", foreground="#d1fae5")
        self.tree.tag_configure("warn", background="#3b2a08", foreground="#fef3c7")
        self.tree.tag_configure("err", background="#3f1111", foreground="#fee2e2")
        self.tree.tag_configure("info", background=SURFACE, foreground=TEXT)
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        bottom = tk.Frame(self, bg=PANEL_BG, height=36, highlightbackground=BORDER, highlightthickness=1)
        bottom.pack(fill="x", side="bottom", padx=8, pady=(0, 8))
        bottom.pack_propagate(False)
        self.progress = ttk.Progressbar(bottom, mode="indeterminate", length=190)
        self.progress.pack(side="left", padx=14, pady=8)
        self.progress.pack_forget()
        self.footer = tk.Label(bottom, text="Hazır", bg=PANEL_BG, fg=MUTED, font=("Segoe UI", 9, "bold"))
        self.footer.pack(side="right", padx=14, pady=8)

    def _btn(self, parent, text, command, bg):
        return tk.Button(parent, text=text, command=command, bg=bg, fg="white", relief="flat", bd=0, padx=14, pady=7, font=("Segoe UI", 9, "bold"), cursor="hand2")

    def _add(self, status: str, category: str, check: str, detail: str):
        self._rows.append((status, category, check, detail))

    def refresh(self):
        self._rows = []
        self.tree.delete(*self.tree.get_children())
        self.footer.config(text="Kontrol çalışıyor...")
        try:
            self.progress.pack(side="left", padx=14, pady=8)
            self.progress.start(12)
        except Exception:
            pass
        Thread(target=self._worker, daemon=True).start()

    def _worker(self):
        try:
            self._check_python()
            self._check_disk()
            self._check_sql()
            self._check_firebird()
            self._check_files()
            self._check_perf_logs()
        except Exception as exc:
            self._add("HATA", "Genel", "Kontrol motoru", str(exc))
            logger.exception("Sağlık kontrolü hata")
        if not self._is_closing:
            self.after(0, self._apply_rows)

    def _check_python(self):
        self._add("OK", "Python", "Sürüm", sys.version.split()[0])
        for mod in ("pyodbc", "fdb", "PIL", "openpyxl", "reportlab"):
            try:
                importlib.import_module(mod)
                self._add("OK", "Python Modül", mod, "Yüklü")
            except Exception as e:
                sev = "UYARI" if mod in ("fdb", "reportlab") else "HATA"
                self._add(sev, "Python Modül", mod, f"Bulunamadı: {e}")

    def _check_disk(self):
        paths = []
        try:
            paths.append(str(Path.cwd().anchor or "C:\\"))
        except Exception:
            paths.append("C:\\")
        if Config is not None:
            for attr in ("BACKUP_FOLDER", "FIREBIRD_DB_PATH"):
                val = getattr(Config, attr, None)
                if val:
                    paths.append(str(Path(str(val)).drive + "\\" if Path(str(val)).drive else Path.cwd().anchor))
        seen = set()
        for p in paths:
            root = p or "C:\\"
            if root in seen:
                continue
            seen.add(root)
            try:
                total, used, free = shutil.disk_usage(root)
                free_gb = free / (1024 ** 3)
                free_mb = free / (1024 ** 2)
                if free_mb < 10:
                    status = "HATA"
                elif free_gb < 20:
                    status = "UYARI"
                else:
                    status = "OK"
                self._add(status, "Disk", root, f"Boş: {_fmt_bytes(free)} / Toplam: {_fmt_bytes(total)}")
            except Exception as e:
                self._add("UYARI", "Disk", root, str(e))

    def _get_sql_conn(self):
        conn = self.db_manager.get_sql_conn() if self.db_manager else None
        if conn is None:
            raise RuntimeError("SQL bağlantısı yok")
        return conn

    def _check_sql(self):
        try:
            conn = self._get_sql_conn()
            cur = conn.cursor()
            try:
                cur.execute("SELECT DB_NAME(), @@SERVERNAME, @@VERSION")
                db, server, ver = cur.fetchone()
                self._add("OK", "SQL", "Bağlantı", f"DB={db} | Server={server}")
                self._add("OK", "SQL", "Versiyon", str(ver).split("\n")[0])
                self._check_sql_schema(cur)
            finally:
                try: cur.close()
                except Exception: pass
        except Exception as e:
            self._add("HATA", "SQL", "Bağlantı", str(e))

    def _check_sql_schema(self, cur):
        critical_tables = {
            "SIPARISLER": ["SIPARISNO", "MUSTERI", "SIPARISTARIHI", "ONAY", "KESIM", "ETIKETTARIH", "MEMBRAN", "PAKETLEME", "SEVKTARIHI"],
            "SIPAYRINTI": ["SIPARISNO", "MODEL", "RENK", "ADET", "M2"],
            "KULLANICILAR": ["KULLANICI"],
            "STOK_KART": [],
            "STOK_HAREKET": [],
        }
        for table, required_cols in critical_tables.items():
            cur.execute("SELECT COUNT(*) FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_NAME=?", (table,))
            exists = bool(cur.fetchone()[0])
            self._add("OK" if exists else "HATA", "SQL Tablo", table, "Var" if exists else "Yok")
            if not exists:
                continue
            cur.execute("SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME=?", (table,))
            cols = {str(r[0]).upper() for r in cur.fetchall() if r and r[0]}
            missing = [c for c in required_cols if c.upper() not in cols]
            self._add("OK" if not missing else "HATA", "SQL Kolon", table, "Eksik yok" if not missing else "Eksik: " + ", ".join(missing))
        try:
            cur.execute("SELECT name, is_disabled FROM sys.triggers WHERE parent_class_desc='OBJECT_OR_COLUMN' ORDER BY name")
            triggers = cur.fetchall()
            if triggers:
                _KNOWN_PASSIVE = {
                    "TRG_SIPARIS_ONAY_QUEUE",
                    "trg_SIPARIS_TARIH_AUDIT",
                    "trg_SIPARISLER_SyncDatePairs",
                    "trg_SIPARIS_ONAYSIZ_URETIM_ENGELLE",
                }
                disabled = [str(t[0]) for t in triggers if int(t[1] or 0) == 1]
                unexpected = [n for n in disabled if n not in _KNOWN_PASSIVE]
                if unexpected:
                    detail = f"Toplam {len(triggers)} | Beklenmeyen pasif: {', '.join(unexpected)}"
                    self._add("UYARI", "SQL Trigger", "Triggerlar", detail)
                else:
                    known_off = [n for n in disabled if n in _KNOWN_PASSIVE]
                    detail = f"Toplam {len(triggers)}" + (f" | Pasif (beklenen): {', '.join(known_off)}" if known_off else "")
                    self._add("OK", "SQL Trigger", "Triggerlar", detail)
            else:
                self._add("UYARI", "SQL Trigger", "Triggerlar", "Trigger bulunamadı")
        except Exception as e:
            self._add("UYARI", "SQL Trigger", "Kontrol", str(e))
        try:
            cur.execute("SELECT COUNT(*) FROM sys.indexes WHERE object_id=OBJECT_ID('dbo.SIPARISLER') AND is_hypothetical=0")
            cnt = int(cur.fetchone()[0] or 0)
            self._add("OK" if cnt >= 4 else "UYARI", "SQL Index", "SIPARISLER", f"Index sayısı: {cnt}")
        except Exception as e:
            self._add("UYARI", "SQL Index", "SIPARISLER", str(e))

    def _cfg_value(self, *names: str, default: str = "") -> str:
        """
        Config ve ortam değişkenlerinden güvenli değer okur.
        Öncelik: Config attribute -> os.environ -> default
        """
        for name in names:
            try:
                if Config is not None and hasattr(Config, name):
                    val = getattr(Config, name, None)
                    if val not in (None, ""):
                        return str(val)
            except Exception:
                pass
            try:
                val = os.getenv(name)
                if val not in (None, ""):
                    return str(val)
            except Exception:
                pass
        return str(default or "")

    def _check_firebird(self):
        """
        Eski kontrol sadece db_manager içinde aktif bağlantı nesnesi var mı diye bakıyordu.
        Bu yüzden Firebird çalışsa bile "Bağlantı nesnesi yok" uyarısı veriyordu.
        Yeni kontrol gerçek canlı bağlantı açar, SELECT 1 test eder ve hemen kapatır.
        """
        path = self._cfg_value(
            "FIREBIRD_DB_PATH",
            "FDB_PATH",
            default=r"C:\MDSABLON_BG\VERESIYE\VERESIYEDATA.FDB",
        )
        user = self._cfg_value("FIREBIRD_USER", default="SYSDBA")
        password = self._cfg_value("FIREBIRD_PASSWORD", default="masterkey")
        charset = self._cfg_value("FIREBIRD_CHARSET", default="WIN1254")

        if path:
            exists = os.path.exists(path)
            self._add(
                "OK" if exists else "UYARI",
                "Firebird",
                "FDB Dosyası",
                path if exists else f"Bulunamadı: {path}",
            )
            if not exists:
                return
        else:
            self._add("UYARI", "Firebird", "FDB Dosyası", "Firebird dosya yolu yok")
            return

        try:
            import fdb
        except Exception as e:
            self._add("UYARI", "Firebird", "Sürücü", f"fdb modülü bulunamadı: {e}")
            return

        con = None
        cur = None
        try:
            con = fdb.connect(
                dsn=path,
                user=user,
                password=password,
                charset=charset,
            )
            cur = con.cursor()
            cur.execute("SELECT 1 FROM RDB$DATABASE")
            row = cur.fetchone()
            if row and int(row[0]) == 1:
                self._add("OK", "Firebird", "Bağlantı", f"Canlı bağlantı OK | {os.path.basename(path)}")
            else:
                self._add("UYARI", "Firebird", "Bağlantı", "Test sorgusu beklenen sonucu vermedi")
        except Exception as e:
            # Son çare: db_manager içinde hazır getter varsa onu da dene.
            try:
                getter = getattr(self.db_manager, "get_firebird_conn", None) or getattr(self.db_manager, "get_fb_conn", None)
                if callable(getter):
                    conn = getter()
                    if conn:
                        self._add("OK", "Firebird", "Bağlantı", "db_manager bağlantısı aktif")
                        return
            except Exception:
                pass
            self._add("UYARI", "Firebird", "Bağlantı", str(e))
        finally:
            try:
                if cur is not None:
                    cur.close()
            except Exception:
                pass
            try:
                if con is not None:
                    con.close()
            except Exception:
                pass

    def _check_files(self):
        root = Path.cwd()
        if getattr(sys, "frozen", False):
            exe_path = Path(sys.executable).resolve()
            self._add(
                "OK" if exe_path.exists() else "HATA",
                "Dosya",
                "MODEKS_CRM.exe",
                str(exe_path) if exe_path.exists() else "Yok",
            )
            for module_name in (
                "ui.main_app",
                "ui.istatistik_dashboard",
                "ui.system_health_dashboard",
            ):
                try:
                    spec = importlib.util.find_spec(module_name)
                except Exception as exc:
                    spec = None
                    detail = str(exc)
                else:
                    detail = "Paket modülü hazır" if spec is not None else "Paket modülü bulunamadı"
                self._add(
                    "OK" if spec is not None else "UYARI",
                    "Dosya",
                    module_name.replace(".", "/"),
                    detail,
                )
        else:
            important = ["main.py", "ui/main_app.py", "ui/istatistik_dashboard.py", "ui/system_health_dashboard.py"]
            for rel in important:
                p = root / rel
                self._add("OK" if p.exists() else "UYARI", "Dosya", rel, "Var" if p.exists() else "Yok")

        env_candidates = [
            Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "MODEKS" / ".env",
        ]
        if getattr(sys, "frozen", False):
            env_candidates.append(Path(sys.executable).resolve().parent / ".env")
        env_candidates.extend([Path(__file__).resolve().parents[1] / ".env", root / ".env"])
        env_found = next((p for p in env_candidates if p.exists()), None)
        self._add(
            "OK" if env_found else "UYARI",
            "Dosya",
            ".env",
            str(env_found) if env_found else "C:\\ProgramData\\MODEKS\\.env yok",
        )

        # Backup kontrolü:
        # Eski kod root/logs klasörünü de backup klasörü gibi kontrol ediyordu.
        # Bu yüzden gerçek yedek C:\MDSBackup içinde varken logs için sahte uyarı oluşuyordu.
        raw_candidates: list[Path] = []

        for attr in ("BACKUP_FOLDER", "BACKUP_DIR", "MDS_BACKUP_DIR", "SQL_BACKUP_DIR"):
            val = self._cfg_value(attr, default="")
            if val:
                raw_candidates.append(Path(str(val)))

        # MODEKS için bilinen ana yedek klasörü.
        raw_candidates.append(Path(r"C:\MDSBackup"))

        # Proje içi yedek klasörleri varsa kontrol et; logs klasörü backup değildir.
        raw_candidates += [root / "backups", root / "backup", root / "yedek"]

        candidates: list[Path] = []
        seen: set[str] = set()
        for folder in raw_candidates:
            try:
                key = str(folder.resolve()).lower()
            except Exception:
                key = str(folder).lower()
            if key not in seen:
                seen.add(key)
                candidates.append(folder)

        existing_folders: list[Path] = []
        backup_found = False

        for folder in candidates:
            try:
                if not (folder.exists() and folder.is_dir()):
                    continue
                existing_folders.append(folder)
                files = sorted(
                    [
                        p for p in folder.rglob("*")
                        if p.is_file() and p.suffix.lower() in (".bak", ".zip", ".fbk", ".fdb")
                    ],
                    key=lambda x: x.stat().st_mtime,
                    reverse=True,
                )
                if files:
                    backup_found = True
                    latest = files[0]
                    dt = datetime.fromtimestamp(latest.stat().st_mtime).strftime("%d.%m.%Y %H:%M")
                    self._add(
                        "OK",
                        "Backup",
                        str(folder),
                        f"Son yedek: {latest.name} | {dt} | {_fmt_bytes(latest.stat().st_size)}",
                    )
            except Exception as e:
                self._add("UYARI", "Backup", str(folder), str(e))

        if not existing_folders:
            self._add("UYARI", "Backup", "Klasör", "Backup klasörü bulunamadı")
        elif not backup_found:
            checked = ", ".join(str(p) for p in existing_folders)
            self._add("UYARI", "Backup", "Yedek dosyası", f"Kontrol edilen klasörlerde yedek bulunamadı: {checked}")

    def _check_perf_logs(self):
        candidates = []
        if Config is not None:
            log_dir = getattr(Config, "LOG_DIR", None)
            if log_dir:
                candidates.append(Path(str(log_dir)) / "form_load_times.csv")
        candidates.extend([
            Path.cwd() / "logs" / "form_load_times.csv",
            Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "MODEKS" / "logs" / "form_load_times.csv",
        ])
        path = next((p for p in candidates if p.exists()), None)
        if path is None:
            self._add("UYARI", "Performans", "Form yükleme logu", "Henüz form yükleme logu oluşmadı")
            return
        try:
            rows = []
            with open(path, newline="", encoding="utf-8-sig") as f:
                for row in csv.DictReader(f):
                    rows.append(row)
            self._add("OK", "Performans", "Form yükleme logu", f"{len(rows)} kayıt")
            slow = []
            for row in rows[-200:]:
                value = row.get("settled_1500_ms") or row.get("elapsed_ms") or row.get("first_idle_ms") or "0"
                try:
                    ms = float(value)
                except Exception:
                    ms = 0.0
                name = row.get("form_name") or row.get("form") or row.get("name") or "form"
                if ms >= 3000:
                    slow.append((name, ms))
            if slow:
                slow = sorted(slow, key=lambda x: x[1], reverse=True)[:5]
                self._add("UYARI", "Performans", "Yavaş formlar", "; ".join(f"{n}: {ms:.0f} ms" for n, ms in slow))
            else:
                self._add("OK", "Performans", "Yavaş formlar", "Son loglarda 3 sn üstü yok")
        except Exception as e:
            self._add("UYARI", "Performans", "Log okuma", str(e))

    def _apply_rows(self):
        try:
            self.progress.stop()
            self.progress.pack_forget()
        except Exception:
            pass
        self.tree.delete(*self.tree.get_children())
        counts = {"OK": 0, "UYARI": 0, "HATA": 0}
        for row in self._rows:
            status = row[0]
            counts[status] = counts.get(status, 0) + 1
            tag = "ok" if status == "OK" else ("warn" if status == "UYARI" else "err")
            icon = "✅" if status == "OK" else ("⚠" if status == "UYARI" else "❌")
            self.tree.insert("", "end", values=(icon + " " + status, row[1], row[2], row[3]), tags=(tag,))
        self.kpi_vars["ok"].set(str(counts.get("OK", 0)))
        self.kpi_vars["warn"].set(str(counts.get("UYARI", 0)))
        self.kpi_vars["err"].set(str(counts.get("HATA", 0)))
        disk_rows = [r for r in self._rows if r[1] == "Disk"]
        self.kpi_vars["disk"].set(disk_rows[0][3].split("/")[0].replace("Boş:", "").strip() if disk_rows else "?")
        self.kpi_vars["last"].set(datetime.now().strftime("%H:%M:%S"))
        self.footer.config(text="Hazır" if not counts.get("HATA") else "Hata/uyarı var")

    def export_report(self):
        if not self._rows:
            messagebox.showinfo("Rapor", "Aktarılacak kontrol yok.", parent=self)
            return
        path = filedialog.asksaveasfilename(parent=self, title="Sağlık raporu aktar", defaultextension=".txt", filetypes=[("Text", "*.txt"), ("CSV", "*.csv")], initialfile="modeks_saglik_raporu.txt")
        if not path:
            return
        try:
            if path.lower().endswith(".csv"):
                with open(path, "w", newline="", encoding="utf-8-sig") as f:
                    w = csv.writer(f, delimiter=";")
                    w.writerow(["Durum", "Kategori", "Kontrol", "Detay"])
                    w.writerows(self._rows)
            else:
                with open(path, "w", encoding="utf-8") as f:
                    f.write("MODEKS Sistem Sağlık Raporu\n")
                    f.write(datetime.now().strftime("%d.%m.%Y %H:%M:%S") + "\n")
                    f.write("=" * 80 + "\n")
                    for row in self._rows:
                        f.write(f"[{row[0]}] {row[1]} / {row[2]}: {row[3]}\n")
            messagebox.showinfo("Rapor", f"Aktarıldı:\n{path}", parent=self)
        except Exception as e:
            messagebox.showerror("Rapor", str(e), parent=self)
