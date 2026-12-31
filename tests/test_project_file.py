from __future__ import annotations

import json
import pathlib
import re

import pytest
from fastapi.testclient import TestClient

from api.main import app
from engine.project_file import SETTINGS, ProjectFileError, read_project

client = TestClient(app)


def project(**changes) -> dict:
    return {
        "format": "meridian-project", "format_version": 1, "saved_with": "1.7.6.3",
        "settings": {"project_name": "Test", "linear_unit": "ft", "coordinate_tolerance": "0.0001", "angle_arcsec": ""},
        "points": [
            {"id": "B", "northing": 100.123456789012, "easting": 0, "kind": "fixed", "std_dev": 0.01, "locked": True},
            {"id": "A", "elevation": 250.5, "elevation_kind": "fixed"},
        ],
        "observations": [
            {"id": "a1", "obs_type": "angle", "from_point": "A", "to_point": "B", "at_point": "C",
             "value": 90.000447, "std_dev": 3, "enabled": False, "note": "check"},
        ],
        "level_observations": [{"id": "L1", "from_point": "A", "to_point": "B", "value": -1.5}],
        **changes,
    }


def errors_from(data) -> list[str]:
    with pytest.raises(ProjectFileError) as exc:
        read_project(data if isinstance(data, str) else json.dumps(data))
    return exc.value.errors


def test_everything_typed_in_comes_back_in_the_same_order():
    got = read_project(json.dumps(project()))
    assert got["settings"] == project()["settings"]
    assert [p["id"] for p in got["points"]] == ["B", "A"]
    assert got["points"][0]["northing"] == 100.123456789012
    assert got["points"][0]["locked"] is True and got["points"][1]["locked"] is False
    assert got["points"][1]["northing"] is None and got["points"][1]["elevation_kind"] == "fixed"
    obs = got["observations"][0]
    assert (obs["enabled"], obs["note"], obs["at_point"], obs["value"]) == (False, "check", "C", 90.000447)
    assert got["level_observations"][0]["enabled"] is True


def test_unfinished_work_can_be_opened():
    got = read_project(json.dumps(project(
        points=[{"id": ""}], observations=[{"id": "d1", "obs_type": "distance", "value": None}], level_observations=[])))
    assert got["points"][0]["kind"] == "free"
    assert got["observations"][0]["from_point"] == "" and got["observations"][0]["value"] is None


@pytest.mark.parametrize("text", ["", "id,northing,easting\nA,1,2\n", "[]", "{}", '{"format": "other"}', "[" * 100_000])
def test_other_files_are_refused(text):
    assert "isn't a Meridian project file" in errors_from(text)[0]


@pytest.mark.parametrize("changes", [{"points": {}}, {"points": [1]}, {"settings": []}, {"format_version": "1"}])
def test_damaged_files_are_refused(changes):
    assert "damaged" in errors_from(project(**changes))[0]


def test_file_from_a_newer_version_is_refused():
    assert "newer version of Meridian" in errors_from(project(format_version=2))[0]


def test_every_wrong_value_is_named():
    data = project(points=[{"id": "A", "northing": "12"}, {"id": "B", "kind": "maybe"}],
                   observations=[{"id": "a1", "obs_type": "angle", "value": None}])
    data["settings"]["max_iterations"] = "lots"
    errors = errors_from(data)
    assert len(errors) == 4
    assert "Settings: max_iterations should be a number" in errors
    assert "Point 1 (A): northing should be a number" in errors
    assert "Point 2 (B): kind should be one of: free, fixed" in errors
    assert "2D observation 1 (a1): value is missing" in errors


@pytest.mark.parametrize("value", ["NaN", "Infinity", "1e999"])
def test_numbers_that_are_not_finite_are_refused(value):
    text = json.dumps(project()).replace("100.123456789012", value)
    assert "northing should be a number" in errors_from(text)[0]


def test_settings_match_the_ones_the_interface_saves():
    js = (pathlib.Path(__file__).parents[1] / "frontend" / "app.js").read_text(encoding="utf-8")
    block = re.search(r"const SETTING_INPUTS = \{(.*?)\};", js, re.S).group(1)
    assert set(re.findall(r"(\w+): \"", block)) == set(SETTINGS)


def test_api():
    assert client.post("/api/project/read", json={"text": json.dumps(project())}).json()["points"][0]["id"] == "B"
    resp = client.post("/api/project/read", json={"text": "nope"})
    assert resp.status_code == 422
    assert "isn't a Meridian project file" in resp.json()["detail"]["errors"][0]
