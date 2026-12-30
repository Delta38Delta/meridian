"""Excel import: a workbook must behave exactly like the same data in CSV files."""

from __future__ import annotations

import base64
import datetime
import io
import zipfile

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook

from api.main import TEMPLATE_PATH, app
from engine.io_csv import OBSERVATIONS_FIELDS, POINTS_FIELDS, NetworkValidationError, parse_observations_csv
from engine.io_xlsx import read_workbook

client = TestClient(app)

LEVEL_POINTS = [
    ["id", "northing", "easting", "elevation", "elevation_kind"],
    ["A", None, None, 100, "fixed"], ["B"], ["C"], ["D"],
]
LEVEL_ROWS = [
    ["id", "obs_type", "from_point", "to_point", "value", "std_dev"],
    ["AB", "delta_z", "A", "B", 10.509, 0.006], ["BC", "delta_z", "B", "C", 5.36, 0.004],
    ["CD", "delta_z", "C", "D", -8.523, 0.005], ["DA", "delta_z", "D", "A", -7.348, 0.003],
    ["BD", "delta_z", "B", "D", -3.167, 0.004], ["AC", "delta_z", "A", "C", 15.961, 0.008],
]


def book(**sheets) -> bytes:
    wb = Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(name)
        for row in rows:
            ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def post(data: bytes, **extra):
    return client.post("/api/network/import", json={"workbook_base64": base64.b64encode(data).decode(), **extra})


def errors_of(data: bytes) -> list[str]:
    resp = post(data)
    assert resp.status_code == 422, resp.json()
    return resp.json()["detail"]["errors"]


def as_csv(rows) -> str:
    return "\n".join(",".join("" if v is None else str(v) for v in row) for row in rows)


def test_workbook_imports_exactly_like_the_same_csvs():
    from_book = post(book(Points=LEVEL_POINTS, Observations=LEVEL_ROWS)).json()
    from_csv = client.post("/api/network/import", json={
        "points_csv": as_csv(LEVEL_POINTS), "observations_csv": as_csv(LEVEL_ROWS),
    }).json()
    assert from_book == from_csv
    assert len(from_book["new_points"]) == 4
    assert [o["value"] for o in from_book["new_level_observations"]] == [10.509, 5.36, -8.523, -7.348, -3.167, 15.961]


def test_numeric_ids_match_between_sheets_however_excel_stored_them():
    body = post(book(
        Points=[["id", "northing", "easting"], [101, 0, 0], ["102", 0.5, 100]],
        Observations=[["id", "obs_type", "from_point", "to_point", "value"], [1, "distance", "101", 102.0, 100.001]],
    )).json()
    assert [p["id"] for p in body["new_points"]] == ["101", "102"]
    assert (body["new_observations"][0]["from_point"], body["new_observations"][0]["to_point"]) == ("101", "102")


def test_angles_accept_ddd_mm_ss_in_csv_and_excel():
    rows = [
        ["id", "obs_type", "from_point", "to_point", "at_point", "value"],
        ["a", "angle", "P", "A", "B", "163-59-30"], ["z", "azimuth", "P", "A", None, 26.08],
    ]
    expected = [pytest.approx(163 + 59 / 60 + 30 / 3600), 26.08]
    assert [o.value for o in parse_observations_csv(as_csv(rows))[0]] == expected
    points = [["id", "northing", "easting"], ["P", 0, 0], ["A", 1, 1], ["B", 2, 5]]
    body = post(book(Points=points, Observations=rows)).json()
    assert [o["value"] for o in body["new_observations"]] == expected


@pytest.mark.parametrize("obs_type, value, problem", [
    ("angle", "163-75-30", "not an angle"), ("angle", "abc", "not an angle"),
    ("angle", None, "not an angle"), ("distance", "10-20-30", "not a number"),
])
def test_bad_values_are_rejected(obs_type, value, problem):
    rows = [["id", "obs_type", "from_point", "to_point", "at_point", "value"], ["x", obs_type, "P", "A", "B", value]]
    with pytest.raises(NetworkValidationError, match=problem):
        parse_observations_csv(as_csv(rows))


@pytest.mark.parametrize("value", [
    datetime.datetime(2030, 10, 12), datetime.time(10, 12, 30), datetime.timedelta(hours=163, minutes=59),
])
def test_entry_excel_turned_into_a_date_is_an_error_not_a_guess(value):
    rows = [["id", "obs_type", "from_point", "to_point", "at_point", "value"], ["a", "angle", "P", "A", "B", value]]
    errors = errors_of(book(Points=[["id", "northing", "easting"], ["P", 0, 0]], Observations=rows))
    assert len(errors) == 1
    assert errors[0].startswith("Observations sheet cell F2 (value) holds a date or time")


def test_a_date_in_a_note_is_fine():
    rows = [[*LEVEL_ROWS[0], "note"], [*LEVEL_ROWS[1], datetime.datetime(2026, 12, 30)]]
    assert post(book(Points=LEVEL_POINTS, Observations=rows)).status_code == 200


