# ui/admin_stage_reset_form.py
# MDS CRM — Admin: Sipariş Aşama Kaldırma Formu
# Onay / Kesim / Etiket+Palet / Membran / Paket / Teslim sıfırlama
# Kural: Sonraki aşama doluysa kaldırılamaz.

import tkinter as tk
from tkinter import messagebox
import logging
from datetime import datetime

logger = logging.getLogger(__name__)

# ── Aşama tanımları ──────────────────────────────────────────────────────────
# her aşama:  label, renk, NULL yapılacak kolonlar, "engel" kontrol sorgusu
STAGES = [
    {
        "key":   "onay",
        "label": "✅  Sipariş Onayı",
        "color": "#27ae60",
        "desc":  "ONAY, ONAYTARIHI, ONAY_DT kolonları sıfırlanır.\nFirebird SATISLAR kaydı da silinir.",
        # SET listesi
        "clear_sql": """
            UPDATE SIPARISLER
            SET ONAY=NULL, ONAYTARIHI=NULL, ONAY_DT=NULL
            WHERE SIPARISNO=?
        """,
        # Bu aşama kaldırılamaz eğer:
        "block_check": "SELECT 1 FROM SIPARISLER WHERE SIPARISNO=? AND (KESIM IS NOT NULL AND KESIM <> '' OR KESIM_Tarih IS NOT NULL)",
        "block_msg":  "Kesim aşaması tamamlanmış — önce Kesim kaldırılmalı.",
        "firebird_delete": True,  # Firebird SATISLAR kaydını sil
    },
    {
        "key":   "kesim",
        "label": "✂️  Kesim",
        "color": "#2980b9",
        "desc":  "KESIM, KESIM_Tarih kolonları sıfırlanır.",
        "clear_sql": """
            UPDATE SIPARISLER
            SET KESIM=NULL, KESIM_Tarih=NULL
            WHERE SIPARISNO=?
        """,
        "block_check": "SELECT 1 FROM SIPARISLER WHERE SIPARISNO=? AND (ETIKETTARIH IS NOT NULL AND ETIKETTARIH <> '' OR ETIKETTARIH_Tarih IS NOT NULL)",
        "block_msg":  "Etiket/Palet aşaması tamamlanmış — önce Etiket kaldırılmalı.",
        "firebird_delete": False,
    },
    {
        "key":   "etiket",
        "label": "🏷️  Etiket / Palet",
        "color": "#8e44ad",
        "desc":  "ETIKETTARIH, ETIKETTARIH_Tarih, TUTKAL, TUTKAL_Tarih, PALET kolonları sıfırlanır.",
        "clear_sql": """
            UPDATE SIPARISLER
            SET ETIKETTARIH=NULL, ETIKETTARIH_Tarih=NULL,
                TUTKAL=NULL, TUTKAL_Tarih=NULL,
                PALET=NULL
            WHERE SIPARISNO=?
        """,
        "block_check": "SELECT 1 FROM SIPARISLER WHERE SIPARISNO=? AND (MEMBRAN IS NOT NULL AND MEMBRAN <> '' OR MEMBRAN_Tarih IS NOT NULL)",
        "block_msg":  "Membran aşaması tamamlanmış — önce Membran kaldırılmalı.",
        "firebird_delete": False,
    },
    {
        "key":   "membran",
        "label": "⚙️  Membran (Presleme)",
        "color": "#d35400",
        "desc":  "MEMBRAN, MEMBRAN_Tarih kolonları sıfırlanır.",
        "clear_sql": """
            UPDATE SIPARISLER
            SET MEMBRAN=NULL, MEMBRAN_Tarih=NULL
            WHERE SIPARISNO=?
        """,
        "block_check": "SELECT 1 FROM SIPARISLER WHERE SIPARISNO=? AND (PAKETLEME IS NOT NULL AND PAKETLEME <> '' OR PAKETLEME_Tarih IS NOT NULL)",
        "block_msg":  "Paketleme aşaması tamamlanmış — önce Paket kaldırılmalı.",
        "firebird_delete": False,
    },
    {
        "key":   "paket",
        "label": "📦  Paketleme",
        "color": "#16a085",
        "desc":  "PAKETLEME, PAKETLEME_Tarih, PKADET kolonları sıfırlanır.",
        "clear_sql": """
            UPDATE SIPARISLER
            SET PAKETLEME=NULL, PAKETLEME_Tarih=NULL, PKADET=NULL
            WHERE SIPARISNO=?
        """,
        "block_check": "SELECT SEVKTARIHI FROM SIPARISLER WHERE SIPARISNO=? AND SEVKTARIHI IS NOT NULL AND SEVKTARIHI <> ''",
        "block_msg":  "Teslim/Sevk aşaması tamamlanmış — önce Teslim kaldırılmalı.",
        "firebird_delete": False,
    },
    {
        "key":   "teslim",
        "label": "🚚  Teslim / Sevk",
        "color": "#7f8c8d",
        "desc":  "SEVKTARIHI, SEVKTARIHI_Tarih, KARGO, TESLIMAT kolonları sıfırlanır.\n(Son aşama — her zaman kaldırılabilir.)",
        "clear_sql": """
            UPDATE SIPARISLER
            SET SEVKTARIHI=NULL, SEVKTARIHI_Tarih=NULL,
                KARGO=NULL, TESLIMAT=NULL
            WHERE SIPARISNO=?
        """,
        "block_check": None,   # Son aşama — engel yok
        "block_msg":  None,
        "firebird_delete": False,
    },
]

