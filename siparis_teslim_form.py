import tkinter as tk
from tkinter import ttk, messagebox
from datetime import datetime
import logging
import re

from core.order_workflow_service import OrderWorkflowService, OrderWorkflowError
from ui.date_widgets import create_tr_date_widget
from ui.ui_helpers import fmt_date, fmt_date_only

logger = logging.getLogger(__name__)


class SiparisTeslimForm(tk.Toplevel):
    DELIVERY_TYPES = ("KARGO", "FABRİKA TESLİM")

    def __init__(self, parent, db_manager, initial_siparis_no: str = "", on_saved=None):
        super().__init__(parent)
        try:
            self.withdraw()
        except Exception:
            pass
        self.parent = parent
        self.db = db_manager
        self.on_saved = on_saved
        self.workflow = OrderWorkflowService(db_manager)
        self.current_snapshot = None

        self.var_siparis_no = tk.StringVar()
        self.var_musteri = tk.StringVar()
        self.var_model = tk.StringVar()
        self.var_renk = tk.StringVar()
        self.var_renk2 = tk.StringVar()
        self.var_ozellik = tk.StringVar()
        self.var_siparis_turu = tk.StringVar()
        self.var_teslim_sekli = tk.StringVar()
        self.var_teslim_turu = tk.StringVar(value=self.DELIVERY_TYPES[0])
        self.var_paket_adet = tk.StringVar()
        self.var_adet = tk.StringVar()
        self.var_toplam_m2 = tk.StringVar()
        self.var_paketleme_tarih = tk.StringVar()
        self.var_planlanan_teslim = tk.StringVar()
        self.var_sevk_tarih = tk.StringVar()
        self.var_durum = tk.StringVar(value="Sipariş numarası girip GETİR deyin.")
        self.var_aciklama = tk.StringVar()
        self.var_teslim_tarihi = tk.StringVar(value=datetime.now().strftime("%d.%m.%Y"))
        self.var_teslim_saati = tk.StringVar(value=datetime.now().strftime("%H:%M"))

        self.btn_kaydet = None
        self.lbl_durum = None
        self.lbl_aciklama = None
        self.ent_siparis_no = None
        self._auto_load_timer = None

        self._configure_window()
        self._build_ui()

        # 6 rakam girilince otomatik getir
        self.var_siparis_no.trace_add("write", self._on_siparis_no_change)

        self.bind("<Escape>", lambda _e: self.destroy())
        if initial_siparis_no:
            self.var_siparis_no.set(str(initial_siparis_no).strip())
            self.after(80, self._load_order)
        else:
            self.after(80, lambda: self.ent_siparis_no.focus_set() if self.ent_siparis_no else None)

    def _configure_window(self):
        self.title("Sipariş Teslim Et")
        self.configure(bg="#0f172a")
        screen_w = self.winfo_screenwidth() or 1280
        screen_h = self.winfo_screenheight() or 720
        self.geometry(f"{screen_w}x{screen_h}+0+0")
        self.minsize(1100, 700)
        self.resizable(True, True)
        try:
            self.transient(self.parent)
        except Exception:
            pass
        # Tam ekran — iki deneme: zoomed ve geometry
        self.after(10, self._maximize_window)
        self.after(300, self._maximize_window)

    def _maximize_window(self):
        try:
            self.state("zoomed")
        except Exception:
            try:
                sw = self.winfo_screenwidth()
                sh = self.winfo_screenheight()
                self.geometry(f"{sw}x{sh}+0+0")
            except Exception:
                pass
        try:
            self.deiconify()
        except Exception:
            pass

    def _build_ui(self):
        root = tk.Frame(self, bg="#0f172a")
        root.pack(fill="both", expand=True)

        header = tk.Frame(root, bg="#111827")
        header.pack(fill="x", padx=14, pady=(14, 8))
        tk.Label(
            header,
            text="SİPARİŞ TESLİM ET",
            font=("Segoe UI", 20, "bold"),
            fg="#f8fafc",
            bg="#111827",
        ).pack(anchor="w", padx=18, pady=(14, 0))
        tk.Label(
            header,
            text="Sipariş numarası veya barkod okut, detayları kontrol et ve teslim kaydını oluştur.",
            font=("Segoe UI", 10),
            fg="#93c5fd",
            bg="#111827",
        ).pack(anchor="w", padx=18, pady=(4, 10))

        search = tk.Frame(root, bg="#e5e7eb")
        search.pack(fill="x", padx=14, pady=(0, 10))
        search.columnconfigure(1, weight=1)

        tk.Label(search, text="Sipariş No / Barkod:", font=("Segoe UI", 10, "bold"), bg="#e5e7eb", fg="#0f172a").grid(
            row=0, column=0, padx=(14, 8), pady=12, sticky="w"
        )
        self.ent_siparis_no = tk.Entry(search, textvariable=self.var_siparis_no, font=("Segoe UI", 12, "bold"), width=28)
        self.ent_siparis_no.grid(row=0, column=1, padx=(0, 10), pady=12, sticky="ew")
        self.ent_siparis_no.bind("<Return>", lambda _e: self._load_order())

        tk.Button(
            search,
            text="GETİR",
            font=("Segoe UI", 10, "bold"),
            bg="#2563eb",
            fg="white",
            relief="flat",
            padx=18,
            pady=6,
            command=self._load_order,
            cursor="hand2",
        ).grid(row=0, column=2, padx=(0, 8), pady=12)
        tk.Button(
            search,
            text="TEMİZLE",
            font=("Segoe UI", 10, "bold"),
            bg="#475569",
            fg="white",
            relief="flat",
            padx=16,
            pady=6,
            command=self._clear_form,
            cursor="hand2",
        ).grid(row=0, column=3, padx=(0, 14), pady=12)
        tk.Button(
            search,
            text="TESLİME HAZIR LİSTE",
            font=("Segoe UI", 10, "bold"),
            bg="#0f766e",
            fg="white",
            relief="flat",
            padx=16,
            pady=6,
            command=self._open_ready_list,
            cursor="hand2",
        ).grid(row=0, column=4, padx=(0, 14), pady=12)

        body = tk.Frame(root, bg="#0f172a")
        body.pack(fill="both", expand=True, padx=14, pady=(0, 14))
        body.columnconfigure(0, weight=3)
        body.columnconfigure(1, weight=2)
        body.rowconfigure(0, weight=1)

        left = tk.LabelFrame(
            body,
            text=" Sipariş Detayı ",
            bg="#111827",
            fg="#e2e8f0",
            font=("Segoe UI", 10, "bold"),
            bd=1,
            relief="groove",
            padx=14,
            pady=14,
        )
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        left.columnconfigure(1, weight=1)
        left.columnconfigure(3, weight=1)

        fields = [
            ("Müşteri", self.var_musteri, 0, 0),
            ("Model", self.var_model, 0, 2),
            ("Renk", self.var_renk, 1, 0),
            ("Renk 2", self.var_renk2, 1, 2),
            ("Özellik", self.var_ozellik, 2, 0),
            ("Sipariş Türü", self.var_siparis_turu, 2, 2),
            ("Teslim Şekli", self.var_teslim_sekli, 3, 0),
            ("Teslim Türü", self.var_teslim_turu, 3, 2),
            ("Paket Adedi", self.var_paket_adet, 4, 0),
            ("Adet", self.var_adet, 4, 2),
            ("Toplam m²", self.var_toplam_m2, 5, 0),
            ("Paketleme Tarihi", self.var_paketleme_tarih, 5, 2),
            ("Planlanan Teslim", self.var_planlanan_teslim, 6, 0),
            ("Mevcut Sevk", self.var_sevk_tarih, 6, 2),
        ]
        for label, var, row, col in fields:
            self._add_readonly_field(left, label, var, row=row, col=col)

        tk.Label(left, text="Açıklama", font=("Segoe UI", 9, "bold"), fg="#94a3b8", bg="#111827").grid(
            row=7, column=0, padx=(0, 8), pady=(10, 6), sticky="nw"
        )
        self.lbl_aciklama = tk.Label(
            left,
            textvariable=self.var_aciklama,
            font=("Segoe UI", 10),
            fg="#f8fafc",
            bg="#1f2937",
            anchor="nw",
            justify="left",
            wraplength=520,
            padx=10,
            pady=10,
            relief="flat",
            bd=0,
        )
        self.lbl_aciklama.grid(row=7, column=1, columnspan=3, sticky="ew", pady=(10, 6))

        right = tk.LabelFrame(
            body,
            text=" Teslim Kaydı ",
            bg="#111827",
            fg="#e2e8f0",
            font=("Segoe UI", 10, "bold"),
            bd=1,
            relief="groove",
            padx=16,
            pady=16,
        )
        right.grid(row=0, column=1, sticky="nsew")
        right.columnconfigure(0, weight=1)
        right.rowconfigure(3, weight=1)  # info_box genişler

        # ── Aşama / Teslim bilgi satırı ─────────────────────────────────────
        self.lbl_asama_bilgi = tk.Label(
            right,
            text="",
            font=("Segoe UI", 14, "bold"),
            fg="#ffffff",
            bg="#1e3a5f",
            padx=16,
            pady=14,
            anchor="w",
            justify="left",
            wraplength=460,
        )
        self.lbl_asama_bilgi.grid(row=0, column=0, sticky="ew", pady=(0, 8))

        self.lbl_durum = tk.Label(
            right,
            textvariable=self.var_durum,
            font=("Segoe UI", 13, "bold"),
            fg="#f8fafc",
            bg="#1d4ed8",
            padx=14,
            pady=12,
            wraplength=380,
            justify="left",
        )
        self.lbl_durum.grid(row=1, column=0, sticky="ew", pady=(0, 16))

        action_form = tk.Frame(right, bg="#111827")
        action_form.grid(row=2, column=0, sticky="ew")
        action_form.columnconfigure(1, weight=1)

        tk.Label(action_form, text="Teslim Tarihi", font=("Segoe UI", 10, "bold"), fg="#cbd5e1", bg="#111827").grid(
            row=0, column=0, sticky="w", pady=(0, 8)
        )
        tarih_wrap = tk.Frame(action_form, bg="#111827")
        tarih_wrap.grid(row=0, column=1, sticky="ew", pady=(0, 8))
        self.ent_teslim_tarih = create_tr_date_widget(
            tarih_wrap,
            textvariable=self.var_teslim_tarihi,
            width=12,
            font=("Segoe UI", 10, "bold"),
            entry_bg="#1f2937",
            entry_fg="#f8fafc",
            entry_border="#334155",
            focus_border="#38bdf8",
            fallback_bg="#1f2937",
            fallback_fg="#f8fafc",
            fallback_border="#334155",
        )
        self.ent_teslim_tarih.pack(side="left", padx=(0, 8))
        tk.Entry(
            tarih_wrap,
            textvariable=self.var_teslim_saati,
            width=7,
            font=("Segoe UI", 10, "bold"),
            justify="center",
            bg="#1f2937",
            fg="#f8fafc",
            insertbackground="#f8fafc",
            relief="flat",
        ).pack(side="left")

        tk.Label(action_form, text="Kaydedilecek Tür", font=("Segoe UI", 10, "bold"), fg="#cbd5e1", bg="#111827").grid(
            row=1, column=0, sticky="w", pady=(0, 8)
        )
        cb = ttk.Combobox(
            action_form,
            textvariable=self.var_teslim_turu,
            values=self.DELIVERY_TYPES,
            state="readonly",
            font=("Segoe UI", 10, "bold"),
        )
        cb.grid(row=1, column=1, sticky="ew", pady=(0, 8))

        info_box = tk.Label(
            right,
            text=(
                "Kayıt edildiğinde:\n"
                "• SEVKTARIHI\n"
                "• SEVKTARIHI_Tarih\n"
                "• TESLIMAT\n"
                "alanları güncellenir."
            ),
            font=("Segoe UI", 10),
            fg="#dbeafe",
            bg="#0f766e",
            justify="left",
            anchor="nw",
            padx=14,
            pady=14,
        )
        info_box.grid(row=3, column=0, sticky="nsew", pady=(10, 16))

        btns = tk.Frame(right, bg="#111827")
        btns.grid(row=4, column=0, sticky="ew")
        self.btn_kaydet = tk.Button(
            btns,
            text="TESLİM KAYDI OLUŞTUR",
            font=("Segoe UI", 11, "bold"),
            bg="#16a34a",
            fg="white",
            relief="flat",
            padx=18,
            pady=10,
            command=self._save_delivery,
            cursor="hand2",
            state="disabled",
        )
        self.btn_kaydet.pack(side="left")
        tk.Button(
            btns,
            text="KAPAT",
            font=("Segoe UI", 11, "bold"),
            bg="#dc2626",
            fg="white",
            relief="flat",
            padx=18,
            pady=10,
            command=self.destroy,
            cursor="hand2",
        ).pack(side="right")

    def _add_readonly_field(self, parent, label_text: str, variable: tk.StringVar, *, row: int, col: int):
        tk.Label(parent, text=label_text, font=("Segoe UI", 9, "bold"), fg="#94a3b8", bg="#111827").grid(
            row=row, column=col, padx=(0, 8), pady=6, sticky="w"
        )
        entry = ttk.Entry(parent, textvariable=variable, state="readonly", font=("Segoe UI", 10))
        entry.grid(row=row, column=col + 1, padx=(0, 14), pady=6, sticky="ew")

    def _clear_form(self):
        self.current_snapshot = None
        self.var_siparis_no.set("")
        for var in (
            self.var_musteri,
            self.var_model,
            self.var_renk,
            self.var_renk2,
            self.var_ozellik,
            self.var_siparis_turu,
            self.var_teslim_sekli,
            self.var_paket_adet,
            self.var_adet,
            self.var_toplam_m2,
            self.var_paketleme_tarih,
            self.var_planlanan_teslim,
            self.var_sevk_tarih,
            self.var_aciklama,
        ):
            var.set("")
        self.var_teslim_turu.set(self.DELIVERY_TYPES[0])
        self.var_teslim_tarihi.set(datetime.now().strftime("%d.%m.%Y"))
        self.var_teslim_saati.set(datetime.now().strftime("%H:%M"))
        self._set_state("Sipariş numarası girip GETİR deyin.", "#1d4ed8")
        if hasattr(self, "lbl_asama_bilgi"):
            self.lbl_asama_bilgi.config(text="", bg="#1e3a5f")
        if self.btn_kaydet is not None:
            self.btn_kaydet.config(state="disabled")
        if self.ent_siparis_no is not None:
            self.ent_siparis_no.focus_set()
            self.ent_siparis_no.selection_range(0, "end")

    def _extract_sip_no(self, raw: str) -> str:
        text = str(raw or "").strip()
        if not text:
            return ""
        match = re.search(r"(\d{5,})", text)
        if match:
            return match.group(1)
        return "".join(ch for ch in text if ch.isdigit())

    def _fmt_m2(self, value) -> str:
        try:
            num = float(value or 0)
        except Exception:
            num = 0.0
        text = f"{num:,.2f}"
        return text.replace(",", "__TMP__").replace(".", ",").replace("__TMP__", ".") + " m²"

    def _fmt_delivery_date_only(self, value) -> str:
        """Teslim/Sevk tarihini sadece gg.aa.yyyy olarak güvenli formatlar."""
        if not value:
            return ""

        try:
            return fmt_date_only(value)
        except Exception:
            pass

        text = str(value).strip()
        if not text:
            return ""

        for fmt in (
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%d %H:%M",
            "%Y-%m-%d",
            "%d.%m.%Y %H:%M:%S",
            "%d.%m.%Y %H:%M",
            "%d.%m.%Y",
        ):
            try:
                return datetime.strptime(text[:19], fmt).strftime("%d.%m.%Y")
            except Exception:
                continue

        return text[:10]

    def _build_already_delivered_message(self, snapshot: dict) -> str:
        """Zaten teslim edilmiş sipariş için net kullanıcı mesajı üretir."""
        sevk_tarih = snapshot.get("sevk_tarih")
        teslim_tarih_text = self._fmt_delivery_date_only(sevk_tarih)

        teslim_turu = (
            snapshot.get("teslimat")
            or self.var_teslim_turu.get()
            or snapshot.get("teslim_sekli")
            or "TESLİM"
        )
        teslim_turu = str(teslim_turu).strip().upper()

        if teslim_tarih_text:
            return f"Bu sipariş {teslim_tarih_text} tarihinde {teslim_turu} şeklinde zaten teslim edilmiştir."

        return f"Bu sipariş {teslim_turu} şeklinde zaten teslim edilmiştir."

    def _load_order(self):
        siparis_no = self._extract_sip_no(self.var_siparis_no.get())
        if not siparis_no:
            messagebox.showwarning("Uyarı", "Geçerli bir sipariş numarası girin.", parent=self)
            return
        self.var_siparis_no.set(siparis_no)

        try:
            snapshot = self.workflow.get_delivery_snapshot(siparis_no)
        except OrderWorkflowError as exc:
            self.current_snapshot = None
            self._set_state(str(exc), "#b91c1c")
            if self.btn_kaydet is not None:
                self.btn_kaydet.config(state="disabled")
            messagebox.showwarning("Bilgi", str(exc), parent=self)
            return
        except Exception as exc:
            logger.exception("Sipariş teslim detayı okunamadı")
            self.current_snapshot = None
            self._set_state("Sipariş detayı okunamadı.", "#b91c1c")
            if self.btn_kaydet is not None:
                self.btn_kaydet.config(state="disabled")
            messagebox.showerror("Hata", f"Sipariş detayı okunamadı:\n{exc}", parent=self)
            return

        self.current_snapshot = snapshot
        self.var_musteri.set(snapshot["musteri"])
        self.var_model.set(snapshot["model"])
        self.var_renk.set(snapshot["renk"])
        self.var_renk2.set(snapshot["renk2"])
        self.var_ozellik.set(snapshot["ozellik"])
        self.var_siparis_turu.set(snapshot["siparis_turu"])
        self.var_teslim_sekli.set(snapshot["teslim_sekli"])
        self.var_teslim_turu.set(snapshot["teslimat"])
        self.var_paket_adet.set(str(snapshot["paket_adet"]))
        self.var_adet.set(str(snapshot["adet"]))
        self.var_toplam_m2.set(self._fmt_m2(snapshot["toplam_m2"]))
        self.var_paketleme_tarih.set(fmt_date(snapshot["paketleme_tarih"]))
        self.var_planlanan_teslim.set(fmt_date(snapshot["planlanan_teslim_tarih"]))
        self.var_sevk_tarih.set(fmt_date(snapshot["sevk_tarih"]))
        self.var_aciklama.set(snapshot["aciklama"] or "-")

        if snapshot["sevk_tarih"]:
            self.var_teslim_tarihi.set(fmt_date_only(snapshot["sevk_tarih"]))
            self.var_teslim_saati.set(datetime.strftime(snapshot["sevk_tarih"], "%H:%M"))
        else:
            self.var_teslim_tarihi.set(datetime.now().strftime("%d.%m.%Y"))
            self.var_teslim_saati.set(datetime.now().strftime("%H:%M"))

        if snapshot["deliverable"]:
            self._set_state(f"Hazır: #{siparis_no} için teslim kaydı oluşturabilirsiniz.", "#166534")
            if self.btn_kaydet is not None:
                self.btn_kaydet.config(state="normal")
        else:
            if snapshot.get("sevk_tarih"):
                mesaj = self._build_already_delivered_message(snapshot)
            else:
                mesaj = snapshot.get("deliverable_reason") or snapshot.get("durum") or "Bu sipariş teslim için uygun değil."

            self._set_state(mesaj, "#92400e")
            if self.btn_kaydet is not None:
                self.btn_kaydet.config(state="disabled")

        self._set_asama_bilgi(snapshot)

    def _on_siparis_no_change(self, *_):
        """6 rakam girilince otomatik GETİR tetikler."""
        if self._auto_load_timer:
            try:
                self.after_cancel(self._auto_load_timer)
            except Exception:
                pass
            self._auto_load_timer = None
        raw = self.var_siparis_no.get()
        digits = "".join(c for c in raw if c.isdigit())
        if len(digits) >= 6:
            self._auto_load_timer = self.after(350, self._load_order)

    def _set_state(self, text: str, bg: str):
        self.var_durum.set(text)
        if self.lbl_durum is not None:
            self.lbl_durum.config(bg=bg)

    def _set_asama_bilgi(self, snapshot: dict):
        if not hasattr(self, "lbl_asama_bilgi"):
            return

        aktif_asama = snapshot.get("aktif_asama") or ""
        teslim_gun_kalan = snapshot.get("teslim_gun_kalan")

        if not aktif_asama:
            self.lbl_asama_bilgi.config(text="", bg="#1e3a5f")
            return

        # Sipariş zaten teslim edilmişse "teslim tarihi geçti" uyarısı gösterme.
        # Onun yerine net teslim bilgisini göster.
        if snapshot.get("sevk_tarih"):
            teslim_mesaj = self._build_already_delivered_message(snapshot)
            text = (
                f"📍  Sipariş şu anda  →  {aktif_asama}  aşamasında\n"
                f"✅  {teslim_mesaj}"
            )
            self.lbl_asama_bilgi.config(text=text, bg="#166534", fg="#ffffff")
            return

        # Aşama satırı
        asama_satir = f"📍  Sipariş şu anda  →  {aktif_asama}  aşamasında"

        # Teslim satırı
        if teslim_gun_kalan is None:
            teslim_satir = ""
            bg = "#1e3a5f"
        elif teslim_gun_kalan < 0:
            teslim_satir = f"⚠️  Teslim tarihi  {abs(teslim_gun_kalan)} gün geçti!"
            bg = "#7c2d12"
        elif teslim_gun_kalan == 0:
            teslim_satir = "🔴  Bugün teslim günü!"
            bg = "#7c2d12"
        elif teslim_gun_kalan <= 3:
            teslim_satir = f"🟠  Teslime {teslim_gun_kalan} gün kaldı"
            bg = "#78350f"
        elif teslim_gun_kalan <= 7:
            teslim_satir = f"🟡  Teslime {teslim_gun_kalan} gün kaldı"
            bg = "#1e3a5f"
        else:
            teslim_satir = f"🟢  Teslime {teslim_gun_kalan} gün kaldı"
            bg = "#1e3a5f"

        text = asama_satir + (f"\n{teslim_satir}" if teslim_satir else "")
        self.lbl_asama_bilgi.config(text=text, bg=bg, fg="#ffffff")

    def _parse_delivery_datetime(self) -> datetime:
        date_text = self.var_teslim_tarihi.get().strip()
        time_text = self.var_teslim_saati.get().strip() or "00:00"

        parsed_date = None
        for fmt in ("%d.%m.%Y", "%d.%m.%y", "%Y-%m-%d"):
            try:
                parsed_date = datetime.strptime(date_text, fmt)
                break
            except ValueError:
                continue
        if parsed_date is None:
            raise ValueError("Teslim tarihi geçersiz. Format: gg.aa.yyyy")

        if not re.fullmatch(r"\d{1,2}:\d{2}", time_text):
            raise ValueError("Teslim saati geçersiz. Format: SS:DD")

        hour_text, minute_text = time_text.split(":", 1)
        hour = int(hour_text)
        minute = int(minute_text)
        if hour < 0 or hour > 23 or minute < 0 or minute > 59:
            raise ValueError("Teslim saati 00:00 - 23:59 aralığında olmalı.")

        return parsed_date.replace(hour=hour, minute=minute)

    def _save_delivery(self):
        snapshot = self.current_snapshot
        if not snapshot:
            messagebox.showwarning("Uyarı", "Önce sipariş detayını getirin.", parent=self)
            return

        try:
            sevk_dt = self._parse_delivery_datetime()
        except ValueError as exc:
            messagebox.showwarning("Uyarı", str(exc), parent=self)
            return

        teslim_turu = self.var_teslim_turu.get().strip() or self.DELIVERY_TYPES[0]
        actor = getattr(self.parent, "kullanici", "") or getattr(self.parent, "ad_soyad", "") or ""

        try:
            result = self.workflow.mark_delivered(
                snapshot["siparis_no"],
                sevk_dt=sevk_dt,
                teslimat=teslim_turu,
                actor=actor,
            )
        except OrderWorkflowError as exc:
            self._set_state(str(exc), "#b91c1c")
            messagebox.showwarning("Teslim", str(exc), parent=self)
            return
        except Exception as exc:
            logger.exception("Sipariş teslim kaydı oluşturulamadı")
            self._set_state("Teslim kaydı oluşturulamadı.", "#b91c1c")
            messagebox.showerror("Hata", f"Teslim kaydı oluşturulamadı:\n{exc}", parent=self)
            return

        self.var_sevk_tarih.set(fmt_date(result["when"]))
        self._set_state(f"Kaydedildi: #{result['siparis_no']} teslim edildi.", "#166534")
        if self.btn_kaydet is not None:
            self.btn_kaydet.config(state="disabled")

        try:
            if callable(self.on_saved):
                self.on_saved()
        except Exception:
            pass

        messagebox.showinfo(
            "Başarılı",
            (
                f"Sipariş teslim edildi.\n\n"
                f"Sipariş No: {result['siparis_no']}\n"
                f"Müşteri: {result['musteri']}\n"
                f"Teslim Türü: {result['teslimat']}\n"
                f"Tarih: {fmt_date(result['when'])}"
            ),
            parent=self,
        )
        self._load_order()

    def _open_ready_list(self):
        try:
            from ui.teslime_hazir_form import TeslimeHazirForm
            form = TeslimeHazirForm(self.parent, self.db)
            try:
                form.lift()
                form.focus_force()
            except Exception:
                pass
        except Exception as exc:
            logger.exception("Teslime hazır liste açılamadı")
            messagebox.showerror("Hata", f"Teslime hazır liste açılamadı:\n{exc}", parent=self)


def open_siparis_teslim_form(parent, db_manager, initial_siparis_no: str = "", on_saved=None):
    form = SiparisTeslimForm(
        parent,
        db_manager=db_manager,
        initial_siparis_no=initial_siparis_no,
        on_saved=on_saved,
    )
    try:
        form.lift()
        form.focus_force()
    except Exception:
        pass
    return form
