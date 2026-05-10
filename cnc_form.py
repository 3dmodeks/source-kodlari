# ui/cnc_form.py
# MDS CRM — CNC Operatör Formu  v3.3 (Tarih formatı dd.mm.yy HH:MM:SS, 1900-01-01 fix)

import tkinter as tk
from tkinter import ttk, messagebox, simpledialog
import logging
from datetime import datetime, date, timedelta
import queue
import threading
import re
import os
from pathlib import Path
from ui.i18n import personal_greeting, tr
from ui.ui_helpers import bind_operator_status_labels, fmt_date, format_modeks_header_center_date
from core.cnc_csv import build_cnc_csv_lines

try:
    from PIL import Image, ImageTk, ImageOps, ImageDraw
    PIL_AVAILABLE = True
except Exception:
    PIL_AVAILABLE = False

try:
    from _shared_utils import (
        is_acil,
        uyari_metinleri,
        _ACIL_KEYS,
        renk_grup_anahtari,
        sort_rows_by_color_delivery_group,
    )
except ImportError:
    def is_acil(r): return False
    def uyari_metinleri(m): return [], []
    _ACIL_KEYS = ("acil", "speshno", "spesno", "urgent", "express")
    def renk_grup_anahtari(*parts, fallback=""):
        for part in parts:
            text = str(part or "").strip().upper()
            if text:
                return text
        return str(fallback or "").strip().upper()
    def sort_rows_by_color_delivery_group(
        rows,
        *,
        color_key_getter,
        delivery_getter,
        urgent_getter=None,
        row_priority_getter=None,
        row_tiebreaker_getter=None,
    ):
        return list(rows), {}

def _is_acil_cnc(renk2, turu):
    return is_acil({"renk2": renk2, "siparisturu": turu})

try:
    from ui.user_avatar_mixin import UserAvatarMixin
    _MIXIN_BASE = UserAvatarMixin
except ImportError:
    _MIXIN_BASE = object

logger = logging.getLogger(__name__)

SIP_MIN = 145000
YAKLASAN_GUN = 5
QUERY_TIMEOUT = 300

def _set_cur_timeout(cur, secs=QUERY_TIMEOUT):
    try:
        cur.timeout = int(secs)
    except Exception:
        pass

