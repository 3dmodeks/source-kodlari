# ui/ofis_form.py
# MDS CRM — Ofis Ana Ekranı
# YouTube tarzı açılıp kapanan sol panel
# Yöntem: grid + pack_propagate(False) ile doğal kırpma — pack_forget/pack YOK

import tkinter as tk
import logging
import os
from datetime import datetime
from pathlib import Path

try:
    from PIL import Image, ImageTk
    PIL_AVAILABLE = True
except ImportError:
    PIL_AVAILABLE = False

logger = logging.getLogger(__name__)

# ── Renkler ────────────────────────────────────────────────
BG_APP   = "#0b0f19"
BG_SIDE  = "#0f172a"
BG_ITEM  = "#0f172a"
BG_HOVER = "#1e293b"
BG_ACT   = "#1a3353"
BG_HDR   = "#1a252f"
ACCENT   = "#3b82f6"
SEP      = "#1e293b"
TXT_P    = "#f1f5f9"
TXT_S    = "#94a3b8"
TXT_A    = "#60a5fa"

# ── Sidebar boyutları ─────────────────────────────────────
W_FULL  = 250   # açık genişlik
W_MINI  = 68    # kapalı genişlik  (sadece ikon)
ICON_W  = 68    # ikon sütunu sabit genişlik
STEP    = 16    # animasyon adımı (px)
DELAY   = 8     # animasyon hızı  (ms)
ITEM_H  = 54    # her menü öğesinin yüksekliği

# ── Modüller ───────────────────────────────────────────────
OFIS_MODULES = [
    {"key": "yeni_siparis",  "label": "Yeni Sipariş Oluştur",    "icon": "📄", "color": "#22c55e"},
    {"key": "siparis_ozeti", "label": "Sipariş Özeti",            "icon": "📊", "color": "#3b82f6"},
    {"key": "teklif_formu",  "label": "Teklif Formu",             "icon": "📋", "color": "#a855f7"},
    {"key": "siparis_durum", "label": "Sipariş Durum Aşaması",    "icon": "🔄", "color": "#14b8a6"},
    {"key": "teslime_hazir", "label": "Teslime Hazır Siparişler", "icon": "🚚", "color": "#f59e0b"},
    {"key": "stok_takip",    "label": "Stok Takip",               "icon": "📦", "color": "#06b6d4"},
]


