"""FastAPI layer over the adjustment engine.

This module does no adjustment math itself -- it only translates between
JSON and the engine's own types (engine/model.py, engine/adjustment.py),
and never changes an observation's value, std_dev, or presence based on
the adjustment result (see the project README's "never silently alter
input" principle).
"""

from __future__ import annotations

import base64
import binascii
import dataclasses
import enum
import pathlib
import sys
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from engine.adjustment import AdjustmentEngine
from engine.io_csv import (
    NetworkValidationError,
    build_level_network,
    build_network,
    merge_import,
    merge_level_import,
)
from engine.io_xlsx import WorkbookCsv, read_workbook
from engine.leveling import LevelAdjustmentEngine, LevelObservation
from engine.model import AngleUnit, Network, Observation, ObservationType, Point, PointKind
from engine.project import AngularDisplayUnit, LinearUnit, ProjectSettings
from engine.project_file import ProjectFileError, read_project
from engine.report import (
    adjustment_settings, explain_adjustment, explain_level_adjustment, generate_level_report,
    generate_report, level_settings,
)
from engine.traverse import compute_loop_closure, expand_traverse
from .schemas import (
    AdjustRequest,
    CsvImportRequest,
    LevelAdjustRequest,
    LevelCsvImportRequest,
    NetworkIn,
    ProjectFileIn,
    ProjectSettingsIn,
    TraverseRequest,
)

