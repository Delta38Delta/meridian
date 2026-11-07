"""Post-adjustment statistics: global test, error ellipses, standardized
residuals.

Statistical assumptions, stated explicitly (see docs/ENGINE.md section 5
for the full discussion):

* Observation errors are assumed independent (diagonal weight matrix --
  no correlation between observations is modeled in v1) and normally
  distributed with the standard deviations supplied by the user.
* The global chi-square / variance-factor test, and the F-distribution
  scaling used for confidence ellipses, are valid only under those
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
* These are INTERNALLY studentized residuals: sigma0^2 is estimated
  from the same residuals being tested. In a network with low
  redundancy, a single blunder can inflate sigma0^2 enough to partly
  mask itself (its own standardized residual comes out smaller than the
  size of the blunder would suggest). More redundant, well-distributed
  observations make this self-masking effect smaller; it is not
  eliminated by raising the flag threshold.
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
    sigma0_squared: float | None,
    degrees_of_freedom: int,
    confidence_level: float = 0.95,
) -> ErrorEllipse:
    """cofactor_2x2 is the unscaled 2x2 (E,N) block of (A_w^T A_w)^-1 for a
    point -- i.e. Qxx, not Cx. Multiplying by sigma0^2 gives the estimated
    covariance Cx; this function then scales to a confidence region using
    an F(2, dof) distribution (the standard approach when sigma0^2 is
    estimated rather than known a priori -- see Ghilani, "Adjustment
    Computations", on error ellipses from estimated covariance)."""
    if sigma0_squared is None or degrees_of_freedom <= 0:
        # No estimated variance factor available: fall back to the
        # covariance as given (treat sigma0^2 = 1, i.e. trust the input
        # std devs exactly) and scale with chi-square(2) instead of F.
        cov = cofactor_2x2
        k2 = sp_stats.chi2.ppf(confidence_level, 2)
        note = (
            "Degrees of freedom <= 0: variance factor could not be estimated from "
            "redundant observations. Ellipse assumes the input standard deviations "
            "are exactly correct (sigma0^2 = 1), scaled via chi-square(2), not tested."
        )
        applicable = False
    else:
        cov = sigma0_squared * cofactor_2x2
        f_val = sp_stats.f.ppf(confidence_level, 2, degrees_of_freedom)
        k2 = 2.0 * f_val
        note = ""
        applicable = True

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
    standardized_value: float | None
    flagged: bool
    note: str = ""


def standardized_residuals(
    observation_ids: list[str],
    residuals: np.ndarray,
    qvv_diag: np.ndarray,
    sigma0_squared: float | None,
    flag_threshold: float = 3.0,
) -> list[StandardizedResidual]:
    """qvv_diag: diagonal of Qvv = Qll - A Qxx A^T (cofactor of the
    residuals), one entry per observation, in the same order as
    `observation_ids` and `residuals`. Entries of Qvv can be numerically
    ~0 for observations with (near) zero redundancy contribution; those
    are reported as not computable rather than divided-by-zero.
    """
    out: list[StandardizedResidual] = []
    for obs_id, v, qvv in zip(observation_ids, residuals, qvv_diag):
        if sigma0_squared is None:
            out.append(
                StandardizedResidual(obs_id, float(v), None, False, "No redundancy: not computable.")
            )
            continue
        denom = sigma0_squared * qvv
        if denom <= 1e-14:
            out.append(
                StandardizedResidual(
                    obs_id, float(v), None, False, "Near-zero residual cofactor: not computable."
                )
            )
            continue
        standardized = float(v) / math.sqrt(denom)
        out.append(
            StandardizedResidual(
                obs_id,
                float(v),
                standardized,
                abs(standardized) >= flag_threshold,
            )
        )
    return out