class OfisForm(tk.Frame):

    def __init__(self, parent, db_manager, on_logout=None, open_module=None):
        super().__init__(parent, bg=BG_APP)
        self.db          = db_manager
        self.on_logout   = on_logout
        self.open_module = open_module

        self._expanded  = True
        self._cur_w     = W_FULL
        self._busy      = False        # animasyon sırasında tekrar basılmasın
        self._active    = None
        self._tip_win   = None
        self._items     = {}           # key → {"bar", "icon", "txt"}

        self._build_ui()

    # ═══════════════════════════════════════════════════════
    #  ÜST HEADER
    # ═══════════════════════════════════════════════════════
    def _build_ui(self):
        self.pack(fill="both", expand=True)

        # ── header bandı ──────────────────────────────────
        hdr = tk.Frame(self, bg=BG_HDR, height=58)
        hdr.pack(fill="x")
        hdr.pack_propagate(False)

        # Hamburger ☰
        hbg = tk.Label(hdr, text="☰",
                       font=("Segoe UI", 22), fg=TXT_P, bg=BG_HDR,
                       padx=14, cursor="hand2")
        hbg.pack(side="left", anchor="center", pady=8)
        hbg.bind("<Button-1>",  lambda e: self._toggle())
        hbg.bind("<Enter>",     lambda e: hbg.config(fg=TXT_A))
        hbg.bind("<Leave>",     lambda e: hbg.config(fg=TXT_P))

        # Logo
        self._logo_img = None
        for lp in [str(Path(__file__).parent.parent / "assets" / "modeks_logo.png"),
                   str(Path(__file__).parent.parent / "assets" / "logo.png"),
                   r"C:\MDSABLON_BG\LOGO\LOGO.png",
                   r"C:\MDSABLON_BG\LOGO\logo.png",
                   str(Path(__file__).parent.parent / "modeks_logo.png"),
                   str(Path(__file__).parent / "modeks_logo.png"),
                   str(Path(__file__).parent / "assets" / "logo.png")]:
            if os.path.isfile(lp):
                try:
                    if PIL_AVAILABLE:
                        img = Image.open(lp)
                        h = 52; w = int(img.width * h / img.height)
                        self._logo_img = ImageTk.PhotoImage(img.resize((w, h), Image.LANCZOS))
                    else:
                        self._logo_img = tk.PhotoImage(file=lp)
                    tk.Label(hdr, image=self._logo_img, bg=BG_HDR, bd=0).pack(
                        side="left", padx=(0, 6), anchor="center", pady=8)
                    break
                except Exception:
                    pass
        if not self._logo_img:
            tk.Label(hdr, text="MODEKS",
                     font=("Segoe UI", 18, "bold"), fg=ACCENT, bg=BG_HDR
                     ).pack(side="left", padx=6, anchor="center", pady=8)

        # Saat — orta
        self._lbl_clock = tk.Label(hdr, text="",
                                   font=("Segoe UI", 15, "bold"),
                                   fg=TXT_P, bg=BG_HDR)
        self._lbl_clock.pack(side="left", expand=True, anchor="center")
        self._tick()

        # Çıkış — sağ
        if self.on_logout:
            tk.Button(hdr, text="✖  Çıkış",
                      font=("Segoe UI", 9, "bold"),
                      bg="#dc2626", fg="white", relief="flat",
                      padx=14, pady=6, cursor="hand2",
                      activebackground="#b91c1c",
                      command=self.on_logout
                      ).pack(side="right", padx=14, pady=12)

        tk.Frame(self, bg=ACCENT, height=2).pack(fill="x")

        # ── gövde: sidebar + içerik ────────────────────────
        body = tk.Frame(self, bg=BG_APP)
        body.pack(fill="both", expand=True)

        # Sidebar — pack_propagate(False) ile sabit genişlik,
        # çocuklar otomatik kırpılır → metin ICON_W'nin solunda kalır
        self._sb = tk.Frame(body, bg=BG_SIDE, width=W_FULL)
        self._sb.pack(side="left", fill="y")
        self._sb.pack_propagate(False)

        self._cnt = tk.Frame(body, bg=BG_APP)
        self._cnt.pack(side="left", fill="both", expand=True)

        self._build_sidebar()
        self._build_welcome()

    # ═══════════════════════════════════════════════════════
    #  SAAT
    # ═══════════════════════════════════════════════════════
    def _tick(self):
        try:
            if not self.winfo_exists(): return
            now = datetime.now()
            g = ["Pzt","Sal","Çar","Per","Cum","Cmt","Paz"]
            a = ["","Oca","Şub","Mar","Nis","May","Haz","Tem","Ağu","Eyl","Eki","Kas","Ara"]
            self._lbl_clock.config(
                text=f"{g[now.weekday()]}  {now.day} {a[now.month]} {now.year}"
                     f"     {now.strftime('%H:%M:%S')}")
            self.after(1000, self._tick)
        except Exception:
            pass

    # ═══════════════════════════════════════════════════════
    #  SIDEBAR
    # ═══════════════════════════════════════════════════════
    def _build_sidebar(self):
        sb = self._sb

        # ── menü öğeleri ──────────────────────────────────
        for mod in OFIS_MODULES:
            self._make_item(sb, mod)

        # ── esnek boşluk ──────────────────────────────────
        tk.Frame(sb, bg=BG_SIDE).pack(fill="both", expand=True)

        # ── ayraç ─────────────────────────────────────────
        tk.Frame(sb, bg=SEP, height=1).pack(fill="x", padx=10, pady=(0, 6))

        # ── kullanıcı satırı ──────────────────────────────
        # Grid: col-0 ikon (ICON_W px sabit), col-1 metin (kırpılır)
        uf = tk.Frame(sb, bg=BG_SIDE, height=48)
        uf.pack(fill="x"); uf.pack_propagate(False)
        uf.columnconfigure(0, minsize=ICON_W)
        uf.columnconfigure(1, weight=1)

        tk.Label(uf, text="👤",
                 font=("Segoe UI", 20), fg="#60a5fa", bg=BG_SIDE
                 ).grid(row=0, column=0, sticky="nsew")

        utxt = tk.Frame(uf, bg=BG_SIDE)
        utxt.grid(row=0, column=1, sticky="nsw", padx=(0, 8))
        tk.Label(utxt, text="OFİS",
                 font=("Segoe UI", 11, "bold"), fg=TXT_P, bg=BG_SIDE,
                 anchor="w").pack(anchor="w")
        tk.Label(utxt, text="Kullanıcı",
                 font=("Segoe UI", 9), fg=TXT_S, bg=BG_SIDE,
                 anchor="w").pack(anchor="w")

    # ── tek öğe: grid ile ikon + metin ────────────────────
    def _make_item(self, parent, mod: dict):
        key   = mod["key"]
        color = mod["color"]

        # Dış çerçeve — sabit yükseklik, pack_propagate(False) ile kırpma aktif
        frm = tk.Frame(parent, bg=BG_ITEM, height=ITEM_H, cursor="hand2")
        frm.pack(fill="x", padx=4, pady=2)
        frm.pack_propagate(False)

        # Grid: 3 sütun
        #  col-0: sol renkli çizgi (4 px, aktif gösterge)
        #  col-1: ikon  (ICON_W - 4 px sabit)
        #  col-2: metin (kalan genişlik — kırpılır)
        frm.columnconfigure(0, minsize=4)
        frm.columnconfigure(1, minsize=ICON_W - 4)
        frm.columnconfigure(2, weight=1)

        bar = tk.Frame(frm, bg=BG_ITEM, width=4)
        bar.grid(row=0, column=0, sticky="ns")

        icon_lbl = tk.Label(frm, text=mod["icon"],
                            font=("Segoe UI", 22), fg=color, bg=BG_ITEM,
                            anchor="center")
        icon_lbl.grid(row=0, column=1, sticky="nsew")

        txt_lbl = tk.Label(frm, text=mod["label"],
                           font=("Segoe UI", 10, "bold"), fg=TXT_P, bg=BG_ITEM,
                           anchor="w")
        txt_lbl.grid(row=0, column=2, sticky="nsew", padx=(2, 8))

        self._items[key] = {"bar": bar, "icon": icon_lbl, "txt": txt_lbl,
                            "frame": frm, "color": color}

        # ── olaylar ───────────────────────────────────────
        def _bg(w_list, bg):
            for w in w_list:
                try: w.config(bg=bg)
                except Exception: pass

        all_w = [frm, bar, icon_lbl, txt_lbl]

        def on_enter(e, k=key):
            if k != self._active:
                _bg(all_w, BG_HOVER)
            if not self._expanded:
                self._show_tip(e, mod["label"], color)

        def on_leave(e, k=key):
            if k != self._active:
                _bg(all_w, BG_ITEM)
            self._hide_tip()

        def on_click(e, k=key):
            self._set_active(k)
            if self.open_module:
                self.open_module(k)

        for w in all_w:
            w.bind("<Enter>",    on_enter)
            w.bind("<Leave>",    on_leave)
            w.bind("<Button-1>", on_click)

    # ── aktif öğe ─────────────────────────────────────────
    def _set_active(self, key: str):
        # Eski aktifi sıfırla
        if self._active and self._active in self._items:
            it = self._items[self._active]
            for w in [it["frame"], it["bar"], it["icon"], it["txt"]]:
                try: w.config(bg=BG_ITEM)
                except Exception: pass
            it["bar"].config(bg=BG_ITEM)

        self._active = key
        if key in self._items:
            it = self._items[key]
            for w in [it["frame"], it["icon"], it["txt"]]:
                try: w.config(bg=BG_ACT)
                except Exception: pass
            it["bar"].config(bg=it["color"])   # renkli sol çizgi
            it["txt"].config(fg=TXT_A)

    # ═══════════════════════════════════════════════════════
    #  TOOLTIP  (kapalı moddayken ikon üzerine gelince)
    # ═══════════════════════════════════════════════════════
    def _show_tip(self, event, text: str, color: str):
        self._hide_tip()
        try:
            x = self._sb.winfo_rootx() + W_MINI + 4
            y = event.widget.winfo_rooty() + 8
            w = tk.Toplevel(self)
            w.wm_overrideredirect(True)
            w.wm_geometry(f"+{x}+{y}")
            w.wm_attributes("-topmost", True)
            tk.Label(w, text=f"  {text}  ",
                     font=("Segoe UI", 10, "bold"),
                     bg=color, fg="white", padx=8, pady=6
                     ).pack()
            self._tip_win = w
        except Exception:
            pass

    def _hide_tip(self):
        try:
            if self._tip_win:
                self._tip_win.destroy()
                self._tip_win = None
        except Exception:
            pass

    # ═══════════════════════════════════════════════════════
    #  TOGGLE — animasyon sadece genişlik değiştirir
    #  Metin etiketleri her zaman widget ağacındadır;
    #  sidebar dar olunca grid col-2 sıfır genişlik alır
    #  → metin doğal olarak görünmez (kırpılır).
    # ═══════════════════════════════════════════════════════
    def _toggle(self):
        if self._busy:
            return
        if self._expanded:
            self._expanded = False
            self._animate(W_MINI)
        else:
            self._expanded = True
            self._animate(W_FULL)

    def _animate(self, target: int):
        self._busy = True
        going_right = target > self._cur_w

        def step():
            if not self.winfo_exists():
                self._busy = False
                return

            if going_right:
                self._cur_w = min(self._cur_w + STEP, target)
            else:
                self._cur_w = max(self._cur_w - STEP, target)

            self._sb.config(width=self._cur_w)

            if self._cur_w != target:
                self.after(DELAY, step)
            else:
                self._busy = False
        step()

    # ═══════════════════════════════════════════════════════
    #  KARŞILAMA EKRANı
    # ═══════════════════════════════════════════════════════
    def _build_welcome(self):
        cf = self._cnt

        top = tk.Frame(cf, bg=BG_APP)
        top.pack(fill="x", padx=40, pady=(32, 0))
        tk.Label(top, text="Hoş Geldiniz",
                 font=("Segoe UI", 26, "bold"), fg=TXT_P, bg=BG_APP,
                 anchor="w").pack(anchor="w")
        tk.Label(top, text="Bir modül seçerek işleme başlayın",
                 font=("Segoe UI", 11), fg=TXT_S, bg=BG_APP,
                 anchor="w").pack(anchor="w", pady=(2, 0))

        tk.Frame(cf, bg=SEP, height=1).pack(fill="x", padx=40, pady=(18, 0))

        grid = tk.Frame(cf, bg=BG_APP)
        grid.pack(fill="both", expand=True, padx=28, pady=20)
        for c in range(3):
            grid.columnconfigure(c, weight=1)

        for i, mod in enumerate(OFIS_MODULES):
            row, col = divmod(i, 3)
            self._make_card(grid, mod, row, col)

    def _make_card(self, parent, mod: dict, row: int, col: int):
        color = mod["color"]
        outer = tk.Frame(parent, bg="#151e30", cursor="hand2")
        outer.grid(row=row, column=col, padx=12, pady=12, sticky="nsew")
        parent.rowconfigure(row, weight=1)

        # renk şerit üstte
        tk.Frame(outer, bg=color, height=4).pack(side="top", fill="x")

        inner = tk.Frame(outer, bg="#151e30")
        inner.pack(fill="both", expand=True, padx=20, pady=20)

        ik = tk.Label(inner, text=mod["icon"],
                      font=("Segoe UI", 38), fg=color, bg="#151e30")
        ik.pack(anchor="w", pady=(4, 6))

        tl = tk.Label(inner, text=mod["label"],
                      font=("Segoe UI", 12, "bold"), fg=TXT_P, bg="#151e30",
                      anchor="w", wraplength=220, justify="left")
        tl.pack(anchor="w")

        bf = tk.Frame(inner, bg="#151e30")
        bf.pack(side="bottom", fill="x", pady=(10, 0))
        btn = tk.Label(bf, text="Aç  →",
                       font=("Segoe UI", 11, "bold"),
                       bg=color, fg="white", cursor="hand2",
                       padx=18, pady=6)
        btn.pack(side="left")

        def _enter(e):
            outer.config(bg="#1c2d46"); inner.config(bg="#1c2d46")
            ik.config(bg="#1c2d46"); tl.config(bg="#1c2d46")
            bf.config(bg="#1c2d46")

        def _leave(e):
            outer.config(bg="#151e30"); inner.config(bg="#151e30")
            ik.config(bg="#151e30"); tl.config(bg="#151e30")
            bf.config(bg="#151e30")

        def _click(e, k=mod["key"]):
            self._set_active(k)
            if self.open_module:
                self.open_module(k)

        for w in [outer, inner, ik, tl, bf, btn]:
            w.bind("<Enter>",    _enter)
            w.bind("<Leave>",    _leave)
            w.bind("<Button-1>", _click)
