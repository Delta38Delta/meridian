# Meridian — Survey Network Adjustment

Meridian is an original 2D horizontal survey network adjustment application:
weighted least-squares adjustment of distance, azimuth, and horizontal-angle
observations, built for traceable, professionally-reviewable calculations
rather than a black-box "answer". It is inspired by the purpose of tools
like Star*Net but is an independent implementation with its own engine,
API, and interface — no code, data, or UI from any existing product was
used, and no claim of numerical agreement with any other product is made
(none has been tested).

**Status: v1, 2D horizontal adjustment only.** See "Limitations" below and
[`docs/ENGINE.md`](docs/ENGINE.md) §9 for exactly what is and is not
implemented.

## Why this stack

* **Engine (`engine/`)**: pure Python + NumPy/SciPy, with **zero
  dependency on the API or UI layers**. This is the part that must be
  independently reviewable and correct, so it is kept small, documented
  in full in `docs/ENGINE.md`, and tested on its own (`tests/`) without
  needing a server running.
* **API (`api/`)**: a thin FastAPI layer that only translates JSON/CSV to
  and from the engine's own types. It contains no adjustment math.
* **Frontend (`frontend/`)**: plain HTML/CSS/JavaScript, no build step,
  no framework. This was a pragmatic choice as much as a design one —
  it runs anywhere Python runs, with nothing else to install, and keeps
  the "engine is independent of the interface" requirement honest (the
  interface really is just a thin client of the HTTP API).

## Setup

Requires Python 3.10+.

```bash
cd "spin up anything"
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Run the test suite:

```bash
python -m pytest -q
```

Run the application (serves both the API and the frontend on one port):

```bash
uvicorn api.main:app --reload --port 8000
```

Then open `http://localhost:8000/` in a browser. Click **Load sample
project** to populate it with the bundled example network, or import your
own `points.csv` / `observations.csv` (column formats are shown on the
page and documented in `docs/ENGINE.md` §2 and `engine/io_csv.py`).

### Sharing this with someone else to try

There's no hosted version and none is planned for v1 — everyone runs their
own local copy, so each person's data stays on their own machine. Give
them this repository (zip, `git clone`, however) and the four commands
above; `http://localhost:8000/` is local to their machine, not a link you
can send. If they update their copy later (e.g. `git pull`), they just
restart the `uvicorn` command — no separate build or cache-clearing step.

## Traverse shorthand entry & raw closure check

Typing a full `from_point,to_point,at_point` row by hand for every single
angle and distance shot is the single most tedious and error-prone part of
entering a real traverse (see `validation/bcit_geom4091_q1/` — getting a
real dataset into this format, including hand-computing approximate
starting coordinates for every free station, was most of the work). The
**Traverse shorthand** panel on the import page removes both of those
steps for the common case of a sequential traverse:

* One row per station, in walking order, instead of one row per
  observation — see the in-app help text, or `engine/traverse.py`'s module
  docstring, for the exact column format.
* Approximate starting coordinates for free stations are computed
  automatically by dead-reckoning the angle+distance chain, instead of by
  hand.
* `angle` accepts plain decimal degrees or a D-M-S string
  (`163-59-30`, `163°59'30"`) — a common field/export format this engine's
  own observations.csv does not otherwise accept.
