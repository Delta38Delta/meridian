"""Traverse shorthand entry + raw (pre-least-squares) loop/traverse closure.

This module adds NO new adjustment math. Everything it produces (new
Point/Observation objects) is fed through the exact same `build_network()`
and `AdjustmentEngine` already validated elsewhere in this project -- it
only saves the user from hand-typing a repetitive from/to/at observation
chain, and from hand-computing approximate starting coordinates for free
traverse stations (both of which were, in practice, the error-prone and
tedious parts of entering a real traverse -- see validation/bcit_geom4091_q1).

## Traverse shorthand CSV

One row per station, IN WALKING ORDER. Columns:

    station,bs_point,angle,angle_std_dev,angle_std_dev_unit,
    distance,distance_std_dev,easting,northing,kind,description,note

* `station`: this row's point id. Required.
* `bs_point`: the point sighted as backsight when turning `angle` at this
  station. Required (and must resolve to a known position) on the FIRST
  row if it has an angle. Blank on later rows defaults to the PREVIOUS
  row's station -- the ordinary "backsight = where you just came from"
  convention.
* `angle` / `angle_std_dev` / `angle_std_dev_unit`: the angle RIGHT turned
  at this station, from `bs_point` to the NEXT row's station (the
  foresight). `angle` accepts plain decimal degrees (163.991667) or a
  DDD-MM-SS string -- degrees zero-padded to 3 digits per survey
  convention (163-59-30, 009-15-30, 163°59'30"). A precision
  (`angle_std_dev`) must be given whenever `angle` is -- never assumed.
* `distance` / `distance_std_dev`: the horizontal distance from this
  station to the NEXT row's station. Same "no assumed precision" rule.
* `easting,northing,kind,description`: OPTIONAL. Only needed to anchor a
  station to a known position (typically the first row, and the last row
  for a closed/link traverse back onto a second control point) -- or to
  override the auto-computed approximate position of an intermediate
  free station. If the station id already matches an existing point in
  the project, these are ignored (the existing point's own coordinates
  always win; if they're given AND conflict with the existing point, that
  is an error, not a silent override).
* The LAST row has no "next" station, so it must leave angle/distance
  blank.

Any station without a known/given position gets one computed by forward
dead-reckoning (angle + distance from the previous station) -- the same
by-hand calculation this project's own BCIT validation needed before it
could run an adjustment. The result is a FREE point with an approximate
starting coordinate; the least-squares adjustment still refines it --
this module never substitutes for that.

A LOOP traverse (returns to its own starting point) and a CLOSED/LINK
traverse (ends on a second, different known point) are both just this
same station chain -- whether the last row's station id repeats the
first row's, or is some other already-known point, is the only
difference. An OPEN traverse (no known closing point at all) is also
accepted; closure simply cannot be checked for it.
"""

from __future__ import annotations

import csv
import io
import math
from dataclasses import dataclass, field
from typing import Optional

from . import geometry
from .io_csv import NetworkValidationError
from .model import AngleUnit, Observation, ObservationType, Point, PointKind

TRAVERSE_FIELDS = [
    "station", "bs_point", "angle", "angle_std_dev", "angle_std_dev_unit",
    "distance", "distance_std_dev", "easting", "northing", "kind", "description", "note",
]

_DMS_JUNK = {ord(c): " " for c in "°'\"dmsDMS:"}

# A real hyphen-minus "-" is what parse_angle_value's DMS separator and
# leading-negative-sign logic look for, but it's easy to end up with a
# lookalike dash instead -- a word processor or PDF's "smart" typography,
# or macOS's own text substitution inside a WKWebView-based text field
# (which the packaged desktop app uses) can silently turn a typed "-" into
# an en dash, em dash, or true minus sign. Normalize all of these to a
# plain hyphen before anything else, so "234–11–34" parses exactly like
# "234-11-34" instead of failing as "not a valid angle".
_DASH_LOOKALIKES = str.maketrans({c: "-" for c in "\u2010\u2011\u2012\u2013\u2014\u2212"})


def _get(row: dict, key: str) -> str:
    return (row.get(key) or "").strip()


