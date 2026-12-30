"""CSV import/export for points and observations.

Import is intentionally strict: every row is validated, and ALL problems
found are collected and raised together (as a NetworkValidationError)
rather than stopping at the first error or silently skipping bad rows.
Nothing is auto-corrected -- see the project's design principle of never
silently inventing inputs. The one deliberate exception: an
observations.csv row may leave std_dev blank, in which case the project's
default a priori error model for that observation type is used instead
(see engine/project.py ProjectSettings) -- that is an explicit, configured
fallback, not a guess, and it is still a reported error if no matching
default is configured for that type.

Expected CSV schemas:

points.csv columns:
  id, northing, easting, elevation, description, kind, std_dev, elevation_kind, elevation_std_dev
  - Column order follows the standard survey PNEZD convention (Point,
    Northing, Easting, Elevation, Description), with Meridian's own
    fields appended after it.
  - northing/easting: both optional, but only together -- blank BOTH for a
    point used only in the separate 1D leveling adjustment below (it has
    no horizontal role at all, so there's nothing to give it); blank just
    one is an error, same as Point.__post_init__ in engine/model.py. Such a
    point is simply left out of the 2D Network (see build_network()) --
    referencing it from a 2D observation then fails the same way
    referencing any other undefined point id does.
  - elevation: optional. Required if elevation_kind=fixed (see below);
    otherwise just stored for interop with real-world point files (which
    commonly carry a Z) without being read by anything. Leave blank if you
    don't have one.
  - kind: "fixed" or "free" (case-insensitive) -- HORIZONTAL control status,
    read by the 2D adjustment (engine/adjustment.py).
  - std_dev: optional, in the project's linear unit. Only meaningful when
    kind=fixed: absent/blank means this control point is held exactly (the
    original v1 behavior); a positive value makes it a CONSTRAINED fixed
    point -- its coordinates become adjustable, pulled back toward the
    given value with weight 1/std_dev^2, and its own uncertainty feeds the
    adjustment's statistics. Setting it on a kind=free row is an error.
  - elevation_kind: optional, "fixed" or "free" (case-insensitive). VERTICAL
    control status, read ONLY by the separate 1D leveling adjustment
    (engine/leveling.py) -- entirely independent of `kind` above. Blank
    (the default): free if a leveling observation uses this point,
    otherwise it takes no part in the leveling adjustment.
  - elevation_std_dev: optional, in the project's linear unit. Same
    constrained-control meaning as std_dev, but for elevation_kind=fixed.

observations.csv columns:
  id, obs_type, from_point, to_point, at_point, value, std_dev, std_dev_unit, note, enabled
  - obs_type: "distance" | "azimuth" | "angle" (case-insensitive)
  - at_point: required for "angle" rows (the foresight point), blank otherwise
  - std_dev: optional. Blank means "use the project's default a priori
    error model for this observation type" (set on the project start
    page) -- an error if no matching default is configured.
  - std_dev_unit: "sec" or "deg"; ignored for distance rows (always the
    project's linear unit)
  - enabled: optional; "true"/"false" (also accepts "1"/"0", "yes"/"no",
    case-insensitive). Defaults to true (used) when the column is absent
    or blank. A row with enabled=false is kept exactly as given and shown
    in all outputs, but excluded from the adjustment -- the equivalent of
    a temporary "unused" toggle rather than deleting the row.

level_observations.csv columns: id, from_point, to_point, value, std_dev, note, enabled
  - For the separate 1D leveling adjustment (engine/leveling.py), not the
    2D horizontal one above. value = elevation(to_point) -
    elevation(from_point), a REDUCED differential-leveling height
    difference (see LevelObservation's docstring) -- in the project's
    linear unit, with std_dev in the same unit (no std_dev_unit column:
    there is no angular quantity here). from_point/to_point must each
    be in points.csv, with elevation_kind=fixed on at least one benchmark
    (blank counts as free). enabled behaves
    exactly as in observations.csv above.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field, replace

from .angles import parse_angle_value
from .leveling import LevelNetwork, LevelObservation
from .model import AngleUnit, Network, Observation, ObservationType, Point, PointKind

POINTS_FIELDS = [
    "id", "northing", "easting", "elevation", "description", "kind", "std_dev",
    "elevation_kind", "elevation_std_dev",
]
OBSERVATIONS_FIELDS = [
    "id", "obs_type", "from_point", "to_point", "at_point", "value", "std_dev", "std_dev_unit", "note", "enabled",
]
LEVEL_OBSERVATIONS_FIELDS = ["id", "from_point", "to_point", "value", "std_dev", "note", "enabled"]

# Optional column carrying each row's real line/sheet row number, for text
# built by this program (engine/io_xlsx.py, _split_observations_by_kind).
ROW_NUMBER_COLUMN = "__row__"

_TRUE_VALUES = {"true", "1", "yes", "y"}
_FALSE_VALUES = {"false", "0", "no", "n"}


class NetworkValidationError(ValueError):
    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("Network validation failed:\n" + "\n".join(f"  - {e}" for e in errors))


def _get(row: dict, key: str) -> str:
    return (row.get(key) or "").strip()


def _get_any(row: dict, *keys: str) -> str:
    """Like _get, but tries each key in turn and returns the first non-blank
    match -- for the small set of columns real-world exports commonly spell
    differently (e.g. "descrip" for "description")."""
    for key in keys:
        value = _get(row, key)
        if value:
            return value
    return ""


def _coords_conflict(a: Point, b: Point) -> bool:
    """True if two same-id points disagree on coordinates -- including the
    case where one has them and the other doesn't (a leveling-only point,
    Point.easting is None, is never "the same" as one with real coordinates)."""
    if (a.easting is None) != (b.easting is None):
        return True
    if a.easting is None:
        return False  # both coordinate-less: not a conflict
    return abs(a.easting - b.easting) > 1e-6 or abs(a.northing - b.northing) > 1e-6


def _case_insensitive_reader(text: str) -> csv.DictReader:
    """A DictReader whose column names are matched case-insensitively --
    real-world point/observation exports routinely use Title Case or ALL
    CAPS headers (e.g. "ID,Northing,Easting"), not the lowercase names
    documented above, and there's no data-quality reason to reject that."""
    reader = csv.DictReader(io.StringIO(text))
    reader.fieldnames = [f.strip().lower() for f in (reader.fieldnames or [])]
    return reader


