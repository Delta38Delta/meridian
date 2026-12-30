// Meridian frontend -- vanilla JS, no build step. Talks to the FastAPI
// backend under /api/*. State lives in `state`; every mutation goes
// through the render* functions so the DOM never drifts from the data.

// Single source of truth for the version shown in both the page <title>
// and the topbar's "#appVersion" span below -- no templating/build step
// here, so bump this AND desktop/meridian.spec's two "1.6.0" strings
// together on every release (see "Build the Mac app" in README.md).
const MERIDIAN_VERSION = "1.6.0";
document.title = `Meridian v${MERIDIAN_VERSION} \u2014 Survey Network Adjustment`;
document.getElementById("appVersion").textContent = `v${MERIDIAN_VERSION}`;

const state = {
  points: [],        // { id, easting, northing, kind, description, std_dev, elevation, elevation_kind, elevation_std_dev }
                     // std_dev: only meaningful when kind="fixed" -- null/absent means
                     // held exactly; a positive number makes it a constrained control point.
                     // elevation: required if elevation_kind="fixed"; otherwise just stored for reference.
                     // elevation_kind/elevation_std_dev: VERTICAL control, for the separate leveling
                     // adjustment below -- independent of kind/std_dev (horizontal).
  observations: [],  // { id, obs_type, from_point, to_point, at_point, value, std_dev, std_dev_unit, note }
  levelObservations: [], // { id, from_point, to_point, value, std_dev, note, enabled } -- see engine/leveling.py
  lastResult: null,
  lastReport: "",
  lastLevelResult: null,
  lastLevelReport: "",
};

const $ = (id) => document.getElementById(id);

// ---------------------------------------------------------------------
// Project settings (start page) -- set once, sent with every adjustment
// run (2D and leveling). The inputs stay in the DOM across show/hide
// (see showStartPage/showMainApp below), so there is no separate copy of
// this in `state` to keep in sync -- it's read straight from the DOM.
// ---------------------------------------------------------------------

function blankToNull(value) {
  return value === "" || value === null || value === undefined ? null : Number(value);
}

function buildOptionsPayload() {
  return {
    coord_tol: Number($("projCoordTol").value),
    max_iterations: parseInt($("projMaxIter").value, 10),
    confidence_level: Number($("projConfidence").value),
    chi_square_significance: Number($("projChiSquare").value),
    standardized_residual_flag_threshold: Number($("optFlagThreshold").value),
  };
}

function buildProjectPayload() {
  return {
    name: $("projName").value.trim(),
    linear_unit: $("projLinearUnit").value,
    angular_display_unit: $("projAngularUnit").value,
    default_distance_std_dev_constant: blankToNull($("projDistConstant").value),
    default_distance_std_dev_ppm: blankToNull($("projDistPpm").value),
    default_angle_std_dev_arcsec: blankToNull($("projAngleArcsec").value),
    default_azimuth_std_dev_arcsec: blankToNull($("projAzimuthArcsec").value),
    default_level_std_dev: blankToNull($("projLevelStdDev").value),
    instrument_direction_std_dev_arcsec: blankToNull($("projDirectionArcsec").value),
    instrument_centering_std_dev: blankToNull($("projCenteringStdDev").value),
  };
}

function showMainApp() {
  $("startPageWrap").hidden = true;
  $("mainApp").hidden = false;
  $("editProjectBtn").hidden = false;
  unitSwitch = null;
  $("unitNotice").hidden = true;
  renderUnitLabels();
  renderPointsTable();
  renderObsTables();
  renderLevelObsTable();
  rerunIfSettingsChanged();
}

// Results and reports on screen must never disagree with the settings: if
// any setting changed since the last run, run again instead of leaving
// numbers in the old unit (or confidence level) behind.
function rerunIfSettingsChanged() {
  const now = JSON.stringify(allSettings());
  if (state.lastResult && state.lastRunSettings !== now) {
    state.lastResult = null;
    state.lastReport = "";
    $("resultsPanel").hidden = true;
    runAdjustment();
  }
  if (state.lastLevelResult && state.lastLevelRunSettings !== now) {
    state.lastLevelResult = null;
    state.lastLevelReport = "";
    $("levelResultsPanel").hidden = true;
    runLevelAdjustment();
  }
  renderPlot();
}

function allSettings() {
  return { options: buildOptionsPayload(), project: buildProjectPayload() };
}

// ---------------------------------------------------------------------
// Linear unit -- one setting for every coordinate, distance and height.
// Switching it converts what is already entered, so the measurements stay
// the same. The engine itself never converts (see engine/project.py).
// ---------------------------------------------------------------------

const METERS_PER = { m: 1, ft: 0.3048, usft: 1200 / 3937 };
const LINEAR_UNIT_NAME = { m: "meters", ft: "feet", usft: "US survey feet" };
const LINEAR_SETTING_IDS = ["projDistConstant", "projCenteringStdDev", "projLevelStdDev"];

function linearUnit() {
  return $("projLinearUnit").value;
}

function convertLength(value, from, to) {
  if (value == null || value === "" || from === to) return value;
  return Number((Number(value) * METERS_PER[from] / METERS_PER[to]).toPrecision(15));
}

function convertFields(obj, fields, from, to) {
  const out = { ...obj };
  fields.forEach((f) => { out[f] = convertLength(obj[f], from, to); });
  return out;
}

const convertPoint = (p, from, to) =>
  convertFields(p, ["easting", "northing", "elevation", "std_dev", "elevation_std_dev"], from, to);
const convertObs = (o, from, to) =>
  o.obs_type === "distance" ? convertFields(o, ["value", "std_dev"], from, to) : { ...o };
const convertLevelObs = (o, from, to) => convertFields(o, ["value", "std_dev"], from, to);

// Rounded for the input box only; the full value stays in `state`.
function showNum(v) {
  if (v == null || v === "") return "";
  return String(Number(Math.abs(v) < 1e-3 ? Number(v).toPrecision(6) : Number(v).toFixed(6)));
}

let currentLinearUnit = linearUnit();
let unitSwitch = null; // { unit, points, observations, levelObservations } as they were before switching

function convertLinearSettings(from, to) {
  LINEAR_SETTING_IDS.forEach((id) => {
    if ($(id).value !== "") $(id).value = showNum(convertLength($(id).value, from, to));
  });
}

function setLinearUnit(to) {
  const from = currentLinearUnit;
  currentLinearUnit = to;
  // Always convert from the original numbers, so trying several units in a
  // row and coming back leaves them exactly as they were.
  unitSwitch = unitSwitch || {
    unit: from, points: state.points, observations: state.observations, levelObservations: state.levelObservations,
  };
  state.points = unitSwitch.points.map((p) => convertPoint(p, unitSwitch.unit, to));
  state.observations = unitSwitch.observations.map((o) => convertObs(o, unitSwitch.unit, to));
  state.levelObservations = unitSwitch.levelObservations.map((o) => convertLevelObs(o, unitSwitch.unit, to));
  convertLinearSettings(from, to);
  $("traverseClosureResult").innerHTML = "";
  renderUnitLabels();

  const hasData = state.points.length + state.observations.length + state.levelObservations.length > 0;
  $("unitNotice").hidden = !hasData || to === unitSwitch.unit;
  $("unitNoticeText").textContent =
    `Converted every coordinate, distance and height from ${LINEAR_UNIT_NAME[unitSwitch.unit]} to ${LINEAR_UNIT_NAME[to]}.`;
  $("unitRelabelBtn").textContent = `My numbers were already in ${LINEAR_UNIT_NAME[to]} \u2014 don't convert`;
}

