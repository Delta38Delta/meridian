# Meridian Adjustment Engine — Mathematical Specification

This document is the authoritative description of what `engine/` computes.
The code implements this specification; if the two ever disagree, that is
a bug in the code. It is written so another geomatics professional can
check every number the software produces by hand, without reading the
source.

Scope: **2D horizontal network adjustment only** (v1). See section 9 for
what is explicitly out of scope and why.

## 1. Coordinate system and units

* All points live on a single, consistent, planar (grid) coordinate
  system: Easting (E) and Northing (N), in one linear unit the project
  declares once (the examples in this repository use meters; nothing in
  the engine assumes a specific unit — it only assumes all distances and
  coordinates use the same one).
* **The engine does not perform any distance reduction.** A "distance
  observation" is defined to be a horizontal distance already on the
  project's grid. If your source data is a slope distance, or a ground
  (non-grid) distance, you must reduce it to a horizontal grid distance
  *before* giving it to this software. Silently treating a slope or
  ground distance as a horizontal grid distance would produce a
  plausible-looking but wrong adjustment, which is exactly the failure
  mode this project is designed to avoid.
* Azimuths, bearings, and horizontal angles are all clockwise from
  **North**, stored internally in radians in [0, 2π), and presented to
  users in decimal degrees in [0°, 360°). "North" here means whatever
  direction the project's grid calls North (true, grid, or assumed) —
  the engine does not know or care which, and does not apply a
  convergence-angle correction between them. State your assumption
  explicitly in your own project notes.

## 2. Data model

* **Point**: `id`, `easting`, `northing`, `kind` (`fixed` or `free`),
  `description`, `elevation`.
  * `fixed`: control. By default treated as error-free -- coordinates
    held exactly, no unknowns contributed. Giving it a `std_dev` makes
    it a *constrained* control point instead (see section 6b): still
    isotropic-only, no correlated/elliptical control uncertainty -- see
    section 9.
  * `free`: an unknown point. Its given coordinates are the
    *approximate* (starting) coordinates for the iteration, not a
    result.
  * `elevation`: optional Z, accepted and stored for interop with
    real-world PNEZD point files -- never read by anything in this
    document. The engine is 2D horizontal only; elevation carries no
    weight, has no partial derivatives, and does not participate in the
    adjustment in any way.
* The points CSV format (`engine/io_csv.py`) uses PNEZD column order --
  `id, northing, easting, elevation, description` -- with `kind` and
  `std_dev` appended after it, since those two are Meridian-specific,
  not part of the standard PNEZD convention.
* An Excel workbook (`engine/io_xlsx.py`) is turned into those same two
  CSV texts and read by the same importer, so both formats follow one set
  of rules. Imported angle and azimuth values may be decimal degrees or
  DDD-MM-SS (`engine/angles.py`); both are stored as decimal degrees.
* **Observation**: `id`, `obs_type` (`distance` | `azimuth` | `angle`),
  `from_point`, `to_point`, `at_point` (angle only), `value`, `std_dev`,
  `std_dev_unit` (`sec` or `deg`; irrelevant for distances), `note`.
  * `distance`: horizontal distance from `from_point` to `to_point`.
  * `azimuth`: direction from `from_point` to `to_point`, clockwise from
    North.
  * `angle`: the **angle right** at a station, i.e. the clockwise angle
    from the backsight direction to the foresight direction. Field
    mapping: `from_point` = station (where the instrument is),
    `to_point` = backsight, `at_point` = foresight. This is computed
    purely from the three points' coordinates — no station-orientation
    unknown is introduced, which is the standard formulation for
    coordinate-based (as opposed to traverse-bearing-based) angle
    adjustment.
* An observation's `std_dev` is `Optional[float]`: either an explicit,
  strictly positive number (an explicit `0` or negative value is still
  a validation error, exactly as before), or `None`/blank, meaning "use
  the project's default instrument a priori error model for this
  observation type" (§4) — resolved fresh at adjustment time, per
  observation, never stored back onto the `Observation` itself. This is
  the one deliberate exception to "nothing is auto-corrected": a blank
  `std_dev` with no matching project default configured is still never
  silently guessed at — it is reported as a clean `MISSING_STD_DEV`
  result (§6, step 0), not a crash and not an invented number.

