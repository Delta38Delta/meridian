# Meridian user manual

Written for version 1.7.6.3. To install and start Meridian, see
[Setup in the README](../README.md#setup).

Meridian does two separate least-squares adjustments:

- **2D network:** Northing and Easting, from distances, angles and azimuths.
- **Leveling:** elevations, from height differences.

It is a personal project that is still being tested. Check its results
independently before you rely on them.

**Contents**

1. [Before you start](#1-before-you-start)
2. [Try it in five minutes](#2-try-it-in-five-minutes)
3. [Settings](#3-settings)
4. [Import](#4-import)
5. [2D network](#5-2d-network)
6. [Leveling](#6-leveling)
7. [Reading the results](#7-reading-the-results)
8. [Finding a bad observation](#8-finding-a-bad-observation)
9. [Saving and reports](#9-saving-and-reports)
10. [When something goes wrong](#10-when-something-goes-wrong)
11. [What Meridian does not do](#11-what-meridian-does-not-do)

## 1. Before you start

**Save your project.** Click **Save** at the top right, and Meridian keeps your settings,
points and observations in a `.meridian` file you can open again later. It does not save by
itself. See [Saving and reports](#9-saving-and-reports).

You need:

- **For a 2D network:** at least two control points, or one control point and an
  azimuth, with a distance somewhere in the network to give it scale. Every other
  point needs a rough Northing and Easting to start from.
- **For leveling:** at least one benchmark with a known elevation. The other points
  need nothing but a name.
- **For both:** a std dev for every observation, either on its row or as a default
  in Settings.
- **More observations than you strictly need.** The extra ones are what let Meridian
  check your work. With none to spare, it cannot tell you if something is wrong.

Reduce your field data first. Distances must be horizontal, and height differences
must already be worked up from the rod readings.

## 2. Try it in five minutes

The sample project is a small 2D network with one deliberate mistake in it.

1. On **Settings**, click **Continue**.
2. On **Import**, click **Load sample project**. It says "Added 5 points and 18 2D
   observations."
3. Click **Continue** to go to **2D network**.
4. Click **Run adjustment**. The chi-square test says **FAILED HIGH**, and *Why the test
   failed* names `d_DA_blunder`.
5. In the distance table, untick **Use** on `d_DA_blunder`.
6. Click **Run adjustment** again. The test now says **PASSED**.
7. Click **View full report** to read or print it.

That is the whole process: import, run, check, fix, run again.

## 3. Settings

![Settings screen](images/settings.png)

Set these first. They apply to both adjustments.

| Setting | What it does |
|---|---|
| Project name | Printed at the top of the reports. |
| Linear unit | Meters, feet or US survey feet, for everything you type, import and print. |
| Angular display | DDD-MM-SS or decimal degrees. You can type either one at any time. Below 100 degrees, two digits are enough: `90-00-00`. |
| Confidence level | The size of the error ellipses. |
| Chi-square significance | The range that counts as a pass. 95% is usual, 90% is stricter and 99% is more forgiving. |
| Coordinate tolerance | The 2D adjustment stops when no coordinate moves by more than this. This number does not convert when you change the linear unit. |
| Max iterations | How many tries it gets before it gives up. |
| Flag threshold | Flags an observation when its residual is this many std devs or more. |

**Changing the linear unit converts the numbers already in your tables.** If they were
already in the new unit, click **My numbers were already in … — don't convert**.

### Default std devs

A row with a blank std dev uses these. A std dev typed on a row always wins.

| Setting | Used for |
|---|---|
| Distance constant and PPM | Distances: constant + PPM × distance. |
| Angle, Azimuth | One value in arcsec for every angle or azimuth. |
| Leveling | One value for every height difference. |
| Direction std dev | Replaces the Angle and Azimuth values. Angles get this × √2, because an angle is the difference of two directions. |
| Centering/setup error | Adds the effect of not being exactly over the point, which matters most on short sights. It works on angles and azimuths only when Direction std dev is set. |

Direction std dev is for a **single face**. The spec sheet figure (ISO 17123-3) is usually
for both faces, so **multiply** it by √2 (1.414) before you enter it.

## 4. Import

![Import screen](images/import.png)

Bring in one Excel workbook, or CSV files. You can also skip this and type straight into
the tables.

1. Click **Get blank Excel template** and save it.
2. Fill in the **Points** and **Observations** sheets. The **How to** sheet has examples.
3. Choose the file under **Excel workbook** and click **Import**.

Importing adds to what you already have. **Clear network** empties everything.

### Points

| Column | What to enter |
|---|---|
| `id` | The point name. |
| `northing`, `easting` | Known values for control, rough ones for the rest. Leave both blank for a leveling-only point. |
| `elevation` | Needed only on a benchmark. |
| `description` | Optional. |
| `kind` | `fixed` for control. `free` or blank for points to be adjusted. |
| `std_dev` | Control only. Blank holds the point exactly. A value lets it move a little. |
| `elevation_kind` | `fixed` for a benchmark. Leave the others blank. |
| `elevation_std_dev` | Benchmarks only. Works like `std_dev`. |

### Observations

| Column | What to enter |
|---|---|
| `id` | A name for the observation. |
| `obs_type` | `distance`, `angle`, `azimuth`, or `delta_z` for leveling. |
| `from_point`, `to_point` | The two ends. Angles are different: see below. |
| `at_point` | Angles only. |
| `value` | Angles and azimuths as DDD-MM-SS or decimal degrees. For leveling, elevation of To minus elevation of From. |
| `std_dev` | Blank uses the default from Settings. Arcsec for angles and azimuths. |
| `std_dev_unit` | Angles and azimuths only. Blank or `sec` for arcsec, or `deg`. |
| `note` | Optional. |
| `enabled` | `false` brings the row in unticked. |

> **Watch the angle columns.** Import files use different names from the screen:
>
> | | On screen | In a file |
> |---|---|---|
> | Instrument station | **At** | `from_point` |
> | Backsight | **From** | `to_point` |
> | Foresight | **To** | `at_point` |
>
> After importing, check one angle in the table against your field book.

### Importing a traverse

For a plain traverse, open **Import a traverse, one row per station**. You enter one row
for each setup, and Meridian works out the points, observations and rough coordinates.
**Check closure** shows the raw misclosure and precision ratio before any adjustment.

## 5. 2D network

![Observation tables](images/observations.png)

### Points

- **Kind = fixed** is control. Leave **Ctrl Std Dev** blank to hold it exactly.
- **Kind = free** is a point to be adjusted. Its coordinates only need to be roughly right.

### Observations

Each type has its own table:

| Table | Columns |
|---|---|
| Angle | **At** (instrument), **From** (backsight), **To** (foresight). Always clockwise from the backsight. |
| Distance | **From**, **To**. Horizontal distance. |
| Azimuth | **From**, **To**. Clockwise from north, 0 to 360 degrees. Not a quadrant bearing. |

**Fill in every new row.** A row you add starts at zero, and Meridian does not warn you if
you leave it that way. It treats the zero as a real measurement.

### Working in the tables

These work in every table, including leveling:

- **Use:** untick to leave a row out without deleting it.
- **Dots at the left:** drag to move a row. The order never affects the results.
- **Lock at the right:** stops a row being changed or deleted. It is still used in the
  adjustment. The lock in the heading does the whole table.
- **× at the right:** deletes the row.

### The plot

![Network plot](images/network-plot.png)

- Squares are fixed points and circles are free points.
- Arrows on lines run From → To. Curved arrows run from the backsight to the foresight.
- Red ellipses show the uncertainty of each point. They are enlarged so you can see them.
- Scroll to zoom and drag to pan. **Reset view** puts it back.

The arrows follow the point names, not the values. A wrong angle still draws a normal
arrow.

## 6. Leveling

![Leveling screen](images/leveling.png)

1. Under **Points**, enter the benchmark's **Elevation** and set its **Elev. Kind** to
   **fixed**. Leave the others blank.
2. Under **Leveling observations**, add one row for each run. **ΔElev** is the elevation of
   To minus the elevation of From, so it is negative when the ground falls.
3. Click **Run leveling adjustment**.

### Example to try

Benchmark BM1 is 250.000 m. Every std dev is 0.003 m.

| ID | From | To | ΔElev (m) |
|---|---|---|---|
| L1 | BM1 | TP1 | 1.482 |
| L2 | TP1 | TP2 | 2.107 |
| L3 | TP2 | TP3 | -0.866 |
| L4 | TP3 | BM1 | -2.721 |
| L5 | TP1 | TP3 | 1.243 |

You should get **PASSED** and these elevations:

| Point | Elevation (m) | Std dev (m) |
|---|---|---|
| TP1 | 251.4808 | 0.0024 |
| TP2 | 253.5880 | 0.0030 |
| TP3 | 252.7223 | 0.0024 |

![Leveling plot](images/leveling-plot.png)

The plot uses real positions when every leveled point has its own Northing and Easting.
Otherwise it is a diagram and the positions mean nothing.

**Points are shared.** The 2D network and Leveling screens show the same list of points, so
deleting one removes it from both. Meridian asks first if the other screen uses it.

## 7. Reading the results

![Results](images/results.png)

### The chi-square test

This asks whether the residuals are about the size your std devs say they should be.

| Result | Meaning | What to do |
|---|---|---|
| **PASSED** | They agree. | Check the residuals and carry on. |
| **FAILED HIGH** | The observations disagree by more than their std devs allow. | Look for a mistake first. If there isn't one, your std devs may be too small. |
| **FAILED LOW** | The observations agree better than expected. | Not a sign of a mistake. Your std devs are probably too large. |

A pass does not prove the work is right. It cannot see a wrong control coordinate, or a
mistake in an observation that nothing else checks.

### The numbers

| Item | Meaning |
|---|---|
| Degrees of freedom | How many spare observations you have. At zero, nothing is checked. |
| Residual | Observed minus computed. |
| StdRes | Residual ÷ std dev. Large values, plus or minus, deserve a look. |
| n/a under StdRes | The row is unticked, or nothing else checks it. |
| Std E, Std N, Std dev | The uncertainty of the adjusted point. Scaled up only when the test fails high. |
| Semi-major, Semi-minor, Ellipse az | The error ellipse at your confidence level, and the direction of its long axis. |

These follow standard industry practice. The [README](../README.md#has-it-been-checked-against-anything)
says how Meridian's results have been checked.

## 8. Finding a bad observation

1. Read **Why the test failed**. If one observation explains the failure, it is named there
   and marked **MOST LIKELY CAUSE**.
2. Start with that one, not with every flag. One big mistake can push good observations
   over the limit too.
3. Check it against the field book: a wrong point name, swapped digits, a slope distance, or
   From and To the wrong way round.
4. Correct it if you can. If not, untick **Use** and run again.
5. Put the reason in **Note**, so there is a record of it.

If no single observation is named, look for two mistakes, a wrong control value, or std devs
that are too small. Do not keep unticking rows until the test passes.

## 9. Saving and reports

### Saving your project

The buttons at the top right work on every screen. The open project's name is beside
them, with "unsaved changes" when there is something to save.

| Button | What it does |
|---|---|
| New | Starts an empty project with the standard settings. |
| Open | Opens a `.meridian` project file. |
| Save | Saves to the open file, or asks for a name the first time. |
| Save As | Saves a copy under a new name and carries on in that one. |

On a Mac, Cmd-S, Shift-Cmd-S and Cmd-O also work, and Cmd-N does in the Mac app.

- **What is saved:** the settings, points, 2D and leveling observations, notes, unticked
  rows, locks and row order.
- **Results are not saved.** Run the adjustment again after opening a project. The same
  data gives the same answer. To keep a set of results, save the report.
- **Unsaved changes:** Meridian asks before you lose them by quitting, starting a new
  project, opening another one or loading the sample. It does not save by itself.
- **Sharing:** anyone with Meridian 1.7.6.3 or later can open your file.
- **In a web browser**, Save downloads the file to your Downloads folder each time, so an
  older copy may be left there beside the new one.

### Reports

| Button | What you get |
|---|---|
| **View full report** | Settings, input, results, residuals and tests. There is one for each adjustment. |
| **View adjusted coordinates** | The adjusted points, for a CSV file. 2D only. |

Each opens in its own window with two buttons: **Print / Save as PDF** and **Save as**.

If you change your data, **run the adjustment again before you open a report**. The results
and report on screen stay as they were until you do.

## 10. When something goes wrong

| Message | What to do |
|---|---|
| **Insufficient observations** | There are more unknowns than observations. Add observations, or tick rows you left out. |
| **References unknown point id** | The point is misspelled or missing from the Points table, or it has no Northing and Easting on the 2D network screen. |
| **Network is disconnected** | The points it names are not tied to control or a benchmark. Add an observation that connects them. |
| **Did not converge** | Usually a value left at zero, a wrong angle, or rough coordinates that are far off. |
| **Normal system is rank-deficient** | The control does not hold the network in place. Add a second control point or an azimuth. |
| **No std_dev given** | Enter a std dev on the row, or a default in Settings. |
| **No benchmark** | On the Leveling screen, set Elev. Kind to fixed on at least one point. |
| **Import failed** | Each line says which row to fix. Nothing is imported until they are all fixed. |
| **This isn't a Meridian project file, or it is damaged** | Open only reads `.meridian` files. Use the Import screen for Excel and CSV. |
| **This project was saved by a newer version of Meridian** | Update Meridian, then open it again. |

**An angle turned into a date in Excel.** Excel can read `10-12-30` as a date. Format the
column as Text and type it again. The template is already set up this way.

**The results look old.** They stay on screen until you run again. The exception is Settings: if you
change one, Meridian runs again for you when you leave that screen.

## 11. What Meridian does not do

- Combined 3D adjustment
- GNSS vectors
- Instrument and target heights
- Slope, sea level, grid or scale factor reductions
- Direction sets and quadrant bearings
- Correlated observations

For the formulas and the full list of limits, see [ENGINE.md](ENGINE.md).
