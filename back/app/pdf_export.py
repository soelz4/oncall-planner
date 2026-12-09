"""Offline PDF rendering for the merged admin workbook.

The PDF is rendered from the same in-memory workbook returned by the admin
Excel endpoint. This keeps the two downloads consistent and avoids requiring
LibreOffice or any other system package in the disconnected container.
"""

from __future__ import annotations

from datetime import datetime
from io import BytesIO
from pathlib import Path
from typing import Any

import jdatetime
from openpyxl import load_workbook
from reportlab.lib.colors import HexColor, black, white
from reportlab.lib.pagesizes import LETTER, landscape
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from app.merged_export import ADDITIONAL_SHEET, build_merged_workbook
from app.workbook import calendar_cell_is_holiday, persian_digits

try:
    import arabic_reshaper
    from bidi.algorithm import get_display
except ImportError:  # pragma: no cover
    arabic_reshaper = None
    get_display = None


DATA_DIR = Path(__file__).resolve().parent / "data"
REGULAR_FONT_FILE = DATA_DIR / "Vazirmatn-Regular.ttf"
BOLD_FONT_FILE = DATA_DIR / "Vazirmatn-Bold.ttf"
REGULAR = "OncallVazir"
BOLD = "OncallVazirBold"


def _fonts() -> tuple[str, str]:
    if REGULAR not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont(REGULAR, str(REGULAR_FONT_FILE)))
    if BOLD not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont(BOLD, str(BOLD_FONT_FILE)))
    return REGULAR, BOLD


def _shape(value: Any, rtl: bool = True) -> str:
    text = str(value or "")
    if rtl and arabic_reshaper is not None and get_display is not None:
        return get_display(arabic_reshaper.reshape(text))
    return text


def _fit(value: str, font: str, size: float, width: float) -> float:
    size = max(size, 4.0)
    while size > 4.0 and pdfmetrics.stringWidth(value, font, size) > max(width - 4, 1):
        size -= 0.2
    return size


def _text(
    canvas: Canvas,
    value: Any,
    x0: float,
    x1: float,
    top: float,
    height: float,
    page_height: float,
    *,
    font: str = REGULAR,
    size: float = 7.0,
    color=black,
    rtl: bool = True,
) -> None:
    if value is None or str(value).strip() == "":
        return
    shaped = _shape(value, rtl)
    size = _fit(shaped, font, size, x1 - x0)
    canvas.setFont(font, size)
    canvas.setFillColor(color)
    baseline = page_height - top - (height / 2) - (size * 0.34)
    canvas.drawCentredString((x0 + x1) / 2, baseline, shaped)


def _fill(canvas: Canvas, x0: float, x1: float, top: float, height: float, color, page_height: float) -> None:
    canvas.setFillColor(color)
    canvas.rect(x0, page_height - top - height, x1 - x0, height, stroke=0, fill=1)


def _line(canvas: Canvas, x0: float, x1: float, top: float, page_height: float, width: float = 0.55, color=black) -> None:
    canvas.setStrokeColor(color)
    canvas.setLineWidth(width)
    canvas.line(x0, page_height - top, x1, page_height - top)


def _vline(canvas: Canvas, x: float, top: float, bottom: float, page_height: float, width: float = 0.55, color=black) -> None:
    canvas.setStrokeColor(color)
    canvas.setLineWidth(width)
    canvas.line(x, page_height - top, x, page_height - bottom)


def _jalali_from_excel(value: Any) -> tuple[str, str]:
    if isinstance(value, datetime):
        date = jdatetime.date.fromgregorian(date=value.date())
        return f"{date.year:04d}/{date.month:02d}/{date.day:02d}", persian_digits(date.day)
    text = str(value or "")
    return text, text