## 3. Observation equations and partial derivatives

Let point `A` have current coordinates `(E_A, N_A)`, point `B` have
`(E_B, N_B)`, and define `dE = E_B - E_A`, `dN = N_B - N_A`,
`d = sqrt(dE² + dN²)`.

### 3.1 Distance

```
computed = d
∂d/∂E_A = -dE/d   ∂d/∂N_A = -dN/d
∂d/∂E_B =  dE/d   ∂d/∂N_B =  dN/d
```

### 3.2 Azimuth

```
computed = atan2(dE, dN)     (wrapped to [0, 2π))
∂az/∂dE =  dN / d²           ∂az/∂dN = -dE / d²
∂az/∂E_A = -∂az/∂dE   ∂az/∂N_A = -∂az/∂dN
∂az/∂E_B =  ∂az/∂dE   ∂az/∂N_B =  ∂az/∂dN
```

(`atan2(dE, dN)` rather than the more common `atan2(dN, dE)` because
azimuth is measured from North, not from East — this is the one place
the "clockwise from North" convention shows up directly in the
calculus. `engine/geometry.py::azimuth` implements exactly these six
partials and is checked against central finite differences in
`tests/test_geometry.py`.)

### 3.3 Angle (angle right, station/backsight/foresight)

An angle observation is computed as the difference of two azimuths from
the station:

```
angle = wrap( azimuth(station → foresight) − azimuth(station → backsight) )
```

Its partials are the corresponding sums/differences of the two
azimuths' partials (the station point appears in both azimuths; the
backsight and foresight each appear in only one). See
`engine/geometry.py::horizontal_angle` for the exact assembly.

### 3.4 Angular wraparound

Two different wraps are used for two different purposes, and conflating
them is a classic source of bugs:

* **Computed values** (azimuths, angles) are wrapped to `[0, 2π)` —
  `wrap_0_2pi`. This is just "a compass direction is always reported as
  a positive number less than 360°".
* **Misclosures** (observed − computed) are wrapped to `(−π, π]` —
  `wrap_pm_pi`. This is the one that actually matters numerically: it
  ensures an observation of 359.999° against a computed value of 0.001°
  produces a misclosure of about −0.002°, not +359.998°. Without this,
  Gauss-Newton would take a huge, wrong first step whenever the true
  value straddles the 0°/360° line. `tests/test_adjustment.py::
  test_azimuth_wraparound_handled_correctly` is a worked example of
  exactly this situation.

## 4. Weighting model

Each observation is weighted by `w = 1 / std_dev²`, with `std_dev`
converted to radians for azimuth/angle observations. `std_dev` here is
the observation's own value if set, or else `AdjustmentEngine`'s
*effective* std_dev (`_effective_std_dev()`): the matching per-project
default from `ProjectSettings` (distance = `constant + ppm * 1e-6 *
value`; angle/azimuth = a flat arcsec figure, OR — if
`ProjectSettings.instrument_direction_std_dev_arcsec` is set — derived
from it instead: azimuth = that value directly, angle = that value
`* sqrt(2)`, since an angle right is the difference of two independent
directions), resolved fresh for every observation on every call — an
explicit `std_dev` on the observation itself always takes precedence
and is never overridden. If `ProjectSettings.instrument_centering_std_dev`
is also set, it adds a further RSS'd error-budget term to distance
(flat, both ends assumed independent and equal) and to angle/azimuth
(`centering / sighted_distance`, converted to arcsec, per direction
sighted — a short sight is hurt more than a long one by the same
centering uncertainty), using each point's distance at the time of the
call. See `engine/project.py`'s module docstring for the full
derivation and its deliberate simplifications. If an observation's
`std_dev` is blank and no matching project default is configured (or a
resolved distance default would be non-positive), `run()` reports a
clean `AdjustmentStatus.MISSING_STD_DEV` result listing every
offending observation id, before any other diagnostic or solve attempt
— see §6, step 0. **Observations are
assumed statistically independent — the weight matrix is diagonal.**
There is no modeling of correlation between observations (e.g. between
two angles read from the same instrument setup) in v1. If your
observations do have known correlations, this engine will understate
how much they reinforce or conflict with each other.

