"""Writes examples/meridian_template.xlsx, the blank workbook behind the
Import screen's "Get blank Excel template" button.

Usage: python scripts/generate_template.py
"""

import pathlib
import sys

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from engine.io_csv import OBSERVATIONS_FIELDS, POINTS_FIELDS  # noqa: E402

LAST_ROW = 1000  # formatting and drop-down lists reach this far
WIDTHS = {"description": 26, "note": 26, "elevation_std_dev": 18, "value": 16}
# Text cells keep what was typed: Excel turns 10-12-30, or a point called 1-2, into a date.
TEXT_COLUMNS = {"id", "from_point", "to_point", "at_point", "value", "description", "note"}
CHOICES = {
    "kind": "fixed,free", "elevation_kind": "fixed,free", "std_dev_unit": "sec,deg",
    "obs_type": "distance,angle,azimuth,delta_z", "enabled": "true,false",
}
HEAD_FONT, HEAD_FILL = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="103049")

HOW_TO = [
    ("Meridian import template", None),
    ("Fill in the Points and Observations sheets, save, then choose this file under "
     "\"Excel workbook\" in Meridian. This sheet is not imported.", None),
    ("Use the same linear unit as your Meridian project. Nothing in the file is converted.", None),
    ("", None),
    ("Points", None),
    (None, POINTS_FIELDS),
    (None, ["CP1", 5000, 2000, 100, "control monument", "fixed", "", "fixed", ""]),
    (None, ["T1", 5085.2, 2041.7, "", "traverse point", "free", "", "", ""]),
    (None, ["BM2", "", "", "", "leveling only, no coordinates", "", "", "", ""]),
    ("kind: fixed = control, free = to be adjusted. std_dev is only for control that may move a little.", None),
    ("elevation_kind: set to fixed on each benchmark and give its elevation. Other leveled points can stay blank.",
     None),
    ("", None),
    ("Observations", None),
    (None, OBSERVATIONS_FIELDS),
    (None, ["D1", "distance", "CP1", "T1", "", "94.852", 0.005, "", "", ""]),
    (None, ["A1", "angle", "T1", "CP1", "T2", "163-59-30", 3, "sec", "", ""]),
    (None, ["Z1", "azimuth", "CP1", "T1", "", "026-04-48", 5, "sec", "", ""]),
    (None, ["L1", "delta_z", "CP1", "BM2", "", "1.234", 0.003, "", "height difference, To minus From", ""]),
    ("value: angles and azimuths as DDD-MM-SS or decimal degrees; distances and height differences as numbers.",
     None),
    ("angle: from_point is the station, to_point the backsight and at_point the foresight, turned clockwise.", None),
    ("std_dev: leave blank to use the project default. For angles it is in seconds unless std_dev_unit is deg.", None),
    ("enabled: false leaves the row out of the adjustment. Blank means true.", None),
]


def add_table(ws, fields):
    ws.append(fields)
    for col, name in enumerate(fields, start=1):
        letter = get_column_letter(col)
        head = ws.cell(1, col)
        head.font, head.fill = HEAD_FONT, HEAD_FILL
        ws.column_dimensions[letter].width = WIDTHS.get(name, 14)
        if name in TEXT_COLUMNS:
            for row in range(2, LAST_ROW + 1):
                ws.cell(row, col).number_format = "@"
        if name in CHOICES:
            rule = DataValidation(type="list", formula1=f'"{CHOICES[name]}"', allow_blank=True)
            rule.add(f"{letter}2:{letter}{LAST_ROW}")
            ws.add_data_validation(rule)
    ws.freeze_panes = "A2"


def add_how_to(ws):
    for number, (text, cells) in enumerate(HOW_TO, start=1):
        if cells is None:
            cell = ws.cell(number, 1, text or None)
            if text in ("Points", "Observations"):
                cell.font = Font(bold=True, size=13)
            elif number == 1:
                cell.font = Font(bold=True, size=16)
            continue
        is_head = cells in (POINTS_FIELDS, OBSERVATIONS_FIELDS)
        for col, value in enumerate(cells, start=1):
            cell = ws.cell(number, col, value if value != "" else None)
            cell.alignment = Alignment(horizontal="left")
            if is_head:
                cell.font, cell.fill = HEAD_FONT, HEAD_FILL
    for col in range(1, len(OBSERVATIONS_FIELDS) + 1):
        ws.column_dimensions[get_column_letter(col)].width = 17


def main():
    wb = Workbook()
    points = wb.active
    points.title = "Points"
    add_table(points, POINTS_FIELDS)
    add_table(wb.create_sheet("Observations"), OBSERVATIONS_FIELDS)
    add_how_to(wb.create_sheet("How to"))
    wb.save(ROOT / "examples" / "meridian_template.xlsx")


if __name__ == "__main__":
    main()
