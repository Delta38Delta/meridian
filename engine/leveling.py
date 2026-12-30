"""1D differential-leveling network adjustment.

A second, independent weighted least-squares solver for vertical control
-- entirely decoupled from the 2D horizontal adjustment in adjustment.py.
This mirrors how real survey work is commonly done: horizontal and
vertical networks are adjusted separately, not as one combined 3D solve
(see docs/ENGINE.md section 10 for the full writeup and the single
exception to that separation, noted there).

A point's participation here is governed by `Point.elevation_kind`, which
is independent of `Point.kind` (the horizontal fixed/free flag) -- see
the docstring on that field in model.py. A `LevelObservation` is a
REDUCED height-difference value (elev(to) - elev(from)), already
corrected from field readings, exactly like `Observation.DISTANCE` is a
reduced horizontal distance rather than a raw slope distance -- see this
module's `LevelObservation` docstring.

Unlike the 2D horizontal adjustment, this system is EXACTLY LINEAR in its
unknowns (absolute elevations): a height-difference observation is
already a linear function of the two elevations it relates, so no
approximate starting values or Gauss-Newton iteration are needed -- one
direct weighted least-squares solve via SVD (`numpy.linalg.lstsq`, for
the same rank-revealing stability reasons given in adjustment.py point 5).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional

import numpy as np

from .diagnostics import ConnectivityReport, RankReport, RedundancyReport, check_rank
from .model import Point, PointKind
from .project import ProjectSettings
from .stats import (
    ChiSquareTestResult,
    StandardizedResidual,
    VarianceFactorResult,
    global_chi_square_test,
    precision_scale,
    standardized_residuals,
    variance_factor,
)

RANK_REL_TOL_DEFAULT = 1e-8


@dataclass
class LevelObservation:
    """value = elevation(to_point) - elevation(from_point), in the
    project's linear unit; std_dev in the same unit, or None to fall back
    to the project's default leveling error model (see ProjectSettings.
    default_level_std_dev and LevelAdjustmentEngine._effective_std_dev).
    This is a REDUCED differential-leveling height difference (the result
    of a backsight/foresight run already reduced to a single number) --
    not raw staff readings. Raw-reading import is a separate, not-yet-built
    concern (see the project_pnezd_future_import memory)."""

    id: str
    from_point: str
    to_point: str
    value: float
    std_dev: Optional[float] = None  # None means "use the project's default leveling error
                                      # model" (see LevelAdjustmentEngine._effective_std_dev)
                                      # -- resolved at adjustment time, not here.
    note: str = ""
    enabled: bool = True  # False excludes this observation from the adjustment
                          # without deleting it, exactly like Observation.enabled.

    def __post_init__(self) -> None:
        if self.std_dev is not None and self.std_dev <= 0:
            raise ValueError(
                f"Level observation {self.id}: std_dev must be > 0 (got {self.std_dev}); "
                "a non-positive standard deviation is not a valid weight."
            )


@dataclass
class LevelNetwork:
    """Points are the SAME Point objects (by id) the 2D horizontal
    Network may also hold -- a point can be part of the horizontal
    network, this leveling network, both, or neither; only
    `Point.elevation_kind` governs participation here."""

    points: dict[str, Point] = field(default_factory=dict)
    observations: list[LevelObservation] = field(default_factory=list)

    def add_observation(self, obs: LevelObservation) -> None:
        for pid in (obs.from_point, obs.to_point):
            point = self.points.get(pid)
            if point is None:
                raise ValueError(f"Level observation {obs.id} references unknown point id: {pid}")
            if point.elevation_kind is None:
                raise ValueError(
                    f"Level observation {obs.id} references point '{pid}', which has no "
                    "elevation_kind set (fixed/free) -- it is not part of a leveling network"
                )
        self.observations.append(obs)

    def free_point_ids(self) -> list[str]:
        return sorted(pid for pid, p in self.points.items() if p.elevation_kind == PointKind.FREE)

    def fixed_point_ids(self) -> list[str]:
        return sorted(pid for pid, p in self.points.items() if p.elevation_kind == PointKind.FIXED)

    def constrained_fixed_point_ids(self) -> list[str]:
        return sorted(
            pid for pid, p in self.points.items()
            if p.elevation_kind == PointKind.FIXED and p.elevation_std_dev is not None
        )

    def unknown_point_ids(self) -> list[str]:
        return sorted(self.free_point_ids() + self.constrained_fixed_point_ids())


def _check_connectivity(network: LevelNetwork) -> ConnectivityReport:
    adjacency: dict[str, set[str]] = {pid: set() for pid in network.points}
    referenced: set[str] = set()
    for obs in network.observations:
        a, b = obs.from_point, obs.to_point
        referenced.update((a, b))
        adjacency[a].add(b)
        adjacency[b].add(a)

    fixed_ids = set(network.fixed_point_ids())
    visited: set[str] = set(fixed_ids)
    frontier = list(fixed_ids)
    while frontier:
        current = frontier.pop()
        for neighbor in adjacency.get(current, ()):
            if neighbor not in visited:
                visited.add(neighbor)
                frontier.append(neighbor)

    free_ids = network.free_point_ids()
    unreachable = [pid for pid in free_ids if pid not in visited]
    isolated = [
        pid for pid, p in network.points.items()
        if p.elevation_kind is not None and pid not in referenced
    ]
    return ConnectivityReport(is_connected=not unreachable, unreachable_free_points=unreachable, isolated_points=isolated)


def _check_redundancy(network: LevelNetwork, n_unknowns: int, extra_observations: int = 0) -> RedundancyReport:
    n_obs = len(network.observations) + extra_observations
    dof = n_obs - n_unknowns
    return RedundancyReport(n_observations=n_obs, n_unknowns=n_unknowns, degrees_of_freedom=dof, sufficient=dof >= 0)


class LevelAdjustmentStatus(str, Enum):
    CONVERGED = "converged"  # Kept for naming parity with AdjustmentStatus/the report/UI, even
                             # though this solve is a single direct linear solution, not iterative.
    INSUFFICIENT_OBSERVATIONS = "insufficient_observations"
    DISCONNECTED_NETWORK = "disconnected_network"
    RANK_DEFICIENT = "rank_deficient"
    NO_FREE_POINTS = "no_free_points"
    MISSING_STD_DEV = "missing_std_dev"


@dataclass
class LevelPointResult:
    id: str
    elevation_kind: PointKind
    elevation: float
    correction: float | None = None   # None for hard-fixed points, or a free point with no given elevation
    std_dev: float | None = None


@dataclass
class LevelObservationResult:
    id: str
    observed_value: float
    computed_value: float
    residual: float
    enabled: bool = True
    standardized_residual: StandardizedResidual | None = None


@dataclass
class LevelAdjustmentResult:
    status: LevelAdjustmentStatus
    message: str
    is_valid: bool
    points: dict[str, LevelPointResult] = field(default_factory=dict)
    observations: list[LevelObservationResult] = field(default_factory=list)
    redundancy: RedundancyReport | None = None
    connectivity: ConnectivityReport | None = None
    rank: RankReport | None = None
    variance_factor: VarianceFactorResult | None = None
    chi_square_test: ChiSquareTestResult | None = None
    unknown_order: list[str] = field(default_factory=list)


class LevelAdjustmentEngine:
    def __init__(
        self,
        network: LevelNetwork,
        project_settings: ProjectSettings | None = None,
        rank_rel_tol: float = RANK_REL_TOL_DEFAULT,
        standardized_residual_flag_threshold: float = 3.0,
    ) -> None:
        self.network = network
        self.project_settings = project_settings or ProjectSettings()
        self.rank_rel_tol = rank_rel_tol
        self.flag_threshold = standardized_residual_flag_threshold

    def _effective_std_dev(self, obs: LevelObservation) -> float:
        """obs.std_dev if given, else the project's default leveling a
        priori error (see engine/project.py). Raises ValueError (caught by
        `run()` into a clean MISSING_STD_DEV result, never a crash) if
        std_dev is blank and no default is configured."""
        if obs.std_dev is not None:
            return obs.std_dev
        sd = self.project_settings.default_level_std_dev
        if sd is None:
            raise ValueError(
                f"Level observation {obs.id}: no std_dev given, and the project has no default "
                "leveling error model configured (set one on the project start page)"
            )
        return sd

    def run(self) -> LevelAdjustmentResult:
        unknown_ids = self.network.unknown_point_ids()
        n_unknowns = len(unknown_ids)
        constrained_points = [self.network.points[pid] for pid in self.network.constrained_fixed_point_ids()]
        n_pseudo_obs = len(constrained_points)

        active_obs = [o for o in self.network.observations if o.enabled]
        active_network = LevelNetwork(points=self.network.points, observations=active_obs)

        std_dev_errors: list[str] = []
        for obs in active_obs:
            try:
                self._effective_std_dev(obs)
            except ValueError as exc:
                std_dev_errors.append(str(exc))
        if std_dev_errors:
            return LevelAdjustmentResult(
                status=LevelAdjustmentStatus.MISSING_STD_DEV,
                message=(
                    "Cannot run adjustment -- missing standard deviation with no usable project "
                    "default:\n- " + "\n- ".join(std_dev_errors)
                ),
                is_valid=False,
            )

        if not unknown_ids:
            return LevelAdjustmentResult(
                status=LevelAdjustmentStatus.NO_FREE_POINTS,
                message="Leveling network has no free (or constrained-fixed) points; nothing to adjust.",
                is_valid=False,
            )

        if not self.network.fixed_point_ids():
            return LevelAdjustmentResult(
                status=LevelAdjustmentStatus.DISCONNECTED_NETWORK,
                message=(
                    "No benchmark: in the Points table, set Elev. Kind to fixed on at least one point "
                    "with a known elevation."
                ),
                is_valid=False,
                connectivity=_check_connectivity(active_network),
            )

        redundancy = _check_redundancy(active_network, n_unknowns, extra_observations=n_pseudo_obs)
        if not redundancy.sufficient:
            return LevelAdjustmentResult(
                status=LevelAdjustmentStatus.INSUFFICIENT_OBSERVATIONS,
                message=(
                    f"Insufficient observations: {redundancy.n_observations} enabled observations for "
                    f"{redundancy.n_unknowns} unknowns (degrees of freedom = "
                    f"{redundancy.degrees_of_freedom}). Add height-difference observations, fix more "
                    "benchmarks, or re-enable a disabled observation."
                ),
                is_valid=False,
                redundancy=redundancy,
            )

        connectivity = _check_connectivity(active_network)
        if not connectivity.is_connected:
            return LevelAdjustmentResult(
                status=LevelAdjustmentStatus.DISCONNECTED_NETWORK,
                message=(
                    "Leveling network is disconnected from fixed benchmarks: "
                    f"{', '.join(connectivity.unreachable_free_points)} cannot be reached from any "
                    "fixed point through the supplied height-difference observations."
                ),
                is_valid=False,
                redundancy=redundancy,
                connectivity=connectivity,
            )

        index_of = {pid: i for i, pid in enumerate(unknown_ids)}
        n_obs = len(active_obs)
        jacobian = np.zeros((n_obs + n_pseudo_obs, n_unknowns))
        misclosure = np.zeros(n_obs + n_pseudo_obs)
        weights = np.zeros(n_obs + n_pseudo_obs)

        # Hard-fixed (exact) benchmarks contribute a known constant; free and
        # constrained-fixed points instead get an unknown column (see below) --
        # this dict holds ONLY the former.
        known_elevation = {
            pid: p.elevation for pid, p in self.network.points.items()
            if p.elevation_kind == PointKind.FIXED and p.elevation_std_dev is None
        }

        for row, obs in enumerate(active_obs):
            idx_from = index_of.get(obs.from_point)
            idx_to = index_of.get(obs.to_point)
            known_from = known_elevation.get(obs.from_point, 0.0)
            known_to = known_elevation.get(obs.to_point, 0.0)
            misclosure[row] = obs.value - (known_to - known_from)
            if idx_from is not None:
                jacobian[row, idx_from] -= 1.0
            if idx_to is not None:
                jacobian[row, idx_to] += 1.0
            weights[row] = 1.0 / (self._effective_std_dev(obs) ** 2)

        # Pseudo-observations for constrained-fixed benchmarks: "this point's
        # elevation equals its given value", weighted by 1/elevation_std_dev^2
        # -- exactly the horizontal engine's constrained-control treatment
        # (adjustment.py._build_system), but for a single scalar unknown.
        row = n_obs
        for point in constrained_points:
            idx = index_of[point.id]
            jacobian[row, idx] = 1.0
            misclosure[row] = point.elevation
            weights[row] = 1.0 / (point.elevation_std_dev ** 2)
            row += 1

        sqrt_w = np.sqrt(weights)
        jacobian_w = jacobian * sqrt_w[:, None]
        misclosure_w = misclosure * sqrt_w

        rank_report = check_rank(jacobian_w, rel_tol=self.rank_rel_tol)
        if rank_report.rank_deficient:
            return LevelAdjustmentResult(
                status=LevelAdjustmentStatus.RANK_DEFICIENT,
                message=(
                    f"Normal system is rank-deficient by {rank_report.deficiency} "
                    f"(rank {rank_report.rank} of {rank_report.n_unknowns} unknowns). This usually "
                    "means a datum defect: no fixed benchmark reachable to anchor the network's "
                    "absolute elevations. The engine will not silently invent a constraint to force "
                    "a solution."
                ),
                is_valid=False,
                redundancy=redundancy,
                connectivity=connectivity,
                rank=rank_report,
                unknown_order=unknown_ids,
            )

        u, s, vt = np.linalg.svd(jacobian_w, full_matrices=False)
        s_inv2 = np.where(s > 0, 1.0 / (s ** 2), 0.0)
        qxx = (vt.T * s_inv2) @ vt

        x, *_ = np.linalg.lstsq(jacobian_w, misclosure_w, rcond=None)
        residuals_w = misclosure_w - jacobian_w @ x
        wss = max(float(residuals_w @ residuals_w), 0.0)

        dof = redundancy.degrees_of_freedom
        var_factor = variance_factor(wss, dof)
        chi2 = global_chi_square_test(wss, dof, alpha=1.0 - self.project_settings.chi_square_significance)

        residuals_unweighted = misclosure - jacobian @ x

        qll_diag = 1.0 / weights
        a_qxx = jacobian @ qxx
        qvv_diag = qll_diag - np.einsum("ij,ij->i", a_qxx, jacobian)
        qvv_diag = np.clip(qvv_diag, 0.0, None)

        obs_ids = [o.id for o in active_obs]
        std_residuals = standardized_residuals(
            obs_ids, residuals_unweighted, np.sqrt(qll_diag), qvv_diag, self.flag_threshold,
        )
        std_residual_by_id = {sr.observation_id: sr for sr in std_residuals}
        residual_by_id = {oid: r for oid, r in zip(obs_ids, residuals_unweighted)}

        final_elevation: dict[str, float] = dict(known_elevation)
        for pid, idx in index_of.items():
            final_elevation[pid] = float(x[idx])

        points_out = self._build_point_results(final_elevation, index_of, qxx, precision_scale(var_factor, chi2))
        observations_out = self._build_observation_results(final_elevation, residual_by_id, std_residual_by_id)

        return LevelAdjustmentResult(
            status=LevelAdjustmentStatus.CONVERGED,
            message="Converged (direct linear solution).",
            is_valid=True,
            points=points_out,
            observations=observations_out,
            redundancy=redundancy,
            connectivity=connectivity,
            rank=rank_report,
            variance_factor=var_factor,
            chi_square_test=chi2,
            unknown_order=unknown_ids,
        )

    def _build_point_results(self, final_elevation, index_of, qxx, scale) -> dict[str, LevelPointResult]:
        out: dict[str, LevelPointResult] = {}
        for pid, point in self.network.points.items():
            if point.elevation_kind is None:
                continue
            idx = index_of.get(pid)
            if idx is None:
                out[pid] = LevelPointResult(id=pid, elevation_kind=PointKind.FIXED, elevation=point.elevation)
                continue
            elevation = final_elevation[pid]
            correction = (elevation - point.elevation) if point.elevation is not None else None
            variance = qxx[idx, idx]
            std_dev = float(np.sqrt(scale * variance)) if variance > 0 else None
            out[pid] = LevelPointResult(
                id=pid, elevation_kind=point.elevation_kind, elevation=elevation,
                correction=correction, std_dev=std_dev,
            )
        return out

    def _build_observation_results(self, final_elevation, residual_by_id, std_residual_by_id) -> list[LevelObservationResult]:
        out: list[LevelObservationResult] = []
        for obs in self.network.observations:
            computed = final_elevation[obs.to_point] - final_elevation[obs.from_point]
            if obs.id in residual_by_id:
                residual = float(residual_by_id[obs.id])
            else:
                residual = obs.value - computed
            out.append(
                LevelObservationResult(
                    id=obs.id, observed_value=obs.value, computed_value=computed,
                    residual=residual, enabled=obs.enabled,
                    standardized_residual=std_residual_by_id.get(obs.id),
                )
            )
        return out