class CNCForm(tk.Frame, _MIXIN_BASE):
    REFRESH_MS = 30_000
    _mds_has_own_close = True

    def __init__(self, parent, db_manager, on_logout=None, kullanici=None, ad_soyad=None, rol="cnc", host_app=None):
        super().__init__(parent, bg="#1a252f")
        self.db = db_manager
        self.on_logout = on_logout
        self.kullanici = (kullanici or "").strip()
        self.ad_soyad = (ad_soyad or "").strip()
        self.rol = (rol or "cnc").strip()
        self.host_app = host_app

        self._refresh_job = None
        self._midnight_job = None
        self._loading = False
        self._pending_refresh = False
        self._active_ops = set()
        self._db_lock = threading.Lock()
        self._asama_rows_cache = []
        self._disabled_triggers = []
        self._blink_job = None
        self._blink_on = True
        self._view_checked = False
        self._acil_turler_cache = None
        self._last_key_time = 0.0  # barkod hızı algılama
        self._ui_queue = queue.SimpleQueue()
        self._ui_drain_job = None
        self._active_tab = 0

        self._logo_img = None
        self._avatar_img = None
        self.lbl_user_avatar = None
        self.lbl_user_name = None
        self.lbl_user_role = None
        self.lbl_status_sql_header = None
        self.lbl_status_firebird_header = None

        self._build_ui()
        self._ui_drain_job = self.after(50, self._drain_ui_queue)
        self.after(80, self._refresh)
        self._schedule_refresh()
        self._schedule_midnight_refresh()

    # ---------- Yardımcılar ----------
    def _tr(self, key: str, default: str | None = None, **kwargs):
        return tr(key, default=default, **kwargs)

    def _safe_after(self, callback, delay=0):
        if not callable(callback):
            return None
        try:
            if not self.winfo_exists():
                return None
        except Exception:
            return None

        if threading.current_thread() is threading.main_thread():
            try:
                return self.after(delay, callback)
            except Exception:
                return None

        if delay and delay > 0:
            self._ui_queue.put(lambda cb=callback, d=delay: self._safe_after(cb, d))
        else:
            self._ui_queue.put(callback)
        return None

    def _drain_ui_queue(self):
        self._ui_drain_job = None
        try:
            if not self.winfo_exists():
                return
        except Exception:
            return

        while True:
            try:
                callback = self._ui_queue.get_nowait()
            except queue.Empty:
                break
            try:
                callback()
            except Exception:
                logger.exception("CNC formu UI callback hatası")

        try:
            self._ui_drain_job = self.after(50, self._drain_ui_queue)
        except Exception:
            self._ui_drain_job = None

    # ---------- DÜZELTİLMİŞ TARİH FONKSİYONLARI ----------
    def _sql_trim_text(self, expr: str) -> str:
        return f"NULLIF(LTRIM(RTRIM(CAST({expr} AS NVARCHAR(255)))), '')"

    def _sql_safe_datetime(self, expr: str) -> str:
        raw = self._sql_trim_text(expr)
        return f"""
            COALESCE(
                TRY_CONVERT(DATETIME, {raw}, 104),
                TRY_CONVERT(DATETIME, {raw}, 120),
                TRY_CONVERT(DATETIME, {raw}, 121),
                TRY_CONVERT(DATETIME, {raw}, 126),
                TRY_CONVERT(DATETIME, {raw})
            )
        """

    def _sql_nullify_fake_date(self, expr: str) -> str:
        return f"""
            CASE
                WHEN {expr} IS NULL THEN NULL
                WHEN TRY_CONVERT(DATE, {expr}) = '1900-01-01' THEN NULL
                WHEN {expr} < '1900-01-02' THEN NULL
                ELSE {expr}
            END
        """

    def _sql_stage_datetime_expr(self, dt_col: str, text_col: str | None = None, alias: str = "") -> str:
        alias = (alias or "").strip()
        prefix = f"{alias}." if alias else ""
        exprs = [f"{prefix}{dt_col}"]
        if text_col:
            exprs.append(self._sql_safe_datetime(f"{prefix}{text_col}"))
        return self._sql_nullify_fake_date(f"COALESCE({', '.join(exprs)})")

    def _sql_effective_onay_datetime(self, alias: str = "") -> str:
        alias = (alias or "").strip()
        prefix = f"{alias}." if alias else ""
        onay_text = self._sql_trim_text(f"{prefix}ONAY")
        sip_tarih = self._sql_nullify_fake_date(
            f"COALESCE({prefix}SIPARISTARIHI_Tarih, {self._sql_safe_datetime(f'{prefix}SIPARISTARIHI')})"
        )
        onay_tarih = self._sql_nullify_fake_date(
            f"COALESCE({prefix}ONAY_DT, {self._sql_safe_datetime(f'{prefix}ONAYTARIHI')})"
        )
        return f"""
            COALESCE(
                {onay_tarih},
                CASE
                    WHEN UPPER(COALESCE({onay_text}, '')) IN ('ONAYLANDI', 'TAMAM', 'ONAY', '1', 'EVET')
                    THEN {sip_tarih}
                END
            )
        """

    def _sql_detail_totals_subquery(self) -> str:
        return f"""
            SELECT SIPARISNO,
                   SUM(ISNULL(M2, 0)) AS TM2,
                   SUM(ISNULL(ADET, 0)) AS TADET
            FROM SIPAYRINTI WITH (NOLOCK)
            WHERE TRY_CAST(SIPARISNO AS INT) > {SIP_MIN}
            GROUP BY SIPARISNO
        """

    def _sql_order_total_m2_expr(self, order_alias: str = "s", detail_alias: str = "sd") -> str:
        order_prefix = f"{order_alias}." if order_alias else ""
        detail_prefix = f"{detail_alias}." if detail_alias else ""
        return f"""
            COALESCE(
                NULLIF(TRY_CONVERT(DECIMAL(18,4), {detail_prefix}TM2), 0),
                NULLIF(TRY_CONVERT(DECIMAL(18,4), {order_prefix}TOPLAMM2), 0),
                NULLIF(TRY_CONVERT(DECIMAL(18,4), {order_prefix}M2), 0),
                0
            )
        """

    def _sql_order_total_adet_expr(self, order_alias: str = "s", detail_alias: str = "sd") -> str:
        order_prefix = f"{order_alias}." if order_alias else ""
        detail_prefix = f"{detail_alias}." if detail_alias else ""
        return f"""
            COALESCE(
                NULLIF(TRY_CONVERT(INT, {detail_prefix}TADET), 0),
                NULLIF(TRY_CONVERT(INT, {order_prefix}KAPAKADET), 0),
                NULLIF(TRY_CONVERT(INT, {order_prefix}ADET), 0),
                0
            )
        """

    def _parse_tr_float(self, value, default=0.0):
        try:
            text = str(value or "").strip()
            text = re.sub(r"[^0-9,.\-]", "", text)
            if "," in text:
                text = text.replace(".", "").replace(",", ".")
            return float(text) if text else default
        except Exception:
            return default

    def _parse_tr_int(self, value, default=0):
        try:
            return int(round(self._parse_tr_float(value, float(default))))
        except Exception:
            return default

    def _normalize_sipno(self, value) -> str:
        """Treeview iid/barcode/text içinden gerçek sipariş numarasını çıkarır."""
        text = str(value or "").strip()
        if not text:
            return ""
        match = re.search(r"(\d{4,})", text)
        return match.group(1) if match else text

    def _selected_sipno(self) -> str:
        try:
            sel = self.tree.selection()
            if not sel:
                return ""
            item_id = sel[0]
            vals = self.tree.item(item_id, "values")
            if vals:
                return self._normalize_sipno(vals[0])
            return self._normalize_sipno(item_id)
        except Exception:
            return ""

    def _set_cnc_stats(self, pending_m2=None, today_m2=None, today_adet=None):
        if pending_m2 is not None:
            self.lbl_bekleyen_m2.config(text=f"{max(0.0, pending_m2):.2f} m²".replace(".", ","))
        if today_m2 is not None:
            self.lbl_bugun_m2.config(text=f"{max(0.0, today_m2):.2f} m²".replace(".", ","))
        if today_adet is not None:
            today_adet = max(0, int(today_adet))
            self.lbl_bugun_adet.config(text=str(today_adet))
        try:
            bm2 = self._parse_tr_float(self.lbl_bugun_m2.cget("text"))
            badet = self._parse_tr_int(self.lbl_bugun_adet.cget("text"))
            self.lbl_bugun_ratio.config(text=f"{badet / bm2:.1f}" if bm2 > 0 else "—")
        except Exception:
            pass

    def _bump_stats_after_local_cut(self, cut_m2: float, cut_adet: int):
        if cut_m2 <= 0 and cut_adet <= 0:
            return
        pending_m2 = self._parse_tr_float(self.lbl_bekleyen_m2.cget("text")) - cut_m2
        today_m2 = self._parse_tr_float(self.lbl_bugun_m2.cget("text")) + cut_m2
        today_adet = self._parse_tr_int(self.lbl_bugun_adet.cget("text")) + cut_adet
        self._set_cnc_stats(pending_m2=pending_m2, today_m2=today_m2, today_adet=today_adet)

    # ---------- UI KURULUMU (ORİJİNAL, TAM) ----------
    def _build_ui(self):
        self.pack(fill="both", expand=True)

        hdr = tk.Frame(self, bg="#1a252f", height=112)
        hdr.pack(fill="x")
        hdr.pack_propagate(False)

        sol = tk.Frame(hdr, bg="#1a252f")
        sol.pack(side="left", anchor="nw", padx=(10, 0), pady=(4, 6))

        logo_col = tk.Frame(sol, bg="#1a252f")
        logo_col.pack(side="left", anchor="n", padx=(0, 12))

        self._logo_img = None
        for _lp in [
            str(Path(__file__).parent.parent / "assets" / "modeks_logo.png"),
            str(Path(__file__).parent.parent / "assets" / "logo.png"),
            r"C:\MDSABLON_BG\LOGO\logo.png",
            r"C:\MDSABLON_BG\LOGO\logo.jpg",
            r"C:\MDSABLON_BG\LOGO\LOGO.png",
            str(Path(__file__).parent.parent / "modeks_logo.png"),
            str(Path(__file__).parent / "assets" / "logo.png"),
            str(Path(__file__).parent / "modeks_logo.png"),
            str(Path(__file__).parent / "logo.png"),
        ]:
            if os.path.isfile(_lp):
                try:
                    if PIL_AVAILABLE:
                        _i = Image.open(_lp)
                        _h = 52; _w = int(_i.width * _h / _i.height)
                        self._logo_img = ImageTk.PhotoImage(_i.resize((_w, _h), Image.LANCZOS))
                    else:
                        self._logo_img = tk.PhotoImage(file=_lp)
                    tk.Label(logo_col, image=self._logo_img, bg="#1a252f", bd=0).pack(anchor="w")
                    break
                except Exception:
                    pass
        if not self._logo_img:
            tk.Label(logo_col, text="MODEKS",
                     font=("Segoe UI", 15, "bold"), fg="#3498db", bg="#1a252f").pack(anchor="w")

        title_col = tk.Frame(sol, bg="#1a252f")
        title_col.pack(side="left", anchor="n", pady=(6, 0))
        tk.Label(title_col, text=self._tr("cnc.title", default="CNC KESİLECEK"),
                 font=("Segoe UI", 16, "bold"), fg="#2ecc71", bg="#1a252f", anchor="w").pack(anchor="w")
        tk.Label(title_col, text=self._tr("cnc.subtitle", default="Kesim Takip | CNC Operatörü"),
                 font=("Segoe UI", 8), fg="#95a5a6", bg="#1a252f", anchor="w").pack(anchor="w")
        self._greeting_lbl = tk.Label(
            title_col,
            text=personal_greeting(self.ad_soyad or self.kullanici or "CNC Operatör"),
            font=("Segoe UI", 14, "bold"),
            fg="#60a5fa",
            bg="#1a252f",
            anchor="w",
        )
        self._greeting_lbl.pack(anchor="w", pady=(3, 0))

        center_col = tk.Frame(hdr, bg="#1a252f")
        center_col.pack(side="left", expand=True, fill="both", pady=(10, 4))
        self.lbl_header_date = tk.Label(
            center_col,
            text="",
            font=("Segoe UI", 25, "bold"),
            fg="white",
            bg="#1a252f",
            anchor="center",
            justify="center",
        )
        self.lbl_header_date.pack(anchor="center")
        self.lbl_header_time = tk.Label(
            center_col,
            text="",
            font=("Segoe UI", 25, "bold"),
            fg="white",
            bg="#1a252f",
            anchor="center",
            justify="center",
        )
        self.lbl_header_time.pack(anchor="center")

        sag = tk.Frame(hdr, bg="#1a252f")
        sag.pack(side="right", anchor="ne", padx=(0, 12), pady=(4, 6), fill="y")

        top_row = tk.Frame(sag, bg="#1a252f")
        top_row.pack(anchor="e")

        status_host = tk.Frame(top_row, bg="#1a252f")
        status_host.pack(side="left", padx=(0, 12))

        av_frame = tk.Frame(top_row, bg="#1a252f")
        av_frame.pack(side="left", fill="y", padx=(0, 10))

        self._av_lbl = tk.Label(av_frame, width=88, height=88, bg="#2c3e50",
                                 cursor="hand2", relief="flat")
        self._av_lbl.pack(anchor="center", pady=(4, 2))

        self._av_name_lbl = tk.Label(av_frame,
                                      text=(self.ad_soyad or self.kullanici or "CNC"),
                                      font=("Segoe UI", 8, "bold"), fg="white", bg="#1a252f",
                                      wraplength=100, justify="right")
        self._av_name_lbl.pack(anchor="e", pady=(2, 0))

        self._av_role_lbl = tk.Label(av_frame,
                                      text=(self.rol or "cnc").upper(),
                                      font=("Segoe UI", 7), fg="#60a5fa", bg="#1a252f",
                                      justify="right")
        self._av_role_lbl.pack(anchor="e", pady=(1, 0))

        for ev in ("<Button-1>", "<Button-3>"):
            self._av_lbl.bind(ev, lambda e: self._avatar_menu(e))
        self._av_lbl.bind("<Enter>", lambda e: self._av_lbl.config(relief="groove"))
        self._av_lbl.bind("<Leave>", lambda e: self._av_lbl.config(relief="flat"))

        try:
            self._draw_placeholder()
        except Exception:
            self._av_lbl.config(text="??", font=("Segoe UI", 14, "bold"), fg="#7f8c8d")

        top_row.after(150, lambda: self._load_avatar_from_db()
                  if hasattr(self, "_load_avatar_from_db") else None)

        if self.on_logout:
            tk.Button(top_row, text=self._tr("cnc.close", default="✖  Kapat"),
                      font=("Segoe UI", 9, "bold"),
                      bg="#c0392b", fg="white",
                      activebackground="#922b21",
                      relief="flat", padx=14, pady=5,
                      cursor="hand2",
                      command=self._logout).pack(side="left", anchor="e", pady=(4, 4))

        if self.host_app is not None:
            status_row = tk.Frame(status_host, bg="#1a252f")
            status_row.pack(anchor="e", pady=(10, 0))
            self.lbl_status_firebird_header = tk.Label(
                status_row,
                text="FB: ...",
                font=("Segoe UI", 9, "bold"),
                fg="#d29922",
                bg="#1a252f",
            )
            self.lbl_status_firebird_header.pack(side="left", padx=(0, 8))
            self.lbl_status_sql_header = tk.Label(
                status_row,
                text="SQL: ...",
                font=("Segoe UI", 9, "bold"),
                fg="#d29922",
                bg="#1a252f",
            )
            self.lbl_status_sql_header.pack(side="left")
            bind_operator_status_labels(
                self.host_app,
                sql_label=self.lbl_status_sql_header,
                firebird_label=self.lbl_status_firebird_header,
            )

        self._update_header_clock()

        tk.Frame(self, bg="#3498db", height=2).pack(fill="x")

        # Durum Ozet Paneli
        self._build_stat_bar()

    def _build_stat_bar(self):
        stat_bar = tk.Frame(self, bg="#0f1f2e")
        stat_bar.pack(fill="x", padx=10, pady=(6, 0))

        def _sbox(parent, label, init, fg, padx=8):
            box = tk.Frame(parent, bg="#0f1f2e", padx=14, pady=8)
            box.pack(side="left", padx=padx)
            tk.Label(box, text=label, font=("Segoe UI", 8),
                     fg="#7f8c8d", bg="#0f1f2e").pack()
            lbl = tk.Label(box, text=init,
                           font=("Segoe UI", 14, "bold"), fg=fg, bg="#0f1f2e")
            lbl.pack()
            return lbl

        self.lbl_bekleyen_m2 = _sbox(stat_bar, self._tr("cnc.stat.pending", default="CNC KESİLECEK"), "0 m²", "#f39c12")
        self.lbl_bugun_m2    = _sbox(stat_bar, self._tr("cnc.stat.today", default="BUGÜN KESİLEN"), "0 m²", "#2ecc71")
        self.lbl_bugun_adet  = _sbox(stat_bar, self._tr("cnc.stat.today_qty", default="BUGÜN KESİLEN ADET"), "0", "#2ecc71")
        self.lbl_bugun_ratio = _sbox(stat_bar, self._tr("cnc.stat.ratio", default="KAPAK / m²"), "—", "#2ecc71")

        son_fr = tk.Frame(stat_bar, bg="#0f1f2e", padx=14, pady=8)
        son_fr.pack(side="right", padx=8)
        tk.Label(son_fr, text=self._tr("cnc.last_scanned", default="SON OKUTULAN"),
                 font=("Segoe UI", 8), fg="#7f8c8d", bg="#0f1f2e").pack(anchor="e")
        self.lbl_son_okutulan = tk.Label(son_fr, text="—",
                                         font=("Segoe UI", 14, "bold"),
                                         fg="#3498db", bg="#0f1f2e")
        self.lbl_son_okutulan.pack(anchor="e")

        self.lbl_yaklasan = tk.Label(
            self,
            text="",
            font=("Segoe UI", 9, "bold"),
            bg="#c0392b",
            fg="white",
            anchor="w",
            padx=10
        )
        self.lbl_acil = tk.Label(
            self,
            text="",
            font=("Segoe UI", 10, "bold"),
            bg="#1a0000",
            fg="#ff4444",
            anchor="w",
            padx=10,
            pady=3
        )

        self._build_ticker()

        scan = tk.Frame(self, bg="#ecf0f1", pady=7)
        scan.pack(fill="x", padx=10, pady=(8, 0))

        tk.Label(
            scan,
            text=self._tr("cnc.scan_label", default="📷  Barkod / Sipariş No:"),
            font=("Segoe UI", 12, "bold"),
            bg="#ecf0f1"
        ).pack(side="left", padx=(14, 8))

        self.ent_barkod = tk.Entry(
            scan,
            font=("Courier New", 16, "bold"),
            width=18,
            relief="solid",
            bd=2
        )
        self.ent_barkod.pack(side="left", padx=(0, 8))
        self.ent_barkod.bind("<Return>",   self._on_scan)
        self.ent_barkod.bind("<KeyPress>",  self._on_barkod_keypress)
        self.ent_barkod.bind("<KeyRelease>", self._on_barkod_key)
        self.ent_barkod.focus_set()

        primary_frame = tk.Frame(scan, bg="#ecf0f1")
        primary_frame.pack(side="left", padx=(0, 12))

        tk.Button(
            primary_frame,
            text=self._tr("cnc.complete", default="✅ KESİM TAMAMLANDI"),
            font=("Segoe UI", 11, "bold"),
            bg="#27ae60",
            fg="white",
            relief="flat",
            padx=16,
            pady=5,
            cursor="hand2",
            command=self._on_scan
        ).pack(side="left", padx=(0, 6))

        tk.Button(
            primary_frame,
            text=self._tr("cnc.cancel", default="❌ KESİM İPTAL"),
            font=("Segoe UI", 11, "bold"),
            bg="#e74c3c",
            fg="white",
            relief="flat",
            padx=12,
            pady=5,
            cursor="hand2",
            command=self._kesim_iptal
        ).pack(side="left", padx=(0, 6))

        self.lbl_msg = tk.Label(
            scan,
            text="",
            font=("Segoe UI", 10, "bold"),
            bg="#ecf0f1"
        )
        self.lbl_msg.pack(side="left", padx=8)

        secondary_frame = tk.Frame(scan, bg="#ecf0f1")
        secondary_frame.pack(side="right", padx=(0, 4))

        tk.Button(
            secondary_frame,
            text=self._tr("cnc.refresh", default="🔄 Yenile"),
            font=("Segoe UI", 9),
            bg="#3498db",
            fg="white",
            relief="flat",
            padx=10,
            pady=5,
            cursor="hand2",
            command=self._refresh
        ).pack(side="right", padx=(0, 4))

        tk.Button(
            secondary_frame,
            text=self._tr("cnc.csv", default="📄 CSV Oluştur"),
            font=("Segoe UI", 9),
            bg="#8e44ad",
            fg="white",
            relief="flat",
            padx=10,
            pady=5,
            cursor="hand2",
            command=self._csv_olustur_dialog
        ).pack(side="right", padx=(0, 4))

        self.lbl_son = tk.Label(
            self,
            text=self._tr("cnc.last_scanned_short", default="Son okutulan: —"),
            font=("Segoe UI", 9),
            bg="#2c3e50",
            fg="#bdc3c7",
            anchor="w",
            padx=14
        )
        self.lbl_son.pack(fill="x")

        tab_bar = tk.Frame(self, bg="#1a252f")
        tab_bar.pack(fill="x", padx=10, pady=(6, 0))

        self._tab_btns = []
        for i, (lbl, clr) in enumerate([
            (self._tr("cnc.tab.waiting", default="⚙  CNC — Kesim Bekleyen"), "#e67e22"),
            (self._tr("cnc.tab.done", default="✅ Bugün Kesim Kaydı"), "#27ae60"),
        ]):
            btn = tk.Button(
                tab_bar,
                text=lbl,
                font=("Segoe UI", 10, "bold"),
                bg=clr if i == 0 else "#2c3e50",
                fg="white",
                relief="flat",
                padx=14,
                pady=6,
                cursor="hand2",
                command=lambda idx=i: self._switch_tab(idx)
            )
            btn.pack(side="left", padx=(0, 4))
            self._tab_btns.append((btn, clr))

        self.list_frame = tk.Frame(self, bg="#ecf0f1")
        self.list_frame.pack(fill="both", expand=True, padx=10, pady=(4, 4))

        self._build_cnc_tree()
        self._build_done_tree()
        self._switch_tab(0)

        sb = tk.Frame(self, bg="#2c3e50", height=28)
        sb.pack(fill="x")
        sb.pack_propagate(False)
        self.lbl_status = tk.Label(
            sb,
            text=self._tr("cnc.status.ready", default="Hazır"),
            font=("Segoe UI", 9),
            fg="#bdc3c7",
            bg="#2c3e50",
            anchor="w"
        )
        self.lbl_status.pack(side="left", padx=12)

    def _build_ticker(self):
        self._ticker_frame = tk.Frame(self, bg="#1a0a00", height=36)
        self._ticker_frame.pack(fill="x", padx=0, pady=(0, 0))
        self._ticker_frame.pack_propagate(False)

        tk.Label(self._ticker_frame, text="!",
                 font=("Segoe UI", 16, "bold"),
                 fg="#f1c40f", bg="#1a0a00", width=2
                 ).pack(side="left", padx=(8, 0))

        self._ticker_canvas = tk.Canvas(self._ticker_frame,
                                        bg="#1a0a00", bd=0,
                                        highlightthickness=0,
                                        height=36)
        self._ticker_canvas.pack(side="left", fill="both", expand=True)

        self._ticker_text = self._tr("cnc.ticker_default", default="CNC KESİM İŞLEMLERİ İÇİN BARKOD OKUTUNUZ.")
        self._ticker_pos = 1500
        self._ticker_speed = 1
        self._ticker_running = False

        self._ticker_label = self._ticker_canvas.create_text(
            1500, 18, text=self._ticker_text, fill="#f1c40f",
            font=("Segoe UI", 11, "bold"), anchor="w"
        )

        self.after(200, lambda: self._start_ticker_internal([self._tr("cnc.ticker_default", default="CNC KESİM İŞLEMLERİ İÇİN BARKOD OKUTUNUZ.")]))

    def _start_ticker_internal(self, messages):
        try:
            if not hasattr(self, '_ticker_canvas'):
                return
            if not self._ticker_canvas.winfo_exists():
                return

            if not messages:
                messages = [self._tr("cnc.ticker_default", default="CNC KESİM İŞLEMLERİ İÇİN BARKOD OKUTUNUZ.")]

            full_text = "   |   ".join(messages)
            self._ticker_text = full_text + "     " + full_text

            self._ticker_canvas.delete("all")
            self._ticker_label = self._ticker_canvas.create_text(
                1500, 18, text=self._ticker_text, fill="#f1c40f",
                font=("Segoe UI", 11, "bold"), anchor="w"
            )

            self._ticker_pos = 1500
            self._ticker_running = True
            self._animate_ticker()
        except Exception:
            pass

    def _start_ticker(self, messages):
        self.after(10, lambda: self._start_ticker_internal(messages))

    def _animate_ticker(self):
        if not self._ticker_running:
            return

        try:
            if not hasattr(self, '_ticker_canvas'):
                return
            if not self._ticker_canvas.winfo_exists():
                return

            self._ticker_pos -= self._ticker_speed
            text_width = len(self._ticker_text) * 7

            if self._ticker_pos < -text_width:
                self._ticker_pos = 1500

            self._ticker_canvas.delete("all")
            self._ticker_label = self._ticker_canvas.create_text(
                self._ticker_pos, 18, text=self._ticker_text, fill="#f1c40f",
                font=("Segoe UI", 11, "bold"), anchor="w"
            )

            if hasattr(self, '_blink_on') and self._blink_on:
                self._ticker_canvas.config(bg="#2a0a00")
            else:
                self._ticker_canvas.config(bg="#1a0a00")

            self.after(45, self._animate_ticker)
        except Exception:
            pass

    def _stop_ticker(self):
        self._ticker_running = False

    def _start_blink(self):
        if getattr(self, "_blink_job", None):
            return

        def _tick():
            try:
                if not self.winfo_exists():
                    self._blink_job = None
                    return
                self._blink_on = not getattr(self, "_blink_on", True)
                if hasattr(self, "lbl_acil") and self.lbl_acil.winfo_exists():
                    self.lbl_acil.config(bg="#1a0000" if self._blink_on else "#4a0000")
                if hasattr(self, "_ticker_canvas") and self._ticker_canvas.winfo_exists():
                    self._ticker_canvas.config(bg="#2a0a00" if self._blink_on else "#1a0a00")
                self._blink_job = self.after(450, _tick)
            except Exception:
                self._blink_job = None

        self._blink_on = True
        self._blink_job = self.after(1, _tick)

    def _stop_blink(self):
        job = getattr(self, "_blink_job", None)
        if job:
            try:
                self.after_cancel(job)
            except Exception:
                pass
        self._blink_job = None
        self._blink_on = True
        try:
            if hasattr(self, "lbl_acil") and self.lbl_acil.winfo_exists():
                self.lbl_acil.config(bg="#1a0000")
            if hasattr(self, "_ticker_canvas") and self._ticker_canvas.winfo_exists():
                self._ticker_canvas.config(bg="#1a0a00")
        except Exception:
            pass

    def _update_ticker_messages(self, messages):
        if not messages:
            messages = [self._tr("cnc.ticker_default", default="CNC KESİM İŞLEMLERİ İÇİN BARKOD OKUTUNUZ.")]
        self._start_ticker(messages)

    def _load_ticker_messages(self, cnc_rows, today):
        mesajlar = []

        def _chk_acil_str(s):
            if not s:
                return False
            sl = str(s).lower().strip().replace("ı", "i").replace("ş", "s")
            return any(k in sl for k in _ACIL_KEYS)

        for r in cnc_rows:
            sipno, model, musteri, renk, renk2, turu, sip_t, tes_t, m2, adet, onay, onay_t = r
            if not tes_t:
                continue

            tes_date = tes_t.date() if isinstance(tes_t, datetime) else tes_t
            kalan = (tes_date - today).days

            if kalan < 0:
                mesajlar.append(f"#{sipno} -> {-kalan} gun GECIKTI")
            elif kalan <= YAKLASAN_GUN:
                if _chk_acil_str(turu) or _chk_acil_str(renk2):
                    mesajlar.append(f"#{sipno} -> {kalan} gun KALDI (ACIL)")

        if not mesajlar:
            mesajlar = [self._tr("cnc.ticker_default", default="CNC KESİM İŞLEMLERİ İÇİN BARKOD OKUTUNUZ.")]

        self._update_ticker_messages(mesajlar)

    # ---------- CNC AĞACI (kısaltılmış) ----------
    def _build_cnc_tree(self):
        self.cnc_frame = tk.Frame(self.list_frame, bg="#ecf0f1")
        tk.Label(
            self.cnc_frame,
            text="ONAYLANMIŞ — KESİM BEKLEYEN  │  Teslim öncelikli + aynı renk gruplanmış",
            font=("Segoe UI", 10, "bold"),
            bg="#ecf0f1",
            anchor="w"
        ).pack(fill="x", pady=(0, 3))

        cols = ("sipno", "model", "musteri", "renk", "renk2",
                "sip_tar", "teslim_tar", "onay", "onay_tar", "m2", "adet", "durum")

        col_defs = [
            ("sipno", "Sipariş No", 90),
            ("model", "Model", 110),
            ("musteri", "Müşteri", 175),
            ("renk", "Renk", 145),
            ("renk2", "Renk 2", 110),
            ("sip_tar", "Sipariş tarihi", 150),
            ("teslim_tar", "Olası teslim tarihi", 170),
            ("onay", "Onay", 95),
            ("onay_tar", "Onay Tarihi", 135),
            ("m2", "Metre kare", 90),
            ("adet", "Kapak", 65),
            ("durum", "Durum", 155),
        ]

        self._tree_cols = [c[0] for c in col_defs]
        self._tree_base_widths = {c[0]: c[2] for c in col_defs}
        self._tree_base_total_width = sum(c[2] for c in col_defs)
        self._all_rows_data = []
        self._sipno_tree_items = {}

        # -- Sütun filtre entry'leri --
        filter_canvas = tk.Canvas(self.cnc_frame, bg="#ecf0f1", height=28, highlightthickness=0, bd=0)
        filter_canvas.pack(fill="x", side="top")
        filter_inner = tk.Frame(filter_canvas, bg="#ecf0f1")
        filter_window = filter_canvas.create_window((0, 0), window=filter_inner, anchor="nw")

        self._filter_canvas = filter_canvas
        self._filter_inner = filter_inner
        self._filter_window = filter_window
        self._filter_holders = {}
        self._column_filter_vars = {}
        self._column_filter_entries = {}

        for col, txt, w in col_defs:
            holder = tk.Frame(filter_inner, bg="#ecf0f1", width=w, height=28,
                              highlightthickness=1, highlightbackground="#bdc3c7")
            holder.pack(side="left", fill="y")
            holder.pack_propagate(False)

            var = tk.StringVar()
            self._column_filter_vars[col] = var
            self._filter_holders[col] = holder

            ent = tk.Entry(
                holder, textvariable=var, font=("Segoe UI", 9),
                bg="white", fg="#2c3e50", relief="flat", justify="left", bd=0,
            )
            ent.pack(fill="both", expand=True, padx=1, pady=1)
            ent.bind("<KeyRelease>", self._filtrele)
            self._column_filter_entries[col] = ent

        filter_inner.update_idletasks()
        filter_canvas.configure(scrollregion=(0, 0, self._tree_base_total_width, 28))

        self._setup_cnc_tree_styles()
        self.tree = ttk.Treeview(self.cnc_frame, columns=cols, show="headings", style="CNC.Treeview")
        vsb = ttk.Scrollbar(self.cnc_frame, orient="vertical", command=self.tree.yview)
        hsb = ttk.Scrollbar(self.cnc_frame, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        vsb.pack(side="right", fill="y")
        hsb.pack(side="bottom", fill="x")
        self.tree.pack(fill="both", expand=True)

        for col, txt, w in col_defs:
            self.tree.heading(col, text=txt, command=lambda c=col: self._sort(self.tree, c))
            self.tree.column(col, width=w, anchor="center", stretch=False)

        # Scroll senkronizasyonu (tree ↔ filtre)
        def _xscroll(*args):
            try:
                self.tree.xview(*args)
            except Exception:
                pass
            try:
                filter_canvas.xview(*args)
            except Exception:
                pass

        def _on_tree_x(first, last):
            try:
                hsb.set(first, last)
            except Exception:
                pass
            try:
                filter_canvas.xview_moveto(first)
            except Exception:
                pass

        self.tree.configure(xscrollcommand=_on_tree_x)
        hsb.config(command=_xscroll)

        # Sütun genişliği değişince filtre entry'lerini güncelle
        def _sync_col_width(event=None):
            try:
                effective_widths = [self.tree.column(c, "width") for c in self._tree_cols]
                total_width = sum(effective_widths)
                for col, w in zip(self._tree_cols, effective_widths):
                    holder = self._filter_holders.get(col)
                    if holder and holder.winfo_exists():
                        holder.configure(width=w)
                try:
                    self._filter_inner.update_idletasks()
                except Exception:
                    pass
                try:
                    self._filter_canvas.itemconfigure(self._filter_window, width=total_width)
                except Exception:
                    pass
                try:
                    self._filter_canvas.configure(scrollregion=(0, 0, total_width, 28))
                except Exception:
                    pass
            except Exception:
                pass

        self.tree.bind("<Configure>", _sync_col_width)

        self.tree.tag_configure("cnc_even", background="#ffffff", foreground="#111827")
        self.tree.tag_configure("cnc_odd", background="#f1f5f9", foreground="#111827")
        self.tree.tag_configure("cnc_gecikti", background="#fde8e8", foreground="#922b21")
        self.tree.tag_configure("cnc_yaklasan", background="#fff3cd", foreground="#856404")
        self.tree.tag_configure("cnc_acil", background="#b71c1c", foreground="white")
        self.tree.tag_configure("cnc_bugun", background="#d5f5e3", foreground="#1a5e20")
        self.tree.bind("<Double-1>", self._on_dbl)

    def _setup_cnc_tree_styles(self):
        try:
            style = ttk.Style(self)
            try:
                style.theme_use("clam")
            except Exception:
                pass
            style.configure(
                "CNC.Treeview",
                background="#ffffff",
                foreground="#111827",
                fieldbackground="#ffffff",
                rowheight=26,
                font=("Segoe UI", 9),
                borderwidth=0,
            )
            style.configure(
                "CNC.Treeview.Heading",
                background="#1f2937",
                foreground="#38bdf8",
                font=("Segoe UI", 9, "bold"),
                relief="flat",
            )
            style.map(
                "CNC.Treeview",
                background=[("selected", "#0f6fa8")],
                foreground=[("selected", "#ffffff")],
            )
        except Exception:
            logger.debug("CNC tablo stili uygulanamadı", exc_info=True)

    def _build_done_tree(self):
        self.done_frame = tk.Frame(self.list_frame, bg="#ecf0f1")
        tk.Label(
            self.done_frame,
            text="BUGÜN CNC KESİM KAYDI",
            font=("Segoe UI", 10, "bold"),
            bg="#ecf0f1",
            anchor="w"
        ).pack(fill="x", pady=(0, 3))

        cols = ("sipno", "musteri", "renk", "model", "m2", "adet", "kesim_saat")
        self.done_tree = ttk.Treeview(self.done_frame, columns=cols, show="headings", style="CNC.Treeview")
        vsb3 = ttk.Scrollbar(self.done_frame, orient="vertical", command=self.done_tree.yview)
        self.done_tree.configure(yscrollcommand=vsb3.set)
        vsb3.pack(side="right", fill="y")
        self.done_tree.pack(fill="both", expand=True)

        for col, txt, w in [
            ("sipno", "Sipariş No", 90),
            ("musteri", "Müşteri", 200),
            ("renk", "Renk", 160),
            ("model", "Model", 120),
            ("m2", "m²", 80),
            ("adet", "Kapak", 80),
            ("kesim_saat", "Kesim Saati", 130),
        ]:
            self.done_tree.heading(col, text=txt, command=lambda c=col: self._sort(self.done_tree, c))
            self.done_tree.column(col, width=w, anchor="center")

    def _switch_tab(self, idx):
        self._active_tab = idx
        for f in (self.cnc_frame, self.done_frame):
            f.pack_forget()
        for i, (btn, clr) in enumerate(self._tab_btns):
            btn.config(bg=clr if i == idx else "#2c3e50")
        if idx == 0:
            self.cnc_frame.pack(fill="both", expand=True)
        else:
            self.done_frame.pack(fill="both", expand=True)

    # ---------- VERİ YÜKLEME (DÜZELTİLMİŞ) ----------
    def _get_cached_acil_turler(self, conn):
        cached = getattr(self, "_acil_turler_cache", None)
        if cached:
            return set(cached)
        acil_turler_db = {"acil", "speshno", "urgent", "express"}
        try:
            cur2 = conn.cursor()
            cur2.execute("""
                SELECT DISTINCT LOWER(LTRIM(RTRIM(SIPARISTURU)))
                FROM AYAR WITH (NOLOCK)
                WHERE SIPARISTURU IS NOT NULL
                  AND LTRIM(RTRIM(SIPARISTURU)) != ''
            """)
            all_types = [str(r[0]).strip() for r in cur2.fetchall() if r[0]]
            cur2.close()
            normalno_keys = ("normalno", "normal", "норм")
            for t in all_types:
                if not any(n in t for n in normalno_keys):
                    acil_turler_db.add(t)
        except Exception as _ae:
            logger.debug("AYAR acil tür çekme hatası: %s", _ae)
        self._acil_turler_cache = set(acil_turler_db)
        return set(acil_turler_db)

    def _load(self):
        with self._db_lock:
            try:
                conn = self.db.get_sql_conn()
                cur = conn.cursor()
                _set_cur_timeout(cur)
                try:
                    if hasattr(self.db, "configure_cursor_timeout"):
                        self.db.configure_cursor_timeout(cur)
                except Exception:
                    pass
                gun_baslangic, yarin_baslangic = self._current_day_window()
                onay_expr = self._sql_effective_onay_datetime("s")
                sip_expr = self._sql_stage_datetime_expr("SIPARISTARIHI_Tarih", "SIPARISTARIHI", "s")
                teslim_expr = self._sql_stage_datetime_expr("TESLIMTARIHI_Tarih", "TESLIMTARIHI", "s")
                kesim_expr = self._sql_stage_datetime_expr("KESIM_Tarih", "KESIM", "s")
                detay_toplamlari = self._sql_detail_totals_subquery()
                toplam_m2_expr = self._sql_order_total_m2_expr("s", "sd")
                toplam_adet_expr = self._sql_order_total_adet_expr("s", "sd")
                # Onay varlık kontrolü: ONAY_DT set OR ONAY text approved.
                # onay_expr datetime hesabından bağımsız — onay_dt/siparistarihi NULL
                # olan eski siparişlerde onay_expr NULL dönebilir ama onay gerçekten var.
                _onay_approved_texts = "N'ONAYLANDI', N'TAMAM', N'ONAY', N'1', N'EVET'"
                onay_var_expr = (
                    f"(s.ONAY_DT IS NOT NULL"
                    f" OR UPPER(NULLIF(LTRIM(RTRIM(CAST(s.ONAY AS NVARCHAR(50)))), '')) IN ({_onay_approved_texts}))"
                )
                # Kesim yapılmadı: hem datetime kolonu hem metin alanı boş/sahte
                kesim_yok_expr = (
                    f"({kesim_expr} IS NULL"
                    f" AND (s.KESIM IS NULL OR LTRIM(RTRIM(CAST(s.KESIM AS NVARCHAR(50)))) = ''))"
                )

                # CNC Bekleyen - KESIM_Tarih tamamen boş (sahte tarihler dahil)
                # NOT: MIN(...) OVER (PARTITION BY) window function kaldırıldı.
                # TEMPDB şişmesini önlemek için sıralama uygulama seviyesinde yapılıyor.
                cur.execute(f"""
                    SELECT s.SIPARISNO, s.MODEL, s.MUSTERI,
                           s.RENK, s.RENK2, s.SIPARISTURU,
                           {sip_expr} AS SIP_T,
                           {teslim_expr} AS TES_T,
                           {toplam_m2_expr} AS TM2,
                           {toplam_adet_expr} AS TADET,
                           s.ONAY,
                           {onay_expr} AS ONAY_T
                    FROM SIPARISLER s WITH (NOLOCK)
                    LEFT JOIN (
                        {detay_toplamlari}
                    ) sd ON sd.SIPARISNO = s.SIPARISNO
                    WHERE {kesim_yok_expr}
                      AND {onay_var_expr}
                      AND (s.IPTAL IS NULL OR LTRIM(RTRIM(CAST(s.IPTAL AS VARCHAR(20)))) = '')
                      AND TRY_CAST(s.SIPARISNO AS INT) > {SIP_MIN}
                    ORDER BY
                        s.RENK ASC,
                        {teslim_expr} ASC,
                        TRY_CAST(s.SIPARISNO AS INT) ASC
                """)
                cnc_rows = cur.fetchall()

                # Uygulama seviyesinde renk grubu önceliklendirme:
                # Her rengin en yakın teslim tarihine göre renk gruplarını sırala.
                _renk_min_teslim = {}
                for row in cnc_rows:
                    renk = row[3]
                    tes_t = row[7]
                    if renk not in _renk_min_teslim or (
                        tes_t is not None and (
                            _renk_min_teslim[renk] is None or tes_t < _renk_min_teslim[renk]
                        )
                    ):
                        _renk_min_teslim[renk] = tes_t

                def _teslim_sort_key(t):
                    return datetime.max if t is None else t

                cnc_rows = sorted(
                    cnc_rows,
                    key=lambda r: (
                        _teslim_sort_key(_renk_min_teslim.get(r[3])),
                        r[3] or "",
                        _teslim_sort_key(r[7]),
                        int(r[0]) if str(r[0]).isdigit() else 0,
                    ),
                )
                acil_turler_db = self._get_cached_acil_turler(conn)
                self._safe_after(
                    lambda c=cnc_rows, at=acil_turler_db: self._safe_upd(
                        c, [], [], (0, 0), 0, 0, 0, at, keep_loading=True
                    ),
                    0,
                )

                # Aşama takip
                cur.execute(f"""
                    SELECT s.SIPARISNO, s.MUSTERI, s.RENK, s.MODEL,
                           {toplam_m2_expr} AS TM2,
                           {toplam_adet_expr} AS TADET,
                           {kesim_expr} AS KESIM_T,
                           s.ETIKETTARIH_Tarih AS ETIKET_T,
                           s.MEMBRAN_Tarih AS MEMBRAN_T,
                           s.PAKETLEME_Tarih AS PAKET_T,
                           {teslim_expr} AS TES_T
                    FROM SIPARISLER s WITH (NOLOCK)
                    LEFT JOIN (
                        {detay_toplamlari}
                    ) sd ON sd.SIPARISNO = s.SIPARISNO
                    WHERE ({kesim_expr} IS NOT NULL
                           OR (s.KESIM IS NOT NULL AND LTRIM(RTRIM(CAST(s.KESIM AS NVARCHAR(50)))) <> ''))
                      AND s.SEVKTARIHI_Tarih IS NULL
                      AND (s.IPTAL IS NULL OR LTRIM(RTRIM(CAST(s.IPTAL AS VARCHAR(20)))) = '')
                      AND TRY_CAST(s.SIPARISNO AS INT) > {SIP_MIN}
                    ORDER BY {kesim_expr} DESC
                """)
                asama_rows = cur.fetchall()

                # Bugün kesilen
                cur.execute(f"""
                    SELECT s.SIPARISNO, s.MUSTERI, s.RENK, s.MODEL,
                           {toplam_m2_expr} AS TM2,
                           {toplam_adet_expr} AS TADET,
                           {kesim_expr} AS KESIM_T
                    FROM SIPARISLER s WITH (NOLOCK)
                    LEFT JOIN (
                        {detay_toplamlari}
                    ) sd ON sd.SIPARISNO = s.SIPARISNO
                    WHERE {kesim_expr} >= ? AND {kesim_expr} < ?
                      AND TRY_CAST(s.SIPARISNO AS INT) > {SIP_MIN}
                    ORDER BY {kesim_expr} DESC
                """, (gun_baslangic, yarin_baslangic))
                done_rows = cur.fetchall()

                # İstatistik
                cur.execute(f"""
                    SELECT ISNULL(SUM({toplam_m2_expr}),0), ISNULL(SUM({toplam_adet_expr}),0)
                    FROM SIPARISLER s WITH (NOLOCK)
                    LEFT JOIN (
                        {detay_toplamlari}
                    ) sd ON sd.SIPARISNO = s.SIPARISNO
                    WHERE {kesim_expr} >= ? AND {kesim_expr} < ?
                      AND TRY_CAST(s.SIPARISNO AS INT) > {SIP_MIN}
                """, (gun_baslangic, yarin_baslangic))
                bugun_stat = cur.fetchone()

                etiket_bekl = sum(1 for r in asama_rows if r[7] is None)
                membran_bekl = sum(1 for r in asama_rows if r[7] is not None and r[8] is None)
                paket_bekl = sum(1 for r in asama_rows if r[8] is not None and r[9] is None)

                cur.close()

                self._safe_after(
                    lambda c=cnc_rows, a=asama_rows, d=done_rows,
                           b=bugun_stat,
                           eb=etiket_bekl, mb=membran_bekl, pb=paket_bekl,
                           at=acil_turler_db: self._safe_upd(c, a, d, b, eb, mb, pb, at, keep_loading=False),
                    0,
                )
            except Exception as e:
                logger.exception("CNC yükleme hatası")
                msg = str(e)
                self._safe_after(lambda m=msg: (
                    self.lbl_status.config(text=f"❌ {m}", fg="#e74c3c")
                    if self.winfo_exists() else None
                ))
            finally:
                self._loading = False

    def _safe_upd(self, cnc_rows, asama_rows, done_rows, bugun_stat,
                  etiket_bekl, membran_bekl, paket_bekl, acil_turler=None, keep_loading=False):
        try:
            if not self.winfo_exists():
                return
        except Exception:
            return

        today = date.today()

        self.tree.delete(*self.tree.get_children())
        yaklasan_list = []
        meta_liste = []
        self._all_rows_data = []
        self._sipno_tree_items = {}

        def _chk_acil(s):
            if not s:
                return False
            sl = str(s).lower().strip().replace("ı", "i").replace("ş", "s")
            if acil_turler:
                if sl in acil_turler:
                    return True
                if any(sl in t or t in sl for t in acil_turler):
                    return True
            return any(k in sl for k in _ACIL_KEYS)

        def _renk_key(row):
            sipno, _model, _musteri, renk, renk2, _turu, *_rest = row
            return renk_grup_anahtari(renk, renk2, fallback=f"SIP-{sipno}")

        def _is_row_acil(row):
            return _chk_acil(row[5]) or _chk_acil(row[4])

        def _row_tiebreaker(row):
            try:
                return int(str(row[0]).strip())
            except Exception:
                return 999999999

        cnc_sirali, renk_grup = sort_rows_by_color_delivery_group(
            cnc_rows,
            color_key_getter=_renk_key,
            delivery_getter=lambda row: row[7],
            urgent_getter=_is_row_acil,
            row_tiebreaker_getter=_row_tiebreaker,
        )

        for row_index, r in enumerate(cnc_sirali):
            sipno, model, musteri, renk, renk2, turu, sip_t, tes_t, m2, adet, onay, onay_t = r
            sipno_str = str(sipno)

            durum, durum_tag = _hesapla_durum(tes_t, today)
            if tes_t:
                tes_date = tes_t.date() if isinstance(tes_t, datetime) else tes_t
                kalan = (tes_date - today).days
                if kalan <= YAKLASAN_GUN:
                    yaklasan_list.append(f"#{sipno_str} {str(musteri or '')[:20]} — {kalan} gün")

            acil_row = _chk_acil(turu) or _chk_acil(renk2)
            if acil_row:
                tag = "cnc_acil"
            elif durum_tag == "gecikti":
                tag = "cnc_gecikti"
            elif durum_tag == "yaklasan":
                tag = "cnc_yaklasan"
            elif durum_tag == "bugun":
                tag = "cnc_bugun"
            else:
                tag = "cnc_even" if row_index % 2 == 0 else "cnc_odd"

            renk2_goster = (renk2 or "").strip() or (turu or "").strip()
            values = (
                sipno_str, model or "", musteri or "", renk or "", renk2_goster,
                _fmt_date(sip_t), _fmt_date_only(tes_t),
                str(onay or "").strip(), _fmt_date_only(onay_t),
                f"{float(m2 or 0):.2f}", int(adet or 0), durum,
            )
            safe_values = tuple("" if v is None else str(v) for v in values)
            item_id = f"cnc_{sipno_str}"
            if self.tree.exists(item_id):
                item_id = f"{item_id}_{row_index}"
            self.tree.insert("", "end", iid=item_id, tags=(tag,), values=safe_values)
            self._sipno_tree_items[sipno_str] = item_id
            self._all_rows_data.append((safe_values, (tag,)))
            meta_liste.append({
                "sipno": sipno_str,
                "musteri": musteri or "",
                "renk2": renk2 or "",
                "siparisturu": turu or "",
                "tes_t": tes_t,
            })

        # Aşama Takip önbelleği
        self._asama_rows_cache = []
        for r in asama_rows:
            sipno, musteri, renk, model, m2, adet, kesim_t, etiket_t, membran_t, paket_t, tes_t = r

            if paket_t:
                asama_lbl = "📦 TESLİME HAZIR"
                asama_tag = "hazir"
            elif membran_t:
                asama_lbl = "📦 Paket Bekliyor"
                asama_tag = "paket"
            elif etiket_t:
                asama_lbl = "🟣 Membran Bekliyor"
                asama_tag = "membran"
            else:
                asama_lbl = "🏷 Etiket/Palet Bekliyor"
                asama_tag = "etiket"

            durum, durum_tag = _hesapla_durum(tes_t, today)
            if durum_tag == "gecikti":
                asama_tag = "gecikti"

            row_vals = (
                str(sipno), musteri or "", renk or "", model or "",
                f"{float(m2 or 0):.2f}", int(adet or 0),
                _fmt_saat(kesim_t),
                _fmt_saat(etiket_t),
                _fmt_saat(membran_t),
                _fmt_saat(paket_t),
                asama_lbl,
                durum,
            )
            self._asama_rows_cache.append((row_vals, asama_tag))

        # Bugün kesilen verisi ikinci sorgu grubunda gelir. Ara yüklemede
        # tabloyu/metrikleri sıfırlamak ekranda kısa süreli yanlış 0 gösterir.
        if not keep_loading:
            self.done_tree.delete(*self.done_tree.get_children())
            for sipno, musteri, renk, model, gm2, gadet, kt in done_rows:
                self.done_tree.insert("", "end", values=(
                    str(sipno), musteri or "", renk or "", model or "",
                    f"{float(gm2 or 0):.2f}", int(gadet or 0),
                    fmt_date(kt)
                ))

        bekleyen_m2 = sum(float(r[8] or 0) for r in cnc_rows)
        self._set_cnc_stats(pending_m2=bekleyen_m2)
        if not keep_loading:
            bm2 = sum(float(gm2 or 0) for _, _, _, _, gm2, _, _ in done_rows)
            badet = sum(int(gadet or 0) for _, _, _, _, _, gadet, _ in done_rows)
            self._set_cnc_stats(today_m2=bm2, today_adet=badet)

        acil_list, yaklasan_shared = uyari_metinleri(meta_liste)
        tum_acil = acil_list + yaklasan_shared
        if tum_acil:
            self.lbl_acil.config(text="  |  ".join(tum_acil), bg="#1a0000", fg="#ff4444")
            self.lbl_acil.pack(fill="x", padx=10, pady=(2, 0))
            self._start_blink()
        else:
            self._stop_blink()
            self.lbl_acil.pack_forget()

        self._load_ticker_messages(cnc_rows, today)

        if yaklasan_list:
            txt = f"⚠  TESLİM TARİHİ YAKLAŞANLAR ({YAKLASAN_GUN} GÜN ≤):  " + "   |   ".join(yaklasan_list[:6])
            self.lbl_yaklasan.config(text=txt)
            self.lbl_yaklasan.pack(fill="x", padx=10, pady=(2, 0))
        else:
            self.lbl_yaklasan.pack_forget()

        if keep_loading:
            self.lbl_status.config(
                text=f"✓ CNC:{len(cnc_rows)}  │  Ana liste hazır  │  Diğer paneller hazırlanıyor...",
                fg="#bdc3c7"
            )
        else:
            self.lbl_status.config(
                text=f"✓ CNC:{len(cnc_rows)}  │  Etiket:{etiket_bekl}  │  Membran:{membran_bekl}  │  Paket:{paket_bekl}  │  Teslim öncelikli renk gruplu  │  {fmt_date(datetime.now())}",
                fg="#bdc3c7"
            )

        self._render_user_header()
        if keep_loading:
            return
        self._loading = False
        if self._pending_refresh:
            self._pending_refresh = False
            self.after(100, self._refresh)

    # ---------- Avatar ----------
    def _render_user_header(self):
        try:
            if getattr(self, "_greeting_lbl", None) and self._greeting_lbl.winfo_exists():
                self._greeting_lbl.config(text=self._get_personal_greeting())
            if getattr(self, "_av_name_lbl", None) and self._av_name_lbl.winfo_exists():
                self._av_name_lbl.config(text=self._get_display_name())
        except Exception:
            pass

    def _update_header_clock(self):
        # Saat güncelleme - orijinal kodu kullanın
        try:
            if not self.winfo_exists():
                return
            now = datetime.now()
            if getattr(self, "lbl_header_date", None) and self.lbl_header_date.winfo_exists():
                self.lbl_header_date.config(text=format_modeks_header_center_date(now))
            if getattr(self, "lbl_header_time", None) and self.lbl_header_time.winfo_exists():
                self.lbl_header_time.config(text=now.strftime("%H:%M:%S"))
            self.after(1000, self._update_header_clock)
        except Exception:
            pass

    # ---------- KESİM İŞLEMİ ----------
    def _on_scan(self, event=None):
        raw = self.ent_barkod.get().strip()
        self.ent_barkod.delete(0, tk.END)
        if not raw:
            raw = self._selected_sipno()
        sipno = self._normalize_sipno(raw)
        if not sipno:
            return
        self._kesim_isle(sipno)

    def _kesim_isle(self, sipno: str):
        sipno = self._normalize_sipno(sipno)
        if not sipno:
            return

        op_key = f"kesim:{sipno}"
        if op_key in self._active_ops:
            self._msg(f"⏳ #{sipno} için kesim işlemi zaten çalışıyor", "#f39c12")
            return
        self._active_ops.add(op_key)

        def _do():
            row = None
            with self._db_lock:
                try:
                    conn = self.db.get_sql_conn()
                    cur = conn.cursor()
                    _set_cur_timeout(cur)
                    onay_expr = self._sql_effective_onay_datetime("s")
                    kesim_expr = self._sql_stage_datetime_expr("KESIM_Tarih", "KESIM", "s")
                    etiket_expr = self._sql_stage_datetime_expr("ETIKETTARIH_Tarih", "ETIKETTARIH", "s")
                    sevk_expr = self._sql_stage_datetime_expr("SEVKTARIHI_Tarih", "SEVKTARIHI", "s")
                    cur.execute(f"""
                        SELECT TOP 1 s.ONAY, {kesim_expr} AS KESIM_DT, s.MUSTERI, s.RENK, ISNULL(s.RENK2, ''),
                               {etiket_expr} AS ETIKET_DT,
                               {sevk_expr} AS SEVK_T,
                               {onay_expr} AS ONAY_DT_C
                        FROM SIPARISLER s WITH (NOLOCK) WHERE s.SIPARISNO = ?
                    """, (sipno,))
                    row = cur.fetchone()
                    cur.close()
                except Exception as ex:
                    err_msg = str(ex)
                    logger.exception("Kesim okuma: %s", sipno)
                    self._safe_after(lambda m=err_msg: self._msg(f"❌ {m}", "red"))
                    return

            if not row:
                self._safe_after(lambda: self._msg(f"❌ Sipariş bulunamadı: {sipno}", "red"))
                return

            onay, kt, musteri, renk, renk2, etiket_t, sevk_t, onay_dt = row

            if etiket_t:
                self._safe_after(lambda: self._msg(
                    f"⚠ #{sipno} zaten ETİKET/PALET aşamasında! Kesim yapılamaz.",
                    "#e67e22"
                ))
                return

            _onay_text_ok = str(onay or "").strip().upper() in ("ONAYLANDI", "TAMAM", "ONAY", "1", "EVET")
            if not onay_dt and not _onay_text_ok:
                self._safe_after(lambda: self._msg(f"🚫 {sipno} — Sipariş onaylanmamış! (ONAY={onay!r})", "#e74c3c"))
                return
            if kt:
                self._safe_after(lambda: self._msg(
                    f"ℹ {sipno} zaten kesilmiş ({_fmt_date(kt)})  → Etiket/Palet aşamasında",
                    "#3498db"
                ))
                return
            if sevk_t:
                self._safe_after(lambda: self._msg(f"ℹ {sipno} zaten sevk edilmiş.", "#3498db"))
                return

            now = datetime.now()
            now_str = now.strftime("%d.%m.%Y %H:%M")
            with self._db_lock:
                try:
                    conn = self.db.get_sql_conn()
                    cur = conn.cursor()
                    _set_cur_timeout(cur)
                    self._trigger_disable(cur)
                    try:
                        cur.execute("""
                            UPDATE SIPARISLER
                            SET KESIM = ?, KESIM_Tarih = ?
                            WHERE SIPARISNO = ?
                        """, (now_str, now, sipno))
                        affected = cur.rowcount
                        conn.commit()
                    finally:
                        self._trigger_enable(cur)
                        cur.close()
                    if affected == 0:
                        self._safe_after(lambda sn=sipno: self._msg(
                            f"⚠ #{sn} — Güncelleme yapılamadı (0 satır)", "#e67e22"
                        ))
                        return
                except Exception as ex:
                    err_msg = str(ex)
                    logger.exception("Kesim yazma: %s", sipno)
                    self._safe_after(lambda m=err_msg: self._msg(f"❌ {m}", "red"))
                    return

            _musteri = musteri or ""
            _renk = renk or ""
            _zaman = now.strftime("%d.%m.%Y %H:%M")
            msg = f"✅ #{sipno} KESİLDİ → ETİKET/PALET aşamasına geçti  │  {_musteri}  │  {_renk}  │  {_zaman}"

            _palet_no = None
            _pkadet   = None
            try:
                renk_keys = []
                for rv in (renk, renk2):
                    rv = str(rv or "").strip().upper()
                    if rv and rv not in renk_keys:
                        renk_keys.append(rv)
                if renk_keys:
                    conn3 = self.db.get_sql_conn()
                    cur3  = conn3.cursor()
                    yer_tut = ",".join("?" for _ in renk_keys)
                    cur3.execute(f"""
                        SELECT TOP 1 PALET, PKADET
                        FROM SIPARISLER
                        WHERE (UPPER(LTRIM(RTRIM(ISNULL(RENK,'')))) IN ({yer_tut})
                               OR UPPER(LTRIM(RTRIM(ISNULL(RENK2,'')))) IN ({yer_tut}))
                          AND SIPARISNO <> ?
                          AND ETIKETTARIH_Tarih IS NOT NULL
                          AND ISNULL(LTRIM(RTRIM(CAST(PALET AS VARCHAR(100)))), '') <> ''
                          AND TUTKAL_Tarih IS NULL
                          AND MEMBRAN_Tarih IS NULL
                          AND SEVKTARIHI_Tarih IS NULL
                        ORDER BY ETIKETTARIH_Tarih DESC
                    """, tuple(renk_keys) + tuple(renk_keys) + (sipno,))
                    pr = cur3.fetchone()
                    cur3.close()
                    if pr and pr[0] and str(pr[0]).strip():
                        _palet_no = str(pr[0]).strip()
                        _pkadet   = pr[1]
            except Exception:
                logger.exception("Aynı renk palet sorgusu")

            def _ui_update():
                if not self.winfo_exists():
                    return
                self._msg(msg, "#27ae60")
                self.lbl_son.config(
                    text=f"Son: #{sipno}  |  {_renk}  |  {_zaman}  → Sonraki: ETİKET/PALET"
                )
                try:
                    if hasattr(self, 'lbl_son_okutulan') and self.lbl_son_okutulan.winfo_exists():
                        self.lbl_son_okutulan.config(text=f"#{sipno} - {_renk}")
                except Exception:
                    pass
                try:
                    item_id = getattr(self, "_sipno_tree_items", {}).get(str(sipno), f"cnc_{sipno}")
                    cut_vals = None
                    if self.tree.exists(item_id):
                        cut_vals = self.tree.item(item_id, "values")
                        self.tree.delete(item_id)
                    elif self.tree.exists(sipno):
                        cut_vals = self.tree.item(sipno, "values")
                        self.tree.delete(sipno)
                    if cut_vals:
                        cut_model = cut_vals[1] if len(cut_vals) > 1 else ""
                        cut_m2 = self._parse_tr_float(cut_vals[9] if len(cut_vals) > 9 else 0)
                        cut_adet = self._parse_tr_int(cut_vals[10] if len(cut_vals) > 10 else 0)
                        self._bump_stats_after_local_cut(cut_m2, cut_adet)
                        try:
                            self.done_tree.insert("", 0, values=(
                                str(sipno), _musteri, _renk, cut_model,
                                f"{cut_m2:.2f}", cut_adet, fmt_date(now)
                            ))
                        except Exception:
                            pass
                except Exception:
                    pass
                try:
                    self._switch_tab(0)
                except Exception:
                    pass

                if _palet_no:
                    pw = tk.Toplevel(self)
                    pw.title("PALET NUMARASI")
                    pw.configure(bg="#1a252f")
                    pw.resizable(False, False)
                    pw.grab_set()
                    pw.focus_set()
                    tk.Label(pw, text=f"Sipariş #{sipno}  —  {_musteri}",
                             font=("Segoe UI", 13, "bold"),
                             bg="#1a252f", fg="#bdc3c7").pack(padx=50, pady=(20, 4))
                    tk.Label(pw, text=_renk,
                             font=("Segoe UI", 11),
                             bg="#1a252f", fg="#7f8c8d").pack(padx=50, pady=(0, 8))
                    tk.Label(pw, text="PALET NO:",
                             font=("Segoe UI", 14),
                             bg="#1a252f", fg="#ecf0f1").pack(padx=50)
                    tk.Label(pw, text=_palet_no,
                             font=("Segoe UI", 80, "bold"),
                             bg="#1a252f", fg="#f39c12").pack(padx=60, pady=(0, 8))
                    if _pkadet:
                        tk.Label(pw, text=f"Paket Adedi: {_pkadet}",
                                 font=("Segoe UI", 14),
                                 bg="#1a252f", fg="#2ecc71").pack(padx=50, pady=(0, 8))
                    tk.Button(pw, text="  Tamam  ",
                              font=("Segoe UI", 13, "bold"),
                              bg="#27ae60", fg="white",
                              relief="flat", padx=30, pady=10,
                              command=pw.destroy).pack(pady=(4, 24))
                    pw.after(15000, lambda: pw.destroy() if pw.winfo_exists() else None)

                self._refresh()
                try:
                    self.ent_barkod.focus_set()
                except Exception:
                    pass

            self._safe_after(_ui_update)
            logger.info("CNC kesim: %s  %s  → ETİKET aşaması", sipno, now_str)

        def _wrapped():
            try:
                _do()
            finally:
                self._active_ops.discard(op_key)
        threading.Thread(target=_wrapped, daemon=True).start()

    def _kesim_iptal(self):
        sipno = simpledialog.askstring("Kesim İptal", "Kesimi iptal edilecek Sipariş No:", parent=self)
        if not sipno or not sipno.strip():
            return
        sipno = sipno.strip()

        if not messagebox.askyesno(
            "Onay",
            f"#{sipno} siparişinin kesimini iptal etmek istiyor musunuz?",
            parent=self
        ):
            return

        def _do():
            sonuc = None
            sonuc_tip = None
            with self._db_lock:
                try:
                    conn = self.db.get_sql_conn()
                    cur = conn.cursor()
                    _set_cur_timeout(cur)
                    cur.execute(
                        "SELECT KESIM, KESIM_Tarih, ETIKETTARIH_Tarih FROM SIPARISLER WHERE SIPARISNO=?",
                        (sipno,)
                    )
                    row = cur.fetchone()
                    if not row:
                        sonuc = f"Sipariş bulunamadı: {sipno}"
                        sonuc_tip = "uyari"
                    elif not row[0] and not row[1]:
                        sonuc = f"#{sipno} zaten kesilmemiş."
                        sonuc_tip = "bilgi"
                    elif row[2]:
                        sonuc = f"#{sipno} ETİKET aşamasında!\nEtiketlenmiş siparişin kesimi iptal edilemez."
                        sonuc_tip = "uyari"
                    else:
                        self._trigger_disable(cur)
                        try:
                            cur.execute(
                                "UPDATE SIPARISLER SET KESIM=NULL, KESIM_Tarih=NULL WHERE SIPARISNO=?",
                                (sipno,)
                            )
                            conn.commit()
                        finally:
                            self._trigger_enable(cur)
                        logger.info("Kesim iptal: %s", sipno)
                        sonuc = f"#{sipno} kesim iptal → CNC listesine döndü."
                        sonuc_tip = "basarili"
                    cur.close()
                except Exception as ex:
                    logger.exception("Kesim iptal hatası")
                    sonuc = str(ex)
                    sonuc_tip = "hata"

            def _ui():
                if not self.winfo_exists():
                    return
                if sonuc_tip == "basarili":
                    messagebox.showinfo("Başarılı", sonuc, parent=self)
                    self._refresh()
                elif sonuc_tip == "bilgi":
                    messagebox.showinfo("Bilgi", sonuc, parent=self)
                elif sonuc_tip == "uyari":
                    messagebox.showwarning("Uyarı", sonuc, parent=self)
                elif sonuc_tip == "hata":
                    messagebox.showerror("Hata", sonuc, parent=self)

            self._safe_after(_ui)

        threading.Thread(target=_do, daemon=True).start()

    # ---------- Diğer yardımcı metodlar ----------
    def _trigger_disable(self, cur):
        try:
            cur.execute("""
                SELECT name FROM sys.triggers
                WHERE parent_id = OBJECT_ID('SIPARISLER')
                  AND is_disabled = 0
            """)
            self._disabled_triggers = [row[0] for row in cur.fetchall()]
            for tr in self._disabled_triggers:
                try:
                    cur.execute(f"DISABLE TRIGGER [{tr}] ON SIPARISLER")
                    logger.debug("Trigger devre dışı: %s", tr)
                except Exception as e:
                    logger.warning("Trigger devre dışı bırakılamadı %s: %s", tr, e)
                    self._disabled_triggers = []
                    break
        except Exception as e:
            logger.warning("_trigger_disable: %s", e)
            self._disabled_triggers = []

    def _trigger_enable(self, cur):
        for tr in getattr(self, "_disabled_triggers", []):
            try:
                cur.execute(f"ENABLE TRIGGER [{tr}] ON SIPARISLER")
                logger.debug("Trigger aktif: %s", tr)
            except Exception as e:
                logger.warning("Trigger aktif edilemedi %s: %s", tr, e)
        self._disabled_triggers = []

    def _current_day_window(self):
        now_local = datetime.now()
        gun_baslangic = datetime(now_local.year, now_local.month, now_local.day, 0, 0, 0)
        yarin_baslangic = gun_baslangic + timedelta(days=1)
        return gun_baslangic, yarin_baslangic

    def _msg(self, text, color="black"):
        self.lbl_msg.config(text=text, fg=color)
        self.after(8000, lambda: self.lbl_msg.config(text=""))

    def _sort(self, tree, col):
        items = [(tree.set(k, col), k) for k in tree.get_children("")]
        items.sort()
        for idx, (_, k) in enumerate(items):
            tree.move(k, "", idx)

    def _schedule_midnight_refresh(self):
        try:
            if self._midnight_job:
                self.after_cancel(self._midnight_job)
        except Exception:
            pass
        now_local = datetime.now()
        sonraki_gece = datetime(now_local.year, now_local.month, now_local.day, 0, 0, 1) + timedelta(days=1)
        delay_ms = max(1000, int((sonraki_gece - now_local).total_seconds() * 1000))
        self._midnight_job = self.after(delay_ms, self._midnight_refresh)

    def _midnight_refresh(self):
        self._refresh()
        self._schedule_midnight_refresh()

    def _schedule_refresh(self):
        self._refresh_job = self.after(self.REFRESH_MS, self._auto_refresh)

    def _auto_refresh(self):
        self._refresh()
        self._schedule_refresh()

    def _refresh(self):
        if self._loading:
            self._pending_refresh = True
            return
        self._loading = True
        self.lbl_status.config(text="Yükleniyor...")
        threading.Thread(target=self._load, daemon=True).start()

    def _csv_olustur_dialog(self):
        dlg = tk.Toplevel(self)
        dlg.title("CSV Oluştur")
        dlg.configure(bg="#2c3e50")
        dlg.resizable(False, False)
        dlg.grab_set()
        dlg.focus_set()

        tk.Label(dlg, text="CNC CSV OLUŞTUR",
                 font=("Segoe UI", 13, "bold"),
                 bg="#2c3e50", fg="#f39c12").pack(padx=40, pady=(20, 4))
        tk.Label(dlg, text="Sipariş No girin:",
                 font=("Segoe UI", 10),
                 bg="#2c3e50", fg="#ecf0f1").pack(padx=40)

        ent = tk.Entry(dlg, font=("Segoe UI", 14, "bold"),
                       width=16, justify="center",
                       relief="flat", bg="#ecf0f1", fg="#2c3e50")
        ent.pack(padx=40, pady=(6, 4), ipady=8)
        ent.focus_set()

        lbl_durum = tk.Label(dlg, text="",
                             font=("Segoe UI", 9),
                             bg="#2c3e50", fg="#bdc3c7",
                             wraplength=340, justify="left")
        lbl_durum.pack(padx=40, pady=(0, 4))

        def olustur():
            sipno = ent.get().strip()
            if not sipno:
                lbl_durum.config(text="⚠ Sipariş no giriniz.", fg="#e67e22")
                return
            lbl_durum.config(text="Yükleniyor...", fg="#bdc3c7")
            dlg.update()
            try:
                conn = self.db.get_sql_conn()
                cur  = conn.cursor()
                cur.execute("""
                    SELECT MODEL, OZELLIK, BOY, EN, ADET
                    FROM SIPAYRINTI WHERE SIPARISNO = ? ORDER BY ID
                """, (sipno,))
                rows = cur.fetchall()
                cur.close()
            except Exception as e:
                lbl_durum.config(text=f"❌ DB Hatası: {e}", fg="#e74c3c")
                return
            if not rows:
                lbl_durum.config(text=f"⚠ {sipno} için detay bulunamadı.", fg="#e67e22")
                return
            satirlar = build_cnc_csv_lines(
                sipno,
                [
                    {
                        "model": model,
                        "ozellik": ozellik,
                        "boy": boy,
                        "en": en,
                        "adet": adet,
                    }
                    for model, ozellik, boy, en, adet in rows
                ],
            )
            if not satirlar:
                lbl_durum.config(text="⚠ Yazılacak satır yok.", fg="#e67e22")
                return
            from tkinter import filedialog
            kayit_yolu = filedialog.asksaveasfilename(
                parent=dlg,
                title="CSV Kaydet",
                initialfile=f"{sipno}.csv",
                defaultextension=".csv",
                filetypes=[("CSV Dosyası", "*.csv"), ("Tüm Dosyalar", "*.*")]
            )
            if not kayit_yolu:
                lbl_durum.config(text="İptal edildi.", fg="#bdc3c7")
                return
            try:
                with open(kayit_yolu, "w", encoding="utf-8", newline="") as f:
                    for satir in satirlar:
                        f.write(satir + "\r\n")
                lbl_durum.config(
                    text=f"✅ {len(satirlar)} satır kaydedildi:\n{kayit_yolu}",
                    fg="#2ecc71"
                )
                logger.info("CSV kaydedildi: %s", kayit_yolu)
            except Exception as e:
                lbl_durum.config(text=f"❌ Yazma hatası: {e}", fg="#e74c3c")

        btn_f = tk.Frame(dlg, bg="#2c3e50")
        btn_f.pack(pady=(8, 20))
        tk.Button(btn_f, text="📄 CSV Oluştur & Kaydet",
                  font=("Segoe UI", 11, "bold"),
                  bg="#27ae60", fg="white", relief="flat",
                  padx=20, pady=8, cursor="hand2",
                  command=olustur).pack(side="left", padx=(0, 8))
        tk.Button(btn_f, text="Kapat",
                  font=("Segoe UI", 10),
                  bg="#7f8c8d", fg="white", relief="flat",
                  padx=16, pady=8, cursor="hand2",
                  command=dlg.destroy).pack(side="left")
        ent.bind("<Return>", lambda e: olustur())

    def _show_daily(self):
        hata_daily = None
        try:
            conn = self.db.get_sql_conn()
            cur = conn.cursor()
            _set_cur_timeout(cur)
            try:
                if hasattr(self.db, "configure_cursor_timeout"):
                    self.db.configure_cursor_timeout(cur)
            except Exception:
                pass
            gun_baslangic, yarin_baslangic = self._current_day_window()
            kesim_expr = self._sql_stage_datetime_expr("KESIM_Tarih", "KESIM", "s")
            detay_toplamlari = self._sql_detail_totals_subquery()
            toplam_m2_expr = self._sql_order_total_m2_expr("s", "sd")
            toplam_adet_expr = self._sql_order_total_adet_expr("s", "sd")
            cur.execute(f"""
                SELECT s.SIPARISNO, s.MUSTERI, s.RENK, s.MODEL,
                       {toplam_m2_expr} AS TM2,
                       {toplam_adet_expr} AS TADET,
                       {kesim_expr} AS KESIM_T
                FROM SIPARISLER s WITH (NOLOCK)
                LEFT JOIN (
                    {detay_toplamlari}
                ) sd ON sd.SIPARISNO = s.SIPARISNO
                WHERE {kesim_expr} >= ?
                  AND {kesim_expr} < ?
                  AND TRY_CAST(s.SIPARISNO AS INT) > {SIP_MIN}
                ORDER BY {kesim_expr} DESC
            """, (gun_baslangic, yarin_baslangic))
            rows = cur.fetchall()
            cur.close()
        except Exception as e:
            hata_daily = str(e)
        if hata_daily:
            messagebox.showerror("Hata", hata_daily, parent=self)
            return

        dlg = tk.Toplevel(self)
        dlg.title(f"Bugünkü Kesimler — {datetime.now().strftime('%d.%m.%y')}")
        dlg.geometry("940x500")
        dlg.grab_set()

        cols = ("sipno", "musteri", "renk", "model", "m2", "adet", "saat")
        tv = ttk.Treeview(dlg, columns=cols, show="headings")
        for col, txt, w in [
            ("sipno", "Sipariş", 90), ("musteri", "Müşteri", 200),
            ("renk", "Renk", 160), ("model", "Model", 120),
            ("m2", "m²", 80), ("adet", "Kapak", 80), ("saat", "Kesim Saati", 130)
        ]:
            tv.heading(col, text=txt)
            tv.column(col, width=w, anchor="center")
        vsb = ttk.Scrollbar(dlg, orient="vertical", command=tv.yview)
        tv.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        tv.pack(fill="both", expand=True)

        tm2 = 0.0
        tadet = 0.0
        for sipno, musteri, renk, model, gm2, gadet, kt in rows:
            tm2 += float(gm2 or 0)
            tadet += int(gadet or 0)
            tv.insert("", "end", values=(
                sipno, musteri or "", renk or "", model or "",
                f"{float(gm2 or 0):.2f}", int(gadet or 0),
                fmt_date(kt)
            ))

        ratio = f"{tadet / tm2:.1f}" if tm2 > 0 else "—"
        tk.Label(
            dlg,
            text=f"TOPLAM:  {tm2:.2f} m²   |   {int(tadet)} kapak   |   {ratio} kapak/m²",
            font=("Segoe UI", 11, "bold"),
            fg="#2c3e50"
        ).pack(pady=8)

    def _on_dbl(self, event=None):
        sel = self.tree.selection()
        if not sel:
            return
        self._show_detay(sel[0])

    def _show_detay(self, sipno: str):
        sipno = self._normalize_sipno(sipno)
        if not sipno:
            return

        row = None
        detaylar = []
        hata = None
        # NOT: self._db_lock kullanılmıyor çünkü get_sql_conn() thread-local
        # connection döndürür ve _show_detay kendi cursor'unu yönetir.
        # _load() arka plan thread'inde çalışırken çift tıklama yapılırsa
        # UI'nin donmasını önlemek için lock kaldırıldı.
        try:
            conn = self.db.get_sql_conn()
            cur = conn.cursor()
            _set_cur_timeout(cur)
            onay_expr = self._sql_effective_onay_datetime("s")
            cur.execute(f"""
                SELECT s.SIPARISNO, s.MUSTERI, s.RENK, s.RENK2, s.MODEL,
                       s.ONAY, s.PALET, s.PKADET,
                       s.ADRES, s.ACIKLAMA, s.SIPARISTURU, s.KARGO,
                       COALESCE(s.SIPARISTARIHI_Tarih,
                           TRY_CAST(s.SIPARISTARIHI AS DATETIME)) AS SIP_T,
                       COALESCE(s.TESLIMTARIHI_Tarih,
                           TRY_CAST(s.TESLIMTARIHI AS DATETIME))  AS TES_T,
                       s.KESIM_Tarih, s.ETIKETTARIH_Tarih,
                       s.MEMBRAN_Tarih, s.PAKETLEME_Tarih,
                       COALESCE(s.SEVKTARIHI_Tarih,
                           TRY_CAST(s.SEVKTARIHI AS DATETIME)) AS SEVK_T,
                       s.MEMBRAN1RENK, s.MEMBRAN2RENK,
                       s.OZELLIK, s.BASKI,
                       {onay_expr} AS ONAY_DT
                FROM SIPARISLER s WHERE s.SIPARISNO = ?
            """, (sipno,))
            row = cur.fetchone()
            if row:
                cur.execute("""
                    SELECT MODEL, OZELLIK, RENK, RENK2,
                           BOY, EN, ADET,
                           ISNULL(M2, ROUND((BOY*EN*ADET)/10000.0,3)) AS M2,
                           DESEN
                    FROM SIPAYRINTI WHERE SIPARISNO = ? ORDER BY ID
                """, (sipno,))
                detaylar = cur.fetchall()
            cur.close()
        except Exception as e:
            hata = str(e)

        if hata:
            messagebox.showerror("Hata", hata, parent=self)
            return
        if not row:
            messagebox.showinfo("Bilgi", f"Sipariş bulunamadı: {sipno}", parent=self)
            return

        (sno, musteri, renk, renk2, model,
         onay, palet, pkadet,
         adres, aciklama, turu, kargo,
         sip_t, tes_t,
         kesim_t, etiket_t, membran_t, paket_t, sevk_t,
         membran1renk, membran2renk, ozellik, baski,
         onay_dt) = row

        if sevk_t:
            asama = "🚚 SEVKEDİLDİ"
        elif paket_t:
            asama = "✅ TESLİME HAZIR"
        elif membran_t:
            asama = "📦 Paket Bekliyor"
        elif etiket_t:
            asama = "🟣 Membran Bekliyor"
        elif kesim_t:
            asama = "🏷 Etiket/Palet Bekliyor"
        elif onay_dt:
            asama = "⚙ CNC Bekliyor"
        else:
            asama = f"🕐 {onay or 'Onay Bekleniyor'}"

        def _fd(v):
            return fmt_date(v) if v else "—"

        def _fdo(v):
            return fmt_date(v) if v else "—"

        dlg = tk.Toplevel(self)
        dlg.title(f"Sipariş #{sno}")
        dlg.geometry("820x620")
        dlg.resizable(True, True)
        dlg.grab_set()
        dlg.focus_set()

        hdr_f = tk.Frame(dlg, bg="#2c3e50", height=52)
        hdr_f.pack(fill="x")
        hdr_f.pack_propagate(False)
        tk.Label(
            hdr_f,
            text=f"📋  #{sno}  —  {musteri or '—'}",
            font=("Segoe UI", 13, "bold"),
            fg="white",
            bg="#2c3e50"
        ).pack(side="left", padx=16, pady=13)
        tk.Label(
            hdr_f,
            text=asama,
            font=("Segoe UI", 11, "bold"),
            fg="#f1c40f",
            bg="#2c3e50"
        ).pack(side="right", padx=16)

        frm = tk.Frame(dlg, bg="white")
        frm.pack(fill="both", expand=True)
        canvas = tk.Canvas(frm, bg="white", highlightthickness=0)
        vsb = ttk.Scrollbar(frm, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        inner = tk.Frame(canvas, bg="white")
        cwin = canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.bind("<Configure>", lambda e: canvas.itemconfig(cwin, width=e.width))
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        dlg.bind("<MouseWheel>", lambda e: canvas.yview_scroll(-1 * (e.delta // 120), "units"))

        def fld(lbl, val, bold=False):
            f = tk.Frame(inner, bg="white")
            f.pack(fill="x", padx=20, pady=2)
            f.columnconfigure(1, weight=1)
            tk.Label(
                f,
                text=lbl + ":",
                width=20,
                anchor="w",
                font=("Segoe UI", 9),
                fg="#95a5a6",
                bg="white"
            ).grid(row=0, column=0, sticky="w")
            tk.Label(
                f,
                text=str(val) if val else "—",
                anchor="w",
                font=("Segoe UI", 12, "bold" if bold else "normal"),
                fg="#2c3e50",
                bg="white",
                wraplength=560,
                justify="left"
            ).grid(row=0, column=1, sticky="w", padx=(6, 0))

        f_sip = tk.Frame(inner, bg="#34495e", height=26)
        f_sip.pack(fill="x", pady=(10, 0))
        tk.Label(
            f_sip,
            text="  SİPARİŞ BİLGİLERİ",
            font=("Segoe UI", 9, "bold"),
            fg="white",
            bg="#34495e",
            anchor="w"
        ).pack(fill="x", ipady=4)

        fld("Sipariş No", sno, bold=True)
        fld("Müşteri", musteri, bold=True)
        fld("Model", model)
        fld("Renk", renk, bold=True)
        if renk2:
            fld("Renk 2", renk2)
        if ozellik:
            fld("Özellik", ozellik)
        if baski:
            fld("Baskı", baski)
        fld("Sipariş Türü", turu)
        fld("Sipariş Tarihi", _fdo(sip_t))
        fld("Teslim Tarihi", _fdo(tes_t), bold=True)
        if adres:
            fld("Adres", adres)
        if aciklama:
            fld("Açıklama", aciklama)
        if kargo:
            fld("Kargo", kargo)
        if palet:
            fld("Palet No", palet, bold=True)
        if pkadet:
            fld("Paket Adedi", pkadet)

        if membran1renk or membran2renk:
            f_mb = tk.Frame(inner, bg="#8e44ad", height=26)
            f_mb.pack(fill="x", pady=(10, 0))
            tk.Label(
                f_mb,
                text="  MEMBRAN BİLGİLERİ",
                font=("Segoe UI", 9, "bold"),
                fg="white",
                bg="#8e44ad",
                anchor="w"
            ).pack(fill="x", ipady=4)
            if membran1renk:
                fld("Membran 1 Renk", membran1renk)
            if membran2renk:
                fld("Membran 2 Renk", membran2renk)

        f_as = tk.Frame(inner, bg="#16a085", height=26)
        f_as.pack(fill="x", pady=(10, 0))
        tk.Label(
            f_as,
            text="  AŞAMA TAKİP",
            font=("Segoe UI", 9, "bold"),
            fg="white",
            bg="#16a085",
            anchor="w"
        ).pack(fill="x", ipady=4)

        fld("✔  Onay", _fd(onay_dt))
        fld("⚙  Kesim", _fd(kesim_t))
        fld("🏷  Etiket", _fd(etiket_t))
        fld("🟣 Membran", _fd(membran_t))
        pk_str = _fd(paket_t)
        if pkadet and paket_t:
            pk_str += f"  ({pkadet} paket)"
        fld("📦 Paket", pk_str)
        fld("🚚 Sevk", _fd(sevk_t))

        if detaylar:
            f_ic = tk.Frame(inner, bg="#e67e22", height=26)
            f_ic.pack(fill="x", pady=(10, 0))
            tk.Label(
                f_ic,
                text="  SİPARİŞ İÇERİĞİ — KAPAKLAR",
                font=("Segoe UI", 9, "bold"),
                fg="white",
                bg="#e67e22",
                anchor="w"
            ).pack(fill="x", ipady=4)

            cols = [("Model", 120), ("Özellik", 80), ("Renk", 160), ("Renk2", 90),
                    ("Boy(cm)", 70), ("En(cm)", 70), ("Adet", 55), ("m²", 75), ("Desen", 85)]
            hrow = tk.Frame(inner, bg="#fef9e7")
            hrow.pack(fill="x", padx=16, pady=(4, 0))
            for ci, (ctxt, cw) in enumerate(cols):
                hrow.columnconfigure(ci, minsize=cw)
                tk.Label(
                    hrow,
                    text=ctxt,
                    font=("Segoe UI", 9, "bold"),
                    anchor="center",
                    bg="#fef9e7",
                    fg="#784212",
                    width=cw // 7
                ).grid(row=0, column=ci, sticky="ew", padx=1)

            tm2 = 0.0
            tadet = 0
            for i, (dm, doz, dr, dr2, dboy, den, dadet, dm2, ddes) in enumerate(detaylar):
                bg2 = "#ffffff" if i % 2 == 0 else "#f0f4f8"
                rrow = tk.Frame(inner, bg=bg2)
                rrow.pack(fill="x", padx=16, pady=1)
                vals = [
                    dm or "", doz or "", dr or "", dr2 or "",
                    f"{float(dboy or 0):.0f}", f"{float(den or 0):.0f}",
                    str(int(dadet or 0)), f"{float(dm2 or 0):.3f}", ddes or ""
                ]
                for ci, (v, (_, cw)) in enumerate(zip(vals, cols)):
                    rrow.columnconfigure(ci, minsize=cw)
                    tk.Label(
                        rrow,
                        text=v,
                        font=("Segoe UI", 11),
                        anchor="center",
                        bg=bg2,
                        fg="#2c3e50",
                        width=cw // 7
                    ).grid(row=0, column=ci, sticky="ew", padx=1)
                tm2 += float(dm2 or 0)
                tadet += int(dadet or 0)

            trow = tk.Frame(inner, bg="#ecf0f1")
            trow.pack(fill="x", padx=16, pady=(2, 10))
            tk.Label(
                trow,
                text=f"  TOPLAM:  {tadet} kapak  |  {tm2:.3f} m²",
                font=("Segoe UI", 13, "bold"),
                fg="#2c3e50",
                bg="#ecf0f1"
            ).pack(side="left", ipady=6)

        tk.Button(
            dlg,
            text="✖  Kapat",
            font=("Segoe UI", 10, "bold"),
            bg="#e74c3c",
            fg="white",
            relief="flat",
            padx=24,
            pady=7,
            cursor="hand2",
            command=dlg.destroy
        ).pack(pady=10)

    def _filtrele(self, event=None):
        if hasattr(self, "_filter_debounce_job") and self._filter_debounce_job:
            try:
                self.after_cancel(self._filter_debounce_job)
            except Exception:
                pass
        self._filter_debounce_job = self.after(220, self._filtrele_apply)

    def _filtrele_apply(self):
        self._filter_debounce_job = None
        if not getattr(self, "_all_rows_data", None):
            return

        column_filters = {
            col: var.get().strip().lower()
            for col, var in getattr(self, "_column_filter_vars", {}).items()
        }

        self.tree.delete(*self.tree.get_children())
        sayac = 0

        for values, tags in self._all_rows_data:
            kolon_uygun = True
            for idx, col in enumerate(getattr(self, "_tree_cols", ())):
                filtre_text = column_filters.get(col, "")
                if not filtre_text:
                    continue

                ham_deger = ""
                if len(values) > idx and values[idx] is not None:
                    ham_deger = str(values[idx]).strip().lower()

                if filtre_text not in ham_deger:
                    kolon_uygun = False
                    break

            if not kolon_uygun:
                continue

            self.tree.insert("", "end", values=values, tags=tags)
            sayac += 1

    def _on_barkod_keypress(self, event=None):
        import time
        self._last_key_time = time.monotonic()

    def _on_barkod_key(self, event=None):
        import time
        val = self.ent_barkod.get().strip()
        if not (len(val) >= 6 and val.isdigit()):
            return
        elapsed_ms = (time.monotonic() - self._last_key_time) * 1000
        delay = 0 if elapsed_ms < 60 else 50
        self.after(delay, self._on_scan)

    def _logout(self):
        if self._refresh_job:
            self.after_cancel(self._refresh_job)
        if self._midnight_job:
            try:
                self.after_cancel(self._midnight_job)
            except Exception:
                pass
        if self.on_logout:
            self.on_logout()

def _fmt_date(val) -> str:
    return fmt_date(val)

def _fmt_date_only(val) -> str:
    return fmt_date(val)

def _fmt_saat(val) -> str:
    return fmt_date(val)

def _hesapla_durum(tes_t, today: date):
    if not tes_t:
        return "—", "normal"
    try:
        tes_date = tes_t.date() if isinstance(tes_t, datetime) else tes_t
        kalan = (tes_date - today).days
        if kalan < 0:
            return f"⛔ {abs(kalan)} GÜN GECİKTİ", "gecikti"
        elif kalan == 0:
            return "🔴 BUGÜN TESLİM", "bugun"
        elif kalan <= YAKLASAN_GUN:
            return f"⚠ {kalan} gün kaldı", "yaklasan"
        else:
            return f"✓ {kalan} gün kaldı", "normal"
    except Exception:
        return "—", "normal"