function relabelLinearUnit() {
  convertLinearSettings(currentLinearUnit, unitSwitch.unit);
  state.points = unitSwitch.points;
  state.observations = unitSwitch.observations;
  state.levelObservations = unitSwitch.levelObservations;
  unitSwitch = null;
  $("unitNotice").hidden = true;
}

function renderUnitLabels() {
  document.querySelectorAll(".linear-unit").forEach((el) => { el.textContent = linearUnit(); });
  document.querySelectorAll(".linear-unit-name").forEach((el) => { el.textContent = LINEAR_UNIT_NAME[linearUnit()]; });
  document.querySelectorAll(".angular-unit").forEach((el) => { el.textContent = obsAngleFieldIsDms() ? "DDD-MM-SS" : "deg"; });
}

$("projLinearUnit").addEventListener("change", (e) => setLinearUnit(e.target.value));
$("projAngularUnit").addEventListener("change", renderUnitLabels);
$("unitRelabelBtn").addEventListener("click", relabelLinearUnit);
renderUnitLabels();

function showStartPage() {
  $("mainApp").hidden = true;
  $("startPageWrap").hidden = false;
}

$("startContinueBtn").addEventListener("click", showMainApp);
$("editProjectBtn").addEventListener("click", showStartPage);
$("runPanelEditProjectLink").addEventListener("click", showStartPage);

// ---------------------------------------------------------------------
// CSV import
// ---------------------------------------------------------------------

function readFileAsText(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = reject;
    reader.readAsText(file);
  });
}

async function mergeImportCsv(pointsCsv, observationsCsv, sourceUnit = linearUnit()) {
  const resp = await fetch("/api/network/import", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      existing_points: existingPointsPayload(),
      existing_observations: existingObservationsPayload(),
      existing_level_observations: existingLevelObservationsPayload(),
      points_csv: pointsCsv,
      observations_csv: observationsCsv,
    }),
  });
  const body = await resp.json();
  if (!resp.ok) {
    const errors = (body.detail && body.detail.errors) || [String(body)];
    showImportErrors(errors);
    return false;
  }
  const to = linearUnit();
  body.new_points.forEach((p) => state.points.push(convertPoint(p, sourceUnit, to)));
  body.new_observations.forEach((o) => state.observations.push(convertObs(withArcsecStdDev(o), sourceUnit, to)));
  body.new_level_observations.forEach((o) => state.levelObservations.push(convertLevelObs(o, sourceUnit, to)));
  showImportErrors([]);
  renderPointsTable();
  renderObsTables();
  renderLevelObsTable();
  renderPlot();
  return true;
}

function showImportErrors(errors) {
  $("importErrors").textContent = errors.length ? "Import failed:\n" + errors.map((e) => "  - " + e).join("\n") : "";
}

$("importBtn").addEventListener("click", async () => {
  const pf = $("pointsFile").files[0];
  const of = $("obsFile").files[0];
  if (!pf && !of) {
    showImportErrors(["Select a points CSV, an observations CSV, or both before importing."]);
    return;
  }
  const pointsCsv = pf ? await readFileAsText(pf) : "";
  const obsCsv = of ? await readFileAsText(of) : "";
  await mergeImportCsv(pointsCsv, obsCsv);
});

$("sampleBtn").addEventListener("click", async () => {
  const resp = await fetch("/api/example");
  if (!resp.ok) {
    showImportErrors(["Could not load the bundled sample project."]);
    return;
  }
  const { points_csv, observations_csv } = await resp.json();
  // "Load sample project" replaces the current network, same as before --
  // merging into an empty one reduces to a plain load.
  state.points = [];
  state.observations = [];
  await mergeImportCsv(points_csv, observations_csv, "m"); // the sample files are in meters
});

$("clearBtn").addEventListener("click", () => {
  state.points = [];
  state.observations = [];
  state.levelObservations = [];
  state.lastResult = null;
  state.lastReport = "";
  state.lastLevelResult = null;
  state.lastLevelReport = "";
  showImportErrors([]);
  $("runErrors").textContent = "";
  $("resultsPanel").hidden = true;
  $("levelImportErrors").textContent = "";
  $("levelRunErrors").textContent = "";
  $("levelResultsPanel").hidden = true;
  renderPointsTable();
  renderObsTables();
  renderLevelObsTable();
  renderPlot();
});

// ---------------------------------------------------------------------
// Traverse shorthand (one row per station -> expands to normal points/observations)
// ---------------------------------------------------------------------

function existingPointsPayload() {
  return state.points.map((p) => ({
    id: p.id,
    easting: p.easting != null && p.easting !== "" ? Number(p.easting) : null,
    northing: p.northing != null && p.northing !== "" ? Number(p.northing) : null,
    kind: p.kind, description: p.description || "",
    std_dev: p.kind === "fixed" && p.std_dev != null && p.std_dev !== "" ? Number(p.std_dev) : null,
    elevation: p.elevation != null && p.elevation !== "" ? Number(p.elevation) : null,
    elevation_kind: p.elevation_kind || null,
    elevation_std_dev:
      p.elevation_kind === "fixed" && p.elevation_std_dev != null && p.elevation_std_dev !== ""
        ? Number(p.elevation_std_dev)
        : null,
  }));
}

function existingLevelObservationsPayload() {
  return state.levelObservations.map((o) => ({
    id: o.id, from_point: o.from_point, to_point: o.to_point,
    value: Number(o.value),
    std_dev: o.std_dev != null && o.std_dev !== "" ? Number(o.std_dev) : null,
    note: o.note || "", enabled: o.enabled !== false,
  }));
}

function existingObservationsPayload() {
  return state.observations.map((o) => ({
    id: o.id, obs_type: o.obs_type, from_point: o.from_point, to_point: o.to_point,
    at_point: o.obs_type === "angle" ? o.at_point : null,
    value: Number(o.value),
    std_dev: o.std_dev != null && o.std_dev !== "" ? Number(o.std_dev) : null,
    std_dev_unit: o.obs_type === "distance" ? "sec" : o.std_dev_unit, note: o.note || "",
    enabled: o.enabled !== false,
  }));
}

function showTraverseErrors(errors) {
  $("traverseErrors").textContent = errors.length ? "Traverse shorthand problem:\n" + errors.map((e) => "  - " + e).join("\n") : "";
}

async function readTraverseFile() {
  const f = $("traverseFile").files[0];
  if (!f) {
    showTraverseErrors(["Select a traverse shorthand CSV first."]);
    return null;
  }
  return readFileAsText(f);
}

async function postTraverse(path, traverseCsv) {
  const resp = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ existing_points: existingPointsPayload(), traverse_csv: traverseCsv }),
  });
  const body = await resp.json();
  if (!resp.ok) {
    const errors = (body.detail && body.detail.errors) || [JSON.stringify(body.detail || body)];
    showTraverseErrors(errors);
    return null;
  }
  showTraverseErrors([]);
  return body;
}

$("traverseClosureBtn").addEventListener("click", async () => {
  const csv = await readTraverseFile();
  if (csv === null) return;
  const body = await postTraverse("/api/traverse/closure", csv);
  if (!body) {
    $("traverseClosureResult").innerHTML = "";
    return;
  }
  renderTraverseClosure(body.closure);
});

$("traverseAddBtn").addEventListener("click", async () => {
  const csv = await readTraverseFile();
  if (csv === null) return;
  const body = await postTraverse("/api/traverse/expand", csv);
  if (!body) return;
  body.new_points.forEach((p) => state.points.push({ ...p }));
  body.new_observations.forEach((o) => state.observations.push(withArcsecStdDev(o)));
  renderPointsTable();
  renderObsTables();
  renderPlot();
});

