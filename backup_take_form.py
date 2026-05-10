# ui/backup_take_form.py
# MDS CRM - Yedek Alma Formu
from __future__ import annotations

import os
import subprocess
import threading
import tkinter as tk
from tkinter import ttk, messagebox
from typing import Optional

from core.backup_manager import BackupManager, BackupEntry
from config import Config

import logging
logger = logging.getLogger(__name__)


class BackupTakeForm(tk.Toplevel):
    def __init__(self, parent, db_manager, firebird_path: str):
        super().__init__(parent)
        try:
            self.withdraw()
        except Exception:
            pass
        self.parent = parent
        self.db_manager = db_manager
        self.firebird_path = firebird_path

        self.title("Yedek Al")
        self.geometry("1200x760")
        self.minsize(980, 620)
        self.configure(bg="#d9d9d9")

        self.bm = BackupManager(base_backup_dir=getattr(Config, "BACKUP_FOLDER", None))

        self.var_sql_target = tk.StringVar(
            value=str(getattr(self.db_manager, "sql_database", "movedb"))
        )
        self.var_firebird_target = tk.StringVar(value=self.firebird_path or "")
        self.var_status = tk.StringVar(value="Hazır")
        self.var_progress = tk.StringVar(value="İlerleme bekleniyor")
        self.var_last_sql = tk.StringVar(value="-")
        self.var_last_fb = tk.StringVar(value="-")

        self.tv_sql: Optional[ttk.Treeview] = None
        self.tv_firebird: Optional[ttk.Treeview] = None
        self.progressbar: Optional[ttk.Progressbar] = None
        self._action_buttons: list[ttk.Button] = []
        self._busy = False

        self._build_ui()
        self.after(80, self._refresh_all_lists)

        logger.info("BackupTakeForm açıldı")

    # ---------------------------------------------------------
    # UI
    # ---------------------------------------------------------
    def _build_ui(self):
        outer = ttk.Frame(self, padding=10)
        outer.pack(fill="both", expand=True)

        top_info = ttk.Label(
            outer,
            text=(
                "Bu ekrandan SQL Server ve Firebird veritabanlarının yedeğini alabilirsiniz.\n"
                f"Yedekler {self.bm.base_backup_dir} klasörü altında saklanır.\n"
                "SQL Server için .bak, Firebird için kaynak dosyanın kopyası alınır."
            ),
            justify="left",
        )
        top_info.pack(fill="x", pady=(0, 10))

        ops = ttk.LabelFrame(outer, text="Yedekleme İşlemleri", padding=10)
        ops.pack(fill="x", pady=(0, 10))

        ttk.Label(ops, text="SQL Server Hedef DB:").grid(row=0, column=0, sticky="w", pady=4)
        ent_sql = ttk.Entry(ops, textvariable=self.var_sql_target, width=30)
        ent_sql.grid(row=0, column=1, sticky="w", padx=(8, 20), pady=4)

        ttk.Label(ops, text="Firebird Kaynak Dosya:").grid(row=1, column=0, sticky="w", pady=4)
        ent_fb = ttk.Entry(ops, textvariable=self.var_firebird_target, width=70, state="readonly")
        ent_fb.grid(row=1, column=1, sticky="ew", padx=(8, 20), pady=4)

        ops.columnconfigure(1, weight=1)

        btn_row = ttk.Frame(ops)
        btn_row.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(10, 0))

        btn_sql = ttk.Button(btn_row, text="SQL Server Yedeği Al", command=self._backup_sql)
        btn_sql.pack(side="left", padx=5)
        self._action_buttons.append(btn_sql)

        btn_fb = ttk.Button(btn_row, text="Firebird Yedeği Al", command=self._backup_firebird)
        btn_fb.pack(side="left", padx=5)
        self._action_buttons.append(btn_fb)

        btn_all = ttk.Button(btn_row, text="Tümünü Yedekle", command=self._backup_all)
        btn_all.pack(side="left", padx=5)
        self._action_buttons.append(btn_all)

        btn_folder = ttk.Button(btn_row, text="Klasörü Aç", command=self._open_backup_folder)
        btn_folder.pack(side="left", padx=20)
        self._action_buttons.append(btn_folder)

        btn_refresh = ttk.Button(btn_row, text="Listeleri Yenile", command=self._refresh_all_lists)
        btn_refresh.pack(side="left", padx=5)
        self._action_buttons.append(btn_refresh)

        status_wrap = ttk.LabelFrame(outer, text="Sonuç", padding=10)
        status_wrap.pack(fill="x", pady=(0, 10))

        ttk.Label(status_wrap, text="Son SQL Yedeği:").grid(row=0, column=0, sticky="w", pady=3)
        ttk.Label(status_wrap, textvariable=self.var_last_sql).grid(row=0, column=1, sticky="w", pady=3)

        ttk.Label(status_wrap, text="Son Firebird Yedeği:").grid(row=1, column=0, sticky="w", pady=3)
        ttk.Label(status_wrap, textvariable=self.var_last_fb).grid(row=1, column=1, sticky="w", pady=3)

        ttk.Label(status_wrap, text="Durum:").grid(row=2, column=0, sticky="w", pady=3)
        ttk.Label(status_wrap, textvariable=self.var_status, foreground="blue").grid(row=2, column=1, sticky="w", pady=3)

        ttk.Label(status_wrap, text="İlerleme:").grid(row=3, column=0, sticky="nw", pady=(8, 3))
        prog_wrap = ttk.Frame(status_wrap)
        prog_wrap.grid(row=3, column=1, sticky="ew", pady=(8, 3))
        self.progressbar = ttk.Progressbar(prog_wrap, orient="horizontal", mode="determinate", maximum=100)
        self.progressbar.pack(fill="x", expand=True)
        ttk.Label(prog_wrap, textvariable=self.var_progress, foreground="#374151").pack(anchor="w", pady=(4, 0))

        status_wrap.columnconfigure(1, weight=1)

        notebook = ttk.Notebook(outer)
        notebook.pack(fill="both", expand=True)

        tab_sql = ttk.Frame(notebook)
        tab_fb = ttk.Frame(notebook)

        notebook.add(tab_sql, text="SQL Server Yedekleri")
        notebook.add(tab_fb, text="Firebird Yedekleri")

        self.tv_sql = self._build_backup_list_tab(tab_sql)
        self.tv_firebird = self._build_backup_list_tab(tab_fb)

    def _build_backup_list_tab(self, parent) -> ttk.Treeview:
        wrap = ttk.Frame(parent, padding=8)
        wrap.pack(fill="both", expand=True)

        columns = ("timestamp", "file_name", "size", "path")
        tv = ttk.Treeview(wrap, columns=columns, show="headings")

        tv.heading("timestamp", text="Tarih/Saat")
        tv.heading("file_name", text="Dosya Adı")
        tv.heading("size", text="Boyut (MB)")
        tv.heading("path", text="Dosya Yolu")

        tv.column("timestamp", width=170, anchor="w")
        tv.column("file_name", width=260, anchor="w")
        tv.column("size", width=100, anchor="e")
        tv.column("path", width=580, anchor="w")

        ysb = ttk.Scrollbar(wrap, orient="vertical", command=tv.yview)
        xsb = ttk.Scrollbar(wrap, orient="horizontal", command=tv.xview)
        tv.configure(yscrollcommand=ysb.set, xscrollcommand=xsb.set)

        tv.grid(row=0, column=0, sticky="nsew")
        ysb.grid(row=0, column=1, sticky="ns")
        xsb.grid(row=1, column=0, sticky="ew")

        wrap.rowconfigure(0, weight=1)
        wrap.columnconfigure(0, weight=1)

        return tv

    # ---------------------------------------------------------
    # Helpers
    # ---------------------------------------------------------
    def _set_status(self, text: str):
        self.var_status.set(text)
        self.update_idletasks()

    def _set_progress(self, percent: int, text: str = ""):
        value = max(0, min(100, int(percent)))
        if self.progressbar is not None:
            self.progressbar["value"] = value
        if text:
            self.var_progress.set(text)
            self.var_status.set(text)
        self.update_idletasks()

    def _dispatch_progress(self, percent: int, text: str = ""):
        try:
            self.after(0, lambda p=int(percent), t=str(text or ""): self._set_progress(p, t))
        except Exception:
            pass

    def _set_busy(self, busy: bool):
        self._busy = bool(busy)
        state = "disabled" if busy else "normal"
        for btn in self._action_buttons:
            try:
                btn.configure(state=state)
            except Exception:
                pass
        try:
            self.configure(cursor="watch" if busy else "")
        except Exception:
            pass
        self.update_idletasks()

    def _run_background(self, action_name: str, worker, on_success, on_error=None):
        if self._busy:
            return

        self._set_busy(True)
        self._set_progress(0, f"{action_name} başlatılıyor...")

        def runner():
            try:
                result = worker()
            except Exception as exc:
                logger.exception("%s hatası", action_name)
                def finish_error(exc=exc):
                    self._set_busy(False)
                    self._set_progress(0, f"{action_name} hatası")
                    if on_error:
                        on_error(exc)
                    else:
                        messagebox.showerror("Hata", f"{action_name} sırasında hata oluştu:\n{exc}", parent=self)
                try:
                    self.after(0, finish_error)
                except Exception:
                    pass
                return

            def finish_success():
                self._set_busy(False)
                self._set_progress(100, f"{action_name} tamamlandı")
                on_success(result)

            try:
                self.after(0, finish_success)
            except Exception:
                pass

        threading.Thread(target=runner, daemon=True, name=f"BackupTake-{action_name}").start()

    def _format_entry(self, entry: BackupEntry) -> tuple[str, str, str, str]:
        size_mb = entry.size_bytes / (1024 * 1024) if entry.size_bytes else 0
        return (
            entry.timestamp,
            entry.file_name,
            f"{size_mb:.2f}",
            entry.file_path,
        )

    def _fill_tree(self, tv: Optional[ttk.Treeview], entries: list[BackupEntry]):
        if tv is None:
            return
        for item in tv.get_children():
            tv.delete(item)

        for idx, b in enumerate(entries):
            tv.insert("", "end", iid=str(idx), values=self._format_entry(b))

    def _refresh_all_lists(self):
        try:
            sql_entries = self.bm.list_backups("sqlserver")
            fb_entries = self.bm.list_backups("firebird")

            self._fill_tree(self.tv_sql, sql_entries)
            self._fill_tree(self.tv_firebird, fb_entries)

            self.var_last_sql.set(sql_entries[0].file_name if sql_entries else "-")
            self.var_last_fb.set(fb_entries[0].file_name if fb_entries else "-")
            self._set_status("Yedek listeleri yenilendi")
        except Exception as e:
            logger.exception("Yedek listeleri yenilenemedi")
            self._set_status("Listeleme hatası")
            messagebox.showerror("Hata", f"Yedek listeleri yüklenemedi:\n{e}", parent=self)

    def _open_backup_folder(self):
        path = self.bm.base_backup_dir
        try:
            if os.name == "nt":
                os.startfile(path)  # type: ignore[attr-defined]
            else:
                subprocess.Popen(["xdg-open", path])
        except Exception as e:
            messagebox.showerror("Hata", f"Klasör açılamadı:\n{e}", parent=self)

    # ---------------------------------------------------------
    # Backup işlemleri
    # ---------------------------------------------------------
    def _backup_sql(self):
        if self._busy:
            return
        db_name = self.var_sql_target.get().strip() or "movedb"

        if not messagebox.askyesno(
            "Onay",
            f"SQL Server veritabanı için yedek alınsın mı?\n\nHedef DB: {db_name}",
            parent=self,
        ):
            return

        def worker():
            return self.bm.backup_sqlserver_db(
                db_manager=self.db_manager,
                sql_db_name=db_name,
                progress_callback=lambda p, m: self._dispatch_progress(p, m or "SQL Server yedeği alınıyor..."),
            )

        def on_success(out):
            self._refresh_all_lists()
            self._set_status("SQL Server yedeği alındı")
            messagebox.showinfo(
                "Başarılı",
                f"SQL Server yedeği başarıyla alındı:\n\n{out}",
                parent=self,
            )
            logger.info("SQL backup tamamlandı: %s", out)

        def on_error(e):
            logger.exception("SQL backup hatası")
            self._set_status("SQL Server yedekleme hatası")
            messagebox.showerror(
                "Hata",
                f"SQL Server yedeği alınamadı:\n{e}",
                parent=self,
            )

        self._run_background("SQL Server yedeği", worker, on_success, on_error)

    def _backup_firebird(self):
        if self._busy:
            return
        fb_path = self.var_firebird_target.get().strip()

        if not fb_path:
            messagebox.showwarning(
                "Uyarı",
                "Firebird kaynak dosya yolu boş.",
                parent=self,
            )
            return

        if not os.path.isfile(fb_path):
            messagebox.showwarning(
                "Uyarı",
                f"Firebird kaynak dosyası bulunamadı:\n{fb_path}",
                parent=self,
            )
            return

        if not messagebox.askyesno(
            "Onay",
            f"Firebird veritabanı için yedek alınsın mı?\n\nKaynak:\n{fb_path}",
            parent=self,
        ):
            return

        def worker():
            return self.bm.backup_firebird_db(
                original_path=fb_path,
                backup_name_prefix="firebird",
                progress_callback=lambda p, m: self._dispatch_progress(p, m or "Firebird yedeği alınıyor..."),
            )

        def on_success(out):
            self._refresh_all_lists()
            self._set_status("Firebird yedeği alındı")
            messagebox.showinfo(
                "Başarılı",
                f"Firebird yedeği başarıyla alındı:\n\n{out}",
                parent=self,
            )
            logger.info("Firebird backup tamamlandı: %s", out)

        def on_error(e):
            logger.exception("Firebird backup hatası")
            self._set_status("Firebird yedekleme hatası")
            messagebox.showerror(
                "Hata",
                f"Firebird yedeği alınamadı:\n{e}",
                parent=self,
            )

        self._run_background("Firebird yedeği", worker, on_success, on_error)

    def _backup_all(self):
        if self._busy:
            return
        db_name = self.var_sql_target.get().strip() or "movedb"
        fb_path = self.var_firebird_target.get().strip()

        if not fb_path or not os.path.isfile(fb_path):
            messagebox.showwarning(
                "Uyarı",
                f"Firebird kaynak dosyası geçersiz:\n{fb_path}",
                parent=self,
            )
            return

        if not messagebox.askyesno(
            "Onay",
            "SQL Server ve Firebird birlikte yedeklensin mi?",
            parent=self,
        ):
            return

        def worker():
            results = {"sql_out": "", "fb_out": "", "errors": []}
            try:
                results["sql_out"] = self.bm.backup_sqlserver_db(
                    db_manager=self.db_manager,
                    sql_db_name=db_name,
                    progress_callback=lambda p, m: self._dispatch_progress(int(p * 0.48), f"SQL Server - {m}"),
                )
            except Exception as exc:
                logger.exception("Toplu backup - SQL hatası")
                results["errors"].append(f"SQL Server: {exc}")

            try:
                results["fb_out"] = self.bm.backup_firebird_db(
                    original_path=fb_path,
                    backup_name_prefix="firebird",
                    progress_callback=lambda p, m: self._dispatch_progress(50 + int(p * 0.48), f"Firebird - {m}"),
                )
            except Exception as exc:
                logger.exception("Toplu backup - Firebird hatası")
                results["errors"].append(f"Firebird: {exc}")
            return results

        def on_success(result):
            sql_out = result.get("sql_out", "")
            fb_out = result.get("fb_out", "")
            errors = list(result.get("errors") or [])
            self._refresh_all_lists()

            if errors:
                self._set_status("Bazı yedekleme işlemleri başarısız")
                msg = "Toplu yedekleme tamamlanamadı.\n\n"
                if sql_out:
                    msg += f"SQL tamam:\n{sql_out}\n\n"
                if fb_out:
                    msg += f"Firebird tamam:\n{fb_out}\n\n"
                msg += "Hatalar:\n- " + "\n- ".join(errors)
                messagebox.showwarning("Uyarı", msg, parent=self)
                return

            self._set_status("Tüm yedekler başarıyla alındı")
            messagebox.showinfo(
                "Başarılı",
                f"Tüm yedekler başarıyla alındı.\n\nSQL:\n{sql_out}\n\nFirebird:\n{fb_out}",
                parent=self,
            )

        self._run_background("Toplu yedekleme", worker, on_success)


def open_backup_take_form(parent, db_manager, firebird_path: str):
    try:
        form = BackupTakeForm(parent, db_manager=db_manager, firebird_path=firebird_path)
        form.lift()
        form.focus_force()
        return form
    except Exception as e:
        messagebox.showerror("Hata", f"Yedek alma formu açılamadı:\n{e}", parent=parent)
        return None
