from __future__ import annotations

import csv
import tkinter as tk
from collections import defaultdict
from pathlib import Path
from tkinter import messagebox, ttk

try:
    from core.dashboard_perf import get_dashboard_perf_csv_path, reset_dashboard_perf_log
except Exception:
    def get_dashboard_perf_csv_path() -> str:
        return str(Path(__file__).resolve().parent.parent / 'logs' / 'dashboard_query_perf.csv')

    def reset_dashboard_perf_log() -> None:
        path = Path(get_dashboard_perf_csv_path())
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('w', newline='', encoding='utf-8-sig') as f:
            writer = csv.writer(f, delimiter=';')
            writer.writerow(['timestamp', 'dashboard', 'event', 'query_name', 'elapsed_ms', 'status', 'note'])


class DashboardPerfMonitor(tk.Toplevel):
    REFRESH_MS = 3000

    def __init__(self, parent, db_manager=None):
        super().__init__(parent)
        try:
            self.withdraw()
        except Exception:
            pass
        self.parent = parent
        self.db_manager = db_manager
        self.title('Dashboard Perf Log')
        self.configure(bg='#0f172a')
        self._after_id = None
        self._is_closing = False
        self.protocol('WM_DELETE_WINDOW', self.on_closing)
        self._build_ui()
        self._show_no_flash_on_open()
        self.refresh_data()

    def _show_no_flash_on_open(self):
        def _apply():
            try:
                self.update_idletasks()
            except Exception:
                pass
            try:
                self.state('zoomed')
            except Exception:
                try:
                    self.geometry('1380x820')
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
                pass
        try:
            self.after_idle(_apply)
        except Exception:
            _apply()

    def _build_ui(self):
        top = tk.Frame(self, bg='#111827')
        top.pack(fill='x', padx=10, pady=10)

        tk.Label(
            top,
            text='Dashboard Perf Log',
            font=('Segoe UI', 18, 'bold'),
            bg='#111827',
            fg='white',
        ).pack(side='left')

        self.path_var = tk.StringVar(value=get_dashboard_perf_csv_path())
        tk.Label(
            top,
            textvariable=self.path_var,
            font=('Consolas', 10),
            bg='#111827',
            fg='#93c5fd',
        ).pack(side='left', padx=16)

        ttk.Button(top, text='Yenile', command=self.refresh_data).pack(side='right', padx=6)
        ttk.Button(top, text='Log Sıfırla', command=self.reset_log).pack(side='right', padx=6)

        summary = tk.LabelFrame(self, text='Özet', bg='#0f172a', fg='white', padx=8, pady=8)
        summary.pack(fill='x', padx=10, pady=(0, 8))
        self.summary_text = tk.Text(
            summary,
            height=8,
            bg='#020617',
            fg='#e5e7eb',
            insertbackground='white',
            relief='flat',
            font=('Consolas', 10),
        )
        self.summary_text.pack(fill='x')

        body = tk.PanedWindow(self, orient='vertical', bg='#0f172a', sashrelief='raised', sashwidth=6)
        body.pack(fill='both', expand=True, padx=10, pady=(0, 10))

        recent_frm = tk.LabelFrame(body, text='Son Olaylar', bg='#0f172a', fg='white')
        summary_frm = tk.LabelFrame(body, text='Sorgu Ortalamaları', bg='#0f172a', fg='white')
        body.add(recent_frm, stretch='always')
        body.add(summary_frm, stretch='always')

        cols_recent = ('timestamp', 'dashboard', 'event', 'query_name', 'elapsed_ms', 'status', 'note')
        self.recent_tree = ttk.Treeview(recent_frm, columns=cols_recent, show='headings', height=18)
        for col, width in [
            ('timestamp', 160), ('dashboard', 130), ('event', 110), ('query_name', 220),
            ('elapsed_ms', 90), ('status', 80), ('note', 420),
        ]:
            self.recent_tree.heading(col, text=col)
            self.recent_tree.column(col, width=width, anchor='w')
        y1 = ttk.Scrollbar(recent_frm, orient='vertical', command=self.recent_tree.yview)
        self.recent_tree.configure(yscroll=y1.set)
        self.recent_tree.pack(side='left', fill='both', expand=True)
        y1.pack(side='right', fill='y')

        cols_sum = ('dashboard', 'query_name', 'count', 'avg_ms', 'max_ms', 'last_status', 'last_seen')
        self.summary_tree = ttk.Treeview(summary_frm, columns=cols_sum, show='headings', height=12)
        for col, width in [
            ('dashboard', 130), ('query_name', 260), ('count', 70), ('avg_ms', 90),
            ('max_ms', 90), ('last_status', 90), ('last_seen', 160),
        ]:
            self.summary_tree.heading(col, text=col)
            self.summary_tree.column(col, width=width, anchor='w')
        y2 = ttk.Scrollbar(summary_frm, orient='vertical', command=self.summary_tree.yview)
        self.summary_tree.configure(yscroll=y2.set)
        self.summary_tree.pack(side='left', fill='both', expand=True)
        y2.pack(side='right', fill='y')

    def _read_rows(self):
        path = Path(get_dashboard_perf_csv_path())
        if not path.exists():
            return []
        rows = []
        with path.open('r', newline='', encoding='utf-8-sig') as f:
            reader = csv.DictReader(f, delimiter=';')
            for row in reader:
                rows.append(row)
        return rows

    def refresh_data(self):
        rows = self._read_rows()
        for tree in (self.recent_tree, self.summary_tree):
            for iid in tree.get_children():
                tree.delete(iid)

        for row in rows[-250:][::-1]:
            self.recent_tree.insert(
                '',
                'end',
                values=(
                    row.get('timestamp', ''),
                    row.get('dashboard', ''),
                    row.get('event', ''),
                    row.get('query_name', ''),
                    row.get('elapsed_ms', ''),
                    row.get('status', ''),
                    row.get('note', ''),
                ),
            )

        grouped = defaultdict(list)
        for row in rows:
            grouped[(row.get('dashboard', ''), row.get('query_name', ''))].append(row)

        items = []
        for (dashboard, query_name), item_rows in grouped.items():
            vals = []
            for r in item_rows:
                try:
                    vals.append(float(r.get('elapsed_ms') or 0))
                except Exception:
                    vals.append(0.0)
            count = len(vals)
            avg_ms = sum(vals) / count if count else 0.0
            max_ms = max(vals) if vals else 0.0
            last = item_rows[-1]
            items.append((dashboard, query_name, count, avg_ms, max_ms, last.get('status', ''), last.get('timestamp', '')))

        items.sort(key=lambda x: (-x[3], -x[4], x[0], x[1]))
        for dashboard, query_name, count, avg_ms, max_ms, last_status, last_seen in items[:250]:
            self.summary_tree.insert(
                '',
                'end',
                values=(dashboard, query_name, count, f'{avg_ms:.2f}', f'{max_ms:.2f}', last_status, last_seen),
            )

        slow = [i for i in items if i[3] >= 300 or i[4] >= 800]
        summary_lines = [
            f'Kayıt sayısı: {len(rows)}',
            f'Farklı dashboard/sorgu: {len(items)}',
            f'Yavaş sorgu adedi (ort>=300 veya max>=800): {len(slow)}',
            '',
            'En yavaş ilk 10 sorgu:',
        ]
        for dashboard, query_name, count, avg_ms, max_ms, last_status, _last_seen in items[:10]:
            summary_lines.append(
                f'- {dashboard} | {query_name} | adet={count} | ort={avg_ms:.2f} ms | max={max_ms:.2f} ms | son={last_status}'
            )
        self.summary_text.config(state='normal')
        self.summary_text.delete('1.0', 'end')
        self.summary_text.insert('1.0', '\n'.join(summary_lines))
        self.summary_text.config(state='disabled')

        self._schedule_refresh()

    def _schedule_refresh(self):
        if self._is_closing:
            return
        try:
            if self._after_id:
                self.after_cancel(self._after_id)
        except Exception:
            pass
        self._after_id = self.after(self.REFRESH_MS, self.refresh_data)

    def reset_log(self):
        if not messagebox.askyesno('Onay', 'Dashboard perf log sıfırlansın mı?', parent=self):
            return
        reset_dashboard_perf_log()
        self.refresh_data()

    def on_closing(self):
        self._is_closing = True
        try:
            if self._after_id:
                self.after_cancel(self._after_id)
        except Exception:
            pass
        self.destroy()
