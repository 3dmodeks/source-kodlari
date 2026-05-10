# ui/copy_utils.py
# MDS — Evrensel Kopyalama Yardımcısı
#
# Kullanım (main_app.py içinde, UI kurulduktan sonra):
#   from ui.copy_utils import enable_copy_all
#   enable_copy_all(root)
#
# Ne sağlar:
#   • Treeview: seçili satır(lar) → Ctrl+C veya sağ-tık → Excel/Word'e yapıştırılabilir TSV
#   • Entry / Text / Spinbox: zaten native kopyalama çalışır; sağ-tık menüsü eklenir
#   • Label: sağ-tık → metni kopyala
#   • Herhangi bir widget üzerinde Ctrl+A → tümünü seç (Entry/Text)

import tkinter as tk
from tkinter import ttk
import logging

logger = logging.getLogger(__name__)

# ─────────────────────────────────────────────────────────────
#  Clipboard yardımcısı
# ─────────────────────────────────────────────────────────────

def _clip_set(root: tk.Misc, text: str):
    """Metni panoya yazar."""
    try:
        root.clipboard_clear()
        root.clipboard_append(text)
        root.update()
    except Exception as e:
        logger.debug("Pano yazma hatası: %s", e)


# ─────────────────────────────────────────────────────────────
#  Treeview kopyalama
# ─────────────────────────────────────────────────────────────

def _treeview_copy(tree: ttk.Treeview, root: tk.Misc):
    """Seçili satırları TSV olarak kopyalar (başlık satırı dahil)."""
    selected = tree.selection()
    if not selected:
        return

    # Görünür kolon listesi
    cols = [c for c in tree["columns"] if tree.column(c, "width") > 0]

    # Başlık satırı
    header = "\t".join(tree.heading(c)["text"] for c in cols)

    rows = []
    for iid in selected:
        vals = tree.item(iid, "values")
        col_vals = []
        for i, c in enumerate(tree["columns"]):
            if c in cols:
                col_vals.append(str(vals[i]) if i < len(vals) else "")
        rows.append("\t".join(col_vals))

    text = header + "\n" + "\n".join(rows)
    _clip_set(root, text)
    logger.debug("Treeview kopyalandı: %d satır", len(rows))


def _treeview_copy_cell(tree: ttk.Treeview, root: tk.Misc, event):
    """Tıklanan hücre değerini kopyalar."""
    region = tree.identify_region(event.x, event.y)
    if region != "cell":
        _treeview_copy(tree, root)
        return
    col_id = tree.identify_column(event.x)
    row_id = tree.identify_row(event.y)
    if not row_id:
        return
    col_idx = int(col_id.replace("#", "")) - 1
    vals = tree.item(row_id, "values")
    if col_idx < len(vals):
        _clip_set(root, str(vals[col_idx]))


def _treeview_context_menu(tree: ttk.Treeview, root: tk.Misc, event):
    """Treeview üzerinde sağ-tık menüsü gösterir."""
    menu = tk.Menu(root, tearoff=0)
    menu.add_command(
        label="📋  Seçili satır(ları) kopyala  (Ctrl+C)",
        command=lambda: _treeview_copy(tree, root)
    )
    menu.add_command(
        label="🔲  Bu hücreyi kopyala",
        command=lambda: _treeview_copy_cell(tree, root, event)
    )
    menu.add_separator()
    menu.add_command(
        label="✔  Tümünü seç  (Ctrl+A)",
        command=lambda: _treeview_select_all(tree)
    )
    try:
        menu.tk_popup(event.x_root, event.y_root)
    finally:
        menu.grab_release()


def _treeview_select_all(tree: ttk.Treeview):
    children = tree.get_children()
    if children:
        tree.selection_set(children)


def _left_align_treeview_rows(tree: ttk.Treeview):
    """Treeview satır hücrelerini soldan hizalar."""
    try:
        for col in tree["columns"]:
            tree.column(col, anchor="w")
    except Exception as e:
        logger.debug("Treeview hizalama hatası: %s", e)


def install_treeview_copy(tree: ttk.Treeview, root: tk.Misc = None):
    """Tek bir Treeview'a kopyalama bağlamalarını ekler."""
    if root is None:
        root = tree.winfo_toplevel()
    _left_align_treeview_rows(tree)
    tree.bind("<Control-c>", lambda e=None: _treeview_copy(tree, root))
    tree.bind("<Control-C>", lambda e=None: _treeview_copy(tree, root))
    tree.bind("<Control-a>", lambda e=None: _treeview_select_all(tree))
    tree.bind("<Control-A>", lambda e=None: _treeview_select_all(tree))
    tree.bind("<Button-3>",  lambda e=None: _treeview_context_menu(tree, root, e) if e else None)


