from dataclasses import replace
from io import BytesIO
import json
from types import SimpleNamespace

import pytest
from openpyxl import Workbook, load_workbook
from reportlab.lib.colors import HexColor
from rest_framework.test import APIClient

from app import pdf_export
from app.auth import Principal
from app.merged_export import build_merged_workbook, request_period
from app.models import CalendarHolidayOverride, OncallRequest
from app.services import build_schedule_workbook, workbook_template
from app.teams import TEAM_CATALOG, team_users
from app.workbook import make_period, style_calendar_cell


def assert_calendar(sheet, period, *, monitoring=False, first_row=4):
    for index, day in enumerate(period.days):
        row, column = (3 + 11 * (index % 16), 1 if index < 16 else 5) if monitoring else (first_row + index, 1)
        for offset in (0, 1):
            cell = sheet.cell(row, column + offset)
            assert cell.fill.fgColor.rgb == ("FFFF0000" if day.is_holiday else "FFD9E1F2"), (day.jalali, day.excel_weekday, cell.coordinate)
            assert cell.font.color.rgb == ("FFFFFFFF" if day.is_holiday else "FF000000")


@pytest.mark.parametrize("team", list(TEAM_CATALOG))
@pytest.mark.parametrize("count", [29, 30, 31])
def test_all_team_workbooks_color_actual_dates_instead_of_sample_rows(team, count):
    period = make_period(1405, 8, 16, count)
    assert period.days[3].excel_weekday == "Tue" and not period.days[3].is_holiday
    assert period.days[4].excel_weekday == "Wed" and not period.days[4].is_holiday
    assert all(day.is_holiday for day in period.days if day.excel_weekday in {"Thu", "Fri"})
    assignments = {role: [names[0]] * count if names else [] for role, names in team_users(team).items()}
    workbook = load_workbook(BytesIO(build_schedule_workbook(team, period, assignments)))
    assert_calendar(workbook.worksheets[0], period, monitoring=team == "monitoring")
    if team != "monitoring" and count < 31:
        for row in range(4 + count, 35):
            assert workbook.worksheets[0].cell(row, 1).value is None
            assert workbook.worksheets[0].cell(row, 1).fill.patternType is None


def test_legacy_os_upload_summary_includes_specific_holidays_and_workday_overrides():
    base = make_period(1405, 8, 16, 30)
    period = replace(base, days=[replace(day, is_holiday=True) if index in (3, 4)
                                else replace(day, is_holiday=False) if index == 6 else day
                                for index, day in enumerate(base.days)])
    names = [team_users("infra")[role][0] for role in ("l1", "l2")]
    workbook = load_workbook(BytesIO(workbook_template.build(period, *[[name] * 30 for name in names])))
    sheet = workbook["OS"]
    assert_calendar(sheet, period)
    sections = workbook_template._summary_sections(sheet)
    expected = sum(day.is_holiday for day in period.days)
    for role, name in zip(("l1", "l2"), names):
        first, column, _ = sections[role]
        row = next(row for row in range(first, sheet.max_row + 1) if str(sheet.cell(row, column).value or "").strip() == name)
        assert sheet.cell(row, column + 1).value == 30 - expected
        assert sheet.cell(row, column + 2).value == expected
        assert sheet.cell(row, column + 3).value == 30


