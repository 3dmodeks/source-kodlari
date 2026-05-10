from __future__ import annotations

import logging
import threading
import tkinter as tk
from datetime import date, timedelta
from tkinter import ttk, messagebox
from typing import Any, Callable, Optional, Sequence, Tuple

from ui.ui_helpers import fmt_date

logger = logging.getLogger(__name__)

PreparedRow = Tuple[Optional[str], Tuple[Any, ...], Tuple[str, ...]]


def _show_thread_error(owner, message: str):
    try:
        messagebox.showerror("Hata", message, parent=owner)
    except Exception:
        logger.exception("Thread hata mesajı gösterilemedi: %s", message)


def _fmt_datetime(val: Any, with_time: bool = True) -> str:
    return fmt_date(val, include_time=with_time)


def _safe_num(v: Any, default: float = 0.0) -> float:
    try:
        if v is None:
            return default
        if isinstance(v, (int, float)):
            return float(v)

        s = str(v).strip()
        if not s:
            return default

        # 1.234,56 -> 1234.56
        if "." in s and "," in s:
            s = s.replace(".", "").replace(",", ".")
        # 200,00 -> 200.00
        elif "," in s:
            s = s.replace(",", ".")

        return float(s)
    except Exception:
        return default


def _ensure_strip(widget):
    try:
        if getattr(widget, "_mds_opt_strip", None) and widget._mds_opt_strip.winfo_exists():
            return widget._mds_opt_strip
        host = widget if isinstance(widget, (tk.Toplevel, tk.Frame)) else widget.winfo_toplevel()
        frm = tk.Frame(host, bg="#eef4ff", bd=1, relief="solid")
        pb = ttk.Progressbar(frm, mode="indeterminate", length=130)
        lbl = tk.Label(frm, text="Hazır", bg="#eef4ff", fg="#2c3e50", font=("Segoe UI", 8, "bold"))
        pb.pack(side="left", padx=(8, 6), pady=4)
        lbl.pack(side="left", padx=(0, 8), pady=4)
        frm.place(relx=1.0, rely=1.0, anchor="se", x=-10, y=-10)
        frm.lower()
        frm.place_forget()
        widget._mds_opt_strip = frm
        widget._mds_opt_progress = pb
        widget._mds_opt_progress_label = lbl
        return frm
    except Exception:
        return None


def _set_strip(widget, text: str, *, visible: bool = True, indeterminate: bool = False,
               current: Optional[int] = None, total: Optional[int] = None):
    try:
        _ensure_strip(widget)
        frm = getattr(widget, "_mds_opt_strip", None)
        pb = getattr(widget, "_mds_opt_progress", None)
        lbl = getattr(widget, "_mds_opt_progress_label", None)
        if not frm or not pb or not lbl:
            return
        if visible:
            frm.place(relx=1.0, rely=1.0, anchor="se", x=-10, y=-10)
            frm.lift()
            if indeterminate:
                pb.configure(mode="indeterminate")
                try:
                    pb.start(10)
                except Exception:
                    pass
            else:
                try:
                    pb.stop()
                except Exception:
                    pass
                pb.configure(mode="determinate", maximum=max(total or 1, 1))
                if current is None:
                    current = 0
                try:
                    pb["value"] = min(current, total or current or 1)
                except Exception:
                    pass
            lbl.config(text=text)
        else:
            try:
                pb.stop()
            except Exception:
                pass
            frm.place_forget()
    except Exception:
        pass


def _finish_strip(widget, text: str = "Hazır"):
    try:
        _set_strip(widget, text, visible=True, indeterminate=False, current=1, total=1)
        widget.after(1200, lambda w=widget: _set_strip(w, text, visible=False))
    except Exception:
        pass


