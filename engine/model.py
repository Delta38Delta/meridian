"""Data model for a 2D horizontal survey network.

Conventions (see docs/ENGINE.md for full detail):

* Coordinates are Easting (E) and Northing (N) on a single, consistent
  planar (grid) coordinate system, in a linear unit the project declares
  once (default: meters). This engine does NOT reduce slope distances to
  horizontal, or ground distances to grid distances -- it assumes the
  caller has already done so, and "DistanceObservation" is documented as
  a horizontal, grid distance. Supplying anything else silently would
  produce a plausible-looking but wrong adjustment, so callers must not
  do that.
* Azimuths/bearings/angles are stored internally in radians, clockwise
  from North, in [0, 2*pi). Import/export and reporting use decimal
  degrees. azimuth(from, to) = atan2(dE, dN) wrapped to [0, 2*pi).
* A horizontal angle observation is an "angle right": measured clockwise
  from the backsight direction to the foresight direction, at the
  station point, in [0, 2*pi). It is computed purely from coordinates
  (no station-orientation unknown is introduced).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


class PointKind(str, Enum):
    FIXED = "fixed"      # Control. Error-free by default; see Point.std_dev for the
                         # optional constrained-adjustment case (non-zero control uncertainty).
    FREE = "free"        # Unknown point; coordinates are adjusted.


@dataclass
class Point:
    id: str
    # Optional: a point that exists only for the separate 1D leveling
    # adjustment (elevation_kind set, no horizontal role at all) doesn't
    # need coordinates -- "this is just a 1D leveling" run shouldn't require
    # inventing fake Easting/Northing. None here means "not part of the 2D
    # horizontal network"; see build_network() in engine/io_csv.py, which
    # leaves such a point out of the 2D Network it assembles rather than
    # erroring -- the 2D engine itself (engine/adjustment.py) still assumes
    # every point IN a Network has real coordinates, same as before.
    easting: Optional[float] = None
    northing: Optional[float] = None
    kind: PointKind = PointKind.FREE
    description: str = ""
    std_dev: Optional[float] = None
    elevation: Optional[float] = None
    # Accepted/stored for interop with real-world PNEZD point files, which
    # routinely carry a Z value. Never read by the 2D horizontal adjustment,
    # the geometry helpers, or its report -- that engine remains 2D horizontal
    # only. Read ONLY by the separate 1D leveling adjustment (engine/leveling.py),
    # and only for points that opt into that adjustment via elevation_kind below.
    # Only meaningful when kind == FIXED. None (the default): this control point
    # is held exactly at its given coordinates, as in v1's original "hard fixed"
    # behavior -- no uncertainty modeled, contributes no unknowns.
    # A positive value: "constrained" adjustment for this point -- its coordinates
    # become adjustable (like a free point), with a prior pulling them back toward
    # the given value, weighted by 1/std_dev^2. This is the standard way a
    # least-squares adjustment models control that is itself not perfectly known
    # (see docs/ENGINE.md section 6b). Equivalent in spirit to Star*Net's internal
    # fixed_linear_std_err, except here it is a per-point, user-supplied value
    # rather than one tiny global default.
    elevation_kind: Optional[PointKind] = None
    # Vertical-control counterpart to `kind`/`std_dev`, entirely independent of
    # them -- a point's horizontal and vertical control status are not the same
    # thing in real survey work (e.g. a benchmark with a known elevation but
    # unknown/unneeded horizontal position, or vice versa). None (the default):
    # this point does not participate in the leveling adjustment at all. FIXED:
    # a benchmark, held at `elevation` exactly unless `elevation_std_dev` is
    # given (constrained, same meaning as `std_dev` above but for elevation).
    # FREE: elevation is unknown and solved for by the leveling adjustment.
    elevation_std_dev: Optional[float] = None

    def __post_init__(self) -> None:
        if not self.id:
            raise ValueError("Point id must be a non-empty string")
        if (self.easting is None) != (self.northing is None):
            raise ValueError(
                f"Point {self.id}: easting and northing must either both be given, or both left "
                "blank (a leveling-only point with no horizontal role at all) -- one without the "
                "other isn't a valid coordinate"
            )
        if self.std_dev is not None:
            if self.kind != PointKind.FIXED:
                raise ValueError(
                    f"Point {self.id}: std_dev is only meaningful for fixed (control) points; "
                    "a free point's uncertainty is already unconstrained, not a prior to give a std_dev to"
                )
            if self.std_dev <= 0:
                raise ValueError(f"Point {self.id}: std_dev must be > 0 (got {self.std_dev})")
        if self.elevation_kind == PointKind.FIXED and self.elevation is None:
            raise ValueError(
                f"Point {self.id}: elevation_kind=fixed (a benchmark) requires an elevation value"
            )
        if self.elevation_std_dev is not None:
            if self.elevation_kind != PointKind.FIXED:
                raise ValueError(
                    f"Point {self.id}: elevation_std_dev is only meaningful for elevation_kind=fixed "
                    "(constrained benchmark); a free point's elevation is already unconstrained"
                )
            if self.elevation_std_dev <= 0:
                raise ValueError(
                    f"Point {self.id}: elevation_std_dev must be > 0 (got {self.elevation_std_dev})"
                )


class ObservationType(str, Enum):
    DISTANCE = "distance"   # Horizontal distance between two points.
    AZIMUTH = "azimuth"     # Direction from one point to another, clockwise from North.
    ANGLE = "angle"         # Horizontal angle right, at a station, from backsight to foresight.


class AngleUnit(str, Enum):
    DEGREES = "deg"
    SECONDS = "sec"   # Arc-seconds; used mainly for standard deviations.


@dataclass
class Observation:
    """A single observation.

    Field usage by observation type:

    * DISTANCE: from_point, to_point; value in the project's linear unit;
      std_dev in the same linear unit.
    * AZIMUTH: from_point, to_point; value in decimal degrees [0,360);
      std_dev in arc-seconds or decimal degrees (see std_dev_unit).
    * ANGLE: station (the point the angle is measured AT) is from_point;
      backsight is to_point; foresight is `at_point`. The observed angle
      is the clockwise angle from the backsight-to-at_point direction...
      concretely: from_point = station, to_point = backsight, at_point =
      foresight. value in decimal degrees [0,360); std_dev in arc-seconds
      or decimal degrees.

    `std_dev=None` means "use the project's default a priori error model
    for this observation type" (see engine/project.py ProjectSettings and
    AdjustmentEngine._effective_std_dev) -- resolved at adjustment time,
    not here; an observation with no explicit std_dev and no matching
    project default configured is a reported error, never a silent guess.

    An explicit `id` lets the UI and report reference a specific row
    unambiguously (e.g. when flagging a residual), independent of
    display order.
    """

    id: str
    obs_type: ObservationType
    from_point: str
    to_point: str
    value: float
    std_dev: Optional[float]
    at_point: Optional[str] = None       # Required for ANGLE only (foresight).
    std_dev_unit: AngleUnit = AngleUnit.SECONDS
    note: str = ""
    enabled: bool = True                 # False excludes this observation from the adjustment
                                          # without deleting it (data, weights, etc. are kept).

    def __post_init__(self) -> None:
        if self.std_dev is not None and self.std_dev <= 0:
            raise ValueError(
                f"Observation {self.id}: std_dev must be > 0 (got {self.std_dev}); "
                "a non-positive standard deviation is not a valid weight."
            )
        if self.obs_type == ObservationType.ANGLE and not self.at_point:
            raise ValueError(f"Observation {self.id}: ANGLE observations require at_point (foresight)")

    def std_dev_radians(self) -> float:
        """Standard deviation converted to radians, for AZIMUTH/ANGLE observations.
        Requires std_dev to already be resolved (not None) -- see this
        class's docstring and AdjustmentEngine._effective_std_dev."""
        if self.obs_type == ObservationType.DISTANCE:
            raise ValueError("std_dev_radians() is not defined for DISTANCE observations")
        if self.std_dev is None:
            raise ValueError(
                f"Observation {self.id}: std_dev_radians() called with no std_dev set -- "
                "resolve the project default first (AdjustmentEngine._effective_std_dev)"
            )
        if self.std_dev_unit == AngleUnit.SECONDS:
            return (self.std_dev / 3600.0) * (3.141592653589793 / 180.0)
        return self.std_dev * (3.141592653589793 / 180.0)


