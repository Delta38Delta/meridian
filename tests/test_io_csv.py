from __future__ import annotations

import pytest

from engine.io_csv import (
    NetworkValidationError,
    build_network,
    parse_observations_csv,
    parse_points_csv,
)

POINTS_CSV = """id,easting,northing,kind,description
A,0,0,fixed,control monument
B,100,0,fixed,control monument
P,40,30,free,traverse point
"""

OBS_CSV = """id,obs_type,from_point,to_point,at_point,value,std_dev,std_dev_unit,note
d1,distance,A,P,,50.0,0.01,,
a1,azimuth,A,P,,36.87,2,sec,
"""


def test_valid_csv_round_trip():
    points, _ = parse_points_csv(POINTS_CSV)
    obs, _ = parse_observations_csv(OBS_CSV)
    net = build_network(points, obs)
    assert set(net.points) == {"A", "B", "P"}
    assert len(net.observations) == 2


def test_duplicate_point_id_rejected():
    bad = POINTS_CSV + "A,1,1,free,duplicate\n"
    with pytest.raises(NetworkValidationError):
        parse_points_csv(bad)


def test_bad_kind_rejected():
    bad = "id,easting,northing,kind,description\nA,0,0,weird,\n"
    with pytest.raises(NetworkValidationError):
        parse_points_csv(bad)


def test_missing_required_column_rejected():
    with pytest.raises(NetworkValidationError):
        parse_points_csv("id,easting\nA,0\n")


def test_non_positive_std_dev_rejected():
    bad = "id,obs_type,from_point,to_point,at_point,value,std_dev,std_dev_unit,note\n" \
          "d1,distance,A,P,,50.0,0,,\n"
    with pytest.raises(NetworkValidationError):
        parse_observations_csv(bad)


def test_network_without_fixed_point_rejected():
    points, _ = parse_points_csv("id,easting,northing,kind,description\nA,0,0,free,\nP,1,1,free,\n")
    obs, _ = parse_observations_csv(
        "id,obs_type,from_point,to_point,at_point,value,std_dev,std_dev_unit,note\n"
        "d1,distance,A,P,,1.41421,0.01,,\n"
    )
    with pytest.raises(NetworkValidationError):
        build_network(points, obs)


def test_angle_without_at_point_rejected():
    bad = "id,obs_type,from_point,to_point,at_point,value,std_dev,std_dev_unit,note\n" \
          "g1,angle,A,B,,90,2,sec,\n"
    with pytest.raises(NetworkValidationError):
        parse_observations_csv(bad)


def test_enabled_column_defaults_true_when_absent():
    # OBS_CSV above has no "enabled" column at all.
    obs, _ = parse_observations_csv(OBS_CSV)
    assert all(o.enabled for o in obs)


def test_enabled_column_parses_true_false_and_blank():
    csv_text = (
        "id,obs_type,from_point,to_point,at_point,value,std_dev,std_dev_unit,note,enabled\n"
        "d1,distance,A,P,,50.0,0.01,,,true\n"
        "d2,distance,A,P,,50.0,0.01,,,false\n"
        "d3,distance,A,P,,50.0,0.01,,,\n"
    )
    obs, _ = parse_observations_csv(csv_text)
    by_id = {o.id: o for o in obs}
    assert by_id["d1"].enabled is True
    assert by_id["d2"].enabled is False
    assert by_id["d3"].enabled is True  # blank -> default used


def test_enabled_column_rejects_invalid_value():
    bad = (
        "id,obs_type,from_point,to_point,at_point,value,std_dev,std_dev_unit,note,enabled\n"
        "d1,distance,A,P,,50.0,0.01,,,maybe\n"
    )
    with pytest.raises(NetworkValidationError):
        parse_observations_csv(bad)


def test_points_std_dev_column_defaults_to_none_when_absent_or_blank():
    # POINTS_CSV above has no "std_dev" column at all.
    points, _ = parse_points_csv(POINTS_CSV)
    assert all(p.std_dev is None for p in points)


def test_points_std_dev_column_parses_on_a_fixed_point():
    csv_text = (
        "id,easting,northing,kind,description,std_dev\n"
        "A,0,0,fixed,control monument,0.02\n"
        "B,100,0,fixed,control monument,\n"
        "P,40,30,free,traverse point,\n"
    )
    points, _ = parse_points_csv(csv_text)
    by_id = {p.id: p for p in points}
    assert by_id["A"].std_dev == pytest.approx(0.02)
    assert by_id["B"].std_dev is None  # blank -> held exactly, as before
    assert by_id["P"].std_dev is None


def test_points_std_dev_rejected_on_a_free_point():
    bad = "id,easting,northing,kind,description,std_dev\nP,0,0,free,,0.02\n"
    with pytest.raises(NetworkValidationError):
        parse_points_csv(bad)


def test_points_std_dev_rejected_when_non_positive():
    bad = "id,easting,northing,kind,description,std_dev\nA,0,0,fixed,,0\n"
    with pytest.raises(NetworkValidationError):
        parse_points_csv(bad)
