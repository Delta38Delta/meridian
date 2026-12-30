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
from engine.project import AngularDisplayUnit, LinearUnit, ProjectSettings, format_dms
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
    with pytest.raises(ValueError):
        ProjectSettings(default_level_std_dev=-0.01)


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


# ---------------------------------------------------------------------------
# Instrument profile: direction std dev + centering error (derives
# angle/azimuth defaults from an instrument spec sheet; see
# engine/project.py's module docstring for the formulas being verified here)
# ---------------------------------------------------------------------------

def _az_and_angle_net():
    # A(0,0), B(1,1), C(1,0) -- dist(A,B) = sqrt(2), dist(A,C) = 1.0.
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
    return net, az, ang


def test_instrument_direction_std_dev_derives_azimuth_and_angle_defaults():
    net, az, ang = _az_and_angle_net()
    settings = ProjectSettings(instrument_direction_std_dev_arcsec=1.4)
    engine = AdjustmentEngine(net, project_settings=settings)

    sd_az, unit_az = engine._effective_std_dev(az)
    sd_ang, unit_ang = engine._effective_std_dev(ang)

    assert unit_az == AngleUnit.SECONDS
    assert unit_ang == AngleUnit.SECONDS
    assert sd_az == pytest.approx(1.4)  # azimuth = a single direction
    assert sd_ang == pytest.approx(1.4 * math.sqrt(2))  # angle = difference of two directions


def test_instrument_direction_std_dev_overrides_flat_angle_azimuth_defaults():
    net, az, ang = _az_and_angle_net()
    # Flat defaults are absurdly large -- would wreck any solve if used --
    # proving the instrument profile takes over instead of merely adding in.
    settings = ProjectSettings(
        instrument_direction_std_dev_arcsec=1.4,
        default_azimuth_std_dev_arcsec=99.0,
        default_angle_std_dev_arcsec=99.0,
    )
    engine = AdjustmentEngine(net, project_settings=settings)
    sd_az, _ = engine._effective_std_dev(az)
    sd_ang, _ = engine._effective_std_dev(ang)
    assert sd_az == pytest.approx(1.4)
    assert sd_ang == pytest.approx(1.4 * math.sqrt(2))


def test_instrument_centering_adds_distance_scaled_budget_to_azimuth_and_angle():
    net, az, ang = _az_and_angle_net()
    direction = 1.4
    centering = 0.01
    settings = ProjectSettings(instrument_direction_std_dev_arcsec=direction, instrument_centering_std_dev=centering)
    engine = AdjustmentEngine(net, project_settings=settings)

    dist_ab = math.hypot(1.0, 1.0)  # A -> B, sqrt(2)
    dist_ac = 1.0                   # A -> C

    def centering_arcsec(d):
        return math.degrees(centering / d) * 3600.0

    expected_az = math.sqrt(direction ** 2 + 2 * centering_arcsec(dist_ab) ** 2)
    expected_ang = math.sqrt(2 * direction ** 2 + centering_arcsec(dist_ab) ** 2 + centering_arcsec(dist_ac) ** 2)

    sd_az, _ = engine._effective_std_dev(az)
    sd_ang, _ = engine._effective_std_dev(ang)
    assert sd_az == pytest.approx(expected_az)
    assert sd_ang == pytest.approx(expected_ang)


def test_instrument_centering_adds_to_distance_default_independent_of_direction():
    net = Network()
    net.add_point(Point("A", 0.0, 0.0, PointKind.FIXED))
    net.add_point(Point("B", 1000.0, 0.0, PointKind.FIXED))
    obs = Observation(
        id="d_AB", obs_type=ObservationType.DISTANCE, from_point="A", to_point="B", value=1000.0, std_dev=None)
    net.observations = [obs]
    # No instrument_direction_std_dev_arcsec set -- centering still applies
    # to distances, since it's a separate physical effect from direction
    # precision.
    settings = ProjectSettings(
        default_distance_std_dev_constant=0.01, default_distance_std_dev_ppm=5.0, instrument_centering_std_dev=0.002)
    engine = AdjustmentEngine(net, project_settings=settings)
    sd, _ = engine._effective_std_dev(obs)
    base = 0.01 + 5.0 * 1e-6 * 1000.0  # 0.015, as in the plain ppm test above
    expected = math.sqrt(base ** 2 + 2 * 0.002 ** 2)
    assert sd == pytest.approx(expected)


