# Meridian vs. Star\*Net: BCIT GEOM 4091 Assignment 10, Question 1

A real 2D traverse network: 21 observations, two fixed control points
(P1, P2) and five free points (1 to 5). The reference is a Star\*Net-PRO
10.0.15.974 listing of the same data. The results below are from Meridian 1.7.3.

This network and three more (another 2D traverse and two leveling networks)
are compared with Star\*Net's listings every time the tests run, in
[`tests/test_starnet_comparison.py`](../../tests/test_starnet_comparison.py).

## 1. How the data was converted

- **Fixed points:** P1 (10000.0000 N, 10000.0000 E) and P2 (9959.1570 N,
  9359.9200 E), from the listing.
- **Starting coordinates for the free points:** worked out by running the
  unadjusted bearings and distances forward from P1, not copied from
  Star\*Net's adjusted output. Meridian has to get to the answer on its own.
- **Angles:** Star\*Net's At-From-To is `from_point`, `to_point`, `at_point`
  in Meridian's files (station, backsight, foresight). The app's own angle
  table uses Star\*Net's At / From / To headings.
- **Std devs:** 3 arcsec for angles. For distances, 3 mm and 2 ppm,
  propagated. These are not rounded: the listing prints them to only 4
  decimals, and using those rounded values changes the weighted sum of
  squares by 1.4%.
- **Observation ids** carry the line number of the original data file (`L16`,
  `L17`, ...), so each row can be traced to the Star\*Net listing.

Inputs: [`points.csv`](points.csv), [`observations.csv`](observations.csv).

## 2. Run 1: all 21 observations, as measured

| | Star\*Net | Meridian |
|---|---|---|
| Degrees of freedom | 11 | 11 |
| Weighted sum of squares | 70,057,479.5 | 70,057,476.8 |
| Chi-square at 5% | FAILED | FAILED HIGH |
| Point 1 | N 10112.6620, E 10332.5382 | N 10112.6620, E 10332.5382 |
| Point 3 | N 10641.7713, E 9943.7769 | N 10641.7713, E 9943.7769 |
| Point 1 std dev (N, E) | 8.4903, 5.6276 m | 8.4903, 5.6276 m |
| Largest `StdRes` | 6442.7 | 6442.7 |

All five free points agree within 0.1 mm. The remaining difference in the
weighted sum of squares comes from where the iterations stop (a coordinate
tolerance of 0.0001 m).

The std devs are metres, not millimetres, because both programs scale them
up by the total error factor when chi-square fails high. That is a sign of
bad data, not a precision to use.

Full report: [`meridian_report.txt`](meridian_report.txt).

## 3. The blunder

The line 3 to P1 was entered with two different distances: 658.6290 m
(line 24) and 623.2990 m (line 26). The assignment's later data for parts (f)
and (g) keeps 658.629, so 623.299 is the bad one.

The blunder is so large that it spreads through the whole network, and both
programs flag all 21 observations. Meridian also names the one most likely to
be the cause, and it picks `dist_L26`, the 623.299 m distance:

```
Most likely cause: dist_L26 (residual -20.93036 m).
Without dist_L26 the statistic would be about 3.28, under the limit of 20.48.
No other single observation explains the failure.
```

## 4. Run 2: the blunder left out

`dist_L26` was unticked, not deleted, and the network run again. There is no
Star\*Net listing for this version, so this is a check that Meridian behaves
sensibly, not a comparison.

| | Meridian |
|---|---|
| Degrees of freedom | 10 |
| Weighted sum of squares | 3.275 |
| Chi-square at 5% | PASSED (limits 3.247 to 20.483) |
| Largest `StdRes` | 0.74, nothing flagged |
| Point 1 std dev (N, E) | 3.4 mm, 2.3 mm |

Full report: [`meridian_report_blunder_removed.txt`](meridian_report_blunder_removed.txt).

## 5. Run 3: control points allowed to move

The same data as run 2, with P1 and P2 each given a 5 mm control std dev
instead of being held exactly. The 5 mm is a made-up value to show the
feature, and there is no Star\*Net listing for it either.

| | Held exactly (run 2) | 5 mm control std dev |
|---|---|---|
| Unknowns | 10 | 14 |
| Degrees of freedom | 10 | 10 |
| Weighted sum of squares | 3.275 | 3.275 |
| Chi-square at 5% | PASSED | PASSED |
| P1 correction | none | under 0.1 mm |
| P1 std dev (N, E) | none | 5.0 mm, 4.8 mm |
| Point 1 std dev (N, E) | 3.4 mm, 2.3 mm | 8.7 mm, 5.3 mm |

The control stays put because the measurements already agree with it, and its
uncertainty now carries through to the other points.

Full report: [`meridian_report_constrained.txt`](meridian_report_constrained.txt).
Input: [`points_constrained.csv`](points_constrained.csv).

## 6. What this does and doesn't show

With the same inputs, Meridian reproduces Star\*Net's coordinates, std devs,
error ellipses, `StdRes` values and chi-square verdict on this network, and it
names the blunder without being told which one it is.

It is one network with one large distance blunder. Together with the other
three it is good evidence, not a certification.