def _draw_other_teams(canvas: Canvas, sheet, regular: str, bold: str) -> None:
    width, height = landscape(LETTER)
    canvas.setPageSize((width, height))
    canvas.setFillColor(white)
    canvas.rect(0, 0, width, height, stroke=0, fill=1)
    left, contact_left, contact_right = 24.0, 522.0, width - 24.0
    col_widths = (41, 55, 55, 49, 49, 56, 45, 45, 45, 45)
    xs = [left]
    for item in col_widths:
        xs.append(xs[-1] + item)
    top = 18.0
    row_title, row_band, row_header = 22.0, 16.0, 24.0
    data_h = 11.8
    _fill(canvas, left, xs[-1], top, row_title, HexColor("#d9e1f2"), height)
    _text(canvas, sheet.cell(1, 1).value, left, xs[-1], top, row_title, height, font=bold, size=8.0)
    _fill(canvas, left, xs[-1], top + row_title, row_band, HexColor("#d9e1f2"), height)
    _text(canvas, "تیم ها", left, xs[-1], top + row_title, row_band, height, size=7.0)
    header_top = top + row_title + row_band
    colors = ("#d9e1f2", "#d9e1f2", "#e3efda", "#fdcfea", "#d0cece", "#ccff66", "#fff2cc", "#fff2cc", "#66ffff", "#66ffff")
    labels = ("روز", "تاریخ", "C&M", "CBS", "CRM", "Siebel", "DB", "", "OS", "")
    for index in range(10):
        if index in (7, 9):
            continue
        end = xs[index + 2] if index in (6, 8) else xs[index + 1]
        _fill(canvas, xs[index], end, header_top, row_header, HexColor(colors[index]), height)
        if labels[index]:
            _text(canvas, labels[index], xs[index], end, header_top, row_header / 2, height, size=7.0, rtl=labels[index] not in {"C&M", "CBS", "CRM", "Siebel"})
            if index in (6, 8):
                _text(canvas, "L1", xs[index], xs[index + 1], header_top + row_header / 2, row_header / 2, height, size=6.5, rtl=False)
                _text(canvas, "L2", xs[index + 1], xs[index + 2], header_top + row_header / 2, row_header / 2, height, size=6.5, rtl=False)
    data_top = header_top + row_header
    for row in range(5, 36):
        current_top = data_top + (row - 5) * data_h
        holiday = calendar_cell_is_holiday(sheet.cell(row, 1))
        for column in range(10):
            color = HexColor("#ff0000") if holiday and column < 2 else white
            _fill(canvas, xs[column], xs[column + 1], current_top, data_h, color, height)
            value = sheet.cell(row, column + 1).value
            if column == 1:
                date_text, _ = _jalali_from_excel(value)
                value = persian_digits(date_text)
            _text(canvas, value, xs[column], xs[column + 1], current_top, data_h, height, font=bold if column < 2 else regular, size=5.8, color=white if holiday and column < 2 else black, rtl=column != 1)
    bottom = data_top + 31 * data_h
    for yy in [top, top + row_title, header_top, data_top] + [data_top + i * data_h for i in range(1, 32)]:
        _line(canvas, left, xs[-1], yy, height)
    for index, xx in enumerate(xs):
        start = header_top + row_header / 2 if index in (7, 9) else header_top
        _vline(canvas, xx, start, bottom, height)
    for grouped in (6, 8):
        _line(canvas, xs[grouped], xs[grouped + 2], header_top + row_header / 2, height)

    # Contact directory on the right, preserving the supplied workbook rows.
    contact_top = top
    title_h, group_h, header_h, contact_h = 22.0, 13.0, 20.0, 10.4
    cx = (contact_left, contact_left + 84, contact_left + 132, contact_right)
    _fill(canvas, contact_left, contact_right, contact_top, title_h, HexColor("#d9e1f2"), height)
    _text(canvas, sheet.cell(1, 12).value, contact_left, contact_right, contact_top, title_h, height, size=7.2)
    y = contact_top + title_h
    boundaries = [contact_top, y]
    # Team separator rows are merged across all three contact columns.  Keep
    # internal dividers only for the actual header/data rows so they never
    # protrude through a merged team-name cell.
    internal_segments: list[tuple[float, float]] = []
    header_done = False
    for row in range(2, 46):
        values = [sheet.cell(row, column).value for column in range(12, 15)]
        first = str(values[0] or "").strip()
        if first.startswith("تیم"):
            _fill(canvas, contact_left, contact_right, y, group_h, HexColor("#e3efda"), height)
            _text(canvas, first, contact_left, contact_right, y, group_h, height, size=6.3)
            y += group_h
            boundaries.append(y)
            continue
        if first == "ایمیل":
            if header_done:
                continue
            header_done = True
            _fill(canvas, contact_left, contact_right, y, header_h, HexColor("#d9e1f2"), height)
            for index, label in enumerate(values):
                _text(canvas, label, cx[index], cx[index + 1], y, header_h, height, size=6.4)
            y += header_h
            boundaries.append(y)
            internal_segments.append((y - header_h, y))
            continue
        if not any(value not in (None, "") for value in values):
            continue
        for index, value in enumerate(values):
            _fill(canvas, cx[index], cx[index + 1], y, contact_h, HexColor("#d9e1f2") if index == 2 else white, height)
            _text(canvas, persian_digits(value) if index == 1 else value, cx[index], cx[index + 1], y, contact_h, height, font="Helvetica" if index == 0 else regular, size=5.3 if index == 0 else 5.5, rtl=index != 0, color=HexColor("#0563c1") if index == 0 else black)
        y += contact_h
        boundaries.append(y)
        internal_segments.append((y - contact_h, y))
    for yy in boundaries:
        _line(canvas, contact_left, contact_right, yy, height)
    # Draw the outer frame continuously.  Internal column dividers are
    # limited to normal header/data rows; group rows remain a single merged
    # cell spanning the full contact table width.
    _vline(canvas, cx[0], contact_top, y, height)
    _vline(canvas, cx[-1], contact_top, y, height)
    for row_top, row_bottom in internal_segments:
        for xx in cx[1:-1]:
            _vline(canvas, xx, row_top, row_bottom, height)


