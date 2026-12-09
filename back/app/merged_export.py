"""Build the final admin workbook from the supplied team templates.

The admin export is intentionally template driven.  The first sheet is the
``other teams`` workbook supplied by operations, followed by the two sheets of
the FO (monitoring) workbook.  Team downloads continue to use
``TeamWorkbookTemplate`` and are kept separate from this module.
"""

from __future__ import annotations

from copy import copy
from dataclasses import replace
from datetime import datetime
from io import BytesIO
import json
import warnings
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import jdatetime
from openpyxl import load_workbook
from app.workbook import CalendarPeriod, make_period, style_calendar_cell
from app.names import canonical_name
from app.teams import MONITORING_GROUPS, MONITORING_SLOTS, TEAM_CATALOG, monitoring_slot


DATA_DIR = Path(__file__).resolve().parent / "data"
OTHER_TEMPLATE_FILE = DATA_DIR / "other-teams-template.xlsx"
FO_TEMPLATE_FILE = DATA_DIR / "fo-template.xlsx"

OTHER_SHEET = "Other Teams"
FO_SCHEDULE_SHEET = "FO On-Call"
FO_CONTACT_SHEET = "FO Users"
ADDITIONAL_SHEET = "Additional Assignments"


def _open(path: Path):
    # openpyxl warns about an extension used by the supplied files.  That
    # extension is not needed when writing the merged workbook.
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message="Data Validation extension is not supported")
        return load_workbook(path)


def _copy_sheet(source, target) -> None:
    """Copy a worksheet between workbooks without losing its print layout."""
    for row in source.iter_rows():
        for source_cell in row:
            target_cell = target.cell(source_cell.row, source_cell.column)
            target_cell.value = source_cell.value
            if source_cell.has_style:
                # StyleArray indexes belong to the source workbook. Copy the
                # individual style objects so the target workbook registers
                # compatible style records of its own.
                target_cell.font = copy(source_cell.font)
                target_cell.fill = copy(source_cell.fill)
                target_cell.border = copy(source_cell.border)
                target_cell.alignment = copy(source_cell.alignment)
                target_cell.protection = copy(source_cell.protection)
                target_cell.number_format = source_cell.number_format
            if source_cell.hyperlink:
                target_cell._hyperlink = copy(source_cell.hyperlink)
            if source_cell.comment:
                target_cell.comment = copy(source_cell.comment)

    for key, dimension in source.column_dimensions.items():
        target_dimension = target.column_dimensions[key]
        for attribute in ("width", "hidden", "bestFit", "outlineLevel", "collapsed"):
            if hasattr(dimension, attribute):
                setattr(target_dimension, attribute, copy(getattr(dimension, attribute)))
    for index, dimension in source.row_dimensions.items():
        target_dimension = target.row_dimensions[index]
        for attribute in ("height", "hidden", "outlineLevel", "collapsed"):
            if hasattr(dimension, attribute):
                setattr(target_dimension, attribute, copy(getattr(dimension, attribute)))

    for merged_range in source.merged_cells.ranges:
        target.merge_cells(str(merged_range))
    target.freeze_panes = source.freeze_panes
    target.sheet_format = copy(source.sheet_format)
    target.sheet_properties = copy(source.sheet_properties)
    target.sheet_view.showGridLines = source.sheet_view.showGridLines
    target.sheet_view.rightToLeft = source.sheet_view.rightToLeft
    target.sheet_view.zoomScale = source.sheet_view.zoomScale
    target.page_setup = copy(source.page_setup)
    target.page_margins = copy(source.page_margins)
    target.print_options = copy(source.print_options)
    target.sheet_properties.pageSetUpPr = copy(source.sheet_properties.pageSetUpPr)
    target.print_title_rows = source.print_title_rows
    target.print_title_cols = source.print_title_cols
    target.print_area = source.print_area
    target.auto_filter.ref = source.auto_filter.ref
    target.sheet_state = source.sheet_state


def _clean(value: Any) -> str:
    return canonical_name(str(value or ""))


def request_period(item: Any) -> CalendarPeriod:
    """Use the saved holiday snapshot, including days marked as working."""
    period = make_period(item.year, item.month, item.day, item.count)
    try:
        requested = json.loads(item.holidays_json)
        if not isinstance(requested, list):
            return period
        dates = set(requested)
    except (TypeError, ValueError, AttributeError):
        return period
    return replace(period, days=[
        replace(day, is_holiday=day.jalali in dates,
                holiday_reason=day.holiday_reason if day.jalali in dates else None)
        for day in period.days
    ])


def _assignments(item: Any) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {}
    source = item.assignments.all() if hasattr(item.assignments, "all") else item.assignments
    for assignment in sorted(source, key=lambda value: (value.role, value.position)):
        result.setdefault(assignment.role, []).append(_clean(assignment.person_name))
    return result


