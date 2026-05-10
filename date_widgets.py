import calendar as pycalendar
import logging
import tkinter as tk
from datetime import date, datetime

try:
    from tkcalendar import Calendar as TkCalendar
    HAS_TKCALENDAR = True
except Exception:
    TkCalendar = None
    HAS_TKCALENDAR = False


TR_DATE_FORMAT = "%d.%m.%Y"
_LOCALE_CANDIDATES = ("tr_TR", "tr")
TR_WEEKDAYS = ("Pzt", "Sal", "Car", "Per", "Cum", "Cmt", "Paz")
TR_MONTHS = (
    "",
    "Ocak",
    "Şubat",
    "Mart",
    "Nisan",
    "Mayıs",
    "Haziran",
    "Temmuz",
    "Ağustos",
    "Eylül",
    "Ekim",
    "Kasım",
    "Aralık",
)

logger = logging.getLogger("date_widgets")


def _coerce_date(value, default=None):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if value is None:
        return default
    text = str(value).strip()
    if not text:
        return default
    for fmt in (TR_DATE_FORMAT, "%Y-%m-%d", "%d.%m.%y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return default


def _emit_date_changed(widget):
    try:
        widget.event_generate("<<ModeksDateChanged>>")
    except Exception:
        pass


def _destroy_calendar_popup(widget):
    popup = getattr(widget, "_modeks_calendar_popup", None)
    if popup is None:
        return
    host = getattr(widget, "_modeks_calendar_host", None)
    try:
        if popup.winfo_exists():
            popup.grab_release()
    except Exception:
        pass
    try:
        popup.destroy()
    except Exception:
        pass
    try:
        widget._modeks_calendar_popup = None
    except Exception:
        pass
    try:
        widget._modeks_calendar_host = None
    except Exception:
        pass
    try:
        if host is not None and getattr(host, "_modeks_active_calendar_owner", None) is widget:
            host._modeks_active_calendar_owner = None
            host._modeks_active_calendar_popup = None
    except Exception:
        pass


def _calendar_popup_geometry(anchor_widget, width=280, height=270):
    anchor_widget.update_idletasks()
    try:
        if not anchor_widget.winfo_ismapped() or anchor_widget.winfo_width() <= 1:
            anchor_widget.update()
    except Exception:
        pass
    screen_w = anchor_widget.winfo_screenwidth()
    screen_h = anchor_widget.winfo_screenheight()
    anchor_x = anchor_widget.winfo_rootx()
    anchor_y = anchor_widget.winfo_rooty()
    anchor_w = anchor_widget.winfo_width()
    anchor_h = anchor_widget.winfo_height()

    x = anchor_x
    y = anchor_y + anchor_h + 4

    if x + width > screen_w - 12:
        x = max(12, anchor_x + anchor_w - width)
    if y + height > screen_h - 12:
        y = max(12, anchor_y - height - 4)
    return x, y


def _shift_month(year, month, delta):
    month += delta
    while month < 1:
        month += 12
        year -= 1
    while month > 12:
        month -= 12
        year += 1
    return year, month


def _apply_popup_date(widget, chosen):
    set_date_widget_value(widget, chosen)
    _emit_date_changed(widget)
    _destroy_calendar_popup(widget)


def _render_calendar_grid(widget, popup, state):
    title_label = state["title_label"]
    grid = state["grid"]
    selected_date = state["selected"]
    year = state["year"]
    month = state["month"]

    title_label.config(text=f"{TR_MONTHS[month]} {year}")

    # Yıl ve ay dropdown'larını güncelle
    year_var = state.get("year_var")
    month_var = state.get("month_var")
    if year_var is not None:
        year_var.set(str(year))
    if month_var is not None:
        month_var.set(TR_MONTHS[month])

    for child in grid.winfo_children():
        child.destroy()

    for col, label in enumerate(TR_WEEKDAYS):
        tk.Label(
            grid,
            text=label,
            bg="#0f172a",
            fg="#93c5fd" if col < 5 else "#fbbf24",
            font=("Segoe UI", 8, "bold"),
            padx=1,
            pady=3,
        ).grid(row=0, column=col, padx=1, pady=(0, 3), sticky="nsew")

    cal = pycalendar.Calendar(firstweekday=0)
    weeks = cal.monthdatescalendar(year, month)
    while len(weeks) < 6:
        last_day = weeks[-1][-1]
        next_week = [last_day.fromordinal(last_day.toordinal() + i + 1) for i in range(7)]
        weeks.append(next_week)

    for row_index, week in enumerate(weeks, start=1):
        for col_index, day_value in enumerate(week):
            in_month = day_value.month == month
            is_today = day_value == date.today()
            is_selected = day_value == selected_date

            bg = "#13263b" if in_month else "#172133"
            fg = "#f8fafc" if in_month else "#64748b"
            border = "#1e40af"

            if is_today:
                border = "#22c55e"
            if is_selected:
                bg = "#14b8a6"
                fg = "#ffffff"
                border = "#2dd4bf"

            btn = tk.Button(
                grid,
                text=str(day_value.day),
                command=lambda d=day_value: _apply_popup_date(widget, d),
                bg=bg,
                fg=fg,
                activebackground="#2563eb",
                activeforeground="#ffffff",
                relief="flat",
                bd=0,
                padx=0,
                pady=0,
                width=2,
                height=1,
                font=("Segoe UI", 8, "bold"),
                cursor="hand2",
                highlightthickness=1,
                highlightbackground=border,
                highlightcolor=border,
            )
            btn.grid(row=row_index, column=col_index, padx=1, pady=1, sticky="nsew")

    for index in range(7):
        grid.grid_columnconfigure(index, weight=1, uniform="modeks_calendar")
    for index in range(7):
        grid.grid_rowconfigure(index + 1, weight=1, uniform="modeks_calendar_rows")

    popup.after(10, popup.lift)


def _open_popup_event(event=None, widget=None):
    target = widget or event.widget
    try:
        target.focus_set()
    except Exception:
        pass
    open_date_dropdown(target, anchor_widget=target)
    return "break"


def create_tr_date_widget(
    parent,
    textvariable=None,
    width=11,
    on_change=None,
    font=("Segoe UI", 10, "bold"),
    entry_bg="#17304A",
    entry_fg="#F8FAFC",
    entry_border="#2563EB",
    focus_border="#22D3EE",
    calendar_bg="#13263B",
    calendar_fg="#F8FAFC",
    header_bg="#1D4ED8",
    header_fg="#FFFFFF",
    select_bg="#14B8A6",
    select_fg="#FFFFFF",
    weekend_fg="#93C5FD",
    other_bg="#1E293B",
    other_fg="#64748B",
    fallback_bg=None,
    fallback_fg=None,
    fallback_border=None,
):
    entry = tk.Entry(
        parent,
        textvariable=textvariable,
        width=width,
        font=font,
        justify="center",
        bg=fallback_bg or entry_bg,
        fg=fallback_fg or entry_fg,
        insertbackground=fallback_fg or entry_fg,
        relief="flat",
        highlightthickness=1,
        highlightbackground=fallback_border or entry_border,
        highlightcolor=focus_border,
        bd=0,
        cursor="hand2",
    )
    entry._modeks_date_widget = True
    initial_date = _coerce_date(
        textvariable.get() if textvariable is not None else None,
        default=date.today(),
    )
    if textvariable is not None and not str(textvariable.get()).strip():
        textvariable.set(initial_date.strftime(TR_DATE_FORMAT))
    elif textvariable is None:
        entry.insert(0, initial_date.strftime(TR_DATE_FORMAT))
    if on_change:
        entry.bind("<KeyRelease>", on_change, add="+")
        entry.bind("<FocusOut>", on_change, add="+")
        entry.bind("<<ModeksDateChanged>>", on_change, add="+")
    entry.bind("<Button-1>", lambda e, w=entry: _open_popup_event(e, w), add="+")
    entry.bind("<Double-Button-1>", lambda e, w=entry: _open_popup_event(e, w), add="+")
    entry.bind("<F4>", lambda e, w=entry: _open_popup_event(e, w), add="+")
    entry.bind("<Down>", lambda e, w=entry: _open_popup_event(e, w), add="+")
    return entry


def set_date_widget_value(widget, value):
    parsed = _coerce_date(value, default=date.today())
    if hasattr(widget, "set_date"):
        widget.set_date(parsed)
        return
    if hasattr(widget, "delete") and hasattr(widget, "insert"):
        widget.delete(0, tk.END)
        widget.insert(0, parsed.strftime(TR_DATE_FORMAT))


def get_date_widget_value(widget, default=None):
    if hasattr(widget, "get_date"):
        try:
            return widget.get_date()
        except Exception:
            pass
    try:
        return _coerce_date(widget.get(), default=default or date.today())
    except Exception:
        return default or date.today()


def open_date_dropdown(widget, anchor_widget=None):
    try:
        host = widget.winfo_toplevel()
        anchor = anchor_widget or widget
        active_owner = getattr(host, "_modeks_active_calendar_owner", None)
        if active_owner is not None and active_owner is not widget:
            _destroy_calendar_popup(active_owner)

        existing = getattr(widget, "_modeks_calendar_popup", None)
        if existing is not None and existing.winfo_exists():
            try:
                x, y = _calendar_popup_geometry(anchor, width=280, height=270)
                existing.geometry(f"280x270+{x}+{y}")
                existing.lift()
                existing.attributes("-topmost", True)
            except Exception:
                pass
            return True

        popup = tk.Toplevel(host)
        popup.withdraw()
        popup.resizable(False, False)
        popup.configure(bg="#0f172a")
        popup.attributes("-topmost", True)
        popup.overrideredirect(True)
        popup._mds_has_own_close = True
        popup._mds_close_button_installed = True
        popup.protocol("WM_DELETE_WINDOW", lambda w=widget: _destroy_calendar_popup(w))
        widget._modeks_calendar_popup = popup
        widget._modeks_calendar_host = host
        host._modeks_active_calendar_owner = widget
        host._modeks_active_calendar_popup = popup

        outer = tk.Frame(
            popup,
            bg="#0f172a",
            highlightbackground="#1d4ed8",
            highlightthickness=1,
            bd=0,
        )
        outer.pack(fill="both", expand=True)

        head = tk.Frame(outer, bg="#1e293b", height=26)
        head.pack(fill="x")
        head.pack_propagate(False)
        tk.Label(
            head,
            text="Takvim",
            bg="#1e293b",
            fg="#f8fafc",
            font=("Segoe UI", 9, "bold"),
        ).pack(side="left", padx=8)
        tk.Button(
            head,
            text="✕",
            command=lambda w=widget: _destroy_calendar_popup(w),
            bg="#dc2626",
            fg="white",
            activebackground="#b91c1c",
            activeforeground="white",
            relief="flat",
            bd=0,
            padx=6,
            pady=1,
            font=("Segoe UI", 8, "bold"),
            cursor="hand2",
        ).pack(side="right", padx=4, pady=3)

        selected_date = get_date_widget_value(widget, default=date.today())
        nav = tk.Frame(outer, bg="#0f172a")
        nav.pack(fill="x", padx=6, pady=(6, 3))

        title_label = tk.Label(
            nav,
            text="",
            bg="#0f172a",
            fg="#f8fafc",
            font=("Segoe UI", 10, "bold"),
        )

        # Yıl ve ay ComboBox'ları
        try:
            from tkinter import ttk as _ttk
            HAS_TTK = True
        except Exception:
            HAS_TTK = False

        year_var = tk.StringVar(value=str(selected_date.year))
        month_var = tk.StringVar(value=TR_MONTHS[selected_date.month])

        current_year = date.today().year
        year_values = [str(y) for y in range(2020, current_year + 11)]
        month_values = [TR_MONTHS[m] for m in range(1, 13)]

        combo_style = {
            "width": 6,
            "font": ("Segoe UI", 9),
        }

        if HAS_TTK:
            # Yıl dropdown
            year_combo = _ttk.Combobox(
                nav,
                textvariable=year_var,
                values=year_values,
                width=6,
                state="readonly",
                font=("Segoe UI", 9),
            )
            year_combo.pack(side="left", padx=(4, 2))

            # Ay dropdown
            month_combo = _ttk.Combobox(
                nav,
                textvariable=month_var,
                values=month_values,
                width=10,
                state="readonly",
                font=("Segoe UI", 9),
            )
            month_combo.pack(side="left", padx=(2, 4))

        state = {
            "widget": widget,
            "popup": popup,
            "selected": selected_date,
            "year": selected_date.year,
            "month": selected_date.month,
            "title_label": title_label,
            "year_var": year_var,
            "month_var": month_var,
        }

        def _on_year_change(*args):
            try:
                new_year = int(year_var.get())
                state["year"] = new_year
                _render_calendar_grid(widget, popup, state)
            except (ValueError, TypeError):
                pass

        def _on_month_change(*args):
            month_name = month_var.get()
            for m in range(1, 13):
                if TR_MONTHS[m] == month_name:
                    state["month"] = m
                    _render_calendar_grid(widget, popup, state)
                    break

        year_var.trace_add("write", _on_year_change)
        month_var.trace_add("write", _on_month_change)

        if HAS_TTK:
            year_combo.bind("<<ComboboxSelected>>", lambda e: _on_year_change())
            month_combo.bind("<<ComboboxSelected>>", lambda e: _on_month_change())

        def _go_prev():
            state["year"], state["month"] = _shift_month(state["year"], state["month"], -1)
            _render_calendar_grid(widget, popup, state)

        def _go_next():
            state["year"], state["month"] = _shift_month(state["year"], state["month"], 1)
            _render_calendar_grid(widget, popup, state)

        tk.Button(
            nav,
            text="◀",
            command=_go_prev,
            bg="#1d4ed8",
            fg="white",
            activebackground="#2563eb",
            activeforeground="white",
            relief="flat",
            bd=0,
            padx=6,
            pady=1,
            font=("Segoe UI", 8, "bold"),
            cursor="hand2",
        ).pack(side="left")

        title_label.pack(side="left", expand=True)

        tk.Button(
            nav,
            text="▶",
            command=_go_next,
            bg="#1d4ed8",
            fg="white",
            activebackground="#2563eb",
            activeforeground="white",
            relief="flat",
            bd=0,
            padx=6,
            pady=1,
            font=("Segoe UI", 8, "bold"),
            cursor="hand2",
        ).pack(side="right")

        grid = tk.Frame(outer, bg="#0f172a")
        grid.pack(fill="both", expand=True, padx=6, pady=(0, 5))
        state["grid"] = grid
        _render_calendar_grid(widget, popup, state)

        actions = tk.Frame(outer, bg="#0f172a")
        actions.pack(fill="x", padx=6, pady=(0, 6))

        tk.Button(
            actions,
            text="BUGÜN",
            command=lambda: _apply_popup_date(widget, date.today()),
            bg="#059669",
            fg="white",
            activebackground="#047857",
            activeforeground="white",
            relief="flat",
            bd=0,
            padx=6,
            pady=3,
            font=("Segoe UI", 8, "bold"),
            cursor="hand2",
        ).pack(side="left")

        popup.bind("<Escape>", lambda e, w=widget: _destroy_calendar_popup(w))

        # Dışarı tıklanınca kapat: host (root) üzerinde tıklama algıla
        def _on_host_click(event):
            try:
                if not popup.winfo_exists():
                    return
                px = popup.winfo_rootx()
                py = popup.winfo_rooty()
                pw = popup.winfo_width()
                ph = popup.winfo_height()
                ex, ey = event.x_root, event.y_root
                if not (px <= ex <= px + pw and py <= ey <= py + ph):
                    _destroy_calendar_popup(widget)
            except Exception:
                pass

        bind_seq = host.bind("<Button-1>", _on_host_click, add="+")

        def _cleanup_host_bind():
            try:
                host.unbind("<Button-1>", bind_seq)
            except Exception:
                pass

        popup.protocol("WM_DELETE_WINDOW", lambda w=widget: (_cleanup_host_bind(), _destroy_calendar_popup(w)))

        x, y = _calendar_popup_geometry(anchor, width=280, height=270)
        popup.geometry(f"280x270+{x}+{y}")
        popup.deiconify()
        popup.lift()
        popup.focus_set()
        return True
    except Exception:
        logger.exception("Takvim popup acilamadi")
        return False