## 5. Nonlinear weighted least squares

Unknowns `x` are the `(E, N)` corrections for every point in
`Network.unknown_point_ids()`, ordered by sorted point id: every FREE
point, plus every FIXED point that has a `std_dev` set (a *constrained*
control point -- see §6b). A FIXED point with no `std_dev` contributes no
unknowns and is held exactly at its given coordinates.

Each iteration:

1. At the current coordinates, compute for every observation its
   computed value and misclosure `b_i = observed_i − computed_i`
   (wrapped per §3.4 for angular types), and the row of the Jacobian
   `A` holding the analytic partials from §3 (zero in columns for any
   point that is fixed or not involved in that observation).
2. Scale rows by `sqrt(weight_i)` to get `A_w`, `b_w`.
3. Solve the linear least-squares problem `min ||A_w·dx − b_w||²` for
   `dx` via `numpy.linalg.lstsq`, i.e. via the **SVD of `A_w`** — not by
   forming and inverting the normal matrix `AᵀWA`. Forming `AᵀWA`
   squares the matrix's condition number; solving via SVD (or
   equivalently QR) is standard practice specifically because it is
   numerically stable for poorly-conditioned networks and because the
   SVD's singular values double as a rank/datum-defect diagnostic for
   free (§7).
4. Update every free point's coordinates by `dx` and repeat.

**Convergence criterion**: the loop stops when
`max(abs(dx)) < coord_tol` (default `1e-4`, in the project's linear
unit) after a given iteration. **Maximum iterations**: default 20. If
the tolerance is not met within that many iterations, the engine
reports `AdjustmentStatus.NOT_CONVERGED` and does **not** return the
last iterate as a solution — no coordinates, statistics, or report
numbers are presented as if they were a valid adjustment.

## 6. Diagnostics (checked before trusting any solution)

Checked, in this order, every run:

0. **Missing std_dev with no project default**: before anything else,
   every active observation's effective std_dev is resolved (§4). Any
   that can't be — blank with no matching `ProjectSettings` default, or
   a non-positive resolved distance default — stops the run
   (`AdjustmentStatus.MISSING_STD_DEV`), naming every offending
   observation. This runs even before the redundancy check below,
   since degrees of freedom are meaningless if some observations can't
   even be weighted.
1. **Insufficient observations**: `degrees_of_freedom =
   n_observations − n_unknowns`. If negative, the engine stops before
   attempting a solve (`AdjustmentStatus.INSUFFICIENT_OBSERVATIONS`).
2. **Disconnected network**: a graph is built where two points are
   adjacent if they co-occur in an observation; if any free point
   cannot reach a fixed point through that graph, the engine stops
   (`AdjustmentStatus.DISCONNECTED_NETWORK`) and names the unreachable
   points. A network with zero fixed points is, by construction, fully
   disconnected under this check.
3. **Numerical rank deficiency**: after convergence, the singular
   values of the final weighted Jacobian are inspected
   (`engine/diagnostics.py::check_rank`). A rank below the number of
   unknowns means a datum defect — for example, a network connected by
   angles only, with just one fixed point, where overall rotation and
   scale are mathematically free to be anything (angles are invariant
   to rotating or uniformly scaling the whole free-point configuration
   about the fixed point). This is caught *even though* the network
   passed the redundancy and connectivity checks, because it is a
   structural property of the observation types, not of the graph.
   `AdjustmentStatus.RANK_DEFICIENT` is reported with the deficiency
   count; **the engine never invents a constraint to force a solution**.

