"""
ui/siparis_takip.py

MDS Sipariş Durum Takibi - tkinter versiyonu
"""

import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import logging
import time
from typing import List
from datetime import datetime, date, timedelta
from threading import Thread
import os
from ui.ui_helpers import fmt_date

from models.project_model import (
    Siparis, SiparisAsama, AsamaDurumu, 
    ASAMA_KOLON_SIRASI
)

logger = logging.getLogger(__name__)


_ASAMA_BASLIK_UZUN = {
    "onay": "Onay",
    "kesim": "Kesim",
    "etiket": "Etiket",
    "palet": "Palet",
    "tutkal": "Tutkal ve membran pres",
    "membran": "Membran",
    "paket": "Paketleme",
    "sevk": "Sevk ve teslim",
}


def _asama_val_dolu(val) -> bool:
    """ORG-07 FIX: Aşama tarih değerinin gerçekten dolu olup olmadığını kontrol et.
    None, boş string, 'None' string'i ve 1900-01-01 gibi sahte tarihleri reddeder."""
    if val is None:
        return False
    if isinstance(val, (datetime, date)):
        # 1900-01-01 sahte tarih kontrolü
        fake_date = date(1900, 1, 1)
        d = val.date() if isinstance(val, datetime) else val
        return d != fake_date
    s = str(val).strip()
    if s in ("", "None", "NULL", "null"):
        return False
    # '1900-01-01' string formatı
    if s.startswith("1900-01-01") or s.startswith("01.01.1900"):
        return False
    return True


# ============================================================
# SİPARİŞ DURUM TAKİP TABLOSU (tkinter Treeview)
# ============================================================

class SiparisTakipTable(ttk.Frame):
    """Sipariş aşama takip tablosu - tkinter Treeview"""
    
    def __init__(self, parent, on_select=None, on_asama_guncelle=None, **kwargs):
        super().__init__(parent, **kwargs)

        self.on_select = on_select
        self.on_asama_guncelle = on_asama_guncelle
        
        # Treeview oluştur
        columns = ["sip_no", "model", "renk", "renk2", "musteri", "sip_t", "teslim_t", "adet", "m2"]
        # Aşama kolonları ekle
        # ORG-08: Paketleme ile Sevk/Teslim arasına ayrıca paket sayısı kolonu eklendi.
        for a in ASAMA_KOLON_SIRASI:
            columns.append(a["key"])
            if a.get("key") == "paket":
                columns.append("pkadet")
        
        self.tree = ttk.Treeview(self, columns=columns, show="headings", selectmode="browse")
        
        # Scrollbar
        vsb = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        hsb = ttk.Scrollbar(self, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        
        # Grid layout
        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)
        
        # Kolon başlıkları
        self.tree.heading("sip_no", text="Sipariş numarası")
        self.tree.heading("model", text="Model")
        self.tree.heading("renk", text="Renk")
        self.tree.heading("renk2", text="Renk 2")
        self.tree.heading("musteri", text="Müşteri")
        self.tree.heading("sip_t", text="Sipariş tarihi")
        self.tree.heading("teslim_t", text="Olası teslim tarihi")
        self.tree.heading("adet", text="Adet")
        self.tree.heading("m2", text="Metre kare")
        
        # Aşama kolon başlıkları
        for a in ASAMA_KOLON_SIRASI:
            self.tree.heading(a["key"], text=_ASAMA_BASLIK_UZUN.get(a["key"], a["ad"]))
            if a.get("key") == "paket":
                self.tree.heading("pkadet", text="Paket adedi")
        
        # Kolon genişlikleri
        self.tree.column("sip_no", width=115, anchor="center")
        self.tree.column("model", width=80, anchor="center")
        self.tree.column("renk", width=120, anchor="center")
        self.tree.column("renk2", width=100, anchor="center")
        self.tree.column("musteri", width=150, anchor="w")
        self.tree.column("sip_t", width=120, anchor="center")
        self.tree.column("teslim_t", width=150, anchor="center")
        self.tree.column("adet", width=50, anchor="center")
        self.tree.column("m2", width=90, anchor="center")
        
        for a in ASAMA_KOLON_SIRASI:
            self.tree.column(a["key"], width=125, anchor="center")
            if a.get("key") == "paket":
                self.tree.column("pkadet", width=95, anchor="center")
        
        # Tag'ler (renkler için)
        self.tree.tag_configure("bekliyor", background="#fff3cd")
        self.tree.tag_configure("bekliyor_gun", background="#ffeeba")
        self.tree.tag_configure("devam", background="#cce5ff")
        self.tree.tag_configure("tamam", background="#d4edda")
        self.tree.tag_configure("gecikti", background="#f8d7da")
        
        # Seçim olayı
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        # Çift tıklama — aşama güncelleme
        self.tree.bind("<Double-1>", self._on_double_click)

    def _on_select(self, event):
        """Seçim değiştiğinde"""
        try:
            selected = self.tree.selection()
            if selected and self.on_select:
                item = self.tree.item(selected[0])
                self.on_select(item["values"])
        except Exception:
            logger.exception("Seçim hatası")

    def _on_double_click(self, event):
        """Aşama hücresine çift tıklandığında aşama güncelleme dialogu aç."""
        try:
            region = self.tree.identify_region(event.x, event.y)
            if region != "cell":
                return
            col_id  = self.tree.identify_column(event.x)
            row_id  = self.tree.identify_row(event.y)
            if not row_id:
                return
            col_idx = int(col_id.replace("#", "")) - 1
            all_cols = list(self.tree["columns"])
            if col_idx < 0 or col_idx >= len(all_cols):
                return
            col_key = all_cols[col_idx]
            # Sadece aşama kolonlarına tıklandıysa işlem yap
            asama_keys = [a["key"] for a in ASAMA_KOLON_SIRASI]
            if col_key not in asama_keys:
                return
            values = self.tree.item(row_id, "values")
            sip_no = str(values[0]) if values else ""
            if self.on_asama_guncelle:
                self.on_asama_guncelle(sip_no, col_key)
        except Exception:
            logger.exception("Çift tıklama hatası")
    
    def _build_tree_row(self, siparis: Siparis, _sonraki: dict):
        """Siparis nesnesini Treeview değerlerine ve tag'e çevirir."""
        values = [
            str(siparis.siparis_no) if siparis.siparis_no else "",
            str(siparis.model) if siparis.model else "",
            str(siparis.renk) if siparis.renk else "",
            str(siparis.renk2) if siparis.renk2 else "",
            str(siparis.musteri_adi) if siparis.musteri_adi else "",
            fmt_date(siparis.siparis_tarihi) if siparis.siparis_tarihi else "-",
            fmt_date(siparis.teslim_tarihi) if siparis.teslim_tarihi else "-",
            siparis.adet if siparis.adet is not None else 0,
            f"{siparis.metrekare:.2f}" if siparis.metrekare else "0.00",
        ]

        tags = []
        for a in ASAMA_KOLON_SIRASI:
            key = a["key"]
            try:
                asama = siparis.asamalar.get(key, SiparisAsama())
                if asama:
                    metin = asama.gorunen_metin.replace("\n", " ") if asama.gorunen_metin else "-"

                    if asama.durum == AsamaDurumu.TAMAMLANDI:
                        sonraki_key = _sonraki.get(key)
                        if sonraki_key:
                            sonraki_asama = siparis.asamalar.get(sonraki_key)
                            if sonraki_asama and sonraki_asama.durum in (
                                    AsamaDurumu.BEKLIYOR, AsamaDurumu.BEKLIYOR_GUN):
                                gun = sonraki_asama.bekleyen_gun
                                if gun > 0:
                                    metin += f"  ⚠{gun}g"

                    values.append(metin)

                    if asama.durum == AsamaDurumu.BEKLIYOR:
                        tags.append("bekliyor")
                    elif asama.durum == AsamaDurumu.BEKLIYOR_GUN:
                        tags.append("bekliyor_gun")
                    elif asama.durum == AsamaDurumu.DEVAM_EDIYOR:
                        tags.append("devam")
                    elif asama.durum == AsamaDurumu.TAMAMLANDI:
                        tags.append("tamam")
                    elif asama.durum == AsamaDurumu.GECIKTI:
                        tags.append("gecikti")
                else:
                    values.append("-")
            except Exception:
                values.append("HATA")

            # Paketleme kolonu ile Sevk/Teslim arasına paket sayısı yazılır.
            if key == "paket":
                try:
                    pkadet = int(round(float(getattr(siparis, "pkadet", 0) or 0)))
                except Exception:
                    pkadet = 0
                values.append(pkadet if pkadet else "")
        return values, (tags[0] if tags else "")

    def load_siparisler(self, siparisler: List[Siparis], batch_size: int = 250, on_done=None, on_progress=None):
        """Siparişleri tabloya yükle.

        2000+ satırda UI donmasın diye Treeview insert işlemi parça parça yapılır.
        """
        _sonraki = {}
        for a in ASAMA_KOLON_SIRASI:
            if a["onceki"]:
                _sonraki[a["onceki"]] = a["key"]

        try:
            token = getattr(self, "_load_token", 0) + 1
            self._load_token = token

            try:
                self.tree.delete(*self.tree.get_children())
            except Exception:
                for item in self.tree.get_children():
                    self.tree.delete(item)

            rows = list(siparisler or [])
            total = len(rows)
            batch_size = max(50, int(batch_size or 250))

            def _insert_range(start_idx: int = 0):
                if token != getattr(self, "_load_token", None):
                    return
                end_idx = min(start_idx + batch_size, total)
                for i in range(start_idx, end_idx):
                    try:
                        values, tag = self._build_tree_row(rows[i], _sonraki)
                        self.tree.insert("", "end", values=values, tags=(tag,) if tag else ())
                    except Exception:
                        logger.debug("Sipariş satırı eklenemedi", exc_info=True)

                if callable(on_progress):
                    try:
                        on_progress(end_idx, total)
                    except Exception:
                        pass

                if end_idx < total:
                    try:
                        self.after(1, lambda n=end_idx: _insert_range(n))
                    except Exception:
                        _insert_range(end_idx)
                else:
                    if callable(on_done):
                        try:
                            on_done()
                        except Exception:
                            pass

            _insert_range(0)

        except Exception:
            logger.exception("Tablo yükleme hatası")
            raise

# ============================================================
# DETAY PANEL (YATAY DURUM ÇUBUĞU EKLENDİ)
# ============================================================

