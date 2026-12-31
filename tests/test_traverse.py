from __future__ import annotations

import math

import pytest

from engine.adjustment import AdjustmentEngine
from engine.io_csv import NetworkValidationError, build_network
from engine.model import Point, PointKind
from engine.traverse import compute_loop_closure, expand_traverse, parse_angle_value

# A perfect 100x100 square LOOP traverse: A -> B -> C -> D -> A.
# A is fixed at (0,0); R is a fixed backsight reference due south of A.
LOOP_EXISTING = [
    Point(id="A", easting=0.0, northing=0.0, kind=PointKind.FIXED),
    Point(id="R", easting=0.0, northing=-100.0, kind=PointKind.FIXED),
]
LOOP_CSV = """station,bs_point,angle,angle_std_dev,distance,distance_std_dev
A,R,90,3,100,0.005
B,,270,3,100,0.005
C,,270,3,100,0.005
D,,270,3,100,0.005
A,,,,,
"""

# A straight LINK (closed-to-a-different-known-point) traverse: A -> M1 -> M2 -> Z.
LINK_EXISTING = [
    Point(id="A", easting=0.0, northing=0.0, kind=PointKind.FIXED),
    Point(id="R", easting=0.0, northing=-100.0, kind=PointKind.FIXED),
    Point(id="Z", easting=300.0, northing=0.0, kind=PointKind.FIXED),
]
LINK_CSV = """station,bs_point,angle,angle_std_dev,distance,distance_std_dev
A,R,270,3,100,0.005
M1,,180,3,100,0.005
M2,,180,3,100,0.005
Z,,,,
"""


def test_parse_angle_value_decimal():
    assert parse_angle_value("163.991667") == pytest.approx(163.991667)


def test_parse_angle_value_dms_variants():
    expected = 163 + 59 / 60 + 30 / 3600
    assert parse_angle_value("163-59-30") == pytest.approx(expected)
    assert parse_angle_value("163 59 30") == pytest.approx(expected)
    assert parse_angle_value("163°59'30\"") == pytest.approx(expected)


def test_parse_angle_value_ddd_mm_ss_zero_padded_degrees():
    expected = 9 + 15 / 60 + 30 / 3600
    assert parse_angle_value("009-15-30") == pytest.approx(expected)
    assert parse_angle_value("09-15-30") == pytest.approx(expected)
    assert parse_angle_value("9-15-30") == pytest.approx(expected)


def test_parse_angle_value_accepts_dash_lookalikes():
    # A word processor/PDF's "smart" typography, or macOS's own text
    # substitution inside a WKWebView-based text field (the packaged desktop
    # app's own UI toolkit), can silently turn a typed "-" into one of these
    # -- all must parse exactly like a plain ASCII hyphen.
    expected = 234 + 11 / 60 + 34 / 3600
    assert parse_angle_value("234\u201111\u201134") == pytest.approx(expected)  # en dash
    assert parse_angle_value("234\u201411\u201434") == pytest.approx(expected)  # em dash
    assert parse_angle_value("234\u221211\u221234") == pytest.approx(expected)  # minus sign
    # A leading lookalike dash is still recognized as the negative sign.
    assert parse_angle_value("\u201145\u201130\u201100") == pytest.approx(-(45 + 30 / 60))


def test_expand_traverse_loop_creates_free_points_and_chain_observations():
    new_points, new_obs, errors = expand_traverse(LOOP_EXISTING, LOOP_CSV)
    assert errors == []
    assert {p.id for p in new_points} == {"B", "C", "D"}
    for p in new_points:
        assert p.kind == PointKind.FREE
    # 4 angle + 4 distance observations for a 4-leg loop.
    assert sum(o.obs_type.value == "angle" for o in new_obs) == 4
    assert sum(o.obs_type.value == "distance" for o in new_obs) == 4
    # Approximate coordinates should land close to the true square corners.
    coords = {p.id: (p.easting, p.northing) for p in new_points}
    assert coords["B"] == pytest.approx((-100.0, 0.0), abs=1e-6)
    assert coords["C"] == pytest.approx((-100.0, 100.0), abs=1e-6)
    assert coords["D"] == pytest.approx((0.0, 100.0), abs=1e-6)


def test_expand_traverse_feeds_the_real_adjustment_engine():
    new_points, new_obs, errors = expand_traverse(LOOP_EXISTING, LOOP_CSV)
    assert errors == []
    net = build_network(LOOP_EXISTING + new_points, new_obs)
    result = AdjustmentEngine(net).run()
    assert result.status.value == "converged"