* Works for an **open** traverse, a **loop** traverse (last row repeats
  the first row's station id), and a **closed/link** traverse (last row is
  a second, already-known point) — all three are the same kind of network
  to the underlying adjustment engine; nothing new was added to the
  adjustment math itself (see `engine/traverse.py`'s module docstring).
* **Check closure** runs the classic raw (pre-least-squares) linear
  misclosure check — perimeter, misclosure distance, precision ratio
  (`1 : X`) — a quick field-style sanity read before committing to the
  real weighted least-squares adjustment below it. It is intentionally
  separate from, and not a replacement for, that adjustment's own
  residuals/chi-square/standardized-residual diagnostics.
* **Add to network** expands the shorthand into ordinary points and
  observations and merges them into the editable tables — from that point
  on they are indistinguishable from hand-typed or CSV-imported rows.

See `tests/test_traverse.py` for worked loop and link examples (including
a deliberately-blundered one) with hand-checkable expected misclosures.

## Sample project

[`examples/sample_points.csv`](examples/sample_points.csv) and
[`examples/sample_observations.csv`](examples/sample_observations.csv) are
a small closed-loop traverse (2 fixed control points, 3 free traverse
points, 18 observations mixing distance/azimuth/angle types), generated
reproducibly by [`scripts/generate_example.py`](scripts/generate_example.py)
from assumed true coordinates. It includes one **deliberate 8-standard-
deviation blunder** (`d_DA_blunder`, noted as such in the CSV) specifically
so a new user can see what a correctly flagged observation looks like —
load the sample, run the adjustment, and check that `d_DA_blunder` is the
one row marked `FLAGGED` in the results and the only one driving the
global chi-square test to FAIL. A full adjustment report for this project
is checked in at [`examples/sample_report.txt`](examples/sample_report.txt)
for reference.

## Test results

```
$ python -m pytest -q
.........................................................                [100%]
57 passed in 0.5s
```

What the tests actually check (not just "it runs"):

* **Hand-verified exact case** (`test_hand_verified_resection_converges_to_known_point`):
  a 3-4-5 triangle scaled by 10 (distances 50 and `30·√5`, both
  hand-computable), checking the adjustment recovers the known point to
  within 1e-6 from a deliberately poor starting guess.
* **Angular wraparound** (`test_azimuth_wraparound_handled_correctly`): an
  observation sitting right across the 0°/360° boundary from the initial
  guess, which would send an unwrapped least-squares solver in the wrong
  direction entirely.
* **Unequal observation precision** (`test_unequal_precision_weighting_favors_tighter_observation`):
  two conflicting azimuth readings of very different stated precision;
  checks the adjusted result matches the hand-computed inverse-variance
  weighted mean.
* **Redundant network** (`test_redundant_network_variance_factor_is_reasonable`):
  checks the estimated variance factor and chi-square test come out sane
  (not NaN, not wildly scaled) for a network with real redundancy.
* **Deliberately incorrect observation** (`test_blunder_is_flagged_and_not_removed`):
  a 50-sigma blunder in an 8-observation, dof=6 sub-network; checks it is
  flagged, that nothing is silently dropped from the observation list, and
  that the *other*, correct observations are not flagged just because a
  neighbor is bad.
* **Disabled ("unused") observations** (`test_disabled_observation_excluded_from_solve_but_still_reported`,
  `test_disabling_the_only_connecting_observation_disconnects_the_point`):
  a disabled observation is excluded from dof/WSS/the solve exactly as if
  deleted, is still shown in results (computed value, reference residual,
  marked `EXCLUDED`), and disabling the sole observation connecting a point
  correctly produces `DISCONNECTED_NETWORK` rather than silently solving
  around it.
* **Constrained adjustment** (`test_constrained_fixed_point_is_pulled_by_an_observation`,
  `test_fixed_point_without_std_dev_is_still_held_exactly`): a fixed point
  given a `std_dev` becomes adjustable with a weighted prior toward its
  given coordinates, rather than held exactly — hand-verified against a
  simple two-observation weighted mean (exact fractions, not just "runs");
  omitting `std_dev` is checked to reproduce the original hard-fixed
  behavior exactly.
* **Insufficient constraints**, three distinct failure modes, each
  asserted to be *reported*, not crashed past or silently "solved":
  too few observations for the unknown count; a free point with no
  observational path back to any fixed point; and a connected,
  sufficiently-observed angle-only network with a single fixed point
  that is nonetheless rank-deficient by 2 (rotation + scale).
* **Geometry partials** (`tests/test_geometry.py`): every analytic partial
  derivative used by the engine, checked against central finite
  differences — an independent cross-check of the calculus in
  `docs/ENGINE.md` §3.
* **CSV validation** (`tests/test_io_csv.py`): missing columns, duplicate
  ids, bad enum values, non-positive standard deviations, and a network
  with no fixed control are all rejected with specific error messages,
  never silently accepted or auto-corrected.
* **API** (`tests/test_api.py`): the example project round-trips through
  import → adjust over real HTTP, and a malformed import / an
  under-determined network both come back as reported errors, not 500s.
* **Traverse shorthand & closure** (`tests/test_traverse.py`): D-M-S angle
  parsing; a hand-checkable square loop and straight link traverse, each
  with a deliberately-introduced blunder the misclosure check must
  reproduce exactly; the expanded points/observations feed the real
  adjustment engine and converge; and the shorthand's own error cases
  (missing backsight, missing precision, conflicting coordinates, an
  unresolvable first station, angle/distance on the last row).

No comparison against Star*Net or any other existing adjustment package
has been performed; none is claimed.

## Implemented in v1

* 2D horizontal networks: fixed control points, free points with
  approximate coordinates.
* Distance, azimuth, and horizontal-angle (angle right) observations,
  each with an explicit, required standard deviation and unit.
* CSV import with full row-by-row validation (never silently skips or
  auto-corrects a bad row), editable points/observations tables, manual
  row add/delete, in all cases backed by the same server-side validation
  used for CSV import.
* Fix/unfix for points (the `kind` = fixed/free dropdown) and a parallel
  enable/disable ("Use" checkbox) for observations: an unticked row is
  kept exactly as entered and shown in every output, but excluded from
  the adjustment — equivalent to Star*Net's freeze/unfreeze, without
  deleting or losing the row.
* **Constrained adjustment**: giving a fixed point a control standard
  deviation (the "Ctrl Std Dev" column) makes it adjustable instead of
  held exactly — its coordinates get a small correction, standard
  deviation, and error ellipse like a free point, and its own uncertainty
  feeds the variance factor and chi-square test. Isotropic only (one
  scalar std dev, no correlated/elliptical control uncertainty); see
  `docs/ENGINE.md` §6b.
* Nonlinear nonlinear weighted least-squares engine: analytic Jacobian,
  SVD-based (not normal-equation-based) linear solve, documented
  convergence criterion, angular wraparound handling.
* Diagnostics for insufficient observations, disconnected networks, and
  numerical rank deficiency (datum defects) — each reported with
  specifics, never silently papered over.
* Full statistical reporting: coordinate corrections, standard
  deviations, error ellipses (F-distribution-scaled confidence regions,
  confidence level user-selectable), adjusted observations and residuals,
  degrees of freedom, weighted sum of squares, estimated variance factor,
  global chi-square consistency test, standardized residuals with
  configurable flagging threshold.
* Interactive network plot: fixed vs. free points, observations
  color-coded by type, error ellipses (with a clearly labelled
  exaggeration factor — they are almost never visible at true scale),
  pan and zoom.
* Export of adjusted coordinates (CSV) and the full text adjustment
  report.
* **Traverse shorthand entry**: one row per station instead of one row per
  observation, with automatic approximate-coordinate computation and D-M-S
  angle input, plus a raw (pre-least-squares) loop/link closure check —
  see "Traverse shorthand entry & raw closure check" above.
* A plain-text report (`engine/report.py`) that never describes a
  non-converged or datum-deficient run as "adjusted coordinates".

## Known limitations (see `docs/ENGINE.md` §9 for the full, precise list)

* **Constrained adjustment is isotropic only.** A fixed point's control
  uncertainty is a single scalar standard deviation applied equally to
  E and N — there is no correlated or elliptical (direction-dependent)
  prior on control.
* No correlation between observations (the weight matrix is always
  diagonal).
* No 1D/levelling networks, no full 3D adjustment, no GNSS vector
  observations, no instrument/target height handling, no distance
  reductions (slope-to-horizontal, ground-to-grid, etc.), and no survey
  instrument error models (EDM scale/offset, circle graduation, etc.).
  None of these is approximated by something else — they are simply
  absent, and the software will not pretend otherwise.
* Standardized residuals are **internally studentized** — see
  `docs/ENGINE.md` §7 for a specific, important limitation: in a
  low-redundancy network, a sufficiently large single blunder can
  partially mask itself by inflating the estimated variance factor. More
  redundancy fixes this; a higher flag threshold does not.
* A passing adjustment (converged, chi-square test passed, no flags) is
  a statement about internal consistency of the observations given their
  stated precisions. **It is not independent proof that the supplied
  fixed control coordinates are correct**, and statistical flags always
  require professional judgement to interpret — the software never
  auto-removes or auto-downweights an observation based on its residual.