def _numbered(reader: csv.DictReader):
    for line_no, row in enumerate(reader, start=2):  # header is line 1
        yield int(row.get(ROW_NUMBER_COLUMN) or line_no), row


def parse_points_csv(text: str) -> tuple[list[Point], list[str]]:
    errors: list[str] = []
    points: list[Point] = []
    seen_ids: set[str] = set()
    reader = _case_insensitive_reader(text)
    missing = [f for f in ("id", "northing", "easting") if f not in (reader.fieldnames or [])]
    if missing:
        raise NetworkValidationError([f"points.csv is missing required column(s): {missing}"])
    has_elevation_col = "elevation" in (reader.fieldnames or [])

    for line_no, row in _numbered(reader):
        pid = _get(row, "id")
        if not pid:
            errors.append(f"points.csv line {line_no}: empty id")
            continue
        if pid in seen_ids:
            errors.append(f"points.csv line {line_no}: duplicate point id '{pid}'")
            continue
        seen_ids.add(pid)

        # Both columns must still be present in the header (checked above),
        # but a cell may be left blank for a point that exists only for the
        # separate 1D leveling adjustment and has no horizontal role at all
        # (see Point.easting in engine/model.py) -- one of the two blank and
        # not the other is still an error, same as Point.__post_init__.
        northing_raw = _get(row, "northing")
        easting_raw = _get(row, "easting")
        if not northing_raw and not easting_raw:
            northing = easting = None
        elif not northing_raw or not easting_raw:
            errors.append(
                f"points.csv line {line_no} ({pid}): northing and easting must either both be "
                "given, or both left blank (a leveling-only point) -- one without the other isn't "
                "a valid coordinate"
            )
            continue
        else:
            try:
                northing = float(northing_raw)
            except ValueError:
                errors.append(f"points.csv line {line_no} ({pid}): northing is not a number")
                continue
            try:
                easting = float(easting_raw)
            except ValueError:
                errors.append(f"points.csv line {line_no} ({pid}): easting is not a number")
                continue

        elevation: float | None = None
        if has_elevation_col:
            elevation_raw = _get(row, "elevation")
            if elevation_raw:
                try:
                    elevation = float(elevation_raw)
                except ValueError:
                    errors.append(f"points.csv line {line_no} ({pid}): elevation is not a number")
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

        elevation_kind_raw = _get(row, "elevation_kind").lower()
        elevation_kind: PointKind | None = None
        if elevation_kind_raw:
            if elevation_kind_raw not in ("fixed", "free"):
                errors.append(
                    f"points.csv line {line_no} ({pid}): elevation_kind must be 'fixed' or 'free', "
                    f"got '{elevation_kind_raw}'"
                )
                continue
            elevation_kind = PointKind.FIXED if elevation_kind_raw == "fixed" else PointKind.FREE
            if elevation_kind == PointKind.FIXED and elevation is None:
                errors.append(
                    f"points.csv line {line_no} ({pid}): elevation_kind=fixed (a benchmark) requires "
                    "an elevation value"
                )
                continue

        elevation_std_dev_raw = _get(row, "elevation_std_dev")
        elevation_std_dev: float | None = None
        if elevation_std_dev_raw:
            try:
                elevation_std_dev = float(elevation_std_dev_raw)
            except ValueError:
                errors.append(f"points.csv line {line_no} ({pid}): elevation_std_dev is not a number")
                continue
            if elevation_std_dev <= 0:
                errors.append(
                    f"points.csv line {line_no} ({pid}): elevation_std_dev must be > 0, got {elevation_std_dev}"
                )
                continue
            if elevation_kind != PointKind.FIXED:
                errors.append(
                    f"points.csv line {line_no} ({pid}): elevation_std_dev is only meaningful for "
                    f"elevation_kind=fixed (constrained benchmark); got elevation_kind="
                    f"'{elevation_kind_raw or '(blank)'}'"
                )
                continue

        points.append(
            Point(
                id=pid, easting=easting, northing=northing, kind=kind,
                description=_get_any(row, "description", "descrip", "desc"), std_dev=std_dev,
                elevation=elevation, elevation_kind=elevation_kind, elevation_std_dev=elevation_std_dev,
            )
        )

    if errors:
        raise NetworkValidationError(errors)
    return points, []


