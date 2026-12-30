from __future__ import annotations

import pytest

from engine.io_csv import (
    NetworkValidationError,
    build_level_network,
    build_network,
    merge_import,
    merge_level_import,
    parse_level_observations_csv,
    parse_observations_csv,
    parse_points_csv,
)
from engine.leveling import LevelObservation
from engine.model import Observation, ObservationType, Point, PointKind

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


def test_blank_std_dev_parses_to_none_for_project_default_fallback():
    csv_text = "id,obs_type,from_point,to_point,at_point,value,std_dev,std_dev_unit,note\n" \
               "d1,distance,A,P,,50.0,,,\n"
    obs, errors = parse_observations_csv(csv_text)
    assert errors == []
    assert obs[0].std_dev is None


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


def test_points_csv_accepts_pnezd_column_order():
    # Real PNEZD order (Point, Northing, Easting, Elevation, Description),
    # with Meridian's own kind/std_dev appended -- parsing is by column
    # name, not position, so this must assign northing/easting correctly
    # and not silently swap the axes.
    csv_text = (
        "id,northing,easting,elevation,description,kind,std_dev\n"
        "A,1000.0,2000.0,315.5,control monument,fixed,\n"
        "P,1100.0,2050.0,,traverse point,free,\n"
    )
    points, _ = parse_points_csv(csv_text)
    by_id = {p.id: p for p in points}
    assert by_id["A"].northing == pytest.approx(1000.0)
    assert by_id["A"].easting == pytest.approx(2000.0)
    assert by_id["A"].elevation == pytest.approx(315.5)
    assert by_id["P"].elevation is None  # blank -> not supplied


def test_points_elevation_defaults_to_none_when_column_absent():
    # POINTS_CSV at the top of this file has no "elevation" column at all.
    points, _ = parse_points_csv(POINTS_CSV)
    assert all(p.elevation is None for p in points)


def test_points_elevation_rejects_non_numeric_value():
    bad = "id,easting,northing,kind,description,elevation\nA,0,0,fixed,,not-a-number\n"
    with pytest.raises(NetworkValidationError):
        parse_points_csv(bad)


def test_merge_import_points_only_is_accepted_with_no_observations_csv():
    # A real-world PNEZD coordinate export has no field measurements in it --
    # importing it alone (blank observations_csv) must work, not be forced
    # to pair with an observations file.
    new_points, new_observations, new_level_observations, _ = merge_import([], [], POINTS_CSV, "")
    assert {p.id for p in new_points} == {"A", "B", "P"}
    assert new_observations == []
    assert new_level_observations == []


def test_merge_import_rejects_both_inputs_blank():
    with pytest.raises(NetworkValidationError):
        merge_import([], [], "", "")


def test_merge_import_skips_a_point_id_that_already_agrees():
    existing = [Point(id="A", easting=0.0, northing=0.0, kind=PointKind.FIXED)]
    new_points, _, _, _ = merge_import(existing, [], POINTS_CSV, "")
    # A is already known (same coordinates) -- not re-added, only B and P are new.
    assert {p.id for p in new_points} == {"B", "P"}


def test_merge_import_flags_a_point_id_that_conflicts():
    existing = [Point(id="A", easting=999.0, northing=999.0, kind=PointKind.FIXED)]
    with pytest.raises(NetworkValidationError, match="already exists"):
        merge_import(existing, [], POINTS_CSV, "")


def test_merge_import_observations_only_against_existing_points():
    existing = [
        Point(id="A", easting=0.0, northing=0.0, kind=PointKind.FIXED),
        Point(id="P", easting=40.0, northing=30.0, kind=PointKind.FREE),
    ]
    _, new_observations, _, _ = merge_import(existing, [], "", OBS_CSV)
    assert {o.id for o in new_observations} == {"d1", "a1"}


def test_merge_import_rejects_observation_referencing_unknown_point():
    existing = [Point(id="A", easting=0.0, northing=0.0, kind=PointKind.FIXED)]
    # OBS_CSV references "P", which isn't in `existing` and isn't being
    # imported alongside it here.
    with pytest.raises(NetworkValidationError, match="unknown point id"):
        merge_import(existing, [], "", OBS_CSV)