def _chunk_insert(owner, tree, prepared_rows: Sequence[PreparedRow], *,
                  first_chunk: int = 60, chunk_size: int = 180,
                  clear: bool = True,
                  prefix: str = "Yükleniyor",
                  on_done: Optional[Callable[[int], None]] = None):
    if tree is None:
        return
    token = getattr(owner, "_mds_opt_insert_token", 0) + 1
    owner._mds_opt_insert_token = token
    total = len(prepared_rows)
    if clear:
        try:
            tree.delete(*tree.get_children())
        except Exception:
            pass
    if total == 0:
        _finish_strip(owner, "Kayıt yok")
        if on_done:
            on_done(0)
        return

    def _insert_slice(start: int, size: int):
        if getattr(owner, "_mds_opt_insert_token", None) != token:
            return
        if not tree.winfo_exists():
            return
        end = min(start + size, total)
        for iid, values, tags in prepared_rows[start:end]:
            kw = {"values": values}
            if iid not in (None, ""):
                kw["iid"] = str(iid)
            if tags:
                kw["tags"] = tags
            try:
                tree.insert("", "end", **kw)
            except Exception:
                try:
                    kw.pop("iid", None)
                    tree.insert("", "end", **kw)
                except Exception:
                    logger.debug("Tree insert atlandı", exc_info=True)
        _set_strip(owner, f"{prefix} {end}/{total}", visible=True, indeterminate=False, current=end, total=total)
        if end < total:
            owner.after(1, lambda: _insert_slice(end, chunk_size))
        else:
            _finish_strip(owner, f"Hazır • {total} kayıt")
            if on_done:
                on_done(total)

    _set_strip(owner, f"{prefix} 0/{total}", visible=True, indeterminate=False, current=0, total=total)
    _insert_slice(0, max(1, first_chunk))


def _patch_ayar_form():
    try:
        from ui import ayar_form as mod
    except Exception:
        return
    cls = mod.AyarForm
    if getattr(cls, "_mds_opt_patched", False):
        return

    def _load_data(self):
        _set_strip(self, "Ayarlar okunuyor...", visible=True, indeterminate=True)

        def worker():
            try:
                conn = self.db.get_sql_conn()
                cur = conn.cursor()
                cur.execute("SELECT * FROM AYAR ORDER BY OZELLIK")
                rows = cur.fetchall()
                db_cols = [d[0] for d in cur.description]
                self._pk_col = db_cols[0]
                cur.close()
                prepared = []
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
                    prepared.append((str(row_dict.get(self._pk_col, "")), tuple(values), (tag,)))
                self.after(0, lambda p=prepared: _chunk_insert(self, self.tree, p, first_chunk=40, chunk_size=120,
                                                               prefix="Ayarlar", on_done=lambda n: self.lbl_durum.config(text=f"{n} kayıt yüklendi", fg="#2e7d32")))
            except Exception as e:
                logger.exception("AyarForm yükleme hatası")
                self.after(0, lambda m=str(e): _show_thread_error(self, "Veriler yüklenemedi::\n" + m))

        threading.Thread(target=worker, daemon=True).start()

    cls._load_data = _load_data
    cls._mds_opt_patched = True


