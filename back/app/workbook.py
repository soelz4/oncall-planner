from __future__ import annotations

from collections import Counter
from copy import copy
from dataclasses import dataclass
from datetime import timedelta
from io import BytesIO
import json
from pathlib import Path
import re
import warnings

import jdatetime
from openpyxl import load_workbook
from openpyxl.styles import PatternFill
from app.names import canonical_name


PERSIAN_MONTHS = (
    "فروردین",
    "اردیبهشت",
    "خرداد",
    "تیر",
    "مرداد",
    "شهریور",
    "مهر",
    "آبان",
    "آذر",
    "دی",
    "بهمن",
    "اسفند",
)

PERSIAN_WEEKDAYS = (
    "دوشنبه",
    "سه‌شنبه",
    "چهارشنبه",
    "پنج‌شنبه",
    "جمعه",
    "شنبه",
    "یکشنبه",
)

EXCEL_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")

HOLIDAY_FILL = PatternFill("solid", fgColor="FFFF0000")
WORKDAY_FILL = PatternFill("solid", fgColor="FFD9E1F2")


def style_calendar_cell(cell, is_holiday: bool | None) -> None:
    """Replace template date colors using the actual calendar, preserving layout."""
    cell.fill = PatternFill() if is_holiday is None else HOLIDAY_FILL if is_holiday else WORKDAY_FILL
    font = copy(cell.font)
    font.color = "FFFFFFFF" if is_holiday else "FF000000"
    cell.font = font


def calendar_cell_is_holiday(cell) -> bool:
    return cell.fill == HOLIDAY_FILL


def clean_name(value: str) -> str:
    return canonical_name(value)


def persian_digits(value: int | str) -> str:
    return str(value).translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))


def ascii_digits(value: str) -> str:
    return value.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))


@dataclass(frozen=True)
class Person:
    value: str
    label: str


@dataclass(frozen=True)
class CalendarDay:
    jalali: str
    label: str
    excel_day: int
    excel_weekday: str
    is_holiday: bool = False
    holiday_reason: str | None = None


@dataclass(frozen=True)
class CalendarPeriod:
    title: str
    days: list[CalendarDay]


def period_month_label(start_month: int, end_month: int, *, year: int | None = None) -> str:
    """Return the shared display label for one 16-to-15 reporting period."""
    if not 1 <= start_month <= 12 or not 1 <= end_month <= 12:
        raise ValueError("ماه شمسی معتبر نیست.")
    start_name = PERSIAN_MONTHS[start_month - 1]
    end_name = PERSIAN_MONTHS[end_month - 1]
    label = f"{start_name} - {end_name} ({end_name})"
    return f"{label} {persian_digits(year)}" if year is not None else label


def standard_period_month_label(start_month: int) -> str:
    """Return the label for the standard period beginning in ``start_month``."""
    end_month = 1 if start_month == 12 else start_month + 1
    return period_month_label(start_month, end_month)


