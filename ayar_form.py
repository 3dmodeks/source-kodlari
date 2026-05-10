# ui/ayar_form.py
# ============================================================
# MDS CRM - Sistem Ayarları Formu
# Acil / Kargo / Kapak Farkı hesaplama oranları
# Beyaz zemin / siyah yazı — Excel import/export
# Tema seçimi
# ============================================================

import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import json
import logging
import os
import webbrowser
from pathlib import Path

from config import Config

logger = logging.getLogger(__name__)

BG   = "white"
FG   = "black"
HDR  = "#1e2a35"      # koyu başlık
ACC  = "#1565c0"      # mavi vurgu
BTN_GREEN  = "#2e7d32"
BTN_RED    = "#c62828"
BTN_BLUE   = "#1565c0"
BTN_ORANGE = "#e65100"
BTN_GREY   = "#546e7a"
BTN_PURPLE = "#6a1b9a"


class AyarForm(tk.Toplevel):

    # Kolon tanımları — (DB kolon adı, Ekran adı, genişlik)
    KOLON_TANIMLARI = [
        ("OZELLIK",      "Özellik",          130),
        ("TESLIMSEKLI",  "Teslim Şekli",     130),
        ("SIPARISTURU",  "Sipariş Türü",     140),
        ("acil0_05",     "Acil ≤0.5m²  %",   90),
        ("acil05_1",     "Acil ≤1m²  %",     90),
        ("acil1_2",      "Acil ≤2m²  %",     90),
        ("acil2_",       "Acil >2m²  %",     90),
        ("kargo0_05",    "Kargo ≤0.5",       90),
        ("kargo05_090",  "Kargo ≤0.9",       90),
        ("kargo1_",      "Kargo >0.9 /m²",  110),
        ("kapak5_10",    "Kapak ≤10  %",      90),
        ("kapak10_15",   "Kapak ≤15  %",      90),
        ("kapak15_20",   "Kapak ≤20  %",      90),
        ("kapak20_30",   "Kapak ≤30  %",      90),
        ("kapak30_",     "Kapak >30  %",      90),
    ]

    TEXT_KOLONLAR = {"OZELLIK", "TESLIMSEKLI", "SIPARISTURU"}

    def __init__(self, parent, db_manager):
        super().__init__(parent)
        try:
            self.withdraw()
        except Exception:
            pass
        self.db = db_manager
        self.title("Sistem Ayarları — Acil / Kargo / Kapak Farkı")
        self.configure(bg=BG)
        self.resizable(True, True)
        try:
            self.state("zoomed")
        except Exception:
            self.geometry(f"{self.winfo_screenwidth()}x{self.winfo_screenheight()}+0+0")

        self._mds_close_button_installed = True  # Kendi Kapat butonu var
        self._build_ui()
        self.after(60, self._load_data)
        logger.info("AyarForm açıldı")

    # ----------------------------------------------------------
    # UI
    # ----------------------------------------------------------
    def _build_ui(self):
        # ── Başlık ──────────────────────────────────────────
        hdr = tk.Frame(self, bg=HDR, height=56)
        hdr.pack(fill="x")
        hdr.pack_propagate(False)
        tk.Label(
            hdr,
            text="⚙  SİSTEM AYARLARI  —  Acil / Kargo / Kapak Farkı",
            font=("Segoe UI", 14, "bold"),
            fg="white", bg=HDR
        ).pack(side="left", padx=18, pady=12)
        tk.Button(
            hdr, text="✖ Kapat",
            font=("Segoe UI", 9, "bold"), bg="#c62828", fg="white",
            relief="flat", padx=14, pady=5, cursor="hand2",
            command=self.destroy
        ).pack(side="right", padx=14, pady=10)

        # ── Bilgi satırı ────────────────────────────────────
        info = tk.Frame(self, bg="#e8f5e9", pady=4)
        info.pack(fill="x", padx=10, pady=(6, 0))
        tk.Label(
            info,
            text=(
                "Bir satıra çift tıklayarak düzenleyebilirsiniz.  |  "
                "Acil % değerleri sipariş toplam fiyatına uygulanır.  |  "
                "Kargo sabit veya m² başına girilir."
            ),
            font=("Segoe UI", 9), fg="#1b5e20", bg="#e8f5e9", anchor="w"
        ).pack(side="left", padx=10)

        # ── Araç çubuğu ─────────────────────────────────────
        toolbar = tk.Frame(self, bg="#f5f5f5", pady=6)
        toolbar.pack(fill="x", padx=10, pady=(4, 0))

        def _btn(parent, text, bg, cmd):
            return tk.Button(
                parent, text=text,
                font=("Segoe UI", 9, "bold"), bg=bg, fg="white",
                relief="flat", padx=12, pady=5, cursor="hand2",
                command=cmd
            )

        _btn(toolbar, "➕  Yeni Satır",    BTN_GREEN,  self._yeni_satir   ).pack(side="left", padx=4)
        _btn(toolbar, "🗑  Sil",           BTN_RED,    self._sil           ).pack(side="left", padx=4)
        _btn(toolbar, "🔄  Yenile",        BTN_BLUE,   self._load_data     ).pack(side="left", padx=4)

        tk.Frame(toolbar, bg="#bdbdbd", width=2).pack(side="left", fill="y", padx=8, pady=3)

        _btn(toolbar, "📥  Excel'den Yükle", BTN_PURPLE, self._excel_import ).pack(side="left", padx=4)
        _btn(toolbar, "📋  Şablon İndir",    BTN_ORANGE, self._sablon_indir ).pack(side="left", padx=4)
        _btn(toolbar, "📊  Excel'e Aktar",   BTN_GREEN,  self._excel_export ).pack(side="left", padx=4)
        _btn(toolbar, "📦  BPlanner Offline", BTN_GREY, self._open_bplanner_dialog).pack(side="left", padx=4)

        self.lbl_durum = tk.Label(toolbar, text="", font=("Segoe UI", 9),
                                   fg="#1565c0", bg="#f5f5f5")
        self.lbl_durum.pack(side="right", padx=12)

        # ── Tema Seçici ─────────────────────────────────────────
        tk.Frame(toolbar, bg="#bdbdbd", width=2).pack(side="right", fill="y", padx=8, pady=3)

        tk.Label(toolbar, text="🎨 Tema:", font=("Segoe UI", 9, "bold"),
                bg="#f5f5f5", fg="#333").pack(side="right", padx=4)

        self._theme_var = tk.StringVar()

        try:
            from ui.theme import load_theme, list_themes
            self._theme_var.set(load_theme())
        except Exception:
            self._theme_var.set("dark")

        theme_options = []
        for t in list_themes():
            theme_options.append((t["key"], t["name"]))
        if not theme_options:
            theme_options = [("dark", "Karanlık"), ("light", "Açık")]

        self._theme_combo = ttk.Combobox(
            toolbar, textvariable=self._theme_var,
            values=[v[1] for v in theme_options],
            state="readonly", width=12, font=("Segoe UI", 9)
        )
        self._theme_combo.pack(side="right", padx=4)
        self._theme_combo.bind("<<ComboboxSelected>>", self._on_theme_change)

        self._theme_key_map = {v[1]: v[0] for v in theme_options}
        current_theme_name = next((v[1] for v in theme_options if v[0] == self._theme_var.get()), "Karanlık")
        self._theme_combo.set(current_theme_name)

        # ── Treeview ────────────────────────────────────────
        tree_frame = tk.Frame(self, bg=BG)
        tree_frame.pack(fill="both", expand=True, padx=10, pady=8)

        style = ttk.Style()
        style.theme_use("clam")
        style.configure("Ayar.Treeview",
                         background=BG, foreground=FG,
                         fieldbackground=BG,
                         font=("Segoe UI", 10),
                         rowheight=26)
        style.configure("Ayar.Treeview.Heading",
                         background="#e0e0e0", foreground=FG,
                         font=("Segoe UI", 9, "bold"))
        style.map("Ayar.Treeview",
                  background=[("selected", "#bbdefb")],
                  foreground=[("selected", "black")])

        cols = [t[0] for t in self.KOLON_TANIMLARI]
        self.tree = ttk.Treeview(tree_frame, columns=cols, show="headings",
                                  height=20, style="Ayar.Treeview")

        vsb = ttk.Scrollbar(tree_frame, orient="vertical",   command=self.tree.yview)
        hsb = ttk.Scrollbar(tree_frame, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)

        vsb.pack(side="right", fill="y")
        hsb.pack(side="bottom", fill="x")
        self.tree.pack(fill="both", expand=True)

        for db_col, label, w in self.KOLON_TANIMLARI:
            self.tree.heading(db_col, text=label)
            self.tree.column(db_col, width=w, anchor="center", minwidth=60)

        # Satır renkleri — hafif tonlar, siyah yazı
        self.tree.tag_configure("acil",  background="#fff9c4", foreground="black")  # açık sarı
        self.tree.tag_configure("kargo", background="#e1f5fe", foreground="black")  # açık mavi
        self.tree.tag_configure("kapak", background="#e8f5e9", foreground="black")  # açık yeşil
        self.tree.tag_configure("diger", background="white",   foreground="black")

        self.tree.bind("<Double-1>", self._on_double_click)

    # ----------------------------------------------------------
    # VERİ YÜKLEME
    # ----------------------------------------------------------
    def _load_data(self):
        for item in self.tree.get_children():
            self.tree.delete(item)
        try:
            conn = self.db.get_sql_conn()
            cur  = conn.cursor()
            cur.execute("SELECT * FROM AYAR ORDER BY OZELLIK")
            rows     = cur.fetchall()
            db_cols  = [d[0] for d in cur.description]
            self._pk_col = db_cols[0]
            cur.close()

            for row in rows:
                row_dict = dict(zip(db_cols, row))
                values = []
                for db_col, _, _ in self.KOLON_TANIMLARI:
                    v = row_dict.get(db_col, "")
                    if v is None:
                        values.append("")
                    elif db_col in self.TEXT_KOLONLAR:
                        values.append(str(v))
                    else:
                        try:
                            values.append(f"{float(v):.2f}")
                        except Exception:
                            values.append(str(v))

                sip_turu = str(row_dict.get("SIPARISTURU") or "").upper()
                if "ACIL" in sip_turu:
                    tag = "acil"
                elif "KARGO" in str(row_dict.get("TESLIMSEKLI") or "").upper():
                    tag = "kargo"
                elif "KAPAK" in str(row_dict.get("OZELLIK") or "").upper():
                    tag = "kapak"
                else:
                    tag = "diger"

                row_id = row_dict.get(self._pk_col, "")
                self.tree.insert("", "end", iid=str(row_id), values=values, tags=(tag,))

            self.lbl_durum.config(text=f"{len(rows)} kayıt yüklendi", fg="#2e7d32")
            logger.info("AyarForm: %d satır yüklendi", len(rows))
        except Exception as e:
            logger.exception("Ayar verileri yüklenemedi")
            messagebox.showerror("Hata", f"Veriler yüklenemedi:\n{e}", parent=self)

    # ----------------------------------------------------------
    # TEMA DEĞİŞTİRME
    # ----------------------------------------------------------
    def _on_theme_change(self, event=None):
        selected_name = self._theme_combo.get()
        new_theme = self._theme_key_map.get(selected_name, "dark")

        try:
            from ui.theme import save_theme
            save_theme(new_theme)

            answer = messagebox.askyesno(
                "Tema Değişti",
                f"Tema '{selected_name}' olarak değiştirildi.\n\n"
                "Değişikliği görmek için programı yeniden başlatmalısınız.\n\n"
                "Şimdi yeniden başlatmak ister misiniz?",
                parent=self
            )
            if answer:
                self.after(100, self._restart_app)
        except Exception as e:
            logger.error(f"Tema değiştirme hatası: {e}")
            messagebox.showerror("Hata", f"Tema değiştirilemedi:\n{e}", parent=self)

    def _restart_app(self):
        import sys
        os.execv(sys.executable, [sys.executable, sys.argv[0]])

    # ----------------------------------------------------------
    # BPLANNER OFFLINE ARŞİV
    # ----------------------------------------------------------
    def _open_bplanner_dialog(self):
        offline_dir = Path(str(getattr(Config, "BPLANNER_OFFLINE_DIR", ""))).expanduser()
        manifest_path = offline_dir / "catalog" / "bplanner_export_manifest.json"
        viewer_path = offline_dir / "viewer" / "bplanner_3d_viewer.html"

        catalog_info = "Katalog manifesti bulunamadı."
        if manifest_path.exists():
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                controllers = manifest.get("controllers") or {}
                parts = []
                for key, title in (
                    ("modules", "Modül"),
                    ("materials", "Dekor"),
                    ("facades", "Kapak"),
                    ("handles", "Kulp"),
                ):
                    item_count = int((controllers.get(key) or {}).get("items") or 0)
                    category_count = int((controllers.get(key) or {}).get("categories") or 0)
                    parts.append(f"{title}: {item_count:,} kayıt / {category_count:,} kategori".replace(",", "."))
                catalog_info = "   |   ".join(parts)
            except Exception as exc:
                catalog_info = f"Katalog manifesti okunamadı: {exc}"

        dlg = tk.Toplevel(self)
        dlg.title("BPlanner Offline Arşiv")
        dlg.configure(bg=BG)
        dlg.geometry("760x300")
        dlg.transient(self)
        dlg.grab_set()

        tk.Label(
            dlg,
            text="BPlanner offline arşiv",
            font=("Segoe UI", 14, "bold"),
            fg="white",
            bg=HDR,
            anchor="w",
            padx=14,
            pady=10,
        ).pack(fill="x")

        body = tk.Frame(dlg, bg=BG, padx=16, pady=14)
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1)

        tk.Label(
            body,
            text="Canlı BPlanner bağlantısı kapatıldı. Program sadece daha önce yetkili hesaptan alınan yerel arşivi kullanır.",
            bg="#e8f5e9",
            fg="#1b5e20",
            font=("Segoe UI", 9, "bold"),
            anchor="w",
            justify="left",
            padx=10,
            pady=9,
        ).grid(row=0, column=0, sticky="ew", pady=(0, 10))

        tk.Label(
            body,
            text=f"Arşiv klasörü: {offline_dir}",
            bg=BG,
            fg=FG,
            font=("Segoe UI", 9, "bold"),
            anchor="w",
            justify="left",
        ).grid(row=1, column=0, sticky="ew", pady=4)

        tk.Label(
            body,
            text=catalog_info,
            bg=BG,
            fg="#455a64",
            font=("Segoe UI", 9),
            anchor="w",
            justify="left",
        ).grid(row=2, column=0, sticky="ew", pady=4)

        hint = tk.Label(
            body,
            text=(
                "Not: Bu ekranda kullanıcı adı, şifre veya canlı URL tutulmaz. "
                "Yeni veri çekme işlemi bilinçli olarak kaldırıldı."
            ),
            bg="#fff8e1",
            fg="#795548",
            font=("Segoe UI", 9),
            anchor="w",
            justify="left",
            padx=10,
            pady=8,
        )
        hint.grid(row=3, column=0, sticky="ew", pady=(8, 10))

        def _open_path(path):
            try:
                os.startfile(str(path))
            except Exception:
                webbrowser.open(path.resolve().as_uri())

        def _open_folder():
            if not offline_dir.exists():
                messagebox.showwarning("BPlanner Offline", f"Arşiv klasörü bulunamadı:\n{offline_dir}", parent=dlg)
                return
            _open_path(offline_dir)

        def _open_3d_viewer():
            if not viewer_path.exists():
                messagebox.showwarning("BPlanner 3D", f"Offline viewer bulunamadı:\n{viewer_path}", parent=dlg)
                return
            _open_path(viewer_path)

        buttons = tk.Frame(body, bg=BG)
        buttons.grid(row=4, column=0, sticky="e", pady=(6, 0))
        tk.Button(buttons, text="3D Önizleme Aç", bg=BTN_ORANGE, fg="white", relief="flat",
                  padx=14, pady=6, command=_open_3d_viewer).pack(side="left", padx=4)
        tk.Button(buttons, text="Arşiv Klasörünü Aç", bg=BTN_GREEN, fg="white", relief="flat",
                  padx=14, pady=6, command=_open_folder).pack(side="left", padx=4)
        tk.Button(buttons, text="Kapat", bg=BTN_RED, fg="white", relief="flat",
                  padx=14, pady=6, command=dlg.destroy).pack(side="left", padx=4)

    # ----------------------------------------------------------
    # DÜZENLEME DİYALOGU
    # ----------------------------------------------------------
    def _on_double_click(self, event=None):
        sel = self.tree.selection()
        if not sel:
            return
        row_id = sel[0]
        values = self.tree.item(row_id, "values")
        self._edit_dialog(row_id, values)

    def _edit_dialog(self, row_id, values):
        dlg = tk.Toplevel(self)
        dlg.title("Satır Düzenle")
        dlg.configure(bg=BG)
        dlg.resizable(False, False)
        dlg.grab_set()

        # Başlık
        hdr = tk.Frame(dlg, bg=HDR, height=40)
        hdr.pack(fill="x")
        hdr.pack_propagate(False)
        tk.Label(hdr, text="Değerleri düzenleyin",
                 font=("Segoe UI", 11, "bold"), fg="white", bg=HDR
                 ).pack(side="left", padx=14, pady=8)

        body = tk.Frame(dlg, bg=BG)
        body.pack(fill="both", expand=True, padx=16, pady=8)

        entries = {}
        grid_row = 0
        for i, ((db_col, label, _), val) in enumerate(zip(self.KOLON_TANIMLARI, values)):
            # Grup başlıkları
            if db_col == "acil0_05":
                ttk.Separator(body, orient="horizontal").grid(
                    row=grid_row, column=0, columnspan=2, sticky="ew", pady=(6, 2))
                grid_row += 1
                tk.Label(body, text="── ACİL FİYAT YÜZDELERİ ──",
                         font=("Segoe UI", 8, "bold"), fg="#e65100", bg=BG
                         ).grid(row=grid_row, column=0, columnspan=2, sticky="w", pady=1)
                grid_row += 1
            elif db_col == "kargo0_05":
                ttk.Separator(body, orient="horizontal").grid(
                    row=grid_row, column=0, columnspan=2, sticky="ew", pady=(6, 2))
                grid_row += 1
                tk.Label(body, text="── KARGO FİYATLARI ──",
                         font=("Segoe UI", 8, "bold"), fg="#1565c0", bg=BG
                         ).grid(row=grid_row, column=0, columnspan=2, sticky="w", pady=1)
                grid_row += 1
            elif db_col == "kapak5_10":
                ttk.Separator(body, orient="horizontal").grid(
                    row=grid_row, column=0, columnspan=2, sticky="ew", pady=(6, 2))
                grid_row += 1
                tk.Label(body, text="── KAPAK FARKI YÜZDELERİ ──",
                         font=("Segoe UI", 8, "bold"), fg="#2e7d32", bg=BG
                         ).grid(row=grid_row, column=0, columnspan=2, sticky="w", pady=1)
                grid_row += 1

            tk.Label(body, text=label + ":",
                     font=("Segoe UI", 9), fg=FG, bg=BG,
                     anchor="e", width=20
                     ).grid(row=grid_row, column=0, padx=(0, 6), pady=3, sticky="e")

            ent = tk.Entry(body, font=("Segoe UI", 10), width=16,
                           fg=FG, bg="white", relief="solid", bd=1)
            ent.insert(0, val)
            ent.grid(row=grid_row, column=1, pady=3, sticky="w")
            entries[db_col] = ent
            grid_row += 1

        # Butonlar
        def _kaydet():
            new_vals = {}
            for db_col, ent in entries.items():
                v = ent.get().strip()
                if db_col in self.TEXT_KOLONLAR:
                    new_vals[db_col] = v if v else None
                else:
                    try:
                        new_vals[db_col] = float(v.replace(",", ".")) if v else None
                    except ValueError:
                        messagebox.showerror(
                            "Hata",
                            f"'{db_col}' için geçersiz sayısal değer: {v}",
                            parent=dlg
                        )
                        return
            self._save_row(row_id, new_vals)
            dlg.destroy()

        btn_f = tk.Frame(dlg, bg=BG)
        btn_f.pack(fill="x", padx=16, pady=(4, 12))
        tk.Button(btn_f, text="💾  Kaydet",
                  font=("Segoe UI", 10, "bold"), bg=BTN_GREEN, fg="white",
                  relief="flat", padx=18, pady=5, cursor="hand2",
                  command=_kaydet
                  ).pack(side="left", padx=6)
        tk.Button(btn_f, text="İptal",
                  font=("Segoe UI", 10), bg=BTN_GREY, fg="white",
                  relief="flat", padx=12, pady=5, cursor="hand2",
                  command=dlg.destroy
                  ).pack(side="left", padx=6)

        dlg.update_idletasks()
        dlg.geometry(f"+{self.winfo_x()+80}+{self.winfo_y()+60}")

    # ----------------------------------------------------------
    # KAYDET
    # ----------------------------------------------------------
    def _save_row(self, row_id: str, new_vals: dict):
        try:
            conn = self.db.get_sql_conn()
            cur  = None
            cur  = conn.cursor()
            try:
                set_parts = [f"[{col}] = ?" for col in new_vals]
                params    = list(new_vals.values()) + [int(row_id)]
                pk = getattr(self, '_pk_col', 'ID')
                cur.execute(f"UPDATE AYAR SET {', '.join(set_parts)} WHERE [{pk}] = ?", params)
                conn.commit()
            finally:
                cur.close()

            self.lbl_durum.config(text="✅ Kaydedildi", fg="#2e7d32")
            logger.info("AyarForm: ID=%s güncellendi", row_id)
            self._load_data()
            self._reload_siparis_cache()
        except Exception as e:
            logger.exception("Ayar kaydetme hatası")
            messagebox.showerror("Hata", f"Kaydedilemedi:\n{e}", parent=self)

    def _reload_siparis_cache(self):
        try:
            w = self.master
            while w:
                if hasattr(w, "form_manager"):
                    sf = getattr(w.form_manager, "_forms", {}).get("siparis")
                    if sf and hasattr(sf, "reload_ayar_cache"):
                        sf.reload_ayar_cache()
                    break
                w = getattr(w, "master", None)
        except Exception as e:
            logger.debug("Sipariş önbellek yenilemesi: %s", e)

    # ----------------------------------------------------------
    # YENİ SATIR
    # ----------------------------------------------------------
    def _yeni_satir(self):
        try:
            conn = self.db.get_sql_conn()
            cur  = None
            cur  = conn.cursor()
            try:
                cur.execute("INSERT INTO AYAR (OZELLIK) VALUES (?)", ("YENİ",))
                conn.commit()
                pk = getattr(self, '_pk_col', 'ID')
                cur.execute(f"SELECT TOP 1 [{pk}] FROM AYAR ORDER BY [{pk}] DESC")
                new_id = cur.fetchone()[0]
            finally:
                cur.close()
            self._load_data()
            self.tree.selection_set(str(new_id))
            self.tree.see(str(new_id))
            vals = self.tree.item(str(new_id), "values")
            self._edit_dialog(str(new_id), vals)
        except Exception as e:
            logger.exception("Yeni satır eklenemedi")
            messagebox.showerror("Hata", f"Yeni satır eklenemedi:\n{e}", parent=self)

    # ----------------------------------------------------------
    # SİL
    # ----------------------------------------------------------
    def _sil(self):
        sel = self.tree.selection()
        if not sel:
            messagebox.showwarning("Uyarı", "Lütfen bir satır seçin.", parent=self)
            return
        row_id  = sel[0]
        vals    = self.tree.item(row_id, "values")
        ozellik = vals[0] if vals else row_id
        if not messagebox.askyesno(
            "Onay", f"'{ozellik}' satırını silmek istediğinizden emin misiniz?",
            parent=self
        ):
            return
        try:
            conn = self.db.get_sql_conn()
            cur  = None
            cur  = conn.cursor()
            try:
                pk = getattr(self, '_pk_col', 'ID')
                cur.execute(f"DELETE FROM AYAR WHERE [{pk}] = ?", (int(row_id),))
                conn.commit()
            finally:
                cur.close()
            self.lbl_durum.config(text="🗑 Silindi", fg="#c62828")
            self._load_data()
        except Exception as e:
            logger.exception("Satır silinemedi")
            messagebox.showerror("Hata", f"Silinemedi:\n{e}", parent=self)

    # ----------------------------------------------------------
    # EXCEL ŞABLON İNDİR
    # ----------------------------------------------------------
    def _sablon_indir(self):
        try:
            import openpyxl
            from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
        except ImportError:
            messagebox.showerror("Hata", "openpyxl kurulu değil.\npip install openpyxl", parent=self)
            return

        path = filedialog.asksaveasfilename(
            parent=self,
            title="Şablon Kaydet",
            defaultextension=".xlsx",
            initialfile="AYAR_sablonu.xlsx",
            filetypes=[("Excel", "*.xlsx"), ("Tümü", "*.*")],
        )
        if not path:
            return

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Acil_Kargo_KapakFarki"

        # Başlık renkleri
        hdr_fill = PatternFill("solid", fgColor="1E2A35")
        hdr_font = Font(color="FFFFFF", bold=True, size=10)
        thin     = Side(style="thin", color="BBBBBB")
        border   = Border(left=thin, right=thin, top=thin, bottom=thin)
        center   = Alignment(horizontal="center", vertical="center")

        headers = [label for _, label, _ in self.KOLON_TANIMLARI]
        ws.append(headers)
        for col_idx, _ in enumerate(headers, start=1):
            cell = ws.cell(row=1, column=col_idx)
            cell.fill   = hdr_fill
            cell.font   = hdr_font
            cell.border = border
            cell.alignment = center

        # Mevcut DB verilerini doldur
        try:
            conn = self.db.get_sql_conn()
            cur  = conn.cursor()
            cur.execute("SELECT * FROM AYAR ORDER BY OZELLIK")
            rows    = cur.fetchall()
            db_cols = [d[0] for d in cur.description]
            cur.close()

            even_fill = PatternFill("solid", fgColor="F5F5F5")
            odd_fill  = PatternFill("solid", fgColor="FFFFFF")

            for r_idx, row in enumerate(rows, start=2):
                row_dict = dict(zip(db_cols, row))
                row_vals = []
                for db_col, _, _ in self.KOLON_TANIMLARI:
                    v = row_dict.get(db_col, "")
                    if v is None:
                        row_vals.append("")
                    elif db_col in self.TEXT_KOLONLAR:
                        row_vals.append(str(v))
                    else:
                        try:
                            row_vals.append(float(v))
                        except Exception:
                            row_vals.append(str(v) if v else "")
                ws.append(row_vals)
                fill = even_fill if r_idx % 2 == 0 else odd_fill
                for c in range(1, len(self.KOLON_TANIMLARI) + 1):
                    cell = ws.cell(row=r_idx, column=c)
                    cell.fill   = fill
                    cell.border = border
                    cell.alignment = center
        except Exception as e:
            logger.warning("Şablon DB verisi yüklenemedi: %s", e)

        # Kılavuz sayfası
        ws2 = wb.create_sheet("Kılavuz")
        ws2.column_dimensions["A"].width = 30
        ws2.column_dimensions["B"].width = 60
        kılavuz = [
            ("Alan", "Açıklama"),
            ("Özellik",         "Sipariş özelliği (ör. NORMAL, HG, SOFT)"),
            ("Teslim Şekli",    "FAB.TESLİM veya KARGO"),
            ("Sipariş Türü",    "NORMALNO, ACİLNO, KARGOSIPARISNO vb."),
            ("Acil ≤0.5m² %",  "0.5 m²'ye kadar acil siparişe eklenen %"),
            ("Acil ≤1m² %",    "0.5–1 m² arası acil ek %"),
            ("Acil ≤2m² %",    "1–2 m² arası acil ek %"),
            ("Acil >2m² %",    "2 m² üzeri acil ek %"),
            ("Kargo ≤0.5",     "0.5 m²'ye kadar sabit kargo bedeli"),
            ("Kargo ≤0.9",     "0.5–0.9 m² arası sabit kargo bedeli"),
            ("Kargo >0.9 /m²", "0.9 m² üzeri m² başına kargo bedeli"),
            ("Kapak ≤10 %",    "Kapak farkı 5–10 m² arası ek %"),
            ("Kapak ≤15 %",    "10–15 m² arası kapak farkı ek %"),
            ("Kapak ≤20 %",    "15–20 m² arası kapak farkı ek %"),
            ("Kapak ≤30 %",    "20–30 m² arası kapak farkı ek %"),
            ("Kapak >30 %",    "30 m² üzeri kapak farkı ek %"),
            ("",               ""),
            ("NOT:",           "Sayısal alanlar virgül veya nokta ile girilebilir."),
            ("NOT:",           "Boş bırakılan hücreler güncellenMEZ (mevcut değer korunur)."),
        ]
        for r in kılavuz:
            ws2.append(r)
        ws2["A1"].font = Font(bold=True)
        ws2["B1"].font = Font(bold=True)

        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions

        # Kolon genişlikleri
        widths = [15, 16, 18] + [13] * 12
        for i, w in enumerate(widths, start=1):
            from openpyxl.utils import get_column_letter
            ws.column_dimensions[get_column_letter(i)].width = w

        wb.save(path)
        self.lbl_durum.config(text="📋 Şablon kaydedildi", fg="#6a1b9a")
        if messagebox.askyesno("Başarılı", f"Şablon oluşturuldu:\n{path}\n\nAçmak ister misiniz?", parent=self):
            try:
                import os; os.startfile(path)
            except Exception as e:
                logger.debug("Dosya açılamadı: %s", e)

    # ----------------------------------------------------------
    # EXCEL'E AKTAR
    # ----------------------------------------------------------
    def _excel_export(self):
        try:
            import openpyxl
            from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
            from openpyxl.utils import get_column_letter
        except ImportError:
            messagebox.showerror("Hata", "openpyxl kurulu değil.", parent=self)
            return

        from datetime import datetime
        ts   = datetime.now().strftime("%Y%m%d_%H%M%S")
        path = filedialog.asksaveasfilename(
            parent=self,
            title="Excel'e Aktar",
            defaultextension=".xlsx",
            initialfile=f"AYAR_export_{ts}.xlsx",
            filetypes=[("Excel", "*.xlsx"), ("Tümü", "*.*")],
        )
        if not path:
            return

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Acil_Kargo_KapakFarki"

        hdr_fill = PatternFill("solid", fgColor="1E2A35")
        hdr_font = Font(color="FFFFFF", bold=True, size=10)
        thin     = Side(style="thin", color="BBBBBB")
        border   = Border(left=thin, right=thin, top=thin, bottom=thin)
        center   = Alignment(horizontal="center", vertical="center")

        # Grup renkleri
        acil_fill  = PatternFill("solid", fgColor="FFF9C4")
        kargo_fill = PatternFill("solid", fgColor="E1F5FE")
        kapak_fill = PatternFill("solid", fgColor="E8F5E9")
        even_fill  = PatternFill("solid", fgColor="F5F5F5")
        odd_fill   = PatternFill("solid", fgColor="FFFFFF")

        headers = [label for _, label, _ in self.KOLON_TANIMLARI]
        ws.append(headers)
        for c_idx in range(1, len(headers) + 1):
            cell = ws.cell(row=1, column=c_idx)
            cell.fill      = hdr_fill
            cell.font      = hdr_font
            cell.border    = border
            cell.alignment = center

        rows_data = []
        for iid in self.tree.get_children():
            vals = self.tree.item(iid, "values")
            tags = self.tree.item(iid, "tags")
            rows_data.append((vals, tags[0] if tags else "diger"))

        for r_idx, (vals, tag) in enumerate(rows_data, start=2):
            ws.append(list(vals))
            if tag == "acil":
                fill = acil_fill
            elif tag == "kargo":
                fill = kargo_fill
            elif tag == "kapak":
                fill = kapak_fill
            else:
                fill = even_fill if r_idx % 2 == 0 else odd_fill
            for c_idx in range(1, len(vals) + 1):
                cell = ws.cell(row=r_idx, column=c_idx)
                cell.fill      = fill
                cell.border    = border
                cell.alignment = center

        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        widths = [15, 16, 18] + [13] * 12
        for i, w in enumerate(widths, start=1):
            ws.column_dimensions[get_column_letter(i)].width = w

        wb.save(path)
        self.lbl_durum.config(text=f"📊 Aktarıldı: {len(rows_data)} satır", fg="#2e7d32")
        if messagebox.askyesno("Başarılı", f"Excel'e aktarıldı:\n{path}\n\nAçmak ister misiniz?", parent=self):
            try:
                import os; os.startfile(path)
            except Exception as e:
                logger.debug("Dosya açılamadı: %s", e)

    # ----------------------------------------------------------
    # EXCEL'DEN YÜKLE (Import)
    # ----------------------------------------------------------
    def _excel_import(self):
        try:
            import openpyxl
        except ImportError:
            messagebox.showerror("Hata", "openpyxl kurulu değil.\npip install openpyxl", parent=self)
            return

        path = filedialog.askopenfilename(
            parent=self,
            title="Excel Dosyası Seç",
            filetypes=[("Excel", "*.xlsx *.xls"), ("Tümü", "*.*")],
        )
        if not path:
            return

        try:
            wb = openpyxl.load_workbook(path, data_only=True)
            ws = wb.active
        except Exception as e:
            messagebox.showerror("Hata", f"Dosya açılamadı:\n{e}", parent=self)
            return

        # Başlık satırını bul
        headers = [str(cell.value or "").strip() for cell in ws[1]]
        label_to_col = {label: db_col for db_col, label, _ in self.KOLON_TANIMLARI}

        # Başlıktan kolon index haritası
        col_map = {}   # db_col → excel kolon indeksi (0-bazlı)
        for idx, h in enumerate(headers):
            if h in label_to_col:
                col_map[label_to_col[h]] = idx

        if not col_map:
            messagebox.showerror(
                "Hata",
                "Excel dosyasında tanınan başlık bulunamadı.\n"
                "Lütfen 'Şablon İndir' ile indirilen şablonu kullanın.",
                parent=self
            )
            return

        # Satırları ön izleme için topla
        preview_rows = []
        for row in ws.iter_rows(min_row=2, values_only=True):
            if all(v is None or str(v).strip() == "" for v in row):
                continue
            row_data = {}
            for db_col, col_idx in col_map.items():
                v = row[col_idx] if col_idx < len(row) else None
                row_data[db_col] = v
            ozellik = str(row_data.get("OZELLIK") or "").strip()
            if ozellik:
                preview_rows.append(row_data)

        if not preview_rows:
            messagebox.showinfo("Bilgi", "Excel'de içe aktarılacak geçerli satır bulunamadı.", parent=self)
            return

        # Onay al
        if not messagebox.askyesno(
            "Excel'den Yükle",
            f"{len(preview_rows)} satır bulundu.\n\n"
            "• Eşleşen OZELLIK+TESLIMSEKLI+SIPARISTURU kombinasyonu varsa → GÜNCELLEME\n"
            "• Yoksa → YENİ KAYIT eklenir\n"
            "• Boş hücreler mevcut değeri KORUR\n\n"
            "Devam etmek istiyor musunuz?",
            parent=self
        ):
            return

        guncellenen = 0
        eklenen     = 0
        hatalar     = []

        try:
            conn = self.db.get_sql_conn()
            cur  = conn.cursor()
            pk   = getattr(self, '_pk_col', 'ID')

            for row_data in preview_rows:
                try:
                    ozellik     = str(row_data.get("OZELLIK")     or "").strip()
                    teslimsekli = str(row_data.get("TESLIMSEKLI") or "").strip()
                    siparisturu = str(row_data.get("SIPARISTURU") or "").strip()

                    # Mevcut kayıt var mı?
                    cur.execute(
                        "SELECT [{pk}] FROM AYAR WHERE "
                        "ISNULL(OZELLIK,'')=? AND ISNULL(TESLIMSEKLI,'')=? AND ISNULL(SIPARISTURU,'')=?".format(pk=pk),
                        (ozellik, teslimsekli, siparisturu)
                    )
                    existing = cur.fetchone()

                    # Güncelleme setini hazırla — sadece boş olmayan hücreleri güncelle
                    set_cols   = []
                    set_vals   = []
                    for db_col, _, _ in self.KOLON_TANIMLARI:
                        if db_col in ("OZELLIK", "TESLIMSEKLI", "SIPARISTURU"):
                            continue
                        v = row_data.get(db_col)
                        if v is None or str(v).strip() == "":
                            continue
                        if db_col not in self.TEXT_KOLONLAR:
                            try:
                                v = float(str(v).replace(",", "."))
                            except Exception:
                                continue
                        set_cols.append(f"[{db_col}] = ?")
                        set_vals.append(v)

                    if existing:
                        row_id_val = existing[0]
                        # Metin alanlarını da güncelle (eğer Excel'de doluysa)
                        for tc in ("OZELLIK", "TESLIMSEKLI", "SIPARISTURU"):
                            v = row_data.get(tc)
                            if v and str(v).strip():
                                set_cols.append(f"[{tc}] = ?")
                                set_vals.append(str(v).strip())
                        if set_cols:
                            cur.execute(
                                f"UPDATE AYAR SET {', '.join(set_cols)} WHERE [{pk}] = ?",
                                set_vals + [row_id_val]
                            )
                        guncellenen += 1
                    else:
                        # Yeni kayıt
                        ins_cols = ["[OZELLIK]", "[TESLIMSEKLI]", "[SIPARISTURU]"]
                        ins_vals = [ozellik, teslimsekli, siparisturu]
                        for db_col, val in zip(set_cols, set_vals):
                            c = db_col.split("=")[0].strip()
                            ins_cols.append(c)
                            ins_vals.append(val)
                        cur.execute(
                            f"INSERT INTO AYAR ({', '.join(ins_cols)}) VALUES ({', '.join('?' * len(ins_vals))})",
                            ins_vals
                        )
                        eklenen += 1

                except Exception as ex:
                    hatalar.append(f"{row_data.get('OZELLIK','?')}: {ex}")

            conn.commit()
            cur.close()
        except Exception as e:
            messagebox.showerror("Hata", f"Veritabanı hatası:\n{e}", parent=self)
            return

        ozet = f"✅ Aktarma tamamlandı\n\nGüncellenen: {guncellenen}\nEklenen: {eklenen}"
        if hatalar:
            ozet += f"\nHatalı: {len(hatalar)}\n\n" + "\n".join(hatalar[:10])
        messagebox.showinfo("Aktarma Sonucu", ozet, parent=self)
        self.lbl_durum.config(
            text=f"📥 İmport: {guncellenen} güncellendi, {eklenen} eklendi",
            fg="#6a1b9a"
        )
        self._load_data()
        self._reload_siparis_cache()
