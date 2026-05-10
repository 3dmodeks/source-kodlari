"""Ortak rapor dışa aktarma yardımcıları.

Tree/list tabanlı raporlar için Excel, PDF ve yazdırma çıktısı üretir.
"""

from __future__ import annotations

import os
import re
import tempfile
from datetime import datetime
from typing import Any, Dict, Iterable, List, Sequence

import tkinter as tk
from tkinter import filedialog, messagebox, ttk


def _clean_filename(text: str) -> str:
    text = str(text or "rapor").strip()
    text = re.sub(r"[\\/:*?\"<>|]+", "_", text)
    text = re.sub(r"\s+", "_", text)
    return text[:120] or "rapor"


def _cell(value: Any) -> str:
    if value is None:
        return ""
    return str(value)


def treeview_to_section(tree: ttk.Treeview, title: str, *, max_rows: int | None = None) -> Dict[str, Any]:
    cols = list(tree["columns"] or [])
    headers = []
    for col in cols:
        try:
            heading = tree.heading(col).get("text") or col
        except Exception:
            heading = col
        headers.append(str(heading))

    rows = []
    for idx, iid in enumerate(tree.get_children("")):
        if max_rows is not None and idx >= max_rows:
            break
        values = list(tree.item(iid, "values") or [])
        if len(values) < len(headers):
            values.extend([""] * (len(headers) - len(values)))
        rows.append(values[:len(headers)])

    return {"title": title, "headers": headers, "rows": rows}


def _normalize_sections(sections: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    normalized = []
    for section in sections or []:
        headers = list(section.get("headers") or [])
        rows = [list(row) for row in section.get("rows") or []]
        if not headers and rows:
            headers = [f"Kolon {idx + 1}" for idx in range(len(rows[0]))]
        normalized.append({
            "title": str(section.get("title") or "Rapor"),
            "headers": headers,
            "rows": rows,
        })
    return normalized


def _project_root() -> str:
    return os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir))


def _find_modeks_logo() -> str | None:
    root = _project_root()
    candidates = (
        os.path.join(root, "assets", "modeks_logo.png"),
        os.path.join(root, "assets", "modeks.png"),
        os.path.join(root, "assets", "logo.png"),
        os.path.join(root, "assets", "modeks_logo.jpg"),
        os.path.join(root, "assets", "logo.jpg"),
    )
    for path in candidates:
        if os.path.exists(path):
            return path
    return None


def _pdf_col_widths(headers: Sequence[Any], usable_width: float) -> List[float]:
    weights = []
    for header in headers:
        text = str(header or "").lower()
        if text in {"#", "no", "sıra", "sira"}:
            weights.append(0.55)
        elif any(token in text for token in ("ad", "model", "renk", "açıklama", "aciklama")):
            weights.append(2.7)
        elif any(token in text for token in ("tarih", "son")):
            weights.append(1.45)
        elif any(token in text for token in ("sipariş", "siparis")):
            weights.append(1.2)
        else:
            weights.append(1.05)
    total = sum(weights) or 1
    return [usable_width * weight / total for weight in weights]