def _day_to_gregorian(jalali: str) -> datetime:
    year, month, day = (int(part) for part in jalali.split("/"))
    return datetime.combine(jdatetime.date(year, month, day).togregorian(), datetime.min.time())


def _date_maps(items: list[Any]) -> dict[str, dict[str, dict[str, str]]]:
    """Return team/role/date assignment maps for the other-team sheet."""
    result: dict[str, dict[str, dict[str, str]]] = {}
    for item in items:
        period = request_period(item)
        roles = _assignments(item)
        team_result = result.setdefault(item.team_id, {"l1": {}, "l2": {}})
        for role in ("l1", "l2"):
            for day, name in zip(period.days, roles.get(role, [])):
                team_result[role][day.jalali] = name
    return result


def _fill_other_sheet(sheet, items: list[Any]) -> None:
    base = min(items, key=lambda item: (item.year, item.month, item.day, getattr(item, "id", 0) or 0))
    period = request_period(base)
    days = list(period.days)
    date_maps = _date_maps(items)
    # Clear all schedule values before filling, so a missing team never leaves
    # a stale person from the sample template in the final output.
    for row in range(5, 36):
        for column in range(1, 11):
            sheet.cell(row, column).value = None
        for column in (1, 2):
            style_calendar_cell(sheet.cell(row, column), None)

    column_map = {
        3: ("cm", "l1"), 4: ("cbs", "l1"), 5: ("crm", "l1"),
        6: ("siebel", "l1"), 7: ("db", "l1"), 8: ("db", "l2"),
        9: ("infra", "l1"), 10: ("infra", "l2"),
    }
    for index, day in enumerate(days[:31], start=5):
        sheet.cell(index, 1).value = day.label.split("،", 1)[0]
        sheet.cell(index, 2).value = _day_to_gregorian(day.jalali)
        for column in (1, 2):
            style_calendar_cell(sheet.cell(index, column), day.is_holiday)
        for column, (team_id, role) in column_map.items():
            sheet.cell(index, column).value = date_maps.get(team_id, {}).get(role, {}).get(day.jalali, "")

    # Keep the contact directory and its template formatting, but make the
    # title reflect the selected period when the request starts elsewhere.
    if days:
        sheet["A1"] = f"آنکال {period.title}"


def _monitor_pools(items: list[Any]) -> tuple[list[str], list[str]]:
    for item in items:
        if item.team_id != "monitoring":
            continue
        roles = _assignments(item)
        l1 = list(dict.fromkeys(_clean(value) for value in roles.get("l1", []) if _clean(value)))
        l2 = list(dict.fromkeys(_clean(value) for value in roles.get("l2", []) if _clean(value)))
        return l1, l2
    return [], []


def _fill_fo_sheet(sheet, items: list[Any]) -> None:
    monitoring = next((item for item in items if item.team_id == "monitoring"), None)
    if monitoring is None:
        # No FO approval selected: clear names while retaining the supplied
        # structure and styles.
        for column_start, starts in ((1, [3 + 11 * index for index in range(16)]), (5, [3 + 11 * index for index in range(15)])):
            for row_start in starts:
                sheet.cell(row_start, column_start).value = None
                sheet.cell(row_start, column_start + 1).value = None
                for column in (column_start, column_start + 1):
                    style_calendar_cell(sheet.cell(row_start, column), None)
                for row in range(row_start, row_start + 10):
                    sheet.cell(row, column_start + 2).value = None
                    sheet.cell(row, column_start + 3).value = None
        return

    period = request_period(monitoring)
    all_days = period.days[:31]
    role_assignments = _assignments(monitoring)
    has_structured_assignments = any(role in role_assignments for role in MONITORING_SLOTS)
    pool_m, pool_n = _monitor_pools([monitoring])
    # The supplied FO workbook has 10 rows per date: five M and five N.
    starts_left = [3 + 11 * index for index in range(16)]
    starts_right = [3 + 11 * index for index in range(15)]
    for column_start, starts, offset in ((1, starts_left, 0), (5, starts_right, 16)):
        for position, row_start in enumerate(starts):
            for row in range(row_start, row_start + 10):
                sheet.cell(row, column_start + 2).value = None
                sheet.cell(row, column_start + 3).value = None
            # Date and weekday columns are merged across the ten-row block;
            # only their top-left cells are writable.
            sheet.cell(row_start, column_start).value = None
            sheet.cell(row_start, column_start + 1).value = None
            for column in (column_start, column_start + 1):
                style_calendar_cell(sheet.cell(row_start, column), None)

        days = all_days[offset:offset + len(starts)]
        # Rebuild the title from the actual month represented by each side.
        if days:
            sheet.cell(1, column_start).value = f"شیفت {period.title}"
        else:
            sheet.cell(1, column_start).value = ""
        for day_index, (row_start, day) in enumerate(zip(starts, days)):
            sheet.cell(row_start, column_start).value = day.label.split("،", 1)[0]
            sheet.cell(row_start, column_start + 1).value = _day_to_gregorian(day.jalali)
            for column in (column_start, column_start + 1):
                style_calendar_cell(sheet.cell(row_start, column), day.is_holiday)
            for slot in range(10):
                row = row_start + slot
                is_m = slot < 5
                sheet.cell(row, column_start + 2).value = "M" if is_m else "N"
                if has_structured_assignments:
                    role = tuple(MONITORING_SLOTS)[slot]
                    values = role_assignments.get(role, [])
                    sheet.cell(row, column_start + 3).value = values[offset + day_index] if offset + day_index < len(values) else ""
                else:
                    pool = pool_m if is_m else pool_n
                    index = (offset + day_index) * 5 + (slot if is_m else slot - 5)
                    sheet.cell(row, column_start + 3).value = pool[index % len(pool)] if pool else ""


