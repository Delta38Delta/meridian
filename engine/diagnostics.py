"""Pre- and post-solve network diagnostics.

These checks exist so the engine never silently hands back a solution
(or a crash) for a network that is fundamentally not solvable as
specified. They are checked in this order:

1. insufficient observations (negative degrees of freedom)
2. disconnected network (a free point has no path, through shared
   observations, to any fixed point)
3. numerical rank deficiency of the (weighted) Jacobian at convergence,
   which also catches datum defects that (1)/(2) don't, e.g. a network
   with angles only and a single fixed point (no distance/azimuth to
   fix scale/orientation).
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .model import Network, PointKind


@dataclass
class ConnectivityReport:
    is_connected: bool
    unreachable_free_points: list[str] = field(default_factory=list)
    isolated_points: list[str] = field(default_factory=list)  # referenced by zero observations


def check_connectivity(network: Network) -> ConnectivityReport:
    adjacency: dict[str, set[str]] = {pid: set() for pid in network.points}
    referenced: set[str] = set()

    for obs in network.observations:
        ids = [obs.from_point, obs.to_point] + ([obs.at_point] if obs.at_point else [])
        referenced.update(ids)
        for a in ids:
            for b in ids:
                if a != b:
                    adjacency[a].add(b)

    fixed_ids = set(network.fixed_point_ids())
    visited: set[str] = set()
    frontier = list(fixed_ids)
    visited.update(fixed_ids)
    while frontier:
        current = frontier.pop()
        for neighbor in adjacency.get(current, ()):
            if neighbor not in visited:
                visited.add(neighbor)
                frontier.append(neighbor)

    free_ids = network.free_point_ids()
    unreachable = [pid for pid in free_ids if pid not in visited]
    isolated = [pid for pid in network.points if pid not in referenced]

    return ConnectivityReport(
        is_connected=not unreachable,
        unreachable_free_points=unreachable,
        isolated_points=isolated,
    )


@dataclass
class RedundancyReport:
    n_observations: int
    n_unknowns: int
    degrees_of_freedom: int
    sufficient: bool


def check_redundancy(network: Network, n_unknowns: int, extra_observations: int = 0) -> RedundancyReport:
    """`extra_observations` counts constraint rows that aren't `Observation`
    objects in `network.observations` -- specifically, the two pseudo-
    observations (one per coordinate) a constrained-fixed point contributes.
    Each such point adds exactly 2 unknowns and 2 pseudo-observations, so it
    does not change redundancy by itself; passing this keeps the reported
    degrees of freedom correct without inventing fake Observation rows."""
    n_obs = len(network.observations) + extra_observations
    dof = n_obs - n_unknowns
    return RedundancyReport(
        n_observations=n_obs,
        n_unknowns=n_unknowns,
        degrees_of_freedom=dof,
        sufficient=dof >= 0,
    )


@dataclass
class RankReport:
    n_unknowns: int
    rank: int
    singular_values: list[float]
    rank_deficient: bool
    deficiency: int


def check_rank(jacobian_weighted: np.ndarray, rel_tol: float = 1e-8) -> RankReport:
    """Numerical rank check via SVD singular values, rather than inverting
    the normal matrix (which would mask near-singularity)."""
    n_unknowns = jacobian_weighted.shape[1]
    singular_values = np.linalg.svd(jacobian_weighted, compute_uv=False)
    if singular_values.size == 0:
        rank = 0
    else:
        threshold = singular_values[0] * rel_tol * max(jacobian_weighted.shape)
        rank = int(np.sum(singular_values > threshold))
    deficiency = n_unknowns - rank
    return RankReport(
        n_unknowns=n_unknowns,
        rank=rank,
        singular_values=[float(s) for s in singular_values],
        rank_deficient=deficiency > 0,
        deficiency=max(deficiency, 0),
    )
