"""Excel (.xlsx) import: one workbook holding a Points and an Observations sheet.

This only turns the two sheets into the same CSV text engine/io_csv.py
already reads, so a workbook goes through exactly the same checks as a pair
of CSV files. What it adds is refusing cells whose content is not what the
person sees or typed:

* a date or time -- Excel silently turns an entry like 10-12-30 into a date;
* an error value such as #DIV/0!;
* a formula with no saved result (only saved results are read; nothing is
  recalculated here).
"""

from __future__ import annotations

import csv
import datetime
import io
from dataclasses import dataclass, field

from openpyxl import load_workbook

from .io_csv import OBSERVATIONS_FIELDS, POINTS_FIELDS, ROW_NUMBER_COLUMN, NetworkValidationError

_POINTS, _OBSERVATIONS = "Points", "Observations"
_FREE_TEXT = {"description", "descrip", "desc", "note"}
_KNOWN = {*POINTS_FIELDS, *OBSERVATIONS_FIELDS, *_FREE_TEXT}
# How a sheet with another name (a data collector's "Sheet1") is recognized.
_RECOGNIZED_BY = {
    _POINTS: {"id", "northing", "easting"},
    _OBSERVATIONS: {"id", "from_point", "to_point", "value"},
}


@dataclass
class WorkbookCsv:
    points_csv: str = ""
    observations_csv: str = ""
    points_sheet: str = _POINTS
    observations_sheet: str = _OBSERVATIONS
    ignored_sheets: list[str] = field(default_factory=list)

    def in_sheet_terms(self, errors: list[str]) -> list[str]:
        """The importer's messages, naming sheets and rows instead of CSV files and lines."""
        out = []
        for e in errors:
            for name, sheet in (
                ("points.csv", self.points_sheet),
                ("level_observations.csv", self.observations_sheet),
                ("observations.csv", self.observations_sheet),
            ):
                if e.startswith(name):
                    e = f"{sheet} sheet" + e[len(name):].replace(" line ", " row ", 1)
                    break
            out.append(e)
        return out


def read_workbook(data: bytes) -> WorkbookCsv:
    try:
        values = load_workbook(io.BytesIO(data), data_only=True)
        formulas = load_workbook(io.BytesIO(data), data_only=False)
    except Exception as exc:  # openpyxl raises many types for a file that is not a workbook
        raise NetworkValidationError([
            "This file can't be read as an Excel workbook. Only .xlsx works: open an older .xls or a "
            "password-protected file in Excel and save it as an unprotected .xlsx."
        ]) from exc

    headings = {ws.title: _headings(ws)[1] for ws in values.worksheets}
    chosen: dict[str, str] = {}
    for kind in (_POINTS, _OBSERVATIONS):
        matches = [t for t in headings if t.strip().lower() == kind.lower()]
        if not matches:
            matches = [
                t for t, h in headings.items()
                if _RECOGNIZED_BY[kind] <= set(h) and t.strip().lower() not in ("points", "observations")
            ]
        if len(matches) > 1:
            raise NetworkValidationError([
                f"More than one sheet looks like {kind.lower()}: {', '.join(matches)}. "
                f"Name the one to import \"{kind}\"."
            ])
        if matches:
            chosen[kind] = matches[0]
    if not chosen:
        raise NetworkValidationError([
            f"No Points or Observations sheet found. The sheets in this file are: {', '.join(headings)}."
        ])

    errors: list[str] = []
    text = {
        kind: _sheet_to_csv(values[title], formulas[title], errors) for kind, title in chosen.items()
    }
    if errors:
        raise NetworkValidationError(errors)
    if not any(text.values()):
        raise NetworkValidationError(["Nothing to import: the sheets have headings but no rows."])
    return WorkbookCsv(
        points_csv=text.get(_POINTS, ""),
        observations_csv=text.get(_OBSERVATIONS, ""),
        points_sheet=chosen.get(_POINTS, _POINTS),
        observations_sheet=chosen.get(_OBSERVATIONS, _OBSERVATIONS),
        ignored_sheets=[t for t in headings if t not in chosen.values()],
    )


def _is_blank(value) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _is_unsaved(cell, formula_cell) -> bool:
    """A formula Excel has not calculated. One whose saved result is "" has data type "str"."""
    return cell.value is None and formula_cell.data_type == "f" and cell.data_type != "str"


def _headings(ws) -> tuple[int, list[str]]:
    """Row number and lower-case headings of the first row that isn't blank."""
    for number, row in enumerate(ws.iter_rows(values_only=True), start=1):
        if not all(_is_blank(v) for v in row):
            return number, [str(v).strip().lower() if v is not None else "" for v in row]
    return 0, []


def _sheet_to_csv(ws, ws_formulas, errors: list[str]) -> str:
    """CSV text for one sheet, or "" if it has no data rows."""
    header_row, headings = _headings(ws)
    columns = [(i, h) for i, h in enumerate(headings) if h in _KNOWN]
    rows = []
    for cells, formula_cells in zip(
        ws.iter_rows(min_row=header_row + 1), ws_formulas.iter_rows(min_row=header_row + 1)
    ):
        if all(_is_blank(c.value) and not _is_unsaved(c, f) for c, f in zip(cells, formula_cells)):
            continue
        out = [str(cells[0].row)]
        for i, heading in columns:
            cell = cells[i]
            problem = None
            if _is_unsaved(cell, formula_cells[i]):
                problem = "has a formula with no saved result. Open the file in Excel, save it, and import again"
            elif cell.data_type == "e":
                problem = f"shows the error {cell.value}"
            elif heading not in _FREE_TEXT and isinstance(
                cell.value, (datetime.date, datetime.time, datetime.timedelta)
            ):
                problem = (
                    "holds a date or time, which Excel makes from entries like 10-12-30. "
                    "Set the cell's format to Text and type it again"
                )
            if problem:
                errors.append(f"{ws.title} sheet cell {cell.coordinate} ({heading}) {problem}.")
            out.append(_text(cell.value))
        rows.append(out)
    if not rows:
        return ""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([ROW_NUMBER_COLUMN, *(h for _, h in columns)])
    writer.writerows(rows)
    return buf.getvalue()


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer() and abs(value) < 1e15:
        return str(int(value))  # point 101 must not become "101.0"
    return str(value)
