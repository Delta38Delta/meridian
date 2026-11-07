"""Nonlinear weighted least-squares horizontal network adjustment.

Method summary (full derivation in docs/ENGINE.md):

1. Unknowns x are (E, N) corrections for each FREE point, in the order
   given by `Network.free_point_ids()` (sorted point id). FIXED points
   contribute no unknowns and are held exactly at their given
   coordinates (v1 does not model control uncertainty -- see module
   docstring in stats.py and docs/ENGINE.md section 6).
2. Each observation contributes one row: misclosure b_i = observed_i -
   computed_i(current coordinates), with angular misclosures wrapped to
   (-pi, pi] before anything else happens to them. The row of the
   Jacobian A holds analytic partials of computed_i w.r.t. the unknowns
   it depends on (zero elsewhere).
3. Observations are weighted by 1/std_dev^2 (independent errors; no
   cross-observation covariance in v1). Rather than forming the normal
   matrix A^T W A and inverting it (which squares the condition number
   and is numerically fragile), we scale rows by sqrt(weight) and solve
   the linear least-squares problem for dx via SVD (numpy.linalg.lstsq),
   which is rank-revealing and numerically stable.
4. Iterate: coordinates += dx, rebuild A and b at the new coordinates,
   repeat. Converged when max(abs(dx)) < COORD_TOL_DEFAULT for one
   iteration. If MAX_ITERATIONS_DEFAULT is reached first, the engine
   reports AdjustmentStatus.NOT_CONVERGED and does not present the last
   iterate as a valid solution.
5. Before attempting a solve, the network is checked for sufficient
   redundancy and connectivity (diagnostics.py); after the solve
   converges, the Jacobian at the solution is rank-checked via SVD to
   catch datum defects that connectivity alone would miss (e.g. an
   angle-only network with a single fixed point, which is connected but
   free to rotate and scale).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

import numpy as np

from . import geometry
from .diagnostics import (
    RankReport,
    RedundancyReport,
    ConnectivityReport,
    check_connectivity,
    check_rank,
    check_redundancy,
)
from .model import Network, Observation, ObservationType, Point, PointKind
from .stats import (
    ChiSquareTestResult,
    ErrorEllipse,
    StandardizedResidual,
    VarianceFactorResult,
    error_ellipse,
    global_chi_square_test,
    standardized_residuals,
    variance_factor,
)

COORD_TOL_DEFAULT = 1e-5   # linear units; stop iterating once max|dx| is below this
MAX_ITERATIONS_DEFAULT = 30
RANK_REL_TOL_DEFAULT = 1e-8


class AdjustmentStatus(str, Enum):
    CONVERGED = "converged"
    NOT_CONVERGED = "not_converged"
    INSUFFICIENT_OBSERVATIONS = "insufficient_observations"
    DISCONNECTED_NETWORK = "disconnected_network"
    RANK_DEFICIENT = "rank_deficient"
    NO_FREE_POINTS = "no_free_points"


@dataclass
class PointResult:
    id: str
    kind: PointKind
    easting: float
    northing: float
    correction_e: float | None = None   # None for fixed points
    correction_n: float | None = None
    std_dev_e: float | None = None
    std_dev_n: float | None = None
    error_ellipse: ErrorEllipse | None = None


@dataclass
class ObservationResult:
    id: str
    obs_type: ObservationType
    observed_value: float      # degrees for angular types, project linear unit for distance
    computed_value: float
    residual: float            # observed - computed, same unit as observed_value
    enabled: bool = True        # False: excluded from the adjustment (see Observation.enabled);
                                 # computed/residual are still shown for reference, but this row
                                 # contributed nothing to the solve, dof, WSS, or statistics below.
    standardized_residual: StandardizedResidual | None = None


@dataclass
class ConvergenceRecord:
    iteration: int
    max_abs_correction: float


@dataclass
class AdjustmentResult:
    status: AdjustmentStatus
    message: str
    is_valid: bool  # True only for CONVERGED with no datum defect
    iterations: int
    convergence_history: list[ConvergenceRecord] = field(default_factory=list)
    points: dict[str, PointResult] = field(default_factory=dict)
    observations: list[ObservationResult] = field(default_factory=list)
    redundancy: RedundancyReport | None = None
    connectivity: ConnectivityReport | None = None
    rank: RankReport | None = None
    variance_factor: VarianceFactorResult | None = None
    chi_square_test: ChiSquareTestResult | None = None
    unknown_order: list[str] = field(default_factory=list)  # free point ids, in unknown-vector order


class AdjustmentEngine:
    def __init__(
        self,
        network: Network,
        coord_tol: float = COORD_TOL_DEFAULT,
        max_iterations: int = MAX_ITERATIONS_DEFAULT,
        confidence_level: float = 0.95,
        rank_rel_tol: float = RANK_REL_TOL_DEFAULT,
        standardized_residual_flag_threshold: float = 3.0,
    ) -> None:
        self.network = network
        self.coord_tol = coord_tol
        self.max_iterations = max_iterations
        self.confidence_level = confidence_level
        self.rank_rel_tol = rank_rel_tol
        self.flag_threshold = standardized_residual_flag_threshold

    # -- public API ---------------------------------------------------

    def run(self) -> AdjustmentResult:
        free_ids = self.network.free_point_ids()
        n_unknowns = 2 * len(free_ids)

        # Observations with enabled=False are kept in self.network.observations
        # (so they're still shown in results/report) but never participate in
        # the solve, diagnostics, or statistics -- a temporary "unused" toggle,
        # not a deletion. `active_network` is the view the adjustment actually
        # runs against.
        active_obs = [o for o in self.network.observations if o.enabled]
        active_network = Network(points=self.network.points, observations=active_obs)

        if not free_ids:
            return AdjustmentResult(
                status=AdjustmentStatus.NO_FREE_POINTS,
                message="Network has no free points; nothing to adjust.",
                is_valid=False,
                iterations=0,
            )

        redundancy = check_redundancy(active_network, n_unknowns)
        if not redundancy.sufficient:
            return AdjustmentResult(
                status=AdjustmentStatus.INSUFFICIENT_OBSERVATIONS,
                message=(
                    f"Insufficient observations: {redundancy.n_observations} enabled observations for "
                    f"{redundancy.n_unknowns} unknowns (degrees of freedom = "
                    f"{redundancy.degrees_of_freedom}). Add observations, fix more points, or "
                    "re-enable a disabled observation."
                ),
                is_valid=False,
                iterations=0,
                redundancy=redundancy,
            )

        connectivity = check_connectivity(active_network)
        if not connectivity.is_connected:
            return AdjustmentResult(
                status=AdjustmentStatus.DISCONNECTED_NETWORK,
                message=(
                    "Network is disconnected from fixed control: "
                    f"{', '.join(connectivity.unreachable_free_points)} cannot be reached from any "
                    "fixed point through the supplied observations."
                ),
                is_valid=False,
                iterations=0,
                redundancy=redundancy,
                connectivity=connectivity,
            )

        coords = {pid: [p.easting, p.northing] for pid, p in self.network.points.items()}
        index_of = {pid: i for i, pid in enumerate(free_ids)}

        history: list[ConvergenceRecord] = []
        converged = False
        jacobian_w = np.zeros((0, n_unknowns))
        misclosure_w = np.zeros(0)
        iteration = 0

        for iteration in range(1, self.max_iterations + 1):
            jacobian, misclosure, weights = self._build_system(active_obs, coords, index_of, n_unknowns)
            sqrt_w = np.sqrt(weights)
            jacobian_w = jacobian * sqrt_w[:, None]
            misclosure_w = misclosure * sqrt_w

            dx, *_ = np.linalg.lstsq(jacobian_w, misclosure_w, rcond=None)

            max_correction = float(np.max(np.abs(dx))) if dx.size else 0.0
            history.append(ConvergenceRecord(iteration=iteration, max_abs_correction=max_correction))

            for pid, idx in index_of.items():
                coords[pid][0] += dx[2 * idx]
                coords[pid][1] += dx[2 * idx + 1]

            if max_correction < self.coord_tol:
                converged = True
                break

        if not converged:
            return AdjustmentResult(
                status=AdjustmentStatus.NOT_CONVERGED,
                message=(
                    f"Did not converge within {self.max_iterations} iterations "
                    f"(coordinate tolerance {self.coord_tol}). The last iterate is NOT a valid "
                    "solution and is not reported as adjusted coordinates."
                ),
                is_valid=False,
                iterations=iteration,
                convergence_history=history,
                redundancy=redundancy,
                connectivity=connectivity,
                unknown_order=free_ids,
            )

        # Final system at the converged coordinates, used for rank check and statistics.
        jacobian, misclosure, weights = self._build_system(active_obs, coords, index_of, n_unknowns)
        sqrt_w = np.sqrt(weights)
        jacobian_w = jacobian * sqrt_w[:, None]
        misclosure_w = misclosure * sqrt_w

        rank_report = check_rank(jacobian_w, rel_tol=self.rank_rel_tol)
        if rank_report.rank_deficient:
            return AdjustmentResult(
                status=AdjustmentStatus.RANK_DEFICIENT,
                message=(
                    f"Normal system is rank-deficient by {rank_report.deficiency} "
                    f"(rank {rank_report.rank} of {rank_report.n_unknowns} unknowns). This usually "
                    "means a datum defect: e.g. too few fixed points to remove translation, or no "
                    "distance/azimuth observation to fix orientation/scale in an angle-only network. "
                    "The engine will not silently invent a constraint to force a solution."
                ),
                is_valid=False,
                iterations=iteration,
                convergence_history=history,
                redundancy=redundancy,
                connectivity=connectivity,
                rank=rank_report,
                unknown_order=free_ids,
            )

        # --- Covariance (cofactor matrix Qxx) via SVD of the weighted Jacobian ---
        u, s, vt = np.linalg.svd(jacobian_w, full_matrices=False)
        s_inv2 = np.where(s > 0, 1.0 / (s ** 2), 0.0)
        qxx = (vt.T * s_inv2) @ vt  # (A_w^T A_w)^-1, n_unknowns x n_unknowns

        dx_final, *_ = np.linalg.lstsq(jacobian_w, misclosure_w, rcond=None)
        residuals_w = misclosure_w - jacobian_w @ dx_final
        wss = max(float(residuals_w @ residuals_w), 0.0)

        dof = redundancy.degrees_of_freedom
        var_factor = variance_factor(wss, dof)
        chi2 = global_chi_square_test(wss, dof)

        # Residuals in original (unweighted) observation units: v = b - A dx_total = misclosure
        # at convergence is ~0 by construction of the loop only if we recompute at final coords;
        # here `misclosure` (unweighted) IS the final residual vector (observed - computed at the
        # converged coordinates), already wrapped for angular types.
        residuals_unweighted = misclosure

        # Qvv diagonal: Qll - A Qxx A^T, where Qll = diag(1/weight) (independent obs).
        qll_diag = 1.0 / weights
        a_qxx = jacobian @ qxx
        qvv_diag = qll_diag - np.einsum("ij,ij->i", a_qxx, jacobian)
        qvv_diag = np.clip(qvv_diag, 0.0, None)

        obs_ids = [o.id for o in active_obs]
        std_residuals = standardized_residuals(
            obs_ids, residuals_unweighted, qvv_diag,
            var_factor.sigma0_squared, self.flag_threshold,
        )
        std_residual_by_id = {sr.observation_id: sr for sr in std_residuals}
        residual_by_id = {oid: r for oid, r in zip(obs_ids, residuals_unweighted)}

        points_out = self._build_point_results(coords, index_of, qxx, var_factor)
        observations_out = self._build_observation_results(coords, residual_by_id, std_residual_by_id)

        return AdjustmentResult(
            status=AdjustmentStatus.CONVERGED,
            message=f"Converged in {iteration} iteration(s).",
            is_valid=True,
            iterations=iteration,
            convergence_history=history,
            points=points_out,
            observations=observations_out,
            redundancy=redundancy,
            connectivity=connectivity,
            rank=rank_report,
            variance_factor=var_factor,
            chi_square_test=chi2,
            unknown_order=free_ids,
        )

    # -- internals ------------------------------------------------------

    def _build_system(self, observations, coords, index_of, n_unknowns):
        n_obs = len(observations)
        jacobian = np.zeros((n_obs, n_unknowns))
        misclosure = np.zeros(n_obs)
        weights = np.zeros(n_obs)

        for row, obs in enumerate(observations):
            if obs.obs_type == ObservationType.DISTANCE:
                e1, n1 = coords[obs.from_point]
                e2, n2 = coords[obs.to_point]
                res = geometry.distance(e1, n1, e2, n2)
                misclosure[row] = obs.value - res.value
                self._place(jacobian, row, index_of, obs.from_point, res.d_wrt_from_e, res.d_wrt_from_n)
                self._place(jacobian, row, index_of, obs.to_point, res.d_wrt_to_e, res.d_wrt_to_n)
                weights[row] = 1.0 / (obs.std_dev ** 2)

            elif obs.obs_type == ObservationType.AZIMUTH:
                e1, n1 = coords[obs.from_point]
                e2, n2 = coords[obs.to_point]
                res = geometry.azimuth(e1, n1, e2, n2)
                obs_rad = np.deg2rad(obs.value)
                misclosure[row] = geometry.wrap_pm_pi(obs_rad - res.value)
                self._place(jacobian, row, index_of, obs.from_point, res.d_wrt_from_e, res.d_wrt_from_n)
                self._place(jacobian, row, index_of, obs.to_point, res.d_wrt_to_e, res.d_wrt_to_n)
                sd_rad = obs.std_dev_radians()
                weights[row] = 1.0 / (sd_rad ** 2)

            elif obs.obs_type == ObservationType.ANGLE:
                e_st, n_st = coords[obs.from_point]
                e_bs, n_bs = coords[obs.to_point]
                e_fs, n_fs = coords[obs.at_point]
                res = geometry.horizontal_angle(e_st, n_st, e_bs, n_bs, e_fs, n_fs)
                obs_rad = np.deg2rad(obs.value)
                misclosure[row] = geometry.wrap_pm_pi(obs_rad - res.value)
                self._place(jacobian, row, index_of, obs.from_point, res.d_wrt_station_e, res.d_wrt_station_n)
                self._place(jacobian, row, index_of, obs.to_point, res.d_wrt_backsight_e, res.d_wrt_backsight_n)
                self._place(jacobian, row, index_of, obs.at_point, res.d_wrt_foresight_e, res.d_wrt_foresight_n)
                sd_rad = obs.std_dev_radians()
                weights[row] = 1.0 / (sd_rad ** 2)

            else:  # pragma: no cover - exhaustive enum
                raise ValueError(f"Unknown observation type: {obs.obs_type}")

        return jacobian, misclosure, weights

    @staticmethod
    def _place(jacobian, row, index_of, point_id, d_e, d_n):
        idx = index_of.get(point_id)
        if idx is None:
            return  # fixed point: no unknown column, partial is simply not used
        jacobian[row, 2 * idx] += d_e
        jacobian[row, 2 * idx + 1] += d_n

    def _build_point_results(self, coords, index_of, qxx, var_factor) -> dict[str, PointResult]:
        out: dict[str, PointResult] = {}
        for pid, point in self.network.points.items():
            if point.kind == PointKind.FIXED:
                out[pid] = PointResult(
                    id=pid, kind=PointKind.FIXED,
                    easting=coords[pid][0], northing=coords[pid][1],
                )
                continue
            idx = index_of[pid]
            e_adj, n_adj = coords[pid]
            correction_e = e_adj - point.easting
            correction_n = n_adj - point.northing
            block = qxx[2 * idx:2 * idx + 2, 2 * idx:2 * idx + 2]
            sigma0_sq = var_factor.sigma0_squared
            if sigma0_sq is not None:
                std_e = float(np.sqrt(sigma0_sq * block[0, 0])) if block[0, 0] > 0 else None
                std_n = float(np.sqrt(sigma0_sq * block[1, 1])) if block[1, 1] > 0 else None
            else:
                std_e = std_n = None
            dof = var_factor.degrees_of_freedom
            ellipse = error_ellipse(block, sigma0_sq, dof, self.confidence_level)
            out[pid] = PointResult(
                id=pid, kind=PointKind.FREE,
                easting=e_adj, northing=n_adj,
                correction_e=correction_e, correction_n=correction_n,
                std_dev_e=std_e, std_dev_n=std_n,
                error_ellipse=ellipse,
            )
        return out

    def _build_observation_results(self, coords, residual_by_id, std_residual_by_id) -> list[ObservationResult]:
        """Builds one result row per observation in the network, INCLUDING
        disabled ones. Enabled rows get their residual from the solved
        system (`residual_by_id`, keyed by id, in radians for angular
        types); disabled rows had no row in that system, so their
        computed/residual are derived fresh from the final coordinates,
        purely for reference -- they never fed the solve, dof, WSS, or
        standardized residuals (std_residual_by_id has no entry for them)."""
        out: list[ObservationResult] = []
        for obs in self.network.observations:
            if obs.obs_type == ObservationType.DISTANCE:
                e1, n1 = coords[obs.from_point]
                e2, n2 = coords[obs.to_point]
                computed = geometry.distance(e1, n1, e2, n2).value
                if obs.id in residual_by_id:
                    residual_reported = residual_by_id[obs.id]
                else:
                    residual_reported = obs.value - computed
            else:
                if obs.obs_type == ObservationType.AZIMUTH:
                    e1, n1 = coords[obs.from_point]
                    e2, n2 = coords[obs.to_point]
                    computed_rad = geometry.azimuth(e1, n1, e2, n2).value
                else:
                    e_st, n_st = coords[obs.from_point]
                    e_bs, n_bs = coords[obs.to_point]
                    e_fs, n_fs = coords[obs.at_point]
                    computed_rad = geometry.horizontal_angle(e_st, n_st, e_bs, n_bs, e_fs, n_fs).value
                computed = float(np.degrees(computed_rad))
                if obs.id in residual_by_id:
                    residual_reported = float(np.degrees(residual_by_id[obs.id]))
                else:
                    obs_rad = np.deg2rad(obs.value)
                    residual_reported = float(np.degrees(geometry.wrap_pm_pi(obs_rad - computed_rad)))

            out.append(
                ObservationResult(
                    id=obs.id,
                    obs_type=obs.obs_type,
                    observed_value=obs.value,
                    computed_value=computed,
                    residual=residual_reported,
                    enabled=obs.enabled,
                    standardized_residual=std_residual_by_id.get(obs.id),
                )
            )
        return out