class WorkbookTemplate:
    schedule_sheet = "OS"
    first_schedule_row = 4
    maximum_days = 31

    def __init__(self, source: Path | bytes, *, blank: bool = False):
        self.source_bytes = source.read_bytes() if isinstance(source, Path) else source
        self.l1_users, self.l2_users = ([], []) if blank else self._load_users()
        self.initial_l1, self.initial_l2 = self._load_assignments()
        self.default_year, self.default_month, self.default_day = self._load_default_date()

    def _open(self, *, data_only: bool = False):
        # The source workbook contains an Excel extension unsupported by openpyxl.
        # It is unrelated to the OS schedule and is intentionally ignored.
        with warnings.catch_warnings():
            warnings.filterwarnings(
                "ignore", message="Data Validation extension is not supported"
            )
            return load_workbook(BytesIO(self.source_bytes), data_only=data_only)

    def _summary_sections(self, worksheet) -> dict[str, tuple[int, int, int]]:
        sections: dict[str, tuple[int, int, int]] = {}
        for row in worksheet.iter_rows():
            for cell in row:
                value = str(cell.value or "").strip().lower()
                if value in {"os/l1", "os/l2"}:
                    role = value.split("/")[1]
                    sections[role] = (cell.row + 1, cell.column, cell.column + 3)
        if set(sections) != {"l1", "l2"}:
            raise ValueError("OS/L1 and OS/L2 summary sections were not found")
        return sections

    def _load_users(self) -> tuple[list[Person], list[Person]]:
        formula_book = self._open()
        value_book = self._open(data_only=True)
        formula_sheet = formula_book[self.schedule_sheet]
        value_sheet = value_book[self.schedule_sheet]
        sections = self._summary_sections(formula_sheet)

        users: dict[str, list[Person]] = {"l1": [], "l2": []}
        assignment_columns = {"l1": 3, "l2": 4}
        for role in ("l1", "l2"):
            start_row, name_column, total_column = sections[role]
            fallback_counts = Counter(
                formula_sheet.cell(row, assignment_columns[role]).value
                for row in range(
                    self.first_schedule_row,
                    self.first_schedule_row + self.maximum_days,
                )
                if formula_sheet.cell(row, assignment_columns[role]).value
            )
            row = start_row
            while formula_sheet.cell(row, name_column).value:
                raw_name = str(formula_sheet.cell(row, name_column).value)
                cached_total = value_sheet.cell(row, total_column).value
                try:
                    total = float(cached_total or 0)
                except (TypeError, ValueError):
                    total = 0
                if total > 0 or fallback_counts[raw_name] > 0:
                    users[role].append(Person(value=clean_name(raw_name), label=clean_name(raw_name)))
                row += 1

        if not users["l1"] or not users["l2"]:
            raise ValueError("No active L1/L2 users were found in the workbook totals")
        return users["l1"], users["l2"]

    def _load_assignments(self) -> tuple[list[str], list[str]]:
        worksheet = self._open()[self.schedule_sheet]
        rows = range(
            self.first_schedule_row,
            self.first_schedule_row + self.maximum_days,
        )
        return (
            [clean_name(str(worksheet.cell(row, 3).value or "")) for row in rows],
            [clean_name(str(worksheet.cell(row, 4).value or "")) for row in rows],
        )

    def _load_default_date(self) -> tuple[int, int, int]:
        worksheet = self._open()[self.schedule_sheet]
        title = ascii_digits(str(worksheet["A2"].value or ""))
        year_match = re.search(r"(1[34]\d{2})", title)
        month = next(
            (index for index, name in enumerate(PERSIAN_MONTHS, 1) if name in title),
            1,
        )
        # Operational on-call periods always begin on the 16th.  Keep the
        # workbook's year/month hint, but do not let an old source row change
        # the application's default period boundary.
        return (int(year_match.group(1)) if year_match else 1405, month, 16)

    @property
    def allowed_l1(self) -> set[str]:
        return {person.value for person in self.l1_users}

    @property
    def allowed_l2(self) -> set[str]:
        return {person.value for person in self.l2_users}

    def build(self, period: CalendarPeriod, l1: list[str], l2: list[str]) -> bytes:
        workbook = self._open()
        worksheet = workbook[self.schedule_sheet]
        worksheet.sheet_view.rightToLeft = False
        worksheet.sheet_view.topLeftCell = "A1"
        if worksheet.sheet_view.selection:
            worksheet.sheet_view.selection[0].activeCell = "A1"
            worksheet.sheet_view.selection[0].sqref = "A1"
        workbook.active = workbook.sheetnames.index(self.schedule_sheet)
        worksheet["A2"] = period.title

        for index in range(self.maximum_days):
            row = self.first_schedule_row + index
            day = period.days[index] if index < len(period.days) else None
            if index < len(period.days):
                values = (day.excel_weekday, day.excel_day, l1[index], l2[index])
            else:
                values = (None, None, None, None)
            for column, value in enumerate(values, 1):
                worksheet.cell(row, column).value = value
            for column in (1, 2):
                style_calendar_cell(worksheet.cell(row, column), day.is_holiday if day else None)

        sections = self._summary_sections(worksheet)
        role_assignments = {"l1": l1, "l2": l2}
        for role, (start_row, name_column, _) in sections.items():
            normal_counts = Counter(
                name
                for name, day in zip(role_assignments[role], period.days)
                if not day.is_holiday
            )
            holiday_counts = Counter(
                name
                for name, day in zip(role_assignments[role], period.days)
                if day.is_holiday
            )
            names = dict.fromkeys(name for name in role_assignments[role] if name)
            for row, name in enumerate(names, start_row):
                worksheet.cell(row, name_column).value = name
                worksheet.cell(row, name_column + 1).value = normal_counts[name]
                worksheet.cell(row, name_column + 2).value = holiday_counts[name]
                worksheet.cell(row, name_column + 3).value = normal_counts[name] + holiday_counts[name]

        for other_sheet in tuple(workbook.worksheets):
            if other_sheet.title != self.schedule_sheet:
                workbook.remove(other_sheet)
        workbook.active = 0
        workbook.calculation.fullCalcOnLoad = True
        workbook.calculation.forceFullCalc = True
        workbook.calculation.calcMode = "auto"
        output = BytesIO()
        workbook.save(output)
        return output.getvalue()