def _prepare_calculation(workbook) -> None:
    workbook.calculation.fullCalcOnLoad = True
    workbook.calculation.forceFullCalc = True
    workbook.calculation.calcMode = "auto"
    workbook.active = 0


def _additional_assignments(workbook, items: list[Any]) -> None:
    """Keep source-only layers and extra FO shifts outside the fixed template."""
    rows = []
    for item in items:
        if item.team_id == "monitoring":
            supported = {*MONITORING_SLOTS, "l1", "l2"}
        else:
            supported = {"l1", "l2"} if item.team_id in {"db", "infra"} else {"l1"}
        for role, names in _assignments(item).items():
            if role in supported:
                continue
            slot = monitoring_slot(role) if item.team_id == "monitoring" else {}
            label = "حضور" if role == "onsite" else role.upper()
            if slot:
                shift = "صبح" if slot["shift"] == "morning" else "شب"
                label = f"{MONITORING_GROUPS[slot['group']]['label']} {shift}"
            for day, name in zip(request_period(item).days, names):
                if name:
                    rows.append((TEAM_CATALOG[item.team_id]["name"], day.jalali, label, name))
    if rows:
        sheet = workbook.create_sheet(ADDITIONAL_SHEET)
        sheet.sheet_view.rightToLeft = True
        sheet.append(("تیم", "تاریخ", "لایه / شیفت", "نام همکار"))
        for row in rows:
            sheet.append(row)
        for column, width in zip("ABCD", (24, 16, 24, 36)):
            sheet.column_dimensions[column].width = width
        sheet.freeze_panes = "A2"


def build_merged_workbook(items: list[Any]) -> bytes:
    """Return the admin workbook, retaining supplementary source assignments."""
    if not items:
        raise ValueError("At least one approved request is required")
    other = _open(OTHER_TEMPLATE_FILE)
    other_sheet = other[other.sheetnames[0]]
    other_sheet.title = OTHER_SHEET
    fo_source = _open(FO_TEMPLATE_FILE)

    fo_schedule = other.create_sheet(FO_SCHEDULE_SHEET)
    _copy_sheet(fo_source[fo_source.sheetnames[0]], fo_schedule)
    fo_schedule.print_area = "A1:H179"
    fo_users = other.create_sheet(FO_CONTACT_SHEET)
    _copy_sheet(fo_source[fo_source.sheetnames[1]], fo_users)
    fo_users.print_area = "A1:C26"

    _fill_other_sheet(other_sheet, items)
    _fill_fo_sheet(fo_schedule, items)
    _additional_assignments(other, items)
    _prepare_calculation(other)
    output = BytesIO()
    other.save(output)
    return output.getvalue()


def build_monitoring_workbook(period: CalendarPeriod, assignments: dict[str, list[str]]) -> bytes:
    workbook = _open(FO_TEMPLATE_FILE)
    values = [
        SimpleNamespace(role=role, position=position, person_name=name)
        for role in MONITORING_SLOTS
        for position, name in enumerate(assignments.get(role, []))
    ]
    item = SimpleNamespace(
        id=0,
        team_id="monitoring",
        year=int(period.days[0].jalali[:4]),
        month=int(period.days[0].jalali[5:7]),
        day=int(period.days[0].jalali[8:10]),
        count=len(period.days),
        holidays_json=json.dumps([day.jalali for day in period.days if day.is_holiday]),
        assignments=values,
    )
    _fill_fo_sheet(workbook[workbook.sheetnames[0]], [item])
    _prepare_calculation(workbook)
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()
