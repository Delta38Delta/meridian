# Meridian vs. Star\*Net — BCIT GEOM 4091 Assignment 10, Question 1

Source: `Question 1.lst` (Star\*NET-PRO v10.0.15.974 run), a real 7-station,
21-observation 2D traverse network with two fixed control points (P1, P2)
and five free points (1, 2, 3, 4, 5). Used here purely as an independent
benchmark to check Meridian's engine against a trusted, previously-graded
adjustment — nothing here is the assignment's own answer key being
reproduced as homework; the comparison is between two pieces of software.

> **Update (Meridian 1.6.0).** The 1.4% and 0.2–0.4 m differences reported in
> section 2 below were caused by this conversion, not by either engine: the
> distance std devs were taken from the listing, which prints them to only 4
> decimals. With the unrounded values (3 mm and 2 ppm, propagated) Meridian
> gives a weighted sum of squares of 70,057,477 against Star\*Net's 70,057,480,
> and every coordinate agrees within 0.1 mm.
>
> Meridian 1.6.0 also changed how it reports precision, to follow Star\*Net:
> std devs and ellipses are scaled by the total error factor only when the
> chi-square test fails high. The saved `meridian_report*.txt` files here
> predate that, as do the std devs and ellipses quoted in sections 4 and 5.
>
> Meridian 1.7.0 changed the standardized residual to match Star\*Net's
> `StdRes`. Star\*Net flags all 21 observations here, and so does Meridian
> now; `dist_L26` is the one it names as the most likely cause. The residual
> figures and flags below are from the older method.
>
> This network and three more (another 2D traverse and two leveling networks)
> are now compared with Star\*Net's listings automatically in
> [`tests/test_starnet_comparison.py`](../../tests/test_starnet_comparison.py).

## 1. How the data was converted

- **Fixed points**: P1 (10000.0000 N, 10000.0000 E), P2 (9959.1570 N,
  9359.9200 E), taken directly from the .lst.
- **Free points' starting coordinates**: *not* copied from Star\*Net's
  adjusted output. Computed independently by forward-traversing the
  unadjusted bearings/distances listed in the .lst's "Traverse Closures of
  Unadjusted Observations" section (P1→1→2→4→5→P2), plus one angle+distance
  shot for point 3. This keeps the test honest — Meridian has to converge
  from its own approximate geometry, not from the answer.
- **Angle convention**: Star\*Net's input order is "At-From-To" (At =
  station, From = backsight, To = foresight). Meridian's `angle`
  observation uses `from_point` = station, `to_point` = backsight,
  `at_point` = foresight (confirmed against `docs/ENGINE.md` §2). So
  `Meridian.from_point = StarNet.At`, `to_point = StarNet.From`, `at_point
  = StarNet.To`.
- **Standard deviations**: used the already-combined per-observation
  `StdErr` column straight from the .lst (it already folds in the EDM
  constant+ppm terms), not the raw instrument constant/ppm separately.
- Full converted inputs: [`points.csv`](points.csv), [`observations.csv`](observations.csv).
  Observation IDs are tagged with the originating `.dat` file line number
  (`L16`, `L17`, …) so every row traces back to the Star\*Net `File:Line`
  column in the .lst.

## 2. Run 1 — full 21-observation network, as measured

| | Star\*Net | Meridian |
|---|---|---|
| Converged | yes | yes, 5 iterations |
| Redundancy (dof) | 11 | 11 |
| Weighted sum of squares | 70,057,479.5 | 71,036,956.2 (**1.4% apart**) |
| Estimated variance factor | 6,368,861.8 | 6,457,905.1 |
| Chi-square @ 5% | **FAILED** (bounds 0.589–1.412, scaled) | **FAILED** (bounds 3.82–21.92, raw WSS) |
| Adjusted coords (point 1) | N 10112.662, E 10332.538 | N 10112.510, E 10332.577 |
| Adjusted coords (point 3) | N 10641.771, E 9943.777 | N 10641.448, E 9943.971 |

Coordinates agree to ~0.2–0.4 m, not millimetres — expected, since this
network is being pulled wildly out of shape by a ~20–35 m blunder, so tiny
differences in exact weighting/rounding get amplified. Agreement on WSS
(1.4%) and the chi-square verdict (both FAILED) is the meaningful check
here, not coordinate agreement to the mm.

**Important formula difference spotted along the way:** Star\*Net's
per-observation `StdRes` column in this report is just
`|residual| / (a-priori StdErr)` — e.g. the worst one, 6442.7, is
`20.9304 / 0.0032`. It is *not* rescaled by the network's own estimated
variance factor. Since the whole network's claimed mm/arcsec precision is
wildly optimistic here, that makes almost every observation's `StdRes`
look enormous (hundreds to thousands). Meridian's `std.resid` is
internally studentized — it divides by the *estimated* (post-fit)
variance factor, which is the standard "does this one observation look
unusually bad relative to the network's own apparent noise floor" test
(and matches what `docs/ENGINE.md` §7 documents). That's why Meridian's
worst value here is a sane **-3.32**, not 6442.7 — different, both valid,
answering slightly different questions. Don't directly compare the two
`StdRes`/`std.resid` number scales to each other.