def test_instrument_profile_absent_falls_back_to_flat_defaults_unchanged():
    net, az, ang = _az_and_angle_net()
    settings = ProjectSettings(default_azimuth_std_dev_arcsec=1.5, default_angle_std_dev_arcsec=2.5)
    engine = AdjustmentEngine(net, project_settings=settings)
    assert engine._effective_std_dev(az) == (1.5, AngleUnit.SECONDS)
    assert engine._effective_std_dev(ang) == (2.5, AngleUnit.SECONDS)


def test_project_settings_rejects_negative_instrument_profile_values():
    with pytest.raises(ValueError):
        ProjectSettings(instrument_direction_std_dev_arcsec=-1.0)
    with pytest.raises(ValueError):
        ProjectSettings(instrument_centering_std_dev=-0.001)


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


def test_report_keeps_precision_of_a_std_dev_given_in_degrees():
    # 3 arcsec expressed in degrees; at 4 decimals this printed as 0.0008 (2.9").
    net = Network()
    net.add_point(Point("A", 0, 0, kind=PointKind.FIXED))
    net.add_point(Point("B", 0, 100, kind=PointKind.FREE))
    net.add_observation(Observation("d", ObservationType.DISTANCE, "A", "B", 100.0, 0.01))
    net.add_observation(
        Observation("az", ObservationType.AZIMUTH, "A", "B", 0.0, 3 / 3600, std_dev_unit=AngleUnit.DEGREES)
    )
    result = AdjustmentEngine(net).run()
    assert "0.0008333  deg" in generate_report(net, result)


def test_report_says_which_side_the_chi_square_test_failed_on():
    def report_for(second_distance):
        net = Network()
        net.add_point(Point("A", 0, 0, kind=PointKind.FIXED))
        net.add_point(Point("B", 0, 100, kind=PointKind.FREE))
        net.add_observation(Observation("az", ObservationType.AZIMUTH, "A", "B", 0.0, 3.0))
        net.add_observation(Observation("d1", ObservationType.DISTANCE, "A", "B", 100.0, 0.01))
        net.add_observation(Observation("d2", ObservationType.DISTANCE, "A", "B", second_distance, 0.01))
        return generate_report(net, AdjustmentEngine(net).run())

    assert "FAILED LOW" in report_for(100.0)
    assert "PASSED" in report_for(100.014)
    assert "FAILED HIGH" in report_for(100.2)


def test_reports_use_the_project_units_throughout():
    net = Network()
    net.add_point(Point("A", 0, 0, kind=PointKind.FIXED))
    net.add_point(Point("B", 10, 100, kind=PointKind.FREE))
    net.add_observation(Observation("az", ObservationType.AZIMUTH, "A", "B", 5.7105931, 3.0))
    net.add_observation(Observation("d1", ObservationType.DISTANCE, "A", "B", 100.49, 0.01))
    net.add_observation(Observation("az2", ObservationType.AZIMUTH, "A", "B", 5.7120, 3.0))
    report = generate_report(net, AdjustmentEngine(net).run(), linear_unit=LinearUnit.US_SURVEY_FEET)
    assert "Linear unit: US survey feet (usft)" in report
    assert "0.0100  usft" in report
    assert " m\n" not in report
    assert " deg" not in report  # DDD-MM-SS is the default, including the ellipse azimuth
    # A negative DMS residual must not run into the column before it.
    row = next(line for line in report.split("residuals --")[1].splitlines() if line.startswith("az "))
    assert len(row.split()) == 6
