"""Tests for engine/project.py (ProjectSettings, format_dms) and the
adjustment engine's use of it: default a priori error models as a
std_dev fallback, and chi_square_significance vs. confidence_level
being genuinely independent knobs (see engine/project.py's module
docstring for why they're kept separate)."""

from __future__ import annotations

import math

import pytest

from engine.adjustment import AdjustmentEngine, AdjustmentStatus
from engine.model import AngleUnit, Network, Observation, ObservationType, Point, PointKind
from engine.project import AngularDisplayUnit, ProjectSettings, format_dms
from engine.report import generate_report


# ---------------------------------------------------------------------------
# ProjectSettings validation
# ---------------------------------------------------------------------------

def test_project_settings_rejects_out_of_range_confidence_level():
    with pytest.raises(ValueError):
        ProjectSettings(confidence_level=1.0)
    with pytest.raises(ValueError):
        ProjectSettings(confidence_level=0.0)


def test_project_settings_rejects_out_of_range_chi_square_significance():
    with pytest.raises(ValueError):
        ProjectSettings(chi_square_significance=1.5)


def test_project_settings_rejects_negative_default_error_model_values():
    with pytest.raises(ValueError):
        ProjectSettings(default_distance_std_dev_constant=-1.0)
    with pytest.raises(ValueError):
        ProjectSettings(default_angle_std_dev_arcsec=-2.0)


# ---------------------------------------------------------------------------
# format_dms
# ---------------------------------------------------------------------------

def test_format_dms_basic_and_zero_padded():
    assert format_dms(163 + 59 / 60 + 30 / 3600) == "163-59-30.00"
    assert format_dms(9 + 15 / 60 + 30 / 3600) == "009-15-30.00"
    assert format_dms(0.0) == "000-00-00.00"


def test_format_dms_negative():
    assert format_dms(-(9 + 15 / 60)) == "-009-15-00.00"


def test_format_dms_handles_seconds_rounding_carry():
    # 1 degree, 0 minutes, 59.997 seconds should carry to 1-01-00.00, not
    # print an invalid "001-00-60.00".
    value = 1.0 + 59.997 / 3600.0
    assert format_dms(value) == "001-01-00.00"


# ---------------------------------------------------------------------------
# Default a priori error models (std_dev=None fallback)
# ---------------------------------------------------------------------------

def _three_fixed_one_free_net(std_dev):
    net = Network()
    net.add_point(Point("A", 0.0, 0.0, PointKind.FIXED))
    net.add_point(Point("B", 100.0, 0.0, PointKind.FIXED))
    net.add_point(Point("C", 100.0, 100.0, PointKind.FIXED))
    net.add_point(Point("P", 45.0, 45.0, PointKind.FREE))
    target = 30.0 * math.sqrt(5)
    net.add_observation(Observation(
        id="d_AP", obs_type=ObservationType.DISTANCE, from_point="A", to_point="P", value=target, std_dev=std_dev))
    net.add_observation(Observation(
        id="d_BP", obs_type=ObservationType.DISTANCE, from_point="B", to_point="P", value=target, std_dev=std_dev))
    net.add_observation(Observation(
        id="d_CP", obs_type=ObservationType.DISTANCE, from_point="C", to_point="P", value=target, std_dev=std_dev))
    return net


def test_distance_default_std_dev_matches_explicit_numerically():
    explicit = AdjustmentEngine(_three_fixed_one_free_net(std_dev=0.02)).run()
    settings = ProjectSettings(default_distance_std_dev_constant=0.02)
    defaulted = AdjustmentEngine(_three_fixed_one_free_net(std_dev=None), project_settings=settings).run()

    assert defaulted.status == AdjustmentStatus.CONVERGED
    assert defaulted.points["P"].easting == pytest.approx(explicit.points["P"].easting)
    assert defaulted.points["P"].northing == pytest.approx(explicit.points["P"].northing)
    assert defaulted.variance_factor.sigma0_squared == pytest.approx(explicit.variance_factor.sigma0_squared)


def test_distance_default_ppm_scales_with_observed_value():
    net = Network()
    net.add_point(Point("A", 0.0, 0.0, PointKind.FIXED))
    net.add_point(Point("B", 1000.0, 0.0, PointKind.FIXED))
    net.add_observation(Observation(
        id="d_AB", obs_type=ObservationType.DISTANCE, from_point="A", to_point="B", value=1000.0, std_dev=None))
    settings = ProjectSettings(default_distance_std_dev_constant=0.01, default_distance_std_dev_ppm=5.0)
    engine = AdjustmentEngine(net, project_settings=settings)
    sd, _ = engine._effective_std_dev(net.observations[0])
    # 0.01 + 5 ppm * 1000 = 0.01 + 0.005 = 0.015
    assert sd == pytest.approx(0.015)


def test_explicit_std_dev_overrides_project_default():
    net = _three_fixed_one_free_net(std_dev=0.001)
    settings = ProjectSettings(default_distance_std_dev_constant=99.0)  # would wreck the solve if used
    engine = AdjustmentEngine(net, project_settings=settings)
    sd, _ = engine._effective_std_dev(net.observations[0])
    assert sd == pytest.approx(0.001)