def test_merge_import_rejects_duplicate_observation_id():
    existing_points = [
        Point(id="A", easting=0.0, northing=0.0, kind=PointKind.FIXED),
        Point(id="P", easting=40.0, northing=30.0, kind=PointKind.FREE),
    ]
    existing_obs = [
        Observation(id="d1", obs_type=ObservationType.DISTANCE, from_point="A", to_point="P",
                    value=50.0, std_dev=0.01)
    ]
    with pytest.raises(NetworkValidationError, match="already exists in the project"):
        merge_import(existing_points, existing_obs, "", OBS_CSV)


def test_points_csv_header_matching_is_case_insensitive():
    # Real-world exports commonly use Title Case or ALL CAPS headers, e.g.
    # a data collector's "ID,Northing,Easting,Descrip" -- not the lowercase
    # names documented at the top of this module.
    csv_text = "ID,Northing,Easting,Descrip\nA,1000,2000,control monument\n"
    points, _ = parse_points_csv(csv_text)
    assert len(points) == 1
    assert points[0].northing == pytest.approx(1000.0)
    assert points[0].easting == pytest.approx(2000.0)
    assert points[0].description == "control monument"


def test_points_csv_accepts_descrip_as_description_alias():
    csv_text = "id,easting,northing,kind,descrip\nA,0,0,fixed,abbreviated description\n"
    points, _ = parse_points_csv(csv_text)
    assert points[0].description == "abbreviated description"


def test_observations_csv_header_matching_is_case_insensitive():
    csv_text = (
        "ID,Obs_Type,From_Point,To_Point,At_Point,Value,Std_Dev,Std_Dev_Unit,Note\n"
        "d1,distance,A,P,,50.0,0.01,,\n"
    )
    obs, _ = parse_observations_csv(csv_text)
    assert len(obs) == 1
    assert obs[0].from_point == "A"
    assert obs[0].to_point == "P"


# ---------------------------------------------------------------------------
# Leveling: points.csv's elevation_kind/elevation_std_dev columns, and the
# separate level_observations.csv format.
# ---------------------------------------------------------------------------

def test_points_csv_parses_elevation_kind_and_std_dev():
    csv_text = (
        "id,easting,northing,elevation,kind,elevation_kind,elevation_std_dev\n"
        "A,0,0,100.0,fixed,fixed,0.01\n"
        "B,0,100,,free,free,\n"
    )
    points, _ = parse_points_csv(csv_text)
    by_id = {p.id: p for p in points}
    assert by_id["A"].elevation_kind == PointKind.FIXED
    assert by_id["A"].elevation_std_dev == pytest.approx(0.01)
    assert by_id["B"].elevation_kind == PointKind.FREE
    assert by_id["B"].elevation_std_dev is None


def test_points_csv_elevation_kind_fixed_without_elevation_is_an_error():
    csv_text = "id,easting,northing,kind,elevation_kind\nA,0,0,fixed,fixed\n"
    with pytest.raises(NetworkValidationError, match="requires an elevation value"):
        parse_points_csv(csv_text)


def test_points_csv_elevation_std_dev_on_free_point_is_an_error():
    csv_text = "id,easting,northing,elevation,kind,elevation_kind,elevation_std_dev\nA,0,0,1.0,fixed,free,0.1\n"
    with pytest.raises(NetworkValidationError, match="only meaningful for elevation_kind=fixed"):
        parse_points_csv(csv_text)


LEVEL_OBS_CSV = "id,from_point,to_point,value,std_dev\nd1,A,P,2.0,0.01\n"


def test_parse_level_observations_csv():
    obs, _ = parse_level_observations_csv(LEVEL_OBS_CSV)
    assert len(obs) == 1
    assert obs[0].from_point == "A"
    assert obs[0].to_point == "P"
    assert obs[0].value == pytest.approx(2.0)