def _patch_kullanici_form():
    try:
        from ui import kullanici_form as mod
    except Exception:
        return
    cls = mod.KullaniciForm
    if getattr(cls, "_mds_opt_patched", False):
        return

    def _listele(self):
        _set_strip(self, "Kullanıcılar yükleniyor...", visible=True, indeterminate=True)

        def worker():
            try:
                conn = self.db.get_sql_conn()
                cur = conn.cursor()
                try:
                    cur.execute("""
                        SELECT ID, KULLANICI, AD_SOYAD, ROL, AKTIF,
                               CONVERT(VARCHAR(16), SON_GIRIS, 120)
                        FROM KULLANICILAR ORDER BY ROL, KULLANICI
                    """)
                    rows = cur.fetchall()
                finally:
                    cur.close()
                prepared = []
                for row in rows:
                    kid, kadi, adsoyad, rol, aktif, son = row
                    durum = "✅ Aktif" if aktif else "❌ Pasif"
                    tag = rol if rol in mod.ROL_RENK else "diger"
                    prepared.append((str(kid), (kid, kadi, adsoyad, rol, durum, son or "-"), (tag,)))

                def _done(n):
                    for rol, renk in mod.ROL_RENK.items():
                        self.tree.tag_configure(rol, foreground=renk)
                self.after(0, lambda p=prepared: _chunk_insert(self, self.tree, p, first_chunk=50, chunk_size=150,
                                                               prefix="Kullanıcılar", on_done=_done))
            except Exception as e:
                logger.exception("Kullanıcı listesi yüklenemedi")
                self.after(0, lambda m=str(e): _show_thread_error(self, "Kullanıcılar yüklenemedi::\n" + m))

        threading.Thread(target=worker, daemon=True).start()

    cls._listele = _listele
    cls._mds_opt_patched = True


def _patch_yetki_form():
    try:
        from ui import yetki_form as mod
    except Exception:
        return
    cls = mod.YetkiForm
    if getattr(cls, "_mds_opt_patched", False):
        return

    def _load_kullanicilar(self):
        self._kullanicilar = []
        _set_strip(self, "Yetkiler için kullanıcılar yükleniyor...", visible=True, indeterminate=True)

        def worker():
            try:
                conn = self.db.get_sql_conn()
                cur = conn.cursor()
                try:
                    try:
                        cur.execute("""
                            SELECT ID, KULLANICI, ISNULL(AD_SOYAD,''), ROL,
                                   ISNULL(YETKI,'')
                            FROM KULLANICILAR
                            ORDER BY ROL, KULLANICI
                        """)
                    except Exception:
                        cur.execute("""
                            SELECT ID, KULLANICI, ISNULL(AD_SOYAD,''), ROL,
                                   '' AS YETKI
                            FROM KULLANICILAR
                            ORDER BY ROL, KULLANICI
                        """)
                    rows = cur.fetchall()
                finally:
                    cur.close()
                prepared = []
                items = []
                for (uid, kul, ad, rol, yetki) in rows:
                    items.append((uid, kul, ad, rol, yetki or ""))
                    prepared.append((str(uid), (kul, ad, rol), (rol,)))

                def _done(n):
                    self._kullanicilar = items
                    self.lbl_durum.config(text=f"{n} kullanıcı yüklendi", fg="#1565c0")
                self.after(0, lambda p=prepared: _chunk_insert(self, self.tree_usr, p, first_chunk=50, chunk_size=150,
                                                               prefix="Kullanıcılar", on_done=_done))
            except Exception as e:
                logger.exception("Yetki kullanıcı listesi yüklenemedi")
                self.after(0, lambda m=str(e): _show_thread_error(self, "Kullanıcılar yüklenemedi::\n" + m))

        threading.Thread(target=worker, daemon=True).start()

    cls._load_kullanicilar = _load_kullanicilar
    cls._mds_opt_patched = True


