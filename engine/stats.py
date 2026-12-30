"""Post-adjustment statistics: global test, error ellipses, standardized
residuals.

Statistical assumptions, stated explicitly (see docs/ENGINE.md section 5
for the full discussion):

* Observation errors are assumed independent (diagonal weight matrix --
  no correlation between observations is modeled in v1) and normally
  distributed with the standard deviations supplied by the user.
* The global chi-square / variance-factor test is valid only under those
  assumptions and only when degrees of freedom > 0 (a redundant
  network). A minimally constrained network (dof == 0) fits the
  observations exactly (up to linearization), so there is no
  information left to test the stated uncertainties against; this
  module returns dof == 0 results with `applicable = False` rather than
  computing a meaningless statistic.
* Standardized residuals flag observations that disagree with the rest
  of the network GIVEN the stated weights. They do not by themselves
  prove an observation is wrong (a large residual can also mean the
  a priori standard deviation was too small, or that error is spread
  over several observations), and with many simultaneous tests the
  chance of at least one false flag is higher than the per-test alpha
  suggests. Treat flags as a prompt for professional judgement, not an
  automatic accept/reject rule.
* Standardized residuals follow Star*Net's StdRes: residual divided by
  the observation's own a priori std dev. One large blunder spreads into
  its neighbours' residuals, so several rows can be flagged at once;
  StandardizedResidual.wss_drop says how much of the failure each one
  accounts for (see report.explain_failure).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from scipy import stats as sp_stats


@dataclass
class VarianceFactorResult:
    weighted_sum_of_squares: float
    degrees_of_freedom: int
    sigma0_squared: float | None  # None when dof <= 0 (not estimable)
    applicable: bool


def variance_factor(weighted_sum_of_squares: float, degrees_of_freedom: int) -> VarianceFactorResult:
    if degrees_of_freedom <= 0:
        return VarianceFactorResult(weighted_sum_of_squares, degrees_of_freedom, None, False)
    return VarianceFactorResult(
        weighted_sum_of_squares,
        degrees_of_freedom,
        weighted_sum_of_squares / degrees_of_freedom,
        True,
    )


@dataclass
class ChiSquareTestResult:
    statistic: float
    degrees_of_freedom: int
    alpha: float
    lower_critical: float
    upper_critical: float
    passed: bool
    applicable: bool
    note: str


def global_chi_square_test(
    weighted_sum_of_squares: float, degrees_of_freedom: int, alpha: float = 0.05
) -> ChiSquareTestResult:
    """Two-sided test of H0: the a priori weights (observation std devs)
    are correct, i.e. the estimated variance factor sigma0^2 should be
    statistically indistinguishable from 1. A statistic above the upper
    critical value suggests residuals are larger than the stated
    precisions predict (possible blunder, underestimated std devs, or a
    non-normal error); below the lower critical value suggests stated
    std devs are pessimistic relative to actual agreement.
    """
    if degrees_of_freedom <= 0:
        return ChiSquareTestResult(
            statistic=weighted_sum_of_squares,
            degrees_of_freedom=degrees_of_freedom,
            alpha=alpha,
            lower_critical=float("nan"),
            upper_critical=float("nan"),
            passed=False,
            applicable=False,
            note="Not applicable: degrees of freedom <= 0 (no redundancy to test).",
        )
    lower = sp_stats.chi2.ppf(alpha / 2.0, degrees_of_freedom)
    upper = sp_stats.chi2.ppf(1.0 - alpha / 2.0, degrees_of_freedom)
    passed = lower <= weighted_sum_of_squares <= upper
    return ChiSquareTestResult(
        statistic=weighted_sum_of_squares,
        degrees_of_freedom=degrees_of_freedom,
        alpha=alpha,
        lower_critical=float(lower),
        upper_critical=float(upper),
        passed=bool(passed),
        applicable=True,
        note="",
    )


def precision_scale(var_factor: VarianceFactorResult, chi2: ChiSquareTestResult) -> float:
    """Variance multiplier for reported coordinate/elevation precision.

    Same rule as Star*Net: std devs and ellipses come straight from the
    stated observation precisions (1.0), and are inflated by the estimated
    variance factor only when the chi-square test fails on the HIGH side.
    They are never shrunk: a small variance factor from a handful of
    redundant observations is weak evidence that the work was really that
    much better than claimed.
    """
    if chi2.applicable and chi2.statistic > chi2.upper_critical:
        return var_factor.sigma0_squared
    return 1.0


@dataclass
class ErrorEllipse:
    semi_major: float
    semi_minor: float
    azimuth_of_major_axis_deg: float  # clockwise from North, mod 180 (axis, not a direction)
    confidence_level: float
    applicable: bool
    note: str = ""


def error_ellipse(
    cofactor_2x2: np.ndarray,
    variance_scale: float,
    degrees_of_freedom: int,
    confidence_level: float = 0.95,
) -> ErrorEllipse:
    """cofactor_2x2 is the unscaled 2x2 (E,N) block of (A_w^T A_w)^-1 for a
    point -- i.e. Qxx, not Cx. variance_scale comes from precision_scale().
    The confidence region uses chi-square(2), i.e. 2.4477 x the standard
    ellipse at 95%, which is what Star*Net reports."""
    cov = variance_scale * cofactor_2x2
    k2 = sp_stats.chi2.ppf(confidence_level, 2)
    applicable = degrees_of_freedom > 0
    note = "" if applicable else (
        "Degrees of freedom <= 0: there are no redundant observations to test the "
        "input standard deviations against, so this ellipse assumes they are correct."
    )

    eigvals, eigvecs = np.linalg.eigh(cov)
    # eigh returns ascending order; major axis = larger eigenvalue.
    minor_val, major_val = eigvals[0], eigvals[1]
    minor_val = max(minor_val, 0.0)
    major_val = max(major_val, 0.0)
    major_vec = eigvecs[:, 1]  # components in (E, N) order

    semi_major = math.sqrt(k2 * major_val)
    semi_minor = math.sqrt(k2 * minor_val)

    az = math.degrees(math.atan2(major_vec[0], major_vec[1])) % 180.0

    return ErrorEllipse(
        semi_major=semi_major,
        semi_minor=semi_minor,
        azimuth_of_major_axis_deg=az,
        confidence_level=confidence_level,
        applicable=applicable,
        note=note,
    )


@dataclass
class StandardizedResidual:
    observation_id: str
    residual: float
    standardized_value: float | None  # residual / a priori std dev (Star*Net's StdRes)
    flagged: bool
    wss_drop: float | None = None     # fall in the weighted sum of squares if left out: v^2 / qvv
    note: str = ""


def standardized_residuals(
    observation_ids: list[str],
    residuals: np.ndarray,
    std_devs: np.ndarray,
    qvv_diag: np.ndarray,
    flag_threshold: float = 3.0,
) -> list[StandardizedResidual]:
    """qvv_diag: diagonal of Qvv = Qll - A Qxx A^T (cofactor of the
    residuals). All arrays are in the order of `observation_ids`, with
    residuals and std_devs in the same unit. An observation with (near)
    zero redundancy always has a residual of ~0 whatever its error, so it
    is reported as not checkable rather than as a perfect fit.
    """
    out: list[StandardizedResidual] = []
    for obs_id, v, sigma, qvv in zip(observation_ids, residuals, std_devs, qvv_diag):
        v, sigma, qvv = float(v), float(sigma), float(qvv)
        if qvv <= 1e-9 * sigma ** 2:
            out.append(
                StandardizedResidual(obs_id, v, None, False, note="Not checked by any other observation.")
            )
            continue
        value = v / sigma
        out.append(StandardizedResidual(obs_id, v, value, abs(value) >= flag_threshold, v ** 2 / qvv))
    return out
