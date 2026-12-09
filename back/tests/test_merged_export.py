from io import BytesIO
from types import SimpleNamespace

from openpyxl import load_workbook

from app.merged_export import build_merged_workbook
from app.workbook import make_period


def request(team_id: str, l1: str, l2: str):
    period = make_period(1405, 6, 16, 31)
    assignments = [
        SimpleNamespace(role=role, position=position, person_name=name)
        for role, name in (("l1", l1), ("l2", l2))
        for position in range(len(period.days))
    ]
    return SimpleNamespace(
        id=1,
        team_id=team_id,
        year=1405,
        month=6,
        day=16,
        count=31,
        holidays_json="[]",
        assignments=assignments,
    )


def test_admin_export_uses_the_three_supplied_sheets():
    workbook_bytes = build_merged_workbook([
        request("infra", "عضو نمونه 09", "عضو نمونه 58"),
        request("monitoring", "عضو نمونه 51", "عضو نمونه 24"),
    ])
    workbook = load_workbook(BytesIO(workbook_bytes), data_only=False)

    assert workbook.sheetnames == ["Other Teams", "FO On-Call", "FO Users"]
    assert workbook["Other Teams"]["I5"].value == "عضو نمونه 09"
    assert workbook["Other Teams"]["J5"].value == "عضو نمونه 58"
    assert workbook["FO On-Call"]["A3"].value == "دوشنبه"
    assert workbook["FO On-Call"]["D3"].value == "عضو نمونه 51"
    assert workbook["FO Users"]["A3"].value is None