class SiparisDetayPanel(tk.Frame):
    """Sipariş zaman çizelgesi — aşamalar madde madde, tarihlerle + aktif satır seslendirme."""

    # Aşama tanımları: (key, ekran_adı, ikon, pkadet_göster)
    _ASAMA_TANIM = [
        ("onay_bekliyor", "Onay bekliyor",          "📋", False),
        ("onay",    "Onaylandı",                    "✅", False),
        ("kesim",   "Siensi kesimde kesildi",       "⚙️", False),
        ("etiket",  "Etiket ve palet yapıldı",      "🏷️", False),
        ("tutkal",  "Tutkal ve membran preslendi",  "🔧", False),
        ("paket",   "Paketlendi",                   "📦", True),
        ("sevk",    "Teslim edildi",                "🚚", False),
    ]

    # Tamamlanan aşama → bir sonraki aşamanın (asamalar key'i, gösterim adı)
    _SONRAKI_ASAMA = {
        "onay":   ("kesim",  "siensi kesim"),
        "kesim":  ("etiket", "etiket ve palet"),
        "etiket": ("tutkal", "tutkal ve membran"),
        "tutkal": ("paket",  "paketleme"),
        "paket":  ("sevk",   "sevk ve teslim"),
    }

    _ONCEKI_ASAMA = {
        "kesim": "onay",
        "etiket": "kesim",
        "tutkal": "etiket",
        "paket": "tutkal",
        "sevk": "paket",
    }

    _AKTIF_OKUMA_ADI = {
        "onay_bekliyor": "onay bekliyor",
        "onay": "onay bekliyor",
        "kesim": "siensi kesim bekliyor",
        "etiket": "etiket ve palet bekliyor",
        "tutkal": "tutkal ve membran bekliyor",
        "paket": "paketleme bekliyor",
        "sevk": "sevk ve teslim bekliyor",
    }

    def __init__(self, parent, **kwargs):
        super().__init__(parent, **kwargs)
        self.configure(bg="#0d1b2a", relief="flat")
        self._current_siparis = None
        self._active_speech_text = ""
        self._active_visual_key = ""

        # ── Başlık satırı ────────────────────────────────────────────────
        hdr = tk.Frame(self, bg="#1b2838", height=44)
        hdr.pack(fill="x")
        hdr.pack_propagate(False)

        self.btn_aktif_oku = tk.Button(
            hdr,
            text="🔊 Aktif Satırı Oku",
            command=self._speak_active_line,
            bg="#2563eb",
            fg="white",
            activebackground="#1d4ed8",
            activeforeground="white",
            font=("Segoe UI", 9, "bold"),
            relief="flat",
            padx=12,
            pady=5,
            cursor="hand2",
        )
        self.btn_aktif_oku.pack(side="right", padx=(6, 12), pady=8)

        self.lbl_baslik = tk.Label(
            hdr, text="📋  Sipariş seçin veya sipariş numarası yazın…",
            font=("Segoe UI", 11, "bold"),
            bg="#1b2838", fg="#1abc9c", anchor="w")
        self.lbl_baslik.pack(side="left", fill="x", expand=True, padx=14, pady=10)
        tk.Frame(self, bg="#1abc9c", height=2).pack(fill="x")

        # ── Zaman çizelgesi alanı ────────────────────────────────────────
        self._timeline_frame = tk.Frame(self, bg="#0d1b2a")
        self._timeline_frame.pack(fill="both", expand=True, padx=16, pady=10)
        self._row_widgets = []

    # ─────────────────────────────────────────────────────────────────────
    def _aktif_oku_button_config_safe(self, **kwargs):
        """
        Ses thread'i bittiginde popup kapanmis olabilir.
        Buton yoksa configure etmeye calismasin.
        """
        try:
            try:
                if not self.winfo_exists():
                    return
            except Exception:
                return

            btn = getattr(self, "btn_aktif_oku", None)
            if btn is None:
                return

            try:
                if not btn.winfo_exists():
                    return
            except Exception:
                return

            btn.configure(**kwargs)

        except tk.TclError:
            return
        except Exception:
            try:
                logger.debug("Aktif ses butonu guncellenemedi", exc_info=True)
            except Exception:
                pass

    def _aktif_oku_button_normal_safe(self):
        self._aktif_oku_button_config_safe(
            state="normal",
            text="🔊 Aktif Satırı Oku",
        )

    def _safe_panel_after(self, delay_ms, callback):
        """
        Popup kapanmissa after planlamasi yapma.
        """
        try:
            if not self.winfo_exists():
                return None
            return self.after(delay_ms, callback)
        except Exception:
            return None


    def _clear(self):
        for w in self._row_widgets:
            try:
                w.destroy()
            except Exception:
                pass
        self._row_widgets.clear()

    def _fmt(self, dt) -> str:
        if not dt:
            return "?"
        try:
            if isinstance(dt, datetime):
                return dt.strftime("%d.%m.%Y")
            if isinstance(dt, date):
                return dt.strftime("%d.%m.%Y")
            return str(dt)[:10]
        except Exception:
            return str(dt)

    def _days_since(self, dt) -> int:
        """Bir aşamanın bitiş tarihinden bugüne bekleme günü."""
        if not dt:
            return 0
        try:
            if isinstance(dt, datetime):
                d = dt.date()
            elif isinstance(dt, date):
                d = dt
            else:
                parsed = None
                for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%d.%m.%Y %H:%M", "%d.%m.%Y"):
                    try:
                        parsed = datetime.strptime(str(dt).strip(), fmt)
                        break
                    except Exception:
                        pass
                if not parsed:
                    return 0
                d = parsed.date()
            return max(0, (date.today() - d).days)
        except Exception:
            return 0

    def _asama_bitis(self, siparis, key: str):
        try:
            a = siparis.asamalar.get(key)
            return getattr(a, "bitis_tarihi", None) if a else None
        except Exception:
            return None

    def _wait_days_for_key(self, siparis, key: str, asama=None) -> int:
        """Aktif satır kaç gündür bekliyor? Önce asama.bekleyen_gun, sonra önceki aşama tarihi."""
        try:
            gun = int(getattr(asama, "bekleyen_gun", 0) or 0) if asama else 0
            if gun > 0:
                return gun
        except Exception:
            pass

        if key in ("onay_bekliyor", "onay"):
            return self._days_since(getattr(siparis, "siparis_tarihi", None))

        prev_key = self._ONCEKI_ASAMA.get(key)
        return self._days_since(self._asama_bitis(siparis, prev_key)) if prev_key else 0

    def _clean_for_speech(self, text: str) -> str:
        s = str(text or "")
        repl = {
            "#": "numara ",
            "|": ". ",
            "⚠": "dikkat",
            "✅": "",
            "📋": "",
            "⚙️": "",
            "🏷️": "",
            "🔧": "",
            "📦": "",
            "🚚": "",
            "m²": "metrekare",
            "m2": "metrekare",
            "CNC": "siensi kesim",
            "Siparis": "Sipariş",
        }
        for a, b in repl.items():
            s = s.replace(a, b)
        return " ".join(s.split())

    def _build_active_speech_text(self, siparis, key: str, asama_adi: str, bek_gun: int) -> str:
        sipno = str(getattr(siparis, "siparis_no", "") or "").strip()
        musteri = str(getattr(siparis, "musteri_adi", "") or "").strip()
        model = str(getattr(siparis, "model", "") or "").strip()
        renk = str(getattr(siparis, "renk", "") or "").strip()
        aktif_ad = self._AKTIF_OKUMA_ADI.get(key, asama_adi or "aktif aşama")

        if bek_gun > 0:
            bekleme = f"{bek_gun} gündür {aktif_ad}."
        else:
            bekleme = f"Bugün {aktif_ad}."

        parts = [
            f"Sipariş numarası {sipno}.",
        ]
        if musteri:
            parts.append(f"Müşteri {musteri}.")
        if model:
            parts.append(f"Model {model}.")
        if renk:
            parts.append(f"Renk {renk}.")
        parts.extend([
            f"Son aktif satır: {aktif_ad}.",
            bekleme,
        ])
        return self._clean_for_speech(" ".join(parts))

    def _speak_text_tr(self, text: str):
        if str(os.getenv("MODEKS_VOICE_ENABLED", "1")).strip().lower() in {"0", "false", "no", "off", "hayir", "hayır", "kapali", "kapalı"}:
            return
        if str(os.getenv("MDS_DARBOGAZ_SES", "1")).strip().lower() in {"0", "false", "no", "off", "hayir", "hayır", "kapali", "kapalı"}:
            return
        text = self._clean_for_speech(text)
        if not text:
            return

        def _warn(msg):
            try:
                messagebox.showwarning("Ses", msg, parent=self)
            except Exception:
                pass

        def _worker(speech_text: str):
            try:
                import asyncio
                import subprocess
                import tempfile
                import time as _time
                from pathlib import Path as _Path
                try:
                    import edge_tts
                except Exception:
                    _warn("edge-tts kurulu değil.\n\nProje klasöründeki KUR_EDGE_TTS_MP3_SES_FIX.bat dosyasını çalıştır.")
                    return
                tmp_dir = _Path(tempfile.gettempdir()) / "modeks_tts"
                tmp_dir.mkdir(parents=True, exist_ok=True)
                mp3_path = tmp_dir / f"modeks_aktif_satir_{int(_time.time() * 1000)}.mp3"
                async def _make_mp3():
                    communicate = edge_tts.Communicate(speech_text, voice="tr-TR-AhmetNeural", rate="-5%", volume="+0%")
                    await communicate.save(str(mp3_path))
                asyncio.run(_make_mp3())
                if not mp3_path.exists() or mp3_path.stat().st_size < 500:
                    _warn("Ses dosyası oluşturulamadı. İnternet bağlantısını kontrol et.")
                    return
                uri = mp3_path.resolve().as_uri().replace("'", "''")
                ps = f"""
Add-Type -AssemblyName PresentationCore
$player = New-Object System.Windows.Media.MediaPlayer
$player.Open([Uri]'{uri}')
$limit = 0
while (-not $player.NaturalDuration.HasTimeSpan -and $limit -lt 50) {{
    Start-Sleep -Milliseconds 100
    $limit++
}}
$player.Volume = 1.0
$player.Play()
if ($player.NaturalDuration.HasTimeSpan) {{
    $ms = [int]$player.NaturalDuration.TimeSpan.TotalMilliseconds + 800
    Start-Sleep -Milliseconds $ms
}} else {{
    Start-Sleep -Seconds 12
}}
$player.Close()
"""
                flags = 0
                try:
                    flags = subprocess.CREATE_NO_WINDOW
                except Exception:
                    flags = 0
                subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags, timeout=60)
                try:
                    mp3_path.unlink(missing_ok=True)
                except Exception:
                    pass
            except Exception as exc:
                try:
                    logger.exception("Edge TTS MP3 seslendirme hatası")
                except Exception:
                    pass
                _warn("Ses gelmedi. İnternet, edge-tts kurulumu veya Windows ses çıkışını kontrol et. Hata: " + str(exc)[:120])
        try:
            self._aktif_oku_button_config_safe(state="disabled", text="🔊 Okunuyor...")
        except Exception:
            pass
        def _run_and_enable():
            try:
                _worker(text)
            finally:
                try:
                    self._safe_panel_after(0, self._aktif_oku_button_normal_safe)
                except Exception:
                    pass
        try:
            Thread(target=_run_and_enable, daemon=True).start()
        except Exception:
            _run_and_enable()

    def _speak_active_line(self):
        if not self._active_speech_text:
            try:
                messagebox.showinfo("Ses", "Okunacak aktif aşama bulunamadı.", parent=self)
            except Exception:
                pass
            return
        self._speak_text_tr(self._active_speech_text)

    # ─────────────────────────────────────────────────────────────────────
    def set_siparis(self, siparis: Siparis):
        """Siparişin tüm aşama geçmişini madde madde göster."""
        self._clear()
        self._current_siparis = siparis
        self._active_speech_text = ""
        self._active_visual_key = ""

        self.lbl_baslik.config(
            text=f"  Sipariş #{siparis.siparis_no}  |  "
                 f"{siparis.musteri_adi}  |  {siparis.model}  |  {siparis.renk}")

        # ── Renkler ──────────────────────────────────────────────────────
        BG_DONE = "#0f3d26"
        BG_WAIT = "#3d1212"
        BG_PEND = "#1a2640"
        BG_ACTIVE = "#4a2500"
        HDR_BG  = "#0a141f"
        INFO_BG = "#16213e"
        SEP_C   = "#1abc9c"
        WHITE   = "#ffffff"
        YELLOW  = "#fbbf24"
        GREEN   = "#4ade80"
        RED     = "#f87171"
        ORANGE  = "#fb923c"
        DIM     = "#94a3b8"
        CYAN    = "#22d3ee"

        W_DURUM = 7
        W_AD    = 34
        W_TARIH = 12

        teslim = siparis.teslim_tarihi
        if isinstance(teslim, datetime):
            teslim = teslim.date()

        # ── Üst bilgi bandı ──────────────────────────────────────────────
        info = tk.Frame(self._timeline_frame, bg=INFO_BG, padx=14, pady=8)
        info.pack(fill="x", pady=(0, 4))
        self._row_widgets.append(info)

        for txt, fg in [
            (f"Sipariş tarihi: {self._fmt(siparis.siparis_tarihi)}", WHITE),
            (f"   |   Olası teslim tarihi: {self._fmt(teslim) if teslim else '-'}", YELLOW),
            (f"   |   Adet: {siparis.adet}", WHITE),
            (f"   |   Metre kare: {siparis.metrekare:.2f}", WHITE),
        ]:
            tk.Label(info, text=txt, font=("Segoe UI", 10), bg=INFO_BG, fg=fg).pack(side="left")

        # ── Başlık satırı ────────────────────────────────────────────────
        hdr = tk.Frame(self._timeline_frame, bg=HDR_BG, pady=4)
        hdr.pack(fill="x")
        self._row_widgets.append(hdr)

        tk.Label(hdr, text="", bg=HDR_BG, width=1).pack(side="left", padx=(6, 6))
        tk.Label(hdr, text="DURUM", font=("Segoe UI", 8, "bold"), bg=HDR_BG, fg=DIM, width=W_DURUM, anchor="center").pack(side="left")
        tk.Label(hdr, text="AŞAMA ADI", font=("Segoe UI", 8, "bold"), bg=HDR_BG, fg=DIM, width=W_AD, anchor="w").pack(side="left")
        tk.Label(hdr, text="TARİH", font=("Segoe UI", 8, "bold"), bg=HDR_BG, fg=DIM, width=W_TARIH, anchor="center").pack(side="left")
        tk.Label(hdr, text="AÇIKLAMA", font=("Segoe UI", 8, "bold"), bg=HDR_BG, fg=DIM, anchor="w").pack(side="left", fill="x", expand=True)

        sep = tk.Frame(self._timeline_frame, bg=SEP_C, height=2)
        sep.pack(fill="x")
        self._row_widgets.append(sep)

        active_found = False

        # ── Aşama satırları ───────────────────────────────────────────────
        for key, ad, _ikon, show_pkadet in self._ASAMA_TANIM:
            if key == "onay_bekliyor":
                onay_asama = siparis.asamalar.get("onay")
                onay_tamam = bool(onay_asama and onay_asama.durum == AsamaDurumu.TAMAMLANDI)
                _bek_gun = 0
                if not onay_tamam and siparis.siparis_tarihi:
                    _bek_gun = self._days_since(siparis.siparis_tarihi)
                asama = SiparisAsama(
                    key="onay_bekliyor",
                    ad="Onay bekliyor",
                    bitis_tarihi=siparis.siparis_tarihi if onay_tamam else None,
                    bekleyen_gun=_bek_gun,
                    durum=AsamaDurumu.TAMAMLANDI if onay_tamam else (
                        AsamaDurumu.BEKLIYOR_GUN if _bek_gun > 0 else AsamaDurumu.BEKLIYOR),
                )
            else:
                asama = siparis.asamalar.get(key)

            tamam = bool(asama and asama.durum == AsamaDurumu.TAMAMLANDI)
            devam = bool(asama and asama.durum == AsamaDurumu.DEVAM_EDIYOR)
            bekl  = bool(asama and asama.durum in (AsamaDurumu.BEKLIYOR, AsamaDurumu.BEKLIYOR_GUN))

            is_active = False
            if not active_found and not tamam:
                # İlk tamamlanmamış satır üretimin son aktif beklediği satırdır.
                is_active = True
                active_found = True
                self._active_visual_key = key
                bek_gun_for_voice = self._wait_days_for_key(siparis, key, asama)
                self._active_speech_text = self._build_active_speech_text(siparis, key, ad, bek_gun_for_voice)

            row_bg = BG_ACTIVE if is_active else (BG_DONE if tamam else (BG_WAIT if bekl else BG_PEND))
            bar_c  = YELLOW if is_active else (GREEN if tamam else (ORANGE if devam else RED))

            row = tk.Frame(self._timeline_frame, bg=row_bg)
            row.pack(fill="x", pady=1)
            self._row_widgets.append(row)

            tk.Frame(row, bg=bar_c, width=6).pack(side="left", fill="y", padx=(0, 6))

            durum_txt = "Tamam" if tamam else ("Aktif" if is_active else ("Devam" if devam else "--"))
            durum_fg  = YELLOW if is_active else (GREEN if tamam else (ORANGE if devam else DIM))
            tk.Label(row, text=durum_txt, font=("Segoe UI", 9, "bold"), bg=row_bg, fg=durum_fg, width=W_DURUM, anchor="center", pady=6).pack(side="left")

            tk.Label(row, text=ad, font=("Segoe UI", 10, "bold"), bg=row_bg, fg=WHITE, width=W_AD, anchor="w", pady=6).pack(side="left")

            if tamam and asama and asama.bitis_tarihi:
                tarih_txt = self._fmt(asama.bitis_tarihi)
                tarih_fg  = "#86efac"
            else:
                tarih_txt = "-"
                tarih_fg  = DIM
            tk.Label(row, text=tarih_txt, font=("Segoe UI", 10), bg=row_bg, fg=tarih_fg, width=W_TARIH, anchor="center", pady=6).pack(side="left")

            # AÇIKLAMA
            if tamam:
                acik_parts = []
                if show_pkadet and siparis.pkadet:
                    acik_parts.append(f"{siparis.pkadet} paket")
                if key == "sevk" and teslim and asama and asama.bitis_tarihi:
                    bitis_d = asama.bitis_tarihi.date() if isinstance(asama.bitis_tarihi, datetime) else asama.bitis_tarihi
                    fark = (bitis_d - teslim).days
                    if fark < 0:
                        acik_parts.append(f"Olası teslim tarihinden {abs(fark)} gün erken")
                    elif fark > 0:
                        acik_parts.append(f"Olası teslim tarihinden {fark} gün geç")
                    else:
                        acik_parts.append("Tam zamanında teslim")
                if key in self._SONRAKI_ASAMA:
                    sonraki_key, sonraki_ad = self._SONRAKI_ASAMA[key]
                    sonraki = siparis.asamalar.get(sonraki_key)
                    if sonraki and sonraki.durum in (AsamaDurumu.BEKLIYOR, AsamaDurumu.BEKLIYOR_GUN):
                        gun = self._wait_days_for_key(siparis, sonraki_key, sonraki)
                        if gun > 0:
                            acik_parts.append(f"⚠ {gun} gündür {sonraki_ad} bekliyor")
                        else:
                            acik_parts.append(f"⚠ {sonraki_ad} bekliyor")
                _uyari_var = any("⚠" in p for p in acik_parts)
                acik_txt = "   ".join(acik_parts) if acik_parts else "Tamamlandi"
                acik_fg  = YELLOW if _uyari_var else (CYAN if show_pkadet and siparis.pkadet else GREEN)
            else:
                if devam:
                    acik_txt = "Devam ediyor..."
                    acik_fg  = ORANGE
                else:
                    gun = self._wait_days_for_key(siparis, key, asama)
                    aktif_ad = self._AKTIF_OKUMA_ADI.get(key, ad).replace(" bekliyor", "")
                    if gun > 0:
                        acik_txt = f"{gun} gündür {aktif_ad} bekliyor"
                        acik_fg  = YELLOW
                    elif is_active:
                        acik_txt = f"Bugün {aktif_ad} bekliyor"
                        acik_fg = YELLOW
                    else:
                        acik_txt = "Henüz bu aşamaya gelmedi"
                        acik_fg  = DIM

            tk.Label(row, text=acik_txt, font=("Segoe UI", 9), bg=row_bg, fg=acik_fg, anchor="w", pady=6).pack(side="left", fill="x", expand=True, padx=(4, 10))

            div = tk.Frame(self._timeline_frame, bg="#1a2a3a", height=1)
            div.pack(fill="x")
            self._row_widgets.append(div)

        try:
            if self._active_speech_text:
                self._aktif_oku_button_config_safe(state="normal", text="🔊 Aktif Satırı Oku")
            else:
                self._aktif_oku_button_config_safe(state="disabled", text="✅ Tamamlandı")
        except Exception:
            pass


