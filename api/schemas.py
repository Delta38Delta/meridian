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
    easting: float
    northing: float
    kind: Literal["fixed", "free"] = "free"
    description: str = ""
    std_dev: Optional[float] = None  # only meaningful when kind="fixed" -- see engine/model.py Point.std_dev


class ObservationIn(BaseModel):
    id: str
    obs_type: Literal["distance", "azimuth", "angle"]
    from_point: str
    to_point: str
    at_point: Optional[str] = None
    value: float
    std_dev: float
    std_dev_unit: Literal["sec", "deg"] = "sec"
    note: str = ""
    enabled: bool = True


class AdjustOptions(BaseModel):
    coord_tol: float = 1e-5
    max_iterations: int = Field(default=30, ge=1, le=200)
    confidence_level: float = Field(default=0.95, gt=0.0, lt=1.0)
    standardized_residual_flag_threshold: float = 3.0


class NetworkIn(BaseModel):
    points: list[PointIn]
    observations: list[ObservationIn]


class AdjustRequest(BaseModel):
    network: NetworkIn
    options: AdjustOptions = AdjustOptions()


class CsvImportRequest(BaseModel):
    points_csv: str
    observations_csv: str


class TraverseRequest(BaseModel):
    """Input for the traverse-shorthand endpoints (see engine/traverse.py).
    `existing_points` is the project's current point list -- used to resolve
    backsight/control references and to decide which stations are already
    known vs. need a new free point created for them."""
    existing_points: list[PointIn] = []
    traverse_csv: str