def _patch_teklif_form():
    try:
        from ui import teklif_form as mod
    except Exception:
        return
    cls = mod.TeklifForm
    if getattr(cls, "_mds_opt_patched", False):
        return

    orig_init = cls.__init__

    def __init__(self, *args, **kwargs):
        orig_init(self, *args, **kwargs)
        self._mds_search_job = None
        for var in (getattr(self, "var_sipno", None), getattr(self, "var_musteri", None)):
            try:
                var.trace_add("write", lambda *_a, s=self: _schedule_teklif_filter(s))
            except Exception:
                pass

    def _schedule_teklif_filter(self):
        try:
            if self._mds_search_job:
                self.after_cancel(self._mds_search_job)
        except Exception:
            pass
        self._mds_search_job = self.after(300, self._filter_tree)

    def _yenile_liste_async(self):
        success = False
        try:
            self.is_loading = True
            _set_strip(self, "Teklif listesi okunuyor...", visible=True, indeterminate=True)
            conn = self.db.get_sql_conn()
            sql, params = self._build_sql_and_params()
            cur = conn.cursor()
            cur.execute(sql, params)
            self.all_rows = cur.fetchall()
            cur.close()
            success = True
        except Exception as e:
            logger.exception("Teklif seçim listesi yüklenemedi")
            self.after(0, lambda m=str(e): _show_thread_error(self, "Liste yüklenemedi::\n" + m))
        finally:
            self.after(0, lambda success=success: self._finish_list_refresh(success))

    def _finish_list_refresh(self, success: bool):
        self.is_loading = False
        if not success:
            if self.lbl_status:
                self.lbl_status.config(text="Yükleme hatası", fg="#c0392b")
            _finish_strip(self, "Yükleme hatası")
            return
        self._filter_tree()

    def _filter_tree(self):
        if self.is_loading:
            return
        try:
            sip_filter = self.var_sipno.get().strip().lower()
            mus_filter = self.var_musteri.get().strip().lower()
            teslime_only = self.var_teslime_hazir.get()
            prepared = []
            for row in self.all_rows:
                sipno = str(row[0]) if row[0] else ""
                musteri = str(row[1]) if row[1] else ""
                if sip_filter and sip_filter not in sipno.lower():
                    continue
                if mus_filter and mus_filter not in musteri.lower():
                    continue
                if teslime_only and not row[5]:
                    continue
                sip_tarih = self._format_date(row[2])
                kargo = "KARGO" if row[3] else ""
                onay_raw = str(row[4]).strip() if row[4] else ""
                paket = self._format_date(row[5])
                if onay_raw and onay_raw.upper() in ("ONAYLANDI", "TAMAM"):
                    onay = "✅ ONAYLANDI"
                    tag = "onaylandi"
                else:
                    onay = "🔴 ONAY BEKLİYOR"
                    tag = "bekliyor"
                prepared.append((None, (sipno, musteri, sip_tarih, kargo, onay, paket), (tag,)))

            def _done(n):
                if self.lbl_info:
                    self.lbl_info.config(text=f"{n} sipariş listelendi (Toplam: {len(self.all_rows)}).")
                if self.lbl_status:
                    self.lbl_status.config(text=f"✓ {n} kayıt gösteriliyor", fg="#27ae60")
            _chunk_insert(self, self.tree, prepared, first_chunk=60, chunk_size=180, prefix="Teklifler", on_done=_done)
        except Exception as e:
            logger.exception("Teklif filtre hatası")
            messagebox.showerror("Hata", f"Filtre hatası:\n{e}", parent=self)

    cls.__init__ = __init__
    cls._schedule_teklif_filter = _schedule_teklif_filter
    cls._yenile_liste_async = _yenile_liste_async
    cls._finish_list_refresh = _finish_list_refresh
    cls._filter_tree = _filter_tree
    cls._mds_opt_patched = True


