import json
from pathlib import Path

import jdatetime

from app.workbook import solar_holiday_reason


DATA_DIR = Path(__file__).resolve().parents[1] / "app" / "data"


def test_offline_timeir_calendar_covers_exactly_1400_through_1420():
    source = DATA_DIR / "timeir-holidays-1400-1420.json"
    payload = json.loads(source.read_text(encoding="utf-8"))
    assert payload["source"]["name"] == "Time.ir"
    assert payload["range"] == [1400, 1420]
    assert list(payload["years"]) == [str(year) for year in range(1400, 1421)]

    for year_text, holidays in payload["years"].items():
        assert holidays
        assert list(holidays) == sorted(holidays)
        for date, descriptions in holidays.items():
            year, month, day = (int(part) for part in date.split("-"))
            assert year == int(year_text)
            jdatetime.date(year, month, day)
            assert descriptions


def test_calendar_uses_current_verified_timeir_dates_without_forecasts():
    assert solar_holiday_reason(1405, 3, 6) == "عید سعید قربان [ 10 ذوالحجه ]"
    assert solar_holiday_reason(1405, 3, 7) is None
    assert solar_holiday_reason(1421, 1, 1) is None