def parse_angle_value(raw: str) -> float:
    """Decimal degrees, accepting either a plain float ("163.991667") or a
    DDD-MM-SS string -- degrees zero-padded to 3 digits per survey convention
    ("163-59-30", "009-15-30", "163°59'30\""). The padding is cosmetic only:
    "9-15-30" parses identically to "009-15-30". En dash/em dash/minus-sign
    lookalikes for "-" are normalized first (see _DASH_LOOKALIKES above)."""
    s = (raw or "").strip()
    if not s:
        raise ValueError("empty angle value")
    s = s.translate(_DASH_LOOKALIKES)
    try:
        return float(s)
    except ValueError:
        pass
    negative = s.startswith("-")
    body = s[1:] if negative else s
    cleaned = body.translate(_DMS_JUNK).replace("-", " ")
    parts = cleaned.split()
    if not (1 <= len(parts) <= 3):
        raise ValueError(f"angle value '{raw}' is not a decimal degree or a DDD-MM-SS string (deg[-min[-sec]])")
    try:
        nums = [float(p) for p in parts]
    except ValueError:
        raise ValueError(f"angle value '{raw}' is not a decimal degree or a DDD-MM-SS string (deg[-min[-sec]])")
    deg, minutes, seconds = (nums + [0.0, 0.0])[:3]
    value = deg + minutes / 60.0 + seconds / 3600.0
    return -value if negative else value


@dataclass
class TraverseRow:
    line_no: int
    station: str
    bs_point: Optional[str]
    angle: Optional[float]
    angle_std_dev: Optional[float]
    angle_std_dev_unit: AngleUnit
    distance: Optional[float]
    distance_std_dev: Optional[float]
    note: str
    easting: Optional[float]
    northing: Optional[float]
    kind: Optional[PointKind]
    description: str


def parse_traverse_csv(text: str) -> list[TraverseRow]:
    errors: list[str] = []
    rows: list[TraverseRow] = []
    reader = csv.DictReader(io.StringIO(text))
    if "station" not in (reader.fieldnames or []):
        raise NetworkValidationError(["traverse.csv is missing required column: station"])

    for line_no, row in enumerate(reader, start=2):
        station = _get(row, "station")
        if not station:
            errors.append(f"traverse.csv line {line_no}: empty station")
            continue

        bs_point = _get(row, "bs_point") or None
        note = _get(row, "note")
        description = _get(row, "description")

        angle: Optional[float] = None
        angle_raw = _get(row, "angle")
        if angle_raw:
            try:
                angle = parse_angle_value(angle_raw) % 360.0
            except ValueError as exc:
                errors.append(f"traverse.csv line {line_no} ({station}): {exc}")
                continue

        angle_std_dev: Optional[float] = None
        asd_raw = _get(row, "angle_std_dev")
        if asd_raw:
            try:
                angle_std_dev = float(asd_raw)
            except ValueError:
                errors.append(f"traverse.csv line {line_no} ({station}): angle_std_dev is not a number")
                continue
            if angle_std_dev <= 0:
                errors.append(f"traverse.csv line {line_no} ({station}): angle_std_dev must be > 0")
                continue

        unit_raw = _get(row, "angle_std_dev_unit").lower() or "sec"
        if unit_raw not in ("sec", "deg"):
            errors.append(
                f"traverse.csv line {line_no} ({station}): angle_std_dev_unit must be 'sec' or 'deg', got '{unit_raw}'"
            )
            continue
        angle_std_dev_unit = AngleUnit.SECONDS if unit_raw == "sec" else AngleUnit.DEGREES

        if angle is not None and angle_std_dev is None:
            errors.append(
                f"traverse.csv line {line_no} ({station}): angle is given but angle_std_dev is blank -- "
                "a precision must be stated, never assumed"
            )
            continue

        distance: Optional[float] = None
        dist_raw = _get(row, "distance")
        if dist_raw:
            try:
                distance = float(dist_raw)
            except ValueError:
                errors.append(f"traverse.csv line {line_no} ({station}): distance is not a number")
                continue

        distance_std_dev: Optional[float] = None
        dsd_raw = _get(row, "distance_std_dev")
        if dsd_raw:
            try:
                distance_std_dev = float(dsd_raw)
            except ValueError:
                errors.append(f"traverse.csv line {line_no} ({station}): distance_std_dev is not a number")
                continue
            if distance_std_dev <= 0:
                errors.append(f"traverse.csv line {line_no} ({station}): distance_std_dev must be > 0")
                continue

        if distance is not None and distance_std_dev is None:
            errors.append(
                f"traverse.csv line {line_no} ({station}): distance is given but distance_std_dev is blank -- "
                "a precision must be stated, never assumed"
            )
            continue

        easting: Optional[float] = None
        northing: Optional[float] = None
        e_raw, n_raw = _get(row, "easting"), _get(row, "northing")
        if e_raw or n_raw:
            try:
                easting, northing = float(e_raw), float(n_raw)
            except ValueError:
                errors.append(
                    f"traverse.csv line {line_no} ({station}): easting/northing must both be numbers if either is given"
                )
                continue

        kind: Optional[PointKind] = None
        kind_raw = _get(row, "kind").lower()
        if kind_raw:
            if kind_raw not in ("fixed", "free"):
                errors.append(f"traverse.csv line {line_no} ({station}): kind must be 'fixed' or 'free', got '{kind_raw}'")
                continue
            kind = PointKind.FIXED if kind_raw == "fixed" else PointKind.FREE

        rows.append(TraverseRow(
            line_no=line_no, station=station, bs_point=bs_point,
            angle=angle, angle_std_dev=angle_std_dev, angle_std_dev_unit=angle_std_dev_unit,
            distance=distance, distance_std_dev=distance_std_dev, note=note,
            easting=easting, northing=northing, kind=kind, description=description,
        ))

    if errors:
        raise NetworkValidationError(errors)
    if len(rows) < 2:
        raise NetworkValidationError(["traverse.csv must have at least 2 rows (a traverse needs at least one leg)"])
    return rows