def test_loop_closure_perfect_square_is_near_zero():
    closure, errors = compute_loop_closure(LOOP_EXISTING, LOOP_CSV)
    assert errors == []
    assert closure.traverse_type == "loop"
    assert closure.perimeter == pytest.approx(400.0)
    assert closure.misclosure_distance == pytest.approx(0.0, abs=1e-9)


def test_loop_closure_detects_a_deliberate_blunder():
    bad_csv = LOOP_CSV.replace("D,,270,3,100,0.005", "D,,270,3,105,0.005")
    closure, errors = compute_loop_closure(LOOP_EXISTING, bad_csv)
    assert errors == []
    assert closure.misclosure_northing == pytest.approx(-5.0, abs=1e-9)
    assert closure.misclosure_distance == pytest.approx(5.0, abs=1e-9)
    assert closure.precision_ratio_denominator == pytest.approx(405.0 / 5.0)


def test_link_traverse_closure_type_and_zero_misclosure():
    closure, errors = compute_loop_closure(LINK_EXISTING, LINK_CSV)
    assert errors == []
    assert closure.traverse_type == "link"
    assert closure.start_station == "A"
    assert closure.end_station == "Z"
    assert closure.misclosure_distance == pytest.approx(0.0, abs=1e-9)


def test_link_traverse_closure_detects_a_short_leg():
    bad_csv = LINK_CSV.replace("M2,,180,3,100,0.005", "M2,,180,3,98,0.005")
    closure, errors = compute_loop_closure(LINK_EXISTING, bad_csv)
    assert errors == []
    assert closure.misclosure_easting == pytest.approx(-2.0, abs=1e-9)
    assert closure.misclosure_distance == pytest.approx(2.0, abs=1e-9)


def test_open_traverse_has_no_known_closing_point():
    open_csv = """station,bs_point,angle,angle_std_dev,distance,distance_std_dev
A,R,270,3,100,0.005
M1,,180,3,100,0.005
M2,,,,,
"""
    closure, errors = compute_loop_closure(LINK_EXISTING, open_csv)
    assert errors == []
    assert closure.traverse_type == "open"
    assert closure.misclosure_distance is None


def test_last_row_with_angle_or_distance_is_an_error():
    bad_csv = """station,bs_point,angle,angle_std_dev,distance,distance_std_dev
A,R,270,3,100,0.005
M1,,180,3,,
"""
    _, _, errors = expand_traverse(LINK_EXISTING, bad_csv)
    assert any("last row" in e for e in errors)


def test_angle_without_std_dev_is_rejected():
    bad_csv = """station,bs_point,angle,distance,distance_std_dev
A,R,270,100,0.005
M1,,,,
"""
    with pytest.raises(NetworkValidationError):
        expand_traverse(LINK_EXISTING, bad_csv)


def test_distance_without_std_dev_is_rejected():
    bad_csv = """station,bs_point,angle,angle_std_dev,distance
A,R,270,3,100
M1,,,,
"""
    with pytest.raises(NetworkValidationError):
        expand_traverse(LINK_EXISTING, bad_csv)


def test_missing_backsight_on_first_row_is_an_error():
    bad_csv = """station,angle,angle_std_dev,distance,distance_std_dev
A,270,3,100,0.005
M1,,,,
"""
    _, _, errors = expand_traverse(LINK_EXISTING, bad_csv)
    assert any("backsight" in e for e in errors)


def test_unresolvable_first_station_is_an_error():
    bad_csv = """station,bs_point,angle,angle_std_dev,distance,distance_std_dev
Q,R,270,3,100,0.005
M1,,,,
"""
    _, _, errors = expand_traverse(LINK_EXISTING, bad_csv)
    assert any("first station's position is unknown" in e for e in errors)


def test_conflicting_coordinates_for_an_existing_point_is_an_error():
    bad_csv = """station,bs_point,angle,angle_std_dev,distance,distance_std_dev,easting,northing,kind
A,R,270,3,100,0.005,999,999,fixed
M1,,,,,,,,
"""
    _, _, errors = expand_traverse(LINK_EXISTING, bad_csv)
    assert any("conflict" in e for e in errors)


def test_single_row_traverse_is_rejected():
    with pytest.raises(NetworkValidationError):
        expand_traverse(LINK_EXISTING, "station,bs_point\nA,R\n")