def with_saved_result(data: bytes, xml: str) -> bytes:
    """openpyxl writes formulas without a result; put in what Excel would have saved."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as src, zipfile.ZipFile(out, "w") as dst:
        for name in src.namelist():
            text = src.read(name)
            if name.startswith("xl/worksheets/sheet"):
                changed = text.replace(b"<v />", xml.encode()).replace(b"<v/>", xml.encode()).replace(b"<v></v>", xml.encode())
                assert changed != text or b"<f>" not in text
                text = changed
            dst.writestr(name, text)
    return out.getvalue()


def test_formulas_use_the_saved_result_and_are_refused_without_one():
    rows = [LEVEL_ROWS[0], ["AB", "delta_z", "A", "B", "=1.234+5", 0.006]]
    unsaved = book(Points=LEVEL_POINTS, Observations=rows)
    assert "cell E2 (value) has a formula with no saved result" in errors_of(unsaved)[0]
    body = post(with_saved_result(unsaved, "<v>6.234</v>")).json()
    assert body["new_level_observations"][0]["value"] == 6.234


def test_formula_saved_as_empty_text_counts_as_blank():
    rows = [LEVEL_ROWS[0], ["AB", "delta_z", "A", "B", 6.234, '=IF(1,"","x")'], [None] * 5 + ['=IF(1,"","x")']]
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(book(Points=LEVEL_POINTS, Observations=rows))) as src, zipfile.ZipFile(out, "w") as dst:
        for name in src.namelist():
            text = src.read(name)
            if name == "xl/worksheets/sheet2.xml":
                for ref in (b'<c r="F2"', b'<c r="F3"'):
                    assert text.count(ref) == 1
                    text = text.replace(ref, ref + b' t="str"')
            dst.writestr(name, text)
    body = post(out.getvalue()).json()
    assert [o["std_dev"] for o in body["new_level_observations"]] == [None]


def test_error_cells_are_refused():
    rows = [LEVEL_ROWS[0], ["AB", "delta_z", "A", "B", "#DIV/0!", 0.006]]
    assert errors_of(book(Points=LEVEL_POINTS, Observations=rows)) == [
        "Observations sheet cell E2 (value) shows the error #DIV/0!."
    ]


def test_errors_name_the_sheet_and_its_real_row():
    # Blank row 3 and a leveling row above it: the bad row is still reported as row 5.
    rows = [LEVEL_ROWS[0], LEVEL_ROWS[1], [], LEVEL_ROWS[2], ["d1", "distance", "A", "B", "x", 0.01]]
    assert errors_of(book(Points=LEVEL_POINTS, Observations=rows)) == [
        "Observations sheet row 5 (d1): value is not a number"
    ]
    rows = [LEVEL_ROWS[0], LEVEL_ROWS[1], [], ["BC", "delta_z", "B", "C", "x", 0.01]]
    assert errors_of(book(Points=LEVEL_POINTS, Observations=rows)) == [
        "Observations sheet row 4 (BC): value is not a number"
    ]


def test_mixed_csv_reports_the_real_line():
    resp = client.post("/api/network/import", json={
        "points_csv": as_csv(LEVEL_POINTS),
        "observations_csv": as_csv([*LEVEL_ROWS, ["d1", "distance", "A", "B", "x", 0.01]]),
    })
    assert resp.json()["detail"]["errors"] == ["observations.csv line 8 (d1): value is not a number"]


def test_one_unnamed_points_sheet_and_other_sheets():
    data = book(Sheet1=[["ID", "Northing", "Easting", "Descrip"], [1, 10.5, 20.25, "hub"]], Notes=[["call the office"]])
    body = post(data).json()
    assert [(p["id"], p["northing"], p["easting"], p["description"]) for p in body["new_points"]] == [("1", 10.5, 20.25, "hub")]
    assert body["ignored_sheets"] == ["Notes"]


def test_unclear_or_empty_workbooks_say_what_is_wrong():
    points = [["id", "northing", "easting"], ["A", 0, 0]]
    assert "More than one sheet looks like points: Day 1, Day 2" in errors_of(book(**{"Day 1": points, "Day 2": points}))[0]
    assert "No Points or Observations sheet found. The sheets in this file are: Stuff." in errors_of(book(Stuff=[["x"]]))[0]
    assert "can't be read as an Excel workbook" in errors_of(b"\xd0\xcf\x11\xe0 old xls")[0]
    assert "missing required column(s): ['easting']" in errors_of(book(Points=[["id", "northing"], ["A", 1]]))[0]
    resp = post(book(Points=points), points_csv="id,northing,easting\nB,1,1\n")
    assert resp.json()["detail"]["errors"] == ["Import either an Excel workbook or CSV files, not both at once."]


def test_blank_template_has_every_column_and_can_be_filled_in():
    resp = client.get("/api/template")
    assert resp.status_code == 200 and resp.content == TEMPLATE_PATH.read_bytes()
    assert errors_of(resp.content) == ["Nothing to import: the sheets have headings but no rows."]

    wb = load_workbook(io.BytesIO(resp.content))
    assert [c.value for c in wb["Points"][1]] == POINTS_FIELDS
    assert [c.value for c in wb["Observations"][1]] == OBSERVATIONS_FIELDS
    # Copy the "How to" sheet's own examples in, as text where the template is text.
    how_to = [[c.value for c in row] for row in wb["How to"].iter_rows()]
    for name, heading, count in (("Points", POINTS_FIELDS, 3), ("Observations", OBSERVATIONS_FIELDS, 4)):
        start = next(i for i, row in enumerate(how_to) if row[: len(heading)] == heading)
        for r, row in enumerate(how_to[start + 1 : start + 1 + count], start=2):
            for c, value in enumerate(row, start=1):
                wb[name].cell(r, c).value = value
    wb["Points"].append(["T2", 5100, 2100])  # append() writes after the formatted rows: gaps are fine
    buf = io.BytesIO()
    wb.save(buf)
    body = post(buf.getvalue()).json()
    assert [p["id"] for p in body["new_points"]] == ["CP1", "T1", "BM2", "T2"]
    assert len(body["new_observations"]) == 3 and len(body["new_level_observations"]) == 1
    assert body["ignored_sheets"] == ["How to"]
