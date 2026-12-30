"""Validation tests for the adjustment engine.

Expected values for the "truth" networks are computed in this file with
plain `math` calls (atan2/hypot/degrees), independently of
engine/geometry.py, so a bug shared between the engine and its tests
would have to be duplicated by hand in two different-looking
expressions. Where a result is hand-checkable (e.g. a 3-4-5 triangle,
or 30*sqrt(5)), that is noted in a comment.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from engine.adjustment import AdjustmentEngine, AdjustmentStatus
from engine.model import AngleUnit, Network, Observation, ObservationType, Point, PointKind


def true_azimuth_deg(e_from, n_from, e_to, n_to) -> float:
    return math.degrees(math.atan2(e_to - e_from, n_to - n_from)) % 360.0


def true_angle_deg(e_st, n_st, e_bs, n_bs, e_fs, n_fs) -> float:
    az_bs = true_azimuth_deg(e_st, n_st, e_bs, n_bs)
    az_fs = true_azimuth_deg(e_st, n_st, e_fs, n_fs)
    return (az_fs - az_bs) % 360.0


def dist_obs(oid, p_from, p_to, value, sigma=0.005):
    return Observation(id=oid, obs_type=ObservationType.DISTANCE, from_point=p_from, to_point=p_to,
                        value=value, std_dev=sigma)


def az_obs(oid, p_from, p_to, value_deg, sigma_sec=1.0):
    return Observation(id=oid, obs_type=ObservationType.AZIMUTH, from_point=p_from, to_point=p_to,
                        value=value_deg, std_dev=sigma_sec, std_dev_unit=AngleUnit.SECONDS)


def angle_obs(oid, station, backsight, foresight, value_deg, sigma_sec=2.0):
    return Observation(id=oid, obs_type=ObservationType.ANGLE, from_point=station, to_point=backsight,
                        at_point=foresight, value=value_deg, std_dev=sigma_sec, std_dev_unit=AngleUnit.SECONDS)


# ---------------------------------------------------------------------------
# 1. Hand-verifiable exact resection (3-4-5 triangle, scaled)
# ---------------------------------------------------------------------------

def test_hand_verified_resection_converges_to_known_point():
    net = Network()
    net.add_point(Point("A", 0.0, 0.0, PointKind.FIXED))
    net.add_point(Point("B", 100.0, 0.0, PointKind.FIXED))
    # Deliberately poor initial guess, well away from the true (40, 30).
    net.add_point(Point("P", 35.0, 20.0, PointKind.FREE))

    # True P = (40, 30). dist(A,P) = hypot(40,30) = 50 exactly (3-4-5 triangle x10).
    # dist(B,P) = hypot(60,30) = sqrt(4500) = 30*sqrt(5) = 67.0820393249937 (hand-checkable).
    net.add_observation(dist_obs("d_AP", "A", "P", 50.0))
    net.add_observation(dist_obs("d_BP", "B", "P", 30.0 * math.sqrt(5)))

    result = AdjustmentEngine(net).run()

    assert result.status == AdjustmentStatus.CONVERGED
    assert result.is_valid
    p = result.points["P"]
    assert p.easting == pytest.approx(40.0, abs=1e-6)
    assert p.northing == pytest.approx(30.0, abs=1e-6)
    for obr in result.observations:
        assert obr.residual == pytest.approx(0.0, abs=1e-6)
    # Minimally constrained (dof = 0): variance factor is not estimable.
    assert result.redundancy.degrees_of_freedom == 0
    assert result.variance_factor.applicable is False


# ---------------------------------------------------------------------------
# 2. Angular wraparound across the 0/360 boundary
# ---------------------------------------------------------------------------

def test_azimuth_wraparound_handled_correctly():
    net = Network()
    net.add_point(Point("S", 0.0, 0.0, PointKind.FIXED))
    # True P is just west of due north from S -> azimuth just under 360 deg.
    true_e, true_n = -1.0, 1000.0
    # Initial guess is just EAST of due north -> azimuth just above 0 deg.
    # A naive (unwrapped) obs-minus-computed azimuth misclosure would be
    # ~+359.9 degrees instead of ~-0.1 degrees, and would send Gauss-Newton
    # in the wrong direction entirely.
    net.add_point(Point("P", 1.0, 1000.0, PointKind.FREE))

    true_az = true_azimuth_deg(0, 0, true_e, true_n)
    assert true_az > 359.9  # sanity: this really does sit right at the wrap boundary
    true_dist = math.hypot(true_e, true_n)

    net.add_observation(az_obs("az_SP", "S", "P", true_az))
    net.add_observation(dist_obs("d_SP", "S", "P", true_dist))

    result = AdjustmentEngine(net).run()

    assert result.status == AdjustmentStatus.CONVERGED
    p = result.points["P"]
    assert p.easting == pytest.approx(true_e, abs=1e-6)
    assert p.northing == pytest.approx(true_n, abs=1e-6)


# ---------------------------------------------------------------------------
# 3. Unequal observation precision: tight observation should dominate
# ---------------------------------------------------------------------------

def test_unequal_precision_weighting_favors_tighter_observation():
    net = Network()
    net.add_point(Point("A", 0.0, 0.0, PointKind.FIXED))
    net.add_point(Point("P", 0.0, 99.0, PointKind.FREE))  # approx, radius ~99 not 100

    az_tight = 0.0      # degrees, sigma = 1 arcsec (very tight)
    az_loose = 36.0      # degrees, sigma = 10 deg = 36000 arcsec (very loose)
    sigma_tight_sec = 1.0
    sigma_loose_sec = 36000.0

    net.add_observation(az_obs("az_tight", "A", "P", az_tight, sigma_tight_sec))
    net.add_observation(az_obs("az_loose", "A", "P", az_loose, sigma_loose_sec))
    net.add_observation(dist_obs("d_AP", "A", "P", 100.0, sigma=0.001))

    result = AdjustmentEngine(net).run()
    assert result.status == AdjustmentStatus.CONVERGED

    p = result.points["P"]
    adjusted_az = true_azimuth_deg(0, 0, p.easting, p.northing)

    # Hand-computed inverse-variance-weighted mean of the two azimuths.
    w_tight = 1.0 / sigma_tight_sec ** 2
    w_loose = 1.0 / sigma_loose_sec ** 2
    expected_weighted_mean = (w_tight * az_tight + w_loose * az_loose) / (w_tight + w_loose)

    assert adjusted_az == pytest.approx(expected_weighted_mean, abs=1e-3)
    # The adjusted azimuth must land far closer to the tight observation than the loose one.
    assert abs(adjusted_az - az_tight) < abs(adjusted_az - az_loose) / 1000.0


# ---------------------------------------------------------------------------
# 4. Redundant network: variance factor / chi-square come out sane
# ---------------------------------------------------------------------------

def test_redundant_network_variance_factor_is_reasonable():
    net = Network()
    net.add_point(Point("A", 0.0, 0.0, PointKind.FIXED))
    net.add_point(Point("B", 100.0, 0.0, PointKind.FIXED))
    net.add_point(Point("P", 41.0, 29.0, PointKind.FREE))  # true (40, 30)

    sigma_d = 0.01
    sigma_a = 2.0  # arcsec

    true_d_ap = math.hypot(40.0, 30.0)
    true_d_bp = math.hypot(60.0, 30.0)
    true_az_ap = true_azimuth_deg(0, 0, 40.0, 30.0)
    true_az_bp = true_azimuth_deg(100.0, 0.0, 40.0, 30.0)

    # Perturb each observation by +/- exactly one std dev, deterministically
    # (no RNG -> no test flakiness), so overall agreement should be plausible
    # under the stated precisions but not suspiciously perfect.
    net.add_observation(dist_obs("d_AP", "A", "P", true_d_ap + sigma_d, sigma_d))
    net.add_observation(dist_obs("d_BP", "B", "P", true_d_bp - sigma_d, sigma_d))
    net.add_observation(az_obs("az_AP", "A", "P", true_az_ap + sigma_a / 3600.0, sigma_a))
    net.add_observation(az_obs("az_BP", "B", "P", true_az_bp - sigma_a / 3600.0, sigma_a))

    result = AdjustmentEngine(net).run()

    assert result.status == AdjustmentStatus.CONVERGED
    assert result.redundancy.degrees_of_freedom == 2
    assert result.variance_factor.applicable
    # sigma0^2 should be of order 1 (perturbations were ~1 sigma), definitely not
    # wildly off (which would indicate a scaling bug in the weighting).
    assert 0.01 < result.variance_factor.sigma0_squared < 10.0
    assert result.chi_square_test.applicable


# ---------------------------------------------------------------------------
# 5. Deliberately incorrect observation: flagged, not silently dropped
# ---------------------------------------------------------------------------

def test_blunder_is_flagged_and_not_removed():
    # Four fixed points around an asymmetrically-placed free point, so no
    # two observations have equal leverage by symmetry.
    net = Network()
    net.add_point(Point("A", 0.0, 0.0, PointKind.FIXED))
    net.add_point(Point("B", 100.0, 0.0, PointKind.FIXED))
    net.add_point(Point("C", 100.0, 100.0, PointKind.FIXED))
    net.add_point(Point("D", 0.0, 100.0, PointKind.FIXED))
    true_p = (37.0, 52.0)
    net.add_point(Point("P", 35.0, 50.0, PointKind.FREE))

    sigma_d = 0.01
    true_d_ap = math.hypot(true_p[0] - 0.0, true_p[1] - 0.0)
    true_d_bp = math.hypot(true_p[0] - 100.0, true_p[1] - 0.0)
    true_d_cp = math.hypot(true_p[0] - 100.0, true_p[1] - 100.0)
    true_d_dp = math.hypot(true_p[0] - 0.0, true_p[1] - 100.0)

    net.add_observation(dist_obs("d_AP", "A", "P", true_d_ap, sigma_d))
    net.add_observation(dist_obs("d_BP", "B", "P", true_d_bp, sigma_d))
    # Blunder: off by 50 standard deviations.
    net.add_observation(dist_obs("d_CP", "C", "P", true_d_cp + 50 * sigma_d, sigma_d))
    net.add_observation(dist_obs("d_DP", "D", "P", true_d_dp, sigma_d))
    # Azimuth observations too, so redundancy is high enough that this one
    # blunder cannot inflate the estimated variance factor enough to mask
    # itself (a known weakness of internally-studentized residuals under
    # very low redundancy -- see docs/ENGINE.md section 5).
    sigma_a = 2.0
    net.add_observation(az_obs("az_AP", "A", "P", true_azimuth_deg(0, 0, *true_p), sigma_a))
    net.add_observation(az_obs("az_BP", "B", "P", true_azimuth_deg(100, 0, *true_p), sigma_a))
    net.add_observation(az_obs("az_CP", "C", "P", true_azimuth_deg(100, 100, *true_p), sigma_a))
    net.add_observation(az_obs("az_DP", "D", "P", true_azimuth_deg(0, 100, *true_p), sigma_a))

    # A second, independent epoch of entirely good observations (all consistent
    # with true_p), so that the one blundered observation is a small fraction
    # of total redundancy rather than dominating the whole weighted sum of
    # squares -- otherwise a single outlier can inflate the *estimated*
    # variance factor enough to mask itself (self-masking is a known limit of
    # internally-studentized residuals at low redundancy).
    net.add_observation(dist_obs("d_AP2", "A", "P", true_d_ap, sigma_d))
    net.add_observation(dist_obs("d_BP2", "B", "P", true_d_bp, sigma_d))
    net.add_observation(dist_obs("d_DP2", "D", "P", true_d_dp, sigma_d))
    net.add_observation(az_obs("az_AP2", "A", "P", true_azimuth_deg(0, 0, *true_p), sigma_a))
    net.add_observation(az_obs("az_BP2", "B", "P", true_azimuth_deg(100, 0, *true_p), sigma_a))
    net.add_observation(az_obs("az_CP2", "C", "P", true_azimuth_deg(100, 100, *true_p), sigma_a))
    net.add_observation(az_obs("az_DP2", "D", "P", true_azimuth_deg(0, 100, *true_p), sigma_a))

    n_obs_in = len(net.observations)
    result = AdjustmentEngine(net).run()

    assert result.status == AdjustmentStatus.CONVERGED
    assert len(result.observations) == n_obs_in  # nothing silently dropped

    blunder_result = next(o for o in result.observations if o.id == "d_CP")
    assert blunder_result.standardized_residual is not None
    assert blunder_result.standardized_residual.flagged
    assert abs(blunder_result.standardized_residual.standardized_value) > 3.0

    # The other three observations, consistent with the stated precisions,
    # should NOT be flagged merely because one of their neighbors is bad.
    for oid in ("d_AP", "d_BP", "d_DP"):
        other = next(o for o in result.observations if o.id == oid)
        assert other.standardized_residual.flagged is False

    # The global test should reject consistency given this blunder.
    assert result.chi_square_test.applicable
    assert result.chi_square_test.passed is False


# ---------------------------------------------------------------------------
# 6. Insufficient constraints: each failure mode is detected and reported,
#    never silently papered over with an invented constraint.
# ---------------------------------------------------------------------------

def test_insufficient_observations_detected():
    net = Network()
    net.add_point(Point("A", 0.0, 0.0, PointKind.FIXED))
    net.add_point(Point("P", 10.0, 10.0, PointKind.FREE))
    net.add_observation(dist_obs("d_AP", "A", "P", math.hypot(10, 10)))  # 1 obs, 2 unknowns

    result = AdjustmentEngine(net).run()
    assert result.status == AdjustmentStatus.INSUFFICIENT_OBSERVATIONS
    assert result.is_valid is False
    assert result.redundancy.degrees_of_freedom == -1


def test_disconnected_network_detected():
    net = Network()
    net.add_point(Point("A", 0.0, 0.0, PointKind.FIXED))
    net.add_point(Point("P1", 10.0, 10.0, PointKind.FREE))
    net.add_point(Point("P2", 500.0, 500.0, PointKind.FREE))  # no observation ties this in
    net.add_observation(dist_obs("d_AP1", "A", "P1", math.hypot(10, 10)))
    net.add_observation(az_obs("az_AP1", "A", "P1", true_azimuth_deg(0, 0, 10, 10)))
    # P2 needs its own observations to be solvable at all; give it exactly
    # enough count but no link back to the fixed point A.
    net.add_point(Point("P3", 520.0, 520.0, PointKind.FREE))
    net.add_observation(dist_obs("d_P2P3", "P2", "P3", math.hypot(20, 20)))
    net.add_observation(az_obs("az_P2P3", "P2", "P3", true_azimuth_deg(500, 500, 520, 520)))
    # Redundant reverse-direction observations, just to keep total degrees of
    # freedom non-negative (4 unknowns in this component) without providing
    # any new geometric information and, crucially, without any link back
    # to fixed point A.
    net.add_observation(dist_obs("d_P3P2", "P3", "P2", math.hypot(20, 20)))
    net.add_observation(az_obs("az_P3P2", "P3", "P2", true_azimuth_deg(520, 520, 500, 500)))

    result = AdjustmentEngine(net).run()
    assert result.status == AdjustmentStatus.DISCONNECTED_NETWORK
    assert set(result.connectivity.unreachable_free_points) == {"P2", "P3"}


def test_rank_deficient_angle_only_network_with_single_fixed_point():
    # Angle observations alone cannot fix orientation or scale, no matter
    # how many redundant angles you add, when only one point is held fixed.
    a = (0.0, 0.0)
    p1_true = (10.0, 0.0)
    p2_true = (5.0, 8.660254)

    net = Network()
    net.add_point(Point("A", *a, PointKind.FIXED))
    net.add_point(Point("P1", 9.0, 1.0, PointKind.FREE))
    net.add_point(Point("P2", 6.0, 8.0, PointKind.FREE))

    ang_a = true_angle_deg(a[0], a[1], p1_true[0], p1_true[1], p2_true[0], p2_true[1])
    ang_p1 = true_angle_deg(p1_true[0], p1_true[1], a[0], a[1], p2_true[0], p2_true[1])
    ang_p2 = true_angle_deg(p2_true[0], p2_true[1], a[0], a[1], p1_true[0], p1_true[1])

    net.add_observation(angle_obs("ang_A", "A", "P1", "P2", ang_a))
    net.add_observation(angle_obs("ang_P1", "P1", "A", "P2", ang_p1))
    net.add_observation(angle_obs("ang_P2", "P2", "A", "P1", ang_p2))
    # Fourth observation (a repeat reading) brings dof to 0 without adding
    # any new geometric information -- scale and rotation are still free.
    net.add_observation(angle_obs("ang_A_repeat", "A", "P1", "P2", ang_a))

    result = AdjustmentEngine(net).run()
    assert result.status == AdjustmentStatus.RANK_DEFICIENT
    assert result.rank.deficiency >= 2  # rotation + scale about the single fixed point


def test_no_free_points():
    net = Network()
    net.add_point(Point("A", 0.0, 0.0, PointKind.FIXED))
    net.add_point(Point("B", 100.0, 0.0, PointKind.FIXED))
    result = AdjustmentEngine(net).run()
    assert result.status == AdjustmentStatus.NO_FREE_POINTS


# ---------------------------------------------------------------------------
# 10. Disabled ("unused") observations: excluded from the solve, never deleted
# ---------------------------------------------------------------------------

def test_disabled_observation_excluded_from_solve_but_still_reported():
    # Same redundant network as test_redundant_network_variance_factor_is_reasonable,
    # plus one extra, grossly wrong observation that is disabled. If the engine
    # mistakenly included it, dof/WSS would change and the fit would be far worse.
    net = Network()
    net.add_point(Point("A", 0.0, 0.0, PointKind.FIXED))
    net.add_point(Point("B", 100.0, 0.0, PointKind.FIXED))
    net.add_point(Point("P", 41.0, 29.0, PointKind.FREE))  # true (40, 30)

    sigma_d = 0.01
    sigma_a = 2.0

    true_d_ap = math.hypot(40.0, 30.0)
    true_d_bp = math.hypot(60.0, 30.0)
    true_az_ap = true_azimuth_deg(0, 0, 40.0, 30.0)
    true_az_bp = true_azimuth_deg(100.0, 0.0, 40.0, 30.0)

    net.add_observation(dist_obs("d_AP", "A", "P", true_d_ap + sigma_d, sigma_d))
    net.add_observation(dist_obs("d_BP", "B", "P", true_d_bp - sigma_d, sigma_d))
    net.add_observation(az_obs("az_AP", "A", "P", true_az_ap + sigma_a / 3600.0, sigma_a))
    net.add_observation(az_obs("az_BP", "B", "P", true_az_bp - sigma_a / 3600.0, sigma_a))
    # A 5-meter blunder, but disabled -- must not affect the solve at all.
    net.add_observation(Observation(
        id="d_AP_bad", obs_type=ObservationType.DISTANCE, from_point="A", to_point="P",
        value=true_d_ap + 5.0, std_dev=sigma_d, enabled=False,
    ))

    result = AdjustmentEngine(net).run()

    assert result.status == AdjustmentStatus.CONVERGED
    # dof/WSS must match the 4-observation network exactly -- the disabled
    # 5th observation contributed nothing to redundancy or the fit.
    assert result.redundancy.n_observations == 4
    assert result.redundancy.degrees_of_freedom == 2
    assert 0.01 < result.variance_factor.sigma0_squared < 10.0

    by_id = {o.id: o for o in result.observations}
    assert set(by_id) == {"d_AP", "d_BP", "az_AP", "az_BP", "d_AP_bad"}
    bad = by_id["d_AP_bad"]
    assert bad.enabled is False
    assert bad.standardized_residual is None  # never entered the statistics
    # Still computed for reference from the final adjusted coordinates.
    assert bad.residual == pytest.approx(bad.observed_value - bad.computed_value, abs=1e-9)


def test_disabling_the_only_connecting_observation_disconnects_the_point():
    # P2 is tied to the rest of the network only through d_P1P2. Disabling it
    # should behave exactly like deleting it (DISCONNECTED_NETWORK) without
    # actually removing the row; re-enabling it should restore a normal solve.
    net = Network()
    net.add_point(Point("A", 0.0, 0.0, PointKind.FIXED))
    net.add_point(Point("B", 100.0, 0.0, PointKind.FIXED))
    net.add_point(Point("P1", 40.0, 30.0, PointKind.FREE))
    net.add_point(Point("P2", 60.0, 30.0, PointKind.FREE))

    net.add_observation(dist_obs("d_AP1", "A", "P1", math.hypot(40, 30)))
    net.add_observation(az_obs("az_AP1", "A", "P1", true_azimuth_deg(0, 0, 40, 30)))
    net.add_observation(dist_obs("d_BP1", "B", "P1", math.hypot(60, 30)))
    net.add_observation(az_obs("az_BP1", "B", "P1", true_azimuth_deg(100, 0, 40, 30)))
    link = dist_obs("d_P1P2", "P1", "P2", math.hypot(20, 0))
    net.add_observation(link)
    net.add_observation(az_obs("az_P1P2", "P1", "P2", true_azimuth_deg(40, 30, 60, 30)))

    assert AdjustmentEngine(net).run().status == AdjustmentStatus.CONVERGED

    link.enabled = False
    for o in net.observations:
        if o.id == "az_P1P2":
            o.enabled = False
    disconnected = AdjustmentEngine(net).run()
    assert disconnected.status == AdjustmentStatus.DISCONNECTED_NETWORK
    assert "P2" in disconnected.connectivity.unreachable_free_points

    link.enabled = True
    for o in net.observations:
        if o.id == "az_P1P2":
            o.enabled = True
    restored = AdjustmentEngine(net).run()
    assert restored.status == AdjustmentStatus.CONVERGED


# ---------------------------------------------------------------------------
# 8. Constrained adjustment: a fixed point given a std_dev becomes adjustable,
#    pulled toward its given coordinates with that weight, instead of held
#    exactly. Hand-verified: with A at the origin and B on the same axis,
#    the problem stays exactly linear (B's northing is never pulled off 0),
#    so the weighted least-squares solution for B's easting correction is
#    a simple two-observation weighted mean, computable by hand.
# ---------------------------------------------------------------------------

def test_constrained_fixed_point_is_pulled_by_an_observation():
    net = Network()
    net.add_point(Point("A", 0.0, 0.0, PointKind.FIXED))
    # B is "fixed" but constrained: std_dev=1.0 means it is NOT held exactly --
    # it gets its own 2 unknowns, pulled back toward (100, 0) with weight 1/1.0^2.
    net.add_point(Point("B", 100.0, 0.0, PointKind.FIXED, std_dev=1.0))
    net.add_observation(dist_obs("d_AB", "A", "B", 101.0, sigma=0.1))

    result = AdjustmentEngine(net).run()

    assert result.status == AdjustmentStatus.CONVERGED
    assert result.unknown_order == ["B"]  # B has unknown columns; A does not

    # Weighted least squares for B's easting correction dE, from two rows:
    # the real distance observation (coefficient 1, misclosure 1, weight 100)
    # and B's own easting pseudo-observation (coefficient 1, misclosure 0,
    # weight 1): dE = (100*1*1 + 1*1*0) / (100*1 + 1*1) = 100/101.
    expected_de = 100.0 / 101.0
    b = result.points["B"]
    assert b.kind == PointKind.FIXED  # still reported as control, not "free"
    assert b.correction_e == pytest.approx(expected_de, abs=1e-6)
    assert b.correction_n == pytest.approx(0.0, abs=1e-9)  # nothing pulls N off 0
    assert b.easting == pytest.approx(100.0 + expected_de, abs=1e-6)
    assert b.std_dev_e is not None and b.std_dev_e > 0  # uncertainty IS modeled now
    assert b.error_ellipse is not None

    # A, with no std_dev, is still held exactly: no unknown, no uncertainty.
    a = result.points["A"]
    assert a.correction_e is None
    assert a.std_dev_e is None
    assert a.error_ellipse is None

    # Redundancy: 1 real observation + 2 pseudo (B's E, N) - 2 unknowns (B's E, N) = dof 1.
    assert result.redundancy.n_observations == 3
    assert result.redundancy.n_unknowns == 2
    assert result.redundancy.degrees_of_freedom == 1
    assert result.variance_factor.applicable
    # WSS = 100*(1/101)^2 + 1*(100/101)^2 = 10100/10201 (the pseudo-N row contributes 0).
    assert result.variance_factor.sigma0_squared == pytest.approx(10100.0 / 10201.0, rel=1e-6)

    obr = next(o for o in result.observations if o.id == "d_AB")
    assert obr.residual == pytest.approx(1.0 / 101.0, abs=1e-6)


def test_fixed_point_without_std_dev_is_still_held_exactly():
    # Same network, no std_dev on B: regression check that omitting it
    # reproduces the original v1 behavior exactly -- B is hard-fixed, so with
    # no free points at all there is nothing to adjust.
    net = Network()
    net.add_point(Point("A", 0.0, 0.0, PointKind.FIXED))
    net.add_point(Point("B", 100.0, 0.0, PointKind.FIXED))
    net.add_observation(dist_obs("d_AB", "A", "B", 101.0, sigma=0.1))

    result = AdjustmentEngine(net).run()
    assert result.status == AdjustmentStatus.NO_FREE_POINTS


def test_std_dev_on_a_free_point_is_rejected():
    with pytest.raises(ValueError, match="std_dev is only meaningful for fixed"):
        Point("P", 0.0, 0.0, PointKind.FREE, std_dev=1.0)


def test_non_positive_std_dev_on_a_fixed_point_is_rejected():
    with pytest.raises(ValueError, match="std_dev must be > 0"):
        Point("A", 0.0, 0.0, PointKind.FIXED, std_dev=0.0)


def test_point_with_no_coordinates_at_all_is_valid():
    # A point used only in the separate 1D leveling adjustment needs no
    # horizontal position -- "this is just a 1D leveling" shouldn't require
    # inventing fake Easting/Northing just to register the point.
    p = Point("A", elevation=100.0, elevation_kind=PointKind.FIXED)
    assert p.easting is None and p.northing is None


def test_point_with_only_one_coordinate_given_is_rejected():
    with pytest.raises(ValueError, match="must either both be given, or both left blank"):
        Point("A", easting=0.0, northing=None)
    with pytest.raises(ValueError, match="must either both be given, or both left blank"):
        Point("A", easting=None, northing=0.0)


def test_elevation_is_stored_but_has_no_effect_on_the_adjustment():
    # Same resection network as the hand-verified test above, once with an
    # elevation on every point and once without -- results must be
    # bit-for-bit identical, since the engine is 2D horizontal only and
    # elevation is accepted purely as passthrough metadata (PNEZD interop).
    def build(with_elevation: bool) -> AdjustmentEngine:
        net = Network()
        net.add_point(Point("A", 0.0, 0.0, PointKind.FIXED, elevation=315.2 if with_elevation else None))
        net.add_point(Point("B", 100.0, 0.0, PointKind.FIXED, elevation=312.8 if with_elevation else None))
        net.add_point(Point("P", 35.0, 20.0, PointKind.FREE, elevation=320.0 if with_elevation else None))
        net.add_observation(dist_obs("d_AP", "A", "P", 50.0))
        net.add_observation(dist_obs("d_BP", "B", "P", 30.0 * math.sqrt(5)))
        return AdjustmentEngine(net)

    with_z = build(True).run()
    without_z = build(False).run()

    assert with_z.points["P"].easting == pytest.approx(without_z.points["P"].easting, abs=1e-12)
    assert with_z.points["P"].northing == pytest.approx(without_z.points["P"].northing, abs=1e-12)
    assert with_z.iterations == without_z.iterations
    # The elevation given at construction is untouched -- the engine never
    # reads or writes it.
    assert Point("Z", 0.0, 0.0, elevation=99.9).elevation == 99.9