@dataclass
class StationComputation:
    station: str
    line_no: int
    computed_easting: Optional[float]
    computed_northing: Optional[float]
    cumulative_distance: float
    known_easting: Optional[float]
    known_northing: Optional[float]
    is_new_point: bool


@dataclass
class ForwardTraverseResult:
    stations: list[StationComputation] = field(default_factory=list)
    new_points: list[Point] = field(default_factory=list)
    new_observations: list[Observation] = field(default_factory=list)


def _run_forward_traverse(existing_points: list[Point], rows: list[TraverseRow]) -> tuple[ForwardTraverseResult, list[str]]:
    """The one rule that makes the closure check in `compute_loop_closure`
    meaningful: `computed[id]` is ALWAYS the dead-reckoned (walked)
    position, never silently replaced by a known/trusted coordinate just
    because one happens to exist for that id -- otherwise a traverse that
    closes onto a known point would trivially show zero misclosure no
    matter what was actually measured. `known`/`declared` are kept
    separately and only consulted (a) to bootstrap the very first
    station, (b) as a backsight's direction reference, or (c) as a
    fallback when a station genuinely cannot be dead-reckoned (no
    angle+distance from the previous station)."""
    existing = {p.id: p for p in existing_points}
    errors: list[str] = []

    known: dict[str, tuple[float, float]] = {}      # trusted control: existing points + explicit kind=fixed rows
    declared: dict[str, tuple[float, float]] = {}    # any explicit easting/northing given on a row (fixed or free)
    computed: dict[str, tuple[float, float]] = {}    # dead-reckoned walk position, filled in as we go
    new_points: dict[str, Point] = {}
    new_observations: list[Observation] = []

    for pid, p in existing.items():
        known[pid] = (p.easting, p.northing)

    # Register each row's own declared point (if any). Existing project points always
    # win; a row that also gives coordinates for an existing point's id must agree with it.
    for row in rows:
        existing_pt = existing.get(row.station)
        if existing_pt is not None:
            if row.easting is not None and (
                abs(row.easting - existing_pt.easting) > 1e-6 or abs(row.northing - existing_pt.northing) > 1e-6
            ):
                errors.append(
                    f"traverse.csv line {row.line_no} ({row.station}): gives easting/northing that conflict with "
                    f"the existing point's coordinates ({existing_pt.easting}, {existing_pt.northing}) -- remove "
                    "them here, or fix the project's point"
                )
            continue
        if row.easting is None:
            continue
        coord = (row.easting, row.northing)
        declared.setdefault(row.station, coord)
        kind = row.kind or PointKind.FREE
        if kind == PointKind.FIXED:
            known.setdefault(row.station, coord)
        if row.station not in new_points:
            new_points[row.station] = Point(
                id=row.station, easting=coord[0], northing=coord[1], kind=kind,
                description=row.description or ("traverse control point" if kind == PointKind.FIXED else "traverse point"),
            )

    if errors:
        return ForwardTraverseResult(), errors

    start_id = rows[0].station
    start_coord = known.get(start_id) or declared.get(start_id)
    if start_coord is None:
        return ForwardTraverseResult(), [
            f"traverse.csv line {rows[0].line_no} ({start_id}): the first station's position is unknown -- "
            "give it easting/northing (with kind=fixed or free), or make sure it matches an existing project point"
        ]
    computed[start_id] = start_coord

    stations: list[StationComputation] = []
    cumulative = 0.0

    for i, row in enumerate(rows):
        sid = row.station
        is_last = i == len(rows) - 1

        if is_last:
            if row.angle is not None or row.distance is not None:
                errors.append(
                    f"traverse.csv line {row.line_no} ({sid}): this is the last row -- it has no following "
                    "station, so angle/distance here would never be used. Remove them, or add one more row."
                )
            e, n = computed.get(sid, (None, None))
            ke, kn = known.get(sid, (None, None))
            stations.append(StationComputation(sid, row.line_no, e, n, cumulative, ke, kn, sid not in existing))
            break

        if sid not in computed:
            errors.append(
                f"traverse.csv line {row.line_no} ({sid}): station position is unknown -- cannot continue the "
                "traverse past this point (see the earlier error for why)"
            )
            break

        next_row = rows[i + 1]
        next_id = next_row.station
        bs_id = row.bs_point or (rows[i - 1].station if i > 0 else None)

        e_s, n_s = computed[sid]
        az_fwd: Optional[float] = None

        if row.angle is not None:
            if not bs_id:
                errors.append(
                    f"traverse.csv line {row.line_no} ({sid}): angle is given but no backsight point -- set "
                    "bs_point (required on the first row; defaults to the previous station after that)"
                )
                break
            bs_coord = computed.get(bs_id) or known.get(bs_id) or declared.get(bs_id)
            if bs_coord is None:
                errors.append(
                    f"traverse.csv line {row.line_no} ({sid}): backsight point '{bs_id}' has no known position "
                    "(it must be an existing project point, or appear earlier in this file with coordinates)"
                )
                break
            e_bs, n_bs = bs_coord
            az_back = geometry.azimuth(e_s, n_s, e_bs, n_bs).value
            az_fwd = geometry.wrap_0_2pi(az_back + math.radians(row.angle))
            new_observations.append(Observation(
                id=f"ang_{i + 1}_{sid}", obs_type=ObservationType.ANGLE,
                from_point=sid, to_point=bs_id, at_point=next_id,
                value=row.angle, std_dev=row.angle_std_dev, std_dev_unit=row.angle_std_dev_unit,
                note=row.note,
            ))

        if row.distance is not None:
            new_observations.append(Observation(
                id=f"dist_{i + 1}_{sid}_{next_id}", obs_type=ObservationType.DISTANCE,
                from_point=sid, to_point=next_id, value=row.distance, std_dev=row.distance_std_dev,
                note=row.note,
            ))

        ke, kn = known.get(sid, (None, None))
        stations.append(StationComputation(sid, row.line_no, e_s, n_s, cumulative, ke, kn, sid not in existing))

        # Dead-reckoning ALWAYS overwrites computed[next_id] when possible -- even if
        # next_id already has an entry (e.g. a loop traverse revisiting its own start
        # station). Otherwise closure could never be measured: the closing station's
        # "computed" position would just be its pre-existing known value, trivially
        # equal to itself. Only fall back to a known/declared position, without
        # overwriting a value already walked to, when dead-reckoning isn't possible.
        if az_fwd is not None and row.distance is not None:
            e_next = e_s + row.distance * math.sin(az_fwd)
            n_next = n_s + row.distance * math.cos(az_fwd)
            computed[next_id] = (e_next, n_next)
            if next_id not in existing and next_id not in new_points:
                new_points[next_id] = Point(
                    id=next_id, easting=e_next, northing=n_next, kind=PointKind.FREE,
                    description="traverse point (auto-approx)",
                )
        elif next_id not in computed:
            if next_id in known or next_id in declared:
                computed[next_id] = known.get(next_id) or declared.get(next_id)
            else:
                errors.append(
                    f"traverse.csv line {next_row.line_no} ({next_id}): cannot compute an approximate position -- "
                    f"give an angle AND distance at the previous station ('{sid}'), or explicit easting/northing "
                    f"for '{next_id}' itself"
                )
                break

        if row.distance is not None:
            cumulative += row.distance

    if errors:
        return ForwardTraverseResult(), errors
    return ForwardTraverseResult(stations=stations, new_points=list(new_points.values()), new_observations=new_observations), []