def parse_observations_csv(text: str) -> tuple[list[Observation], list[str]]:
    errors: list[str] = []
    observations: list[Observation] = []
    seen_ids: set[str] = set()
    reader = _case_insensitive_reader(text)
    required = ["id", "obs_type", "from_point", "to_point", "value"]
    missing = [f for f in required if f not in (reader.fieldnames or [])]
    if missing:
        raise NetworkValidationError([f"observations.csv is missing required column(s): {missing}"])

    for line_no, row in _numbered(reader):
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

        is_distance = obs_type == ObservationType.DISTANCE
        try:
            value = float(_get(row, "value")) if is_distance else parse_angle_value(_get(row, "value"))
        except ValueError:
            errors.append(
                f"observations.csv line {line_no} ({oid}): value is not "
                + ("a number" if is_distance else "an angle (use DDD-MM-SS or decimal degrees)")
            )
            continue
        std_dev_raw = _get(row, "std_dev")
        std_dev: float | None = None
        if std_dev_raw:
            try:
                std_dev = float(std_dev_raw)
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


def parse_level_observations_csv(text: str) -> tuple[list[LevelObservation], list[str]]:
    errors: list[str] = []
    observations: list[LevelObservation] = []
    seen_ids: set[str] = set()
    reader = _case_insensitive_reader(text)
    required = ["id", "from_point", "to_point", "value"]
    missing = [f for f in required if f not in (reader.fieldnames or [])]
    if missing:
        raise NetworkValidationError([f"level_observations.csv is missing required column(s): {missing}"])

    for line_no, row in _numbered(reader):
        oid = _get(row, "id")
        if not oid:
            errors.append(f"level_observations.csv line {line_no}: empty id")
            continue
        if oid in seen_ids:
            errors.append(f"level_observations.csv line {line_no}: duplicate observation id '{oid}'")
            continue
        seen_ids.add(oid)

        from_point = _get(row, "from_point")
        to_point = _get(row, "to_point")
        if not from_point or not to_point:
            errors.append(f"level_observations.csv line {line_no} ({oid}): from_point/to_point are required")
            continue

        try:
            value = float(_get(row, "value"))
        except ValueError:
            errors.append(f"level_observations.csv line {line_no} ({oid}): value is not a number")
            continue
        std_dev_raw = _get(row, "std_dev")
        std_dev: float | None = None
        if std_dev_raw:
            try:
                std_dev = float(std_dev_raw)
            except ValueError:
                errors.append(f"level_observations.csv line {line_no} ({oid}): std_dev is not a number")
                continue
            if std_dev <= 0:
                errors.append(f"level_observations.csv line {line_no} ({oid}): std_dev must be > 0, got {std_dev}")
                continue

        enabled_raw = _get(row, "enabled").lower()
        if not enabled_raw or enabled_raw in _TRUE_VALUES:
            enabled = True
        elif enabled_raw in _FALSE_VALUES:
            enabled = False
        else:
            errors.append(
                f"level_observations.csv line {line_no} ({oid}): enabled must be true/false, got '{enabled_raw}'"
            )
            continue

        try:
            observations.append(
                LevelObservation(
                    id=oid, from_point=from_point, to_point=to_point,
                    value=value, std_dev=std_dev, note=_get(row, "note"), enabled=enabled,
                )
            )
        except ValueError as exc:
            errors.append(f"level_observations.csv line {line_no} ({oid}): {exc}")

    if errors:
        raise NetworkValidationError(errors)
    return observations, []


