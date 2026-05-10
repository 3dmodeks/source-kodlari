# ui/teslime_hazir_form.py
# MDS CRM — Teslime Hazır Siparişler (Sadece son N gün içinde paketlenenleri göster)
# N değeri MODEKS_TESLIME_HAZIR_GUN ortam değişkeninden okunur, varsayılan 90 gün.

import tkinter as tk
from tkinter import ttk, messagebox
import logging
from datetime import date, datetime, timedelta
from typing import Optional
import re
import os

from core.db_manager import DatabaseManager
from core.order_workflow_service import OrderWorkflowService
from ui.ui_helpers import fmt_date, is_kargo

logger = logging.getLogger(__name__)

def _get_teslime_hazir_gun() -> int:
    """MODEKS_TESLIME_HAZIR_GUN ortam değişkeninden gün sayısını al, varsayılan 90."""
    try:
        val = os.getenv("MODEKS_TESLIME_HAZIR_GUN", "90")
        return max(1, int(val))
    except Exception:
        return 90


class TeslimeHazirForm(tk.Toplevel):
    """Teslime hazır sipariş listesi - sadece son N günde paketlenenler gösterilir."""
    
    def __init__(self, parent, db_manager: DatabaseManager):
        super().__init__(parent)
        try:
            self.withdraw()
            self._mds_flash_hidden = True
        except Exception:
            self._mds_flash_hidden = False
        self.parent = parent
        self.db = db_manager
        self.var_ara = tk.StringVar()
        self.var_gun_limit = tk.StringVar(value=str(_get_teslime_hazir_gun()))
        self.ent_ara: Optional[tk.Entry] = None
        self.tree: Optional[ttk.Treeview] = None
        self.lbl_sayac: Optional[tk.Label] = None
        self._ticker_canvas: Optional[tk.Canvas] = None
        self._ticker_text = ""
        self._ticker_pos = 0
        self._ticker_running = False
        self._ticker_job = None
        self._search_auto_job = None
        self._last_auto_open_siparis_no = ""
        self._mds_close_button_installed = True
        self._last_key_time = 0.0   # barkod algılama için

        self.var_ara.trace_add("write", self._on_search_text_changed)
        self._configure_window()
        self._build_layout()
        self.after(60, self._listele)
        logger.info("✓ Teslime Hazır formu açıldı (gün limiti: %s)", self.var_gun_limit.get())
        self.after(10, self._show_no_flash)

    def _show_no_flash(self):
        """Pencereyi UI hazırlandıktan sonra tek seferde gösterir; açılış flashını azaltır."""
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
        except Exception:
            pass
        try:
            self.focus_force()
        except Exception:
            try:
                self.focus()
            except Exception:
                pass


    def _configure_window(self):
        self.title("Teslime Hazır Siparişler")
        self.configure(bg="#ecf0f1")
        self.resizable(True, True)
        self.protocol("WM_DELETE_WINDOW", self._close)
        try:
            self.state("zoomed")
        except Exception:
            self.geometry(f"{self.winfo_screenwidth()}x{self.winfo_screenheight()}+0+0")

    def _build_layout(self):
        main = tk.Frame(self, bg="#ecf0f1")
        main.pack(fill="both", expand=True)

        header = tk.Frame(main, bg="#2c3e50", height=60)
        header.pack(fill="x", padx=10, pady=(10,5))
        header.pack_propagate(False)
        tk.Label(header, text="TESLİME HAZIR SİPARİŞLER", font=("Segoe UI",18,"bold"),
                 fg="white", bg="#2c3e50").pack(side="left", padx=20)

        top = tk.Frame(main, bg="white")
        top.pack(fill="x", padx=10, pady=(0,10))
        top.columnconfigure(4, weight=1)  # esnek alan

        # Arama kutusu
        tk.Label(top, text="Ara (Müşteri / Sipariş No):", bg="white", font=("Segoe UI",10)
                ).grid(row=0, column=0, padx=(10,4), pady=8, sticky="w")
        self.ent_ara = tk.Entry(top, textvariable=self.var_ara, width=30, font=("Segoe UI",10))
        self.ent_ara.grid(row=0, column=1, padx=(0,10), pady=8, sticky="w")
        self.ent_ara.bind("<Return>",   self._on_search_submit)
        self.ent_ara.bind("<KeyPress>", self._on_key_press)
        
        tk.Button(top, text="🔍 LİSTELE", font=("Segoe UI",10,"bold"), bg="#3498db",
                  fg="white", relief="flat", padx=12, pady=4, command=self._listele
                 ).grid(row=0, column=2, padx=(0,6), pady=8)

        # Gün limiti gösterge (sadece bilgi)
        self.lbl_gun_limit = tk.Label(top, text=f"Son {self.var_gun_limit.get()} gün", 
                                      font=("Segoe UI",9,"bold"), bg="white", fg="#16a085")
        self.lbl_gun_limit.grid(row=0, column=3, padx=(10,0), pady=8, sticky="w")

        # Özet etiket
        self.lbl_sayac = tk.Label(top, text="", font=("Segoe UI",9,"bold"), bg="white", fg="#2c3e50", anchor="w")
        self.lbl_sayac.grid(row=0, column=4, padx=(8,0), pady=8, sticky="ew")

        # ANA MENÜ
        tk.Button(top, text="↩ ANA MENÜ", font=("Segoe UI",9,"bold"), bg="#c0392b",
                  fg="white", relief="flat", padx=16, pady=4, command=self._close
                 ).grid(row=0, column=5, padx=(16,10), pady=8)

        self._build_ticker(main)

        mid = tk.Frame(main, bg="#ecf0f1")
        mid.pack(fill="both", expand=True, padx=10, pady=(0,10))

        cols = ("sipno","musteri","renk","renk2","sip_tarih","onay","kesim","etiket",
                "palet","tutkal","membran","paketleme","paket_adet","sevk_tarih","teslim_sekli")
        self.tree = ttk.Treeview(mid, columns=cols, show="headings")
        vsb = ttk.Scrollbar(mid, orient="vertical", command=self.tree.yview)
        hsb = ttk.Scrollbar(mid, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        vsb.pack(side="right", fill="y")
        hsb.pack(side="bottom", fill="x")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<Double-1>", lambda _e: self._teslim_et())

        headers = [
            ("sipno","Sipariş No",80), ("musteri","Müşteri",200), ("renk","Renk",120),
            ("renk2","Renk 2",120), ("sip_tarih","Sipariş T.",120), ("onay","Onay",80),
            ("kesim","Kesim",110), ("etiket","Etiket",110), ("palet","Palet",70),
            ("tutkal","Tutkal",110), ("membran","Membran",110), ("paketleme","Paketleme",130),
            ("paket_adet","Paket Ad.",80), ("sevk_tarih","Sevk T.",130), ("teslim_sekli","Teslim Şk.",120)
        ]
        for col,text,w in headers:
            self.tree.heading(col, text=text)
            self.tree.column(col, width=w, anchor="center")
        self.tree.tag_configure("teslim_gecikti", background="#fff1dc", foreground="#8a2f00")

    def _build_ticker(self, parent):
        bar = tk.Frame(parent, bg="#2b1200", height=34)
        bar.pack(fill="x", padx=10, pady=(0,8))
        bar.pack_propagate(False)

        tk.Label(bar, text="!", font=("Segoe UI", 14, "bold"),
                 fg="#f1c40f", bg="#2b1200", width=2).pack(side="left", padx=(6,0))

        self._ticker_canvas = tk.Canvas(bar, bg="#2b1200", height=34, bd=0, highlightthickness=0)
        self._ticker_canvas.pack(side="left", fill="both", expand=True)
        self.after(200, lambda: self._update_ticker_messages([]))

    def _listele(self):
        tree = self.tree
        if not tree: 
            return
        for it in tree.get_children(): 
            tree.delete(it)
        
        gun_limit = _get_teslime_hazir_gun()
        self.var_gun_limit.set(str(gun_limit))
        self.lbl_gun_limit.config(text=f"Son {gun_limit} gün")
        alt_tarih = date.today() - timedelta(days=gun_limit)

        paketleme_expr = """
            COALESCE(
                PAKETLEME_Tarih,
                TRY_CONVERT(DATETIME, NULLIF(LEFT(LTRIM(RTRIM(ISNULL(PAKETLEME,''))), 19), ''), 104),
                TRY_CONVERT(DATETIME, NULLIF(LEFT(LTRIM(RTRIM(ISNULL(PAKETLEME,''))), 19), ''), 120)
            )
        """
        sevk_expr = """
            COALESCE(
                SEVKTARIHI_Tarih,
                TRY_CONVERT(DATETIME, NULLIF(LEFT(LTRIM(RTRIM(ISNULL(SEVKTARIHI,''))), 19), ''), 104),
                TRY_CONVERT(DATETIME, NULLIF(LEFT(LTRIM(RTRIM(ISNULL(SEVKTARIHI,''))), 19), ''), 120)
            )
        """
        siparis_expr = """
            COALESCE(
                SIPARISTARIHI_Tarih,
                TRY_CONVERT(DATETIME, NULLIF(LEFT(LTRIM(RTRIM(ISNULL(SIPARISTARIHI,''))), 19), ''), 104),
                TRY_CONVERT(DATETIME, NULLIF(LEFT(LTRIM(RTRIM(ISNULL(SIPARISTARIHI,''))), 19), ''), 120)
            )
        """
        sql = """
            SELECT
                SIPARISNO, MUSTERI, RENK, RENK2, {siparis_expr} AS SIPARIS_DT, ONAY,
                COALESCE(KESIM_Tarih,
                    TRY_CONVERT(DATETIME, NULLIF(LEFT(LTRIM(RTRIM(ISNULL(KESIM,''))), 19), ''), 104)
                ) AS KESIM_DT,
                COALESCE(ETIKETTARIH_Tarih,
                    TRY_CONVERT(DATETIME, NULLIF(LEFT(LTRIM(RTRIM(ISNULL(ETIKETTARIH,''))), 19), ''), 104)
                ) AS ETIKET_DT,
                PALET,
                COALESCE(TUTKAL_Tarih,
                    TRY_CONVERT(DATETIME, NULLIF(LEFT(LTRIM(RTRIM(ISNULL(TUTKAL,''))), 19), ''), 104)
                ) AS TUTKAL_DT,
                COALESCE(MEMBRAN_Tarih,
                    TRY_CONVERT(DATETIME, NULLIF(LEFT(LTRIM(RTRIM(ISNULL(MEMBRAN,''))), 19), ''), 104)
                ) AS MEMBRAN_DT,
                {paketleme_expr} AS PAKETLEME_DT,
                PKADET, {sevk_expr} AS SEVK_DT, TESLIMAT,
                ISNULL(NULLIF(KARGO,''), CASE WHEN ISNULL(FARK,0)=1 THEN 'KARGO' ELSE '' END) AS KARGO,
                COALESCE(TESLIMTARIHI_Tarih,
                    TRY_CONVERT(DATETIME, NULLIF(LEFT(LTRIM(RTRIM(ISNULL(TESLIMTARIHI,''))), 19), ''), 104)
                ) AS TESLIM_DT
            FROM SIPARISLER
            WHERE {sevk_expr} IS NULL
              AND {paketleme_expr} >= ?
              AND ({siparis_expr} IS NULL OR {siparis_expr} >= ?)
        """.format(
            siparis_expr=siparis_expr,
            paketleme_expr=paketleme_expr,
            sevk_expr=sevk_expr,
        )
        params = [alt_tarih, alt_tarih]
        ara = self.var_ara.get().strip()
        if ara:
            sql += " AND (MUSTERI LIKE ? OR CAST(SIPARISNO AS NVARCHAR(50)) LIKE ?)"
            params.extend([f"%{ara}%", f"%{ara}%"])
        sql += " ORDER BY PAKETLEME_DT ASC, SIPARISNO DESC"

        try:
            conn = self.db.get_sql_conn()
            cur = conn.cursor()
            cur.execute(sql, params)
            rows = cur.fetchall()
            cur.close()
        except Exception as e:
            logger.exception("Listeleme hatası")
            messagebox.showerror("Hata", f"Listeleme hatası:\n{e}", parent=self)
            return

        sayac = 0
        geciken = 0
        ticker_messages = []
        today = date.today()
        for r in rows:
            sipno, musteri, renk, renk2, sip_t, onay, kesim_t, etiket_t, palet, tutkal_t, membran_t, paketleme_t, pk_adet, sevk_t, teslim_sekli, kargo, teslim_t = r
            sipno_s = self._nz_str(sipno)
            if not sipno_s: 
                continue
            teslim_kalan = self._teslim_gun_kalan(teslim_t, today)
            tags = ()
            if teslim_kalan is not None and teslim_kalan <= -1:
                geciken += 1
                tags = ("teslim_gecikti",)
                ticker_messages.append(
                    f"#{sipno_s} -> {abs(teslim_kalan)} gün geçti | barkod okut veya sipariş no yazarak teslim ekranını aç"
                )
            values = (
                sipno_s,
                self._nz_str(musteri),
                self._nz_str(renk),
                self._nz_str(renk2),
                self._fmt_date(sip_t),
                self._nz_str(onay),
                self._fmt_date(kesim_t),
                self._fmt_date(etiket_t),
                self._nz_str(palet),
                self._fmt_date(tutkal_t),
                self._fmt_date(membran_t),
                self._fmt_date(paketleme_t),
                str(self._nz_int(pk_adet)),
                self._fmt_date(sevk_t),
                "KARGO" if is_kargo(kargo, musteri) else "FABRİKA TESLİM"
            )
            tree.insert("", "end", values=values, tags=tags)
            sayac += 1

        if self.lbl_sayac is not None:
            if geciken:
                self.lbl_sayac.config(text=f"Sipariş Sayısı: {sayac}  |  Geciken: {geciken}  |  (Son {gun_limit} gün)")
            else:
                self.lbl_sayac.config(text=f"Sipariş Sayısı: {sayac}  |  (Son {gun_limit} gün)")

        self._update_ticker_messages(ticker_messages)

    def _teslim_et(self):
        initial_siparis_no = self._get_selected_siparis_no()
        if not initial_siparis_no:
            return
        self._open_delivery_form(initial_siparis_no)

    def _open_delivery_form(self, initial_siparis_no: str = ""):
        try:
            from ui.siparis_teslim_form import open_siparis_teslim_form
            open_siparis_teslim_form(
                self,
                db_manager=self.db,
                initial_siparis_no=initial_siparis_no,
                on_saved=self._listele,
            )
        except Exception as e:
            logger.exception("Sipariş teslim formu açılamadı")
            messagebox.showerror("Hata", f"Sipariş teslim formu açılamadı:\n{e}", parent=self)

    def _get_selected_siparis_no(self):
        tree = self.tree
        if tree:
            sel = tree.selection()
            if sel:
                vals = tree.item(sel[0], "values")
                if vals:
                    sip_no = self._extract_sip_no_from_scan(vals[0])
                    if sip_no:
                        return sip_no
        return self._extract_sip_no_from_scan(self.var_ara.get().strip())

    # Barkod okuyucu: karakterler arası max süre (ms) — bu eşiğin altıysa barkod sayılır
    _BARCODE_INTER_KEY_MS = 60

    # --- yardımcılar ---
    def _on_key_press(self, event):
        """Her tuş basışında zamanı kaydet — barkod hızını algılamak için."""
        import time
        self._last_key_time = time.monotonic()

    def _on_search_text_changed(self, *_args):
        import time
        sip_no = self._extract_sip_no_from_scan(self.var_ara.get())
        if sip_no != self._last_auto_open_siparis_no:
            self._last_auto_open_siparis_no = ""
        if self._search_auto_job:
            try:
                self.after_cancel(self._search_auto_job)
            except Exception:
                pass
            self._search_auto_job = None
        if len(sip_no) < 6:
            return

        # Barkod hızını ölç: son tuş basışından bu yana geçen süre çok kısaysa barkod
        elapsed_ms = (time.monotonic() - self._last_key_time) * 1000
        if elapsed_ms < self._BARCODE_INTER_KEY_MS:
            # Barkod okuyucu — çok kısa gecikmeyle tetikle (Enter gelecek ama gelmese de çalışır)
            self._search_auto_job = self.after(80, self._auto_open_delivery_from_search)
        else:
            # Normal klavye girişi — kullanıcı yazmayı bitirene kadar bekle
            self._search_auto_job = self.after(500, self._auto_open_delivery_from_search)

    def _on_search_submit(self, _event=None):
        if self._search_auto_job:
            try:
                self.after_cancel(self._search_auto_job)
            except Exception:
                pass
            self._search_auto_job = None
        if self._open_delivery_from_search(force=True):
            return "break"
        self._listele()
        return "break"

    def _auto_open_delivery_from_search(self):
        self._search_auto_job = None
        self._open_delivery_from_search()

    # Aşama adları → Türkçe gösterim
    _ASAMA_LABELS = {
        "ONAY":       "✅ Onay",
        "KESIM":      "✂️ Kesim",
        "ETIKET":     "🏷 Etiket",
        "PALET":      "📦 Palet",
        "TUTKAL":     "🔧 Tutkal",
        "MEMBRAN":    "🟦 Membran",
        "PAKETLEME":  "📫 Paketleme",
        "SEVK":       "🚚 Sevk / Teslim",
    }

    def _find_ready_siparis_no(self, sip_no: str) -> str:
        normalized = self._extract_sip_no_from_scan(sip_no)
        if len(normalized) < 6:
            return ""
        paketleme_expr = """
            COALESCE(
                PAKETLEME_Tarih,
                TRY_CONVERT(DATETIME, NULLIF(LEFT(LTRIM(RTRIM(ISNULL(PAKETLEME,''))), 19), ''), 104),
                TRY_CONVERT(DATETIME, NULLIF(LEFT(LTRIM(RTRIM(ISNULL(PAKETLEME,''))), 19), ''), 120)
            )
        """
        sevk_expr = """
            COALESCE(
                SEVKTARIHI_Tarih,
                TRY_CONVERT(DATETIME, NULLIF(LEFT(LTRIM(RTRIM(ISNULL(SEVKTARIHI,''))), 19), ''), 104),
                TRY_CONVERT(DATETIME, NULLIF(LEFT(LTRIM(RTRIM(ISNULL(SEVKTARIHI,''))), 19), ''), 120)
            )
        """
        conn = self.db.get_sql_conn()
        cur = conn.cursor()
        try:
            cur.execute(
                f"""
                SELECT TOP 1 CAST(SIPARISNO AS NVARCHAR(50))
                FROM SIPARISLER
                WHERE CAST(SIPARISNO AS NVARCHAR(50)) = ?
                  AND {sevk_expr} IS NULL
                  AND {paketleme_expr} IS NOT NULL
                """,
                (normalized,),
            )
            row = cur.fetchone()
            return self._nz_str(row[0]) if row else ""
        finally:
            cur.close()

    def _get_siparis_asama_mesaji(self, sip_no: str) -> str:
        """
        Sipariş teslime hazır değilse mevcut aşamasını döner.
        Boş string → sipariş sistemde yok veya sorgu hatası.
        """
        normalized = self._extract_sip_no_from_scan(sip_no)
        if len(normalized) < 6:
            return ""

        sql = """
            SELECT TOP 1
                CAST(SIPARISNO AS NVARCHAR(50))   AS sipno,
                MUSTERI,
                -- ONAY: sadece metin sütun (ONAY_Tarih yok)
                NULLIF(LTRIM(RTRIM(ISNULL(ONAY,''))), '')  AS onay_val,
                -- KESİM
                COALESCE(
                    KESIM_Tarih,
                    TRY_CONVERT(DATETIME, NULLIF(LEFT(LTRIM(RTRIM(ISNULL(KESIM,''))),19),''),104),
                    TRY_CONVERT(DATETIME, NULLIF(LEFT(LTRIM(RTRIM(ISNULL(KESIM,''))),19),''),120)
                ) AS dt_kesim,
                -- ETİKET
                COALESCE(
                    ETIKETTARIH_Tarih,
                    TRY_CONVERT(DATETIME, NULLIF(LEFT(LTRIM(RTRIM(ISNULL(ETIKETTARIH,''))),19),''),104),
                    TRY_CONVERT(DATETIME, NULLIF(LEFT(LTRIM(RTRIM(ISNULL(ETIKETTARIH,''))),19),''),120)
                ) AS dt_etiket,
                -- PALET (metin/sayı)
                PALET AS palet_val,
                -- TUTKAL
                COALESCE(
                    TUTKAL_Tarih,
                    TRY_CONVERT(DATETIME, NULLIF(LEFT(LTRIM(RTRIM(ISNULL(TUTKAL,''))),19),''),104),
                    TRY_CONVERT(DATETIME, NULLIF(LEFT(LTRIM(RTRIM(ISNULL(TUTKAL,''))),19),''),120)
                ) AS dt_tutkal,
                -- MEMBRAN
                COALESCE(
                    MEMBRAN_Tarih,
                    TRY_CONVERT(DATETIME, NULLIF(LEFT(LTRIM(RTRIM(ISNULL(MEMBRAN,''))),19),''),104),
                    TRY_CONVERT(DATETIME, NULLIF(LEFT(LTRIM(RTRIM(ISNULL(MEMBRAN,''))),19),''),120)
                ) AS dt_membran,
                -- PAKETLEME
                COALESCE(
                    PAKETLEME_Tarih,
                    TRY_CONVERT(DATETIME, NULLIF(LEFT(LTRIM(RTRIM(ISNULL(PAKETLEME,''))),19),''),104),
                    TRY_CONVERT(DATETIME, NULLIF(LEFT(LTRIM(RTRIM(ISNULL(PAKETLEME,''))),19),''),120)
                ) AS dt_paketleme,
                -- SEVK
                COALESCE(
                    SEVKTARIHI_Tarih,
                    TRY_CONVERT(DATETIME, NULLIF(LEFT(LTRIM(RTRIM(ISNULL(SEVKTARIHI,''))),19),''),104),
                    TRY_CONVERT(DATETIME, NULLIF(LEFT(LTRIM(RTRIM(ISNULL(SEVKTARIHI,''))),19),''),120)
                ) AS dt_sevk
            FROM SIPARISLER
            WHERE CAST(SIPARISNO AS NVARCHAR(50)) = ?
        """
        try:
            conn = self.db.get_sql_conn()
            cur = conn.cursor()
            try:
                cur.execute(sql, (normalized,))
                row = cur.fetchone()
            finally:
                cur.close()
        except Exception as exc:
            logger.warning("Aşama sorgusu hatası: %s", exc)
            return ""

        if not row:
            return ""  # sipariş yok

        (sipno, musteri,
         onay_val, dt_kesim, dt_etiket, palet_val,
         dt_tutkal, dt_membran, dt_paketleme, dt_sevk) = row

        sipno_s   = self._nz_str(sipno)
        musteri_s = self._nz_str(musteri)

        # Zaten sevk / teslim edildiyse
        if dt_sevk is not None:
            return f"zaten_teslim|{sipno_s}|{musteri_s}|{self._fmt_date(dt_sevk)}"

        # Teslime hazır (PAKETLEME var, SEVK yok) — bu dalı çağıran _find_ready_siparis_no zaten yakalar
        if dt_paketleme is not None:
            return ""

        # Hangi aşamada bekleniyor?
        stages = [
            ("ONAY",      bool(onay_val)),                           # metin dolu mu?
            ("KESIM",     dt_kesim    is not None),
            ("ETIKET",    dt_etiket   is not None),
            ("PALET",     str(palet_val or "").strip() not in ("", "0", "None")),
            ("TUTKAL",    dt_tutkal   is not None),
            ("MEMBRAN",   dt_membran  is not None),
            ("PAKETLEME", False),
        ]

        bekleyen = "ONAY"
        for asama, tamamlandi in stages:
            if not tamamlandi:
                bekleyen = asama
                break

        return f"bekliyor|{sipno_s}|{musteri_s}|{bekleyen}"

    def _open_delivery_from_search(self, force: bool = False) -> bool:
        raw = self.var_ara.get().strip()
        sip_no = self._find_ready_siparis_no(raw)

        if sip_no:
            if not force and sip_no == self._last_auto_open_siparis_no:
                return False
            self._last_auto_open_siparis_no = sip_no
            self._open_delivery_form(sip_no)
            return True

        # Sipariş hazır değil — aşama mesajı göster
        normalized = self._extract_sip_no_from_scan(raw)
        if len(normalized) < 6:
            return False

        asama_bilgisi = self._get_siparis_asama_mesaji(normalized)
        if not asama_bilgisi:
            # Sistemde yoksa sadece listeyi yenile
            return False

        parts = asama_bilgisi.split("|")
        durum = parts[0] if parts else ""

        if durum == "zaten_teslim":
            sipno_s   = parts[1] if len(parts) > 1 else normalized
            musteri_s = parts[2] if len(parts) > 2 else ""
            tarih_s   = parts[3] if len(parts) > 3 else ""
            messagebox.showinfo(
                "Zaten Teslim Edildi",
                f"Sipariş #{sipno_s} daha önce teslim edilmiş.\n\n"
                f"Müşteri : {musteri_s}\n"
                f"Olası teslim tarihi: {tarih_s}",
                parent=self,
            )
            return True

        if durum == "bekliyor":
            sipno_s   = parts[1] if len(parts) > 1 else normalized
            musteri_s = parts[2] if len(parts) > 2 else ""
            asama_key = parts[3] if len(parts) > 3 else "?"
            asama_label = self._ASAMA_LABELS.get(asama_key, asama_key)
            messagebox.showwarning(
                "Teslime Hazır Değil",
                f"Sipariş #{sipno_s} henüz teslime hazır değil.\n\n"
                f"Müşteri  : {musteri_s}\n"
                f"Şu anda  : {asama_label} aşamasında bekliyor.",
                parent=self,
            )
            return True

        return False

    def _extract_sip_no_from_scan(self, scan: str) -> str:
        s = (scan or "").strip()
        if not s: 
            return ""
        m = re.search(r"(\d{6,})", s)
        return m.group(1) if m else "".join(c for c in s if c.isdigit())

    def _parse_date_only(self, val):
        if not val:
            return None
        try:
            if isinstance(val, datetime):
                return val.date()
            if isinstance(val, date):
                return val
            s = str(val).strip()
            if not s:
                return None
            samples = [s, s[:19], s[:16], s[:10]]
            for sample in samples:
                for fmt in (
                    "%d.%m.%Y %H:%M:%S",
                    "%d.%m.%Y %H:%M",
                    "%d.%m.%y %H:%M",
                    "%d.%m.%Y",
                    "%d.%m.%y",
                    "%Y-%m-%d %H:%M:%S",
                    "%Y-%m-%d %H:%M",
                    "%Y-%m-%d",
                ):
                    try:
                        return datetime.strptime(sample, fmt).date()
                    except Exception:
                        pass
        except Exception:
            pass
        return None

    def _teslim_gun_kalan(self, teslim_tarih, today=None):
        teslim_date = self._parse_date_only(teslim_tarih)
        if not teslim_date:
            return None
        ref_day = today or date.today()
        return (teslim_date - ref_day).days

    def _update_ticker_messages(self, messages):
        default_text = "TESLİME HAZIR SİPARİŞLERİ TESLİM EDERKEN BARKOD OKUTUNUZ."
        if not messages:
            messages = [default_text]
        full_text = "   |   ".join(messages)
        self._ticker_text = full_text + "     " + full_text
        self._ticker_pos = 1400
        self._ticker_running = True
        if self._ticker_job:
            try:
                self.after_cancel(self._ticker_job)
            except Exception:
                pass
            self._ticker_job = None
        try:
            if self._ticker_canvas and self._ticker_canvas.winfo_exists():
                self._ticker_canvas.delete("all")
                self._ticker_canvas.create_text(
                    self._ticker_pos, 17, text=self._ticker_text,
                    fill="#f1c40f", font=("Segoe UI", 11, "bold"), anchor="w"
                )
        except Exception:
            return
        self._ticker_job = self.after(40, self._animate_ticker)

    def _animate_ticker(self):
        if not self._ticker_running:
            return
        try:
            if not self._ticker_canvas or not self._ticker_canvas.winfo_exists():
                return
            self._ticker_pos -= 2
            text_width = max(len(self._ticker_text) * 7, 1)
            if self._ticker_pos < -text_width:
                self._ticker_pos = 1400
            self._ticker_canvas.delete("all")
            self._ticker_canvas.create_text(
                self._ticker_pos, 17, text=self._ticker_text,
                fill="#f1c40f", font=("Segoe UI", 11, "bold"), anchor="w"
            )
            self._ticker_job = self.after(40, self._animate_ticker)
        except Exception:
            self._ticker_running = False
            self._ticker_job = None

    def _close(self):
        self._ticker_running = False
        if self._search_auto_job:
            try:
                self.after_cancel(self._search_auto_job)
            except Exception:
                pass
            self._search_auto_job = None
        if self._ticker_job:
            try:
                self.after_cancel(self._ticker_job)
            except Exception:
                pass
            self._ticker_job = None
        try:
            self.destroy()
        except Exception:
            pass

    def _nz_str(self, val): 
        return "" if val is None else str(val)
    def _nz_int(self, val):
        try: 
            return int(float(str(val).replace(",",".")))
        except (ValueError, TypeError): 
            return 0
    def _fmt_date(self, val):
        return fmt_date(val)


if __name__ == "__main__":
    # Test amaçlı (gerçek uygulamada kullanılmaz)
    root = tk.Tk()
    root.withdraw()
    from core.db_manager import DatabaseManager
    db = DatabaseManager()
    form = TeslimeHazirForm(root, db)
    root.mainloop()