## 6b. Constrained adjustment (control-coordinate uncertainty)

By default, a FIXED point is treated as error-free: its coordinates are
held exactly, contribute no unknowns, and no uncertainty on it feeds into
any statistic. Setting `Point.std_dev` on a fixed point (in the project's
linear unit) switches that one point to a **constrained** adjustment
instead:

* The point gets two unknowns, `(dE, dN)`, exactly like a free point --
  it is included in `Network.unknown_point_ids()` and gets its own
  columns in the Jacobian.
* Two pseudo-observation rows are added directly in
  `AdjustmentEngine._build_system` (not via `geometry.py`, since a
  self-referencing distance/azimuth would divide by zero): "this point's
  E equals its given value" and "...N equals its given value", each
  weighted by `1 / std_dev²`, with partial derivative 1 for its own
  coordinate and 0 elsewhere.
* These two rows count toward `n_observations`, `WSS`, the estimated
  variance factor, and the chi-square test exactly like any real
  observation -- a constrained point's own uncertainty genuinely feeds
  the error budget, rather than being assumed away. Each constrained
  point therefore adds +2 unknowns and +2 observations, leaving
  redundancy (degrees of freedom) for the rest of the network unchanged.
* The point's `PointResult` gets a `correction_e`/`correction_n`,
  `std_dev_e`/`std_dev_n`, and error ellipse computed exactly as for a
  free point -- `PointResult.kind` stays `FIXED` so the report/UI can
  still tell it apart from a traverse point, but a hard-fixed point is
  distinguished from a constrained one by `correction_e is None` (hard)
  vs. not `None` (constrained), not by `kind` alone.

This is the standard way a least-squares adjustment handles control that
is not perfectly known (Ghilani, *Adjustment Computations*, ch. 20-21),
and is conceptually identical to what Star\*Net does internally with its
own `fixed_linear_std_err` setting -- the difference here is that it is
an explicit, per-point, user-supplied value rather than one tiny global
default applied uniformly. Still isotropic only in v1: there is no
correlated or elliptical (direction-dependent) prior on a control point's
uncertainty, consistent with the no-observation-correlation limitation in
§4.

Setting `std_dev` on a FREE point is rejected at the model level
(`Point.__post_init__`) -- a free point's uncertainty is already fully
unconstrained; giving it a "prior" is not a supported v1 concept.

## 7. Statistics

Let `r = degrees_of_freedom = n_observations − n_unknowns` (redundancy),
`Qxx = (A_wᵀA_w)⁻¹` (the unknowns' cofactor matrix, obtained from the
converged solve's SVD as `V·S⁻²·Vᵀ`, never by a separate matrix
inversion), and `WSS` the weighted sum of squared residuals at
convergence.

* **Estimated variance factor**: `σ₀² = WSS / r`, defined only when
  `r > 0`.
* **Global chi-square consistency test**: two-sided test of
  `H₀: σ₀² == 1` (i.e. the stated observation precisions are correct),
  comparing `WSS` against the `χ²(r)` distribution at
  `alpha = 1 − chi_square_significance` (`ProjectSettings.chi_square_significance`,
  independent of `confidence_level` below — Star*Net likewise keeps a
  project's chi-square significance and confidence level as two
  separate numbers; conflating them was a bug in an earlier version of
  this engine, fixed when `ProjectSettings` was introduced). A statistic
  above the upper critical value suggests
  the data disagrees with the stated precisions by more than chance
  (blunder, or optimistic std devs); below the lower critical value
  suggests the stated std devs are pessimistic. **Only meaningful when
  `r > 0`**; reported as not-applicable otherwise.
* **Why the test failed** (report and results screen): leaving out observation `i`
  lowers the weighted sum of squares by `v_i²/qvv_i`. The report uses that
  to find which single observation, if any, would bring the statistic
  under the limit. This is exact for leveling. In 2D it only picks the
  four leading candidates, and the adjustment is re-run without each one.
  One suspect is named only when no other single removal would also pass.