def test_build_level_network_only_includes_points_with_elevation_kind():
    points = [
        Point("A", 0, 0, elevation=0.0, elevation_kind=PointKind.FIXED),
        Point("P", 0, 0, elevation_kind=PointKind.FREE),
        Point("Q", 0, 0),  # not part of any leveling network
    ]
    obs, _ = parse_level_observations_csv(LEVEL_OBS_CSV)
    network = build_level_network(points, obs)
    assert set(network.points) == {"A", "P"}


def test_merge_level_import_points_only_in_project():
    points = [
        Point("A", 0, 0, elevation=0.0, elevation_kind=PointKind.FIXED),
        Point("P", 0, 0, elevation_kind=PointKind.FREE),
    ]
    new_obs, _ = merge_level_import(points, [], LEVEL_OBS_CSV)
    assert len(new_obs) == 1
    assert new_obs[0].id == "d1"


def test_merge_level_import_accepts_point_with_blank_elevation_kind():
    points = [
        Point("A", 0, 0, elevation=0.0, elevation_kind=PointKind.FIXED),
        Point("P", 0, 0),  # elevation_kind not set: counts as free when adjusted
    ]
    new_obs, _ = merge_level_import(points, [], LEVEL_OBS_CSV)
    assert [o.id for o in new_obs] == ["d1"]


def test_merge_level_import_rejects_unknown_point():
    with pytest.raises(NetworkValidationError, match="unknown point id 'P'"):
        merge_level_import([Point("A", elevation=0.0, elevation_kind=PointKind.FIXED)], [], LEVEL_OBS_CSV)


def test_merge_level_import_rejects_blank_csv():
    with pytest.raises(NetworkValidationError, match="Nothing to import"):
        merge_level_import([], [], "")


def test_level_observations_csv_std_dev_is_optional():
    # No std_dev column at all (common off a data collector that just
    # exports distance/azimuth/delta_z with no per-shot precision) --
    # must parse, falling back to the project default at adjustment time,
    # not fail with "missing required column".
    obs, _ = parse_level_observations_csv("id,from_point,to_point,value\nd1,A,P,2.0\n")
    assert obs[0].std_dev is None


def test_level_observations_csv_blank_std_dev_value_parses_to_none():
    obs, _ = parse_level_observations_csv("id,from_point,to_point,value,std_dev\nd1,A,P,2.0,\n")
    assert obs[0].std_dev is None


# ---------------------------------------------------------------------------
# merge_import splitting a combined observations.csv (distance/azimuth/angle
# mixed with delta_z rows) into the horizontal vs. leveling adjustments.
# ---------------------------------------------------------------------------

MIXED_OBS_CSV = (
    "id,obs_type,from_point,to_point,value\n"
    "d1,distance,A,P,50.0\n"
    "a1,azimuth,A,P,36.87\n"
    "z1,delta_z,A,P,2.0\n"
)


def test_merge_import_splits_delta_z_rows_into_level_observations():
    points = [
        Point("A", 0, 0, kind=PointKind.FIXED, elevation=0.0, elevation_kind=PointKind.FIXED),
        Point("P", 40, 30, kind=PointKind.FREE, elevation_kind=PointKind.FREE),
    ]
    new_points, new_observations, new_level_observations, _ = merge_import(points, [], "", MIXED_OBS_CSV)
    assert new_points == []
    assert {o.id for o in new_observations} == {"d1", "a1"}
    assert {o.id for o in new_level_observations} == {"z1"}
    assert new_level_observations[0].from_point == "A"
    assert new_level_observations[0].to_point == "P"
    assert new_level_observations[0].value == pytest.approx(2.0)
    # No std_dev column in MIXED_OBS_CSV -- optional fallback, not an error.
    assert new_level_observations[0].std_dev is None


def test_merge_import_delta_z_accepts_points_with_blank_elevation_kind():
    points = [
        Point("A", 0, 0, kind=PointKind.FIXED),  # no elevation_kind set
        Point("P", 40, 30, kind=PointKind.FREE),
    ]
    _, _, new_level_observations, _ = merge_import(points, [], "", MIXED_OBS_CSV)
    assert [o.id for o in new_level_observations] == ["z1"]