function renderTraverseClosure(c) {
  const box = $("traverseClosureResult");
  if (!c) { box.innerHTML = ""; return; }
  const typeLabel = { loop: "Loop (closes on its own start)", link: "Closed/link (closes on a second known point)", open: "Open (no known closing point -- nothing to check)" }[c.traverse_type] || c.traverse_type;
  const cards = [
    ["Traverse type", typeLabel],
    ["Legs", c.n_legs],
    ["Perimeter", `${fmt(c.perimeter, 3)} ${linearUnit()}`],
  ];
  if (c.misclosure_distance != null) {
    cards.push(["Misclosure (dE, dN)", `${fmt(c.misclosure_easting, 4)}, ${fmt(c.misclosure_northing, 4)}`]);
    cards.push(["Misclosure distance", `${fmt(c.misclosure_distance, 4)} ${linearUnit()}`]);
    cards.push(["Precision ratio", c.precision_ratio_denominator != null ? `1 : ${fmt(c.precision_ratio_denominator, 0)}` : "n/a"]);
  }
  box.innerHTML = cards
    .map(([label, value]) => `<div class="stat-card"><div class="label">${label}</div><div class="value">${value}</div></div>`)
    .join("") +
    `<p class="hint" style="width:100%">Raw dead-reckoned closure, before any least-squares adjustment -- a quick field-style sanity check only. Run the full adjustment below for the real result (residuals, chi-square, standardized-residual flags).</p>`;
}

// ---------------------------------------------------------------------
// Editable points / observations tables
// ---------------------------------------------------------------------

function renderPointsTable() {
  const tbody = $("pointsTable").querySelector("tbody");
  tbody.innerHTML = "";
  state.points.forEach((p, idx) => {
    const tr = document.createElement("tr");
    const isFixed = p.kind === "fixed";
    const isElevFixed = p.elevation_kind === "fixed";
    tr.innerHTML = `
      <td><input value="${esc(p.id)}" data-f="id"/></td>
      <td><input type="number" step="any" value="${showNum(p.northing)}" data-f="northing"
            title="Leave blank (both Northing and Easting) for a point used only in the separate Leveling network below -- it needs no horizontal position." placeholder="n/a"/></td>
      <td><input type="number" step="any" value="${showNum(p.easting)}" data-f="easting"
            title="Leave blank (both Easting and Northing) for a point used only in the separate Leveling network below -- it needs no horizontal position." placeholder="n/a"/></td>
      <td><input type="number" step="any" value="${showNum(p.elevation)}" data-f="elevation"
            title="Elevation (Z). Required if Elev. Kind=fixed; otherwise just stored for reference, never used
                   by the 2D adjustment." placeholder="n/a"/></td>
      <td><input value="${esc(p.description || "")}" data-f="description"/></td>
      <td>
        <select data-f="kind">
          <option value="free" ${p.kind === "free" ? "selected" : ""}>free</option>
          <option value="fixed" ${p.kind === "fixed" ? "selected" : ""}>fixed</option>
        </select>
      </td>
      <td><input type="number" step="any" min="0" value="${showNum(p.std_dev)}" data-f="std_dev"
            title="Control std dev (constrained adjustment). Leave blank to hold this point exactly. Only applies to fixed points."
            placeholder="${isFixed ? "exact" : "n/a"}" ${isFixed ? "" : "disabled"}/></td>
      <td>
        <select data-f="elevation_kind" title="Vertical control status for the separate leveling adjustment -- independent of Kind.">
          <option value="" ${!p.elevation_kind ? "selected" : ""}>&ndash;</option>
          <option value="free" ${p.elevation_kind === "free" ? "selected" : ""}>free</option>
          <option value="fixed" ${p.elevation_kind === "fixed" ? "selected" : ""}>fixed</option>
        </select>
      </td>
      <td><input type="number" step="any" min="0" value="${showNum(p.elevation_std_dev)}" data-f="elevation_std_dev"
            title="Elevation control std dev. Leave blank to hold this benchmark exactly. Only applies to elevation_kind=fixed."
            placeholder="${isElevFixed ? "exact" : "n/a"}" ${isElevFixed ? "" : "disabled"}/></td>
      <td><button class="row-delete" title="Delete point">&times;</button></td>
    `;
    tr.querySelectorAll("[data-f]").forEach((el) => {
      el.addEventListener("change", (e) => {
        const f = e.target.dataset.f;
        if (f === "easting" || f === "northing") {
          p[f] = e.target.value === "" ? null : parseFloat(e.target.value);
        } else if (f === "elevation") {
          p.elevation = e.target.value === "" ? null : parseFloat(e.target.value);
        } else if (f === "std_dev") {
          p.std_dev = e.target.value === "" ? null : parseFloat(e.target.value);
        } else if (f === "elevation_std_dev") {
          p.elevation_std_dev = e.target.value === "" ? null : parseFloat(e.target.value);
        } else if (f === "elevation_kind") {
          p.elevation_kind = e.target.value || null;
          if (p.elevation_kind !== "fixed") p.elevation_std_dev = null; // not meaningful otherwise
        } else {
          p[f] = e.target.value;
          if (f === "kind" && p.kind !== "fixed") p.std_dev = null; // not meaningful on a free point
        }
        if (f === "kind" || f === "elevation_kind") renderPointsTable(); // toggle std_dev enabling
        renderPlot();
      });
    });
    tr.querySelector(".row-delete").addEventListener("click", () => {
      state.points.splice(idx, 1);
      renderPointsTable();
      renderPlot();
    });
    tbody.appendChild(tr);
  });
}