def export_report_excel(
    parent: tk.Misc,
    title: str,
    sections: Sequence[Dict[str, Any]],
    *,
    summary: Dict[str, Any] | None = None,
    default_filename: str | None = None,
) -> str | None:
    try:
        import openpyxl
        from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
        from openpyxl.utils import get_column_letter
    except Exception:
        messagebox.showerror("Excel", "openpyxl kurulu değil.\npip install openpyxl", parent=parent)
        return None

    sections = _normalize_sections(sections)
    if not sections:
        messagebox.showwarning("Excel", "Aktarılacak rapor verisi yok.", parent=parent)
        return None

    ts = datetime.now().strftime("%Y%m%d_%H%M")
    filename = default_filename or f"{_clean_filename(title)}_{ts}.xlsx"
    path = filedialog.asksaveasfilename(
        parent=parent,
        title="Excel'e Aktar",
        defaultextension=".xlsx",
        initialfile=filename,
        filetypes=[("Excel Çalışma Kitabı", "*.xlsx"), ("Tümü", "*.*")],
    )
    if not path:
        return None

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Rapor"

    title_fill = PatternFill("solid", fgColor="1F2937")
    header_fill = PatternFill("solid", fgColor="2563EB")
    section_fill = PatternFill("solid", fgColor="E5E7EB")
    white = "FFFFFF"
    border = Border(
        left=Side(style="thin", color="CBD5E1"),
        right=Side(style="thin", color="CBD5E1"),
        top=Side(style="thin", color="CBD5E1"),
        bottom=Side(style="thin", color="CBD5E1"),
    )

    row_idx = 1
    max_cols = max([len(s["headers"]) for s in sections] + [2])
    ws.merge_cells(start_row=row_idx, start_column=1, end_row=row_idx, end_column=max_cols)
    cell = ws.cell(row_idx, 1, title)
    cell.font = Font(bold=True, size=15, color=white)
    cell.fill = title_fill
    cell.alignment = Alignment(horizontal="center")
    row_idx += 1
    ws.cell(row_idx, 1, f"Oluşturma: {datetime.now().strftime('%d.%m.%Y %H:%M')}")
    row_idx += 2

    if summary:
        for key, value in summary.items():
            ws.cell(row_idx, 1, str(key)).font = Font(bold=True)
            ws.cell(row_idx, 2, _cell(value))
            row_idx += 1
        row_idx += 1

    for section in sections:
        headers = section["headers"]
        rows = section["rows"]
        if headers:
            ws.merge_cells(start_row=row_idx, start_column=1, end_row=row_idx, end_column=len(headers))
        sec_cell = ws.cell(row_idx, 1, section["title"])
        sec_cell.font = Font(bold=True, size=12, color="111827")
        sec_cell.fill = section_fill
        row_idx += 1

        for col_idx, header in enumerate(headers, start=1):
            c = ws.cell(row_idx, col_idx, _cell(header))
            c.font = Font(bold=True, color=white)
            c.fill = header_fill
            c.alignment = Alignment(horizontal="center")
            c.border = border
        row_idx += 1

        for report_row in rows:
            for col_idx, value in enumerate(report_row, start=1):
                c = ws.cell(row_idx, col_idx, _cell(value))
                c.border = border
                c.alignment = Alignment(vertical="top", wrap_text=True)
            row_idx += 1
        row_idx += 2

    for col_idx in range(1, max_cols + 1):
        letter = get_column_letter(col_idx)
        width = 12
        for c in ws[letter]:
            width = max(width, min(42, len(_cell(c.value)) + 2))
        ws.column_dimensions[letter].width = width
    ws.freeze_panes = "A5"

    wb.save(path)
    if messagebox.askyesno("Excel", f"Excel raporu kaydedildi:\n{path}\n\nAçılsın mı?", parent=parent):
        try:
            os.startfile(path)
        except Exception:
            pass
    return path


def _build_pdf(
    path: str,
    title: str,
    sections: Sequence[Dict[str, Any]],
    *,
    summary: Dict[str, Any] | None = None,
) -> None:
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.lib.utils import ImageReader

    try:
        pdfmetrics.registerFont(TTFont("ModeksArial", "C:/Windows/Fonts/arial.ttf"))
        pdfmetrics.registerFont(TTFont("ModeksArialBold", "C:/Windows/Fonts/arialbd.ttf"))
        font = "ModeksArial"
        font_bold = "ModeksArialBold"
    except Exception:
        font = "Helvetica"
        font_bold = "Helvetica-Bold"

    sections = _normalize_sections(sections)
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "ModeksTitle",
        parent=styles["Title"],
        fontName=font_bold,
        fontSize=16,
        leading=20,
        alignment=TA_CENTER,
        textColor=colors.HexColor("#111827"),
    )
    normal = ParagraphStyle("ModeksNormal", parent=styles["Normal"], fontName=font, fontSize=8, leading=10)
    small = ParagraphStyle("ModeksSmall", parent=normal, fontSize=7, leading=9)
    section_style = ParagraphStyle("ModeksSection", parent=normal, fontName=font_bold, fontSize=10, leading=12)
    logo_path = _find_modeks_logo()

    def _draw_letterhead(canvas_obj, doc_obj):
        width, height = A4
        left = doc_obj.leftMargin
        right = width - doc_obj.rightMargin
        y_top = height - 9 * mm
        logo_w = 42 * mm
        logo_h = 12 * mm

        canvas_obj.saveState()
        if logo_path:
            try:
                img = ImageReader(logo_path)
                canvas_obj.drawImage(
                    img,
                    left,
                    y_top - logo_h,
                    width=logo_w,
                    height=logo_h,
                    preserveAspectRatio=True,
                    mask="auto",
                )
            except Exception:
                logo_path_failed = True
            else:
                logo_path_failed = False
        else:
            logo_path_failed = True

        if logo_path_failed:
            canvas_obj.setFillColor(colors.HexColor("#e30613"))
            canvas_obj.roundRect(left, y_top - logo_h, logo_w, logo_h, 2.5 * mm, fill=1, stroke=0)
            canvas_obj.setFillColor(colors.white)
            canvas_obj.setFont(font_bold, 22)
            canvas_obj.drawString(left + 5 * mm, y_top - 10.5 * mm, "modeks")

        canvas_obj.setFillColor(colors.HexColor("#111827"))
        canvas_obj.setFont(font_bold, 9)
        canvas_obj.drawRightString(right, y_top - 3.5 * mm, title[:72])
        canvas_obj.setFont(font, 8)
        canvas_obj.setFillColor(colors.HexColor("#475569"))
        canvas_obj.drawRightString(right, y_top - 8.5 * mm, f"Oluşturma: {datetime.now().strftime('%d.%m.%Y %H:%M')}")
        canvas_obj.drawRightString(right, y_top - 13 * mm, f"Sayfa {canvas_obj.getPageNumber()}")

        canvas_obj.setStrokeColor(colors.HexColor("#e30613"))
        canvas_obj.setLineWidth(1.2)
        canvas_obj.line(left, height - 27 * mm, right, height - 27 * mm)
        canvas_obj.setStrokeColor(colors.HexColor("#CBD5E1"))
        canvas_obj.setLineWidth(0.4)
        canvas_obj.line(left, 10 * mm, right, 10 * mm)
        canvas_obj.setFillColor(colors.HexColor("#64748B"))
        canvas_obj.setFont(font, 7)
        canvas_obj.drawCentredString(width / 2, 6 * mm, "MODEKS Sipariş Yönetim Sistemi")
        canvas_obj.restoreState()

    doc = SimpleDocTemplate(
        path,
        pagesize=A4,
        leftMargin=10 * mm,
        rightMargin=10 * mm,
        topMargin=31 * mm,
        bottomMargin=14 * mm,
    )
    story = [
        Paragraph(title, title_style),
        Spacer(1, 4 * mm),
    ]

    if summary:
        summary_rows = [[Paragraph(str(k), normal), Paragraph(_cell(v), normal)] for k, v in summary.items()]
        table = Table(summary_rows, colWidths=[45 * mm, 75 * mm])
        table.setStyle(TableStyle([
            ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#CBD5E1")),
            ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#E5E7EB")),
            ("FONTNAME", (0, 0), (0, -1), font_bold),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ]))
        story.extend([table, Spacer(1, 5 * mm)])

    usable_width = A4[0] - 20 * mm
    for section in sections:
        headers = section["headers"]
        rows = section["rows"]
        story.append(Paragraph(section["title"], section_style))
        data = [[Paragraph(_cell(h), small) for h in headers]]
        for report_row in rows:
            data.append([Paragraph(_cell(value), small) for value in report_row])
        col_count = max(1, len(headers))
        col_widths = _pdf_col_widths(headers, usable_width) if headers else [usable_width / col_count] * col_count
        table = Table(data, colWidths=col_widths, repeatRows=1)
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2563EB")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), font_bold),
            ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#CBD5E1")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
        ]))
        story.extend([table, Spacer(1, 5 * mm)])

    doc.build(story, onFirstPage=_draw_letterhead, onLaterPages=_draw_letterhead)