* **Coordinate std devs and error ellipses**: `Cx = k · Qxx`, using the
  same rule as Star*Net. `k = 1` (the stated observation precisions are
  taken as given) unless the chi-square test fails on the **high** side,
  in which case `k = σ₀²`, i.e. std devs and ellipses are multiplied by
  the total error factor `σ₀`. They are never scaled *down*. (That
  Star*Net also leaves them alone when the test fails low is not
  confirmed from its documentation or a test case.) For each free point,
  the 2×2 `(E, N)` block of `Cx` is eigen-decomposed; the semi-axes of
  the confidence ellipse are `sqrt(χ²_{conf}(2) · eigenvalue)`, i.e.
  2.4477 × the standard ellipse at 95%. When `r == 0` the ellipse is
  labelled as not statistically tested. Before version 1.6.0 Meridian
  always scaled by `σ₀²` and used an F-distribution for ellipses.
  Leveling std devs follow the same rule.
* **Standardized residuals**: `StdRes = v_i / σ_i`, the residual over the
  observation's own a priori std dev, the same as Star*Net's `StdRes`.
  Flagged when `|StdRes| ≥` a user-configurable threshold (default 3).
  An observation that nothing else checks (`Qvv_ii ≈ 0`, where
  `Qvv = Qll − A·Qxx·Aᵀ`) shows `n/a`, because its residual is always
  about 0 however wrong it is.

  **Limitation: one blunder can flag its neighbours.** A large error is
  spread over the observations around it, so several good rows can be
  flagged with it. The "most likely cause" label below is what tells them
  apart. Before version 1.7.0 Meridian divided by the estimated `σ₀` as
  well, which kept neighbours unflagged but meant that in a small network
  a blunder of any size could go unflagged.
  **Flags are a prompt for professional judgement, never an
  automatic accept/reject rule** — they do not prove a specific
  observation is wrong, and an adjustment that passes every statistical
  check still does not independently verify that the supplied fixed
  control is actually correct.

## 8. What the engine guarantees (and what it refuses to do)

* Never presents a non-converged iterate as a solution.
* Never invents a constraint to force a rank-deficient network to solve.
* Never auto-removes, auto-downweights, or otherwise silently alters an
  observation based on its residual. Flagging is purely informational.
* Never invents a standard deviation out of thin air: a blank `std_dev`
  only ever resolves to an *explicitly configured* `ProjectSettings`
  default (§2, §4), never a hardcoded guess, and reports
  `MISSING_STD_DEV` rather than silently proceeding when no matching
  default exists. An explicit non-positive standard deviation is still
  always rejected outright, never defaulted.
* Reports every diagnostic failure (insufficient observations,
  disconnection, rank deficiency, non-convergence) with enough detail
  (which points, which deficiency count) to act on, not just a generic
  "failed".

## 9. Explicitly out of scope for v1 (do not assume these work)

* **Constrained adjustment is implemented, but isotropic-only.** A fixed
  point given a `std_dev` (see §6b) becomes adjustable with a weighted
  prior, and its uncertainty genuinely feeds the statistics. What is
  *not* implemented: a correlated or elliptical (direction-dependent)
  prior on a control point's uncertainty -- only a single scalar
  standard deviation, applied equally to E and N.
* **Correlated observations.** The weight matrix is always diagonal.
* **A unified 3D adjustment.** §10 below adds a *separate* 1D leveling
  adjustment (independent linear least squares over height differences),
  not a combined horizontal+vertical solve -- a point's horizontal and
  vertical control are adjusted independently, never simultaneously.
* Full 3D adjustment.
* GNSS vector observations with full covariance matrices.
* Instrument and target height corrections, and any distance reduction
  (slope-to-horizontal, ground-to-grid, sea-level/scale-factor
  corrections).
* Survey instrument error models (e.g. EDM scale/offset, circle
  graduation errors).

None of the above is silently approximated by something else; they are
simply not present. Do not rely on this software for them until a later
version explicitly states they are implemented and tested.

