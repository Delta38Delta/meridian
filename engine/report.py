"""Plain-text adjustment report generation.

The report is the traceability artifact: given the inputs and this
report, another professional should be able to reproduce every number
without re-running the software. It never describes a non-converged or
datum-deficient result as "adjusted coordinates".
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .adjustment import AdjustmentEngine, AdjustmentResult, AdjustmentStatus
from .leveling import LevelAdjustmentResult, LevelAdjustmentStatus, LevelNetwork
from .model import Network, ObservationType, PointKind
from .project import AngularDisplayUnit, LinearUnit, ProjectSettings, format_dms
from .stats import ChiSquareTestResult, global_chi_square_test, precision_scale

_OBS_LABEL = {
    ObservationType.DISTANCE: "Distance",
    ObservationType.AZIMUTH: "Azimuth",
    ObservationType.ANGLE: "Angle",
}


_LINEAR_UNIT_LABEL = {
    LinearUnit.METERS: "meters (m)",
    LinearUnit.FEET: "feet (ft)",
    LinearUnit.US_SURVEY_FEET: "US survey feet (usft)",
}


def _fmt(x, digits=4):
    if x is None:
        return "n/a"
    return f"{x:.{digits}f}"


def _fmt_obs_value(
    value: float, obs_type: ObservationType, angular_display_unit: AngularDisplayUnit, digits: int = 5
) -> str:
    """DISTANCE is always decimal (it's a linear value, not an angle).
    AZIMUTH/ANGLE values (and residuals -- same unit) are rendered in
    DDD-MM-SS when the project's angular_display_unit says so; decimal
    degrees otherwise. This is display formatting only -- the adjustment
    itself always works in radians regardless of this setting."""
    if obs_type != ObservationType.DISTANCE and angular_display_unit == AngularDisplayUnit.DMS:
        return format_dms(value)
    return f"{value:.{digits}f}"


def _setting(value: float | None, unit: str = "", note: str = "") -> str:
    if value is None:
        return "not set"
    number = np.format_float_positional(value, precision=6, fractional=False, trim="-")
    return " ".join(part for part in (number, unit, note) if part)


def _heading(project: ProjectSettings) -> list[str]:
    return [
        *([f"Project: {project.name}"] if project.name else []),
        f"Linear unit: {_LINEAR_UNIT_LABEL[project.linear_unit]}",
    ]


def adjustment_settings(project: ProjectSettings, engine: AdjustmentEngine) -> list[str]:
    """The Settings screen as used for this run, for the top of the 2D report.
    Without it, a std dev listed as "(default)" could not be reproduced."""
    unit = project.linear_unit.value
    direction = project.instrument_direction_std_dev_arcsec
    angle, azimuth, source = project.default_angle_std_dev_arcsec, project.default_azimuth_std_dev_arcsec, ""
    if direction is not None:  # takes over from the two flat defaults, see engine/project.py
        angle, azimuth, source = direction * 2 ** 0.5, direction, "(from the direction std dev)"
    dms = project.angular_display_unit == AngularDisplayUnit.DMS
    lines = [
        "-- Project settings --",
        *_heading(project),
        f"Angles: {'DDD-MM-SS' if dms else 'decimal degrees'}",
        f"Confidence level (error ellipses): {project.confidence_level:.0%}",
        f"Chi-square significance: {project.chi_square_significance:.0%}",
        f"Coordinate tolerance: {_setting(engine.coord_tol, unit)}",
        f"Max iterations: {engine.max_iterations}",
        "Instrument profile:",
        f"  Direction std dev, single-face: {_setting(direction, 'arcsec')}",
        f"  Centering/setup error: {_setting(project.instrument_centering_std_dev, unit)}",
        'Default std devs, used where a row says "(default)":',
        f"  Distance constant: {_setting(project.default_distance_std_dev_constant, unit)}",
        f"  Distance PPM: {_setting(project.default_distance_std_dev_ppm)}",
        f"  Angle: {_setting(angle, 'arcsec', source)}",
        f"  Azimuth: {_setting(azimuth, 'arcsec', source)}",
    ]
    if project.instrument_centering_std_dev:
        lines.append("  The centering/setup error is added to each of these.")
    return lines


def level_settings(project: ProjectSettings) -> list[str]:
    """As adjustment_settings(), with only the settings leveling uses."""
    return [
        "-- Project settings --",
        *_heading(project),
        f"Chi-square significance: {project.chi_square_significance:.0%}",
        f'Default std dev, used where a row says "(default)": '
        f"{_setting(project.default_level_std_dev, project.linear_unit.value)}",
    ]


def _precision_note(result) -> str:
    if precision_scale(result.variance_factor, result.chi_square_test) == 1.0:
        return "Std devs below come from the stated observation precisions (not scaled)."
    factor = result.variance_factor.sigma0_squared ** 0.5
    return f"NOTE: chi-square test failed high, so std devs below are scaled up by the total error factor ({factor:.3f})."


def _chi_square_verdict(cs: ChiSquareTestResult) -> str:
    if cs.passed:
        return "PASSED -- consistent with stated observation precisions"
    side = "LOW" if cs.statistic < cs.lower_critical else "HIGH"
    return f"FAILED {side} -- see 'Why the chi-square test failed' at the top"


@dataclass
class FailureExplanation:
    """Why a chi-square test failed, for the report and the results screen."""

    lines: list[str] = field(default_factory=list)     # empty: the test passed or was not run
    suspects: list[str] = field(default_factory=list)  # 1 id: the likely cause; 2-3: possible causes


def _explain_failure(result, residual_text, retest=None) -> FailureExplanation:
    """residual_text(obr) formats a residual with its unit.

    Leaving one observation out lowers the weighted sum of squares by
    v^2/qvv (StandardizedResidual.wss_drop). That is exact for leveling, which is linear. In 2D a large blunder makes it
    badly wrong, so there it only picks the leading candidates, and
    retest(observation_id) re-runs the adjustment without each of them."""
    cs = result.chi_square_test
    if cs is None or not cs.applicable or cs.passed:
        return FailureExplanation()
    if cs.statistic < cs.lower_critical:
        return FailureExplanation([
            f"FAILED LOW: the statistic is {cs.statistic:.2f}, below the lower limit of {cs.lower_critical:.2f}.",
            "The observations agree better than their std devs say they should.",
            "This does not point to a blunder. The std devs you entered are probably too large.",
        ])

    lines = [
        f"FAILED HIGH: the statistic is {cs.statistic:.2f}, above the upper limit of {cs.upper_critical:.2f}.",
        "The observations disagree by more than their std devs allow.",
    ]
    dof = cs.degrees_of_freedom - 1
    if dof == 0:
        return FailureExplanation(lines + [
            "With only 1 degree of freedom, the data cannot show which observation is at fault.",
            "Check them all, or add another observation.",
        ])

    without = []  # (test result with this observation left out, observation), smallest statistic first
    for obr in result.observations:
        sr = obr.standardized_residual
        if obr.enabled and sr and sr.wss_drop is not None:
            wss = max(cs.statistic - sr.wss_drop, 0.0)
            test = global_chi_square_test(wss, dof, cs.alpha)
            without.append((test, obr))
    without.sort(key=lambda item: item[0].statistic)
    if retest:
        # 4 is enough to tell "one", "two or three" and "none stands out" apart.
        without[:4] = [(retest(obr.id) or test, obr) for test, obr in without[:4]]
        without.sort(key=lambda item: item[0].statistic)
    suspects = [(test, obr) for test, obr in without if test.statistic <= test.upper_critical]

    if len(suspects) == 1:
        test, obr = suspects[0]
        lines += [
            f"Most likely cause: {obr.id} (residual {residual_text(obr)}).",
            f"Without {obr.id} the statistic would be about {test.statistic:.2f}, under the limit of "
            f"{test.upper_critical:.2f}.",
            "No other single observation explains the failure.",
            f"Check {obr.id} against the field notes before excluding it.",
        ]
    elif 2 <= len(suspects) <= 3:
        names = ", ".join(f"{obr.id} (residual {residual_text(obr)})" for _, obr in suspects)
        lines += [
            f"Possible causes, most likely first: {names}.",
            "Leaving out any one of these would bring the statistic under the limit, so check each of them.",
        ]
    elif suspects:
        lines.append("No single observation stands out. The std devs may be slightly too small.")
    elif without:
        test, obr = without[0]
        lines += [
            f"Largest effect: {obr.id} (residual {residual_text(obr)}), but it does not explain the failure alone.",
            f"Without it the statistic would still be about {test.statistic:.2f}, over the limit of "
            f"{test.upper_critical:.2f}.",
            "Look for more than one bad observation, or std devs that are too small.",
        ]
    return FailureExplanation(lines, [obr.id for _, obr in suspects] if len(suspects) <= 3 else [])


def explain_adjustment(
    network: Network,
    result: AdjustmentResult,
    angular_display_unit: AngularDisplayUnit = AngularDisplayUnit.DMS,
    linear_unit: LinearUnit = LinearUnit.METERS,
    engine: AdjustmentEngine | None = None,
) -> FailureExplanation:
    """engine: the one that produced `result`, needed if it used non-default settings."""
    def residual_text(obr):
        text = _fmt_obs_value(obr.residual, obr.obs_type, angular_display_unit)
        if obr.obs_type == ObservationType.DISTANCE:
            return f"{text} {linear_unit.value}"
        return text if angular_display_unit == AngularDisplayUnit.DMS else f"{text} deg"

    return _explain_failure(result, residual_text, (engine or AdjustmentEngine(network)).chi_square_without)


def explain_level_adjustment(
    result: LevelAdjustmentResult, linear_unit: LinearUnit = LinearUnit.METERS
) -> FailureExplanation:
    return _explain_failure(result, lambda obr: f"{obr.residual:.5f} {linear_unit.value}")


def _failure_section(explanation: FailureExplanation) -> list[str]:
    return ["-- Why the chi-square test failed --", *explanation.lines, ""] if explanation.lines else []


def _flag_text(obr, explanation: FailureExplanation) -> str:
    sr = obr.standardized_residual
    parts = ["FLAGGED"] if sr and sr.flagged else []
    if obr.id in explanation.suspects:
        parts.append("most likely cause" if len(explanation.suspects) == 1 else "possible cause")
    return ", ".join(parts)


def generate_report(
    network: Network,
    result: AdjustmentResult,
    title: str = "Survey Network Adjustment Report",
    project_name: str = "",
    angular_display_unit: AngularDisplayUnit = AngularDisplayUnit.DMS,
    linear_unit: LinearUnit = LinearUnit.METERS,
    explanation: FailureExplanation | None = None,
    settings: list[str] | None = None,
) -> str:
    """explanation: from explain_adjustment(); worked out here if not given.
    settings: from adjustment_settings(); replaces the short heading."""
    if explanation is None:
        explanation = explain_adjustment(network, result, angular_display_unit, linear_unit)
    lines: list[str] = []
    w = lines.append

    w("=" * len(title))
    w(title)
    w("=" * len(title))
    if settings:
        lines += settings
    else:
        lines += _heading(ProjectSettings(name=project_name, linear_unit=linear_unit))
        w(f"Angles: {'DDD-MM-SS' if angular_display_unit == AngularDisplayUnit.DMS else 'decimal degrees'}")
    w("")
    w(f"Status: {result.status.value}")
    w(f"Message: {result.message}")
    w("")

    lines += _failure_section(explanation)

    w("-- Input points --")
    w(f"{'id':<15}{'kind':<8}{'easting':>14}{'northing':>14}{'ctrl std':>10}  description")
    for pid, p in sorted(network.points.items()):
        ctrl_std = f"{p.std_dev:.4f}" if p.std_dev is not None else ""
        w(f"{pid:<15}{p.kind.value:<8}{p.easting:>14.4f}{p.northing:>14.4f}{ctrl_std:>10}  {p.description}")
    n_constrained = sum(1 for p in network.points.values() if p.std_dev is not None)
    if n_constrained:
        w("")
        w(
            f"Note: {n_constrained} fixed point(s) have a control std dev ('ctrl std') -- these are "
            "CONSTRAINED, not held exactly: their coordinates are adjustable, pulled back toward the "
            "given value with that weight, and their own uncertainty feeds the statistics below."
        )
    w("")

    w("-- Input observations --")
    w(f"{'id':<15}{'type':<15}{'at':<8}{'from':<8}{'to':<8}{'value':>14}{'std dev':>12}  unit")
    for o in network.observations:
        unit = linear_unit.value if o.obs_type == ObservationType.DISTANCE else o.std_dev_unit.value
        value_str = _fmt_obs_value(o.value, o.obs_type, angular_display_unit)
        # 1 arcsec is 0.00028 deg, so 4 decimals would lose most of a degree value.
        decimals = 7 if unit == "deg" else 4
        std_dev_str = f"{o.std_dev:.{decimals}f}" if o.std_dev is not None else "(default)"
        suffix = "  [DISABLED -- excluded from adjustment]" if not o.enabled else ""
        # Angles are listed At-From-To (station, backsight, foresight) as on screen
        # and in Star*Net; Observation holds those as from_point, to_point, at_point.
        at, from_, to = ("", o.from_point, o.to_point)
        if o.obs_type == ObservationType.ANGLE:
            at, from_, to = o.from_point, o.to_point, o.at_point
        w(
            f"{o.id:<15}{_OBS_LABEL[o.obs_type]:<15}{at:<8}{from_:<8}{to:<8}"
            f"{value_str:>14}{std_dev_str:>12}  {unit}{suffix}"
        )
    w("")

    n_disabled = sum(1 for o in network.observations if not o.enabled)
    if n_disabled:
        w(f"Note: {n_disabled} of {len(network.observations)} observations are disabled and were excluded "
          "from the adjustment below (kept, not deleted).")
        w("")

    if result.connectivity and not result.connectivity.is_connected:
        w("-- Connectivity --")
        w(f"Unreachable free points: {', '.join(result.connectivity.unreachable_free_points)}")
        w("")

    if result.redundancy:
        w("-- Redundancy --")
        w(f"Observations: {result.redundancy.n_observations}")
        if n_constrained:
            w(
                f"  (includes {2 * n_constrained} control pseudo-observation(s) -- one E and one N "
                f"per constrained fixed point -- not listed above under 'Input observations')"
            )
        w(f"Unknowns:     {result.redundancy.n_unknowns}")
        w(f"Degrees of freedom (redundancy): {result.redundancy.degrees_of_freedom}")
        w("")

    if result.rank and result.rank.rank_deficient:
        w("-- Rank check --")
        w(f"Rank-deficient by {result.rank.deficiency} (rank {result.rank.rank} of {result.rank.n_unknowns}).")
        w("Likely a datum defect (insufficient fixed control, or missing distance/azimuth to fix orientation/scale).")
        w("")

    if result.convergence_history:
        w("-- Convergence history --")
        for rec in result.convergence_history:
            w(f"  iteration {rec.iteration}: max|correction| = {rec.max_abs_correction:.8f}")
        w("")

    if result.status != AdjustmentStatus.CONVERGED:
        w("No valid adjustment was produced. Coordinates below (if any) are NOT a solution.")
        w("")
        return "\n".join(lines)

    w("-- Adjusted coordinates --")
    w(_precision_note(result))
    w(
        f"{'id':<15}{'kind':<10}{'easting':>14}{'northing':>14}{'corr E':>12}{'corr N':>12}"
        f"{'std E':>10}{'std N':>10}"
    )
    for pid in sorted(result.points):
        pr = result.points[pid]
        if pr.correction_e is None:
            # Hard-fixed: no unknown column, held exactly (v1 original behavior).
            w(f"{pid:<15}{'fixed':<10}{pr.easting:>14.4f}{pr.northing:>14.4f}{'':>12}{'':>12}{'':>10}{'':>10}")
        else:
            kind_label = "constrained" if pr.kind == PointKind.FIXED else "free"
            w(
                f"{pid:<15}{kind_label:<10}{pr.easting:>14.4f}{pr.northing:>14.4f}"
                f"{pr.correction_e:>12.4f}{pr.correction_n:>12.4f}"
                f"{_fmt(pr.std_dev_e, 4):>10}{_fmt(pr.std_dev_n, 4):>10}"
            )
    w("")

    w(f"-- Error ellipses (confidence level shown per point) --")
    for pid in sorted(result.points):
        pr = result.points[pid]
        if pr.error_ellipse is None:
            continue
        el = pr.error_ellipse
        azimuth = (
            format_dms(el.azimuth_of_major_axis_deg)
            if angular_display_unit == AngularDisplayUnit.DMS
            else f"{el.azimuth_of_major_axis_deg:.2f} deg"
        )
        flag = "" if el.applicable else "  [NOTE: " + el.note + "]"
        w(
            f"  {pid}: semi-major={el.semi_major:.4f}, semi-minor={el.semi_minor:.4f}, "
            f"azimuth of major axis={azimuth}, "
            f"confidence={el.confidence_level:.0%}{flag}"
        )
    w("")

    w("-- Adjusted observations and residuals --")
    w(f"{'id':<15}{'type':<15}{'observed':>14}{'computed':>14}{'residual':>15}{'StdRes':>12}  flag")
    for obr in result.observations:
        observed_str = _fmt_obs_value(obr.observed_value, obr.obs_type, angular_display_unit)
        computed_str = _fmt_obs_value(obr.computed_value, obr.obs_type, angular_display_unit)
        residual_str = _fmt_obs_value(obr.residual, obr.obs_type, angular_display_unit)
        if not obr.enabled:
            w(
                f"{obr.id:<15}{_OBS_LABEL[obr.obs_type]:<15}{observed_str:>14}"
                f"{computed_str:>14}{residual_str:>15}{'n/a':>12}  DISABLED (not used)"
            )
            continue
        sr = obr.standardized_residual
        std_val = _fmt(sr.standardized_value, 2) if sr else "n/a"
        flag = _flag_text(obr, explanation)
        w(
            f"{obr.id:<15}{_OBS_LABEL[obr.obs_type]:<15}{observed_str:>14}"
            f"{computed_str:>14}{residual_str:>15}{std_val:>12}  {flag}"
        )
    w("")

    if result.variance_factor:
        vf = result.variance_factor
        w("-- Variance factor --")
        w(f"Weighted sum of squared residuals: {vf.weighted_sum_of_squares:.6f}")
        w(f"Degrees of freedom: {vf.degrees_of_freedom}")
        if vf.applicable:
            w(f"Estimated variance factor (sigma0^2): {vf.sigma0_squared:.6f}")
            w(f"Total error factor (sigma0): {vf.sigma0_squared ** 0.5:.6f}")
        else:
            w("Estimated variance factor: not applicable (degrees of freedom <= 0).")
        w("")

    if result.chi_square_test:
        cs = result.chi_square_test
        w("-- Global chi-square consistency test --")
        if cs.applicable:
            w(f"Statistic (WSS): {cs.statistic:.6f}, dof={cs.degrees_of_freedom}, alpha={cs.alpha:g}")
            w(f"Acceptance interval: [{cs.lower_critical:.4f}, {cs.upper_critical:.4f}]")
            w(f"Result: {_chi_square_verdict(cs)}")
        else:
            w(f"Not applicable: {cs.note}")
        w("")

    w(
        "NOTE: standardized-residual flags and the global chi-square test are statistical "
        "indicators under the stated observation precisions. They require professional "
        "judgement to interpret, do not by themselves prove any single observation is wrong, "
        "and this adjustment does not independently verify the accuracy of the supplied fixed "
        "control coordinates."
    )

    return "\n".join(lines)


def generate_level_report(
    network: LevelNetwork,
    result: LevelAdjustmentResult,
    title: str = "Leveling Network Adjustment Report",
    project_name: str = "",
    linear_unit: LinearUnit = LinearUnit.METERS,
    explanation: FailureExplanation | None = None,
    settings: list[str] | None = None,
) -> str:
    """Report for the separate 1D differential-leveling adjustment
    (engine/leveling.py) -- same traceability intent as generate_report
    above, reshaped for a single scalar unknown (elevation) per point
    instead of (E, N), and with no iteration/convergence history (this
    solve is exactly linear, not iterative -- see leveling.py).
    settings: from level_settings(); replaces the short heading."""
    if explanation is None:
        explanation = explain_level_adjustment(result, linear_unit)
    lines: list[str] = []
    w = lines.append

    w("=" * len(title))
    w(title)
    w("=" * len(title))
    lines += settings or _heading(ProjectSettings(name=project_name, linear_unit=linear_unit))
    w("")
    w(f"Status: {result.status.value}")
    w(f"Message: {result.message}")
    w("")
    lines += _failure_section(explanation)

    w("-- Input points (leveling network) --")
    w(f"{'id':<15}{'elev. kind':<12}{'elevation':>14}{'ctrl std':>10}  description")
    for pid, p in sorted(network.points.items()):
        ctrl_std = f"{p.elevation_std_dev:.4f}" if p.elevation_std_dev is not None else ""
        elev = f"{p.elevation:.4f}" if p.elevation is not None else ""
        w(f"{pid:<15}{p.elevation_kind.value:<12}{elev:>14}{ctrl_std:>10}  {p.description}")
    n_constrained = sum(1 for p in network.points.values() if p.elevation_std_dev is not None)
    if n_constrained:
        w("")
        w(
            f"Note: {n_constrained} benchmark(s) have a control std dev ('ctrl std') -- these are "
            "CONSTRAINED, not held exactly: elevation is adjustable, pulled back toward the given "
            "value with that weight, and its own uncertainty feeds the statistics below."
        )
    w("")

    w("-- Input height-difference observations --")
    w(f"{'id':<15}{'from':<8}{'to':<8}{'value':>14}{'std dev':>12}")
    for o in network.observations:
        std_dev_str = f"{o.std_dev:.4f}" if o.std_dev is not None else "(default)"
        suffix = "  [DISABLED -- excluded from adjustment]" if not o.enabled else ""
        w(f"{o.id:<15}{o.from_point:<8}{o.to_point:<8}{o.value:>14.5f}{std_dev_str:>12}{suffix}")
    w("")

    n_disabled = sum(1 for o in network.observations if not o.enabled)
    if n_disabled:
        w(f"Note: {n_disabled} of {len(network.observations)} observations are disabled and were excluded "
          "from the adjustment below (kept, not deleted).")
        w("")

    if result.connectivity and not result.connectivity.is_connected:
        w("-- Connectivity --")
        w(f"Unreachable free points: {', '.join(result.connectivity.unreachable_free_points)}")
        w("")

    if result.redundancy:
        w("-- Redundancy --")
        w(f"Observations: {result.redundancy.n_observations}")
        if n_constrained:
            w(f"  (includes {n_constrained} control pseudo-observation(s), not listed above)")
        w(f"Unknowns:     {result.redundancy.n_unknowns}")
        w(f"Degrees of freedom (redundancy): {result.redundancy.degrees_of_freedom}")
        w("")

    if result.rank and result.rank.rank_deficient:
        w("-- Rank check --")
        w(f"Rank-deficient by {result.rank.deficiency} (rank {result.rank.rank} of {result.rank.n_unknowns}).")
        w("Likely a datum defect: no fixed benchmark reachable to anchor absolute elevation.")
        w("")

    if result.status != LevelAdjustmentStatus.CONVERGED:
        w("No valid adjustment was produced. Elevations below (if any) are NOT a solution.")
        w("")
        return "\n".join(lines)

    w("-- Adjusted elevations --")
    w(_precision_note(result))
    w(f"{'id':<15}{'elev. kind':<12}{'elevation':>14}{'correction':>12}{'std dev':>10}")
    for pid in sorted(result.points):
        pr = result.points[pid]
        # Hard-fixed (no unknown column) is NOT the same thing as
        # "correction is None" here: unlike the 2D engine, a leveling FREE
        # point commonly has no a priori elevation to compute a correction
        # against (it's unknown by definition), so correction is also None
        # for that -- genuinely different -- case. Check the real rule
        # directly against the input point instead of inferring it.
        input_point = network.points[pid]
        is_hard_fixed = input_point.elevation_kind == PointKind.FIXED and input_point.elevation_std_dev is None
        if is_hard_fixed:
            w(f"{pid:<15}{'fixed':<12}{pr.elevation:>14.4f}{'':>12}{'':>10}")
        else:
            kind_label = "constrained" if pr.elevation_kind == PointKind.FIXED else "free"
            correction = _fmt(pr.correction, 4) if pr.correction is not None else "n/a"
            w(
                f"{pid:<15}{kind_label:<12}{pr.elevation:>14.4f}{correction:>12}"
                f"{_fmt(pr.std_dev, 4):>10}"
            )
    w("")

    w("-- Adjusted observations and residuals --")
    w(f"{'id':<15}{'observed':>14}{'computed':>14}{'residual':>12}{'StdRes':>12}  flag")
    for obr in result.observations:
        if not obr.enabled:
            w(
                f"{obr.id:<15}{obr.observed_value:>14.5f}{obr.computed_value:>14.5f}"
                f"{obr.residual:>12.5f}{'n/a':>12}  DISABLED (not used)"
            )
            continue
        sr = obr.standardized_residual
        std_val = _fmt(sr.standardized_value, 2) if sr else "n/a"
        flag = _flag_text(obr, explanation)
        w(
            f"{obr.id:<15}{obr.observed_value:>14.5f}{obr.computed_value:>14.5f}"
            f"{obr.residual:>12.5f}{std_val:>12}  {flag}"
        )
    w("")

    if result.variance_factor:
        vf = result.variance_factor
        w("-- Variance factor --")
        w(f"Weighted sum of squared residuals: {vf.weighted_sum_of_squares:.6f}")
        w(f"Degrees of freedom: {vf.degrees_of_freedom}")
        if vf.applicable:
            w(f"Estimated variance factor (sigma0^2): {vf.sigma0_squared:.6f}")
            w(f"Total error factor (sigma0): {vf.sigma0_squared ** 0.5:.6f}")
        else:
            w("Estimated variance factor: not applicable (degrees of freedom <= 0).")
        w("")

    if result.chi_square_test:
        cs = result.chi_square_test
        w("-- Global chi-square consistency test --")
        if cs.applicable:
            w(f"Statistic (WSS): {cs.statistic:.6f}, dof={cs.degrees_of_freedom}, alpha={cs.alpha:g}")
            w(f"Acceptance interval: [{cs.lower_critical:.4f}, {cs.upper_critical:.4f}]")
            w(f"Result: {_chi_square_verdict(cs)}")
        else:
            w(f"Not applicable: {cs.note}")
        w("")

    w(
        "NOTE: standardized-residual flags and the global chi-square test are statistical "
        "indicators under the stated observation precisions. They require professional "
        "judgement to interpret, do not by themselves prove any single observation is wrong, "
        "and this adjustment does not independently verify the accuracy of the supplied fixed "
        "benchmark elevations."
    )

    return "\n".join(lines)
