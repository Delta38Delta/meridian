"""Validation tests for the 1D differential-leveling adjustment
(engine/leveling.py) -- a second, independent solver from the 2D
horizontal engine (tests/test_adjustment.py). Where a result is
hand-checkable, that is noted in a comment, following the same practice
as test_adjustment.py.
"""

from __future__ import annotations

import pytest

from engine.leveling import (
    LevelAdjustmentEngine,
    LevelAdjustmentStatus,
    LevelNetwork,
    LevelObservation,
)
from engine.model import Point, PointKind
from engine.project import ProjectSettings
from engine.report import generate_level_report


def level_obs(oid, p_from, p_to, value, sigma=0.01, enabled=True):
    return LevelObservation(id=oid, from_point=p_from, to_point=p_to, value=value, std_dev=sigma, enabled=enabled)


# ---------------------------------------------------------------------------
# 1. Hand-verified line: A (fixed) -- P (free) -- B (fixed), 1 unknown, dof=1.
# ---------------------------------------------------------------------------

def test_hand_verified_level_line_between_two_benchmarks():
    net = LevelNetwork()
    net.points["A"] = Point("A", 0.0, 0.0, elevation=100.0, elevation_kind=PointKind.FIXED)
    net.points["B"] = Point("B", 0.0, 0.0, elevation=106.0, elevation_kind=PointKind.FIXED)
    net.points["P"] = Point("P", 0.0, 0.0, elevation_kind=PointKind.FREE)

    # True P would be 102.0 (100 + 2 == 106 - 4). Both legs off by 0.01 in the
    # same direction a misclosure would naturally appear in the field.
    net.add_observation(level_obs("d_AP", "A", "P", 2.01))
    net.add_observation(level_obs("d_PB", "P", "B", 3.98))

    result = LevelAdjustmentEngine(net).run()

    assert result.status == LevelAdjustmentStatus.CONVERGED
    assert result.is_valid
    assert result.unknown_order == ["P"]

    # Equal weights (same std_dev) on both legs -> P is the simple average of
    # the two single-observation estimates: (100+2.01 + 106-3.98) / 2 = 102.015.
    p = result.points["P"]
    assert p.elevation == pytest.approx(102.015, abs=1e-9)
    assert p.elevation_kind == PointKind.FREE
    assert p.std_dev is not None and p.std_dev > 0

    # A, B are held exactly: no correction, no uncertainty modeled.
    assert result.points["A"].correction is None
    assert result.points["A"].std_dev is None
    assert result.points["B"].correction is None

    d_ap = next(o for o in result.observations if o.id == "d_AP")
    d_pb = next(o for o in result.observations if o.id == "d_PB")
    assert d_ap.computed_value == pytest.approx(2.015, abs=1e-9)
    assert d_ap.residual == pytest.approx(-0.005, abs=1e-9)
    assert d_pb.computed_value == pytest.approx(3.985, abs=1e-9)
    assert d_pb.residual == pytest.approx(-0.005, abs=1e-9)

    assert result.redundancy.degrees_of_freedom == 1
    assert result.variance_factor.applicable


# ---------------------------------------------------------------------------
# 2. Constrained benchmark: same numbers as
#    test_adjustment.test_constrained_fixed_point_is_pulled_by_an_observation,
#    since it is the identical scalar weighted least-squares structure.
# ---------------------------------------------------------------------------

def test_constrained_benchmark_is_pulled_by_an_observation():
    net = LevelNetwork()
    net.points["A"] = Point("A", 0.0, 0.0, elevation=0.0, elevation_kind=PointKind.FIXED)
    net.points["B"] = Point(
        "B", 0.0, 0.0, elevation=100.0, elevation_kind=PointKind.FIXED, elevation_std_dev=1.0
    )
    net.add_observation(level_obs("d_AB", "A", "B", 101.0, sigma=0.1))

    result = LevelAdjustmentEngine(net).run()

    assert result.status == LevelAdjustmentStatus.CONVERGED
    assert result.unknown_order == ["B"]

    expected_correction = 100.0 / 101.0
    b = result.points["B"]
    assert b.elevation_kind == PointKind.FIXED
    assert b.correction == pytest.approx(expected_correction, abs=1e-9)
    assert b.elevation == pytest.approx(100.0 + expected_correction, abs=1e-9)
    assert b.std_dev is not None and b.std_dev > 0

    assert result.redundancy.n_observations == 2  # 1 real + 1 pseudo
    assert result.redundancy.degrees_of_freedom == 1
    assert result.variance_factor.sigma0_squared == pytest.approx(10100.0 / 10201.0, rel=1e-9)


# ---------------------------------------------------------------------------
# 3. Failure modes: never silently papered over.
# ---------------------------------------------------------------------------