def build_level_network(points: list[Point], observations: list[LevelObservation]) -> LevelNetwork:
    """Like build_network, but for the separate 1D leveling adjustment. A
    point takes part if it has elevation_kind set, or if a leveling
    observation uses it -- in which case a blank elevation_kind means free.
    There is no "must have a fixed point" check here --
    LevelAdjustmentEngine.run() reports that itself, so this stays a thin
    assembly step, not a duplicate validator."""
    errors: list[str] = []
    network = LevelNetwork()
    observed = {pid for o in observations for pid in (o.from_point, o.to_point)}
    for p in points:
        if p.elevation_kind is not None:
            network.points[p.id] = p
        elif p.id in observed:
            network.points[p.id] = replace(p, elevation_kind=PointKind.FREE)

    for o in observations:
        try:
            network.add_observation(o)
        except ValueError as exc:
            errors.append(str(exc))

    if errors:
        raise NetworkValidationError(errors)
    return network


def build_network(points: list[Point], observations: list[Observation]) -> Network:
    """Assembles a Network from already-parsed rows, validating
    cross-references (observations referring to unknown points) and
    the minimal structural requirement of at least one fixed point.

    A point with no easting/northing (one that exists only for the
    separate 1D leveling adjustment -- see Point.easting) is left out of
    the 2D Network entirely, not an error by itself: it simply has no
    horizontal role. If a 2D observation then references it, that comes
    back as the same "unknown point id" error as any other undefined
    point -- which is accurate, since as far as this Network is
    concerned, it isn't defined."""
    errors: list[str] = []
    network = Network()
    for p in points:
        if p.easting is None or p.northing is None:
            continue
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