def _draw_fo_day(canvas: Canvas, sheet, row_start: int, column_start: int, x: tuple[float, float, float, float, float], top: float, page_height: float, regular: str, bold: str) -> None:
    row_h = 7.25
    weekday = sheet.cell(row_start, column_start).value
    raw_date = sheet.cell(row_start, column_start + 1).value
    jalali, _ = _jalali_from_excel(raw_date)
    holiday = calendar_cell_is_holiday(sheet.cell(row_start, column_start))
    day_fill = HexColor("#ff0000") if holiday else HexColor("#d9e1f2")
    _fill(canvas, x[0], x[2], top, row_h * 10, day_fill, page_height)
    _text(canvas, weekday, x[0], x[1], top, row_h * 10, page_height, font=bold, size=6.0, color=white if holiday else black)
    _text(canvas, persian_digits(jalali), x[1], x[2], top, row_h * 10, page_height, font=bold, size=6.0, color=white if holiday else black, rtl=False)
    for offset in range(10):
        row = row_start + offset
        y = top + offset * row_h
        is_m = str(sheet.cell(row, column_start + 2).value or "").strip().upper() == "M"
        _fill(canvas, x[2], x[3], y, row_h, HexColor("#ffe699") if is_m else HexColor("#00b0f0"), page_height)
        _fill(canvas, x[3], x[4], y, row_h, white, page_height)
        _text(canvas, sheet.cell(row, column_start + 2).value, x[2], x[3], y, row_h, page_height, font="Helvetica", size=6.0, rtl=False)
        _text(canvas, sheet.cell(row, column_start + 3).value, x[3], x[4], y, row_h, page_height, size=6.0)
    for xx in x:
        _vline(canvas, xx, top, top + row_h * 10, page_height)
    for offset in range(11):
        _line(canvas, x[2], x[4], top + offset * row_h, page_height, width=0.45)
    _line(canvas, x[0], x[2], top, page_height)
    _line(canvas, x[0], x[2], top + row_h * 10, page_height)


def _fo_starts(sheet, column_start: int) -> list[int]:
    return [row for row in range(3, sheet.max_row + 1) if sheet.cell(row, column_start).value and sheet.cell(row, column_start + 2).value == "M"]