def test_no_free_points():
    net = LevelNetwork()
    net.points["A"] = Point("A", 0.0, 0.0, elevation=0.0, elevation_kind=PointKind.FIXED)
    result = LevelAdjustmentEngine(net).run()
    assert result.status == LevelAdjustmentStatus.NO_FREE_POINTS
    assert result.is_valid is False


def test_insufficient_observations_detected():
    net = LevelNetwork()
    net.points["A"] = Point("A", 0.0, 0.0, elevation=0.0, elevation_kind=PointKind.FIXED)
    net.points["P"] = Point("P", 0.0, 0.0, elevation_kind=PointKind.FREE)
    net.points["Q"] = Point("Q", 0.0, 0.0, elevation_kind=PointKind.FREE)
    net.add_observation(level_obs("d_AP", "A", "P", 5.0))  # 1 observation, 2 unknowns (P, Q)

    result = LevelAdjustmentEngine(net).run()
    assert result.status == LevelAdjustmentStatus.INSUFFICIENT_OBSERVATIONS
    assert result.is_valid is False
    assert result.redundancy.degrees_of_freedom == -1


def test_disconnected_network_detected():
    net = LevelNetwork()
    net.points["A"] = Point("A", 0.0, 0.0, elevation=0.0, elevation_kind=PointKind.FIXED)
    net.points["P1"] = Point("P1", 0.0, 0.0, elevation_kind=PointKind.FREE)
    net.points["P2"] = Point("P2", 0.0, 0.0, elevation_kind=PointKind.FREE)  # no observation ties this in
    net.add_observation(level_obs("d_AP1", "A", "P1", 1.0))
    net.add_observation(level_obs("d_AP1_2", "A", "P1", 1.01))  # redundant, so dof is still >= 0

    result = LevelAdjustmentEngine(net).run()
    assert result.status == LevelAdjustmentStatus.DISCONNECTED_NETWORK
    assert result.connectivity.unreachable_free_points == ["P2"]


def test_no_fixed_benchmark_at_all_is_reported_as_disconnected():
    # Unlike the 2D horizontal engine, leveling has no separate "scale/
    # orientation" datum defect for RANK_DEFICIENT to catch beyond what
    # connectivity already covers: with zero fixed/constrained benchmarks,
    # every free point is simply unreachable from fixed control, however
    # much redundancy exists between the free points themselves.
    net = LevelNetwork()
    net.points["P"] = Point("P", 0.0, 0.0, elevation_kind=PointKind.FREE)
    net.points["Q"] = Point("Q", 0.0, 0.0, elevation_kind=PointKind.FREE)
    net.add_observation(level_obs("d_PQ", "P", "Q", 2.0))
    net.add_observation(level_obs("d_PQ2", "P", "Q", 2.0))

    result = LevelAdjustmentEngine(net).run()
    assert result.status == LevelAdjustmentStatus.DISCONNECTED_NETWORK
    assert set(result.connectivity.unreachable_free_points) == {"P", "Q"}


# ---------------------------------------------------------------------------
# 4. Blunder flagging and the disabled-observation toggle.
# ---------------------------------------------------------------------------

def test_blunder_is_flagged_and_not_removed():
    # With a single free point, EVERY observation's leverage on its own
    # residual is ~1/n (all legs are equal-weight measurements of the same
    # one unknown) -- self-masking (see stats.py's module docstring) caps
    # a lone blunder's standardized residual well under 3.0 unless overall
    # redundancy is large enough to dilute that leverage; 20 good legs
    # (confirmed empirically, not just asserted) is comfortably enough here.
    net = LevelNetwork()
    net.points["A"] = Point("A", 0.0, 0.0, elevation=0.0, elevation_kind=PointKind.FIXED)
    net.points["B"] = Point("B", 0.0, 0.0, elevation=20.0, elevation_kind=PointKind.FIXED)
    net.points["C"] = Point("C", 0.0, 0.0, elevation=10.0, elevation_kind=PointKind.FIXED)
    net.points["P"] = Point("P", 0.0, 0.0, elevation_kind=PointKind.FREE)

    sigma = 0.005
    # A blunder: off by 200 standard deviations.
    net.add_observation(level_obs("d_AP", "A", "P", 10.0 + 200 * sigma, sigma))
    for i in range(10):
        net.add_observation(level_obs(f"d_PB{i}", "P", "B", 10.0, sigma))
        net.add_observation(level_obs(f"d_PC{i}", "P", "C", 0.0, sigma))

    result = LevelAdjustmentEngine(net).run()
    assert result.status == LevelAdjustmentStatus.CONVERGED
    assert len(result.observations) == 21  # nothing silently dropped

    blunder = next(o for o in result.observations if o.id == "d_AP")
    assert blunder.standardized_residual.flagged
    assert abs(blunder.standardized_residual.standardized_value) > 3.0

    for other in result.observations:
        if other.id != "d_AP":
            assert other.standardized_residual.flagged is False

    assert result.chi_square_test.applicable
    assert result.chi_square_test.passed is False

    assert result.chi_square_test.applicable
    assert result.chi_square_test.passed is False


