"""Plain-text adjustment report generation.

The report is the traceability artifact: given the inputs and this
report, another professional should be able to reproduce every number
without re-running the software. It never describes a non-converged or
datum-deficient result as "adjusted coordinates".
"""

from __future__ import annotations

from .adjustment import AdjustmentResult, AdjustmentStatus
from .leveling import LevelAdjustmentResult, LevelAdjustmentStatus, LevelNetwork
from .model import Network, ObservationType, PointKind
from .project import AngularDisplayUnit, LinearUnit, format_dms
from .stats import ChiSquareTestResult, precision_scale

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


def _precision_note(result) -> str:
    if precision_scale(result.variance_factor, result.chi_square_test) == 1.0:
        return "Std devs below come from the stated observation precisions (not scaled)."
    factor = result.variance_factor.sigma0_squared ** 0.5
    return f"NOTE: chi-square test failed high, so std devs below are scaled up by the total error factor ({factor:.3f})."


def _chi_square_verdict(cs: ChiSquareTestResult) -> str:
    if cs.passed:
        return "PASSED -- consistent with stated observation precisions"
    if cs.statistic < cs.lower_critical:
        return (
            "FAILED LOW -- residuals are smaller than the stated precisions predict: the observations agree "
            "better than claimed. This does not point to a blunder; the std devs are probably too large"
        )
    return (
        "FAILED HIGH -- residuals are larger than the stated precisions predict (check for blunders or "
        "std devs that are too small)"
    )


def generate_report(
    network: Network,
    result: AdjustmentResult,
    title: str = "Survey Network Adjustment Report",
    project_name: str = "",
    angular_display_unit: AngularDisplayUnit = AngularDisplayUnit.DMS,
    linear_unit: LinearUnit = LinearUnit.METERS,
) -> str:
    lines: list[str] = []
    w = lines.append

    w("=" * len(title))
    w(title)
    w("=" * len(title))
    if project_name:
        w(f"Project: {project_name}")
    w(f"Linear unit: {_LINEAR_UNIT_LABEL[linear_unit]}")
    w(f"Angles: {'DDD-MM-SS' if angular_display_unit == AngularDisplayUnit.DMS else 'decimal degrees'}")
    w("")
    w(f"Status: {result.status.value}")
    w(f"Message: {result.message}")
    w("")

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
    w(f"{'id':<15}{'type':<15}{'from':<8}{'to':<8}{'at':<8}{'value':>14}{'std dev':>12}  unit")
    for o in network.observations:
        unit = linear_unit.value if o.obs_type == ObservationType.DISTANCE else o.std_dev_unit.value
        value_str = _fmt_obs_value(o.value, o.obs_type, angular_display_unit)
        # 1 arcsec is 0.00028 deg, so 4 decimals would lose most of a degree value.
        decimals = 7 if unit == "deg" else 4
        std_dev_str = f"{o.std_dev:.{decimals}f}" if o.std_dev is not None else "(default)"
        suffix = "  [DISABLED -- excluded from adjustment]" if not o.enabled else ""
        w(
            f"{o.id:<15}{_OBS_LABEL[o.obs_type]:<15}{o.from_point:<8}{o.to_point:<8}"
            f"{(o.at_point or ''):<8}{value_str:>14}{std_dev_str:>12}  {unit}{suffix}"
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
    w(f"{'id':<15}{'type':<15}{'observed':>14}{'computed':>14}{'residual':>15}{'std.resid':>12}  flag")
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
        flag = "FLAGGED" if (sr and sr.flagged) else ""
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
            w(f"Statistic (WSS): {cs.statistic:.6f}, dof={cs.degrees_of_freedom}, alpha={cs.alpha}")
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
) -> str:
    """Report for the separate 1D differential-leveling adjustment
    (engine/leveling.py) -- same traceability intent as generate_report
    above, reshaped for a single scalar unknown (elevation) per point
    instead of (E, N), and with no iteration/convergence history (this
    solve is exactly linear, not iterative -- see leveling.py)."""
    lines: list[str] = []
    w = lines.append

    w("=" * len(title))
    w(title)
    w("=" * len(title))
    if project_name:
        w(f"Project: {project_name}")
    w(f"Linear unit: {_LINEAR_UNIT_LABEL[linear_unit]}")
    w("")
    w(f"Status: {result.status.value}")
    w(f"Message: {result.message}")
    w("")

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
    w(f"{'id':<15}{'observed':>14}{'computed':>14}{'residual':>12}{'std.resid':>12}  flag")
    for obr in result.observations:
        if not obr.enabled:
            w(
                f"{obr.id:<15}{obr.observed_value:>14.5f}{obr.computed_value:>14.5f}"
                f"{obr.residual:>12.5f}{'n/a':>12}  DISABLED (not used)"
            )
            continue
        sr = obr.standardized_residual
        std_val = _fmt(sr.standardized_value, 2) if sr else "n/a"
        flag = "FLAGGED" if (sr and sr.flagged) else ""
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
            w(f"Statistic (WSS): {cs.statistic:.6f}, dof={cs.degrees_of_freedom}, alpha={cs.alpha}")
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