def _draw_fo_pages(canvas: Canvas, sheet, regular: str, bold: str) -> None:
    width, height = LETTER
    left_x = (28, 57, 96, 116, 292)
    right_x = (320, 349, 388, 408, 584)
    starts_left, starts_right = _fo_starts(sheet, 1), _fo_starts(sheet, 5)
    chunk_size = 8
    page_count = max((len(starts_left) + chunk_size - 1) // chunk_size, (len(starts_right) + chunk_size - 1) // chunk_size, 1)
    for page in range(page_count):
        canvas.setPageSize(LETTER)
        canvas.setFillColor(white)
        canvas.rect(0, 0, width, height, stroke=0, fill=1)
        for starts, column_start, x in ((starts_left, 1, left_x), (starts_right, 5, right_x)):
            chunk = starts[page * chunk_size:(page + 1) * chunk_size]
            if not chunk:
                continue
            title_top, title_h, header_h = 22.0, 20.0, 22.0
            _fill(canvas, x[0], x[4], title_top, title_h, HexColor("#d9e1f2"), height)
            _text(canvas, sheet.cell(1, column_start).value, x[0], x[4], title_top, title_h, height, font=bold, size=8.0)
            _fill(canvas, x[0], x[4], title_top + title_h, header_h, HexColor("#d9e1f2"), height)
            for index, label in enumerate(("روز", "تاریخ", "M/N", "نام و نام خانوادگی")):
                _fill(canvas, x[index], x[index + 1], title_top + title_h, header_h, HexColor("#e3efda") if index == 2 else HexColor("#d9e1f2"), height)
                _text(canvas, label, x[index], x[index + 1], title_top + title_h, header_h, height, size=6.2, rtl=label != "M/N")
            y = title_top + title_h + header_h
            for row_start in chunk:
                _draw_fo_day(canvas, sheet, row_start, column_start, x, y, height, regular, bold)
                y += 10 * 7.25 + 4
            _line(canvas, x[0], x[4], title_top, height)
            _line(canvas, x[0], x[4], y - 4, height)
            # Close the title/header band on the same outer borders used by
            # the schedule grid below it.
            header_bottom = title_top + title_h + header_h
            _vline(canvas, x[0], title_top, header_bottom, height)
            _vline(canvas, x[4], title_top, header_bottom, height)
        canvas.showPage()


def _draw_fo_contacts(canvas: Canvas, sheet, regular: str, bold: str) -> None:
    width, height = LETTER
    canvas.setPageSize(LETTER)
    canvas.setFillColor(white)
    canvas.rect(0, 0, width, height, stroke=0, fill=1)
    x = (42, 240, 408, 570)
    title_top, title_h, header_h, row_h = 24.0, 28.0, 22.0, 20.0
    _fill(canvas, x[0], x[3], title_top, title_h, HexColor("#d9e1f2"), height)
    _text(canvas, sheet.cell(1, 1).value, x[0], x[3], title_top, title_h, height, font=bold, size=13.0)
    _fill(canvas, x[0], x[3], title_top + title_h, header_h, HexColor("#d9e1f2"), height)
    for index, label in enumerate(("ایمیل", "تلفن", "نام و نام خانوادگی")):
        _text(canvas, label, x[index], x[index + 1], title_top + title_h, header_h, height, size=9.5)
    y = title_top + title_h + header_h
    for row in range(3, sheet.max_row + 1):
        values = [sheet.cell(row, column).value for column in range(1, 4)]
        if not any(value not in (None, "") for value in values):
            continue
        for index, value in enumerate(values):
            _fill(canvas, x[index], x[index + 1], y, row_h, HexColor("#d9e1f2") if index == 2 else white, height)
            _text(canvas, persian_digits(value) if index == 1 else value, x[index], x[index + 1], y, row_h, height, font="Helvetica" if index == 0 else regular, size=7.5 if index == 0 else 8.0, rtl=index != 0, color=HexColor("#0563c1") if index == 0 else black)
        y += row_h
    for xx in x:
        _vline(canvas, xx, title_top, y, height)
    for yy in [title_top, title_top + title_h, title_top + title_h + header_h] + [title_top + title_h + header_h + i * row_h for i in range(1, sheet.max_row - 1)]:
        _line(canvas, x[0], x[3], yy, height)
    _line(canvas, x[0], x[3], y, height)


def _draw_additional_assignments(canvas: Canvas, sheet, regular: str, bold: str) -> None:
    width, height = landscape(LETTER)
    rows = list(sheet.values)
    x = (28, 210, 330, 490, width - 28)
    for offset in range(1, len(rows), 28):
        canvas.setPageSize((width, height))
        _text(canvas, "شیفت‌های تکمیلی منبع", x[0], x[-1], 18, 28, height, font=bold, size=12)
        page = [rows[0], *rows[offset:offset + 28]]
        for row_index, values in enumerate(page):
            top = 50 + row_index * 18
            for index, value in enumerate(values):
                _text(canvas, value, x[index], x[index + 1], top, 18, height, font=bold if row_index == 0 else regular, size=8)
            _line(canvas, x[0], x[-1], top + 18, height)
        for position in x:
            _vline(canvas, position, 50, 50 + len(page) * 18, height)
        canvas.showPage()


def build_requests_pdf(items: list[Any], contact_members: dict[str, list[dict[str, str]]] | None = None, *, workbook_bytes: bytes | None = None) -> bytes:
    """Render other teams, FO on-call, then FO contacts in that order."""
    if not items:
        return b""
    regular, bold = _fonts()
    workbook_bytes = workbook_bytes or build_merged_workbook(items)
    workbook = load_workbook(BytesIO(workbook_bytes), data_only=True)
    output = BytesIO()
    canvas = Canvas(output, pagesize=landscape(LETTER), pageCompression=1)
    canvas.setTitle("آنکال")
    _draw_other_teams(canvas, workbook["Other Teams"], regular, bold)
    canvas.showPage()
    _draw_fo_pages(canvas, workbook["FO On-Call"], regular, bold)
    _draw_fo_contacts(canvas, workbook["FO Users"], regular, bold)
    canvas.showPage()
    if ADDITIONAL_SHEET in workbook:
        _draw_additional_assignments(canvas, workbook[ADDITIONAL_SHEET], regular, bold)
    canvas.save()
    return output.getvalue()