def test_disabled_observation_excluded_from_solve_but_still_reported():
    net = LevelNetwork()
    net.points["A"] = Point("A", 0.0, 0.0, elevation=0.0, elevation_kind=PointKind.FIXED)
    net.points["P"] = Point("P", 0.0, 0.0, elevation_kind=PointKind.FREE)
    net.points["B"] = Point("B", 0.0, 0.0, elevation=10.0, elevation_kind=PointKind.FIXED)

    net.add_observation(level_obs("d_AP", "A", "P", 4.0))
    net.add_observation(level_obs("d_PB", "P", "B", 6.0))
    # A wildly wrong but disabled observation -- must not affect the solve.
    net.add_observation(level_obs("d_AP_bad", "A", "P", 999.0, enabled=False))

    result = LevelAdjustmentEngine(net).run()
    assert result.status == LevelAdjustmentStatus.CONVERGED
    assert len(result.observations) == 3  # nothing silently dropped
    assert result.points["P"].elevation == pytest.approx(4.0, abs=1e-9)

    disabled = next(o for o in result.observations if o.id == "d_AP_bad")
    assert disabled.enabled is False
    assert disabled.standardized_residual is None  # never fed the solve


# ---------------------------------------------------------------------------
# 5. Model validation (Point's elevation_kind/elevation_std_dev, LevelObservation).
# ---------------------------------------------------------------------------

def test_point_elevation_kind_fixed_requires_elevation():
    with pytest.raises(ValueError, match="requires an elevation value"):
        Point("A", 0.0, 0.0, elevation_kind=PointKind.FIXED)


def test_point_elevation_std_dev_requires_fixed_kind():
    with pytest.raises(ValueError, match="elevation_std_dev is only meaningful"):
        Point("A", 0.0, 0.0, elevation=1.0, elevation_kind=PointKind.FREE, elevation_std_dev=0.1)


def test_point_elevation_std_dev_must_be_positive():
    with pytest.raises(ValueError, match="must be > 0"):
        Point("A", 0.0, 0.0, elevation=1.0, elevation_kind=PointKind.FIXED, elevation_std_dev=-0.1)


def test_level_observation_std_dev_must_be_positive():
    with pytest.raises(ValueError, match="must be > 0"):
        LevelObservation(id="d1", from_point="A", to_point="B", value=1.0, std_dev=0.0)


def test_level_network_rejects_point_not_opted_into_leveling():
    net = LevelNetwork()
    net.points["A"] = Point("A", 0.0, 0.0, elevation=0.0, elevation_kind=PointKind.FIXED)
    net.points["P"] = Point("P", 0.0, 0.0)  # elevation_kind left at the default None
    with pytest.raises(ValueError, match="not part of a leveling network"):
        net.add_observation(level_obs("d_AP", "A", "P", 1.0))


def test_level_network_rejects_unknown_point_id():
    net = LevelNetwork()
    net.points["A"] = Point("A", 0.0, 0.0, elevation=0.0, elevation_kind=PointKind.FIXED)
    with pytest.raises(ValueError, match="unknown point id"):
        net.add_observation(level_obs("d_AP", "A", "GHOST", 1.0))


def test_level_adjustment_runs_with_no_horizontal_coordinates_at_all():
    # A point used only here doesn't need Easting/Northing -- "this is just
    # a 1D leveling" run shouldn't require them. Same hand-verified line as
    # test_hand_verified_level_line_between_two_benchmarks above, just with
    # every Point constructed without coordinates, to prove the leveling
    # engine never touches them.
    net = LevelNetwork()
    net.points["A"] = Point("A", elevation=100.0, elevation_kind=PointKind.FIXED)
    net.points["B"] = Point("B", elevation=106.0, elevation_kind=PointKind.FIXED)
    net.points["P"] = Point("P", elevation_kind=PointKind.FREE)
    net.add_observation(level_obs("d_AP", "A", "P", 3.01))
    net.add_observation(level_obs("d_PB", "P", "B", 2.98))

    result = LevelAdjustmentEngine(net, project_settings=ProjectSettings()).run()

    assert result.status == LevelAdjustmentStatus.CONVERGED
    assert result.points["P"].elevation == pytest.approx(103.015, abs=1e-6)


# ---------------------------------------------------------------------------
# Project-default std_dev fallback (mirrors test_project_settings.py's
# coverage of the 2D horizontal engine's own fallback).
# ---------------------------------------------------------------------------

