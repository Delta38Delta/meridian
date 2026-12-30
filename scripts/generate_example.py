"""Generates the bundled example network (examples/sample_*.csv).

Run with: python scripts/generate_example.py

Builds a small closed-loop traverse from assumed TRUE coordinates, computes
all observations from those true coordinates (so the network is internally
consistent and reproducible), adds normally distributed noise at the stated
precisions from a fixed seed (without it the data fit far better than their
std devs claim, and the global chi-square test fails low), and leaves one observation with a
larger, clearly-labelled deliberate error commented in the output report so
new users can see what a flagged observation looks like.
"""

from __future__ import annotations

import math
import pathlib
import random
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from engine.model import AngleUnit, Network, Observation, ObservationType, Point, PointKind

TRUE = {
    "A": (1000.000, 1000.000),   # fixed
    "B": (1120.000, 1000.000),   # fixed
    "C": (1150.000, 1080.000),   # free
    "D": (1080.000, 1160.000),   # free
    "E": (1000.000, 1120.000),   # free
}
APPROX = {  # deliberately-off starting guesses for the free points
    "C": (1145.0, 1070.0),
    "D": (1070.0, 1150.0),
    "E": (1010.0, 1110.0),
}

SIGMA_DIST = 0.010   # meters
SIGMA_ANG = 3.0      # arc-seconds
NOISE_SEED = 1


def az(p_from, p_to) -> float:
    e1, n1 = TRUE[p_from]
    e2, n2 = TRUE[p_to]
    return math.degrees(math.atan2(e2 - e1, n2 - n1)) % 360.0


def dist(p_from, p_to) -> float:
    e1, n1 = TRUE[p_from]
    e2, n2 = TRUE[p_to]
    return math.hypot(e2 - e1, n2 - n1)


def angle(station, backsight, foresight) -> float:
    return (az(station, foresight) - az(station, backsight)) % 360.0


def main() -> None:
    rows_points = []
    for pid, (e, n) in TRUE.items():
        kind = "fixed" if pid in ("A", "B") else "free"
        e_out, n_out = (e, n) if kind == "fixed" else APPROX[pid]
        rows_points.append((pid, e_out, n_out, kind, "control monument" if kind == "fixed" else "traverse point"))

    rng = random.Random(NOISE_SEED)
    obs = []  # (id, type, from, to, at, value, std_dev, unit, note)

    def add_dist(oid, a, b, perturb=None, note=""):
        if perturb is None:
            perturb = rng.gauss(0.0, SIGMA_DIST)
        obs.append((oid, "distance", a, b, "", dist(a, b) + perturb, SIGMA_DIST, "", note))

    def add_az(oid, a, b, note=""):
        obs.append((oid, "azimuth", a, b, "", az(a, b) + rng.gauss(0.0, SIGMA_ANG) / 3600.0, SIGMA_ANG, "sec", note))

    def add_angle(oid, station, bs, fs, note=""):
        obs.append((oid, "angle", station, bs, fs, angle(station, bs, fs) + rng.gauss(0.0, SIGMA_ANG) / 3600.0, SIGMA_ANG, "sec", note))

    # Reference azimuth fixing orientation.
    add_az("az_AB", "A", "B")

    # Traverse sides (loop A-B-C-D-E-A).
    add_dist("d_BC", "B", "C")
    add_dist("d_CD", "C", "D")
    add_dist("d_DE", "D", "E")
    add_dist("d_EA", "E", "A")

    # Traverse angles at each station (angle right, backsight -> foresight).
    add_angle("ang_B", "B", "A", "C")
    add_angle("ang_C", "C", "B", "D")
    add_angle("ang_D", "D", "C", "E")
    add_angle("ang_E", "E", "D", "A")

    # Redundant diagonal checks and a few extra ties. Beyond making the
    # network more realistic, these raise the degrees of freedom enough
    # that the single deliberate blunder below can actually be detected:
    # an internally-studentized residual can never exceed roughly
    # sqrt(degrees_of_freedom) once it dominates the weighted sum of
    # squares (see engine/stats.py), so a low-redundancy network can
    # mask even a huge blunder.
    add_dist("d_AC", "A", "C")
    add_dist("d_BD", "B", "D")
    add_dist("d_CE", "C", "E")
    add_dist("d_AB", "A", "B")
    add_dist("d_AD", "A", "D")
    add_dist("d_BE", "B", "E")
    add_angle("ang_A", "A", "E", "B")
    add_angle("ang_B2", "B", "C", "A")

    # One clearly bad observation, deliberately included so the sample
    # project demonstrates a flagged residual (see docs/ENGINE.md and the
    # README "what to look for" section): 8 cm off against a 1 cm std dev,
    # i.e. 8 standard deviations -- large enough to flag, not so large that
    # it swamps the whole adjustment (see note above on self-masking).
    add_dist("d_DA_blunder", "D", "A", perturb=0.08, note="deliberate blunder for demonstration")

    out_dir = pathlib.Path(__file__).resolve().parents[1] / "examples"
    out_dir.mkdir(exist_ok=True)

    with (out_dir / "sample_points.csv").open("w") as f:
        f.write("id,northing,easting,elevation,description,kind\n")  # PNEZD column order
        for pid, e, n, kind, desc in rows_points:
            f.write(f"{pid},{n:.4f},{e:.4f},,{desc},{kind}\n")  # no elevation in this 2D example

    with (out_dir / "sample_observations.csv").open("w") as f:
        f.write("id,obs_type,from_point,to_point,at_point,value,std_dev,std_dev_unit,note\n")
        for row in obs:
            oid, otype, a, b, at, value, sd, unit, note = row
            f.write(f"{oid},{otype},{a},{b},{at},{value:.6f},{sd},{unit},{note}\n")

    print(f"Wrote {len(rows_points)} points and {len(obs)} observations to {out_dir}")


if __name__ == "__main__":
    main()