## 3. The blunder

Two distance observations were entered for the same line, 3→P1:
`658.6290 m` (line 24) and `623.2990 m` (line 26). Both tools' statistics
agreed the network was inconsistent. Checking the assignment's own later
dataset for parts (f)–(g), `Question_1 f-g.dat`, confirms which one was
real:

```
#Distances:
#3-P1 = 658.629
```

**658.629 is kept; 623.299 is dropped.** Meridian's own standardized-residual
flag picked out exactly that observation — `dist_L26` (623.299), -3.32σ,
the only row exceeding the ±3.0 flag threshold — entirely on its own, with
no hint from the answer key.

## 4. Run 2 — same network, confirmed blunder disabled

Used Meridian's enable/disable ("Use") toggle to exclude `dist_L26`
without deleting it, re-ran the same 7-point network (now 20 observations,
dof=10):

| | Result |
|---|---|
| Converged | yes, 2 iterations |
| Weighted sum of squares | 3.299 |
| Chi-square @ 5% | **PASSED** (bounds 3.247–20.483) |
| Worst standardized residual | 2.69σ (none flagged) |
| Coordinate std. deviations | mm-level (e.g. point 1: ±1.3mm E / ±2.0mm N) |

Full reports: [`meridian_report.txt`](meridian_report.txt) (with blunder) and
[`meridian_report_blunder_removed.txt`](meridian_report_blunder_removed.txt) (without).

## 5. Run 3 — constrained adjustment (new feature), on the clean network

Meridian gained a constrained-adjustment feature after this validation was
first written: a fixed point can be given a control standard deviation
instead of being held exactly, becoming adjustable with a weighted prior.
This dataset has no Star\*Net ground truth for that (the assignment's own
`.snproj` holds P1/P2 via a near-zero `fixed_linear_std_err`, i.e.
effectively exact, same as this project's default) — so this run is a
feature demonstration on real data, not a tool-vs-tool comparison.

Took the clean (blunder-disabled) network from Run 2 and gave **both P1
and P2 a hypothetical control std dev of 0.005 m (5 mm)** — a plausible
published-monument uncertainty, picked for illustration, not given by the
assignment:

| | Hard-fixed (Run 2) | Constrained (±5mm) |
|---|---|---|
| Unknowns | 10 | 14 (+4: P1, P2 each get E, N) |
| Observations | 20 | 24 (+4: one E/N pseudo-row per constrained point) |
| Degrees of freedom | 10 | 10 (unchanged — +4/+4 cancels) |
| Weighted sum of squares | 3.299 | 3.299 (effectively unchanged) |
| Chi-square @ 5% | PASSED | PASSED (bounds 3.247–20.483) |
| P1 / P2 correction | n/a (held exact) | ~0.0000 m (both) |
| P1 / P2 std dev | n/a (no uncertainty modeled) | ±2.7–2.9 mm (both) |
| P1 / P2 error ellipse | none | semi-major 8.2mm, semi-minor 7.8mm |

P1 and P2 barely move (sub-tenth-of-a-mm correction) because the real
observations are already consistent with the given control to well within
the 5mm prior — exactly the expected behavior when control uncertainty is
loose relative to the data: the adjustment trusts the data, control stays
put, but now correctly reports that control's own uncertainty (±2.7–2.9mm)
instead of claiming it is known to zero. Full report:
[`meridian_report_constrained.txt`](meridian_report_constrained.txt);
input: [`points_constrained.csv`](points_constrained.csv).

## 6. Conclusion

On a real, independently-adjusted network (not synthetic/noise-free test
data), Meridian:

1. Converged to coordinates matching Star\*Net within a few tenths of a
   metre on a badly blunder-distorted network, and matched Star\*Net's
   weighted-sum-of-squares to within 1.4%.
2. Correctly failed the chi-square test on the same data Star\*Net failed
   it on.
3. Independently flagged the exact observation that was the deliberate
   blunder, without being told which one it was.
4. After disabling that one observation (new feature), converged cleanly,
   passed chi-square, and produced millimetre-level coordinate precision —
   behaving exactly as expected once given good data.
5. With constrained adjustment (new feature) applied to P1/P2 on the clean
   network, reproduced the same fit (WSS, chi-square) while correctly
   reporting control-point uncertainty that was previously left unmodeled.

This is the first validation of Meridian against a trusted external tool
on real data, not synthetic test cases. It is **not** a full certification
— one network, one failure mode (a single gross distance blunder) — but it
is a genuine, positive data point for the "has this been checked against
anything?" question.