@dataclass
class Network:
    points: dict[str, Point] = field(default_factory=dict)
    observations: list[Observation] = field(default_factory=list)

    def add_point(self, point: Point) -> None:
        if point.id in self.points:
            raise ValueError(f"Duplicate point id: {point.id}")
        self.points[point.id] = point

    def add_observation(self, obs: Observation) -> None:
        for pid in self._referenced_point_ids(obs):
            if pid not in self.points:
                raise ValueError(f"Observation {obs.id} references unknown point id: {pid}")
        self.observations.append(obs)

    @staticmethod
    def _referenced_point_ids(obs: Observation) -> list[str]:
        ids = [obs.from_point, obs.to_point]
        if obs.at_point:
            ids.append(obs.at_point)
        return ids

    def free_point_ids(self) -> list[str]:
        return sorted(pid for pid, p in self.points.items() if p.kind == PointKind.FREE)

    def fixed_point_ids(self) -> list[str]:
        return sorted(pid for pid, p in self.points.items() if p.kind == PointKind.FIXED)

    def constrained_fixed_point_ids(self) -> list[str]:
        """Fixed points with a std_dev set: control that is adjustable, with a
        weighted prior toward its given coordinates, rather than held exactly."""
        return sorted(
            pid for pid, p in self.points.items() if p.kind == PointKind.FIXED and p.std_dev is not None
        )

    def unknown_point_ids(self) -> list[str]:
        """Every point that gets unknown coordinate columns in the solve:
        free points, plus constrained-fixed points."""
        return sorted(self.free_point_ids() + self.constrained_fixed_point_ids())
