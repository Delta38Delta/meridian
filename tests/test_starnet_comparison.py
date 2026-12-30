"""Meridian against STAR*NET-PRO 10.0.15.974 on four real networks.

Expected values are copied from Star*Net's own listings (BCIT GEOM 4091,
Assignment 10). Star*Net prints coordinates to 0.0001 m and std devs to
0.000001 m, so the tolerances below are those of its printed output.
"""

import math
from pathlib import Path

import pytest

from engine.adjustment import AdjustmentEngine
from engine.io_csv import build_level_network, parse_observations_csv, parse_points_csv
from engine.leveling import LevelAdjustmentEngine, LevelObservation
from engine.model import Network, Observation, ObservationType, Point, PointKind
from engine.report import explain_adjustment
from engine.traverse import parse_angle_value

FIXED, FREE = PointKind.FIXED, PointKind.FREE
BLUNDER_DATA = Path(__file__).parent.parent / "validation" / "bcit_geom4091_q1"


def _edm(distance):
    """3 mm + 2 ppm, combined the way the .EDM PROPAGATED option does."""
    return math.hypot(0.003, 2e-6 * distance)


def _check_2d(result, expected, rel):
    for pid, (n, e, std_n, std_e, major, minor, azimuth) in expected.items():
        p = result.points[pid]
        assert (p.northing, p.easting) == pytest.approx((n, e), abs=1e-4)
        assert (p.std_dev_n, p.std_dev_e) == pytest.approx((std_n, std_e), rel=rel, abs=1e-6)
        ellipse = p.error_ellipse
        assert (ellipse.semi_major, ellipse.semi_minor) == pytest.approx((major, minor), rel=rel, abs=1e-6)
        assert ellipse.azimuth_of_major_axis_deg == pytest.approx(parse_angle_value(azimuth + "-00"), abs=0.02)


def test_2d_traverse_that_passes_chi_square():
    net = Network()
    for pid, n, e, kind in [
        ("P1", 10000.0, 10000.0, FIXED), ("P2", 9959.157, 9359.92, FIXED),
        ("1", 10110.0, 10340.0, FREE), ("2", 10630.0, 10390.0, FREE), ("3", 10660.0, 9930.0, FREE),
    ]:
        net.add_point(Point(pid, e, n, kind=kind))
    for at, bs, fs, angle in [
        ("P1", "P2", "1", "163-59-30"), ("1", "P1", "2", "115-35-07"),
        ("2", "1", "3", "86-31-38"), ("3", "2", "P1", "82-07-58"),
    ]:
        net.add_observation(
            Observation(f"a_{at}", ObservationType.ANGLE, at, bs, parse_angle_value(angle), 3.0, at_point=fs)
        )
    for a, b, d in [("P1", "1", 351.503), ("1", "2", 521.070), ("2", "3", 447.366)]:
        net.add_observation(Observation(f"d_{a}", ObservationType.DISTANCE, a, b, d, _edm(d)))

    result = AdjustmentEngine(net).run()

    assert result.chi_square_test.passed
    assert result.variance_factor.weighted_sum_of_squares == pytest.approx(0.028, abs=5e-4)
    _check_2d(result, {
        "1": (10118.2554, 10331.0137, 0.004920, 0.003313, 0.012514, 0.007361, "160-20"),
        "2": (10636.5410, 10384.8100, 0.006542, 0.012291, 0.032208, 0.011140, "112-22"),
        "3": (10655.6883, 9937.8541, 0.008264, 0.013047, 0.034490, 0.015475, "65-00"),
    }, rel=1e-6)


def test_2d_traverse_with_a_blunder_scales_precision_by_the_error_factor():
    net = Network()
    points, _ = parse_points_csv((BLUNDER_DATA / "points.csv").read_text())
    observations, _ = parse_observations_csv((BLUNDER_DATA / "observations.csv").read_text())
    for p in points:
        net.add_point(p)
    for o in observations:
        if o.obs_type == ObservationType.DISTANCE:
            o.std_dev = _edm(o.value)  # the CSV holds Star*Net's 4-decimal rounding
        net.add_observation(o)

    result = AdjustmentEngine(net).run()

    # Star*Net's StdRes column, by input line; it marks every one of them with "*".
    std_res = {
        "ang": {16: 1132.0, 17: 459.7, 18: 86.2, 19: 14.6, 20: 127.6, 21: 700.8, 24: 1019.4,
                25: 1202.8, 26: 712.6, 27: 630.1, 28: 642.7},
        "dist": {16: 129.3, 17: 1370.8, 18: 433.7, 19: 61.5, 20: 711.0, 24: 4394.9, 25: 13.0,
                 26: 6442.7, 27: 901.4, 28: 129.3},
    }
    assert len(result.observations) == sum(len(rows) for rows in std_res.values())
    for o in result.observations:
        kind, line = o.id.split("_L")
        assert o.standardized_residual.flagged
        assert abs(o.standardized_residual.standardized_value) == pytest.approx(std_res[kind][int(line)], abs=0.06)
    assert explain_adjustment(net, result).suspects == ["dist_L26"]

    chi2 = result.chi_square_test
    assert not chi2.passed and chi2.statistic > chi2.upper_critical
    assert chi2.statistic == pytest.approx(70057479.549, rel=1e-6)
    _check_2d(result, {
        "1": (10112.6620, 10332.5382, 8.490290, 5.627583, 21.328747, 12.912289, "163-35"),
        "2": (10626.0711, 10390.9080, 11.107710, 13.901454, 39.968406, 17.309357, "125-35"),
        "3": (10641.7713, 9943.7769, 5.217200, 14.303089, 35.032466, 12.709566, "87-49"),
        "4": (11263.7801, 9851.5115, 8.849661, 22.419107, 54.942543, 21.493153, "93-03"),
        "5": (11060.3089, 9477.9585, 7.896021, 18.859999, 46.709941, 17.969238, "80-30"),
    }, rel=1e-4)