def expand_traverse(existing_points: list[Point], traverse_csv_text: str) -> tuple[list[Point], list[Observation], list[str]]:
    """Expands a traverse-shorthand CSV against the project's current points
    into the new Point/Observation objects to add. Does not mutate
    `existing_points`; the caller merges the results into the project."""
    rows = parse_traverse_csv(traverse_csv_text)
    result, errors = _run_forward_traverse(existing_points, rows)
    if errors:
        return [], [], errors
    return result.new_points, result.new_observations, []


@dataclass
class LoopClosureResult:
    traverse_type: str  # "loop" | "link" | "open"
    start_station: str
    end_station: str
    n_legs: int
    perimeter: float
    misclosure_easting: Optional[float] = None
    misclosure_northing: Optional[float] = None
    misclosure_distance: Optional[float] = None
    misclosure_azimuth_deg: Optional[float] = None
    precision_ratio_denominator: Optional[float] = None
    bowditch_adjusted: list[dict] = field(default_factory=list)


def compute_loop_closure(existing_points: list[Point], traverse_csv_text: str) -> tuple[Optional[LoopClosureResult], list[str]]:
    """Raw (pre-least-squares) linear misclosure check: forward dead-reckons
    the traverse exactly as entered and compares the computed position of
    the LAST station to its independently known position (same point as the
    start, for a loop; a different known control point, for a closed/link
    traverse). This is the classic hand/field check -- a quick sanity read
    before running Meridian's real weighted least-squares adjustment, not a
    replacement for it. If the last station has no known position at all
    (a genuinely open traverse), there is nothing to compare against."""
    rows = parse_traverse_csv(traverse_csv_text)
    result, errors = _run_forward_traverse(existing_points, rows)
    if errors:
        return None, errors

    stations = result.stations
    start, end = stations[0], stations[-1]
    perimeter = end.cumulative_distance

    if end.known_easting is None:
        return LoopClosureResult(
            traverse_type="open", start_station=start.station, end_station=end.station,
            n_legs=len(stations) - 1, perimeter=perimeter,
        ), []

    d_e = end.computed_easting - end.known_easting
    d_n = end.computed_northing - end.known_northing
    misclosure_distance = math.hypot(d_e, d_n)
    misclosure_az_deg = (
        math.degrees(geometry.wrap_0_2pi(math.atan2(d_e, d_n))) if misclosure_distance > 0 else 0.0
    )
    ratio_denom = (perimeter / misclosure_distance) if misclosure_distance > 0 else None
    traverse_type = "loop" if end.station == start.station else "link"

    bowditch: list[dict] = []
    if perimeter > 0:
        for st in stations:
            frac = st.cumulative_distance / perimeter
            bowditch.append({
                "station": st.station,
                "easting": st.computed_easting - d_e * frac,
                "northing": st.computed_northing - d_n * frac,
            })

    return LoopClosureResult(
        traverse_type=traverse_type, start_station=start.station, end_station=end.station,
        n_legs=len(stations) - 1, perimeter=perimeter,
        misclosure_easting=d_e, misclosure_northing=d_n, misclosure_distance=misclosure_distance,
        misclosure_azimuth_deg=misclosure_az_deg, precision_ratio_denominator=ratio_denom,
        bowditch_adjusted=bowditch,
    ), []
