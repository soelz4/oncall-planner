from io import BytesIO

from openpyxl import load_workbook
from reportlab.lib.pagesizes import LETTER

from app import pdf_export
from app.merged_export import build_monitoring_workbook
from app.workbook import make_period


class CanvasSpy:
    def __init__(self):
        self.lines = []

    def setPageSize(self, _size):
        pass

    def setFillColor(self, _color):
        pass

    def rect(self, *_args, **_kwargs):
        pass

    def setStrokeColor(self, _color):
        pass

    def setLineWidth(self, _width):
        pass

    def line(self, x0, y0, x1, y1):
        self.lines.append((x0, y0, x1, y1))

    def showPage(self):
        pass


def test_fo_header_borders_close_on_schedule_table_edges(monkeypatch):
    period = make_period(1405, 6, 16, 31)
    workbook = load_workbook(BytesIO(build_monitoring_workbook(period, {})), data_only=True)
    canvas = CanvasSpy()
    monkeypatch.setattr(pdf_export, "_fill", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(pdf_export, "_text", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(pdf_export, "_draw_fo_day", lambda *_args, **_kwargs: None)

    pdf_export._draw_fo_pages(canvas, workbook.worksheets[0], "regular", "bold")

    page_height = LETTER[1]
    expected = {
        (28.0, page_height - 22.0, 28.0, page_height - 64.0),
        (292.0, page_height - 22.0, 292.0, page_height - 64.0),
        (320.0, page_height - 22.0, 320.0, page_height - 64.0),
        (584.0, page_height - 22.0, 584.0, page_height - 64.0),
    }
    assert expected.issubset(set(canvas.lines))