# ─────────────────────────────────────────────────────────────
#  Entry / Text / Spinbox kopyalama (sağ-tık menüsü)
# ─────────────────────────────────────────────────────────────

def _entry_context_menu(widget, root: tk.Misc, event):
    menu = tk.Menu(root, tearoff=0)

    def _copy():
        try:
            text = widget.selection_get()
        except Exception:
            try:
                text = widget.get()
            except Exception:
                return
        _clip_set(root, text)

    def _select_all():
        try:
            widget.select_range(0, tk.END)
            widget.icursor(tk.END)
        except Exception:
            try:
                widget.tag_add("sel", "1.0", tk.END)
            except Exception:
                pass

    def _paste():
        try:
            widget.event_generate("<<Paste>>")
        except Exception:
            pass

    menu.add_command(label="📋  Kopyala  (Ctrl+C)", command=_copy)
    menu.add_command(label="📄  Yapıştır  (Ctrl+V)", command=_paste)
    menu.add_separator()
    menu.add_command(label="✔  Tümünü seç  (Ctrl+A)", command=_select_all)
    try:
        menu.tk_popup(event.x_root, event.y_root)
    finally:
        menu.grab_release()


def install_entry_copy(widget, root: tk.Misc = None):
    if root is None:
        root = widget.winfo_toplevel()
    widget.bind("<Button-3>", lambda e=None: _entry_context_menu(widget, root, e) if e else None)
    widget.bind("<Control-a>", lambda e=None: (
        widget.select_range(0, tk.END) if hasattr(widget, "select_range") else None
    ))
    widget.bind("<Control-A>", lambda e=None: (
        widget.select_range(0, tk.END) if hasattr(widget, "select_range") else None
    ))


# ─────────────────────────────────────────────────────────────
#  Label kopyalama (sağ-tık → kopyala)
# ─────────────────────────────────────────────────────────────

def install_label_copy(label: tk.Label, root: tk.Misc = None):
    if root is None:
        root = label.winfo_toplevel()

    def _copy_label(event=None):
        text = label.cget("text")
        if text:
            _clip_set(root, text)

    def _label_menu(event):
        menu = tk.Menu(root, tearoff=0)
        menu.add_command(label="📋  Kopyala", command=_copy_label)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    label.bind("<Button-3>", _label_menu)
    label.config(cursor="text")


# ─────────────────────────────────────────────────────────────
#  Evrensel bağlama — tüm mevcut ve gelecek widget'lara
# ─────────────────────────────────────────────────────────────

def _bind_widget(widget, root: tk.Misc):
    """Widget tipine göre uygun kopyalama bağlamasını yapar."""
    cls = widget.__class__
    # Treeview
    if isinstance(widget, ttk.Treeview):
        install_treeview_copy(widget, root)
    # Entry türevleri
    elif isinstance(widget, (tk.Entry, ttk.Entry, tk.Spinbox, ttk.Spinbox,
                              ttk.Combobox)):
        install_entry_copy(widget, root)
    # Text
    elif isinstance(widget, tk.Text):
        install_entry_copy(widget, root)
    # Label (sadece metin içeriyorsa)
    elif isinstance(widget, tk.Label):
        install_label_copy(widget, root)


def _walk_and_bind(widget, root: tk.Misc):
    """Widget ağacını dolaşıp hepsine bağlama yapar."""
    _bind_widget(widget, root)
    for child in widget.winfo_children():
        try:
            _walk_and_bind(child, root)
        except Exception:
            pass


def enable_copy_all(root: tk.Tk):
    """
    Uygulamadaki tüm mevcut widget'lara kopyalama ekler.
    Ayrıca yeni açılan Toplevel pencereler için de otomatik çalışır.
    """
    # Mevcut widget ağacını tara
    _walk_and_bind(root, root)

    # Yeni Toplevel'lar açıldığında da uygula
    _orig_toplevel_init = tk.Toplevel.__init__

    def _patched_toplevel_init(self_tl, master=None, **kw):
        _orig_toplevel_init(self_tl, master, **kw)
        try:
            r = root
            self_tl.after(200, lambda: _walk_and_bind(self_tl, r))
        except Exception:
            pass

    tk.Toplevel.__init__ = _patched_toplevel_init

    # Yeni Form widget'ları için periyodik tarama (her 3 sn)
    def _periodic_scan():
        try:
            _walk_and_bind(root, root)
            root.after(3000, _periodic_scan)
        except Exception:
            pass

    root.after(3000, _periodic_scan)
    logger.info("copy_utils: evrensel kopyalama aktif")
