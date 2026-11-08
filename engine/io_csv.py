"""CSV import/export for points and observations.

Import is intentionally strict: every row is validated, and ALL problems
found are collected and raised together (as a NetworkValidationError)
rather than stopping at the first error or silently skipping bad rows.
Nothing is auto-corrected (e.g. a missing std_dev is an error, never
defaulted to some assumed precision) -- see the project's design
principle of never silently inventing inputs.

Expected CSV schemas:

points.csv columns: id, easting, northing, kind, description, std_dev
  - kind: "fixed" or "free" (case-insensitive)
  - std_dev: optional, in the project's linear unit. Only meaningful when
    kind=fixed: absent/blank means this control point is held exactly (the
    original v1 behavior); a positive value makes it a CONSTRAINED fixed
    point -- its coordinates become adjustable, pulled back toward the
    given value with weight 1/std_dev^2, and its own uncertainty feeds the
    adjustment's statistics. Setting it on a kind=free row is an error.

observations.csv columns:
  id, obs_type, from_point, to_point, at_point, value, std_dev, std_dev_unit, note, enabled
  - obs_type: "distance" | "azimuth" | "angle" (case-insensitive)
  - at_point: required for "angle" rows (the foresight point), blank otherwise
  - std_dev_unit: "sec" or "deg"; ignored for distance rows (always the
    project's linear unit)
  - enabled: optional; "true"/"false" (also accepts "1"/"0", "yes"/"no",
    case-insensitive). Defaults to true (used) when the column is absent
    or blank. A row with enabled=false is kept exactly as given and shown
    in all outputs, but excluded from the adjustment -- the equivalent of
    a temporary "unused" toggle rather than deleting the row.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field

from .model import AngleUnit, Network, Observation, ObservationType, Point, PointKind

POINTS_FIELDS = ["id", "easting", "northing", "kind", "description", "std_dev"]
OBSERVATIONS_FIELDS = [
    "id", "obs_type", "from_point", "to_point", "at_point", "value", "std_dev", "std_dev_unit", "note", "enabled",
]

_TRUE_VALUES = {"true", "1", "yes", "y"}
_FALSE_VALUES = {"false", "0", "no", "n"}


class NetworkValidationError(ValueError):
    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("Network validation failed:\n" + "\n".join(f"  - {e}" for e in errors))


def _get(row: dict, key: str) -> str:
    return (row.get(key) or "").strip()


def parse_points_csv(text: str) -> tuple[list[Point], list[str]]:
    errors: list[str] = []
    points: list[Point] = []
    seen_ids: set[str] = set()
    reader = csv.DictReader(io.StringIO(text))
    missing = [f for f in ("id", "easting", "northing") if f not in (reader.fieldnames or [])]
    if missing:
        raise NetworkValidationError([f"points.csv is missing required column(s): {missing}"])

    for line_no, row in enumerate(reader, start=2):  # header is line 1
        pid = _get(row, "id")
        if not pid:
            errors.append(f"points.csv line {line_no}: empty id")
            continue
        if pid in seen_ids:
            errors.append(f"points.csv line {line_no}: duplicate point id '{pid}'")
            continue
        seen_ids.add(pid)

        try:
            easting = float(_get(row, "easting"))
        except ValueError:
            errors.append(f"points.csv line {line_no} ({pid}): easting is not a number")
            continue
        try:
            northing = float(_get(row, "northing"))
        except ValueError:
            errors.append(f"points.csv line {line_no} ({pid}): northing is not a number")
            continue

        kind_raw = _get(row, "kind").lower() or "free"
        if kind_raw not in ("fixed", "free"):
            errors.append(f"points.csv line {line_no} ({pid}): kind must be 'fixed' or 'free', got '{kind_raw}'")
            continue
        kind = PointKind.FIXED if kind_raw == "fixed" else PointKind.FREE

        std_dev_raw = _get(row, "std_dev")
        std_dev: float | None = None
        if std_dev_raw:
            try:
                std_dev = float(std_dev_raw)
            except ValueError:
                errors.append(f"points.csv line {line_no} ({pid}): std_dev is not a number")
                continue
            if std_dev <= 0:
                errors.append(f"points.csv line {line_no} ({pid}): std_dev must be > 0, got {std_dev}")
                continue
            if kind != PointKind.FIXED:
                errors.append(
                    f"points.csv line {line_no} ({pid}): std_dev is only meaningful for kind=fixed "
                    f"(constrained control); got kind='{kind_raw}'"
                )
                continue

        points.append(
            Point(
                id=pid, easting=easting, northing=northing, kind=kind,
                description=_get(row, "description"), std_dev=std_dev,
            )
        )

    if errors:
        raise NetworkValidationError(errors)
    return points, []


def parse_observations_csv(text: str) -> tuple[list[Observation], list[str]]:
    errors: list[str] = []
    observations: list[Observation] = []
    seen_ids: set[str] = set()
    reader = csv.DictReader(io.StringIO(text))
    required = ["id", "obs_type", "from_point", "to_point", "value", "std_dev"]
    missing = [f for f in required if f not in (reader.fieldnames or [])]
    if missing:
        raise NetworkValidationError([f"observations.csv is missing required column(s): {missing}"])

    for line_no, row in enumerate(reader, start=2):
        oid = _get(row, "id")
        if not oid:
            errors.append(f"observations.csv line {line_no}: empty id")
            continue
        if oid in seen_ids:
            errors.append(f"observations.csv line {line_no}: duplicate observation id '{oid}'")
            continue
        seen_ids.add(oid)

        type_raw = _get(row, "obs_type").lower()
        try:
            obs_type = ObservationType(type_raw)
        except ValueError:
            errors.append(
                f"observations.csv line {line_no} ({oid}): obs_type must be one of "
                f"distance/azimuth/angle, got '{type_raw}'"
            )
            continue

        from_point = _get(row, "from_point")
        to_point = _get(row, "to_point")
        at_point = _get(row, "at_point") or None
        if not from_point or not to_point:
            errors.append(f"observations.csv line {line_no} ({oid}): from_point/to_point are required")
            continue
        if obs_type == ObservationType.ANGLE and not at_point:
            errors.append(f"observations.csv line {line_no} ({oid}): angle observations require at_point")
            continue

        try:
            value = float(_get(row, "value"))
        except ValueError:
            errors.append(f"observations.csv line {line_no} ({oid}): value is not a number")
            continue
        try:
            std_dev = float(_get(row, "std_dev"))
        except ValueError:
            errors.append(f"observations.csv line {line_no} ({oid}): std_dev is not a number")
            continue
        if std_dev <= 0:
            errors.append(f"observations.csv line {line_no} ({oid}): std_dev must be > 0, got {std_dev}")
            continue

        unit_raw = _get(row, "std_dev_unit").lower() or "sec"
        if unit_raw not in ("sec", "deg"):
            errors.append(
                f"observations.csv line {line_no} ({oid}): std_dev_unit must be 'sec' or 'deg', got '{unit_raw}'"
            )
            continue
        std_dev_unit = AngleUnit.SECONDS if unit_raw == "sec" else AngleUnit.DEGREES

        enabled_raw = _get(row, "enabled").lower()
        if not enabled_raw or enabled_raw in _TRUE_VALUES:
            enabled = True
        elif enabled_raw in _FALSE_VALUES:
            enabled = False
        else:
            errors.append(
                f"observations.csv line {line_no} ({oid}): enabled must be true/false, got '{enabled_raw}'"
            )
            continue

        try:
            observations.append(
                Observation(
                    id=oid, obs_type=obs_type, from_point=from_point, to_point=to_point,
                    at_point=at_point, value=value, std_dev=std_dev, std_dev_unit=std_dev_unit,
                    note=_get(row, "note"), enabled=enabled,
                )
            )
        except ValueError as exc:
            errors.append(f"observations.csv line {line_no} ({oid}): {exc}")

    if errors:
        raise NetworkValidationError(errors)
    return observations, []


def build_network(points: list[Point], observations: list[Observation]) -> Network:
    """Assembles a Network from already-parsed rows, validating
    cross-references (observations referring to unknown points) and
    the minimal structural requirement of at least one fixed point."""
    errors: list[str] = []
    network = Network()
    for p in points:
        try:
            network.add_point(p)
        except ValueError as exc:
            errors.append(str(exc))

    if not network.fixed_point_ids():
        errors.append("Network has no fixed (control) points; cannot establish a datum.")

    for o in observations:
        try:
            network.add_observation(o)
        except ValueError as exc:
            errors.append(str(exc))

    if errors:
        raise NetworkValidationError(errors)
    return network


def points_to_csv(network: Network, adjusted_coords: dict[str, tuple[float, float]] | None = None) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=POINTS_FIELDS)
    writer.writeheader()
    for pid, p in sorted(network.points.items()):
        e, n = adjusted_coords.get(pid, (p.easting, p.northing)) if adjusted_coords else (p.easting, p.northing)
        writer.writerow({
            "id": pid, "easting": e, "northing": n,
            "kind": p.kind.value, "description": p.description,
            "std_dev": p.std_dev if p.std_dev is not None else "",
        })
    return buf.getvalue()
