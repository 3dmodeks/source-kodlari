# ui/backup_restore_form.py
# MDS CRM - Yedekten Geri Yükleme Formu
# SQL Server + Firebird birlikte çalışan tam sürüm

from __future__ import annotations

import threading
import tkinter as tk
from tkinter import ttk, messagebox

from config import Config
from core.backup_manager import BackupManager, BackupEntry
import logging
logger = logging.getLogger(__name__)


class BackupRestoreForm(tk.Toplevel):
    def __init__(self, parent, db_manager, firebird_path: str):
        super().__init__(parent)
        try:
            self.withdraw()
        except Exception:
            pass
        self.parent = parent
        self.db_manager = db_manager
        self.firebird_path = firebird_path

        self.title("Yedekten Geri Yükle")
        self.resizable(True, True)
        try:
            self.state("zoomed")
        except Exception:
            self.geometry(f"{self.winfo_screenwidth()}x{self.winfo_screenheight()}+0+0")
        self.minsize(900, 500)

        self.bm = BackupManager(base_backup_dir=getattr(Config, "BACKUP_FOLDER", None))

        self.tv_sql = None
        self.tv_firebird = None
        self.var_status = tk.StringVar(value="Hazır")
        self.var_progress = tk.StringVar(value="İlerleme bekleniyor")
        self.progressbar = None
        self._action_buttons = []
        self._busy = False

        self.vars_sql = {
            "ts": tk.StringVar(),
            "fname": tk.StringVar(),
            "fpath": tk.StringVar(),
            "size": tk.StringVar(),
            "target": tk.StringVar(value=str(getattr(self.db_manager, "sql_database", "movedb"))),
        }

        self.vars_firebird = {
            "ts": tk.StringVar(),
            "fname": tk.StringVar(),
            "fpath": tk.StringVar(),
            "size": tk.StringVar(),
            "target": tk.StringVar(value=self.firebird_path or ""),
        }

        self._create_widgets()
        self.after(80, lambda: self._load_backups("sqlserver"))
        self.after(140, lambda: self._load_backups("firebird"))

        logger.info("Yedekten Geri Yükle formu açıldı")

    # ---------------------------------------------------------
    # UI
    # ---------------------------------------------------------
    def _create_widgets(self):
        main = ttk.Frame(self)
        main.pack(fill="both", expand=True, padx=10, pady=10)

        lbl_info = ttk.Label(
            main,
            text=(
                "Bu ekrandan SQL Server ve Firebird veritabanları için alınmış yedekleri görebilir\n"
                "ve seçilen yedeği geri yükleyebilirsiniz.\n"
                "Firebird geri yüklemede mevcut dosyanın güvenlik kopyası alınır.\n"
                "SQL Server geri yüklemede veritabanı RESTORE DATABASE ile geri yüklenir."
            ),
            justify="left",
        )
        lbl_info.pack(side="top", anchor="w", pady=(0, 10))

        progress_wrap = ttk.LabelFrame(main, text="İşlem Durumu", padding=10)
        progress_wrap.pack(fill="x", pady=(0, 10))
        ttk.Label(progress_wrap, text="Durum:").grid(row=0, column=0, sticky="w", pady=(0, 6))
        ttk.Label(progress_wrap, textvariable=self.var_status, foreground="blue").grid(row=0, column=1, sticky="w", pady=(0, 6))
        ttk.Label(progress_wrap, text="İlerleme:").grid(row=1, column=0, sticky="nw")
        prog_inner = ttk.Frame(progress_wrap)
        prog_inner.grid(row=1, column=1, sticky="ew")
        self.progressbar = ttk.Progressbar(prog_inner, orient="horizontal", mode="determinate", maximum=100)
        self.progressbar.pack(fill="x", expand=True)
        ttk.Label(prog_inner, textvariable=self.var_progress, foreground="#374151").pack(anchor="w", pady=(4, 0))
        progress_wrap.columnconfigure(1, weight=1)

        self.nb = ttk.Notebook(main)
        self.nb.pack(fill="both", expand=True)

        self.tab_sql = ttk.Frame(self.nb)
        self.tab_firebird = ttk.Frame(self.nb)

        self.nb.add(self.tab_sql, text="SQL Server Yedekleri")
        self.nb.add(self.tab_firebird, text="Firebird Yedekleri")

        self._build_tab(self.tab_sql, db_type="sqlserver")
        self._build_tab(self.tab_firebird, db_type="firebird")

    def _build_tab(self, tab: ttk.Frame, db_type: str):
        tab.columnconfigure(0, weight=2)
        tab.columnconfigure(1, weight=3)
        tab.rowconfigure(0, weight=1)

        frame_left = ttk.Frame(tab)
        frame_left.grid(row=0, column=0, sticky="nsew", padx=(0, 5), pady=5)

        columns = ("timestamp", "file_name", "size")
        tv = ttk.Treeview(
            frame_left,
            columns=columns,
            show="headings",
            selectmode="browse",
            height=18,
        )
        tv.heading("timestamp", text="Tarih/Saat")
        tv.heading("file_name", text="Dosya Adı")
        tv.heading("size", text="Boyut (MB)")

        tv.column("timestamp", width=170, anchor="w")
        tv.column("file_name", width=320, anchor="w")
        tv.column("size", width=100, anchor="e")

        vsb = ttk.Scrollbar(frame_left, orient="vertical", command=tv.yview)
        tv.configure(yscrollcommand=vsb.set)

        tv.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        tv.bind("<<TreeviewSelect>>", lambda e, t=db_type: self._on_select(t))

        frame_right = ttk.Frame(tab)
        frame_right.grid(row=0, column=1, sticky="nsew", padx=(5, 0), pady=5)
        frame_right.columnconfigure(1, weight=1)

        vars_map = self.vars_sql if db_type == "sqlserver" else self.vars_firebird

        title_text = "SQL Server Geri Yükleme Bilgileri" if db_type == "sqlserver" else "Firebird Geri Yükleme Bilgileri"
        ttk.Label(frame_right, text=title_text, font=("Segoe UI", 11, "bold")).grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 10)
        )

        ttk.Label(frame_right, text="Tarih/Saat:").grid(row=1, column=0, sticky="w", pady=2)
        ttk.Label(frame_right, text="Dosya Adı:").grid(row=2, column=0, sticky="w", pady=2)
        ttk.Label(frame_right, text="Dosya Yolu:").grid(row=3, column=0, sticky="w", pady=2)
        ttk.Label(frame_right, text="Boyut:").grid(row=4, column=0, sticky="w", pady=2)
        ttk.Label(
            frame_right,
            text="Hedef Veritabanı:" if db_type == "sqlserver" else "Hedef Dosya:",
        ).grid(row=5, column=0, sticky="w", pady=2)

        ent_ts = ttk.Entry(frame_right, textvariable=vars_map["ts"], state="readonly")
        ent_ts.grid(row=1, column=1, sticky="ew", pady=2)

        ent_fname = ttk.Entry(frame_right, textvariable=vars_map["fname"], state="readonly")
        ent_fname.grid(row=2, column=1, sticky="ew", pady=2)

        ent_fpath = ttk.Entry(frame_right, textvariable=vars_map["fpath"], state="readonly")
        ent_fpath.grid(row=3, column=1, sticky="ew", pady=2)

        ent_size = ttk.Entry(frame_right, textvariable=vars_map["size"], state="readonly")
        ent_size.grid(row=4, column=1, sticky="ew", pady=2)

        target_state = "readonly" if db_type == "firebird" else "normal"
        ent_target = ttk.Entry(frame_right, textvariable=vars_map["target"], state=target_state)
        ent_target.grid(row=5, column=1, sticky="ew", pady=2)

        if db_type == "sqlserver":
            warn_text = (
                "UYARI:\n"
                "- SQL Server geri yükleme RESTORE DATABASE ile yapılır.\n"
                "- Kullanıcıların sistemden çıktığından emin olun.\n"
                "- Geri yükleme sırasında veritabanı bağlantıları kesilebilir.\n"
                "- Hedef veritabanı adı yukarıdaki alandan değiştirilirse o ada geri yüklenir."
            )
        else:
            warn_text = (
                "UYARI:\n"
                "- Geri yükleme, orijinal Firebird veritabanı dosyasını bu yedek ile değiştirir.\n"
                "- Tüm kullanıcıların programı kapattığından emin olun.\n"
                "- Mevcut dosyanın güvenlik kopyası aynı klasörde *.pre_restore_* olarak alınır."
            )

        lbl_warn = ttk.Label(
            frame_right,
            text=warn_text,
            foreground="red",
            justify="left",
        )
        lbl_warn.grid(row=6, column=0, columnspan=2, sticky="w", pady=(12, 10))

        frame_btn = ttk.Frame(frame_right)
        frame_btn.grid(row=7, column=0, columnspan=2, sticky="e", pady=(5, 0))

        btn_refresh = ttk.Button(
            frame_btn,
            text="Yedekleri Yenile",
            command=lambda t=db_type: self._load_backups(t),
        )
        btn_refresh.pack(side="left", padx=5)
        self._action_buttons.append(btn_refresh)

        btn_restore = ttk.Button(
            frame_btn,
            text="Bu Yedeği Geri Yükle",
            command=lambda t=db_type: self._restore_selected(t),
        )
        btn_restore.pack(side="left", padx=5)
        self._action_buttons.append(btn_restore)

        if db_type == "sqlserver":
            self.tv_sql = tv
        else:
            self.tv_firebird = tv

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

        threading.Thread(target=runner, daemon=True, name=f"BackupRestore-{action_name}").start()

    # ---------------------------------------------------------
    # Veri Yükleme
    # ---------------------------------------------------------
    def _load_backups(self, db_type: str):
        try:
            entries = self.bm.list_backups(db_type)
        except Exception as e:
            logger.error("Yedek listelenemedi (%s): %s", db_type, e)
            messagebox.showerror(
                "Hata",
                f"{db_type} yedekleri listelenirken hata oluştu:\n{e}",
                parent=self,
            )
            return

        tv = self.tv_sql if db_type == "sqlserver" else self.tv_firebird
        if tv is None:
            return

        for item in tv.get_children():
            tv.delete(item)

        for idx, b in enumerate(entries):
            size_mb = b.size_bytes / (1024 * 1024) if b.size_bytes else 0
            tv.insert(
                "",
                "end",
                iid=str(idx),
                values=(b.timestamp, b.file_name, f"{size_mb:.2f}"),
                tags=("normal",),
            )

        self._clear_selection(db_type)

    def _get_entries(self, db_type: str) -> list[BackupEntry]:
        try:
            return self.bm.list_backups(db_type)
        except Exception as e:
            logger.error("Yedek listesi alınamadı (%s): %s", db_type, e)
            return []

    # ---------------------------------------------------------
    # Seçim
    # ---------------------------------------------------------
    def _clear_selection(self, db_type: str):
        vars_map = self.vars_sql if db_type == "sqlserver" else self.vars_firebird
        vars_map["ts"].set("")
        vars_map["fname"].set("")
        vars_map["fpath"].set("")
        vars_map["size"].set("")

    def _on_select(self, db_type: str):
        tv = self.tv_sql if db_type == "sqlserver" else self.tv_firebird
        vars_map = self.vars_sql if db_type == "sqlserver" else self.vars_firebird

        if tv is None:
            return

        sel = tv.selection()
        if not sel:
            self._clear_selection(db_type)
            return

        try:
            idx = int(sel[0])
        except Exception:
            self._clear_selection(db_type)
            return

        entries = self._get_entries(db_type)
        if idx < 0 or idx >= len(entries):
            self._clear_selection(db_type)
            return

        b = entries[idx]
        size_mb = b.size_bytes / (1024 * 1024) if b.size_bytes else 0

        vars_map["ts"].set(b.timestamp)
        vars_map["fname"].set(b.file_name)
        vars_map["fpath"].set(b.file_path)
        vars_map["size"].set(f"{size_mb:.2f} MB")

    # ---------------------------------------------------------
    # Restore
    # ---------------------------------------------------------
    def _restore_selected(self, db_type: str):
        if self._busy:
            return
        tv = self.tv_sql if db_type == "sqlserver" else self.tv_firebird
        vars_map = self.vars_sql if db_type == "sqlserver" else self.vars_firebird

        if tv is None:
            return

        entries = self._get_entries(db_type)
        sel = tv.selection()

        if not sel:
            messagebox.showwarning(
                "Uyarı",
                "Lütfen geri yüklemek istediğiniz yedeği listeden seçin.",
                parent=self,
            )
            return

        try:
            idx = int(sel[0])
        except Exception:
            messagebox.showwarning("Uyarı", "Geçersiz seçim.", parent=self)
            return

        if idx < 0 or idx >= len(entries):
            messagebox.showwarning("Uyarı", "Geçersiz seçim.", parent=self)
            return

        b = entries[idx]

        if db_type == "sqlserver":
            target_db = vars_map["target"].get().strip() or "movedb"
            msg = (
                "SQL Server veritabanı için aşağıdaki yedeği geri yüklemek üzeresiniz:\n\n"
                f"Tarih/Saat : {b.timestamp}\n"
                f"Dosya      : {b.file_name}\n"
                f"Yedek Yolu : {b.file_path}\n"
                f"Hedef DB   : {target_db}\n\n"
                "Tüm kullanıcıların programı kapattığından ve veritabanını kullanan işlemlerin\n"
                "sonlandırıldığından emin olun.\n\n"
                "Devam etmek istiyor musunuz?"
            )

            if not messagebox.askyesno("Onay", msg, parent=self):
                return

            def worker():
                self.bm.restore_backup(
                    db_type="sqlserver",
                    backup_file_path=b.file_path,
                    original_path="",
                    make_safety_copy=False,
                    db_manager=self.db_manager,
                    sql_db_name=target_db,
                    progress_callback=lambda p, m: self._dispatch_progress(p, m or "SQL geri yükleniyor..."),
                )

            def on_success(_result):
                messagebox.showinfo(
                    "Bilgi",
                    f"SQL Server geri yükleme tamamlandı.\n\nHedef veritabanı:\n{target_db}",
                    parent=self,
                )
                logger.info("SQL Server geri yükleme başarıyla tamamlandı.")

            def on_error(e):
                logger.exception("SQL Server geri yükleme hatası")
                messagebox.showerror(
                    "Hata",
                    f"SQL Server geri yükleme sırasında hata oluştu:\n{e}",
                    parent=self,
                )
            self._run_background("SQL Server geri yükleme", worker, on_success, on_error)
            return

        # Firebird
        target = self.firebird_path
        msg = (
            "Firebird veritabanı için aşağıdaki yedeği geri yüklemek üzeresiniz:\n\n"
            f"Tarih/Saat : {b.timestamp}\n"
            f"Dosya      : {b.file_name}\n"
            f"Yedek Yolu : {b.file_path}\n\n"
            f"Hedef dosya:\n{target}\n\n"
            "Tüm kullanıcıların programı kapattığından ve veritabanı dosyasının başka bir\n"
            "uygulama tarafından kullanılmadığından emin olun.\n\n"
            "Devam etmek istiyor musunuz?"
        )

        if not messagebox.askyesno("Onay", msg, parent=self):
            return

        def worker():
            self.bm.restore_backup(
                db_type="firebird",
                backup_file_path=b.file_path,
                original_path=target,
                make_safety_copy=True,
                progress_callback=lambda p, m: self._dispatch_progress(p, m or "Firebird geri yükleniyor..."),
            )

        def on_success(_result):
            messagebox.showinfo(
                "Bilgi",
                f"Firebird geri yükleme tamamlandı.\n\nHedef dosya:\n{target}\n\n"
                "Eski dosyanın güvenlik kopyası aynı klasörde *.pre_restore_* olarak saklandı.",
                parent=self,
            )
            logger.info("Firebird geri yükleme başarıyla tamamlandı.")

        def on_error(e):
            logger.exception("Firebird geri yükleme hatası")
            messagebox.showerror(
                "Hata",
                f"Firebird geri yükleme sırasında hata oluştu:\n{e}",
                parent=self,
            )
        self._run_background("Firebird geri yükleme", worker, on_success, on_error)