def test_merge_import_delta_z_rejects_duplicate_id_against_existing_level_observations():
    points = [
        Point("A", 0, 0, kind=PointKind.FIXED, elevation=0.0, elevation_kind=PointKind.FIXED),
        Point("P", 40, 30, kind=PointKind.FREE, elevation_kind=PointKind.FREE),
    ]
    existing_level_obs = [LevelObservation(id="z1", from_point="A", to_point="P", value=1.0, std_dev=0.01)]
    with pytest.raises(NetworkValidationError, match="already exists in the project"):
        merge_import(points, [], "", MIXED_OBS_CSV, existing_level_obs)


def test_merge_import_without_delta_z_rows_is_unaffected():
    # A plain horizontal-only observations.csv (no obs_type column value of
    # delta_z anywhere) must behave exactly as before -- empty level bucket.
    existing = [
        Point(id="A", easting=0.0, northing=0.0, kind=PointKind.FIXED),
        Point(id="P", easting=40.0, northing=30.0, kind=PointKind.FREE),
    ]
    _, new_observations, new_level_observations, _ = merge_import(existing, [], "", OBS_CSV)
    assert {o.id for o in new_observations} == {"d1", "a1"}
    assert new_level_observations == []


# ---------------------------------------------------------------------------
# Coordinate-less points -- a point used only in the separate 1D leveling
# adjustment needs no Easting/Northing at all (see Point.easting in
# engine/model.py). "this is just a 1D leveling" was the actual user
# complaint that prompted this: don't make a leveling-only workflow invent
# fake horizontal coordinates just to register a point.
# ---------------------------------------------------------------------------

LEVEL_ONLY_POINTS_CSV = """id,northing,easting,elevation,elevation_kind
A,,,100.0,fixed
B,,,,free
"""


def test_points_csv_blank_northing_easting_for_leveling_only_point():
    points, _ = parse_points_csv(LEVEL_ONLY_POINTS_CSV)
    by_id = {p.id: p for p in points}
    assert by_id["A"].easting is None and by_id["A"].northing is None
    assert by_id["A"].elevation_kind == PointKind.FIXED
    assert by_id["B"].easting is None and by_id["B"].northing is None


def test_points_csv_one_blank_one_filled_coordinate_is_an_error():
    bad = "id,northing,easting,elevation_kind\nA,0,,fixed\n"
    with pytest.raises(NetworkValidationError, match="must either both be given, or both left blank"):
        parse_points_csv(bad)


def test_build_network_excludes_coordinate_less_points():
    points, _ = parse_points_csv(LEVEL_ONLY_POINTS_CSV)
    points.append(Point("C", 0, 0, kind=PointKind.FIXED))  # a real 2D control point too
    net = build_network(points, [])
    assert set(net.points) == {"C"}  # A and B (no coordinates) are left out entirely


def test_build_network_reports_unknown_point_id_for_2d_observation_on_coordinate_less_point():
    points, _ = parse_points_csv(LEVEL_ONLY_POINTS_CSV)  # A and B have no coordinates
    points.append(Point("C", 0, 0, kind=PointKind.FIXED))
    obs = [Observation(id="d1", obs_type=ObservationType.DISTANCE, from_point="C", to_point="A", value=50.0, std_dev=0.01)]
    with pytest.raises(NetworkValidationError, match="unknown point id"):
        build_network(points, obs)


def test_merge_import_coordinate_less_point_is_not_a_conflict_with_itself():
    existing = [Point("A", elevation=100.0, elevation_kind=PointKind.FIXED)]
    new_points, *_ = merge_import(existing, [], LEVEL_ONLY_POINTS_CSV.replace("\nB,,,,free\n", "\n"), "")
    assert new_points == []  # same id, both coordinate-less -- already known, not a conflict


def test_merge_import_rejects_conflict_between_coordinate_less_and_real_coordinates():
    existing = [Point("A", easting=0.0, northing=0.0, kind=PointKind.FIXED)]
    with pytest.raises(NetworkValidationError, match="already exists"):
        merge_import(existing, [], "id,northing,easting,elevation_kind\nA,,,free\n", "")