def _patch_teslime_hazir_form():
    try:
        from ui import teslime_hazir_form as mod
    except Exception:
        return
    cls = mod.TeslimeHazirForm
    if getattr(cls, "_mds_opt_patched", False):
        return

    orig_init = cls.__init__

    def __init__(self, *args, **kwargs):
        orig_init(self, *args, **kwargs)
        self._mds_search_job = None
        try:
            self.var_ara.trace_add("write", lambda *_a, s=self: _schedule_teslim_filter(s))
        except Exception:
            pass

    def _schedule_teslim_filter(self):
        try:
            if self._mds_search_job:
                self.after_cancel(self._mds_search_job)
        except Exception:
            pass
        self._mds_search_job = self.after(300, self._listele)

    def _listele(self):
        tree = self.tree
        if not tree:
            return
        _set_strip(self, "Teslime hazır siparişler yükleniyor...", visible=True, indeterminate=True)

        def worker():
            try:
                conn = self.db.get_sql_conn()
                gun_limit = 90
                try:
                    import os
                    gun_limit = max(1, int(os.getenv("MODEKS_TESLIME_HAZIR_GUN", "90")))
                except Exception:
                    pass
                alt_tarih = (date.today() - timedelta(days=gun_limit)).strftime("%Y-%m-%d 00:00:00")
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
                    SELECT SIPARISNO, MUSTERI, RENK, RENK2, {siparis_expr} AS SIPARIS_DT, ONAY,
                           KESIM_Tarih, ETIKETTARIH_Tarih, PALET, TUTKAL_Tarih, MEMBRAN_Tarih,
                           PAKETLEME, {paketleme_expr} AS PAKETLEME_DT, PKADET, {sevk_expr} AS SEVK_DT, TESLIMAT,
                           CASE WHEN FARK=1 THEN 'KARGO' ELSE '' END AS KARGO,
                           ISNULL(TOPLAMM2, ISNULL(M2, 0)) AS M2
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
                sql += (
                    " ORDER BY PAKETLEME_DT ASC, TRY_CAST(CAST(SIPARISNO AS NVARCHAR(50)) AS INT) DESC, "
                    "CAST(SIPARISNO AS NVARCHAR(50)) DESC"
                )
                cur = conn.cursor()
                try:
                    cur.execute(sql, params)
                    rows = cur.fetchall()
                finally:
                    cur.close()
                prepared = []
                toplam_m2 = 0.0
                kargo_m2 = 0.0
                fab_m2 = 0.0
                for r in rows:
                    (sipno, musteri, renk, renk2, sip_t, onay, kesim_t, etiket_t, palet,
                     tutkal_t, membran_t, paketleme, paketleme_t, pk_adet, sevk_t, teslim_sekli, kargo, m2) = r
                    sipno_s = self._nz_str(sipno)
                    if not sipno_s:
                        continue
                    is_kargo = bool(self._nz_str(kargo))
                    teslim_str = "KARGO" if is_kargo else "FABRİKA TESLİM"
                    m2_val = float(m2 or 0)
                    toplam_m2 += m2_val
                    if is_kargo:
                        kargo_m2 += m2_val
                    else:
                        fab_m2 += m2_val
                    prepared.append((None, (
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
                        self._fmt_date(paketleme_t) or self._nz_str(paketleme),
                        str(self._nz_int(pk_adet)),
                        self._fmt_date(sevk_t),
                        teslim_str,
                    ), tuple()))

                def fmt_m2(v):
                    return f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")

                def on_done(n, tm=toplam_m2, km=kargo_m2, fm=fab_m2):
                    self.lbl_sayac.config(
                        text=(f"Sipariş Sayısı: {n}   |   "
                              f"Toplam m²: {fmt_m2(tm)}   |   "
                              f"Kargo: {fmt_m2(km)} m²   |   "
                              f"Fab.Teslim: {fmt_m2(fm)} m²")
                    )

                self.after(0, lambda p=prepared: _chunk_insert(self, tree, p, first_chunk=50, chunk_size=150,
                                                               prefix="Teslime hazır", on_done=on_done))
            except Exception as e:
                logger.exception("Teslime hazır listeleme hatası")
                self.after(0, lambda m=str(e): _show_thread_error(self, "Listeleme hatası::\n" + m))

        threading.Thread(target=worker, daemon=True).start()

    cls.__init__ = __init__
    cls._schedule_teslim_filter = _schedule_teslim_filter
    cls._listele = _listele
    cls._mds_opt_patched = True


