"""FastAPI layer over the adjustment engine.

This module does no adjustment math itself -- it only translates between
JSON and the engine's own types (engine/model.py, engine/adjustment.py),
and never changes an observation's value, std_dev, or presence based on
the adjustment result (see the project README's "never silently alter
input" principle).
"""

from __future__ import annotations

import dataclasses
import enum
import pathlib
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from engine.adjustment import AdjustmentEngine
from engine.io_csv import NetworkValidationError, build_network, parse_observations_csv, parse_points_csv
from engine.model import AngleUnit, Network, Observation, ObservationType, Point, PointKind
from engine.report import generate_report
from engine.traverse import compute_loop_closure, expand_traverse
from .schemas import AdjustRequest, CsvImportRequest, NetworkIn, TraverseRequest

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

EXAMPLES_DIR = pathlib.Path(__file__).resolve().parents[1] / "examples"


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
    return [
        Point(id=p.id, easting=p.easting, northing=p.northing,
              kind=PointKind.FIXED if p.kind == "fixed" else PointKind.FREE,
              description=p.description, std_dev=p.std_dev)
        for p in points_in
    ]


def _network_from_schema(net_in: NetworkIn) -> Network:
    points = _points_from_schema(net_in.points)
    observations = [
        Observation(
            id=o.id, obs_type=ObservationType(o.obs_type),
            from_point=o.from_point, to_point=o.to_point, at_point=o.at_point,
            value=o.value, std_dev=o.std_dev,
            std_dev_unit=AngleUnit.SECONDS if o.std_dev_unit == "sec" else AngleUnit.DEGREES,
            note=o.note, enabled=o.enabled,
        )
        for o in net_in.observations
    ]
    try:
        return build_network(points, observations)
    except NetworkValidationError as exc:
        raise HTTPException(status_code=422, detail={"errors": exc.errors}) from exc


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok"}


@app.post("/api/network/import")
def import_csv(req: CsvImportRequest) -> dict:
    try:
        points, _ = parse_points_csv(req.points_csv)
        observations, _ = parse_observations_csv(req.observations_csv)
        network = build_network(points, observations)
    except NetworkValidationError as exc:
        raise HTTPException(status_code=422, detail={"errors": exc.errors}) from exc

    return {
        "points": [to_jsonable(p) for p in network.points.values()],
        "observations": [to_jsonable(o) for o in network.observations],
    }


@app.post("/api/adjust")
def adjust(req: AdjustRequest) -> dict:
    network = _network_from_schema(req.network)
    engine = AdjustmentEngine(
        network,
        coord_tol=req.options.coord_tol,
        max_iterations=req.options.max_iterations,
        confidence_level=req.options.confidence_level,
        standardized_residual_flag_threshold=req.options.standardized_residual_flag_threshold,
    )
    result = engine.run()
    report_text = generate_report(network, result)
    return {"result": to_jsonable(result), "report": report_text}


@app.post("/api/traverse/expand")
def traverse_expand(req: TraverseRequest) -> dict:
    """Expands a traverse-shorthand CSV (engine/traverse.py) into the new
    points/observations to add to the project -- NOT a new network; the
    caller merges these into its existing points/observations and runs the
    ordinary /api/adjust exactly as if they'd been typed in by hand."""
    existing = _points_from_schema(req.existing_points)
    try:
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
    existing = _points_from_schema(req.existing_points)
    try:
        closure, errors = compute_loop_closure(existing, req.traverse_csv)
    except NetworkValidationError as exc:
        raise HTTPException(status_code=422, detail={"errors": exc.errors}) from exc
    if errors:
        raise HTTPException(status_code=422, detail={"errors": errors})
    return {"closure": to_jsonable(closure)}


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
FRONTEND_DIR = pathlib.Path(__file__).resolve().parents[1] / "frontend"
if FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")