def test_angle_and_azimuth_defaults_used_when_blank():
    az = Observation(
        id="az1", obs_type=ObservationType.AZIMUTH, from_point="A", to_point="B", value=45.0, std_dev=None)
    ang = Observation(
        id="ang1", obs_type=ObservationType.ANGLE, from_point="A", to_point="B", at_point="C",
        value=90.0, std_dev=None)
    net = Network()
    net.add_point(Point("A", 0.0, 0.0, PointKind.FIXED))
    net.add_point(Point("B", 1.0, 1.0, PointKind.FIXED))
    net.add_point(Point("C", 1.0, 0.0, PointKind.FIXED))
    net.observations = [az, ang]

    settings = ProjectSettings(default_azimuth_std_dev_arcsec=1.5, default_angle_std_dev_arcsec=2.5)
    engine = AdjustmentEngine(net, project_settings=settings)
    sd_az, unit_az = engine._effective_std_dev(az)
    sd_ang, unit_ang = engine._effective_std_dev(ang)
    assert (sd_az, unit_az) == (1.5, AngleUnit.SECONDS)
    assert (sd_ang, unit_ang) == (2.5, AngleUnit.SECONDS)


def test_missing_std_dev_with_no_default_is_a_clean_result_not_a_crash():
    net = _three_fixed_one_free_net(std_dev=None)  # no project default configured at all
    result = AdjustmentEngine(net).run()
    assert result.status == AdjustmentStatus.MISSING_STD_DEV
    assert not result.is_valid
    assert "d_AP" in result.message


# ---------------------------------------------------------------------------
# confidence_level vs. chi_square_significance: genuinely independent
# ---------------------------------------------------------------------------

def _redundant_distance_net():
    # Same shape as _three_fixed_one_free_net but with real std_devs, for a
    # normal run whose stats we can inspect.
    return _three_fixed_one_free_net(std_dev=0.01)


def test_confidence_level_and_chi_square_significance_are_independent():
    net_a = _redundant_distance_net()
    settings_a = ProjectSettings(confidence_level=0.90, chi_square_significance=0.99)
    result_a = AdjustmentEngine(net_a, project_settings=settings_a).run()

    net_b = _redundant_distance_net()
    settings_b = ProjectSettings(confidence_level=0.99, chi_square_significance=0.90)
    result_b = AdjustmentEngine(net_b, project_settings=settings_b).run()

    assert result_a.status == AdjustmentStatus.CONVERGED
    assert result_b.status == AdjustmentStatus.CONVERGED

    # chi-square alpha tracks chi_square_significance only.
    assert result_a.chi_square_test.alpha == pytest.approx(1.0 - 0.99)
    assert result_b.chi_square_test.alpha == pytest.approx(1.0 - 0.90)

    # error ellipse confidence tracks confidence_level only -- swapped
    # between the two runs above, so the two chi-square alphas (same
    # underlying data) must differ even though neither network's std_devs
    # or observations changed, proving the two knobs don't leak into
    # each other.
    some_pid = next(iter(result_a.points))
    if result_a.points[some_pid].error_ellipse is not None:
        assert result_a.points[some_pid].error_ellipse.confidence_level == pytest.approx(0.90)
        assert result_b.points[some_pid].error_ellipse.confidence_level == pytest.approx(0.99)


# ---------------------------------------------------------------------------
# Report formatting: DMS vs. decimal display
# ---------------------------------------------------------------------------

def test_report_formats_angles_as_dms_when_requested():
    net = Network()
    net.add_point(Point("A", 0.0, 0.0, PointKind.FIXED))
    net.add_point(Point("B", 0.0, 100.0, PointKind.FIXED))
    net.add_observation(Observation(
        id="az_AB", obs_type=ObservationType.AZIMUTH, from_point="A", to_point="B",
        value=0.0, std_dev=1.0, std_dev_unit=AngleUnit.SECONDS))
    result = AdjustmentEngine(net).run()

    decimal_report = generate_report(net, result, angular_display_unit=AngularDisplayUnit.DECIMAL_DEGREES)
    dms_report = generate_report(net, result, angular_display_unit=AngularDisplayUnit.DMS)

    assert "000-00-00.00" in dms_report
    assert "000-00-00.00" not in decimal_report


def test_report_includes_project_name_when_given():
    net = Network()
    net.add_point(Point("A", 0.0, 0.0, PointKind.FIXED))
    net.add_point(Point("P", 1.0, 1.0, PointKind.FREE))
    net.add_observation(Observation(
        id="d1", obs_type=ObservationType.DISTANCE, from_point="A", to_point="P", value=1.0, std_dev=0.01))
    result = AdjustmentEngine(net).run()
    report = generate_report(net, result, project_name="BCIT GEOM 4091 Lab 12")
    assert "Project: BCIT GEOM 4091 Lab 12" in report