class TeamWorkbookTemplate:
    """Fill the team-specific sheets from the supplied multi-team workbook."""

    SHEETS = {
        "infra": "OS", "cm": "C&M", "cbs": "CBS", "crm": "CRM", "siebel": "Siebel", "db": "DB",
    }

    def __init__(self, source: Path | bytes):
        self.source_bytes = source.read_bytes() if isinstance(source, Path) else source

    def _open(self):
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", message="Data Validation extension is not supported")
            return load_workbook(BytesIO(self.source_bytes))

    @staticmethod
    def _summary_column(sheet) -> int | None:
        for row in sheet.iter_rows(min_row=1, max_row=4):
            for cell in row:
                if clean_name(str(cell.value or "")) == "مجموع":
                    return cell.column
        return None

    @staticmethod
    def _summary_start(sheet, total_column: int) -> int:
        # Summary names are immediately left of normal/holiday/total columns.
        name_column = total_column - 3
        return 3 if sheet.cell(3, name_column).value else 4

    @staticmethod
    def _summary_sections(sheet) -> dict[str, tuple[int, int, int]]:
        sections: dict[str, tuple[int, int, int]] = {}
        for row in sheet.iter_rows(min_row=1, max_row=min(sheet.max_row, 40)):
            for cell in row:
                value = clean_name(str(cell.value or "")).lower()
                if "/l1" not in value and "/l2" not in value:
                    continue
                role = "l1" if "/l1" in value else "l2"
                total_column = next(
                    (candidate.column for candidate in sheet[cell.row]
                     if clean_name(str(candidate.value or "")) == "مجموع"),
                    cell.column + 3,
                )
                sections[role] = (cell.row + 1, cell.column, total_column)
        return sections

    @staticmethod
    def _is_dual(sheet, team_id: str) -> bool:
        # L1/L2 means two people are on-call in parallel. Only OS and DB use
        # that model; application and Monitoring teams have one schedule.
        return team_id in {"infra", "db"}

    @staticmethod
    def _counts(names: list[str], period: CalendarPeriod) -> tuple[Counter, Counter]:
        normal: Counter = Counter()
        holiday: Counter = Counter()
        for name, day in zip(names, period.days):
            (holiday if day.is_holiday else normal)[clean_name(name)] += 1
        return normal, holiday

    def _make_fallback_sheet(self, workbook, team_id: str):
        """Create a compact single-layer sheet for teams absent from the template."""
        sheet = workbook.create_sheet("Monitoring")
        sheet["A1"] = team_id.upper()
        sheet["A3"], sheet["B3"], sheet["C3"] = "روز", "تاریخ", "L1"
        sheet["F2"], sheet["G2"], sheet["H2"], sheet["I2"] = "Monitoring", "تعداد شیفت عادی", "تعداد شیفت تعطیل", "مجموع"
        for column, width in {"A": 12, "B": 14, "C": 30, "D": 30, "F": 30, "G": 16, "H": 16, "I": 14}.items():
            sheet.column_dimensions[column].width = width
        return sheet

    def _fill_sheet(self, sheet, team_id: str, period: CalendarPeriod, l1: list[str], l2: list[str]) -> None:
        sheet["A2"] = period.title
        sheet.sheet_view.rightToLeft = False
        sheet.sheet_view.topLeftCell = "A1"
        if sheet.sheet_view.selection:
            sheet.sheet_view.selection[0].activeCell = "A1"
            sheet.sheet_view.selection[0].sqref = "A1"
        dual_role = self._is_dual(sheet, team_id)
        rows = range(4, 4 + 31)
        for index, row in enumerate(rows):
            day = period.days[index] if index < len(period.days) else None
            if index < len(period.days):
                sheet.cell(row, 1).value = day.excel_weekday
                sheet.cell(row, 2).value = day.excel_day
                sheet.cell(row, 3).value = l1[index]
                if dual_role:
                    sheet.cell(row, 4).value = l2[index]
                else:
                    sheet.cell(row, 4).value = None
            else:
                for column in range(1, 5):
                    sheet.cell(row, column).value = None
            for column in (1, 2):
                style_calendar_cell(sheet.cell(row, column), day.is_holiday if day else None)

        sections = self._summary_sections(sheet)
        if not sections:
            total_column = self._summary_column(sheet) or 9
            sections = {"l1": (self._summary_start(sheet, total_column), total_column - 3, total_column)}
        role_values = {"l1": l1, "l2": l2}
        for role, (row, name_column, total_column) in sections.items():
            names = role_values[role]
            normal_counts, holiday_counts = self._counts(names, period)
            existing: set[str] = set()
            while sheet.cell(row, name_column).value and "/" not in str(sheet.cell(row, name_column).value):
                name = str(sheet.cell(row, name_column).value)
                key = clean_name(name)
                existing.add(key)
                normal = normal_counts[key]
                holiday = holiday_counts[key]
                sheet.cell(row, name_column + 1).value = normal
                sheet.cell(row, name_column + 2).value = holiday
                sheet.cell(row, name_column + 3).value = normal + holiday
                row += 1
            # Keep the sample's member list and append newly configured members.
            for name in dict.fromkeys(name for name in names if name and clean_name(name) not in existing):
                key = clean_name(name)
                sheet.cell(row, name_column).value = name
                sheet.cell(row, name_column + 1).value = normal_counts[key]
                sheet.cell(row, name_column + 2).value = holiday_counts[key]
                sheet.cell(row, name_column + 3).value = normal_counts[key] + holiday_counts[key]
                row += 1

    def build_many(self, entries: list[tuple[str, CalendarPeriod, list[str], list[str]]]) -> bytes:
        workbook = self._open()
        used_sheets: list[str] = []
        for team_id, period, l1, l2 in entries:
            requested_sheet = self.SHEETS.get(team_id)
            if requested_sheet not in workbook.sheetnames:
                sheet = self._make_fallback_sheet(workbook, team_id)
                requested_sheet = sheet.title
            else:
                sheet = workbook[requested_sheet]
            # Excel sheet names must be unique; retain a suffix for duplicate requests.
            if requested_sheet in used_sheets:
                base = requested_sheet[:25]
                suffix = 2
                while f"{base}-{suffix}" in workbook.sheetnames:
                    suffix += 1
                sheet = workbook.copy_worksheet(sheet)
                sheet.title = f"{base}-{suffix}"
                requested_sheet = sheet.title
            self._fill_sheet(sheet, team_id, period, l1, l2)
            used_sheets.append(requested_sheet)
        for other_sheet in tuple(workbook.worksheets):
            if other_sheet.title not in used_sheets:
                workbook.remove(other_sheet)
        workbook.active = 0
        workbook.calculation.fullCalcOnLoad = True
        workbook.calculation.forceFullCalc = True
        workbook.calculation.calcMode = "auto"
        output = BytesIO()
        workbook.save(output)
        return output.getvalue()

    def build(self, team_id: str, period: CalendarPeriod, l1: list[str], l2: list[str]) -> bytes:
        return self.build_many([(team_id, period, l1, l2)])


