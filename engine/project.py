"""Project-level settings: display units, confidence/significance levels,
and default a priori instrument error models.

None of this is per-point or per-observation (see engine/model.py for
those) -- it is set once for the whole project, on Meridian's "start page"
(see frontend/index.html), and applies to every adjustment run against it.

`linear_unit` and `angular_display_unit` are purely labels, used for
report/display formatting -- Meridian does no unit conversion anywhere;
whatever unit a project declares is simply the unit every point/
observation value is already assumed to be in (see engine/model.py's own
module docstring).

`confidence_level` and `chi_square_significance` are deliberately two
separate numbers, not one: the first scales error ellipses / confidence
intervals, the second sets the global chi-square test's acceptance
interval (alpha = 1 - chi_square_significance). Star*Net's own Project
Options dialog keeps these distinct; conflating them into a single
"confidence level" (Meridian's v1 behavior) silently let the chi-square
test's alpha drift out of sync with what the UI implied it was testing
at.

`default_*` fields are an a priori error MODEL, used as a fallback only
when an observation's own std_dev is left blank (see
AdjustmentEngine._effective_std_dev in engine/adjustment.py) -- an
explicit std_dev on a row always wins. Leaving all of a type's relevant
default(s) unset means that type's observations MUST specify std_dev
themselves; the adjustment reports a clear error rather than guessing.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional


class LinearUnit(str, Enum):
    METERS = "m"
    FEET = "ft"
    US_SURVEY_FEET = "usft"


class AngularDisplayUnit(str, Enum):
    DECIMAL_DEGREES = "decimal"
    DMS = "dms"   # DDD-MM-SS display in the report; see format_dms() below.


_DEFAULT_FIELDS = (
    "default_distance_std_dev_constant",
    "default_distance_std_dev_ppm",
    "default_angle_std_dev_arcsec",
    "default_azimuth_std_dev_arcsec",
)


@dataclass
class ProjectSettings:
    name: str = ""
    linear_unit: LinearUnit = LinearUnit.METERS
    angular_display_unit: AngularDisplayUnit = AngularDisplayUnit.DECIMAL_DEGREES
    confidence_level: float = 0.95
    chi_square_significance: float = 0.95
    default_distance_std_dev_constant: Optional[float] = None   # project linear unit
    default_distance_std_dev_ppm: Optional[float] = None        # parts-per-million of the distance value
    default_angle_std_dev_arcsec: Optional[float] = None
    default_azimuth_std_dev_arcsec: Optional[float] = None

    def __post_init__(self) -> None:
        if not (0.0 < self.confidence_level < 1.0):
            raise ValueError(f"confidence_level must be in (0, 1), got {self.confidence_level}")
        if not (0.0 < self.chi_square_significance < 1.0):
            raise ValueError(f"chi_square_significance must be in (0, 1), got {self.chi_square_significance}")
        for field_name in _DEFAULT_FIELDS:
            value = getattr(self, field_name)
            if value is not None and value < 0:
                raise ValueError(f"{field_name} must be >= 0, got {value}")


def format_dms(value_deg: float) -> str:
    """Decimal degrees -> a "DDD-MM-SS.ss" display string, degrees
    zero-padded to 3 digits per survey convention -- see
    engine/traverse.py's parse_angle_value() for the matching *input*
    format; this is the inverse, for *display* (report formatting only,
    per ProjectSettings.angular_display_unit)."""
    negative = value_deg < 0
    v = abs(value_deg)
    deg = int(v)
    rem = (v - deg) * 60.0
    minutes = int(rem)
    seconds = (rem - minutes) * 60.0
    # Guard against rounding seconds up to 60.00 at display precision
    # (e.g. 59.997 -> "60.00"), which would otherwise print an invalid DMS.
    if seconds >= 59.995:
        seconds = 0.0
        minutes += 1
        if minutes >= 60:
            minutes = 0
            deg += 1
    sign = "-" if negative else ""
    return f"{sign}{deg:03d}-{minutes:02d}-{seconds:05.2f}"