## 10. 1D differential leveling network adjustment (`engine/leveling.py`)

A second, fully independent weighted least-squares solver from
everything above -- it shares no code path with `AdjustmentEngine`
beyond reusing `diagnostics.check_rank` (generic over any ndarray) and
the statistics formulas in §7 (`stats.py`), applied to its own
1-dimensional unknowns.

* **Unknowns**: one scalar elevation per point with `elevation_kind` set
  to `free`, or to `fixed` with an `elevation_std_dev` (constrained --
  see below). A point with `elevation_kind=None` (the default) counts as
  `free` if a leveling observation uses it (`build_level_network`), and
  otherwise takes no part in this adjustment, even if it has a 2D
  horizontal `kind` and participates in `AdjustmentEngine`. At least one
  point must be `fixed`. The two control statuses
  (`kind`/`std_dev` for horizontal, `elevation_kind`/`elevation_std_dev`
  for vertical) are entirely independent of each other.
* **Observations**: `LevelObservation.value` is a **reduced** height
  difference, `elevation(to_point) − elevation(from_point)`, already
  worked up from field backsight/foresight readings -- consistent with
  how a 2D `DISTANCE` observation is already a reduced horizontal
  distance (§1), not a raw slope distance. This engine does not reduce
  raw instrument readings for you.
* **`std_dev` is optional**, exactly like `Observation.std_dev` (§2): a
  blank value falls back to `ProjectSettings.default_level_std_dev` --
  one flat value in the project's linear unit, resolved by
  `LevelAdjustmentEngine._effective_std_dev`, same fallback mechanism as
  §4's horizontal default error model, just a single number instead of a
  per-type model (a height-difference observation's precision doesn't
  scale with distance the way EDM precision does). Blank with no
  project default configured is reported as `MISSING_STD_DEV`, never
  guessed.
* **Import**: a `delta_z`-typed row in the general observations CSV
  (`engine/io_csv.py` `_split_observations_by_kind`, called from
  `merge_import`) is routed into the leveling network automatically
  instead of being rejected -- so a combined field export with
  distance/azimuth/angle and delta_z rows on the same legs imports
  through the Import screen in a single step, rather
  than having to be split by hand into the horizontal observations.csv
  and the separate `level_observations.csv` first. A routed row is
  validated against the same rules as the dedicated leveling importer
  (`merge_level_import`): both referenced points must already
  exist.
* **Exactly linear -- no iteration.** Unlike §5's nonlinear horizontal
  solve (which needs approximate starting coordinates and Gauss-Newton
  iteration because distance/angle equations are nonlinear in E/N), a
  height-difference observation is already linear in the unknown
  elevations: `value = elevation(to) − elevation(from)`. One direct
  weighted least-squares solve (`numpy.linalg.lstsq` on the normal
  equations, via the same SVD-based cofactor-matrix approach as §5/§7,
  for the same numerical-stability reasons) is sufficient; there is no
  convergence history to report.
* **Constrained benchmarks**: giving a `fixed` point an
  `elevation_std_dev` makes it adjustable with a weighted prior pulling
  it toward its given elevation, exactly mirroring §6b's constrained
  horizontal control (one pseudo-observation row, weight
  `1/elevation_std_dev²`, partial derivative 1 for its own column) --
  same formula, one dimension instead of two.
* **Connectivity vs. rank deficiency.** Unlike the 2D engine, leveling
  has no separate rank-deficiency failure mode distinct from
  disconnection: a leveling network's only datum defect is "not tied to
  any benchmark at all" (no scale/orientation degrees of freedom exist
  in 1D the way they do for an angle-only 2D network). Connectivity's
  BFS seeds only from fixed/constrained-fixed points, so a network with
  zero fixed benchmarks is reported `DISCONNECTED_NETWORK`, never
  `RANK_DEFICIENT` -- there is nothing left to check rank against once
  no free point is reachable.
* **Flags work the same way**, including §7's limitation: one blunder can
  flag the good observations around it.