def make_period(year: int, month: int, day: int, count: int) -> CalendarPeriod:
    if not 1300 <= year <= 1499:
        raise ValueError("سال شمسی باید بین ۱۳۰۰ و ۱۴۹۹ باشد.")
    if not 1 <= month <= 12:
        raise ValueError("ماه شمسی معتبر نیست.")
    if not 1 <= count <= 31:
        raise ValueError("تعداد روزها باید بین ۱ و ۳۱ باشد.")
    try:
        current = jdatetime.date(year, month, day)
    except ValueError as error:
        raise ValueError("روز شروع برای این ماه معتبر نیست.") from error

    days: list[CalendarDay] = []
    visited_months: list[tuple[int, int]] = []
    for _ in range(count):
        key = (current.year, current.month)
        if key not in visited_months:
            visited_months.append(key)
        gregorian = current.togregorian()
        holiday_reason = solar_holiday_reason(current.year, current.month, current.day)
        if EXCEL_WEEKDAYS[gregorian.weekday()] in {"Thu", "Fri"}:
            holiday_reason = holiday_reason or "تعطیلی پایان هفته"
        days.append(
            CalendarDay(
                jalali=f"{current.year:04d}/{current.month:02d}/{current.day:02d}",
                label=(
                    f"{PERSIAN_WEEKDAYS[gregorian.weekday()]}، "
                    f"{persian_digits(current.day)} {PERSIAN_MONTHS[current.month - 1]}"
                ),
                excel_day=current.day,
                excel_weekday=EXCEL_WEEKDAYS[gregorian.weekday()],
                is_holiday=holiday_reason is not None,
                holiday_reason=holiday_reason,
            )
        )
        current += timedelta(days=1)

    # The reporting month is the month containing the final day.  Keep that
    # identity in parentheses while showing the complete 16-to-15 range.
    _, start_month = visited_months[0]
    last_year, last_month = visited_months[-1]
    title = period_month_label(start_month, last_month, year=last_year)
    return CalendarPeriod(title=title, days=days)