// Decimal degrees <-> "DDD-MM-SS.ss" (degrees zero-padded to 3 digits,
// per survey convention). Mirrors engine/traverse.py's parse_angle_value()
// and engine/project.py's format_dms() exactly -- see those for why.
function parseAngleOrDecimal(raw) {
  let s = (raw ?? "").toString().trim();
  if (!s) throw new Error("empty angle value");
  // A word processor/PDF's "smart" typography, or macOS's own text
  // substitution inside a WKWebView-based text field (which the packaged
  // desktop app uses), can silently turn a typed "-" into an en dash, em
  // dash, or true minus sign -- normalize all of these to a plain hyphen
  // first, so "234–11–34" parses exactly like "234-11-34" instead of
  // failing as "not a valid angle" (mirrors engine/traverse.py's
  // parse_angle_value / _DASH_LOOKALIKES).
  s = s.replace(/[\u2010\u2011\u2012\u2013\u2014\u2212]/g, "-");
  const asNum = Number(s);
  if (!Number.isNaN(asNum)) return asNum;
  const negative = s.startsWith("-");
  const body = negative ? s.slice(1) : s;
  const cleaned = body.replace(/[°'"dmsDMS:]/g, " ").replace(/-/g, " ").trim();
  const parts = cleaned.split(/\s+/).filter(Boolean);
  if (parts.length < 1 || parts.length > 3) {
    throw new Error(`angle value '${raw}' is not a decimal degree or a DDD-MM-SS string (deg[-min[-sec]])`);
  }
  const nums = parts.map(Number);
  if (nums.some((n) => Number.isNaN(n))) {
    throw new Error(`angle value '${raw}' is not a decimal degree or a DDD-MM-SS string (deg[-min[-sec]])`);
  }
  const value = (nums[0] || 0) + (nums[1] || 0) / 60 + (nums[2] || 0) / 3600;
  return negative ? -value : value;
}

function decimalDegreesToDms(valueDeg) {
  const negative = valueDeg < 0;
  const v = Math.abs(valueDeg);
  let deg = Math.floor(v);
  let rem = (v - deg) * 60;
  let minutes = Math.floor(rem);
  let seconds = (rem - minutes) * 60;
  if (seconds >= 59.995) { // matches format_dms()'s rounding guard
    seconds = 0;
    minutes += 1;
    if (minutes >= 60) { minutes = 0; deg += 1; }
  }
  const pad = (n, w) => String(n).padStart(w, "0");
  return `${negative ? "-" : ""}${pad(deg, 3)}-${pad(minutes, 2)}-${seconds.toFixed(2).padStart(5, "0")}`;
}

function obsAngleFieldIsDms() {
  return $("projAngularUnit").value === "dms";
}

// Shared row body for the three per-type Observations tables: ID, Note,
// Use (untick to disable), and the row-delete button are the same
// everywhere; `fields` supplies the type-specific cells in between.
function obsRowHtml(o, fields) {
  return `
    <td class="use-cell"><input type="checkbox" data-f="enabled" ${o.enabled === false ? "" : "checked"} title="Untick to exclude this observation from the adjustment without deleting it"/></td>
    <td><input value="${esc(o.id)}" data-f="id"/></td>
    ${fields}
    <td><input value="${esc(o.note || "")}" data-f="note"/></td>
    <td><button class="row-delete" title="Delete observation">&times;</button></td>
  `;
}

// Display only: o.value is always decimal degrees.
function obsAngleDisplay(o) {
  return obsAngleFieldIsDms() ? decimalDegreesToDms(o.value) : String(Number(o.value.toFixed(8)));
}

function obsAngleValueCell(o) {
  return `<input type="text" value="${esc(obsAngleDisplay(o))}" data-f="value"/>`;
}

// Angle/azimuth std devs are always held and shown in arcsec, whatever unit
// an imported file used. Distance std devs are in the linear unit: untouched.
function withArcsecStdDev(o) {
  if (o.obs_type === "distance" || o.std_dev_unit !== "deg") return { ...o };
  const std_dev = o.std_dev == null ? null : Number((o.std_dev * 3600).toPrecision(8));
  return { ...o, std_dev, std_dev_unit: "sec" };
}

function wireObsRow(tr, o, idx, { angleValue = false } = {}) {
  if (o.enabled === false) tr.classList.add("obs-disabled");
  tr.querySelectorAll("[data-f]").forEach((el) => {
    el.addEventListener("change", (e) => {
      const f = e.target.dataset.f;
      if (f === "value" && angleValue) {
        try {
          o.value = parseAngleOrDecimal(e.target.value);
          e.target.value = obsAngleDisplay(o);
          e.target.classList.remove("field-error");
          e.target.title = "";
        } catch (err) {
          e.target.classList.add("field-error");
          e.target.title = err.message;
          return; // keep the raw (invalid) text on screen; don't touch state or re-render
        }
      } else if (f === "value") {
        o.value = parseFloat(e.target.value);
      } else if (f === "std_dev") {
        o.std_dev = e.target.value === "" ? null : parseFloat(e.target.value);
      } else if (f === "enabled") {
        o.enabled = e.target.checked;
      } else {
        o[f] = e.target.value;
      }
      if (f === "enabled") renderObsTables(); // toggle disabled-row styling
    });
  });
  tr.querySelector(".row-delete").addEventListener("click", () => {
    state.observations.splice(idx, 1);
    renderObsTables();
  });
}

function renderObsTables() {
  const angleBody = $("angleObsTable").querySelector("tbody");
  const distBody = $("distanceObsTable").querySelector("tbody");
  const azBody = $("azimuthObsTable").querySelector("tbody");
  angleBody.innerHTML = ""; distBody.innerHTML = ""; azBody.innerHTML = "";

  state.observations.forEach((o, idx) => {
    const tr = document.createElement("tr");
    if (o.obs_type === "angle") {
      tr.innerHTML = obsRowHtml(o, `
        <td><input value="${esc(o.from_point)}" data-f="from_point" title="station (instrument setup)"/></td>
        <td><input value="${esc(o.to_point)}" data-f="to_point" title="backsight"/></td>
        <td><input value="${esc(o.at_point || "")}" data-f="at_point" title="foresight"/></td>
        <td>${obsAngleValueCell(o)}</td>
        <td><input type="number" step="any" value="${showNum(o.std_dev)}" data-f="std_dev" placeholder="(project default)"/></td>
      `);
      wireObsRow(tr, o, idx, { angleValue: true });
      angleBody.appendChild(tr);
    } else if (o.obs_type === "distance") {
      tr.innerHTML = obsRowHtml(o, `
        <td><input value="${esc(o.from_point)}" data-f="from_point"/></td>
        <td><input value="${esc(o.to_point)}" data-f="to_point"/></td>
        <td><input type="number" step="any" value="${showNum(o.value)}" data-f="value"/></td>
        <td><input type="number" step="any" value="${showNum(o.std_dev)}" data-f="std_dev" placeholder="(project default)"/></td>
      `);
      wireObsRow(tr, o, idx);
      distBody.appendChild(tr);
    } else { // azimuth
      tr.innerHTML = obsRowHtml(o, `
        <td><input value="${esc(o.from_point)}" data-f="from_point"/></td>
        <td><input value="${esc(o.to_point)}" data-f="to_point"/></td>
        <td>${obsAngleValueCell(o)}</td>
        <td><input type="number" step="any" value="${showNum(o.std_dev)}" data-f="std_dev" placeholder="(project default)"/></td>
      `);
      wireObsRow(tr, o, idx, { angleValue: true });
      azBody.appendChild(tr);
    }
  });
}

// ---------------------------------------------------------------------
// Leveling network (1D) -- separate adjustment, see engine/leveling.py
// ---------------------------------------------------------------------

function renderLevelObsTable() {
  const tbody = $("levelObsTable").querySelector("tbody");
  tbody.innerHTML = "";
  state.levelObservations.forEach((o, idx) => {
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td><input value="${esc(o.id)}" data-f="id"/></td>
      <td><input value="${esc(o.from_point)}" data-f="from_point"/></td>
      <td><input value="${esc(o.to_point)}" data-f="to_point"/></td>
      <td><input type="number" step="any" value="${showNum(o.value)}" data-f="value"/></td>
      <td><input type="number" step="any" value="${showNum(o.std_dev)}" data-f="std_dev" placeholder="(project default)"/></td>
      <td><input value="${esc(o.note || "")}" data-f="note"/></td>
      <td class="use-cell"><input type="checkbox" data-f="enabled" ${o.enabled === false ? "" : "checked"} title="Untick to exclude this observation from the adjustment without deleting it"/></td>
      <td><button class="row-delete" title="Delete level observation">&times;</button></td>
    `;
    if (o.enabled === false) tr.classList.add("obs-disabled");
    tr.querySelectorAll("[data-f]").forEach((el) => {
      el.addEventListener("change", (e) => {
        const f = e.target.dataset.f;
        let v = e.target.value;
        if (f === "value") v = parseFloat(v);
        if (f === "std_dev") v = v === "" ? null : parseFloat(v);
        if (f === "enabled") v = e.target.checked;
        o[f] = v;
        if (f === "enabled") renderLevelObsTable(); // toggle disabled styling
      });
    });
    tr.querySelector(".row-delete").addEventListener("click", () => {
      state.levelObservations.splice(idx, 1);
      renderLevelObsTable();
    });
    tbody.appendChild(tr);
  });
}

$("addLevelObsBtn").addEventListener("click", () => {
  state.levelObservations.push({
    id: `L${state.levelObservations.length + 1}`, from_point: "", to_point: "",
    value: 0, std_dev: null, note: "", enabled: true,
  });
  renderLevelObsTable();
});

function showLevelImportErrors(errors) {
  $("levelImportErrors").textContent = errors.length
    ? "Import failed:\n" + errors.map((e) => "  - " + e).join("\n") : "";
}

$("levelImportBtn").addEventListener("click", async () => {
  const f = $("levelObsFile").files[0];
  if (!f) {
    showLevelImportErrors(["Select a level observations CSV before importing."]);
    return;
  }
  const csvText = await readFileAsText(f);
  const resp = await fetch("/api/level_network/import", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      existing_points: existingPointsPayload(),
      existing_level_observations: existingLevelObservationsPayload(),
      level_observations_csv: csvText,
    }),
  });
  const body = await resp.json();
  if (!resp.ok) {
    const errors = (body.detail && body.detail.errors) || [String(body)];
    showLevelImportErrors(errors);
    return;
  }
  body.new_level_observations.forEach((o) => state.levelObservations.push({ ...o }));
  showLevelImportErrors([]);
  renderLevelObsTable();
});

$("runLevelBtn").addEventListener("click", runLevelAdjustment);

async function runLevelAdjustment() {
  $("levelRunErrors").textContent = "";
  const payload = {
    network: {
      points: existingPointsPayload(),
      observations: existingLevelObservationsPayload(),
    },
    project: buildProjectPayload(),
  };
  state.lastLevelRunSettings = JSON.stringify(allSettings());

  let resp;
  try {
    resp = await fetch("/api/level_adjust", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  } catch (err) {
    $("levelRunErrors").textContent = "Request failed: " + err;
    return;
  }

  const body = await resp.json();
  if (!resp.ok) {
    const errors = (body.detail && body.detail.errors) || [JSON.stringify(body.detail || body)];
    $("levelRunErrors").textContent = "Could not run leveling adjustment:\n" + errors.map((e) => "  - " + e).join("\n");
    return;
  }

  state.lastLevelResult = body.result;
  state.lastLevelReport = body.report;
  renderLevelResults(body.result);
}

function renderLevelResults(result) {
  $("levelResultsPanel").hidden = false;
  const banner = $("levelStatusBanner");
  banner.className = "status-banner " + (result.is_valid ? "status-converged" : "status-invalid");
  banner.textContent = `${result.status.toUpperCase().replace(/_/g, " ")} — ${result.message}`;

  const stats = [];
  if (result.redundancy) {
    stats.push(["Observations", result.redundancy.n_observations]);
    stats.push(["Unknowns", result.redundancy.n_unknowns]);
    stats.push(["Degrees of freedom", result.redundancy.degrees_of_freedom]);
  }
  if (result.variance_factor && result.variance_factor.applicable) {
    stats.push(['Est. variance factor (<span class="symbol">σ₀²</span>)', result.variance_factor.sigma0_squared.toFixed(4)]);
  }
  if (result.chi_square_test && result.chi_square_test.applicable) {
    stats.push(['Global <span class="symbol">χ²</span> test', chiSquareVerdict(result.chi_square_test).label]);
  }
  $("levelStatsSummary").innerHTML = stats
    .map(([label, value]) => `<div class="stat-card"><div class="label">${label}</div><div class="value">${value}</div></div>`)
    .join("") + chiSquareNoteHtml(result.chi_square_test);

  renderLevelResultsPointsTable(result);
  renderLevelResultsObsTable(result);
}

function renderLevelResultsPointsTable(result) {
  const table = $("levelResultsPointsTable");
  const points = result.points || {};
  table.querySelector("thead").innerHTML = `
    <tr><th>ID</th><th>Elev. Kind</th><th>Elevation (${linearUnit()})</th><th>Correction</th><th>Std dev</th></tr>`;
  const tbody = table.querySelector("tbody");
  tbody.innerHTML = "";
  Object.keys(points).sort().forEach((pid) => {
    const p = points[pid];
    const kindLabel = p.elevation_kind === "fixed" && p.correction != null ? "fixed (constrained)" : p.elevation_kind;
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td>${pid}</td><td>${kindLabel}</td>
      <td>${fmt(p.elevation, 4)}</td><td>${p.correction != null ? fmt(p.correction, 4) : "n/a"}</td>
      <td>${fmt(p.std_dev, 4)}</td>
    `;
    tbody.appendChild(tr);
  });
}

function renderLevelResultsObsTable(result) {
  const table = $("levelResultsObsTable");
  table.querySelector("thead").innerHTML = `
    <tr><th>ID</th><th>Observed</th><th>Computed</th><th>Residual</th><th>Std. resid.</th><th>Flag</th></tr>`;
  const tbody = table.querySelector("tbody");
  tbody.innerHTML = "";
  (result.observations || []).forEach((o) => {
    const sr = o.standardized_residual;
    const tr = document.createElement("tr");
    if (o.enabled === false) {
      tr.className = "obs-disabled";
      tr.innerHTML = `
        <td>${o.id}</td>
        <td>${fmt(o.observed_value, 5)}</td><td>${fmt(o.computed_value, 5)}</td><td>${fmt(o.residual, 5)}</td>
        <td>n/a</td>
        <td><span class="flag-pill flag-pill-muted">EXCLUDED (not used)</span></td>
      `;
      tbody.appendChild(tr);
      return;
    }
    if (sr && sr.flagged) tr.className = "flagged";
    tr.innerHTML = `
      <td>${o.id}</td>
      <td>${fmt(o.observed_value, 5)}</td><td>${fmt(o.computed_value, 5)}</td><td>${fmt(o.residual, 5)}</td>
      <td>${sr && sr.standardized_value != null ? fmt(sr.standardized_value, 2) : "n/a"}</td>
      <td>${sr && sr.flagged ? '<span class="flag-pill">FLAGGED</span>' : ""}</td>
    `;
    tbody.appendChild(tr);
  });
}

$("exportLevelReportBtn").addEventListener("click", () => {
  if (!state.lastLevelReport) return;
  showReport("Meridian Leveling Adjustment Report", "leveling_adjustment_report.txt", state.lastLevelReport);
});

function esc(s) {
  return String(s).replace(/"/g, "&quot;");
}

function escHtml(s) {
  return String(s)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}

$("addPointBtn").addEventListener("click", () => {
  state.points.push({
    id: `P${state.points.length + 1}`, northing: 0, easting: 0, elevation: null, description: "",
    kind: "free", std_dev: null, elevation_kind: null, elevation_std_dev: null,
  });
  renderPointsTable();
});

function nextObsId(prefix) {
  return `${prefix}${state.observations.length + 1}`;
}

$("addAngleObsBtn").addEventListener("click", () => {
  state.observations.push({
    id: nextObsId("a"), obs_type: "angle", from_point: "", to_point: "",
    at_point: "", value: 0, std_dev: null, std_dev_unit: "sec", note: "", enabled: true,
  });
  renderObsTables();
});

$("addDistanceObsBtn").addEventListener("click", () => {
  state.observations.push({
    id: nextObsId("d"), obs_type: "distance", from_point: "", to_point: "",
    at_point: null, value: 0, std_dev: null, std_dev_unit: "sec", note: "", enabled: true,
  });
  renderObsTables();
});

$("addAzimuthObsBtn").addEventListener("click", () => {
  state.observations.push({
    id: nextObsId("az"), obs_type: "azimuth", from_point: "", to_point: "",
    at_point: null, value: 0, std_dev: null, std_dev_unit: "sec", note: "", enabled: true,
  });
  renderObsTables();
});

// ---------------------------------------------------------------------
// Run adjustment
// ---------------------------------------------------------------------

$("runBtn").addEventListener("click", runAdjustment);

async function runAdjustment() {
  $("runErrors").textContent = "";
  const payload = {
    network: {
      points: existingPointsPayload(),
      observations: existingObservationsPayload(),
    },
    ...allSettings(),
  };
  state.lastRunSettings = JSON.stringify(allSettings());

  let resp;
  try {
    resp = await fetch("/api/adjust", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  } catch (err) {
    $("runErrors").textContent = "Request failed: " + err;
    return;
  }

  const body = await resp.json();
  if (!resp.ok) {
    const errors = (body.detail && body.detail.errors) || [JSON.stringify(body.detail || body)];
    $("runErrors").textContent = "Could not run adjustment:\n" + errors.map((e) => "  - " + e).join("\n");
    return;
  }

  state.lastResult = body.result;
  state.lastReport = body.report;
  renderResults(body.result);
  renderPlot();
}

function renderResults(result) {
  $("resultsPanel").hidden = false;
  const banner = $("statusBanner");
  banner.className = "status-banner " + (result.is_valid ? "status-converged" : "status-invalid");
  banner.textContent = `${result.status.toUpperCase().replace(/_/g, " ")} — ${result.message}`;

  const stats = [];
  if (result.redundancy) {
    stats.push(["Observations", result.redundancy.n_observations]);
    stats.push(["Unknowns", result.redundancy.n_unknowns]);
    stats.push(["Degrees of freedom", result.redundancy.degrees_of_freedom]);
  }
  if (result.variance_factor && result.variance_factor.applicable) {
    stats.push(['Est. variance factor (<span class="symbol">σ₀²</span>)', result.variance_factor.sigma0_squared.toFixed(4)]);
  }
  if (result.chi_square_test && result.chi_square_test.applicable) {
    stats.push(['Global <span class="symbol">χ²</span> test', chiSquareVerdict(result.chi_square_test).label]);
  }
  $("statsSummary").innerHTML = stats
    .map(([label, value]) => `<div class="stat-card"><div class="label">${label}</div><div class="value">${value}</div></div>`)
    .join("") + chiSquareNoteHtml(result.chi_square_test);

  renderResultsPointsTable(result);
  renderResultsObsTable(result);
}

function renderResultsPointsTable(result) {
  const table = $("resultsPointsTable");
  const points = result.points || {};
  const hasEllipse = Object.values(points).some((p) => p.error_ellipse);
  table.querySelector("thead").innerHTML = `
    <tr>
      <th>ID</th><th>Kind</th><th>Easting (${linearUnit()})</th><th>Northing (${linearUnit()})</th>
      <th>Corr. E</th><th>Corr. N</th><th>Std E</th><th>Std N</th>
      ${hasEllipse ? "<th>Semi-major</th><th>Semi-minor</th><th>Ellipse az</th>" : ""}
    </tr>`;
  const tbody = table.querySelector("tbody");
  tbody.innerHTML = "";
  Object.keys(points).sort().forEach((pid) => {
    const p = points[pid];
    const el = p.error_ellipse;
    const tr = document.createElement("tr");
    const kindLabel = p.kind === "fixed" && p.correction_e != null ? "fixed (constrained)" : p.kind;
    tr.innerHTML = `
      <td>${pid}</td><td>${kindLabel}</td>
      <td>${fmt(p.easting, 4)}</td><td>${fmt(p.northing, 4)}</td>
      <td>${fmt(p.correction_e, 4)}</td><td>${fmt(p.correction_n, 4)}</td>
      <td>${fmt(p.std_dev_e, 4)}</td><td>${fmt(p.std_dev_n, 4)}</td>
      ${hasEllipse ? `<td>${el ? fmt(el.semi_major, 4) : ""}</td><td>${el ? fmt(el.semi_minor, 4) : ""}</td><td>${el ? fmtAngle(el.azimuth_of_major_axis_deg, 2) : ""}</td>` : ""}
    `;
    tbody.appendChild(tr);
  });
}

function renderResultsObsTable(result) {
  const table = $("resultsObsTable");
  table.querySelector("thead").innerHTML = `
    <tr><th>ID</th><th>Type</th><th>Observed</th><th>Computed</th><th>Residual</th><th>Std. resid.</th><th>Flag</th></tr>`;
  const tbody = table.querySelector("tbody");
  tbody.innerHTML = "";
  (result.observations || []).forEach((o) => {
    const sr = o.standardized_residual;
    const tr = document.createElement("tr");
    if (o.enabled === false) {
      tr.className = "obs-disabled";
      tr.innerHTML = `
        <td>${o.id}</td><td>${o.obs_type}</td>
        <td>${fmtObs(o, "observed_value")}</td><td>${fmtObs(o, "computed_value")}</td><td>${fmtObs(o, "residual")}</td>
        <td>n/a</td>
        <td><span class="flag-pill flag-pill-muted">EXCLUDED (not used)</span></td>
      `;
      tbody.appendChild(tr);
      return;
    }
    if (sr && sr.flagged) tr.className = "flagged";
    tr.innerHTML = `
      <td>${o.id}</td><td>${o.obs_type}</td>
      <td>${fmtObs(o, "observed_value")}</td><td>${fmtObs(o, "computed_value")}</td><td>${fmtObs(o, "residual")}</td>
      <td>${sr && sr.standardized_value != null ? fmt(sr.standardized_value, 2) : "n/a"}</td>
      <td>${sr && sr.flagged ? '<span class="flag-pill">FLAGGED</span>' : ""}</td>
    `;
    tbody.appendChild(tr);
  });
}

// Mirrors engine/report.py's _chi_square_verdict(). "FAILED" alone reads as
// "something is wrong", but failing low means the data fit better than claimed.
function chiSquareVerdict(cs) {
  const range = `Statistic ${fmt(cs.statistic, 2)}, expected between ${fmt(cs.lower_critical, 2)} and ${fmt(cs.upper_critical, 2)}.`;
  if (cs.passed) return { label: "PASSED", note: `${range} The residuals agree with the std devs you entered, so the std devs and ellipses below are not scaled.` };
  if (cs.statistic < cs.lower_critical) {
    return { label: "FAILED LOW", note: `${range} The residuals are smaller than your std devs predict: the measurements agree better than you claimed. This does not point to a blunder; the std devs are probably too large. The std devs and ellipses below are not scaled.` };
  }
  return { label: "FAILED HIGH", note: `${range} The residuals are larger than your std devs predict: look for a blunder (check flagged rows), or std devs that are too small. The std devs and ellipses below have been scaled up to match.` };
}

function chiSquareNoteHtml(cs) {
  return cs && cs.applicable ? `<p class="chi-note">${chiSquareVerdict(cs).note}</p>` : "";
}

function fmtAngle(deg, digits) {
  if (deg === null || deg === undefined) return "";
  return obsAngleFieldIsDms() ? decimalDegreesToDms(deg) : `${fmt(deg, digits)}\u00b0`;
}

function fmtObs(o, field) {
  if (o[field] === null || o[field] === undefined) return "";
  return o.obs_type === "distance" ? `${fmt(o[field], 5)} ${linearUnit()}` : fmtAngle(o[field], 5);
}

function fmt(x, digits) {
  if (x === null || x === undefined) return "";
  return Number(x).toFixed(digits);
}

// ---------------------------------------------------------------------
// Export
// ---------------------------------------------------------------------

function downloadText(filename, text) {
  const blob = new Blob([text], { type: "text/plain" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

// In the packaged Mac app, pywebview's WKWebView backend does not support
// <a download> the way a real browser does -- clicking it navigates the
// whole window to the blob: URL instead of downloading, which looks like
// a crash and leaves no way back to the app. showReport() opens the
// report in its own native window instead (via desktop/app.py's Api
// bridge), leaving the main window untouched. In a plain browser (dev
// mode, no pywebview bridge) it opens a normal new tab/window, where
// download already works fine.
// `text` is what gets saved; `previewHtml`, if given, is shown in its place.
function buildReportHtml(title, filename, reportText, previewHtml) {
  const t = escHtml(title);
  const ext = filename.slice(filename.lastIndexOf("."));
  const body = previewHtml || "<pre>" + escHtml(reportText).replace(/^(={3,}.*|-{2,} .* -{2,}|-- .* --)$/gm, "<strong>$1</strong>") + "</pre>";
  return `<!doctype html>
<html><head><meta charset="utf-8"><title>${t}</title>
<style>
  :root { color-scheme: light; }
  body { font-family: ui-monospace, "SF Mono", Menlo, monospace; font-size: 13px; line-height: 1.5;
         background: #fbfbfa; color: #1b2430; margin: 0; height: 100vh; display: flex; flex-direction: column; }
  header { padding: 18px 28px 12px; border-bottom: 1px solid #dfe3e8; }
  main { flex: 1; min-height: 0; overflow: auto; padding: 16px 28px 40px; }
  h1 { font-family: -apple-system, "Helvetica Neue", sans-serif; font-size: 1.1rem; margin: 0 0 4px; color: #0d2a4a; }
  .toolbar { padding-top: 8px; display: flex; align-items: center; gap: 10px; }
  button { font-family: -apple-system, sans-serif; font-size: 13px; padding: 6px 14px; border-radius: 6px;
           border: 1px solid #c7ccd4; background: #fff; cursor: pointer; }
  button:hover { background: #f0f2f5; }
  pre { white-space: pre-wrap; min-width: 120ch; margin: 0; font: inherit; }
  strong { color: #0d2a4a; }
  table { border-collapse: collapse; }
  th, td { padding: 5px 16px 5px 0; text-align: right; border-bottom: 1px solid #e6e9ed; white-space: nowrap; }
  th:first-child, td:first-child, th:nth-child(4), td:nth-child(4) { text-align: left; }
  .save-status { font-family: -apple-system, sans-serif; font-size: 12px; color: #567; }
  @media print {
    body { display: block; height: auto; font-size: 8px; background: #fff; }
    main { overflow: visible; padding: 0; }
    header { padding: 0 0 8px; }
    .toolbar { display: none; }
    pre { min-width: 0; }
  }
</style></head>
<body>
  <header>
  <h1>${t}</h1>
  <div class="toolbar">
    <button onclick="window.print()">Print / Save as PDF</button>
    <button onclick="saveReport()">Save as ${escHtml(ext)}&hellip;</button>
    <span id="saveStatus" class="save-status"></span>
  </div>
  </header>
  <main>${body}</main>
  <script>
    const REPORT_TEXT = ${JSON.stringify(reportText).replace(/<\/script/gi, "<\\/script")};
    const REPORT_FILENAME = ${JSON.stringify(filename).replace(/<\/script/gi, "<\\/script")};
    async function saveReport() {
      const status = document.getElementById("saveStatus");
      if (window.pywebview && window.pywebview.api && window.pywebview.api.save_text) {
        const ok = await window.pywebview.api.save_text(REPORT_FILENAME, REPORT_TEXT);
        status.textContent = ok ? "Saved." : "";
      } else {
        const blob = new Blob([REPORT_TEXT], { type: "text/plain" });
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url; a.download = REPORT_FILENAME; a.click();
        URL.revokeObjectURL(url);
      }
    }
  </script>
</body></html>`;
}

async function showReport(title, filename, reportText, previewHtml) {
  if (window.pywebview && window.pywebview.api && window.pywebview.api.show_report) {
    await window.pywebview.api.show_report(title, buildReportHtml(title, filename, reportText, previewHtml));
    return;
  }
  const w = window.open("", "_blank");
  if (!w) {
    downloadText(filename, reportText); // popup blocked -- fall back to a plain download
    return;
  }
  w.document.open();
  w.document.write(buildReportHtml(title, filename, reportText, previewHtml));
  w.document.close();
}

$("exportCoordsBtn").addEventListener("click", () => {
  if (!state.lastResult) return;
  const points = state.lastResult.points || {};
  const lines = ["id,easting,northing,kind,std_dev_e,std_dev_n"];
  const rows = [];
  Object.keys(points).sort().forEach((pid) => {
    const p = points[pid];
    lines.push([pid, p.easting, p.northing, p.kind, p.std_dev_e ?? "", p.std_dev_n ?? ""].join(","));
    const cells = [pid, fmt(p.easting, 4), fmt(p.northing, 4), p.kind, fmt(p.std_dev_e, 4), fmt(p.std_dev_n, 4)];
    rows.push(`<tr>${cells.map((c) => `<td>${escHtml(c)}</td>`).join("")}</tr>`);
  });
  const preview = `<table><thead><tr><th>ID</th><th>Easting (${linearUnit()})</th><th>Northing (${linearUnit()})</th><th>Kind</th><th>Std E</th><th>Std N</th></tr></thead>
    <tbody>${rows.join("")}</tbody></table>`;
  showReport("Meridian Adjusted Coordinates", "adjusted_coordinates.csv", lines.join("\n") + "\n", preview);
});

$("exportReportBtn").addEventListener("click", () => {
  if (!state.lastReport) return;
  showReport("Meridian Adjustment Report", "adjustment_report.txt", state.lastReport);
});

// ---------------------------------------------------------------------
// Network plot (plain SVG, no charting library)
// ---------------------------------------------------------------------

const plotView = { scale: 1, tx: 0, ty: 0 };

function worldPoints() {
  // Prefer adjusted coordinates when a result is available; otherwise fall
  // back to the current (approximate / fixed) coordinates in state.points.
  const byId = {};
  state.points.forEach((p) => { byId[p.id] = { ...p }; });
  if (state.lastResult && state.lastResult.points) {
    Object.entries(state.lastResult.points).forEach(([pid, p]) => {
      byId[pid] = { ...byId[pid], easting: p.easting, northing: p.northing, kind: p.kind, error_ellipse: p.error_ellipse };
    });
  }
  return byId;
}

function renderPlot() {
  const svg = $("networkPlot");
  svg.innerHTML = "";
  const pts = worldPoints();
  // A point used only in the separate Leveling network (no Easting/Northing
  // at all -- see Point.easting in engine/model.py) has no horizontal
  // position to plot. Without this filter, its null coordinates coerce to 0
  // in the Math.min/max below and badly skew the plot's bounds for every
  // other point.
  const ids = Object.keys(pts).filter((id) => pts[id].easting != null && pts[id].northing != null);
  if (ids.length === 0) {
    renderLegend([]);
    return;
  }

  const W = 800, H = 600, MARGIN = 50;
  const es = ids.map((id) => pts[id].easting);
  const ns = ids.map((id) => pts[id].northing);
  const minE = Math.min(...es), maxE = Math.max(...es);
  const minN = Math.min(...ns), maxN = Math.max(...ns);
  const spanE = Math.max(maxE - minE, 1e-6);
  const spanN = Math.max(maxN - minN, 1e-6);
  const scale = Math.min((W - 2 * MARGIN) / spanE, (H - 2 * MARGIN) / spanN);

  function toScreen(e, n) {
    return [MARGIN + (e - minE) * scale, H - MARGIN - (n - minN) * scale]; // flip N so north is "up"
  }

  const svgns = "http://www.w3.org/2000/svg";
  const world = document.createElementNS(svgns, "g");
  world.setAttribute("id", "worldGroup");

  // Observation lines (drawn first, under the points).
  const obsGroup = document.createElementNS(svgns, "g");
  obsGroup.setAttribute("stroke-width", "1");
  state.observations.forEach((o) => {
    const pairs = o.obs_type === "angle"
      ? [[o.from_point, o.to_point], [o.from_point, o.at_point]]
      : [[o.from_point, o.to_point]];
    pairs.forEach(([a, b]) => {
      if (!pts[a] || !pts[b] || pts[a].easting == null || pts[b].easting == null) return;
      const [x1, y1] = toScreen(pts[a].easting, pts[a].northing);
      const [x2, y2] = toScreen(pts[b].easting, pts[b].northing);
      const line = document.createElementNS(svgns, "line");
      line.setAttribute("x1", x1); line.setAttribute("y1", y1);
      line.setAttribute("x2", x2); line.setAttribute("y2", y2);
      line.setAttribute("stroke", OBS_COLORS[o.obs_type] || "#999");
      line.setAttribute("stroke-width", "1.1");
      line.setAttribute("opacity", "0.55");
      obsGroup.appendChild(line);
    });
  });
  world.appendChild(obsGroup);

  // Points (drawn before ellipses, so a small ellipse near marker size is
  // never fully hidden underneath an opaque point marker).
  ids.forEach((id) => {
    const p = pts[id];
    const [x, y] = toScreen(p.easting, p.northing);
    const g = document.createElementNS(svgns, "g");
    if (p.kind === "fixed") {
      const rect = document.createElementNS(svgns, "rect");
      rect.setAttribute("x", x - 5); rect.setAttribute("y", y - 5);
      rect.setAttribute("width", 10); rect.setAttribute("height", 10);
      rect.setAttribute("fill", "#103049");
      g.appendChild(rect);
    } else {
      const circle = document.createElementNS(svgns, "circle");
      circle.setAttribute("cx", x); circle.setAttribute("cy", y); circle.setAttribute("r", 4);
      circle.setAttribute("fill", "#1b8a8a");
      g.appendChild(circle);
    }
    const label = document.createElementNS(svgns, "text");
    label.setAttribute("x", x + 8); label.setAttribute("y", y - 8);
    label.setAttribute("font-size", "12"); label.setAttribute("fill", "#1a2228");
    label.textContent = id;
    g.appendChild(label);
    world.appendChild(g);
  });

  // Error ellipses (scaled by the exaggeration slider; always labelled).
  // Drawn on top, unfilled, so they are visible even when comparable in
  // size to the point marker itself.
  const ellipseScale = Number($("ellipseScale").value);
  ids.forEach((id) => {
    const p = pts[id];
    if (!p.error_ellipse) return;
    const [cx, cy] = toScreen(p.easting, p.northing);
    const el = p.error_ellipse;
    const g = document.createElementNS(svgns, "g");
    const rx = el.semi_major * scale * ellipseScale;
    const ry = el.semi_minor * scale * ellipseScale;
    const rot = el.azimuth_of_major_axis_deg - 90; // see app.js header comment on convention
    g.setAttribute("transform", `translate(${cx},${cy}) rotate(${rot})`);
    const ellipse = document.createElementNS(svgns, "ellipse");
    ellipse.setAttribute("rx", Math.max(rx, 2));
    ellipse.setAttribute("ry", Math.max(ry, 2));
    ellipse.setAttribute("fill", "none");
    ellipse.setAttribute("stroke", "#b3261e");
    ellipse.setAttribute("stroke-width", "1.5");
    g.appendChild(ellipse);
    world.appendChild(g);
  });

  svg.appendChild(world);
  applyViewTransform();
  renderLegend(ids.some((id) => pts[id].error_ellipse) ? [`ellipses magnified ${ellipseScale}× relative to the network — not true scale`] : []);
}

const OBS_COLORS = { distance: "#1b8a8a", azimuth: "#b3261e", angle: "#8a6d1b" };

function renderLegend(extraNotes) {
  const items = [
    ["Fixed point", "#103049", "square"],
    ["Free point", "#1b8a8a", "circle"],
    ["Distance obs.", OBS_COLORS.distance, "line"],
    ["Azimuth obs.", OBS_COLORS.azimuth, "line"],
    ["Angle obs.", OBS_COLORS.angle, "line"],
    ["Error ellipse (exaggerated)", "#b3261e", "line"],
  ];
  $("plotLegend").innerHTML =
    items.map(([label, color]) => `<span class="legend-item"><span class="legend-swatch" style="background:${color}"></span>${label}</span>`).join("") +
    extraNotes.map((n) => `<span class="legend-item">⚠ ${n}</span>`).join("");
}

$("ellipseScale").addEventListener("input", () => {
  $("ellipseScaleLabel").textContent = $("ellipseScale").value + "×";
  renderPlot();
});

// -- pan & zoom ---------------------------------------------------------

function applyViewTransform() {
  const world = $("networkPlot").querySelector("#worldGroup");
  if (world) world.setAttribute("transform", `translate(${plotView.tx},${plotView.ty}) scale(${plotView.scale})`);
}

$("resetViewBtn").addEventListener("click", () => {
  plotView.scale = 1; plotView.tx = 0; plotView.ty = 0;
  applyViewTransform();
});

(function setupPanZoom() {
  const svg = $("networkPlot");
  let dragging = false, lastX = 0, lastY = 0;

  svg.addEventListener("wheel", (e) => {
    e.preventDefault();
    const rect = svg.getBoundingClientRect();
    const mx = (e.clientX - rect.left) / rect.width * 800;
    const my = (e.clientY - rect.top) / rect.height * 600;
    const factor = e.deltaY < 0 ? 1.1 : 0.9;
    const newScale = Math.min(Math.max(plotView.scale * factor, 0.2), 20);
    // Keep the point under the cursor stationary while zooming.
    plotView.tx = mx - (mx - plotView.tx) * (newScale / plotView.scale);
    plotView.ty = my - (my - plotView.ty) * (newScale / plotView.scale);
    plotView.scale = newScale;
    applyViewTransform();
  }, { passive: false });

  svg.addEventListener("mousedown", (e) => {
    dragging = true; lastX = e.clientX; lastY = e.clientY;
    svg.classList.add("dragging");
  });
  window.addEventListener("mousemove", (e) => {
    if (!dragging) return;
    const rect = svg.getBoundingClientRect();
    const dx = (e.clientX - lastX) / rect.width * 800;
    const dy = (e.clientY - lastY) / rect.height * 600;
    plotView.tx += dx; plotView.ty += dy;
    lastX = e.clientX; lastY = e.clientY;
    applyViewTransform();
  });
  window.addEventListener("mouseup", () => { dragging = false; svg.classList.remove("dragging"); });
})();

// Initial render.
renderPointsTable();
renderObsTables();
renderPlot();