# Aşama durum sorgusunu oluşturmak için kullanılan kontrol kolonları
STAGE_STATUS_SQL = """
    SELECT
        ONAY,         ONAY_DT,
        KESIM,        KESIM_Tarih,
        ETIKETTARIH,  ETIKETTARIH_Tarih,
        MEMBRAN,      MEMBRAN_Tarih,
        PAKETLEME,    PAKETLEME_Tarih,
        SEVKTARIHI,   SEVKTARIHI_Tarih,
        MUSTERI,
        SIPARISNO
    FROM SIPARISLER
    WHERE SIPARISNO = ?
"""


class AdminStageResetForm(tk.Toplevel):
    """Admin sipariş aşama sıfırlama formu."""

    BG        = "#1e2a35"
    PANEL_BG  = "#2c3e50"
    HDR_BG    = "#17202a"
    FG_MAIN   = "#ecf0f1"
    FG_SUB    = "#95a5a6"
    ACCENT    = "#3498db"

    def __init__(self, parent, db_manager):
        super().__init__(parent)
        try:
            self.withdraw()
        except Exception:
            pass
        self.db = db_manager
        self.title("Admin — Sipariş Aşama Kaldırma")
        self.configure(bg=self.BG)
        self.resizable(True, True)
        try:
            self.state("zoomed")
        except Exception:
            self.geometry(f"{self.winfo_screenwidth()}x{self.winfo_screenheight()}+0+0")
        self.minsize(900, 600)
        self.grab_set()

        self._current_sip   = None   # seçili sipariş no
        self._current_info  = {}     # sipariş satır verisi
        self._stage_btns    = {}     # stage key → button
        self._stage_frames  = {}     # stage key → frame
        self._log_lines     = []     # işlem logu

        self._build()

    # ══════════════════════════════════════════════════════════════
    # UI İNŞA
    # ══════════════════════════════════════════════════════════════
    def _build(self):
        # ── Başlık ──
        hdr = tk.Frame(self, bg=self.HDR_BG, height=56)
        hdr.pack(fill="x"); hdr.pack_propagate(False)
        tk.Label(hdr, text="🔧  SİPARİŞ AŞAMA YÖNETİMİ",
                 font=("Segoe UI", 14, "bold"), fg=self.ACCENT, bg=self.HDR_BG
                 ).pack(side="left", padx=16, pady=12)
        tk.Label(hdr, text="⚠ Yalnızca Admin",
                 font=("Segoe UI", 10), fg="#e74c3c", bg=self.HDR_BG
                 ).pack(side="right", padx=16)

        # ── Arama çubuğu ──
        search_bar = tk.Frame(self, bg=self.PANEL_BG, height=48)
        search_bar.pack(fill="x", padx=0, pady=(0, 1))
        search_bar.pack_propagate(False)

        tk.Label(search_bar, text="Sipariş No:", font=("Segoe UI", 10),
                 fg=self.FG_SUB, bg=self.PANEL_BG).pack(side="left", padx=(20, 6))
        self.var_sipno = tk.StringVar()
        ent = tk.Entry(search_bar, textvariable=self.var_sipno,
                       font=("Segoe UI", 12), width=16,
                       bg="#34495e", fg="white", insertbackground="white",
                       relief="flat", bd=0)
        ent.pack(side="left", ipady=5, padx=(0, 10))
        ent.bind("<Return>", lambda e: self._ara())

        tk.Button(search_bar, text="🔍 Getir",
                  font=("Segoe UI", 10, "bold"), bg=self.ACCENT, fg="white",
                  relief="flat", padx=14, pady=4, cursor="hand2",
                  command=self._ara).pack(side="left")

        # Sipariş bilgi etiketi
        self.lbl_sip_info = tk.Label(search_bar, text="— henüz sipariş seçilmedi —",
                                      font=("Segoe UI", 10), fg=self.FG_SUB,
                                      bg=self.PANEL_BG)
        self.lbl_sip_info.pack(side="left", padx=20)

        # ── Ana gövde: sol aşama paneli + sağ log ──
        body = tk.Frame(self, bg=self.BG)
        body.pack(fill="both", expand=True, padx=12, pady=10)

        # Sol: aşama butonları
        left = tk.Frame(body, bg=self.BG)
        left.pack(side="left", fill="both", expand=True, padx=(0, 8))

        tk.Label(left, text="AŞAMA İŞLEMLERİ",
                 font=("Segoe UI", 10, "bold"), fg=self.FG_SUB,
                 bg=self.BG).pack(anchor="w", pady=(0, 8))

        for stage in STAGES:
            self._build_stage_row(left, stage)

        # Sağ: işlem logu
        right = tk.Frame(body, bg=self.PANEL_BG, width=340)
        right.pack(side="right", fill="y")
        right.pack_propagate(False)

        tk.Label(right, text="📋  İŞLEM LOGU",
                 font=("Segoe UI", 10, "bold"), fg=self.FG_SUB,
                 bg=self.PANEL_BG).pack(anchor="w", padx=12, pady=(10, 4))

        log_frame = tk.Frame(right, bg=self.PANEL_BG)
        log_frame.pack(fill="both", expand=True, padx=8, pady=(0, 10))
        self.log_text = tk.Text(log_frame,
                                 font=("Consolas", 9), bg="#1a252f", fg="#1abc9c",
                                 relief="flat", wrap="word", state="disabled",
                                 insertbackground="white")
        log_vsb = tk.Scrollbar(log_frame, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=log_vsb.set)
        log_vsb.pack(side="right", fill="y")
        self.log_text.pack(fill="both", expand=True)

        tk.Button(right, text="🗑 Logu Temizle",
                  font=("Segoe UI", 8), bg="#2c3e50", fg=self.FG_SUB,
                  relief="flat", padx=10, pady=3,
                  command=self._clear_log).pack(pady=(0, 8))

        ent.focus_set()

    def _build_stage_row(self, parent, stage: dict):
        """Her aşama için kart satırı oluştur."""
        key   = stage["key"]
        color = stage["color"]

        card = tk.Frame(parent, bg=self.PANEL_BG, pady=10)
        card.pack(fill="x", pady=5)
        self._stage_frames[key] = card

        # Sol: renkli gösterge + başlık
        indicator = tk.Frame(card, bg=color, width=6)
        indicator.pack(side="left", fill="y")

        info = tk.Frame(card, bg=self.PANEL_BG)
        info.pack(side="left", fill="both", expand=True, padx=12)

        tk.Label(info, text=stage["label"],
                 font=("Segoe UI", 11, "bold"), fg="white",
                 bg=self.PANEL_BG).pack(anchor="w")
        tk.Label(info, text=stage["desc"],
                 font=("Segoe UI", 8), fg=self.FG_SUB,
                 bg=self.PANEL_BG, justify="left").pack(anchor="w")

        # Sağ: durum etiketi + buton
        right_area = tk.Frame(card, bg=self.PANEL_BG)
        right_area.pack(side="right", padx=12)

        lbl_durum = tk.Label(right_area, text="— seçilmedi —",
                              font=("Segoe UI", 9), fg=self.FG_SUB,
                              bg=self.PANEL_BG)
        lbl_durum.pack(anchor="e")

        btn = tk.Button(right_area,
                        text="❌ Kaldır",
                        font=("Segoe UI", 10, "bold"),
                        bg="#c0392b", fg="white",
                        relief="flat", padx=16, pady=6,
                        cursor="hand2",
                        state="disabled",
                        command=lambda s=stage: self._kaldir(s))
        btn.pack(anchor="e", pady=(4, 0))

        self._stage_btns[key] = {"btn": btn, "lbl": lbl_durum}

    # ══════════════════════════════════════════════════════════════
    # VERİ & İŞLEM
    # ══════════════════════════════════════════════════════════════
    def _ara(self):
        sipno = self.var_sipno.get().strip()
        if not sipno:
            messagebox.showwarning("Uyarı", "Sipariş No giriniz.", parent=self)
            return

        try:
            conn = self.db.get_sql_conn()
            cur  = None
            cur  = conn.cursor()
            try:
                cur.execute(STAGE_STATUS_SQL, (sipno,))
                row = cur.fetchone()
                if not row:
                    messagebox.showwarning("Bulunamadı",
                                           f"{sipno} nolu sipariş bulunamadı.", parent=self)
                    self._reset_ui()
                    return

                col_names  = [c[0].upper() for c in cur.description]
                self._current_info = dict(zip(col_names, row))
                self._current_sip  = str(self._current_info.get("SIPARISNO", sipno))
            finally:
                if cur:
                    cur.close()

            musteri = self._current_info.get("MUSTERI", "")
            self.lbl_sip_info.config(
                text=f"✅  Sipariş: {self._current_sip}   |   Müşteri: {musteri}",
                fg="#2ecc71")

            self._update_stage_buttons()
            self._log(f"Sipariş getirildi: {self._current_sip} / {musteri}")

        except Exception as e:
            logger.exception("Sipariş arama hatası")
            messagebox.showerror("Hata", f"Arama hatası:\n{e}", parent=self)

    def _update_stage_buttons(self):
        """Her aşama butonunu sipariş durumuna göre aktif/pasif yap."""
        info = self._current_info

        def dolu(*cols) -> bool:
            """Verilen kolonlardan en az biri doluysa True döner."""
            for col in cols:
                v = info.get(col)
                if v is not None and str(v).strip():
                    return True
            return False

        # Text ve datetime kolonların ikisi de kontrol ediliyor
        status_map = {
            "onay":   dolu("ONAY", "ONAY_DT"),
            "kesim":  dolu("KESIM", "KESIM_Tarih"),
            "etiket": dolu("ETIKETTARIH", "ETIKETTARIH_Tarih"),
            "membran":dolu("MEMBRAN", "MEMBRAN_Tarih"),
            "paket":  dolu("PAKETLEME", "PAKETLEME_Tarih"),
            "teslim": dolu("SEVKTARIHI", "SEVKTARIHI_Tarih"),
        }

        # Gösterim için öncelikli kolon (text > datetime)
        label_map = {
            "onay":   ("ONAY",       "ONAY_DT"),
            "kesim":  ("KESIM",      "KESIM_Tarih"),
            "etiket": ("ETIKETTARIH","ETIKETTARIH_Tarih"),
            "membran":("MEMBRAN",    "MEMBRAN_Tarih"),
            "paket":  ("PAKETLEME",  "PAKETLEME_Tarih"),
            "teslim": ("SEVKTARIHI", "SEVKTARIHI_Tarih"),
        }

        for stage in STAGES:
            key    = stage["key"]
            widget = self._stage_btns[key]
            btn    = widget["btn"]
            lbl    = widget["lbl"]

            # Gösterim için ilk dolu kolonu bul
            cols = label_map.get(key, ())
            val  = next((info[c] for c in cols if info.get(c) and str(info[c]).strip()), "")

            if status_map[key]:
                val_str = str(val).strip()[:30]
                lbl.config(text=f"✔ Dolu: {val_str}", fg="#2ecc71")
                btn.config(state="normal", bg="#c0392b")
            else:
                lbl.config(text="○ Boş (zaten kaldırılmış)", fg="#7f8c8d")
                btn.config(state="disabled", bg="#555")

    def _reset_ui(self):
        self._current_sip  = None
        self._current_info = {}
        self.lbl_sip_info.config(text="— henüz sipariş seçilmedi —", fg=self.FG_SUB)
        for key, widget in self._stage_btns.items():
            widget["btn"].config(state="disabled", bg="#555")
            widget["lbl"].config(text="— seçilmedi —", fg=self.FG_SUB)

    def _kaldir(self, stage: dict):
        if not self._current_sip:
            messagebox.showwarning("Uyarı", "Önce sipariş getiriniz.", parent=self)
            return

        sipno = self._current_sip

        # ── Engel kontrolü ──────────────────────────────────────
        if stage["block_check"]:
            try:
                conn = self.db.get_sql_conn()
                cur  = None
                cur  = conn.cursor()
                try:
                    cur.execute(stage["block_check"], (sipno,))
                    row = cur.fetchone()
                finally:
                    if cur:
                        cur.close()
                if row:
                    messagebox.showwarning("İşlem Engellendi",
                                           stage["block_msg"], parent=self)
                    self._log(f"ENGEL [{stage['label']}] {sipno}: {stage['block_msg']}")
                    return
            except Exception as e:
                messagebox.showerror("Hata", f"Kontrol sorgusu hatası:\n{e}", parent=self)
                return

        # ── Onay sorusu ─────────────────────────────────────────
        extra_warn = ""
        if stage["firebird_delete"]:
            extra_warn = "\n\n⚠ Firebird SATISLAR kaydı da silinecek!"
        if not messagebox.askyesno(
            "Onayla",
            f"{sipno} nolu sipariş için\n\n"
            f"  {stage['label']}\n\naşaması kaldırılsın mı?{extra_warn}",
            parent=self
        ):
            return

        # ── SQL Server güncelle ──────────────────────────────────
        try:
            conn = self.db.get_sql_conn()
            cur  = None
            cur  = conn.cursor()
            try:
                cur.execute(stage["clear_sql"].strip(), (sipno,))
                affected = cur.rowcount
                conn.commit()
            finally:
                if cur:
                    cur.close()
            self._log(f"✓ [{stage['label']}] {sipno} sıfırlandı. ({affected} satır)")
        except Exception as e:
            logger.exception("Aşama kaldırma hatası")
            messagebox.showerror("Hata", f"SQL hatası:\n{e}", parent=self)
            return

        # ── Firebird SATISLAR kaydını sil ────────────────────────
        if stage["firebird_delete"]:
            try:
                fb = getattr(self.db, "firebird_conn", None)
                if fb:
                    fbc = fb.cursor()
                    fbc.execute("DELETE FROM SATISLAR WHERE SATIS_NO = ?", (sipno,))
                    fb_affected = fbc.rowcount
                    fb.commit()
                    fbc.close()
                    self._log(f"✓ Firebird SATISLAR silindi: {sipno} ({fb_affected} kayıt)")
                else:
                    self._log("⚠ Firebird bağlantısı yok — SATISLAR silinemedi.")
            except Exception as e:
                logger.exception("Firebird silme hatası")
                self._log(f"✗ Firebird hatası: {e}")
                messagebox.showwarning(
                    "Firebird Uyarı",
                    f"SQL Server güncellendi, ancak Firebird hatası:\n{e}",
                    parent=self
                )

        messagebox.showinfo(
            "Tamamlandı",
            f"{sipno} nolu sipariş için\n{stage['label']}\naşaması başarıyla kaldırıldı.",
            parent=self
        )

        # ── Sipariş durumunu yenile ──────────────────────────────
        self._ara()

    # ══════════════════════════════════════════════════════════════
    # LOG
    # ══════════════════════════════════════════════════════════════
    def _log(self, msg: str):
        ts = datetime.now().strftime("%H:%M:%S")
        line = f"[{ts}] {msg}\n"
        self.log_text.config(state="normal")
        self.log_text.insert("end", line)
        self.log_text.see("end")
        self.log_text.config(state="disabled")
        logger.info("StageReset: %s", msg)

    def _clear_log(self):
        self.log_text.config(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.config(state="disabled")