def test_missing_std_dev_with_no_project_default_is_reported_cleanly():
    net = LevelNetwork()
    net.points["A"] = Point("A", 0.0, 0.0, elevation=100.0, elevation_kind=PointKind.FIXED)
    net.points["B"] = Point("B", 0.0, 0.0, elevation=106.0, elevation_kind=PointKind.FIXED)
    net.points["P"] = Point("P", 0.0, 0.0, elevation_kind=PointKind.FREE)
    net.add_observation(LevelObservation(id="d_AP", from_point="A", to_point="P", value=2.01, std_dev=None))
    net.add_observation(LevelObservation(id="d_PB", from_point="P", to_point="B", value=3.98, std_dev=None))

    result = LevelAdjustmentEngine(net).run()

    assert result.status == LevelAdjustmentStatus.MISSING_STD_DEV
    assert not result.is_valid
    assert "d_AP" in result.message and "d_PB" in result.message


def test_project_default_level_std_dev_matches_explicit_value():
    def build_net():
        net = LevelNetwork()
        net.points["A"] = Point("A", 0.0, 0.0, elevation=100.0, elevation_kind=PointKind.FIXED)
        net.points["B"] = Point("B", 0.0, 0.0, elevation=106.0, elevation_kind=PointKind.FIXED)
        net.points["P"] = Point("P", 0.0, 0.0, elevation_kind=PointKind.FREE)
        return net

    explicit_net = build_net()
    explicit_net.add_observation(level_obs("d_AP", "A", "P", 2.01, sigma=0.01))
    explicit_net.add_observation(level_obs("d_PB", "P", "B", 3.98, sigma=0.01))
    explicit_result = LevelAdjustmentEngine(explicit_net).run()

    default_net = build_net()
    default_net.add_observation(LevelObservation(id="d_AP", from_point="A", to_point="P", value=2.01, std_dev=None))
    default_net.add_observation(LevelObservation(id="d_PB", from_point="P", to_point="B", value=3.98, std_dev=None))
    settings = ProjectSettings(default_level_std_dev=0.01)
    default_result = LevelAdjustmentEngine(default_net, project_settings=settings).run()

    assert default_result.status == LevelAdjustmentStatus.CONVERGED
    assert default_result.points["P"].elevation == pytest.approx(explicit_result.points["P"].elevation)
    assert default_result.variance_factor.sigma0_squared == pytest.approx(
        explicit_result.variance_factor.sigma0_squared
    )


def test_an_explicit_std_dev_wins_over_the_project_default():
    net = LevelNetwork()
    net.points["A"] = Point("A", 0.0, 0.0, elevation=100.0, elevation_kind=PointKind.FIXED)
    net.points["B"] = Point("B", 0.0, 0.0, elevation=106.0, elevation_kind=PointKind.FIXED)
    net.points["P"] = Point("P", 0.0, 0.0, elevation_kind=PointKind.FREE)
    net.add_observation(level_obs("d_AP", "A", "P", 2.01, sigma=0.01))
    net.add_observation(level_obs("d_PB", "P", "B", 3.98, sigma=0.01))
    # A wildly different default would change the result if it were used --
    # it must not be, since both observations specify their own std_dev.
    settings = ProjectSettings(default_level_std_dev=50.0)

    result = LevelAdjustmentEngine(net, project_settings=settings).run()

    # Both legs carry equal explicit std_dev (0.01), so the +0.01 misclosure
    # (2.01 + 3.98 = 5.99 against a true 6.00 span) splits evenly -- 102.015,
    # not the naive forward-computed 102.01. The point of this test is that
    # this is UNCHANGED by the wildly different default_level_std_dev=50.0,
    # since both observations specify their own std_dev.
    assert result.status == LevelAdjustmentStatus.CONVERGED
    assert result.points["P"].elevation == pytest.approx(102.015, abs=1e-6)


def test_report_does_not_crash_when_an_observation_has_no_explicit_std_dev():
    # Regression: generate_level_report formatted o.std_dev directly with
    # "%.4f", which crashed (TypeError) once std_dev became Optional and a
    # row relies on the project default instead of its own value.
    net = LevelNetwork()
    net.points["A"] = Point("A", 0.0, 0.0, elevation=100.0, elevation_kind=PointKind.FIXED)
    net.points["B"] = Point("B", 0.0, 0.0, elevation=106.0, elevation_kind=PointKind.FIXED)
    net.points["P"] = Point("P", 0.0, 0.0, elevation_kind=PointKind.FREE)
    net.add_observation(LevelObservation(id="d_AP", from_point="A", to_point="P", value=2.01, std_dev=None))
    net.add_observation(level_obs("d_PB", "P", "B", 3.98, sigma=0.01))
    settings = ProjectSettings(default_level_std_dev=0.01)

    result = LevelAdjustmentEngine(net, project_settings=settings).run()
    report = generate_level_report(net, result)

    assert result.status == LevelAdjustmentStatus.CONVERGED
    assert "(default)" in report
    assert "d_AP" in report