def _split_observations_by_kind(text: str) -> tuple[str, str]:
    """Splits a combined observations CSV into (horizontal_csv_text,
    level_csv_text) by routing obs_type=delta_z rows to the level bucket
    and everything else to the horizontal bucket -- so one field CSV with
    distance/azimuth/delta_z rows mixed together (e.g. straight off a data
    collector, one row per traverse leg carrying both a horizontal shot and
    a height difference) can be imported through the single "Import a
    network" panel, instead of having to be split by hand into the
    horizontal observations.csv and the separate level_observations.csv
    beforehand. If the file has no obs_type column at all, or no delta_z
    rows, it is returned unchanged as the horizontal half, so the normal
    parser's own "missing required column" error still fires for a
    genuinely malformed file."""
    reader = _case_insensitive_reader(text)
    fieldnames = reader.fieldnames or []
    if "obs_type" not in fieldnames:
        return text, ""

    horizontal_rows: list[dict] = []
    level_rows: list[dict] = []
    for line_no, row in _numbered(reader):
        row[ROW_NUMBER_COLUMN] = str(line_no)
        if _get(row, "obs_type").lower() == "delta_z":
            level_rows.append(row)
        else:
            horizontal_rows.append(row)

    if not level_rows:
        return text, ""

    def _to_csv(rows: list[dict]) -> str:
        buf = io.StringIO()
        fields = [f for f in fieldnames if f != ROW_NUMBER_COLUMN] + [ROW_NUMBER_COLUMN]
        writer = csv.DictWriter(buf, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
        return buf.getvalue()

    return _to_csv(horizontal_rows), _to_csv(level_rows)


def merge_import(
    existing_points: list[Point],
    existing_observations: list[Observation],
    points_csv_text: str,
    observations_csv_text: str,
    existing_level_observations: list[LevelObservation] | None = None,
) -> tuple[list[Point], list[Observation], list[LevelObservation], list[str]]:
    """Parses an optional points.csv and/or observations.csv -- either may be
    blank, but not both -- and merges the result against a project's current
    points/observations (from the editable tables, not necessarily a prior
    CSV import). Returns only the NEW points/observations/level
    observations to add; the caller already has the rest.

    A point id that already exists is skipped (already known) if the file
    agrees with its coordinates, or reported as a conflict if it doesn't --
    the same rule the traverse shorthand importer uses when a row reuses an
    existing station id (see expand_traverse). This lets a real-world point
    file that includes previously-established control alongside new points
    be imported as-is, without having to strip the already-known rows out
    first. New observations are checked against the full resulting point set
    (existing points plus whatever this call just added), so a dangling
    reference is caught here rather than only at adjustment time.

    observations_csv_text may mix distance/azimuth/angle rows with
    delta_z rows (obs_type=delta_z) -- see _split_observations_by_kind --
    in which case the delta_z rows are validated and returned as NEW level
    observations instead, exactly as if they had been imported separately
    through the Leveling panel (see merge_level_import).
    """
    if not points_csv_text.strip() and not observations_csv_text.strip():
        raise NetworkValidationError(["Nothing to import -- provide a points CSV, an observations CSV, or both."])

    errors: list[str] = []
    known_points: dict[str, Point] = {p.id: p for p in existing_points}
    known_obs_ids: set[str] = {o.id for o in existing_observations}
    known_level_obs_ids: set[str] = {o.id for o in (existing_level_observations or [])}

    new_points: list[Point] = []
    if points_csv_text.strip():
        parsed_points, _ = parse_points_csv(points_csv_text)
        for p in parsed_points:
            prior = known_points.get(p.id)
            if prior is None:
                new_points.append(p)
                known_points[p.id] = p
            elif _coords_conflict(p, prior):
                errors.append(
                    f"points.csv: point '{p.id}' already exists at ({prior.easting}, {prior.northing}) but this "
                    f"file gives ({p.easting}, {p.northing}) -- remove it from the file or update the existing "
                    "point directly"
                )
            # else: same id, same coordinates (both coordinate-less counts as
            # "same") -- already known, not re-added, not a conflict.

    new_observations: list[Observation] = []
    new_level_observations: list[LevelObservation] = []
    if observations_csv_text.strip():
        horizontal_text, level_text = _split_observations_by_kind(observations_csv_text)

        parsed_obs, _ = parse_observations_csv(horizontal_text) if horizontal_text.strip() else ([], [])
        for o in parsed_obs:
            if o.id in known_obs_ids:
                errors.append(f"observations.csv: observation id '{o.id}' already exists in the project")
                continue
            referenced = [o.from_point, o.to_point] + ([o.at_point] if o.at_point else [])
            for pid in referenced:
                if pid not in known_points:
                    errors.append(f"observations.csv ({o.id}): references unknown point id '{pid}'")
            new_observations.append(o)
            known_obs_ids.add(o.id)

        if level_text.strip():
            parsed_level_obs, _ = parse_level_observations_csv(level_text)
            for lo in parsed_level_obs:
                if lo.id in known_obs_ids or lo.id in known_level_obs_ids:
                    errors.append(f"observations.csv: observation id '{lo.id}' already exists in the project")
                    continue
                for pid in (lo.from_point, lo.to_point):
                    if pid not in known_points:
                        errors.append(f"observations.csv ({lo.id}): references unknown point id '{pid}'")
                new_level_observations.append(lo)
                known_level_obs_ids.add(lo.id)

    if errors:
        raise NetworkValidationError(errors)
    return new_points, new_observations, new_level_observations, []


def merge_level_import(
    existing_points: list[Point],
    existing_level_observations: list[LevelObservation],
    level_observations_csv_text: str,
) -> tuple[list[LevelObservation], list[str]]:
    """Like merge_import, but for the separate leveling adjustment: there is
    no points-file half here -- leveling observations always reference
    points that already exist in the project's (shared) points list.
    Returns only the NEW level observations to add."""
    if not level_observations_csv_text.strip():
        raise NetworkValidationError(["Nothing to import -- provide a level observations CSV."])

    errors: list[str] = []
    known_points: dict[str, Point] = {p.id: p for p in existing_points}
    known_obs_ids: set[str] = {o.id for o in existing_level_observations}

    new_observations: list[LevelObservation] = []
    parsed_obs, _ = parse_level_observations_csv(level_observations_csv_text)
    for o in parsed_obs:
        if o.id in known_obs_ids:
            errors.append(f"level_observations.csv: observation id '{o.id}' already exists in the project")
            continue
        for pid in (o.from_point, o.to_point):
            if pid not in known_points:
                errors.append(f"level_observations.csv ({o.id}): references unknown point id '{pid}'")
        new_observations.append(o)
        known_obs_ids.add(o.id)

    if errors:
        raise NetworkValidationError(errors)
    return new_observations, []


def points_to_csv(network: Network, adjusted_coords: dict[str, tuple[float, float]] | None = None) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=POINTS_FIELDS)
    writer.writeheader()
    for pid, p in sorted(network.points.items()):
        e, n = adjusted_coords.get(pid, (p.easting, p.northing)) if adjusted_coords else (p.easting, p.northing)
        writer.writerow({
            "id": pid, "northing": n, "easting": e,
            "elevation": p.elevation if p.elevation is not None else "",
            "description": p.description, "kind": p.kind.value,
            "std_dev": p.std_dev if p.std_dev is not None else "",
            "elevation_kind": p.elevation_kind.value if p.elevation_kind is not None else "",
            "elevation_std_dev": p.elevation_std_dev if p.elevation_std_dev is not None else "",
        })
    return buf.getvalue()