def export_report_pdf(
    parent: tk.Misc,
    title: str,
    sections: Sequence[Dict[str, Any]],
    *,
    summary: Dict[str, Any] | None = None,
    default_filename: str | None = None,
) -> str | None:
    try:
        import reportlab  # noqa: F401
    except Exception:
        messagebox.showerror("PDF", "reportlab kurulu değil.\npip install reportlab", parent=parent)
        return None

    sections = _normalize_sections(sections)
    if not sections:
        messagebox.showwarning("PDF", "Aktarılacak rapor verisi yok.", parent=parent)
        return None

    ts = datetime.now().strftime("%Y%m%d_%H%M")
    filename = default_filename or f"{_clean_filename(title)}_{ts}.pdf"
    path = filedialog.asksaveasfilename(
        parent=parent,
        title="PDF Kaydet",
        defaultextension=".pdf",
        initialfile=filename,
        filetypes=[("PDF", "*.pdf"), ("Tümü", "*.*")],
    )
    if not path:
        return None
    try:
        _build_pdf(path, title, sections, summary=summary)
    except Exception as exc:
        messagebox.showerror("PDF", f"PDF oluşturulamadı:\n{exc}", parent=parent)
        return None

    if messagebox.askyesno("PDF", f"PDF raporu kaydedildi:\n{path}\n\nAçılsın mı?", parent=parent):
        try:
            os.startfile(path)
        except Exception:
            pass
    return path


def print_report_pdf(
    parent: tk.Misc,
    title: str,
    sections: Sequence[Dict[str, Any]],
    *,
    summary: Dict[str, Any] | None = None,
) -> str | None:
    try:
        import reportlab  # noqa: F401
    except Exception:
        messagebox.showerror("Yazdır", "reportlab kurulu değil.\npip install reportlab", parent=parent)
        return None

    sections = _normalize_sections(sections)
    if not sections:
        messagebox.showwarning("Yazdır", "Yazdırılacak rapor verisi yok.", parent=parent)
        return None

    os.makedirs(os.path.join(tempfile.gettempdir(), "modeks_raporlar"), exist_ok=True)
    path = os.path.join(
        tempfile.gettempdir(),
        "modeks_raporlar",
        f"{_clean_filename(title)}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.pdf",
    )
    try:
        _build_pdf(path, title, sections, summary=summary)
        os.startfile(path, "print")
        messagebox.showinfo("Yazdır", "Rapor yazıcıya gönderildi.", parent=parent)
        return path
    except Exception as exc:
        messagebox.showerror("Yazdır", f"Rapor yazdırılamadı:\n{exc}\n\nPDF: {path}", parent=parent)
        return path
