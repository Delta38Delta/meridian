"""Pydantic request models for the adjustment API.

Only INPUT is modeled with pydantic. The response bodies are built by
converting engine dataclasses straight to JSON-safe plain Python
(see `to_jsonable` in main.py) rather than duplicating every engine
dataclass as a second pydantic schema -- the engine dataclasses are
already the single source of truth for what an adjustment result
contains, documented in docs/ENGINE.md.
"""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field


class PointIn(BaseModel):
    id: str
    # Optional: blank for a point that exists only for the separate 1D
    # leveling adjustment and has no horizontal role -- see engine/model.py
    # Point.easting. Both must be given, or both left blank.
    easting: Optional[float] = None
    northing: Optional[float] = None
    kind: Literal["fixed", "free"] = "free"
    description: str = ""
    std_dev: Optional[float] = None  # only meaningful when kind="fixed" -- see engine/model.py Point.std_dev
    elevation: Optional[float] = None  # required if elevation_kind="fixed"; otherwise stored/passthrough only
    elevation_kind: Optional[Literal["fixed", "free"]] = None  # vertical control status -- independent of
                                                                 # `kind`; see engine/model.py Point.elevation_kind
    elevation_std_dev: Optional[float] = None  # only meaningful when elevation_kind="fixed"


class ObservationIn(BaseModel):
    id: str
    obs_type: Literal["distance", "azimuth", "angle"]
    from_point: str
    to_point: str
    at_point: Optional[str] = None
    value: float
    std_dev: Optional[float] = None  # blank = use the project's default error model; see ProjectSettingsIn
    std_dev_unit: Literal["sec", "deg"] = "sec"
    note: str = ""
    enabled: bool = True


class LevelObservationIn(BaseModel):
    """See engine/leveling.py LevelObservation -- value = elevation(to_point)
    - elevation(from_point), a REDUCED height difference, not raw staff
    readings. std_dev blank = use the project's default_level_std_dev;
    see ProjectSettingsIn."""
    id: str
    from_point: str
    to_point: str
    value: float
    std_dev: Optional[float] = None
    note: str = ""
    enabled: bool = True


class AdjustOptions(BaseModel):
    coord_tol: float = 1e-4
    max_iterations: int = Field(default=20, ge=1, le=200)
    confidence_level: float = Field(default=0.95, gt=0.0, lt=1.0)
    chi_square_significance: float = Field(default=0.95, gt=0.0, lt=1.0)
    standardized_residual_flag_threshold: float = 3.0


class ProjectSettingsIn(BaseModel):
    """Project-level settings, set once on Meridian's Settings screen and sent
    with every adjustment run -- see engine/project.py ProjectSettings for
    what each field means and why confidence_level/chi_square_significance
    (in AdjustOptions, not here) are kept separate from each other."""
    name: str = ""
    linear_unit: Literal["m", "ft", "usft"] = "m"
    angular_display_unit: Literal["decimal", "dms"] = "dms"
    default_distance_std_dev_constant: Optional[float] = Field(default=None, ge=0.0)
    default_distance_std_dev_ppm: Optional[float] = Field(default=None, ge=0.0)
    default_angle_std_dev_arcsec: Optional[float] = Field(default=None, ge=0.0)
    default_azimuth_std_dev_arcsec: Optional[float] = Field(default=None, ge=0.0)
    default_level_std_dev: Optional[float] = Field(default=None, ge=0.0)
    instrument_direction_std_dev_arcsec: Optional[float] = Field(default=None, ge=0.0)
    instrument_centering_std_dev: Optional[float] = Field(default=None, ge=0.0)


class NetworkIn(BaseModel):
    points: list[PointIn]
    observations: list[ObservationIn]


class AdjustRequest(BaseModel):
    network: NetworkIn
    options: AdjustOptions = AdjustOptions()
    project: ProjectSettingsIn = ProjectSettingsIn()


class CsvImportRequest(BaseModel):
    """Either points_csv or observations_csv may be blank (but not both) --
    see engine/io_csv.py merge_import(). existing_points/existing_observations
    is the project's current state, used to merge in the new CSV content
    rather than replace it. existing_level_observations is only used to
    catch a duplicate id when observations_csv mixes in delta_z rows (see
    merge_import's obs_type=delta_z splitting) -- a plain horizontal-only
    import can leave it blank."""
    existing_points: list[PointIn] = []
    existing_observations: list[ObservationIn] = []
    existing_level_observations: list[LevelObservationIn] = []
    points_csv: str = ""
    observations_csv: str = ""
    workbook_base64: str = ""  # an .xlsx instead of the two CSVs, see engine/io_xlsx.py


class TraverseRequest(BaseModel):
    """Input for the traverse-shorthand endpoints (see engine/traverse.py).
    `existing_points` is the project's current point list -- used to resolve
    backsight/control references and to decide which stations are already
    known vs. need a new free point created for them."""
    existing_points: list[PointIn] = []
    traverse_csv: str


class LevelNetworkIn(BaseModel):
    points: list[PointIn]  # see engine/io_csv.py build_level_network() for which take part
    observations: list[LevelObservationIn]


class LevelAdjustRequest(BaseModel):
    network: LevelNetworkIn
    options: AdjustOptions = AdjustOptions()  # only chi_square_significance applies
    project: ProjectSettingsIn = ProjectSettingsIn()  # error-model defaults, name and linear unit apply


class ProjectFileIn(BaseModel):
    text: str  # the contents of a .meridian file


class LevelCsvImportRequest(BaseModel):
    """Unlike CsvImportRequest, there is no points-file half here: leveling
    observations always reference points that already exist in the
    project's (shared) points list. See engine/io_csv.py merge_level_import()."""
    existing_points: list[PointIn] = []
    existing_level_observations: list[LevelObservationIn] = []
    level_observations_csv: str
