"""Project-level settings: display units, confidence/significance levels,
and default a priori instrument error models.

None of this is per-point or per-observation (see engine/model.py for
those) -- it is set once for the whole project, on Meridian's Settings screen
(see frontend/index.html), and applies to every adjustment run against it.

`linear_unit` and `angular_display_unit` only affect how reports are
labelled and formatted here: the engine does no unit conversion, and every
length it is given is assumed to already be in `linear_unit` (see
engine/model.py's own module docstring). Switching the linear unit of a
project that already has data converts that data in the frontend
(setLinearUnit() in frontend/app.js) before it is sent.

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

`instrument_direction_std_dev_arcsec` and `instrument_centering_std_dev`
are an optional, more realistic alternative to the flat
`default_angle_std_dev_arcsec` / `default_azimuth_std_dev_arcsec`
fields above, modeled on how Star*Net derives a priori precision from a
total station's own ISO 17123 spec sheet rather than one flat guessed
number per type:

* `instrument_direction_std_dev_arcsec` is the instrument's SINGLE-FACE
  direction standard deviation (arcsec) -- e.g. an ISO 17123-3 spec
  sheet value, which is for a *dual-face* direction, already multiplied
  by sqrt(2) to get the single-face number Meridian wants here. When
  this is set, it DERIVES the azimuth default (= this value directly,
  since an azimuth is a single direction) and the angle default (=
  this value * sqrt(2), since an angle right is the *difference* of
  two independent directions) -- taking over from
  `default_azimuth_std_dev_arcsec` / `default_angle_std_dev_arcsec`
  for those two types entirely. Leave it unset to keep using the flat
  fields exactly as before.
* `instrument_centering_std_dev` (project linear unit) is a combined
  horizontal centering/setup uncertainty -- "how confident are you that
  the instrument and target are exactly over their points" -- applied
  as an *additional* RSS'd error-budget term, independent of whether
  `instrument_direction_std_dev_arcsec` is set:
  * DISTANCE: added directly in linear units (both ends' centering
    assumed independent and equal).
  * ANGLE / AZIMUTH: converted to an angular contribution via
    `centering / sighted_distance` (small-angle approximation, using
    each point's current coordinates) for every direction sighted, then
    RSS'd in -- so the same centering uncertainty produces a *larger*
    angular effect on a short sight than a long one, same as the real
    physics.

  This is a deliberately simplified model (no attempt to account for
  the partial correlation between two directions sharing the same
  instrument setup) -- exactly the kind of simplification the Star*Net
  tutorial this was modeled on describes making itself, rather than
  doing full first-principles calculus for every edge case. It is
  still only an a priori *random*-error std_dev, same caveat as the
  flat defaults above -- see docs/ENGINE.md §9 "Known limitations" for
  why this is not a systematic error model (EDM scale/offset, circle
  graduation, etc.), which Meridian does not have.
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
    "default_level_std_dev",
    "instrument_direction_std_dev_arcsec",
    "instrument_centering_std_dev",
)


@dataclass
class ProjectSettings:
    name: str = ""
    linear_unit: LinearUnit = LinearUnit.METERS
    angular_display_unit: AngularDisplayUnit = AngularDisplayUnit.DMS
    confidence_level: float = 0.95
    chi_square_significance: float = 0.95
    default_distance_std_dev_constant: Optional[float] = None   # project linear unit
    default_distance_std_dev_ppm: Optional[float] = None        # parts-per-million of the distance value
    default_angle_std_dev_arcsec: Optional[float] = None
    default_azimuth_std_dev_arcsec: Optional[float] = None
    default_level_std_dev: Optional[float] = None                # project linear unit; see engine/leveling.py
                                                                   # LevelAdjustmentEngine._effective_std_dev
    instrument_direction_std_dev_arcsec: Optional[float] = None   # single-face direction std dev; see above
    instrument_centering_std_dev: Optional[float] = None          # project linear unit; see above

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
    """Decimal degrees -> a "DDD-MM-SS.ss" display string, with at
    least two digits for the degrees ("09-15-30.00", "163-59-30.00") -- see
    engine/angles.py's parse_angle_value() for the matching *input*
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
    return f"{sign}{deg:02d}-{minutes:02d}-{seconds:05.2f}"
