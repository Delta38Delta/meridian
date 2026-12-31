"""Reading Meridian project files (.meridian).

A project file is JSON holding everything typed into Meridian: the Settings
screen, the points, and the 2D and leveling observations, including which
rows are unticked or locked. Results are never stored: they are worked out
again from the data, so a file can't carry results that don't match it.

The interface writes the file (frontend/app.js, projectText). This module
checks one before it replaces what is on screen. It accepts unfinished work,
such as a row with no point names yet, because saving half-way through a job
has to be possible; the adjustment itself still refuses to run on it. What
it rejects is anything that isn't the right kind of value at all.
"""

from __future__ import annotations

import json
import math
from typing import Any

FORMAT = "meridian-project"
FORMAT_VERSION = 1


class ProjectFileError(ValueError):
    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("\n".join(errors))


def _text(v: Any) -> str:
    if v is None:
        return ""
    if not isinstance(v, str):
        raise ValueError("should be text")
    return v


def _number(v: Any) -> float | None:
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise ValueError("should be a number")
    return v


def _flag(default: bool):
    def read(v: Any) -> bool:
        if v is None:
            return default
        if not isinstance(v, bool):
            raise ValueError("should be true or false")
        return v
    return read


def _one_of(*choices: str | None):
    """The first choice is used when the value is missing."""
    def read(v: Any) -> str | None:
        if v is None:
            return choices[0]
        if v not in choices:
            raise ValueError("should be one of: " + ", ".join(c for c in choices if c))
        return v
    return read


def _setting_number(v: Any) -> str:
    """Settings are kept as typed; blank means not set."""
    text = _text(v).strip()
    if text:
        try:
            if not math.isfinite(float(text)):
                raise ValueError
        except ValueError:
            raise ValueError("should be a number") from None
    return text


_PERCENT = _one_of("0.95", "0.90", "0.99")

SETTINGS = {
    "project_name": _text,
    "linear_unit": _one_of("m", "ft", "usft"),
    "angular_display": _one_of("dms", "decimal"),
    "confidence_level": _PERCENT,
    "chi_square_significance": _PERCENT,
    "coordinate_tolerance": _setting_number,
    "max_iterations": _setting_number,
    "flag_threshold": _setting_number,
    "direction_std_dev_arcsec": _setting_number,
    "centering_std_dev": _setting_number,
    "distance_constant": _setting_number,
    "distance_ppm": _setting_number,
    "angle_arcsec": _setting_number,
    "azimuth_arcsec": _setting_number,
    "leveling_std_dev": _setting_number,
}

ROWS = {
    "points": {
        "id": _text, "northing": _number, "easting": _number, "elevation": _number,
        "description": _text, "kind": _one_of("free", "fixed"), "std_dev": _number,
        "elevation_kind": _one_of(None, "free", "fixed"), "elevation_std_dev": _number,
        "locked": _flag(False),
    },
    "observations": {
        "id": _text, "obs_type": _one_of("distance", "azimuth", "angle"),
        "from_point": _text, "to_point": _text, "at_point": _text,
        "value": _number, "std_dev": _number, "std_dev_unit": _one_of("sec", "deg"),
        "note": _text, "enabled": _flag(True), "locked": _flag(False),
    },
    "level_observations": {
        "id": _text, "from_point": _text, "to_point": _text,
        "value": _number, "std_dev": _number,
        "note": _text, "enabled": _flag(True), "locked": _flag(False),
    },
}
_ROW_NAME = {"points": "Point", "observations": "2D observation", "level_observations": "Leveling observation"}


def _read_fields(raw: dict, fields: dict, where: str, errors: list[str]) -> dict:
    out = {}
    for name, read in fields.items():
        try:
            out[name] = read(raw.get(name))
        except (ValueError, OverflowError) as exc:
            errors.append(f"{where}: {name} {exc}")
    return out


def read_project(text: str) -> dict:
    """Check the text of a .meridian file and return its contents: the
    settings that are in it, and one list per kind of row. Fields Meridian
    doesn't know are dropped. Raises ProjectFileError, naming every row that
    is wrong, rather than returning part of a file."""
    not_ours = ProjectFileError(["This isn't a Meridian project file, or it is damaged."])
    try:
        raw = json.loads(text)
    except (ValueError, RecursionError):
        raise not_ours from None
    if not isinstance(raw, dict) or raw.get("format") != FORMAT:
        raise not_ours
    version = raw.get("format_version")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise not_ours
    if version > FORMAT_VERSION:
        raise ProjectFileError(["This project was saved by a newer version of Meridian. Update Meridian to open it."])

    errors: list[str] = []
    settings = raw.get("settings", {})
    if not isinstance(settings, dict):
        raise not_ours
    known = {name: read for name, read in SETTINGS.items() if name in settings}
    result: dict = {"settings": _read_fields(settings, known, "Settings", errors)}

    for key, fields in ROWS.items():
        rows = raw.get(key, [])
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise not_ours
        result[key] = []
        for i, row in enumerate(rows, 1):
            name = row.get("id")
            where = f"{_ROW_NAME[key]} {i}" + (f" ({name})" if isinstance(name, str) and name else "")
            before = len(errors)
            clean = _read_fields(row, fields, where, errors)
            if len(errors) == before and clean.get("obs_type") in ("angle", "azimuth") and clean["value"] is None:
                errors.append(f"{where}: value is missing")
            result[key].append(clean)
    if errors:
        raise ProjectFileError(errors)
    return result