def period_identity(year: int, month: int, day: int, count: int) -> tuple[int, int]:
    """Return the reporting year/month for a period.

    On-call months are named by the month containing the final day.  Therefore
    16 شهریور تا 15 مهر is reported as مهر.
    """
    last_day = make_period(year, month, day, count).days[-1]
    last_year, last_month, _ = (int(part) for part in last_day.jalali.split("/"))
    return last_year, last_month


def standard_period_count(year: int, month: int) -> int:
    """Return the number of days from day 16 through day 15 of next month."""
    if not 1 <= month <= 12:
        raise ValueError("ماه شمسی معتبر نیست.")
    next_year = year + 1 if month == 12 else year
    next_month = 1 if month == 12 else month + 1
    start = jdatetime.date(year, month, 16)
    end = jdatetime.date(next_year, next_month, 15)
    return (end - start).days + 1


def period_filename(
    year: int,
    month: int,
    day: int,
    count: int,
    extension: str,
    *,
    team_name: str | None = None,
) -> str:
    """Build the short Persian filename used by every workbook/PDF download."""
    period = make_period(year, month, day, count)
    stem = f"شیفت آنکال {period.title}"
    if team_name:
        stem = f"{stem} - {clean_name(team_name)}"
    return f"{stem}.{extension.lstrip('.')}"


_OFFICIAL_HOLIDAY_CACHE: dict[int, dict[tuple[int, int], str]] = {}


def _annual_official_holidays(year: int) -> dict[tuple[int, int], str]:
    cached = _OFFICIAL_HOLIDAY_CACHE.get(year)
    if cached is not None:
        return cached
    source = Path(__file__).resolve().parent / "data" / "timeir-holidays-1400-1420.json"
    result: dict[tuple[int, int], str] = {}
    if source.exists():
        try:
            payload = json.loads(source.read_text(encoding="utf-8"))
            for date, descriptions in payload.get("years", {}).get(str(year), {}).items():
                _, month_text, day_text = date.split("-")
                result[(int(month_text), int(day_text))] = "، ".join(map(str, descriptions))
        except (OSError, TypeError, ValueError, json.JSONDecodeError):
            result = {}
    _OFFICIAL_HOLIDAY_CACHE[year] = result
    return result


def solar_holiday_reason(year: int, month: int, day: int) -> str | None:
    # Verified Time.ir holidays for 1400–1420 are bundled for offline use.
    return _annual_official_holidays(year).get((month, day))