# ============================================================
# ANA SİPARİŞ TAKİP EKRANI
# ============================================================

class SiparisTakipWidget(tk.Frame):
    """Ana sipariş takip ekranı - tkinter Frame"""
    
    def __init__(self, parent, db_manager=None, kullanici="", ad_soyad="", rol="", **kwargs):
        super().__init__(parent, **kwargs)
        
        self.db_manager = db_manager
        self.kullanici = kullanici
        self.ad_soyad = ad_soyad
        self.rol = rol
        self.siparisler: List[Siparis] = []
        self._arama_job = None  # debounce timer
        self._loading = False
        self._load_started_at = 0.0
        self._load_timer_id = None
        self._latest_load_elapsed = 0.0
        self._db_columns_cache = None
        self._db_column_types_cache = None
        self._aktif_durum = "TÜMÜ"
        self._durum_buttons = {}
        # Açılışta seçili kayıt limiti: en son sipariş tarihinden geriye doğru 2000 kayıt.
        # Kullanıcı üstteki 500 / 1000 / 2000 / TÜMÜ butonlarıyla değiştirebilir.
        self._kayit_limiti = 2000
        self._limit_buttons = {}

        self._setup_ui()
        # DB bağlantısı varsa veritabanından yükle, yoksa örnek veri göster
        if self.db_manager is not None:
            self.after(100, self._verileri_db_yukle)
        else:
            self._load_ornek_veri()
    
    def _setup_ui(self):
        """Arayüzü kur"""
        self.configure(bg="#f4f6f8")
        
        # Başlık
        lbl_baslik = tk.Label(self, text="📊 MÜŞTERİ SİPARİŞİ ÜRETİM AŞAMA TAKİBİ",
                              font=("Segoe UI", 14, "bold"),
                              bg="#f4f6f8", fg="#2c3e50")
        lbl_baslik.pack(fill="x", padx=10, pady=10)
        
        # Toolbar
        toolbar = tk.Frame(self, bg="#e5e7eb")
        toolbar.pack(fill="x", padx=10, pady=5)
        
        # Arama
        tk.Label(toolbar, text="🔍 GENEL ARAMA:", bg="#e5e7eb",
                 font=("Segoe UI", 9)).pack(side="left", padx=5)
        
        self.txt_arama = tk.Entry(toolbar, width=30)
        self.txt_arama.pack(side="left", padx=5)
        self.txt_arama.bind("<KeyRelease>", self._on_arama_debounced)

        # Kayıt limiti - eski ekrandaki gibi 500 / 1000 / 2000 / TÜMÜ seçimi
        self._build_kayit_limit_buttons(toolbar)
        
        # Kayıt sayısı
        self.lbl_kayit = tk.Label(toolbar, text="0 kayıt", bg="#e5e7eb")
        self.lbl_kayit.pack(side="left", padx=10)

        self._pbar = ttk.Progressbar(toolbar, mode="indeterminate", length=120)
        self._pbar.pack(side="left", padx=(0, 6))
        self._pbar.pack_forget()
        self.lbl_sure = tk.Label(toolbar, text="", bg="#e5e7eb", fg="#b45309", font=("Segoe UI", 9, "bold"))
        self.lbl_sure.pack(side="left", padx=(0, 10))
        
        # Durum filtresi altta profesyonel hızlı buton barı olarak kuruluyor.
        
        # Butonlar
        tk.Button(toolbar, text="🔄 YENİLE", command=self._verileri_yenile,
                  bg="#2563eb", fg="white", relief="flat", padx=10).pack(side="right", padx=5)
        tk.Button(toolbar, text="⚡ Index", command=self._indexleri_ac,
                  bg="#f59e0b", fg="white", relief="flat", padx=10).pack(side="right", padx=5)
        tk.Button(toolbar, text="✖ Temizle", command=self._temizle,
                  bg="#6b7280", fg="white", relief="flat", padx=10).pack(side="right", padx=2)
        
        tk.Button(toolbar, text="📊 Excel", command=self._excel_export,
                  bg="#059669", fg="white", relief="flat", padx=10).pack(side="right", padx=5)
        
        self._build_durum_button_bar()
        
        # Tablo
        self.tbl_siparisler = SiparisTakipTable(
            self,
            on_select=self._siparis_secildi,
            on_asama_guncelle=self._asama_guncelle_dialog,
        )
        self.tbl_siparisler.pack(fill="both", expand=True, padx=10, pady=5)
        
        # Alt bilgi — büyük ve okunaklı özet alanı
        self.lbl_alt = tk.Label(
            self,
            text="Sistem Hazır",
            bg="#f4f6f8",
            fg="#111827",
            anchor="w",
            font=("Segoe UI", 16, "bold"),
        )
        self.lbl_alt.pack(fill="x", padx=10, pady=(6, 8))
    
    def _build_kayit_limit_buttons(self, parent):
        """Açılış/listelenen kayıt sayısını seçmek için kompakt buton grubu."""
        wrap = tk.Frame(parent, bg="#e5e7eb")
        wrap.pack(side="left", padx=(10, 6))

        tk.Label(
            wrap,
            text="Kayıt:",
            bg="#e5e7eb",
            fg="#374151",
            font=("Segoe UI", 8, "bold"),
        ).pack(side="left", padx=(0, 4))

        self._limit_button_order = [
            ("500", 500),
            ("1000", 1000),
            ("2000", 2000),
            ("TÜMÜ", None),
        ]

        self._limit_buttons = {}
        for label, value in self._limit_button_order:
            btn = tk.Button(
                wrap,
                text=label,
                command=lambda v=value: self._set_kayit_limiti(v),
                bg="#ffffff",
                fg="#1f2937",
                activebackground="#1d4ed8",
                activeforeground="#ffffff",
                relief="flat",
                bd=0,
                padx=7,
                pady=3,
                cursor="hand2",
                font=("Segoe UI", 8, "bold"),
            )
            btn.pack(side="left", padx=1)
            self._limit_buttons[value] = btn

        self._refresh_kayit_limit_buttons()

    def _kayit_limiti_text(self) -> str:
        """Seçili kayıt limitini kısa metne çevirir."""
        limit = getattr(self, "_kayit_limiti", 2000)
        return "TÜMÜ" if limit is None else str(int(limit))

    def _set_kayit_limiti(self, limit):
        """500 / 1000 / 2000 / TÜMÜ butonlarından gelen seçim."""
        self._kayit_limiti = None if limit is None else int(limit)
        self._refresh_kayit_limit_buttons()

        # Limit değişince aynı arama + aynı durum filtresiyle DB'den yeniden çek.
        if self.db_manager is not None:
            self._verileri_db_yukle()
        else:
            self._verileri_goster()

    def _refresh_kayit_limit_buttons(self):
        """Aktif kayıt limitini mavi gösterir."""
        aktif = getattr(self, "_kayit_limiti", 2000)
        for value, btn in getattr(self, "_limit_buttons", {}).items():
            try:
                if value == aktif:
                    btn.configure(bg="#1d4ed8", fg="#ffffff", relief="sunken")
                else:
                    btn.configure(bg="#ffffff", fg="#1f2937", relief="flat")
            except Exception:
                pass

    def _view_summary_text(self, siparisler, durum: str = "") -> str:
        """Alt bilgi için kayıt + toplam adet + toplam m² özeti."""
        rows = list(siparisler or [])
        toplam_adet = 0
        toplam_m2 = 0.0
        for s in rows:
            try:
                toplam_adet += int(float(getattr(s, "adet", 0) or 0))
            except Exception:
                pass
            try:
                toplam_m2 += float(getattr(s, "metrekare", 0) or 0)
            except Exception:
                pass

        durum_txt = (durum or getattr(self, "_aktif_durum", "TÜMÜ") or "TÜMÜ").strip()
        limit_txt = self._kayit_limiti_text()
        return (
            f"Filtre: {durum_txt}  |  Limit: {limit_txt}  |  "
            f"{len(rows)} kayıt  |  {toplam_adet:,} adet  |  {toplam_m2:,.2f} metre kare"
        ).replace(",", ".")

    def _build_durum_button_bar(self):
        """Durum filtresini combobox yerine üstte hızlı/profesyonel butonlar olarak kurar."""
        self._durum_buttons = {}

        bar = tk.Frame(self, bg="#eef2f7", bd=0, highlightthickness=1, highlightbackground="#d1d5db")
        bar.pack(fill="x", padx=10, pady=(0, 6))

        tk.Label(
            bar,
            text="⚡ DURUM FİLTRELERİ",
            bg="#eef2f7",
            fg="#111827",
            font=("Segoe UI", 9, "bold"),
        ).pack(side="left", padx=(8, 10), pady=6)

        self._durum_button_order = [
            ("TÜMÜ", "#111827"),
            ("ONAY BEKLİYOR", "#7c2d12"),
            ("KESİM BEKLİYOR", "#92400e"),
            ("ETİKET BEKLİYOR", "#854d0e"),
            ("TUTKAL BEKLİYOR", "#065f46"),
            ("MEMBRAN BEKLİYOR", "#075985"),
            ("PAKET BEKLİYOR", "#4338ca"),
            ("TESLİME HAZIR", "#166534"),
        ]

        for durum, renk in self._durum_button_order:
            btn = tk.Button(
                bar,
                text=durum,
                command=lambda d=durum: self._set_durum_filter(d),
                bg="#ffffff",
                fg="#374151",
                activebackground=renk,
                activeforeground="#ffffff",
                relief="flat",
                bd=0,
                padx=10,
                pady=5,
                cursor="hand2",
                font=("Segoe UI", 8, "bold"),
            )
            btn.pack(side="left", padx=3, pady=6)
            self._durum_buttons[durum] = btn

        self._refresh_durum_buttons()

    def _set_durum_filter(self, durum: str):
        """Durum butonuna basılınca aktif filtreyi değiştirir."""
        self._aktif_durum = (durum or "TÜMÜ").strip().upper()
        self._refresh_durum_buttons()
        self._filtrele()

    def _refresh_durum_buttons(self):
        """Aktif durum butonunu koyu renkli, diğerlerini açık renkli gösterir."""
        aktif = getattr(self, "_aktif_durum", "TÜMÜ") or "TÜMÜ"
        renk_map = {d: c for d, c in getattr(self, "_durum_button_order", [])}
        for durum, btn in getattr(self, "_durum_buttons", {}).items():
            try:
                if durum == aktif:
                    btn.configure(
                        bg=renk_map.get(durum, "#111827"),
                        fg="#ffffff",
                        relief="sunken",
                    )
                else:
                    btn.configure(
                        bg="#ffffff",
                        fg="#374151",
                        relief="flat",
                    )
            except Exception:
                pass

    def _load_ornek_veri(self):
        """Örnek verileri yükle"""
        self.siparisler = [
            self._create_siparis("148263", "MD-1100", "RSM27 CASHMERE", "SLAVCO", 
                               onay_tamam=True, kesim_bekliyor=True),
            self._create_siparis("148261", "MD-3110", "R.WHITE R 1000 101", "SLAVCO",
                               onay_tamam=True, kesim_tamam=True, etiket_bekliyor=True),
            self._create_siparis("148259", "MD-1100", "FERN R 1130 822", "TONITA",
                               onay_tamam=True, kesim_tamam=True, etiket_tamam=True, 
                               tutkal_bekliyor=True),
            self._create_siparis("148257", "MD-1100", "R.WHITE R 1000 101", "RAMADAN",
                               onay_tamam=True, kesim_tamam=True, etiket_tamam=True,
                               tutkal_tamam=True, membran_bekliyor=True),
        ]
        
        self._verileri_goster()
    
    def _create_siparis(self, no: str, model: str, renk: str, musteri: str,
                       onay_tamam=False, kesim_bekliyor=False, kesim_tamam=False,
                       etiket_bekliyor=False, etiket_tamam=False,
                       tutkal_bekliyor=False, tutkal_tamam=False,
                       membran_bekliyor=False, paket_bekliyor=False) -> Siparis:
        """Test siparişi oluştur"""
        s = Siparis(
            id=int(no),
            siparis_no=no,
            model=model,
            renk=renk,
            musteri_adi=musteri,
            siparis_tarihi=date(2026, 3, 23),
            teslim_tarihi=date(2026, 4, 17),
            adet=10,
            metrekare=5.5
        )
        
        now = datetime.now()
        
        if onay_tamam:
            s.asama_guncelle("onay", bitis_tarihi=now - timedelta(hours=48))
        if kesim_tamam:
            s.asama_guncelle("kesim", bitis_tarihi=now - timedelta(hours=24))
        if etiket_tamam:
            s.asama_guncelle("etiket", bitis_tarihi=now - timedelta(hours=12))
        if tutkal_tamam:
            s.asama_guncelle("tutkal", bitis_tarihi=now - timedelta(hours=6))
        
        s.durum_hesapla()
        return s
    
    def _verileri_goster(self):
        """Bellekteki siparişleri tabloda göster"""
        try:
            total = len(self.siparisler)
            self.lbl_kayit.config(text=f"{total} kayıt hazırlanıyor...")
            self.tbl_siparisler.load_siparisler(
                self.siparisler,
                batch_size=600,
                on_progress=lambda ready, total_: self.lbl_kayit.config(text=f"{ready}/{total_} kayıt"),
                on_done=lambda: (
                    self.lbl_kayit.config(text=f"{total} kayıt"),
                    self.lbl_alt.config(text=self._view_summary_text(self.siparisler, "TÜMÜ")),
                ),
            )
        except Exception as e:
            self.lbl_alt.config(text=f"Gösterim hatası: {str(e)[:50]}")
            logger.exception("Veri gösterme hatası")

    def _start_loading(self, message="Veriler yükleniyor..."):
        self._loading = True
        self._load_started_at = time.perf_counter()
        try:
            self._pbar.pack(side="left", padx=(0, 6))
            self._pbar.start(12)
        except Exception:
            pass
        self.lbl_alt.config(text=f"{message}  ⏱ 0.0 sn")
        self.lbl_sure.config(text="⏱ 0.0 sn")
        self._tick_loading()

    def _tick_loading(self):
        if not getattr(self, "_loading", False):
            return
        elapsed = time.perf_counter() - getattr(self, "_load_started_at", time.perf_counter())
        try:
            self.lbl_sure.config(text=f"⏱ {elapsed:.1f} sn")
            self.lbl_alt.config(text=f"Veriler yükleniyor...  ⏱ {elapsed:.1f} sn")
            self._load_timer_id = self.after(250, self._tick_loading)
        except Exception:
            self._load_timer_id = None

    def _stop_loading(self, message=None):
        elapsed = time.perf_counter() - getattr(self, "_load_started_at", time.perf_counter())
        self._latest_load_elapsed = elapsed
        self._loading = False
        try:
            if self._load_timer_id:
                self.after_cancel(self._load_timer_id)
                self._load_timer_id = None
        except Exception:
            pass
        try:
            self._pbar.stop()
            self._pbar.pack_forget()
        except Exception:
            pass
        self.lbl_sure.config(text=f"✓ {elapsed:.1f} sn")
        if message:
            self.lbl_alt.config(text=f"{message}  ({elapsed:.1f} sn)")

    def _safe_after(self, delay_ms, callback=None, *args):
        try:
            if not self.winfo_exists():
                return None
            return self.after(delay_ms, callback, *args)
        except Exception:
            return None

    def _verileri_yenile(self):
        """YENİLE butonu — DB varsa DB'den çek, yoksa belleği yenile"""
        if self.db_manager is not None:
            self._verileri_db_yukle()
        else:
            self._verileri_goster()
            self.lbl_alt.config(text=f"Son güncelleme: {fmt_date(datetime.now())}")

    def _verileri_db_yukle(self):
        """Veritabanından siparişleri çek ve tabloya yükle"""
        if getattr(self, "_loading", False):
            return

        try:
            arama = self.txt_arama.get().strip() if hasattr(self, 'txt_arama') else ""
        except Exception:
            arama = ""

        self._start_loading("Sipariş takip yükleniyor...")
        self.lbl_kayit.config(text=f"Yükleniyor... ({self._kayit_limiti_text()})")

        def _worker(search_text):
            try:
                rows, cols = self._db_sorgu_calistir(search_text)
                siparisler = self._satirlari_siparis_nesnesine_cevir(rows, cols)
                self._safe_after(0, lambda: self._db_yukle_tamamlandi(siparisler))
            except Exception as e:
                error_msg = str(e)
                self._safe_after(0, lambda msg=error_msg: self._db_yukle_hata(msg))

        Thread(target=_worker, args=(arama,), daemon=True).start()

    def _db_sorgu_calistir(self, arama: str = ""):
        """SQL sorgusunu çalıştır, (rows, cols) döndür.

        KRAL FIX:
        - Açılışta en son SİPARİŞ TARİHİNDEN geriye doğru seçili limit kadar kayıt getirir.
        - Önce hızlı DATETIME kolonlarını dener: SIPARISTARIHI_Tarih / SIPARISTARIHI_TARIH.
        - Bu kolonlar boşsa ekran 0 kayıt göstermesin diye otomatik metin tarih fallback yapar.
        - Durum filtresi bellekte çalışır; bu sorgu sadece ana listeyi getirir.
        """
        arama = (arama or "").strip()

        # Kolon adlarını ve veri tiplerini bir kere oku.
        with self.db_manager.sql_cursor() as cur:
            if self._db_columns_cache is None:
                cur.execute("""
                    SELECT COLUMN_NAME, DATA_TYPE
                    FROM INFORMATION_SCHEMA.COLUMNS
                    WHERE TABLE_NAME = 'SIPARISLER'
                """)
                rows_cols = cur.fetchall()
                self._db_columns_cache = {
                    str(r[0]).strip().upper(): str(r[0]).strip()
                    for r in rows_cols if r and r[0]
                }
                self._db_column_types_cache = {
                    str(r[0]).strip().upper(): str(r[1]).strip().lower()
                    for r in rows_cols if r and r[0] and len(r) > 1
                }
            colmap = self._db_columns_cache
            typemap = getattr(self, "_db_column_types_cache", {}) or {}

        def actual(*candidates):
            for c in candidates:
                v = colmap.get(str(c).upper())
                if v:
                    return v
            return ""

        def dtype(col_name: str) -> str:
            return typemap.get(str(col_name).upper(), "")

        def q(col_name: str) -> str:
            """Kolon adını SQL Server için güvenli yaz."""
            return "s.[" + str(col_name).replace("]", "]]" ) + "]"

        def col(alias, *candidates):
            c = actual(*candidates)
            return f"CAST({q(c)} AS NVARCHAR(255)) AS [{alias}]" if c else f"CAST(NULL AS NVARCHAR(255)) AS [{alias}]"

        def num_col(alias, *candidates):
            cands = [actual(c) for c in candidates]
            cands = [c for c in cands if c]
            if not cands:
                return f"CAST(0 AS FLOAT) AS [{alias}]"
            parts = [f"TRY_CONVERT(FLOAT, {q(c)})" for c in cands]
            return f"COALESCE({', '.join(parts)}, 0) AS [{alias}]"

        def parse_date_expr_from_col(c: str) -> str:
            """Metin veya farklı tarih formatlarını güvenli DATETIME'a çevirir."""
            raw = f"NULLIF(LTRIM(RTRIM(CAST(ISNULL({q(c)}, '') AS NVARCHAR(50)))), '')"
            return (
                "COALESCE("
                f"TRY_CONVERT(DATETIME, {raw}, 104), "
                f"TRY_CONVERT(DATETIME, {raw}, 103), "
                f"TRY_CONVERT(DATETIME, {raw}, 120), "
                f"TRY_CONVERT(DATETIME, {raw}, 121), "
                f"TRY_CONVERT(DATETIME, {raw}, 112)"
                ")"
            )

        def dt_expr_for_col(c: str) -> str:
            t = dtype(c)
            if t in {"date", "datetime", "datetime2", "smalldatetime"}:
                return f"NULLIF(CONVERT(DATETIME, {q(c)}), CONVERT(DATETIME, '19000101', 112))"
            return parse_date_expr_from_col(c)

        def dt_col(alias, *candidates):
            cands = [actual(c) for c in candidates]
            cands = [c for c in cands if c]
            if not cands:
                return f"CAST(NULL AS DATETIME) AS [{alias}]"
            parts = [dt_expr_for_col(c) for c in cands]
            return (parts[0] if len(parts) == 1 else f"COALESCE({', '.join(parts)})") + f" AS [{alias}]"

        sip_col = actual('SIPARISNO') or 'SIPARISNO'
        musteri_col = actual('MUSTERI', 'MUSTERIADI')
        renk_col = actual('RENK', 'RENKADI')
        model_col = actual('MODEL', 'MODELADI')

        where_parts = []
        params = []
        if arama:
            if arama.isdigit():
                where_parts.append(f"CAST({q(sip_col)} AS NVARCHAR(100)) LIKE ?")
                params.append(f"{arama}%")
            else:
                like = f"%{arama}%"
                parts = []
                for c in (musteri_col, model_col, renk_col):
                    if c:
                        parts.append(f"CAST(ISNULL({q(c)}, '') AS NVARCHAR(200)) LIKE ?")
                        params.append(like)
                if parts:
                    where_parts.append("(" + " OR ".join(parts) + ")")

        iptal_col = actual('IPTAL')
        if iptal_col:
            where_parts.append(f"({q(iptal_col)} IS NULL OR LTRIM(RTRIM(CAST({q(iptal_col)} AS NVARCHAR(50)))) = '')")

        order_date_expr = ""
        order_date_mode = "none"

        # HIZ FIX:
        # 1) DATETIME tarih kolonu varsa ORDER BY doğrudan kolon üzerinden kurulur.
        #    Böylece SQL Server index'i kullanabilir; TRY_CONVERT/COALESCE sıralama içinde çalışmaz.
        # 2) DATETIME kolon yoksa metin tarih fallback devreye girer.
        # 3) Tarih filtresiyle kayıt eleme yapılmaz; böylece kolon boşsa ekran 0 kayda düşmez.
        datetime_candidates = [
            'SIPARISTARIHI_Tarih', 'SIPARISTARIHI_TARIH',
            'SIPARIS_TARIHI_Tarih', 'SIPARIS_TARIHI_TARIH',
            'SIPARISTARIHI_DT', 'SIPARIS_TARIHI_DT',
        ]
        text_candidates = [
            'SIPARISTARIHI', 'SIPARIS_TARIHI', 'SIPARIS_TARIH', 'TARIH'
        ]

        for cand in datetime_candidates:
            c = actual(cand)
            if not c:
                continue
            if dtype(c) in {"date", "datetime", "datetime2", "smalldatetime"}:
                order_date_expr = q(c)
                order_date_mode = "indexed_datetime"
                break

        if not order_date_expr:
            for cand in text_candidates:
                c = actual(cand)
                if not c:
                    continue
                order_date_expr = parse_date_expr_from_col(c)
                order_date_mode = "text_parse"
                break

        sip_order = f"TRY_CONVERT(BIGINT, {q(sip_col)}) DESC, {q(sip_col)} DESC"
        if order_date_expr:
            order_expr = f"{order_date_expr} DESC, {sip_order}"
        else:
            order_expr = sip_order
            logger.warning("Sipariş takip: sipariş tarihi kolonu bulunamadı, SIPARISNO sıralamasına düşüldü.")

        where_sql = ("WHERE " + " AND ".join(where_parts)) if where_parts else ""

        # Üstteki kayıt butonuna göre TOP sınırı hazırlanır.
        # None = TÜMÜ, yani TOP kullanılmaz.
        limit = getattr(self, "_kayit_limiti", 2000)
        try:
            top_clause = f"TOP {int(limit)}" if limit is not None and int(limit) > 0 else ""
        except Exception:
            top_clause = "TOP 2000"

        sql = f"""
        SELECT {top_clause}
            {col("SIPARISNO", "SIPARISNO")},
            {col("MUSTERI",   "MUSTERI", "MUSTERIADI")},
            {col("MODEL",     "MODEL", "MODELADI")},
            {col("RENK",      "RENK", "RENKADI")},
            {col("RENK2",     "RENK2")},
            {dt_col("SIP_T",     "SIPARISTARIHI_Tarih", "SIPARISTARIHI_TARIH", "SIPARISTARIHI", "SIPARIS_TARIHI", "SIPARIS_TARIH", "TARIH")},
            {dt_col("TESLIM_T",  "TESLIMTARIHI_Tarih", "TESLIMTARIHI_TARIH", "TESLIMTARIHI", "TESLIM_TARIHI", "TESLIM_TARIH")},
            {col("ONAY",         "ONAY")},
            {dt_col("RAW_ONAY_DT", "ONAY_DT", "ONAYTARIHI_Tarih", "ONAYTARIHI_TARIH", "ONAYTARIHI", "ONAY_TARIH")},
            {num_col("ADET",         "KAPAKADET", "ADET", "TOPLAMKAPAK")},
            {num_col("M2",           "TOPLAMM2", "M2")},
            {dt_col("KESIM",     "DASH_KESIM_DT", "KESIM_Tarih", "KESIM_TARIH", "KESIM", "KESIM_TARIHI")},
            {dt_col("ETIKET",    "DASH_ETIKET_DT", "ETIKETTARIH_Tarih", "ETIKETTARIH_TARIH", "ETIKETTARIH", "ETIKET", "ETIKET_TARIHI")},
            {col("PALET",        "PALET")},
            {dt_col("TUTKAL",    "TUTKAL_Tarih", "TUTKAL1_Tarih", "TUTKAL2_Tarih", "TUTKAL_TARIH", "TUTKAL", "TUTKAL_TARIHI")},
            {dt_col("MEMBRAN",   "DASH_MEMBRAN_DT", "MEMBRAN_Tarih", "MEMBRAN_TARIH", "MEMBRAN", "MEMBRAN_TARIHI")},
            {dt_col("PAKETLEME", "DASH_PAKET_DT", "PAKETLEME_Tarih", "PAKETLEME_TARIH", "PAKETLEME", "PAKET_TARIHI")},
            {dt_col("SEVK",      "DASH_SEVK_DT", "SEVKTARIHI_Tarih", "SEVKTARIHI_TARIH", "SEVKTARIHI", "SEVK", "SEVK_TARIHI")},
            {num_col("PKADET",       "PKADET", "PAKETADET", "PAKET_ADET")}
        FROM SIPARISLER s WITH (NOLOCK)
        {where_sql}
        ORDER BY {order_expr}
        """

        with self.db_manager.sql_cursor() as cur:
            cur.execute(sql, tuple(params))
            rows = cur.fetchall()
            cols = [c[0] for c in cur.description]

        logger.info(
            "Sipariş takip sorgusu: %d kayıt, tarih_siralama=%s, limit=%s",
            len(rows), order_date_mode, self._kayit_limiti_text(),
        )
        return rows, cols

    def _find_col(self, mevcut: set, *candidates: str) -> str:
        for c in candidates:
            if c.upper() in mevcut:
                return c
        return candidates[0]

    def _parse_tarih(self, value):
        """String tarihi datetime'a çevir (güvenli)"""
        if value is None or value == '':
            return None
        if isinstance(value, datetime):
            return value
        if isinstance(value, date):
            return datetime.combine(value, datetime.min.time())
        if isinstance(value, str):
            value = value.strip()
            if not value:
                return None
            for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M:%S.%f',
                        '%Y-%m-%d', '%d.%m.%Y %H:%M', '%d.%m.%Y'):
                try:
                    return datetime.strptime(value, fmt)
                except Exception:
                    continue
            logger.debug("Tarih parse edilemedi: %s", value)
        return None

    def _satirlari_siparis_nesnesine_cevir(self, rows, cols) -> List[Siparis]:
        """DB satırlarını Siparis nesnelerine çevir"""
        siparisler = []
        for row in rows:
            d = dict(zip(cols, row))

            def nz(k):
                v = d.get(k)
                return str(v).strip() if v is not None else ""

            s = Siparis(
                id=0,
                siparis_no=nz("SIPARISNO"),
                model=nz("MODEL"),
                renk=nz("RENK"),
                renk2=nz("RENK2"),
                musteri_adi=nz("MUSTERI"),
                siparis_tarihi=self._parse_tarih(d.get("SIP_T")),
                teslim_tarihi=self._parse_tarih(d.get("TESLIM_T")),
                adet=int(round(float(d.get("ADET") or 0))),
                metrekare=float(d.get("M2") or 0),
                pkadet=int(round(float(d.get("PKADET") or 0))),
            )

            # Tamamlanan aşamaları işle
            for asama_key, db_key in [
                ("onay",    "RAW_ONAY_DT"),
                ("kesim",   "KESIM"),
                ("etiket",  "ETIKET"),
                ("palet",   "ETIKET"),   # palet etiketle aynı anda tamamlanır
                ("tutkal",  "TUTKAL"),
                ("membran", "MEMBRAN"),
                ("paket",   "PAKETLEME"),   # "paketleme" değil "paket" — model key'i
                ("sevk",    "SEVK"),
            ]:
                bitis = self._parse_tarih(d.get(db_key))
                # ONAY alanı tarih olmayabilir, metin kontrolü yap
                if asama_key == "onay" and bitis is None:
                    onay_str = nz("ONAY").upper()
                    if onay_str in {"ONAYLANDI", "TAMAM", "EVET", "1"}:
                        bitis = self._parse_tarih(d.get("SIP_T")) or datetime.now()
                if bitis:
                    s.asama_guncelle(asama_key, bitis_tarihi=bitis)

            # ============================================================
            # 2026 ÖNCESİ ESKİ SİPARİŞLERİ EKRANDA BİTMİŞ KABUL ET
            # ------------------------------------------------------------
            # SQL tarafında bazı eski kayıtlarda MEMBRAN / PAKETLEME / SEVK
            # metin alanı "BEKLIYOR (149g)" gibi kalmış olabiliyor.
            # Bu ekranın amacı güncel üretim takibi olduğu için 01.01.2026
            # öncesi siparişler bekleyen filtrelerine düşmesin diye tüm ana
            # üretim aşamalarını 31.12.2025 tamamlandı kabul ediyoruz.
            # Veritabanına yazmaz; sadece bu ekrandaki liste/filter sonucunu
            # düzeltir ve SQL Server'a büyük update yükü bindirmez.
            # ============================================================
            try:
                sip_dt = s.siparis_tarihi
                if isinstance(sip_dt, datetime):
                    sip_d = sip_dt.date()
                elif isinstance(sip_dt, date):
                    sip_d = sip_dt
                else:
                    sip_d = None

                if sip_d and sip_d < date(2026, 1, 1):
                    eski_tamam_dt = datetime(2025, 12, 31, 0, 0, 0)
                    for eski_key in ("onay", "kesim", "etiket", "palet", "tutkal", "membran", "paket", "sevk"):
                        try:
                            asama_obj = s.asamalar.get(eski_key)
                            if not asama_obj or asama_obj.durum != AsamaDurumu.TAMAMLANDI:
                                s.asama_guncelle(eski_key, bitis_tarihi=eski_tamam_dt)
                        except Exception:
                            pass
            except Exception:
                logger.debug("2026 öncesi tamamlandı varsayımı uygulanamadı", exc_info=True)

            s.durum_hesapla()
            siparisler.append(s)
        return siparisler

    def _db_yukle_tamamlandi(self, siparisler: List[Siparis]):
        """Veritabanı yükleme tamamlandığında"""
        try:
            self.siparisler = siparisler
            aktif = getattr(self, "_aktif_durum", "TÜMÜ") or "TÜMÜ"
            if aktif != "TÜMÜ":
                self._filtrele()
            else:
                self._verileri_goster()
            self._stop_loading(f"Son güncelleme: {fmt_date(datetime.now())}")
        except Exception as e:
            self._stop_loading(f"Yükleme hatası: {str(e)[:50]}")

    def _db_yukle_hata(self, hata: str):
        self._stop_loading(f"Hata: {hata[:100]}...")
        self.lbl_kayit.config(text="0 kayıt")
        logger.error("DB yükleme hatası: %s", hata)

    def _on_arama_debounced(self, event=None):
        """Arama kutusunda her tuş bırakıldığında 300ms bekle, sonra ara"""
        if self._arama_job is not None:
            self.after_cancel(self._arama_job)
        self._arama_job = self.after(300, self._arama_yap)

    def _arama_yap(self):
        """Arama yap — DB varsa yeniden sorgula; tam sipariş no ise popup aç."""
        text = self.txt_arama.get().strip()

        # Tam sipariş no girilmişse (sadece rakam, 5+ hane) → popup aç
        if text.isdigit() and len(text) >= 5:
            eslesme = next((s for s in self.siparisler
                            if str(s.siparis_no).strip() == text), None)
            if eslesme:
                self._detay_popup_ac(eslesme)

        if self.db_manager is not None:
            self._verileri_db_yukle()
            return

        if not text:
            self._verileri_goster()
            return

        tl = text.lower()
        filtreli = [s for s in self.siparisler
                    if tl in s.siparis_no.lower()
                    or tl in s.model.lower()
                    or tl in s.musteri_adi.lower()
                    or tl in s.renk.lower()]

        self.tbl_siparisler.load_siparisler(filtreli, batch_size=300)
        self.lbl_kayit.config(text=f"{len(filtreli)} kayıt (filtreli)")
    
    def _temizle(self):
        """Arama kutusunu ve durum filtresini temizle; DB varsa en son 2000 kaydı yeniden getir."""
        self.txt_arama.delete(0, tk.END)
        self._aktif_durum = "TÜMÜ"
        self._refresh_durum_buttons()
        if self.db_manager is not None:
            self._verileri_db_yukle()
        else:
            self._verileri_goster()

    def _asama_tamam_mi(self, siparis: Siparis, key: str) -> bool:
        """Aşama tamam mı? Filtreler için tek güvenli kontrol."""
        try:
            asama = siparis.asamalar.get(key)
            return bool(asama and asama.durum == AsamaDurumu.TAMAMLANDI)
        except Exception:
            return False

    def _siparis_durum_uyuyor(self, siparis: Siparis, durum: str) -> bool:
        """Combobox durum seçimini gerçek aşama kolonlarına göre filtreler."""
        durum = (durum or "").strip().upper()

        onay = self._asama_tamam_mi(siparis, "onay")
        kesim = self._asama_tamam_mi(siparis, "kesim")
        etiket = self._asama_tamam_mi(siparis, "etiket")
        tutkal = self._asama_tamam_mi(siparis, "tutkal")
        membran = self._asama_tamam_mi(siparis, "membran")
        paket = self._asama_tamam_mi(siparis, "paket")
        sevk = self._asama_tamam_mi(siparis, "sevk")

        if durum == "ONAY BEKLİYOR":
            return not onay
        if durum == "KESİM BEKLİYOR":
            return onay and not kesim
        if durum == "ETİKET BEKLİYOR":
            return kesim and not etiket
        if durum == "TUTKAL BEKLİYOR":
            return etiket and not tutkal
        if durum == "MEMBRAN BEKLİYOR":
            return tutkal and not membran
        if durum == "PAKET BEKLİYOR":
            return membran and not paket
        if durum == "TESLİME HAZIR":
            return paket and not sevk

        try:
            anlik = str(getattr(siparis, "anlik_durum", "")).upper()
            return durum in anlik
        except Exception:
            return False

    def _filtrele(self):
        """Duruma göre filtrele — anlik_durum metnine değil gerçek aşama durumlarına bakar."""
        durum = getattr(self, "_aktif_durum", "TÜMÜ") or "TÜMÜ"

        if durum == "TÜMÜ":
            self._verileri_goster()
            return

        filtreli = [s for s in self.siparisler if self._siparis_durum_uyuyor(s, durum)]

        total = len(filtreli)
        self.tbl_siparisler.load_siparisler(
            filtreli,
            batch_size=600,
            on_progress=lambda ready, total_: self.lbl_kayit.config(text=f"{ready}/{total_} kayıt ({durum})"),
            on_done=lambda: self.lbl_kayit.config(text=f"{total} kayıt ({durum})"),
        )
        self.lbl_alt.config(text=self._view_summary_text(filtreli, durum))

    def _siparis_secildi(self, values):
        """Sipariş seçildiğinde aşama detaylarını popup'ta göster"""
        if not values:
            return
        try:
            sip_no = str(values[0]).strip() if values[0] else ""
            if not sip_no:
                return
            siparis = next((s for s in self.siparisler
                            if str(s.siparis_no).strip() == sip_no), None)
            if not siparis:
                return
            self._detay_popup_ac(siparis)
        except Exception:
            logger.exception("Seçim işleme hatası")

    def _detay_popup_ac(self, siparis):
        """Aşama detaylarını ayrı bir pencerede göster"""
        popup = tk.Toplevel(self)
        popup.title(f"Sipariş #{siparis.siparis_no} — Üretim Aşama Detayı")
        popup.configure(bg="#0d1b2a")
        popup.resizable(True, True)

        # Ekran ortasına konumlandır
        popup.update_idletasks()
        w, h = 860, 480
        sw = popup.winfo_screenwidth()
        sh = popup.winfo_screenheight()
        popup.geometry(f"{w}x{h}+{(sw - w) // 2}+{(sh - h) // 2}")

        pnl = SiparisDetayPanel(popup, bg="#0d1b2a")
        pnl.pack(fill="both", expand=True)
        pnl.set_siparis(siparis)

        def _kapat():
            popup.destroy()
            self._temizle()

        # Kapat butonu
        tk.Button(
            popup, text="✖  Kapat", command=_kapat,
            bg="#c0392b", fg="white", font=("Segoe UI", 9, "bold"),
            relief="flat", padx=16, pady=6
        ).pack(pady=(0, 10))
        popup.protocol("WM_DELETE_WINDOW", _kapat)

    def _indexleri_ac(self):
        """Sipariş takip ekranının kullandığı kolonlara güvenli index açar."""
        if self.db_manager is None:
            messagebox.showinfo("Index", "Veritabanı bağlantısı yok.", parent=self)
            return
        if not messagebox.askyesno(
            "Index Aç",
            "SIPARISLER tablosundaki takip/tarih kolonlarına hız indexleri açılacak.\n\n"
            "İlk çalıştırma biraz sürebilir. Devam edilsin mi?",
            parent=self,
        ):
            return

        self._start_loading("Indexler hazırlanıyor...")

        def _worker():
            results = []
            try:
                with self.db_manager.sql_cursor() as cur:
                    cur.execute("SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME='SIPARISLER'")
                    cols = {str(r[0]).strip().upper(): str(r[0]).strip() for r in cur.fetchall() if r and r[0]}

                    def has(name): return name.upper() in cols
                    def real(name): return cols[name.upper()]
                    def create_index(ix_name, key_cols, include_cols=()):
                        key_cols = [real(c) for c in key_cols if has(c)]
                        include_cols = [real(c) for c in include_cols if has(c) and real(c) not in key_cols]
                        if not key_cols:
                            return
                        keys = ", ".join(f"[{c}]" for c in key_cols)
                        includes = (" INCLUDE (" + ", ".join(f"[{c}]" for c in include_cols) + ")") if include_cols else ""
                        sql = f"""
                        IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'{ix_name}' AND object_id = OBJECT_ID(N'dbo.SIPARISLER'))
                        BEGIN
                            CREATE NONCLUSTERED INDEX [{ix_name}] ON dbo.SIPARISLER ({keys}) {includes};
                        END
                        """
                        cur.execute(sql)
                        results.append(ix_name)

                    common_inc = ("SIPARISNO", "MUSTERI", "MODEL", "RENK", "RENK2", "TOPLAMM2", "M2", "KAPAKADET", "ADET", "PKADET", "ONAY", "IPTAL")
                    create_index("IX_MDS_TAKIP_SIPARISNO", ("SIPARISNO",), common_inc)
                    create_index("IX_MDS_TAKIP_SIPTARIH", ("SIPARISTARIHI_Tarih", "SIPARISNO"), common_inc)
                    for name, col in [
                        ("KESIM", "KESIM_Tarih"), ("ETIKET", "ETIKETTARIH_Tarih"),
                        ("TUTKAL", "TUTKAL_Tarih"), ("MEMBRAN", "MEMBRAN_Tarih"),
                        ("PAKET", "PAKETLEME_Tarih"), ("SEVK", "SEVKTARIHI_Tarih"),
                        ("ONAY", "ONAY_DT"),
                    ]:
                        create_index(f"IX_MDS_TAKIP_{name}", (col, "SIPARISNO"), common_inc)
                    try:
                        cur.execute("UPDATE STATISTICS dbo.SIPARISLER")
                    except Exception:
                        pass

                self._safe_after(0, lambda: (
                    self._stop_loading("Index işlemi tamamlandı"),
                    messagebox.showinfo("Index", f"Hazırlandı / kontrol edildi:\n" + "\n".join(results), parent=self),
                ))
            except Exception as exc:
                msg = str(exc)
                self._safe_after(0, lambda m=msg: (
                    self._stop_loading("Index hatası"),
                    messagebox.showerror("Index Hatası", m, parent=self),
                ))

        Thread(target=_worker, daemon=True).start()

    # ── Aşama sıra bilgisi ────────────────────────────────────────────────────
    _ASAMA_SIRASI = [a["key"] for a in ASAMA_KOLON_SIRASI]
    _ASAMA_ADLARI = {a["key"]: a["ad"] for a in ASAMA_KOLON_SIRASI}

    # DB kolonları: aşama_key → (tarih_kolonu, metin_kolonu)
    _ASAMA_DB_KOLON = {
        "onay":      ("ONAY_DT",            "ONAY"),
        "kesim":     ("KESIM_Tarih",         "KESIM"),
        "etiket":    ("ETIKETTARIH_Tarih",   "ETIKETTARIH"),
        "palet":     ("ETIKETTARIH_Tarih",   "PALET"),   # etiketle beraber
        "tutkal":    ("TUTKAL_Tarih",        "TUTKAL"),
        "membran":   ("MEMBRAN_Tarih",       "MEMBRAN"),
        "paket":     ("PAKETLEME_Tarih",     "PAKETLEME"),
        "sevk":      ("SEVKTARIHI_Tarih",    "SEVK"),
    }

    def _asama_guncelle_dialog(self, sip_no: str, asama_key: str):
        """
        Çift tıklanınca:
          1. Önceki aşama tamamlanmış mı kontrol et (DB'den veya bellekten).
          2. Tamamlanmamışsa uyarı ver: "Önce XXX aşamasını geçmesi gerek!"
          3. Tamamlanmışsa onay sor, DB'ye yaz, listeyi yenile.
        """
        if not sip_no:
            return

        asama_adi = self._ASAMA_ADLARI.get(asama_key, asama_key.upper())
        idx = self._ASAMA_SIRASI.index(asama_key) if asama_key in self._ASAMA_SIRASI else -1

        # Bellekteki nesne üzerinden hızlı kontrol
        siparis = next((s for s in self.siparisler if s.siparis_no == sip_no), None)
        if siparis:
            asama_obj = siparis.asamalar.get(asama_key)
            if asama_obj and asama_obj.durum == AsamaDurumu.TAMAMLANDI:
                messagebox.showinfo(
                    "Zaten Tamamlandı",
                    f"#{sip_no} — {asama_adi} aşaması zaten tamamlanmış.\n"
                    f"Tarih: {fmt_date(asama_obj.bitis_tarihi) if asama_obj.bitis_tarihi else '—'}",
                    parent=self,
                )
                return

            # Önceki aşama kontrolü (bellekten)
            if idx > 0:
                onceki_key = self._ASAMA_SIRASI[idx - 1]
                onceki_obj = siparis.asamalar.get(onceki_key)
                onceki_adi = self._ASAMA_ADLARI.get(onceki_key, onceki_key.upper())
                if not onceki_obj or onceki_obj.durum != AsamaDurumu.TAMAMLANDI:
                    messagebox.showwarning(
                        "⚠  Önceki Aşama Tamamlanmadı",
                        f"#{sip_no} siparişi için\n\n"
                        f"   ❌  Önce  «{onceki_adi}»  aşamasını geçmesi gerek!\n\n"
                        f"«{asama_adi}» aşamasına geçilemez.",
                        parent=self,
                    )
                    return

        # DB varsa tamamlama onayı + güncelleme
        if self.db_manager is None:
            messagebox.showinfo(
                "Bilgi", "Veritabanı bağlantısı yok — demo modunda güncelleme yapılamaz.",
                parent=self
            )
            return

        if not messagebox.askyesno(
            "Aşama Tamamla",
            f"#{sip_no} — «{asama_adi}» aşamasını TAMAMLANDI olarak işaretlemek istediğinizden emin misiniz?",
            parent=self,
        ):
            return

        # DB'den de kontrol et (yarış durumu önlemi) ve güncelle
        try:
            self._asama_db_guncelle(sip_no, asama_key, asama_adi, idx)
        except Exception as e:
            logger.exception("Aşama DB güncelleme hatası")
            messagebox.showerror("Hata", f"Güncelleme başarısız:\n{e}", parent=self)

    def _asama_db_guncelle(self, sip_no: str, asama_key: str, asama_adi: str, idx: int):
        """DB'den önceki aşamaları kontrol edip bu aşamayı tamamla."""
        tarih_kol, metin_kol = self._ASAMA_DB_KOLON.get(asama_key, (None, None))
        if not tarih_kol:
            messagebox.showwarning(
                "Uyarı",
                f"'{asama_key}' aşaması bu ekrandan güncellenemiyor.\nİlgili üretim formunu kullanın.",
                parent=self,
            )
            return

        # Önceki tüm aşamaların DB kontrolü
        with self.db_manager.sql_cursor() as cur:
            # Tüm ilgili kolon değerlerini tek sorguda çek
            select_cols = []
            for k in self._ASAMA_SIRASI[: idx + 1]:
                tc, _ = self._ASAMA_DB_KOLON.get(k, (None, None))
                if tc and tc not in select_cols:
                    select_cols.append(tc)
            if not select_cols:
                select_cols = [tarih_kol]

            cols_sql = ", ".join(f"ISNULL({c}, '') AS {c}" for c in select_cols)
            cur.execute(
                f"SELECT {cols_sql} FROM SIPARISLER WHERE SIPARISNO = ?", (sip_no,)
            )
            row = cur.fetchone()
            if not row:
                messagebox.showerror("Hata", f"Sipariş bulunamadı: {sip_no}", parent=self)
                return

            row_dict = dict(zip(select_cols, row))

            # Önceki aşama tamamlandı mı?
            if idx > 0:
                onceki_key = self._ASAMA_SIRASI[idx - 1]
                onceki_adi = self._ASAMA_ADLARI.get(onceki_key, onceki_key.upper())
                onceki_tc, _ = self._ASAMA_DB_KOLON.get(onceki_key, (None, None))
                if onceki_tc:
                    onceki_val = row_dict.get(onceki_tc, "")
                    # ORG-07 FIX: None, boş string, "None" string'i ve 1900-01-01
                    # gibi sahte tarihleri de yakala — datetime kontrolü ile daha sağlam.
                    onceki_tamam = _asama_val_dolu(onceki_val)
                    if not onceki_tamam:
                        messagebox.showwarning(
                            "⚠  Önceki Aşama Tamamlanmadı",
                            f"#{sip_no} siparişi için\n\n"
                            f"   ❌  Önce  «{onceki_adi}»  aşamasını geçmesi gerek!\n\n"
                            f"«{asama_adi}» aşamasına geçilemez.",
                            parent=self,
                        )
                        return

            # Bu aşama zaten tamamlandı mı?
            mevcut_val = row_dict.get(tarih_kol, "")
            if _asama_val_dolu(mevcut_val):
                messagebox.showinfo(
                    "Zaten Tamamlandı",
                    f"#{sip_no} — {asama_adi} aşaması zaten tamamlanmış.",
                    parent=self,
                )
                return

            # Güncelle
            now = datetime.now()
            now_str = fmt_date(now)

            if asama_key == "onay":
                cur.execute(
                    "UPDATE SIPARISLER SET ONAY_DT=?, ONAY='ONAYLANDI' WHERE SIPARISNO=?",
                    (now, sip_no)
                )
            elif asama_key == "palet":
                # Palet sadece etiket form üzerinden yapılır
                messagebox.showwarning(
                    "Uyarı",
                    "Palet ataması Etiket/Palet formundan yapılmalıdır.",
                    parent=self,
                )
                return
            elif metin_kol and metin_kol != tarih_kol:
                cur.execute(
                    f"UPDATE SIPARISLER SET {tarih_kol}=?, {metin_kol}=? WHERE SIPARISNO=?",
                    (now, now_str, sip_no)
                )
            else:
                cur.execute(
                    f"UPDATE SIPARISLER SET {tarih_kol}=? WHERE SIPARISNO=?",
                    (now, sip_no)
                )

        messagebox.showinfo(
            "✅ Tamamlandı",
            f"#{sip_no} — «{asama_adi}» aşaması başarıyla tamamlandı.\n"
            f"Tarih: {fmt_date(now)}",
            parent=self,
        )
        self.lbl_alt.config(text=f"✅ #{sip_no} — {asama_adi} tamamlandı  {fmt_date(now)}")
        # Listeyi yenile
        self._verileri_db_yukle()
    
    def _excel_export(self):
        """Tablodaki tüm siparişleri Excel dosyasına aktar."""
        if not self.siparisler:
            messagebox.showwarning("Uyarı", "Dışa aktarılacak veri yok.", parent=self)
            return

        # Varsayılan dosya adı
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        default_name = f"siparis_durum_{ts}.xlsx"

        path = filedialog.asksaveasfilename(
            parent=self,
            title="Excel Olarak Kaydet",
            defaultextension=".xlsx",
            initialfile=default_name,
            filetypes=[
                ("Excel Çalışma Kitabı", "*.xlsx"),
                ("CSV (virgülle ayrılmış)", "*.csv"),
                ("Tümü", "*.*"),
            ],
        )
        if not path:
            return

        ext = os.path.splitext(path)[1].lower()

        try:
            if ext == ".csv":
                self._excel_export_csv(path)
            else:
                self._excel_export_xlsx(path)

            self.lbl_alt.config(text=f"✓ Dışa aktarıldı: {os.path.basename(path)}")
            if messagebox.askyesno("Başarılı",
                                   f"Dosya kaydedildi:\n{path}\n\nDosyayı açmak ister misiniz?",
                                   parent=self):
                try:
                    os.startfile(path)
                except Exception:
                    pass
        except Exception as e:
            logger.exception("Excel export hatası")
            messagebox.showerror("Hata", f"Dışa aktarma başarısız:\n{e}", parent=self)

    def _excel_export_xlsx(self, path: str):
        """openpyxl ile XLSX yazar."""
        import openpyxl
        from openpyxl.styles import (Font, PatternFill, Alignment,
                                      Border, Side)

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Sipariş Durum"

        # Renk sabitleri
        HDR_FILL  = PatternFill("solid", fgColor="1F3864")
        HDR_FONT  = Font(color="FFFFFF", bold=True, size=10)
        EVEN_FILL = PatternFill("solid", fgColor="EBF3FF")
        ODD_FILL  = PatternFill("solid", fgColor="FFFFFF")
        DONE_FILL = PatternFill("solid", fgColor="C6EFCE")  # yeşil — tamamlandı
        WAIT_FILL = PatternFill("solid", fgColor="FFEB9C")  # sarı  — bekliyor
        LATE_FILL = PatternFill("solid", fgColor="FFC7CE")  # kırmızı — geç
        THIN = Side(style="thin", color="CCCCCC")
        border = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
        center = Alignment(horizontal="center", vertical="center", wrap_text=True)
        left   = Alignment(horizontal="left",   vertical="center", wrap_text=True)

        from models.project_model import ASAMA_KOLON_SIRASI

        # Başlık satırı
        base_headers = ["Sipariş numarası", "Model", "Renk", "Renk 2", "Müşteri",
                         "Sipariş tarihi", "Olası teslim tarihi", "Adet", "Metre kare"]
        asama_headers = []
        for a in ASAMA_KOLON_SIRASI:
            asama_headers.append(_ASAMA_BASLIK_UZUN.get(a["key"], a["ad"]))
            if a.get("key") == "paket":
                asama_headers.append("Paket adedi")
        headers = base_headers + asama_headers

        ws.row_dimensions[1].height = 30
        for col_idx, hdr in enumerate(headers, start=1):
            cell = ws.cell(row=1, column=col_idx, value=hdr)
            cell.fill      = HDR_FILL
            cell.font      = HDR_FONT
            cell.alignment = center
            cell.border    = border

        # Veri satırları
        for row_idx, siparis in enumerate(self.siparisler, start=2):
            even = (row_idx % 2 == 0)
            row_fill = EVEN_FILL if even else ODD_FILL

            base_vals = [
                siparis.siparis_no,
                siparis.model or "",
                siparis.renk or "",
                siparis.renk2 or "",
                siparis.musteri_adi or "",
                fmt_date(siparis.siparis_tarihi) if siparis.siparis_tarihi else "",
                fmt_date(siparis.teslim_tarihi) if siparis.teslim_tarihi else "",
                siparis.adet or 0,
                round(float(siparis.metrekare or 0), 2),
            ]

            # Aşama değerleri
            asama_vals = []
            for a in ASAMA_KOLON_SIRASI:
                asama_obj = siparis.asamalar.get(a["key"])
                if asama_obj is None:
                    asama_vals.append("-")
                elif asama_obj.bitis_tarihi:
                    asama_vals.append(
                        fmt_date(asama_obj.bitis_tarihi)
                        if hasattr(asama_obj.bitis_tarihi, "strftime") else str(asama_obj.bitis_tarihi)
                    )
                else:
                    from models.project_model import AsamaDurumu
                    if asama_obj.durum == AsamaDurumu.BEKLIYOR:
                        asama_vals.append("Bekliyor")
                    elif asama_obj.durum == AsamaDurumu.DEVAM_EDIYOR:
                        asama_vals.append("Devam Ediyor")
                    else:
                        asama_vals.append("")

                if a.get("key") == "paket":
                    try:
                        _pkadet = int(round(float(getattr(siparis, "pkadet", 0) or 0)))
                    except Exception:
                        _pkadet = 0
                    asama_vals.append(_pkadet if _pkadet else "")

            all_vals = base_vals + asama_vals
            ws.row_dimensions[row_idx].height = 18

            for col_idx, val in enumerate(all_vals, start=1):
                cell = ws.cell(row=row_idx, column=col_idx, value=val)
                cell.border    = border
                cell.alignment = center if col_idx not in (5,) else left

                # Aşama kolonlarını renklendir
                if col_idx > len(base_headers):
                    v = str(val)
                    if v in ("", "-"):
                        pass  # varsayılan zemin
                    elif v == "Bekliyor":
                        cell.fill = WAIT_FILL
                    elif v in ("Devam Ediyor",):
                        cell.fill = PatternFill("solid", fgColor="BDD7EE")
                    elif "." in v:  # tarih formatı → tamamlandı
                        cell.fill = DONE_FILL
                    elif "Geç" in v or "geç" in v:
                        cell.fill = LATE_FILL
                    else:
                        cell.fill = row_fill
                else:
                    cell.fill = row_fill

        # Kolon genişlikleri
        col_widths = [18, 12, 20, 16, 22, 16, 20, 7, 12] + [18]*len(asama_headers)
        for i, w in enumerate(col_widths, start=1):
            ws.column_dimensions[
                openpyxl.utils.get_column_letter(i)
            ].width = w

        # Dondur — başlık satırı sabit kalsın
        ws.freeze_panes = "A2"

        # Otomatik filtre
        ws.auto_filter.ref = ws.dimensions

        wb.save(path)
        logger.info("Excel kaydedildi: %s (%d satır)", path, len(self.siparisler))

    def _excel_export_csv(self, path: str):
        """UTF-8 BOM CSV yazar (Excel doğrudan açar)."""
        import csv
        from models.project_model import ASAMA_KOLON_SIRASI, AsamaDurumu

        base_headers = ["Sipariş numarası", "Model", "Renk", "Renk 2", "Müşteri",
                         "Sipariş tarihi", "Olası teslim tarihi", "Adet", "Metre kare"]
        asama_headers = []
        for a in ASAMA_KOLON_SIRASI:
            asama_headers.append(_ASAMA_BASLIK_UZUN.get(a["key"], a["ad"]))
            if a.get("key") == "paket":
                asama_headers.append("Paket adedi")

        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f, delimiter=";")
            writer.writerow(base_headers + asama_headers)

            for siparis in self.siparisler:
                row = [
                    siparis.siparis_no,
                    siparis.model or "",
                    siparis.renk or "",
                    siparis.renk2 or "",
                    siparis.musteri_adi or "",
                    fmt_date(siparis.siparis_tarihi) if siparis.siparis_tarihi else "",
                    fmt_date(siparis.teslim_tarihi) if siparis.teslim_tarihi else "",
                    siparis.adet or 0,
                    round(float(siparis.metrekare or 0), 2),
                ]
                for a in ASAMA_KOLON_SIRASI:
                    asama_obj = siparis.asamalar.get(a["key"])
                    if asama_obj is None:
                        row.append("-")
                    elif asama_obj.bitis_tarihi:
                        row.append(
                            fmt_date(asama_obj.bitis_tarihi)
                            if hasattr(asama_obj.bitis_tarihi, "strftime") else str(asama_obj.bitis_tarihi)
                        )
                    else:
                        if asama_obj.durum == AsamaDurumu.BEKLIYOR:
                            row.append("Bekliyor")
                        elif asama_obj.durum == AsamaDurumu.DEVAM_EDIYOR:
                            row.append("Devam")
                        else:
                            row.append("")

                    if a.get("key") == "paket":
                        try:
                            _pkadet = int(round(float(getattr(siparis, "pkadet", 0) or 0)))
                        except Exception:
                            _pkadet = 0
                        row.append(_pkadet if _pkadet else "")
                writer.writerow(row)

        logger.info("CSV kaydedildi: %s (%d satır)", path, len(self.siparisler))


# ============================================================
# STANDALONE TEST
# ============================================================

if __name__ == "__main__":
    root = tk.Tk()
    root.title("MDS - Sipariş Durum Takibi")
    root.geometry("1400x800")
    
    widget = SiparisTakipWidget(root)
    widget.pack(fill="both", expand=True)
    
    root.mainloop()