app = FastAPI(title="Meridian Network Adjustment API", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # v1 / local development; tighten before any real deployment.
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def no_browser_cache(request, call_next):
    """Without this, browsers may serve a stale frontend/app.js or index.html
    straight from disk cache after a `git pull` update (no cache-busting
    build step here to force a new URL) -- forcing revalidation on every
    request is cheap (StaticFiles still answers with 304s when unchanged)
    and avoids a confusing "I updated but nothing changed" report."""
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-cache"
    return response

def _resource_root() -> pathlib.Path:
    """Project root in normal dev mode; the PyInstaller bundle's extracted
    data dir when frozen into the Mac app (see desktop/app.py)."""
    if getattr(sys, "frozen", False):
        return pathlib.Path(sys._MEIPASS)  # type: ignore[attr-defined]
    return pathlib.Path(__file__).resolve().parents[1]


EXAMPLES_DIR = _resource_root() / "examples"
TEMPLATE_PATH = EXAMPLES_DIR / "meridian_template.xlsx"


def to_jsonable(obj: Any) -> Any:
    """Recursively convert engine dataclasses/enums/dicts into plain,
    JSON-serializable Python (so the API layer has no duplicate schema
    to keep in sync with the engine's result types)."""
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return {f.name: to_jsonable(getattr(obj, f.name)) for f in dataclasses.fields(obj)}
    if isinstance(obj, enum.Enum):
        return obj.value
    if isinstance(obj, dict):
        return {str(k): to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_jsonable(v) for v in obj]
    if isinstance(obj, float) and (obj != obj):  # NaN
        return None
    return obj


def _points_from_schema(points_in: list) -> list[Point]:
    """Constructing a Point can raise ValueError (e.g. std_dev given on a
    free point, or elevation_kind=fixed with no elevation) -- caught and
    collected here into a clean 422 instead of an unhandled 500, the same
    treatment every other row-level validation in this API gets."""
    points: list[Point] = []
    errors: list[str] = []
    for p in points_in:
        try:
            points.append(Point(
                id=p.id, easting=p.easting, northing=p.northing,
                kind=PointKind.FIXED if p.kind == "fixed" else PointKind.FREE,
                description=p.description, std_dev=p.std_dev, elevation=p.elevation,
                elevation_kind=(
                    PointKind.FIXED if p.elevation_kind == "fixed"
                    else PointKind.FREE if p.elevation_kind == "free"
                    else None
                ),
                elevation_std_dev=p.elevation_std_dev,
            ))
        except ValueError as exc:
            errors.append(str(exc))
    if errors:
        raise NetworkValidationError(errors)
    return points


def _level_observations_from_schema(observations_in: list) -> list[LevelObservation]:
    return [
        LevelObservation(
            id=o.id, from_point=o.from_point, to_point=o.to_point,
            value=o.value, std_dev=o.std_dev, note=o.note, enabled=o.enabled,
        )
        for o in observations_in
    ]


def _observations_from_schema(observations_in: list) -> list[Observation]:
    return [
        Observation(
            id=o.id, obs_type=ObservationType(o.obs_type),
            from_point=o.from_point, to_point=o.to_point, at_point=o.at_point,
            value=o.value, std_dev=o.std_dev,
            std_dev_unit=AngleUnit.SECONDS if o.std_dev_unit == "sec" else AngleUnit.DEGREES,
            note=o.note, enabled=o.enabled,
        )
        for o in observations_in
    ]


def _network_from_schema(net_in: NetworkIn) -> Network:
    try:
        points = _points_from_schema(net_in.points)
        observations = _observations_from_schema(net_in.observations)
        return build_network(points, observations)
    except NetworkValidationError as exc:
        raise HTTPException(status_code=422, detail={"errors": exc.errors}) from exc


def _project_settings_from_schema(
    project_in: ProjectSettingsIn, confidence_level: float = 0.95, chi_square_significance: float = 0.95
) -> ProjectSettings:
    return ProjectSettings(
        name=project_in.name,
        linear_unit=LinearUnit(project_in.linear_unit),
        angular_display_unit=AngularDisplayUnit(project_in.angular_display_unit),
        confidence_level=confidence_level,
        chi_square_significance=chi_square_significance,
        default_distance_std_dev_constant=project_in.default_distance_std_dev_constant,
        default_distance_std_dev_ppm=project_in.default_distance_std_dev_ppm,
        default_angle_std_dev_arcsec=project_in.default_angle_std_dev_arcsec,
        default_azimuth_std_dev_arcsec=project_in.default_azimuth_std_dev_arcsec,
        default_level_std_dev=project_in.default_level_std_dev,
        instrument_direction_std_dev_arcsec=project_in.instrument_direction_std_dev_arcsec,
        instrument_centering_std_dev=project_in.instrument_centering_std_dev,
    )


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok"}


@app.post("/api/project/read")
def read_project_file(req: ProjectFileIn) -> dict:
    """Checks a .meridian project file opened in a browser. The Mac app reads
    files itself, through the same check (desktop/app.py)."""
    try:
        return read_project(req.text)
    except ProjectFileError as exc:
        raise HTTPException(status_code=422, detail={"errors": exc.errors}) from exc


@app.post("/api/network/import")
def import_csv(req: CsvImportRequest) -> dict:
    """Merges an optional points.csv and/or observations.csv into the
    project's current points/observations -- either file may be omitted
    (but not both), so a points-only file (e.g. a real-world PNEZD export
    with no field measurements in it) can be imported on its own; the
    observations to adjust it against can be added separately, by hand or
    via a later import. observations.csv may also mix in delta_z rows,
    which come back as new_level_observations instead -- see
    engine/io_csv.py merge_import(). workbook_base64 is an .xlsx holding both
    as sheets, read through the same checks (engine/io_xlsx.py)."""
    workbook: WorkbookCsv | None = None
    try:
        points_csv, observations_csv = req.points_csv, req.observations_csv
        if req.workbook_base64:
            if points_csv.strip() or observations_csv.strip():
                raise NetworkValidationError(["Import either an Excel workbook or CSV files, not both at once."])
            try:
                data = base64.b64decode(req.workbook_base64, validate=True)
            except binascii.Error as exc:
                raise NetworkValidationError(["The workbook did not arrive intact. Try again."]) from exc
            workbook = read_workbook(data)
            points_csv, observations_csv = workbook.points_csv, workbook.observations_csv
        existing_points = _points_from_schema(req.existing_points)
        existing_observations = _observations_from_schema(req.existing_observations)
        existing_level_observations = _level_observations_from_schema(req.existing_level_observations)
        new_points, new_observations, new_level_observations, _ = merge_import(
            existing_points, existing_observations, points_csv, observations_csv,
            existing_level_observations,
        )
    except NetworkValidationError as exc:
        errors = workbook.in_sheet_terms(exc.errors) if workbook else exc.errors
        raise HTTPException(status_code=422, detail={"errors": errors}) from exc

    return {
        "new_points": [to_jsonable(p) for p in new_points],
        "new_observations": [to_jsonable(o) for o in new_observations],
        "new_level_observations": [to_jsonable(o) for o in new_level_observations],
        "ignored_sheets": workbook.ignored_sheets if workbook else [],
    }


@app.get("/api/template")
def excel_template() -> FileResponse:
    return FileResponse(TEMPLATE_PATH, filename=TEMPLATE_PATH.name)


@app.post("/api/adjust")
def adjust(req: AdjustRequest) -> dict:
    network = _network_from_schema(req.network)
    project_settings = _project_settings_from_schema(
        req.project, req.options.confidence_level, req.options.chi_square_significance
    )
    engine = AdjustmentEngine(
        network,
        coord_tol=req.options.coord_tol,
        max_iterations=req.options.max_iterations,
        project_settings=project_settings,
        standardized_residual_flag_threshold=req.options.standardized_residual_flag_threshold,
    )
    result = engine.run()
    explanation = explain_adjustment(
        network, result, project_settings.angular_display_unit, project_settings.linear_unit, engine
    )
    report_text = generate_report(
        network, result,
        project_name=project_settings.name,
        angular_display_unit=project_settings.angular_display_unit,
        linear_unit=project_settings.linear_unit,
        explanation=explanation,
        settings=adjustment_settings(project_settings, engine),
    )
    return {"result": to_jsonable(result), "report": report_text, "failure": to_jsonable(explanation)}


@app.post("/api/traverse/expand")
def traverse_expand(req: TraverseRequest) -> dict:
    """Expands a traverse-shorthand CSV (engine/traverse.py) into the new
    points/observations to add to the project -- NOT a new network; the
    caller merges these into its existing points/observations and runs the
    ordinary /api/adjust exactly as if they'd been typed in by hand."""
    try:
        existing = _points_from_schema(req.existing_points)
        new_points, new_observations, errors = expand_traverse(existing, req.traverse_csv)
    except NetworkValidationError as exc:
        raise HTTPException(status_code=422, detail={"errors": exc.errors}) from exc
    if errors:
        raise HTTPException(status_code=422, detail={"errors": errors})
    return {
        "new_points": [to_jsonable(p) for p in new_points],
        "new_observations": [to_jsonable(o) for o in new_observations],
    }


@app.post("/api/traverse/closure")
def traverse_closure(req: TraverseRequest) -> dict:
    """Raw (pre-least-squares) linear misclosure check for a traverse-shorthand
    CSV -- the classic hand/field check, not a substitute for /api/adjust."""
    try:
        existing = _points_from_schema(req.existing_points)
        closure, errors = compute_loop_closure(existing, req.traverse_csv)
    except NetworkValidationError as exc:
        raise HTTPException(status_code=422, detail={"errors": exc.errors}) from exc
    if errors:
        raise HTTPException(status_code=422, detail={"errors": errors})
    return {"closure": to_jsonable(closure)}


@app.post("/api/level_network/import")
def import_level_csv(req: LevelCsvImportRequest) -> dict:
    """Merges a level_observations.csv into the project's current leveling
    observations -- there is no points-file half here; leveling
    observations always reference points that already exist in the
    project's (shared) points list. See
    engine/io_csv.py merge_level_import()."""
    try:
        existing_points = _points_from_schema(req.existing_points)
        existing_level_observations = _level_observations_from_schema(req.existing_level_observations)
        new_observations, _ = merge_level_import(
            existing_points, existing_level_observations, req.level_observations_csv,
        )
    except NetworkValidationError as exc:
        raise HTTPException(status_code=422, detail={"errors": exc.errors}) from exc

    return {"new_level_observations": [to_jsonable(o) for o in new_observations]}


@app.post("/api/level_adjust")
def level_adjust(req: LevelAdjustRequest) -> dict:
    """Separate 1D differential-leveling adjustment (engine/leveling.py) --
    entirely independent of /api/adjust's 2D horizontal solve, though the
    two may share the same point ids (see Point.elevation_kind)."""
    try:
        points = _points_from_schema(req.network.points)
        observations = _level_observations_from_schema(req.network.observations)
        network = build_level_network(points, observations)
    except NetworkValidationError as exc:
        raise HTTPException(status_code=422, detail={"errors": exc.errors}) from exc

    project_settings = _project_settings_from_schema(
        req.project, chi_square_significance=req.options.chi_square_significance
    )
    engine = LevelAdjustmentEngine(network, project_settings=project_settings)
    result = engine.run()
    explanation = explain_level_adjustment(result, project_settings.linear_unit)
    report_text = generate_level_report(
        network, result, project_name=req.project.name, linear_unit=project_settings.linear_unit,
        explanation=explanation, settings=level_settings(project_settings),
    )
    return {"result": to_jsonable(result), "report": report_text, "failure": to_jsonable(explanation)}


@app.get("/api/example")
def example() -> dict:
    points_path = EXAMPLES_DIR / "sample_points.csv"
    obs_path = EXAMPLES_DIR / "sample_observations.csv"
    if not points_path.exists() or not obs_path.exists():
        raise HTTPException(status_code=404, detail="Bundled example not found.")
    return {
        "points_csv": points_path.read_text(),
        "observations_csv": obs_path.read_text(),
    }


# Serve the (build-step-free) frontend. Mounted last so it never shadows
# the /api/* routes above -- StaticFiles only matches what FastAPI's own
# routes didn't already claim.
FRONTEND_DIR = _resource_root() / "frontend"
if FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")
