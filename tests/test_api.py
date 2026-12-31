from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from api.main import app

client = TestClient(app)


def test_health():
    assert client.get("/api/health").json() == {"status": "ok"}


def test_example_round_trips_through_import_and_adjust():
    example = client.get("/api/example").json()
    imported = client.post(
        "/api/network/import",
        json={"points_csv": example["points_csv"], "observations_csv": example["observations_csv"]},
    )
    assert imported.status_code == 200
    imported_body = imported.json()
    assert len(imported_body["new_points"]) == 5
    assert len(imported_body["new_observations"]) == 18
    net = {"points": imported_body["new_points"], "observations": imported_body["new_observations"]}

    resp = client.post("/api/adjust", json={"network": net})
    assert resp.status_code == 200
    body = resp.json()
    assert body["result"]["status"] == "converged"
    assert body["result"]["is_valid"] is True
    flagged_ids = [
        o["id"] for o in body["result"]["observations"]
        if o["standardized_residual"] and o["standardized_residual"]["flagged"]
    ]
    assert flagged_ids == ["d_DA_blunder"]
    assert "Survey Network Adjustment Report" in body["report"]
    chi = body["result"]["chi_square_test"]
    assert chi["statistic"] > chi["upper_critical"]

    # The blunder is the only thing wrong with the sample: untick it and it passes.
    for o in net["observations"]:
        o["enabled"] = o["id"] != "d_DA_blunder"
    clean = client.post("/api/adjust", json={"network": net}).json()["result"]
    assert clean["chi_square_test"]["passed"] is True


def test_invalid_csv_returns_422_with_errors():
    resp = client.post(
        "/api/network/import",
        json={"points_csv": "id,easting,northing,kind,description\nA,0,0,weird,\n", "observations_csv": "id,obs_type,from_point,to_point,at_point,value,std_dev,std_dev_unit,note\n"},
    )
    assert resp.status_code == 422
    assert resp.json()["detail"]["errors"]


def test_pnezd_points_csv_with_elevation_imports_and_adjusts():
    points_csv = (
        "id,northing,easting,elevation,description,kind\n"
        "A,0,0,315.2,control monument,fixed\n"
        "B,0,100,312.8,control monument,fixed\n"
        "P,20,35,320.0,traverse point,free\n"
    )
    observations_csv = (
        "id,obs_type,from_point,to_point,at_point,value,std_dev,std_dev_unit,note\n"
        "d_AP,distance,A,P,,50.0,0.01,,\n"
        "d_BP,distance,B,P,,67.0820393249937,0.01,,\n"
    )
    imported = client.post(
        "/api/network/import",
        json={"points_csv": points_csv, "observations_csv": observations_csv},
    )
    assert imported.status_code == 200
    imported_body = imported.json()
    by_id = {p["id"]: p for p in imported_body["new_points"]}
    assert by_id["A"]["northing"] == 0
    assert by_id["A"]["easting"] == 0
    assert by_id["A"]["elevation"] == 315.2
    assert by_id["P"]["elevation"] == 320.0
    net = {"points": imported_body["new_points"], "observations": imported_body["new_observations"]}

    resp = client.post("/api/adjust", json={"network": net})
    assert resp.status_code == 200
    body = resp.json()
    assert body["result"]["status"] == "converged"
    p = body["result"]["points"]["P"]
    assert p["easting"] == pytest.approx(40.0, abs=1e-6)
    assert p["northing"] == pytest.approx(30.0, abs=1e-6)


def test_adjust_insufficient_observations_reported_not_crashed():
    net = {
        "points": [
            {"id": "A", "easting": 0, "northing": 0, "kind": "fixed"},
            {"id": "P", "easting": 10, "northing": 10, "kind": "free"},
        ],
        "observations": [
            {"id": "d1", "obs_type": "distance", "from_point": "A", "to_point": "P", "value": 14.14, "std_dev": 0.01},
        ],
    }
    resp = client.post("/api/adjust", json={"network": net})
    assert resp.status_code == 200
    body = resp.json()
    assert body["result"]["status"] == "insufficient_observations"
    assert body["result"]["is_valid"] is False


