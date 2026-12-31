# Meridian — Survey Network Adjustment

Meridian is a free-standing survey network adjustment application. It runs
weighted least-squares adjustments of distances, azimuths and horizontal
angles (2D), and a separate adjustment of leveling runs (1D), and shows the
working so another surveyor can review it.

It follows standard industry practice for least-squares adjustment, but is an
independent implementation with its own engine, API and interface. No code or
UI from any existing product was used.

![Adjustment results for the sample project](docs/images/results.png)

**Current version: 1.7.6.3.** It is a personal project that is still being
tested: check its results independently before relying on them for real
work. See [Known limitations](#known-limitations-see-docsenginemd-9-for-the-full-precise-list).

**What it does**

* Imports points (PNEZD order) and observations from Excel or CSV, or lets you type
  them in. Angles are DDD-MM-SS or decimal degrees; lengths are meters, feet
  or US survey feet. Both are set once per project.
* Holds control points fixed, or lets them adjust within a given uncertainty.
* Reports residuals, standard deviations, error ellipses, the variance
  factor and a chi-square test, and flags suspect observations without ever
  removing them.
* Adjusts leveling networks separately, including points with no Northing or
  Easting.
* Enters a traverse one row per station, with a raw closure check.
* Saves a job as a `.meridian` project file: settings, points and observations,
  but not results, which are worked out again from the data.
* Opens the report and coordinates in their own window to print, save as PDF,
  or save as text/CSV.

**What it does not do:** combined 3D adjustment, GNSS vectors, slope or grid
distance reductions, or correlated observations.

## Has it been checked against anything?

Four networks from a BCIT course assignment were run in both Meridian and an
established commercial adjustment package. With the same inputs:

| Network | Coordinates / elevations | Std devs | Chi-square |
|---|---|---|---|
| 2D traverse, 7 observations | within 0.1 mm | match | both pass |
| 2D traverse with a 20+ m distance blunder, 21 observations | within 0.1 mm | within 0.01% | both fail |
| Leveling, 14 observations | within 0.1 mm | match | both pass |
| Leveling, 6 observations | within 0.1 mm | match | both pass |

Error ellipses match on both 2D networks. These comparisons run with the
test suite.

`StdRes` also matches wherever it was compared (the blunder traverse and both
leveling networks). Four coursework networks are good evidence, not a
certification.

Independent comparisons are very welcome; please open an issue.

## How to use it

The **[user manual](docs/MANUAL.md)** covers each screen, a five-minute example,
how to read the results, and what to do when something goes wrong.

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
git clone https://github.com/Delta38Delta/meridian.git
cd meridian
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

Then open `http://localhost:8000/` in a browser. There are four screens:
**Settings**, **Import**, **2D network** and **Leveling**. On Import, click **Load
sample project** for the bundled example network, or bring in your own data:
one Excel workbook (**Get blank Excel template** gives you the layout), or
`points.csv` / `observations.csv` (open **What goes in each column** for the
format, also documented in `docs/ENGINE.md` §2 and `engine/io_csv.py`).

![Import screen](docs/images/import.png)

Everything you import lands in tables you can edit:

![Points and observations tables](docs/images/observations.png)

### Sharing this with someone else to try

There's no hosted version — everyone runs their
own local copy, so each person's data stays on their own machine. Give
them this repository (zip, `git clone`, however) and the commands
above; `http://localhost:8000/` is local to their machine, not a link you
can send. To update a copy later, run `git pull`, then
`pip install -r requirements.txt` in case a new version needs another
library (1.7.3 added one for Excel files), and restart the `uvicorn` command.

### Build the Mac app

For a double-clickable `Meridian.app` instead (no terminal, no Python
install needed to *run* it — Python is still needed to *build* it):

```bash
./scripts/build_mac_app.sh
```

This produces `dist/Meridian.app`: a self-contained native window (via
[pywebview](https://pywebview.flowrl.com/)) with the same FastAPI backend
and frontend bundled inside via [PyInstaller](https://pyinstaller.org/),
listening only on `127.0.0.1` on a free local port it picks itself. Drag it
to `/Applications`. It's unsigned (no Apple Developer account involved), so
on first launch macOS Gatekeeper will say it's from an unidentified
developer — right-click the app → **Open** once (or System Settings →
Privacy & Security → **Open Anyway**) to get past that; every launch after
is a normal double-click. This applies on any Mac you copy it to, not just
the one it was built on.

Two things this build only supports right now: it only runs on Apple
Silicon (the architecture of the Mac it's built on), and it's unsigned, so
expect that one-time Gatekeeper step on every machine it lands on.

This is a separate, additive packaging target — `desktop/app.py` and
`desktop/meridian.spec` are the only new pieces, and the requirements in
`requirements-desktop.txt` (pywebview, pyinstaller) are only needed to
build the app, never to develop or run the test suite.

## Traverse shorthand entry & raw closure check

Typing a full `from_point,to_point,at_point` row by hand for every single
angle and distance shot is the single most tedious and error-prone part of
entering a real traverse (see `validation/bcit_geom4091_q1/` — getting a
real dataset into this format, including hand-computing approximate
starting coordinates for every free station, was most of the work). The
traverse import on the Import screen removes both of those
steps for the common case of a sequential traverse:

* One row per station, in walking order, instead of one row per
  observation — see the in-app help text, or `engine/traverse.py`'s module
  docstring, for the exact column format.
* Approximate starting coordinates for free stations are computed
  automatically by dead-reckoning the angle+distance chain, instead of by
  hand.
* `angle` accepts plain decimal degrees or a DDD-MM-SS string (leading
  zeros optional: `163-59-30`, `09-15-30`,
  `163°59'30"`), the same as the other imported files.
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
global chi-square test to FAIL (high). Untick it and run again: the test
passes. A full adjustment report for this project
is checked in at [`examples/sample_report.txt`](examples/sample_report.txt)
for reference.

## Test results

```
$ python -m pytest -q
180 passed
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
* **Excel import** (`tests/test_io_xlsx.py`): a workbook gives the same
  result as the same data in CSV files, dates/errors/uncalculated formulas
  are refused, and messages name the real sheet row.
* **Project files** (`tests/test_project_file.py`): everything typed in comes
  back in the same order, and a damaged or unrelated file is refused with
  the reason.
* **CSV validation** (`tests/test_io_csv.py`): missing columns, duplicate
  ids, bad enum values, non-positive standard deviations, and a network
  with no fixed control are all rejected with specific error messages,
  never silently accepted or auto-corrected.
* **API** (`tests/test_api.py`): the example project round-trips through
  import → adjust over real HTTP, and a malformed import / an
  under-determined network both come back as reported errors, not 500s.
* **Traverse shorthand & closure** (`tests/test_traverse.py`): DDD-MM-SS
  angle parsing; a hand-checkable square loop and straight link traverse, each
  with a deliberately-introduced blunder the misclosure check must
  reproduce exactly; the expanded points/observations feed the real
  adjustment engine and converge; and the shorthand's own error cases
  (missing backsight, missing precision, conflicting coordinates, an
  unresolvable first station, angle/distance on the last row).

* **1D leveling adjustment** (`tests/test_leveling.py`): a hand-verified
  benchmark-to-benchmark level line (simple weighted average, exact
  fractions), a constrained benchmark pulled by an observation
  (identical scalar weighted-LS structure to the 2D constrained-adjustment
  test, see above), every insufficient/disconnected/no-free-point failure
  mode, a blunder flagged without being silently masked by low redundancy,
  a disabled observation excluded from the solve but still reported, and
  the point/observation-level validation rules (`elevation_kind=fixed`
  requires an elevation, `elevation_std_dev` only meaningful when fixed,
  must be positive).

For the comparisons against other software, see "Has it been checked against
anything?" above.

## What is implemented

* 2D horizontal networks: fixed control points, free points with
  approximate coordinates.
* Distance, azimuth, and horizontal-angle (angle right) observations,
  each with a standard deviation and unit. An observation's std_dev can
  be given explicitly, or left blank to fall back to a per-project
  default instrument a priori error model (distance = constant + PPM,
  angle/azimuth = flat arcsec) set once on the Settings screen —
  an explicit std_dev on a row always wins. Leaving a row blank with no
  matching project default configured is reported as a clean
  `missing_std_dev` result, never a crash or a silent guess.
* **Instrument profile**, an optional, more realistic alternative to the
  flat angle/azimuth defaults above, following the
  standard practice of working out precision from a total station's own spec sheet: a single-face
  "Direction std dev" (arcsec) that derives azimuth (= itself) and angle
  (= itself × √2, since an angle right is the difference of two
  directions), plus a "Centering/setup error" (linear unit) that adds a
  further, distance-scaled error budget to distance/angle/azimuth
  defaults — a short sight is hurt more by the same centering
  uncertainty than a long one. Still only an a priori random-error
  std_dev, like the flat defaults it extends — see "Known limitations"
  below for what this is *not*.
* **Four screens**: Settings, Import, 2D network and Leveling, with
  buttons at the top to move between them at any time. Settings holds the
  project name, linear unit
  (switching it converts data already entered; the engine itself does no
  conversion), angular display unit (DDD-MM-SS or decimal degrees; both
  apply to every table, result and report), confidence
  level, chi-square significance, coordinate tolerance, max iterations,
  and the default instrument a priori error model above. Confidence
  level and chi-square significance are deliberately independent
  numbers — confidence level scales error ellipses only, chi-square
  significance sets the global chi-square test's alpha only.
* Excel import (`.xlsx`): one workbook with a Points and an Observations
  sheet, read through the same checks as the CSVs. Leveling rows go in the
  Observations sheet. A cell Excel turned into a date (it does this to
  entries like 10-12-30), an error value, or a formula with no saved result
  is reported with its cell, never guessed at. Old `.xls` files need
  re-saving as `.xlsx`.
* Imported angles and azimuths can be DDD-MM-SS or decimal degrees.
* CSV import with full row-by-row validation (never silently skips or
  auto-corrects a bad row), editable points/observations tables, manual
  row add/delete and drag to reorder (order never affects the
  adjustment), and a lock on each row to prevent accidental changes, in
  all cases backed by the same server-side validation used for CSV import.
* Fix/unfix for points (the `kind` = fixed/free dropdown) and a parallel
  enable/disable ("Use" checkbox) for observations: an unticked row is
  kept exactly as entered and shown in every output, but excluded from
  the adjustment, without
  deleting or losing the row.
* **Constrained adjustment**: giving a fixed point a control standard
  deviation (the "Ctrl Std Dev" column) makes it adjustable instead of
  held exactly — its coordinates get a small correction, standard
  deviation, and error ellipse like a free point, and its own uncertainty
  feeds the variance factor and chi-square test. Isotropic only (one
  scalar std dev, no correlated/elliptical control uncertainty); see
  `docs/ENGINE.md` §6b.
* Nonlinear weighted least-squares engine: analytic Jacobian,
  SVD-based (not normal-equation-based) linear solve, documented
  convergence criterion, angular wraparound handling.
* Diagnostics for insufficient observations, disconnected networks, and
  numerical rank deficiency (datum defects) — each reported with
  specifics, never silently papered over.
* Full statistical reporting: coordinate corrections, standard
  deviations, error ellipses (scaled by standard industry practice,
  confidence level user-selectable), adjusted observations and residuals,
  degrees of freedom, weighted sum of squares, estimated variance factor,
  global chi-square consistency test, `StdRes` (residual over std dev) with
  configurable flagging threshold.
* Interactive network plot: fixed vs. free points, observations
  color-coded by type, arrows for their direction (From → To for distances
  and azimuths, clockwise from backsight to foresight for angles), error
  ellipses (with a clearly labelled
  exaggeration factor — they are almost never visible at true scale),
  pan and zoom:

  ![Network plot with direction arrows and error ellipses](docs/images/network-plot.png)

* The Leveling screen has its own plot, showing each height difference,
  its direction and the adjusted elevations. Points are drawn at their
  Northing/Easting when they all have one, and otherwise as a diagram
  (not to scale):

  ![Leveling network drawn as a diagram](docs/images/leveling-plot.png)

* Adjusted coordinates and the full adjustment report each open in their
  own scrollable window to review, then print, save as PDF, or save as
  CSV/text. The main window stays where it was.
* The project's angular display (DDD-MM-SS by default, or decimal degrees)
  and linear unit apply everywhere: tables, results and reports. Changing
  the linear unit converts the numbers already entered. Angle and azimuth
  std devs are always in arcsec.
* When the global chi-square test fails, the results screen and report
  give a short explanation: which observation accounts for it, or that no single one
  does. It is a pointer for checking field notes, not proof of a blunder.
* The global chi-square result says which side it failed on: HIGH
  (possible blunder) or LOW (data fit better than the stated std devs).
* **Traverse shorthand entry**: one row per station instead of one row per
  observation, with automatic approximate-coordinate computation and
  DDD-MM-SS angle input, plus a raw (pre-least-squares) loop/link closure check —
  see "Traverse shorthand entry & raw closure check" above.
* A plain-text report (`engine/report.py`) that lists the project settings
  used, so the run can be reproduced, and never describes a
  non-converged or datum-deficient run as "adjusted coordinates".
* **Packaged Mac app**: the same engine/API/frontend bundled by PyInstaller
  into a double-clickable `Meridian.app` (native window via pywebview, no
  terminal or Python install needed to run it) — see "Build the Mac app"
  above.
* **1D differential leveling network adjustment** (`engine/leveling.py`):
  a second, fully independent weighted least-squares solver over
  height-difference observations — not a combined 3D solve. A point's
  vertical control is separate from its horizontal control: set
  `Elev. Kind` to fixed on each benchmark on the Leveling screen (any other
  point used in a leveling row counts as free) and, for a
  constrained benchmark, `Elev. Ctrl Std`, mirroring the horizontal
  fixed/free/constrained pattern exactly but for vertical control. The
  solve is exactly linear (no iteration needed), reuses the same
  statistics as the 2D engine (variance factor, chi-square test,
  standardized residuals), and gets its own screen, plot, CSV import
  (`level_observations.csv`: `id,from_point,to_point,value,std_dev,note,enabled`
  — `std_dev` is optional, falling back to the project's own default
  leveling error model, same rule as the 2D engine's own default std_dev
  fallback), and results/report. A height-difference row doesn't have to
  come in through its own file either: the Import screen's
  observations file also accepts `obs_type=delta_z` rows mixed in
  alongside distance/azimuth/angle, and routes them into the leveling
  network automatically — so one combined field export (one row per
  traverse leg, carrying both a horizontal shot and a height difference)
  imports in a single step. See `docs/ENGINE.md` §10.

## Known limitations (see `docs/ENGINE.md` §9 for the full, precise list)

* **Constrained adjustment is isotropic only.** A fixed point's control
  uncertainty is a single scalar standard deviation applied equally to
  E and N — there is no correlated or elliptical (direction-dependent)
  prior on control.
* No correlation between observations (the weight matrix is always
  diagonal).
* **No unified 3D adjustment** — the 1D leveling adjustment (see above)
  is a separate solver from the 2D horizontal one, never a combined
  horizontal+vertical solve. No GNSS vector observations, no
  instrument/target height handling, no distance reductions
  (slope-to-horizontal, ground-to-grid, etc.), and no survey instrument
  *systematic* error models (EDM scale/offset, circle graduation, etc.).
  None of these is approximated by something else — they are simply
  absent, and the software will not pretend otherwise. (The project
  settings' "default instrument a priori error model" is a
  different, much simpler thing — just a fallback *std_dev*, i.e. an
  assumed random precision, for a blank observation row; it is not a
  systematic correction model and does not change any computed value.)
* One large blunder can also flag good observations near it, because the
  error spreads through the network. Start with
  the row marked "most likely cause", and re-run before excluding others.
* A passing adjustment (converged, chi-square test passed, no flags) is
  a statement about internal consistency of the observations given their
  stated precisions. **It is not independent proof that the supplied
  fixed control coordinates are correct**, and statistical flags always
  require professional judgement to interpret — the software never
  auto-removes or auto-downweights an observation based on its residual.

## License

[MIT](LICENSE). You can use, change and share Meridian, as long as you keep
the copyright notice. It comes as is, with no warranty: you are responsible
for checking any result you use.