def _turns(per_turn, n):
    return per_turn * math.sqrt(n)


@pytest.mark.parametrize("fixed, observations, wss, expected, std_res", [
    (
        {"BM1": 1.375},
        [
            ("BM1", "129", 12.345, 0.010), ("BM75", "129", -10.023, 0.012), ("BM75", "125", 15.920, 0.016),
            ("129", "130", 22.130, _turns(0.0036, 17.5)), ("130", "125", 3.833, _turns(0.0036, 19.1)),
            ("129", "128", 11.810, 0.018), ("128", "130", 10.336, 0.011),
            ("125", "BM26", 17.458, _turns(0.0036, 23)), ("BM26", "126", 2.814, _turns(0.0036, 16)),
            ("130", "126", 24.065, _turns(0.0036, 41)), ("128", "126", 34.422, 0.018),
            ("126", "127", -15.485, 0.012), ("128", "127", 18.950, _turns(0.001, 161)),
            ("BM2", "127", 42.321, _turns(0.001, 197)),
        ],
        2.874,
        {
            "BM2": (2.1402, 0.022802), "BM26": (57.1293, 0.019177), "BM75": (23.7473, 0.014661),
            "129": (13.7200, 0.010000), "125": (39.6749, 0.016610), "130": (35.8522, 0.014828),
            "128": (25.5172, 0.015497), "126": (59.9408, 0.017480), "127": (44.4612, 0.017970),
        },
        [0.0, 0.4, 0.5, 0.1, 0.7, 0.7, 0.1, 0.2, 0.2, 1.0, 0.1, 0.4, 0.5, 0.0],
    ),
    (
        {"P1": 107.5, "P5": 101.0},
        [
            ("P2", "P1", 1.34, 0.05), ("P1", "P3", -5.00, 0.06), ("P1", "P4", -2.25, 0.05),
            ("P5", "P2", 5.10, 0.05), ("P3", "P4", 2.70, 0.05), ("P4", "P5", -4.13, 0.06),
        ],
        3.081,
        {"P2": (106.1300, 0.035355), "P3": (102.5004, 0.043465), "P4": (105.2007, 0.034468)},
        [0.6, 0.0, 1.0, 0.6, 0.0, 1.2],
    ),
])
def test_leveling_networks(fixed, observations, wss, expected, std_res):
    points = [Point(pid, None, None, elevation=z, elevation_kind=FIXED) for pid, z in fixed.items()]
    points += [Point(pid, None, None, elevation_kind=FREE) for pid in expected]
    network = build_level_network(
        points, [LevelObservation(f"L{i}", *row) for i, row in enumerate(observations, start=1)]
    )

    result = LevelAdjustmentEngine(network).run()

    assert result.chi_square_test.passed
    assert result.variance_factor.weighted_sum_of_squares == pytest.approx(wss, abs=1e-3)
    for pid, (elevation, std_dev) in expected.items():
        assert result.points[pid].elevation == pytest.approx(elevation, abs=1e-4)
        assert result.points[pid].std_dev == pytest.approx(std_dev, abs=1e-6)
    # Star*Net prints 0.0 where nothing checks an observation; Meridian says n/a (None).
    values = [abs(o.standardized_residual.standardized_value or 0.0) for o in result.observations]
    assert values == pytest.approx(std_res, abs=0.051)
    assert not any(o.standardized_residual.flagged for o in result.observations)


def test_precision_is_not_scaled_down_when_chi_square_fails_low():
    points = [
        Point("BM", None, None, elevation=100.0, elevation_kind=FIXED),
        Point("P", None, None, elevation_kind=FREE),
    ]
    rows = [LevelObservation(f"L{i}", "BM", "P", 1.0, 0.02) for i in range(4)]

    result = LevelAdjustmentEngine(build_level_network(points, rows)).run()

    chi2 = result.chi_square_test
    assert not chi2.passed and chi2.statistic < chi2.lower_critical
    assert result.points["P"].std_dev == pytest.approx(0.01)  # 0.02 / sqrt(4)
