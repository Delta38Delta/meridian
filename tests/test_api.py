from __future__ import annotations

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
    net = imported.json()
    assert len(net["points"]) == 5
    assert len(net["observations"]) == 18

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


def test_invalid_csv_returns_422_with_errors():
    resp = client.post(
        "/api/network/import",
        json={"points_csv": "id,easting,northing,kind,description\nA,0,0,weird,\n", "observations_csv": "id,obs_type,from_point,to_point,at_point,value,std_dev,std_dev_unit,note\n"},
    )
    assert resp.status_code == 422
    assert resp.json()["detail"]["errors"]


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