@pytest.mark.django_db
@pytest.mark.parametrize("team", list(TEAM_CATALOG))
def test_secretary_holidays_match_calendar_templates_exports_and_saved_requests(team):
    client = APIClient()
    client.force_authenticate(user=Principal("secretary", frozenset(), frozenset(), is_admin=True))
    period = make_period(1499, 8, 16, 10)
    added = next(day for day in period.days if day.excel_weekday == "Tue")
    working = next(day for day in period.days if day.excel_weekday == "Fri")
    for day, holiday in ((added, True), (working, False)):
        assert client.put('/api/calendar', {'date': day.jalali, 'is_holiday': holiday}, format='json').status_code == 200
    period = replace(period, days=[replace(day, is_holiday=True) if day == added
                                  else replace(day, is_holiday=False) if day == working else day for day in period.days])
    payload = {'team_id': team, 'year': 1499, 'month': 8, 'day': 16, 'count': 10, 'holidays': [], 'users': team_users(team)}
    calendar = client.get('/api/calendar', payload).json()
    assert set(calendar['holidays']) == {day.jalali for day in period.days if day.is_holiday}
    template = client.get(f'/api/teams/{team}/template', payload)
    assert template.status_code == 200, template.content
    assert_calendar(load_workbook(BytesIO(template.content)).worksheets[0], period, monitoring=team == 'monitoring')
    result = client.post('/api/schedules/suggest', payload, format='json')
    assert result.status_code == 200, result.content
    payload['assignments'] = result.json()['assignments']
    exported = client.post('/api/export', {'schedule': json.dumps(payload)}, format='multipart')
    assert exported.status_code == 200, exported.content
    assert_calendar(load_workbook(BytesIO(exported.content)).worksheets[0], period, monitoring=team == 'monitoring')
    created = client.post('/api/requests', payload, format='json')
    assert created.status_code == 201, created.content
    item = OncallRequest.objects.prefetch_related('assignments').get(pk=created.json()['id'])
    assert set(json.loads(item.holidays_json)) == set(calendar['holidays'])
    assert {value.jalali_date for value in item.assignments.all() if value.is_holiday} == set(calendar['holidays'])
    # A saved request keeps its approved calendar even if the live calendar changes.
    CalendarHolidayOverride.objects.all().delete()
    downloaded = client.get(f'/api/requests/{item.id}/export')
    assert downloaded.status_code == 200, downloaded.content
    assert_calendar(load_workbook(BytesIO(downloaded.content)).worksheets[0], period, monitoring=team == 'monitoring')
    merged = load_workbook(BytesIO(build_merged_workbook([item])))
    assert_calendar(merged['Other Teams'], period, first_row=5)
    if team == 'monitoring':
        assert_calendar(merged['FO On-Call'], period, monitoring=True)
    else:
        assert merged['FO On-Call']['A47'].value is None and merged['FO On-Call']['A47'].fill.patternType is None


@pytest.mark.parametrize('snapshot', ['[]', 'null', 'invalid', None])
def test_saved_calendar_snapshot_can_clear_default_holidays_and_handles_legacy_values(snapshot):
    item = SimpleNamespace(year=1405, month=8, day=16, count=30, holidays_json=snapshot)
    result = request_period(item)
    assert [day.is_holiday for day in result.days] == ([False] * 30 if snapshot == '[]' else [day.is_holiday for day in make_period(1405, 8, 16, 30).days])


@pytest.mark.parametrize('weekday, holiday', [('پنج‌شنبه', True), ('سه‌شنبه', True), ('جمعه', False)])
def test_fo_pdf_uses_exact_excel_holiday_status_not_only_fridays(monkeypatch, weekday, holiday):
    sheet = Workbook().active
    sheet['A3'], sheet['B3'] = weekday, '1405/08/19'
    style_calendar_cell(sheet['A3'], holiday)
    fills = []
    monkeypatch.setattr(pdf_export, '_fill', lambda canvas, left, right, top, height, color, page_height: fills.append(color))
    for method in ('_text', '_line', '_vline'):
        monkeypatch.setattr(pdf_export, method, lambda *args, **kwargs: None)
    pdf_export._draw_fo_day(None, sheet, 3, 1, (0, 10, 20, 30, 40), 0, 800, 'regular', 'bold')
    assert fills[0] == HexColor('#ff0000' if holiday else '#d9e1f2')


def test_other_teams_pdf_uses_exact_excel_holidays(monkeypatch):
    sheet = Workbook().active
    sheet['A5'], sheet['A6'] = 'سه‌شنبه', 'جمعه'
    style_calendar_cell(sheet['A5'], True)
    style_calendar_cell(sheet['A6'], False)
    fills = []
    monkeypatch.setattr(pdf_export, '_fill', lambda canvas, left, right, top, height, color, page_height: fills.append(color))
    for method in ('_text', '_line', '_vline'):
        monkeypatch.setattr(pdf_export, method, lambda *args, **kwargs: None)
    canvas = SimpleNamespace(setPageSize=lambda *args: None, setFillColor=lambda *args: None, rect=lambda *args, **kwargs: None)
    pdf_export._draw_other_teams(canvas, sheet, 'regular', 'bold')
    assert fills.count(HexColor('#ff0000')) == 2
