# ui/drag_utils.py
# MDS CRM — Pencere Sürükleme

import tkinter as tk
from tkinter import ttk


class WindowDragMixin:
    """
    Toplevel penceresini header bölgesinden sürükleme.

    Kullanım — _build_header() sonunda:
        self.enable_window_drag(hdr)

    Çift tıkla maximize/restore.
    """

    _drag_x = 0
    _drag_y = 0
    _drag_header_h = 150   # header'ın piksel yüksekliği (fazla olsun)

    def enable_window_drag(self, hdr_widget: tk.Widget):
        """
        Pencereyi sürüklenebilir yap.
        hdr_widget kullanılmıyor (geriye uyumluluk).
        Binding Toplevel'e yapılır, y < header_h ise sürükleme çalışır.
        """
        # Toplevel hazır olana dek kısa bekle
        hdr_widget.after(200, lambda: self._setup_drag(hdr_widget))

    def _setup_drag(self, hdr_widget):
        win = self.winfo_toplevel()
        if not win:
            return

        # Toplevel'e doğrudan bind
        win.bind("<ButtonPress-1>",   self._on_press,  add="+")
        win.bind("<B1-Motion>",       self._on_motion, add="+")
        win.bind("<Double-Button-1>", self._on_dbl,    add="+")

        # Header yüksekliğini gerçek değerden al
        try:
            hdr_widget.update_idletasks()
            self._drag_header_h = hdr_widget.winfo_height() + 10
        except Exception:
            self._drag_header_h = 150

    def _on_press(self, event):
        # Sadece header bölgesinde başlat
        if event.y > self._drag_header_h:
            return
        win = self.winfo_toplevel()
        self._drag_x = event.x_root - win.winfo_x()
        self._drag_y = event.y_root - win.winfo_y()

    def _on_motion(self, event):
        if event.y > self._drag_header_h:
            return
        win = self.winfo_toplevel()
        x = event.x_root - self._drag_x
        y = event.y_root - self._drag_y
        win.geometry(f"+{x}+{y}")

    def _on_dbl(self, event):
        if event.y > self._drag_header_h:
            return
        win = self.winfo_toplevel()
        fn = getattr(win, "_toggle_max", None)
        if fn:
            fn()


class TreeRowDragMixin:
    """Treeview satırlarını sürükleyip sıralama."""

    def enable_tree_drag(self, tree: ttk.Treeview):
        state = {"item": None}

        def start(e):
            item = tree.identify_row(e.y)
            if item:
                state["item"] = item
                tree.configure(cursor="hand2")

        def motion(e):
            if not state["item"]:
                return
            target = tree.identify_row(e.y)
            if target and target != state["item"]:
                tree.tag_configure("_dt", background="#3498db", foreground="white")
                for iid in tree.get_children():
                    tags = [t for t in tree.item(iid, "tags") if t != "_dt"]
                    if iid == target:
                        tags.append("_dt")
                    tree.item(iid, tags=tags)

        def drop(e):
            tree.configure(cursor="")
            for iid in tree.get_children():
                tags = [t for t in tree.item(iid, "tags") if t != "_dt"]
                tree.item(iid, tags=tags)
            src = state["item"]
            state["item"] = None
            if not src or not (target := tree.identify_row(e.y)) or target == src:
                return
            all_items  = list(tree.get_children())
            src_idx    = all_items.index(src)
            target_idx = all_items.index(target)
            bbox = tree.bbox(target)
            before = (e.y < bbox[1] + bbox[3]//2) if bbox else (target_idx < src_idx)
            tree.detach(src)
            tree.move(src, "", target_idx if before else
                      target_idx + (1 if target_idx > src_idx else 0))

        tree.bind("<ButtonPress-1>",   start)
        tree.bind("<B1-Motion>",       motion)
        tree.bind("<ButtonRelease-1>", drop)