def test_adjust_uses_project_default_std_dev_when_observation_blank():
    net = {
        "points": [
            {"id": "A", "easting": 0, "northing": 0, "kind": "fixed"},
            {"id": "B", "easting": 1000, "northing": 0, "kind": "fixed"},
            {"id": "P", "easting": 500, "northing": 300, "kind": "free"},
        ],
        "observations": [
            {"id": "d1", "obs_type": "distance", "from_point": "A", "to_point": "P", "value": 583.1},
            {"id": "d2", "obs_type": "distance", "from_point": "B", "to_point": "P", "value": 583.1},
        ],
    }
    resp = client.post(
        "/api/adjust",
        json={
            "network": net,
            "project": {"default_distance_std_dev_constant": 0.01, "name": "Test Project"},
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["result"]["status"] == "converged"
    assert "Project: Test Project" in body["report"]


def test_adjust_reports_missing_std_dev_with_no_project_default():
    net = {
        "points": [
            {"id": "A", "easting": 0, "northing": 0, "kind": "fixed"},
            {"id": "B", "easting": 1000, "northing": 0, "kind": "fixed"},
            {"id": "P", "easting": 500, "northing": 300, "kind": "free"},
        ],
        "observations": [
            {"id": "d1", "obs_type": "distance", "from_point": "A", "to_point": "P", "value": 583.1},
            {"id": "d2", "obs_type": "distance", "from_point": "B", "to_point": "P", "value": 583.1},
        ],
    }
    resp = client.post("/api/adjust", json={"network": net})
    assert resp.status_code == 200
    body = resp.json()
    assert body["result"]["status"] == "missing_std_dev"
    assert body["result"]["is_valid"] is False


def test_points_only_csv_then_observations_added_separately_then_adjusted():
    # The real-world workflow this import endpoint exists for: a plain
    # coordinate file (PNEZD, no measurements in it) imported on its own,
    # then the actual field observations added in a second import, then an
    # adjustment run against the combined result.
    points_csv = (
        "id,northing,easting,elevation,description,kind\n"
        "A,0,0,,control monument,fixed\n"
        "B,0,100,,control monument,fixed\n"
        "P,20,35,,traverse point,free\n"
    )
    points_only = client.post("/api/network/import", json={"points_csv": points_csv})
    assert points_only.status_code == 200
    points_body = points_only.json()
    assert {p["id"] for p in points_body["new_points"]} == {"A", "B", "P"}
    assert points_body["new_observations"] == []

    observations_csv = (
        "id,obs_type,from_point,to_point,at_point,value,std_dev,std_dev_unit,note\n"
        "d_AP,distance,A,P,,50.0,0.01,,\n"
        "d_BP,distance,B,P,,67.0820393249937,0.01,,\n"
    )
    obs_only = client.post(
        "/api/network/import",
        json={"existing_points": points_body["new_points"], "observations_csv": observations_csv},
    )
    assert obs_only.status_code == 200
    obs_body = obs_only.json()
    assert {o["id"] for o in obs_body["new_observations"]} == {"d_AP", "d_BP"}

    net = {"points": points_body["new_points"], "observations": obs_body["new_observations"]}
    resp = client.post("/api/adjust", json={"network": net})
    assert resp.status_code == 200
    assert resp.json()["result"]["status"] == "converged"


def test_import_rejects_when_neither_csv_given():
    resp = client.post("/api/network/import", json={})
    assert resp.status_code == 422
    assert resp.json()["detail"]["errors"]


def test_point_validation_error_is_a_clean_422_not_a_500():
    # Point(std_dev=1.0, kind="free") raises ValueError from the engine's
    # own __post_init__ -- this must surface as a 422 with the message, not
    # an unhandled 500.
    net = {
        "points": [{"id": "A", "easting": 0, "northing": 0, "kind": "free", "std_dev": 1.0}],
        "observations": [],
    }
    resp = client.post("/api/adjust", json={"network": net})
    assert resp.status_code == 422
    assert "std_dev is only meaningful" in resp.json()["detail"]["errors"][0]


def test_level_adjust_end_to_end():
    net = {
        "points": [
            {"id": "A", "easting": 0, "northing": 0, "elevation": 100.0, "elevation_kind": "fixed"},
            {"id": "B", "easting": 0, "northing": 0, "elevation": 106.0, "elevation_kind": "fixed"},
            {"id": "P", "easting": 0, "northing": 0, "elevation_kind": "free"},
        ],
        "observations": [
            {"id": "d_AP", "from_point": "A", "to_point": "P", "value": 2.01, "std_dev": 0.01},
            {"id": "d_PB", "from_point": "P", "to_point": "B", "value": 3.98, "std_dev": 0.01},
        ],
    }
    resp = client.post("/api/level_adjust", json={"network": net})
    assert resp.status_code == 200
    body = resp.json()
    assert body["result"]["status"] == "converged"
    assert body["result"]["points"]["P"]["elevation"] == pytest.approx(102.015, abs=1e-9)
    assert "Leveling Network Adjustment Report" in body["report"]


def test_level_network_import_then_adjust():
    points = [
        {"id": "A", "easting": 0, "northing": 0, "elevation": 100.0, "elevation_kind": "fixed"},
        {"id": "P", "easting": 0, "northing": 0, "elevation_kind": "free"},
    ]
    level_obs_csv = "id,from_point,to_point,value,std_dev\nd1,A,P,2.0,0.01\n"
    resp = client.post(
        "/api/level_network/import",
        json={"existing_points": points, "level_observations_csv": level_obs_csv},
    )
    assert resp.status_code == 200
    new_obs = resp.json()["new_level_observations"]
    assert {o["id"] for o in new_obs} == {"d1"}

    adjust_resp = client.post(
        "/api/level_adjust", json={"network": {"points": points, "observations": new_obs}}
    )
    assert adjust_resp.status_code == 200
    result = adjust_resp.json()["result"]
    assert result["status"] == "converged"  # 1 observation for 1 unknown -> dof 0, sufficient
    assert result["points"]["P"]["elevation"] == pytest.approx(102.0, abs=1e-9)


def test_level_network_import_accepts_point_without_elevation_kind():
    points = [
        {"id": "A", "easting": 0, "northing": 0, "elevation": 100.0, "elevation_kind": "fixed"},
        {"id": "P", "easting": 0, "northing": 0},  # no elevation_kind
    ]
    level_obs_csv = "id,from_point,to_point,value,std_dev\nd1,A,P,2.0,0.01\n"
    resp = client.post(
        "/api/level_network/import",
        json={"existing_points": points, "level_observations_csv": level_obs_csv},
    )
    assert resp.status_code == 200
    assert [o["id"] for o in resp.json()["new_level_observations"]] == ["d1"]


def _settings_section(report):
    return report.split("-- Project settings --\n")[1].split("\n\n")[0]


def test_report_lists_the_settings_the_run_used():
    body = {
        "network": {
            "points": [
                {"id": "A", "easting": 0, "northing": 0, "kind": "fixed"},
                {"id": "P", "easting": 100, "northing": 0, "kind": "free"},
            ],
            "observations": [
                {"id": "d", "obs_type": "distance", "from_point": "A", "to_point": "P", "value": 100.0},
                {"id": "az", "obs_type": "azimuth", "from_point": "A", "to_point": "P", "value": 90.0},
            ],
        },
        "options": {"coord_tol": 0.00001, "max_iterations": 15, "confidence_level": 0.99, "chi_square_significance": 0.90},
        "project": {
            "name": "Test", "linear_unit": "ft", "default_distance_std_dev_constant": 0.01,
            "default_distance_std_dev_ppm": 5, "default_angle_std_dev_arcsec": 3, "default_azimuth_std_dev_arcsec": 4,
        },
    }
    lines = _settings_section(client.post("/api/adjust", json=body).json()["report"]).splitlines()
    for expected in (
        "Project: Test", "Linear unit: feet (ft)", "Angles: DDD-MM-SS", "Confidence level (error ellipses): 99%",
        "Chi-square significance: 90%", "Coordinate tolerance: 0.00001 ft", "Max iterations: 15",
        "  Direction std dev, single-face: not set", "  Centering/setup error: not set",
        "  Distance constant: 0.01 ft", "  Distance PPM: 5", "  Angle: 3 arcsec", "  Azimuth: 4 arcsec",
    ):
        assert expected in lines

    # The instrument's direction std dev takes over from the flat angle and azimuth defaults.
    body["project"].update(instrument_direction_std_dev_arcsec=2, instrument_centering_std_dev=0.003)
    lines = _settings_section(client.post("/api/adjust", json=body).json()["report"]).splitlines()
    assert "  Angle: 2.82843 arcsec (from the direction std dev)" in lines
    assert "  Azimuth: 2 arcsec (from the direction std dev)" in lines
    assert "  Centering/setup error: 0.003 ft" in lines


def test_leveling_uses_and_reports_the_chosen_chi_square_significance():
    body = {
        "network": {
            "points": [{"id": "A", "elevation": 1, "elevation_kind": "fixed"}, {"id": "B"}],
            "observations": [
                {"id": "L1", "from_point": "A", "to_point": "B", "value": 1.0},
                {"id": "L2", "from_point": "A", "to_point": "B", "value": 1.004},
            ],
        },
        "options": {"chi_square_significance": 0.90},
        "project": {"name": "Test", "default_level_std_dev": 0.002},
    }
    out = client.post("/api/level_adjust", json=body).json()
    assert out["result"]["chi_square_test"]["alpha"] == pytest.approx(0.10)
    section = _settings_section(out["report"])
    assert "Chi-square significance: 90%" in section
    assert 'Default std dev, used where a row says "(default)": 0.002 m' in section


def test_report_lists_angles_in_at_from_to_order():
    body = {
        "network": {
            "points": [
                {"id": "STN", "easting": 0, "northing": 0, "kind": "fixed"},
                {"id": "BS", "easting": 0, "northing": 100, "kind": "fixed"},
                {"id": "FS", "easting": 100, "northing": 0, "kind": "free"},
            ],
            "observations": [
                {"id": "a1", "obs_type": "angle", "from_point": "STN", "to_point": "BS", "at_point": "FS",
                 "value": 90.0, "std_dev": 3},
                {"id": "d1", "obs_type": "distance", "from_point": "STN", "to_point": "FS", "value": 100.0,
                 "std_dev": 0.01},
            ],
        },
    }
    report = client.post("/api/adjust", json=body).json()["report"]
    rows = report.split("-- Input observations --\n")[1].splitlines()[:3]
    at, from_, to = (rows[0].index(f" {name} ") + 1 for name in ("at", "from", "to"))
    assert [rows[1][c:c + 8].strip() for c in (at, from_, to)] == ["STN", "BS", "FS"]
    assert [rows[2][c:c + 8].strip() for c in (at, from_, to)] == ["", "STN", "FS"]