def _patch_stok_takip_form():
    try:
        from ui import stok_takip_form as mod
    except Exception:
        return
    cls = mod.StokTakipForm
    if getattr(cls, "_mds_opt_patched", False):
        return

    def _load_stok(self, *_):
        if not self.tree_stok:
            return
        if self.stock is None:
            logger.warning("StockManager mevcut değil; stok listesi yüklenemedi.")
            return
        self._alarm_items.clear()
        _set_strip(self, "Stok kartı yükleniyor...", visible=True, indeterminate=True)

        def worker():
            try:
                arama = getattr(self, "var_stok_arama", None)
                filtre = arama.get().lower().strip() if arama else ""
                products = self.stock.list_products()
                toplam_mdf = toplam_tutkal = 0.0
                pvc_cesit = kritik_sayi = 0
                prepared = []
                alarm_iids = set()
                for p in products:
                    kod = p.get("URUN_KODU", "")
                    ad = p.get("URUN_ADI", "")
                    tip = p.get("TIP", "")
                    renk = p.get("RENK", "")
                    if filtre and filtre not in str(kod).lower() and filtre not in str(ad).lower() and filtre not in str(renk).lower():
                        continue
                    giris = _safe_num(p.get("GIRIS_TOPLAM_RAW", p.get("GIRIS_TOPLAM")), 0.0)
                    cikan = _safe_num(p.get("CIKIS_TOPLAM_RAW", p.get("CIKIS_TOPLAM")), 0.0)
                    kalan = _safe_num(p.get("STOK_MIKTAR_RAW", p.get("STOK_MIKTAR")), 0.0)
                    kritik = _safe_num(p.get("KRITIK_SEVIYE_RAW", p.get("KRITIK_SEVIYE")), 0.0)
                    birim = p.get("BIRIM", "")
                    gunc = _fmt_datetime(p.get("SON_GUNCELLEME", ""))
                    if tip == "MDF":
                        toplam_mdf += kalan
                    elif tip == "TUTKAL":
                        toplam_tutkal += kalan
                    elif tip == "PVC":
                        pvc_cesit += 1
                    if kritik > 0 and kalan <= kritik:
                        kritik_sayi += 1
                    if kalan <= 0:
                        tag = "cikis"
                    elif kritik > 0 and kalan <= kritik:
                        tag = "kritik_on"
                    elif kritik > 0 and kalan <= kritik * 1.5:
                        tag = "kritik_off"
                    elif kalan > 0:
                        tag = "pozitif"
                    else:
                        tag = "normal"
                    iid = str(kod)
                    prepared.append((iid, (kod, ad, tip, renk, birim, f"{giris:.3f}", f"{cikan:.3f}", f"{kalan:.3f}", f"{kritik:.3f}", gunc), (tag,)))
                    if tag == "kritik_on":
                        alarm_iids.add(iid)

                def _done(n):
                    self._alarm_items = set(alarm_iids)
                    if "mdf" in self._kart_labels:
                        self._kart_labels["mdf"].config(text=f"{toplam_mdf:.2f} m²")
                    if "tutkal" in self._kart_labels:
                        self._kart_labels["tutkal"].config(text=f"{toplam_tutkal:.2f} kg")
                    if "pvc" in self._kart_labels:
                        self._kart_labels["pvc"].config(text=f"{pvc_cesit} çeşit")
                    if "kritik" in self._kart_labels:
                        clr = mod.DANGER if kritik_sayi > 0 else mod.TEXT2
                        self._kart_labels["kritik"].config(text=f"{kritik_sayi} ürün", fg=clr)
                    if self._alarm_items and not self._alarm_active:
                        self._start_alarm()
                self.after(0, lambda p=prepared: _chunk_insert(self, self.tree_stok, p, first_chunk=60, chunk_size=180, prefix="Stok", on_done=_done))
            except Exception as e:
                logger.exception("Stok listesi yüklenemedi")
                self.after(0, lambda m=str(e): _show_thread_error(self, "Stok listesi yüklenemedi::\n" + m))
        threading.Thread(target=worker, daemon=True).start()

    def _load_hareket(self, *_):
        if not self.tree_hareket:
            return
        _set_strip(self, "Hareket geçmişi yükleniyor...", visible=True, indeterminate=True)

        def worker():
            try:
                filtre_kod = self.var_filtre_kod.get().strip()
                filtre_tip = self.var_filtre_tip.get()
                conn = self.db_manager.get_sql_conn()
                cur = conn.cursor()
                where_parts = []
                params = []
                if filtre_kod:
                    where_parts.append("h.URUN_KODU LIKE ?")
                    params.append(f"%{filtre_kod}%")
                if filtre_tip != "TÜMÜ":
                    if filtre_tip == "ONAY":
                        where_parts.append("h.ACIKLAMA LIKE ?")
                        params.append("%Sipariş onayı%")
                    else:
                        where_parts.append("h.ISLEM_TIP = ?")
                        params.append(filtre_tip)
                where = ("WHERE " + " AND ".join(where_parts)) if where_parts else ""
                sql = f"""
                    SELECT TOP 1000
                        CONVERT(varchar, h.TARIH, 120) AS TARIH,
                        h.URUN_KODU,
                        h.ISLEM_TIP,
                        h.MIKTAR,
                        ISNULL(k.BIRIM, '') AS BIRIM,
                        ISNULL(h.ACIKLAMA, '') AS ACIKLAMA,
                        ISNULL(h.SIPARISNO, '') AS SIPARISNO,
                        '' AS KULLANICI
                    FROM STOK_HAREKET h
                    LEFT JOIN STOK_KART k ON k.URUN_KODU = h.URUN_KODU
                    {where}
                    ORDER BY h.ID DESC
                """
                cur.execute(sql, params)
                rows = cur.fetchall()
                cur.close()
                prepared = []
                for tarih, urun, tur, miktar, birim, aciklama, sipno, kullanici in rows:
                    tag = "giris" if tur == "GIRIS" else "onay" if "onay" in str(aciklama or "").lower() else "cikis"
                    prepared.append((None, (
                        _fmt_datetime(tarih), str(urun or ""), str(tur or ""), f"{_safe_num(miktar, 0.0):.3f}",
                        str(birim or ""), str(aciklama or ""), str(sipno or ""), str(kullanici or ""),
                    ), (tag,)))
                self.after(0, lambda p=prepared: _chunk_insert(self, self.tree_hareket, p, first_chunk=80, chunk_size=220, prefix="Hareket", on_done=lambda n: None))
            except Exception as e:
                logger.exception("Hareket geçmişi yüklenemedi")
                self.after(0, lambda m=str(e): _show_thread_error(self, "Hareket geçmişi yüklenemedi::\n" + m))
        threading.Thread(target=worker, daemon=True).start()

    def _load_siparis_dusumler(self, *_):
        if not self.tree_siparis:
            return
        _set_strip(self, "Sipariş düşümleri yükleniyor...", visible=True, indeterminate=True)

        def worker():
            try:
                filtre = self.var_sip_filtre.get().strip()
                conn = self.db_manager.get_sql_conn()
                cur = conn.cursor()
                where = ""
                params = []
                if filtre:
                    where = "AND CAST(s.SIPARISNO AS NVARCHAR(50)) LIKE ?"
                    params.append(f"%{filtre}%")
                sql = f"""
                    SELECT TOP 200
                        s.SIPARISNO,
                        s.MUSTERI,
                        s.MODEL,
                        COALESCE(s.TOPLAMM2, s.M2, 0) as M2,
                        COALESCE(s.ONAY_ISLENDI, 0) as ISLENDI,
                        s.ONAY_DT,
                        s.ONAYTARIHI
                    FROM SIPARISLER s
                    WHERE s.ONAY IN ('ONAYLANDI','TAMAM') {where}
                    ORDER BY s.SIPARISTARIHI_Tarih DESC
                """
                cur.execute(sql, params)
                rows = cur.fetchall()
                cur.close()
                sipno_list = [str(r[0]) for r in rows]
                har_map = {}
                if sipno_list:
                    try:
                        placeholders = ",".join("?" * len(sipno_list))
                        cur2 = conn.cursor()
                        cur2.execute(f"""
                            SELECT SIPARISNO, COUNT(*) AS CNT, MAX(TARIH) AS MAXDT
                            FROM STOK_HAREKET
                            WHERE SIPARISNO IN ({placeholders})
                            GROUP BY SIPARISNO
                        """, sipno_list)
                        for row2 in cur2.fetchall():
                            har_map[str(row2[0])] = (int(row2[1] or 0), row2[2])
                        cur2.close()
                    except Exception as _har_err:
                        logger.warning("Hareket map sorgusu başarısız: %s", _har_err)
                dusuldu_sayi = bekliyor_sayi = 0
                prepared = []
                for r in rows:
                    sipno, musteri, model, m2, islendi, onay_dt, onay_str = r
                    islendi = bool(islendi)
                    har_count, max_dt = har_map.get(str(sipno), (0, None))
                    gercek_dusuldu = har_count > 0
                    if gercek_dusuldu:
                        durum = "✅ DÜŞÜLDÜ"; tag = "dusuldu"; dusuldu_sayi += 1
                    elif islendi:
                        durum = "⚠️ İŞLENDİ(stok yok)"; tag = "hata"
                    else:
                        durum = "⏳ BEKLİYOR"; tag = "bekliyor"; bekliyor_sayi += 1
                    dusum_tarihi = _fmt_datetime(max_dt)
                    prepared.append((None, (
                        str(sipno), str(musteri or ""), str(model or ""), f"{_safe_num(m2, 0.0):.3f}",
                        durum, dusum_tarihi, f"{har_count} hareket kaydı" if gercek_dusuldu else "",
                    ), (tag,)))
                def _done(n):
                    if hasattr(self, "_sip_stat_label"):
                        self._sip_stat_label.config(
                            text=f"Toplam: {len(rows)} onaylı sipariş  |  ✅ Stok düşüldü: {dusuldu_sayi}  |  ⏳ Bekliyor: {bekliyor_sayi}"
                        )
                self.after(0, lambda p=prepared: _chunk_insert(self, self.tree_siparis, p, first_chunk=60, chunk_size=180,
                                                               prefix="Sipariş düşüm", on_done=_done))
            except Exception as e:
                logger.exception("Sipariş düşüm listesi yüklenemedi")
                self.after(0, lambda m=str(e): _show_thread_error(self, "Sipariş listesi yüklenemedi::\n" + m))
        threading.Thread(target=worker, daemon=True).start()

    cls._load_stok = _load_stok
    cls._load_hareket = _load_hareket
    cls._load_siparis_dusumler = _load_siparis_dusumler
    cls._mds_opt_patched = True


def _patch_siparis_ozet_form():
    try:
        from ui import siparis_ozet_form as mod
    except Exception:
        return
    cls = getattr(mod, "SiparisOzetForm", None)
    if cls is None:
        return
    if getattr(cls, "_mds_opt_patched", False):
        return
    try:
        cls.BATCH_SIZE = 180
        cls.SEARCH_DELAY_MS = 300
    except Exception:
        pass
    cls._mds_opt_patched = True


def patch_all():
    _patch_ayar_form()
    _patch_kullanici_form()
    _patch_yetki_form()
    _patch_teklif_form()
    _patch_teslime_hazir_form()
    _patch_stok_takip_form()
    _patch_siparis_ozet_form()


# NOT: patch_all() artık modül seviyesinde çağrılmıyor.
# Circular import önlemek için main_app.py'den explicit çağrılacak.
def _ensure_patched():
    try:
        patch_all()
    except Exception:
        logger.exception("Form load optimizer patch_all hatası")
