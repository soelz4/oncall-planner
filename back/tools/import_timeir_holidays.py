#!/usr/bin/env python3
"""Build the compact offline holiday file from saved Time.ir annual pages."""

from __future__ import annotations

import argparse
from collections import defaultdict
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import tempfile
import os

import jdatetime


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = PROJECT_ROOT / "app" / "data" / "timeir-holidays-1400-1420.json"
FIRST_YEAR = 1400
LAST_YEAR = 1420
SOURCE_URL = "https://www.time.ir/event-year"
ARCHIVE_URL = "https://github.com/samanzamani/PersianHoliday"
ARCHIVE_COMMIT = "b979ca266e9872c6db27afa4d017653ba82888d8"

MONTHS = (
    "فروردین",
    "اردیبهشت",
    "خرداد",
    "تیر",
    "اَمرداد",
    "شهریور",
    "مهر",
    "آبان",
    "آذر",
    "دی",
    "بهمن",
    "اسفند",
)
MONTH_ALIASES = {"مرداد": 5, **{name: index for index, name in enumerate(MONTHS, 1)}}
DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
EVENT_PATTERN = re.compile(
    rf"^(\d{{1,2}})\s+({'|'.join(map(re.escape, MONTH_ALIASES))})\s+(.+)$"
)


class TimeIrEventParser(HTMLParser):
    """Extract event-list rows and their holiday styling from Time.ir HTML."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.events: list[tuple[str, bool]] = []
        self._depth = 0
        self._text: list[str] | None = None
        self._holiday = False

    @staticmethod
    def _classes(attrs: list[tuple[str, str | None]]) -> list[str]:
        return dict(attrs).get("class", "").split()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        classes = self._classes(attrs)
        if self._text is None and tag == "div" and any(
            item.startswith("EventListItem_root__") for item in classes
        ):
            self._text = []
            self._depth = 1
            self._holiday = any("holiday" in item.lower() for item in classes)
            return
        if self._text is None:
            return
        if tag == "div":
            self._depth += 1
        if tag in {"span", "br"}:
            self._text.append(" ")
        if any("holiday" in item.lower() for item in classes):
            self._holiday = True

    def handle_endtag(self, tag: str) -> None:
        if self._text is None:
            return
        if tag == "span":
            self._text.append(" ")
        if tag != "div":
            return
        self._depth -= 1
        if self._depth == 0:
            text = " ".join("".join(self._text).split())
            if text:
                self.events.append((text, self._holiday))
            self._text = None
            self._holiday = False

    def handle_data(self, data: str) -> None:
        if self._text is not None:
            self._text.append(data)


def parse_year(source: Path, year: int) -> dict[str, list[str]]:
    parser = TimeIrEventParser()
    parser.feed(source.read_text(encoding="utf-8"))
    holidays: defaultdict[str, list[str]] = defaultdict(list)
    for raw_text, is_holiday in parser.events:
        if not is_holiday:
            continue
        text = raw_text.translate(DIGITS)
        match = EVENT_PATTERN.match(text)
        if not match:
            raise ValueError(f"Unrecognized Time.ir event in {source.name}: {raw_text!r}")
        day_text, month_name, description = match.groups()
        month = MONTH_ALIASES[month_name]
        day = int(day_text)
        jdatetime.date(year, month, day)
        date = f"{year:04d}-{month:02d}-{day:02d}"
        if description not in holidays[date]:
            holidays[date].append(description)
    if not 20 <= len(holidays) <= 35:
        raise ValueError(f"Unexpected holiday count for {year}: {len(holidays)}")
    return dict(sorted(holidays.items()))


def build(source_dir: Path) -> dict:
    years: dict[str, dict[str, list[str]]] = {}
    for year in range(FIRST_YEAR, LAST_YEAR + 1):
        source = source_dir / f"{year}.html"
        if not source.is_file():
            raise FileNotFoundError(f"Missing saved Time.ir page: {source}")
        years[str(year)] = parse_year(source, year)
    return {
        "source": {
            "name": "Time.ir",
            "url": SOURCE_URL,
            "archive": ARCHIVE_URL,
            "archive_commit": ARCHIVE_COMMIT,
        },
        "range": [FIRST_YEAR, LAST_YEAR],
        "years": years,
    }


def write_atomic(output: Path, payload: dict) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{output.name}.", dir=output.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        os.replace(temporary, output)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_dir", type=Path, help="Directory containing 1400.html through 1420.html")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    payload = build(args.source_dir)
    write_atomic(args.output, payload)
    holiday_dates = sum(len(items) for items in payload["years"].values())
    print(f"Wrote {holiday_dates} verified holiday dates to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
