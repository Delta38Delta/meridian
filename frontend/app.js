// Meridian frontend -- vanilla JS, no build step. Talks to the FastAPI
// backend under /api/*. State lives in `state`; every mutation goes
// through the render* functions so the DOM never drifts from the data.

// Single source of truth for the version shown in both the page <title>
// and the topbar's "#appVersion" span below -- no templating/build step
// here, so bump this AND desktop/meridian.spec's two "1.7.6.3" strings
// together on every release (see "Build the Mac app" in README.md).
const MERIDIAN_VERSION = "1.7.6.3";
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
  lastLevelFailure: null, // why the chi-square test failed: { lines, suspects }
};

const $ = (id) => document.getElementById(id);

// ---------------------------------------------------------------------
// Project settings (Settings screen) -- set once, sent with every adjustment
// run (2D and leveling). The inputs stay in the DOM across show/hide
// (see showScreen below), so there is no separate copy of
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

// Four screens: settings -> import -> 2D network or leveling. `settingsNext`
// is where the settings screen's button leads: back to the 2D network or
// leveling if that is where the user came from, otherwise on to importing.
const SCREENS = { settings: "startPageWrap", import: "importPage", network: "mainApp", leveling: "levelPage" };
const BACK_TO = { network: "← Back to 2D network", leveling: "← Back to leveling" };
let screen = "settings";
let settingsNext = "import";

function showScreen(name) {
  if (name === screen) return;
  if (name === "settings") {
    settingsNext = screen;
    $("startContinueBtn").textContent = BACK_TO[screen] || "Continue →";
  }
  if (screen === "settings") applySettings();
  else renderPointsTable(); // the 2D and leveling screens show the same points: pick up edits made on the other
  screen = name;
  renderScreen();
  window.scrollTo(0, 0);
}

function renderScreen() {
  Object.entries(SCREENS).forEach(([name, id]) => { $(id).hidden = name !== screen; });
  document.querySelectorAll(".steps [data-screen]").forEach((b) => {
    if (b.dataset.screen === screen) b.setAttribute("aria-current", "step");
    else b.removeAttribute("aria-current");
  });
}

function applySettings() {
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
async function rerunIfSettingsChanged() {
  const now = JSON.stringify(allSettings());
  if (state.lastResult && state.lastRunSettings !== now) {
    state.lastResult = null;
    state.lastReport = "";
    $("resultsPanel").hidden = true;
    await runAdjustment();
  }
  if (state.lastLevelResult && state.lastLevelRunSettings !== now) {
    state.lastLevelResult = null;
    state.lastLevelReport = "";
    state.lastLevelFailure = null;
    $("levelResultsPanel").hidden = true;
    await runLevelAdjustment();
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

document.querySelectorAll(".steps [data-screen]").forEach((b) => b.addEventListener("click", () => showScreen(b.dataset.screen)));
$("startContinueBtn").addEventListener("click", () => showScreen(settingsNext));
$("importBackBtn").addEventListener("click", () => showScreen("settings"));
$("importContinueBtn").addEventListener("click", () => {
  const levelingOnly = state.levelObservations.length && !state.observations.length;
  showScreen(levelingOnly ? "leveling" : "network");
});
document.querySelectorAll(".edit-settings").forEach((b) => b.addEventListener("click", () => showScreen("settings")));
renderScreen();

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

function readFileAsBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result.slice(reader.result.indexOf(",") + 1));
    reader.onerror = reject;
    reader.readAsDataURL(file);
  });
}

// files: { points_csv, observations_csv } or { workbook_base64 }
async function mergeImport(files, sourceUnit = linearUnit()) {
  const resp = await fetch("/api/network/import", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      existing_points: existingPointsPayload(),
      existing_observations: existingObservationsPayload(),
      existing_level_observations: existingLevelObservationsPayload(),
      ...files,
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
  showImportNotice(body);
  renderPointsTable();
  renderObsTables();
  renderLevelObsTable();
  renderPlot();
  return true;
}

function showImportNotice(body) {
  const skipped = body.ignored_sheets.length ? ` Sheets not imported: ${body.ignored_sheets.join(", ")}.` : "";
  $("importNotice").textContent = addedText(body) + skipped;
}

function addedText(body) {
  const parts = [
    [body.new_points, "point", "points"],
    [body.new_observations, "2D observation", "2D observations"],
    [body.new_level_observations || [], "leveling row", "leveling rows"],
  ].filter(([rows]) => rows.length).map(([rows, one, many]) => `${rows.length} ${rows.length === 1 ? one : many}`);
  if (!parts.length) return "Nothing new: these points are already in your network.";
  const last = parts.pop();
  return `Added ${parts.length ? `${parts.join(", ")} and ` : ""}${last}.`;
}

function showImportErrors(errors) {
  $("importNotice").textContent = "";
  $("importErrors").textContent = errors.length ? "Import failed:\n" + errors.map((e) => "  - " + e).join("\n") : "";
}

// One or the other: choosing a workbook clears the CSVs, and the reverse.
$("workbookFile").addEventListener("change", (e) => {
  if (e.target.files.length) { $("pointsFile").value = ""; $("obsFile").value = ""; }
});
["pointsFile", "obsFile"].forEach((id) => $(id).addEventListener("change", (e) => {
  if (e.target.files.length) $("workbookFile").value = "";
}));

$("templateBtn").addEventListener("click", async () => {
  // The Mac app's window can't download files; its bridge opens a Save dialog instead.
  if (window.pywebview && window.pywebview.api && window.pywebview.api.save_template) {
    await window.pywebview.api.save_template();
    return;
  }
  const a = document.createElement("a");
  a.href = "/api/template";
  a.download = "meridian_template.xlsx";
  a.click();
});

$("importBtn").addEventListener("click", async () => {
  const wf = $("workbookFile").files[0];
  if (wf) {
    await mergeImport({ workbook_base64: await readFileAsBase64(wf) });
    return;
  }
  const pf = $("pointsFile").files[0];
  const of = $("obsFile").files[0];
  if (!pf && !of) {
    showImportErrors(["Choose an Excel workbook, a points CSV or an observations CSV first."]);
    return;
  }
  await mergeImport({
    points_csv: pf ? await readFileAsText(pf) : "",
    observations_csv: of ? await readFileAsText(of) : "",
  });
});

$("sampleBtn").addEventListener("click", async () => {
  if (!okToDiscardChanges()) return;
  const resp = await fetch("/api/example");
  if (!resp.ok) {
    showImportErrors(["Could not load the bundled sample project."]);
    return;
  }
  const { points_csv, observations_csv } = await resp.json();
  // "Load sample project" replaces the current network, same as before --
  // merging into an empty one reduces to a plain load.
  clearNetwork();
  await mergeImport({ points_csv, observations_csv }, "m"); // the sample files are in meters
  setProjectFile(null); // so Save can't write the sample over the project that was open
});

$("clearBtn").addEventListener("click", () => {
  if (okToDiscardLockedRows()) clearNetwork();
});

function clearNetwork() {
  state.points = [];
  state.observations = [];
  state.levelObservations = [];
  state.lastResult = null;
  state.lastReport = "";
  state.lastLevelResult = null;
  state.lastLevelReport = "";
  state.lastLevelFailure = null;
  showImportErrors([]);
  showTraverseErrors([]);
  $("traverseClosureResult").innerHTML = "";
  $("runErrors").textContent = "";
  $("resultsPanel").hidden = true;
  $("levelImportErrors").textContent = "";
  $("levelRunErrors").textContent = "";
  $("levelResultsPanel").hidden = true;
  renderPointsTable();
  renderObsTables();
  renderLevelObsTable();
  renderPlot();
}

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
  $("traverseNotice").textContent = "";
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
  $("traverseNotice").textContent = addedText(body);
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
    `<p class="hint" style="width:100%">Raw dead-reckoned closure, before any least-squares adjustment -- a quick field-style sanity check only. Run the full adjustment for the real result (residuals, chi-square, standardized-residual flags).</p>`;
}

// ---------------------------------------------------------------------
// Editable points / observations tables
// ---------------------------------------------------------------------

// ---------------------------------------------------------------------
// Moving rows. Each row has a handle to drag, or to move with the up and
// down arrow keys. Order never affects an adjustment, only how the rows
// are listed in the tables, results and reports. The rows around the moved
// one are shifted, never the moved row itself, so it keeps the pointer,
// the focus and anything typed into it.
// ---------------------------------------------------------------------

const MOVE_CELL = `<td class="move-cell"><button type="button" class="row-move" aria-label="Move row"
  title="Drag to move this row, or click it and press the up or down arrow key">&#10303;</button></td>`;
const rowItems = new WeakMap(); // table row -> its entry in state

function saveRowOrder(tbody, key) {
  const order = [...tbody.rows].map((row) => rowItems.get(row));
  const inTable = new Set(order);
  let next = 0; // the observation tables share one list, so refill only this table's places in it
  state[key] = state[key].map((item) => (inTable.has(item) ? order[next++] : item));
  renderPlot();
}

function wireRowMove(tr, item, key) {
  rowItems.set(tr, item);
  const handle = tr.querySelector(".row-move");

  handle.addEventListener("keydown", (e) => {
    const up = e.key === "ArrowUp";
    if (!up && e.key !== "ArrowDown") return;
    e.preventDefault();
    const other = up ? tr.previousElementSibling : tr.nextElementSibling;
    if (!other) return;
    if (up) tr.after(other); else tr.before(other);
    saveRowOrder(tr.parentElement, key);
    tr.scrollIntoView({ block: "nearest" });
  });

  handle.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    e.preventDefault();
    handle.focus();
    const tbody = tr.parentElement;
    const before = [...tbody.rows];
    const startY = e.clientY;
    let y = startY;
    let frame;
    const middle = (row) => { const r = row.getBoundingClientRect(); return r.top + r.height / 2; };
    const step = () => {
      if (y < Math.min(50, startY)) window.scrollBy(0, -10);
      else if (y > Math.max(window.innerHeight - 50, startY)) window.scrollBy(0, 10);
      while (tr.previousElementSibling && y < middle(tr.previousElementSibling)) tr.after(tr.previousElementSibling);
      while (tr.nextElementSibling && y > middle(tr.nextElementSibling)) tr.before(tr.nextElementSibling);
      frame = requestAnimationFrame(step);
    };
    const move = (ev) => { y = ev.clientY; };
    const finish = (keep) => {
      cancelAnimationFrame(frame);
      stop.abort();
      tr.classList.remove("row-moving");
      document.body.classList.remove("moving-row");
      if (!keep) tbody.append(...before);
      else if (before.some((row, i) => row !== tbody.rows[i])) saveRowOrder(tbody, key);
    };
    const stop = new AbortController();
    const on = (type, fn) => window.addEventListener(type, fn, { signal: stop.signal });
    on("pointermove", move);
    on("pointerup", (ev) => { y = ev.clientY; cancelAnimationFrame(frame); step(); finish(true); });
    on("pointercancel", () => finish(false));
    on("keydown", (ev) => { if (ev.key === "Escape") finish(false); });
    tr.classList.add("row-moving");
    document.body.classList.add("moving-row");
    step();
  });
}

// ---------------------------------------------------------------------
// Locking rows. A locked row can't be edited, unticked or deleted until it
// is unlocked. It is still used in the adjustment and can still be moved.
// The lock is only a guard in this window: it is never sent to the engine.
// ---------------------------------------------------------------------

const LOCK_BUTTON = `<button type="button" class="row-lock"></button>`;
const lockIcon = (locked) => `<svg viewBox="0 0 16 16" aria-hidden="true">
  <path d="M5 7V5a3 3 0 0 1 ${locked ? "6 0v2" : "5.8-1"}" fill="none" stroke="currentColor" stroke-width="1.5"/>
  <rect x="3" y="7" width="10" height="7" rx="1.5" fill="${locked ? "currentColor" : "none"}" stroke="currentColor" stroke-width="1.5"/></svg>`;

function showLock(button, locked, title) {
  button.innerHTML = lockIcon(locked);
  button.title = title;
  button.setAttribute("aria-label", title);
  button.setAttribute("aria-pressed", String(locked));
}

function showRowLock(tr) {
  const locked = !!rowItems.get(tr).locked;
  tr.classList.toggle("row-locked", locked);
  tr.querySelectorAll("[data-f]").forEach((el) => { el.disabled = locked || el.hasAttribute("data-unused"); });
  tr.querySelector(".row-delete").disabled = locked;
  showLock(tr.querySelector(".row-lock"), locked, locked ? "Unlock this row" : "Lock this row so it can't be changed or deleted");
}

function wireRowLock(tr, item) {
  // Fields that don't apply to this row are already disabled; unlocking must not enable them.
  tr.querySelectorAll("[data-f]:disabled").forEach((el) => el.setAttribute("data-unused", ""));
  showRowLock(tr);
  tr.querySelector(".row-lock").addEventListener("click", () => {
    item.locked = !item.locked;
    showRowLock(tr);
    showTableLock(tr.closest("table"));
  });
}

const allLocked = (rows) => rows.length > 0 && rows.every((row) => rowItems.get(row).locked);

function showTableLock(table) {
  const rows = [...table.tBodies[0].rows];
  const locked = allLocked(rows);
  const button = table.querySelector(".table-lock");
  button.hidden = !rows.length;
  showLock(button, locked, locked ? "Unlock every row in this table" : "Lock every row in this table");
}

document.querySelectorAll(".table-lock").forEach((button) => button.addEventListener("click", () => {
  const table = button.closest("table");
  const rows = [...table.tBodies[0].rows];
  const locked = !allLocked(rows);
  rows.forEach((row) => { rowItems.get(row).locked = locked; showRowLock(row); });
  showTableLock(table);
}));

function okToDiscardLockedRows() {
  const locked = [...state.points, ...state.observations, ...state.levelObservations].filter((item) => item.locked).length;
  return !locked || window.confirm(`${locked} locked ${locked === 1 ? "row" : "rows"} will be removed too. Continue?`);
}

function deleteItem(key, item) {
  state[key] = state[key].filter((other) => other !== item);
}

// The 2D and leveling screens each show the same points, with the columns
// that matter there.
const POINT_CELLS = {
  id: (p) => `<input value="${esc(p.id)}" data-f="id"/>`,
  northing: (p) => positionInput(p, "northing"),
  easting: (p) => positionInput(p, "easting"),
  elevation: (p) => `<input type="number" step="any" value="${showNum(p.elevation)}" data-f="elevation"
    title="Elevation (Z). Required for a benchmark (Elev. Kind = fixed on the Leveling screen). Never used by the 2D adjustment." placeholder="n/a"/>`,
  description: (p) => `<input value="${esc(p.description || "")}" data-f="description"/>`,
  kind: (p) => `<select data-f="kind">
      <option value="free" ${p.kind === "free" ? "selected" : ""}>free</option>
      <option value="fixed" ${p.kind === "fixed" ? "selected" : ""}>fixed</option>
    </select>`,
  std_dev: (p) => controlStdDevInput("std_dev", p.std_dev, p.kind === "fixed",
    "Control std dev (constrained adjustment). Leave blank to hold this point exactly. Only applies to fixed points."),
  elevation_kind: (p) => `<select data-f="elevation_kind" title="Fixed = benchmark. Blank: free if a leveling row uses this point. Independent of Kind on the 2D network screen.">
      <option value="" ${!p.elevation_kind ? "selected" : ""}>&ndash;</option>
      <option value="free" ${p.elevation_kind === "free" ? "selected" : ""}>free</option>
      <option value="fixed" ${p.elevation_kind === "fixed" ? "selected" : ""}>fixed</option>
    </select>`,
  elevation_std_dev: (p) => controlStdDevInput("elevation_std_dev", p.elevation_std_dev, p.elevation_kind === "fixed",
    "Benchmark std dev. Leave blank to hold this benchmark exactly. Only applies when Elev. Kind is fixed."),
};

function positionInput(p, field) {
  return `<input type="number" step="any" value="${showNum(p[field])}" data-f="${field}"
    title="Leave both Northing and Easting blank for a point used only for leveling." placeholder="n/a"/>`;
}

function controlStdDevInput(field, value, applies, title) {
  return `<input type="number" step="any" min="0" value="${showNum(value)}" data-f="${field}" title="${title}"
    placeholder="${applies ? "exact" : "n/a"}" ${applies ? "" : "disabled"}/>`;
}

function renderPointsTable() {
  renderPointRows("pointsTable", ["id", "northing", "easting", "elevation", "description", "kind", "std_dev"]);
  renderPointRows("levelPointsTable", ["id", "elevation", "elevation_kind", "elevation_std_dev", "description"]);
}

// Deleting a point removes it from both screens, so say so when the other one uses it.
function okToDeletePoint(p, tableId) {
  const usedBy = (rows) => rows.some((o) => p.id && [o.from_point, o.to_point, o.at_point].includes(p.id));
  const other = tableId === "pointsTable"
    ? (p.elevation_kind || usedBy(state.levelObservations)) && "leveling network"
    : (hasPosition(p) || usedBy(state.observations)) && "2D network";
  return !other || window.confirm(`${p.id || "This point"} is also in the ${other}. Delete it from both?`);
}

function renderPointRows(tableId, columns) {
  const tbody = $(tableId).querySelector("tbody");
  tbody.innerHTML = "";
  state.points.forEach((p) => {
    const tr = document.createElement("tr");
    tr.innerHTML = `
      ${MOVE_CELL}
      ${columns.map((c) => `<td>${POINT_CELLS[c](p)}</td>`).join("")}
      <td class="row-actions">${LOCK_BUTTON}<button class="row-delete" title="Delete point">&times;</button></td>
    `;
    wireRowMove(tr, p, "points");
    wireRowLock(tr, p);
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
      if (!okToDeletePoint(p, tableId)) return;
      deleteItem("points", p);
      renderPointsTable();
      renderPlot();
    });
    tbody.appendChild(tr);
  });
  showTableLock(tbody.parentElement);
}

// Decimal degrees <-> "DDD-MM-SS.ss" (at least two digits for the degrees,
// per survey convention). Mirrors engine/angles.py's parse_angle_value()
// and engine/project.py's format_dms() exactly -- see those for why.
function parseAngleOrDecimal(raw) {
  let s = (raw ?? "").toString().trim();
  if (!s) throw new Error("empty angle value");
  // A word processor/PDF's "smart" typography, or macOS's own text
  // substitution inside a WKWebView-based text field (which the packaged
  // desktop app uses), can silently turn a typed "-" into an en dash, em
  // dash, or true minus sign -- normalize all of these to a plain hyphen
  // first, so "234–11–34" parses exactly like "234-11-34" instead of
  // failing as "not a valid angle" (mirrors engine/angles.py's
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
  if (nums[1] >= 60 || nums[2] >= 60) {
    throw new Error(`angle value '${raw}' has minutes or seconds of 60 or more`);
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
  return `${negative ? "-" : ""}${pad(deg, 2)}-${pad(minutes, 2)}-${seconds.toFixed(2).padStart(5, "0")}`;
}

function obsAngleFieldIsDms() {
  return $("projAngularUnit").value === "dms";
}

// Shared row body for the three per-type Observations tables: ID, Note,
// Use (untick to disable), and the row-delete button are the same
// everywhere; `fields` supplies the type-specific cells in between.
function obsRowHtml(o, fields) {
  return `
    ${MOVE_CELL}
    <td class="use-cell"><input type="checkbox" data-f="enabled" ${o.enabled === false ? "" : "checked"} title="Untick to exclude this observation from the adjustment without deleting it"/></td>
    <td><input value="${esc(o.id)}" data-f="id"/></td>
    ${fields}
    <td><input value="${esc(o.note || "")}" data-f="note"/></td>
    <td class="row-actions">${LOCK_BUTTON}<button class="row-delete" title="Delete observation">&times;</button></td>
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

function wireObsRow(tr, o, { angleValue = false } = {}) {
  wireRowMove(tr, o, "observations");
  wireRowLock(tr, o);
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
      renderPlot();
    });
  });
  tr.querySelector(".row-delete").addEventListener("click", () => {
    deleteItem("observations", o);
    renderObsTables();
    renderPlot();
  });
}

function renderObsTables() {
  const angleBody = $("angleObsTable").querySelector("tbody");
  const distBody = $("distanceObsTable").querySelector("tbody");
  const azBody = $("azimuthObsTable").querySelector("tbody");
  angleBody.innerHTML = ""; distBody.innerHTML = ""; azBody.innerHTML = "";

  state.observations.forEach((o) => {
    const tr = document.createElement("tr");
    if (o.obs_type === "angle") {
      tr.innerHTML = obsRowHtml(o, `
        <td><input value="${esc(o.from_point)}" data-f="from_point" title="station (instrument setup)"/></td>
        <td><input value="${esc(o.to_point)}" data-f="to_point" title="backsight"/></td>
        <td><input value="${esc(o.at_point || "")}" data-f="at_point" title="foresight"/></td>
        <td>${obsAngleValueCell(o)}</td>
        <td><input type="number" step="any" value="${showNum(o.std_dev)}" data-f="std_dev" placeholder="(project default)"/></td>
      `);
      wireObsRow(tr, o, { angleValue: true });
      angleBody.appendChild(tr);
    } else if (o.obs_type === "distance") {
      tr.innerHTML = obsRowHtml(o, `
        <td><input value="${esc(o.from_point)}" data-f="from_point"/></td>
        <td><input value="${esc(o.to_point)}" data-f="to_point"/></td>
        <td><input type="number" step="any" value="${showNum(o.value)}" data-f="value"/></td>
        <td><input type="number" step="any" value="${showNum(o.std_dev)}" data-f="std_dev" placeholder="(project default)"/></td>
      `);
      wireObsRow(tr, o);
      distBody.appendChild(tr);
    } else { // azimuth
      tr.innerHTML = obsRowHtml(o, `
        <td><input value="${esc(o.from_point)}" data-f="from_point"/></td>
        <td><input value="${esc(o.to_point)}" data-f="to_point"/></td>
        <td>${obsAngleValueCell(o)}</td>
        <td><input type="number" step="any" value="${showNum(o.std_dev)}" data-f="std_dev" placeholder="(project default)"/></td>
      `);
      wireObsRow(tr, o, { angleValue: true });
      azBody.appendChild(tr);
    }
  });
  [angleBody, distBody, azBody].forEach((body) => showTableLock(body.parentElement));
}

// ---------------------------------------------------------------------
// Leveling network (1D) -- separate adjustment, see engine/leveling.py
// ---------------------------------------------------------------------

function renderLevelObsTable() {
  const tbody = $("levelObsTable").querySelector("tbody");
  tbody.innerHTML = "";
  state.levelObservations.forEach((o) => {
    const tr = document.createElement("tr");
    tr.innerHTML = `
      ${MOVE_CELL}
      <td class="use-cell"><input type="checkbox" data-f="enabled" ${o.enabled === false ? "" : "checked"} title="Untick to exclude this observation from the adjustment without deleting it"/></td>
      <td><input value="${esc(o.id)}" data-f="id"/></td>
      <td><input value="${esc(o.from_point)}" data-f="from_point"/></td>
      <td><input value="${esc(o.to_point)}" data-f="to_point"/></td>
      <td><input type="number" step="any" value="${showNum(o.value)}" data-f="value"/></td>
      <td><input type="number" step="any" value="${showNum(o.std_dev)}" data-f="std_dev" placeholder="(project default)"/></td>
      <td><input value="${esc(o.note || "")}" data-f="note"/></td>
      <td class="row-actions">${LOCK_BUTTON}<button class="row-delete" title="Delete level observation">&times;</button></td>
    `;
    wireRowMove(tr, o, "levelObservations");
    wireRowLock(tr, o);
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
        else renderPlot();
      });
    });
    tr.querySelector(".row-delete").addEventListener("click", () => {
      deleteItem("levelObservations", o);
      renderLevelObsTable();
    });
    tbody.appendChild(tr);
  });
  showTableLock(tbody.parentElement);
  renderPlot();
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
    options: buildOptionsPayload(),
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
  state.lastLevelFailure = body.failure;
  renderLevelResults(body.result, body.failure);
  renderPlot();
}

function renderLevelResults(result, failure) {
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
    .join("") + chiSquareNoteHtml(result.chi_square_test, failure, "std devs");

  renderLevelResultsPointsTable(result);
  renderLevelResultsObsTable(result, failure);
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
      <td>${escHtml(pid)}</td><td>${kindLabel}</td>
      <td>${fmt(p.elevation, 4)}</td><td>${p.correction != null ? fmt(p.correction, 4) : "n/a"}</td>
      <td>${fmt(p.std_dev, 4)}</td>
    `;
    tbody.appendChild(tr);
  });
}

function renderLevelResultsObsTable(result, failure) {
  const table = $("levelResultsObsTable");
  table.querySelector("thead").innerHTML = `
    <tr><th>ID</th><th>Observed</th><th>Computed</th><th>Residual</th><th title="Residual ÷ std dev">StdRes</th><th>Flag</th></tr>`;
  const tbody = table.querySelector("tbody");
  tbody.innerHTML = "";
  (result.observations || []).forEach((o) => {
    const sr = o.standardized_residual;
    const tr = document.createElement("tr");
    if (o.enabled === false) {
      tr.className = "obs-disabled";
      tr.innerHTML = `
        <td>${escHtml(o.id)}</td>
        <td>${fmt(o.observed_value, 5)}</td><td>${fmt(o.computed_value, 5)}</td><td>${fmt(o.residual, 5)}</td>
        <td>n/a</td>
        <td><span class="flag-pill flag-pill-muted">EXCLUDED (not used)</span></td>
      `;
      tbody.appendChild(tr);
      return;
    }
    if (flagPills(o, failure)) tr.className = "flagged";
    tr.innerHTML = `
      <td>${escHtml(o.id)}</td>
      <td>${fmt(o.observed_value, 5)}</td><td>${fmt(o.computed_value, 5)}</td><td>${fmt(o.residual, 5)}</td>
      <td>${sr && sr.standardized_value != null ? fmt(sr.standardized_value, 2) : "n/a"}</td>
      <td>${flagPills(o, failure)}</td>
    `;
    tbody.appendChild(tr);
  });
}

$("exportLevelReportBtn").addEventListener("click", () => {
  if (!state.lastLevelReport) return;
  showReport("Meridian Leveling Adjustment Report", "leveling_adjustment_report.txt", state.lastLevelReport);
});

function esc(s) {
  return String(s).replace(/&/g, "&amp;").replace(/"/g, "&quot;");
}

function escHtml(s) {
  return String(s)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}

function addPoint(position) {
  state.points.push({
    id: `P${state.points.length + 1}`, northing: position, easting: position, elevation: null, description: "",
    kind: "free", std_dev: null, elevation_kind: null, elevation_std_dev: null,
  });
  renderPointsTable();
}
$("addPointBtn").addEventListener("click", () => addPoint(0));
$("addLevelPointBtn").addEventListener("click", () => addPoint(null)); // leveling needs no horizontal position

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
  renderResults(body.result, body.failure);
  renderPlot();
}

function renderResults(result, failure) {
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
    .join("") + chiSquareNoteHtml(result.chi_square_test, failure);

  renderResultsPointsTable(result);
  renderResultsObsTable(result, failure);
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
      <td>${escHtml(pid)}</td><td>${kindLabel}</td>
      <td>${fmt(p.easting, 4)}</td><td>${fmt(p.northing, 4)}</td>
      <td>${fmt(p.correction_e, 4)}</td><td>${fmt(p.correction_n, 4)}</td>
      <td>${fmt(p.std_dev_e, 4)}</td><td>${fmt(p.std_dev_n, 4)}</td>
      ${hasEllipse ? `<td>${el ? fmt(el.semi_major, 4) : ""}</td><td>${el ? fmt(el.semi_minor, 4) : ""}</td><td>${el ? fmtAngle(el.azimuth_of_major_axis_deg, 2) : ""}</td>` : ""}
    `;
    tbody.appendChild(tr);
  });
}

function renderResultsObsTable(result, failure) {
  const table = $("resultsObsTable");
  table.querySelector("thead").innerHTML = `
    <tr><th>ID</th><th>Type</th><th>Observed</th><th>Computed</th><th>Residual</th><th title="Residual ÷ std dev">StdRes</th><th>Flag</th></tr>`;
  const tbody = table.querySelector("tbody");
  tbody.innerHTML = "";
  (result.observations || []).forEach((o) => {
    const sr = o.standardized_residual;
    const tr = document.createElement("tr");
    if (o.enabled === false) {
      tr.className = "obs-disabled";
      tr.innerHTML = `
        <td>${escHtml(o.id)}</td><td>${o.obs_type}</td>
        <td>${fmtObs(o, "observed_value")}</td><td>${fmtObs(o, "computed_value")}</td><td>${fmtObs(o, "residual")}</td>
        <td>n/a</td>
        <td><span class="flag-pill flag-pill-muted">EXCLUDED (not used)</span></td>
      `;
      tbody.appendChild(tr);
      return;
    }
    if (flagPills(o, failure)) tr.className = "flagged";
    tr.innerHTML = `
      <td>${escHtml(o.id)}</td><td>${o.obs_type}</td>
      <td>${fmtObs(o, "observed_value")}</td><td>${fmtObs(o, "computed_value")}</td><td>${fmtObs(o, "residual")}</td>
      <td>${sr && sr.standardized_value != null ? fmt(sr.standardized_value, 2) : "n/a"}</td>
      <td>${flagPills(o, failure)}</td>
    `;
    tbody.appendChild(tr);
  });
}

// Mirrors engine/report.py's _chi_square_verdict(). "FAILED" alone reads as
// "something is wrong", but failing low means the data fit better than claimed.
function chiSquareVerdict(cs, scaled = "std devs and ellipses") {
  const range = `Statistic ${fmt(cs.statistic, 2)}, expected between ${fmt(cs.lower_critical, 2)} and ${fmt(cs.upper_critical, 2)}.`;
  if (cs.passed) return { label: "PASSED", note: `${range} The residuals agree with the std devs you entered, so the ${scaled} below are not scaled.` };
  if (cs.statistic < cs.lower_critical) {
    return { label: "FAILED LOW", note: `The ${scaled} below are not scaled.` };
  }
  return { label: "FAILED HIGH", note: `The ${scaled} below have been scaled up to match.` };
}

// `failure` is the API's explanation of a failed test, the same text the report shows.
function chiSquareNoteHtml(cs, failure, scaled) {
  if (!cs || !cs.applicable) return "";
  const { note } = chiSquareVerdict(cs, scaled);
  if (!failure || !failure.lines.length) return `<p class="chi-note">${note}</p>`;
  return `<p class="chi-note"><strong>Why the test failed</strong><br>${[...failure.lines, note].map(escHtml).join("<br>")}</p>`;
}

function flagPills(o, failure) {
  const suspects = (failure && failure.suspects) || [];
  const pills = [];
  if (o.standardized_residual && o.standardized_residual.flagged) pills.push("FLAGGED");
  if (suspects.includes(o.id)) pills.push(suspects.length === 1 ? "MOST LIKELY CAUSE" : "POSSIBLE CAUSE");
  return pills.map((p) => `<span class="flag-pill">${p}</span>`).join(" ");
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

function downloadText(filename, text, type = "text/plain") {
  const blob = new Blob([text], { type });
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

const SVG_NS = "http://www.w3.org/2000/svg";
const PLOT_W = 800, PLOT_H = 600;

function hasPosition(p) {
  return p.easting != null && p.northing != null;
}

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

// Leveling rows whose two points are both in the Points table.
function levelEdges() {
  const known = new Set(state.points.map((p) => p.id));
  return state.levelObservations.filter(
    (o) => o.from_point !== o.to_point && known.has(o.from_point) && known.has(o.to_point)
  );
}

function renderPlot() {
  renderMap();
  renderLevelPlot();
}

// Spread the points around an oval in table order, starting top left (so
// four points sit at the corners of a rectangle), then swap pairs while
// that shortens the lines. The positions mean nothing.
function levelDiagramOrder(ids, edges) {
  const order = [...ids], n = order.length;
  if (n > 40) return order;
  const at = Object.fromEntries(order.map((id, i) => [id, i]));
  const length = () => edges.reduce((sum, o) => {
    const d = Math.abs(at[o.from_point] - at[o.to_point]);
    return sum + Math.min(d, n - d);
  }, 0);
  const swap = (i, j) => {
    [order[i], order[j]] = [order[j], order[i]];
    at[order[i]] = i; at[order[j]] = j;
  };
  let best = length();
  for (let improved = true; improved;) {
    improved = false;
    for (let i = 0; i < n; i++) {
      for (let j = i + 1; j < n; j++) {
        swap(i, j);
        const now = length();
        if (now < best) { best = now; improved = true; } else swap(i, j);
      }
    }
  }
  return order;
}

// Easting/Northing -> plot coordinates, fitted inside the margins, north up.
function fitToPlot(points, marginX, marginY) {
  const es = points.map((p) => p.easting), ns = points.map((p) => p.northing);
  const minE = Math.min(...es), minN = Math.min(...ns);
  const scale = Math.min(
    (PLOT_W - 2 * marginX) / Math.max(Math.max(...es) - minE, 1e-6),
    (PLOT_H - 2 * marginY) / Math.max(Math.max(...ns) - minN, 1e-6)
  );
  const toScreen = (e, n) => [marginX + (e - minE) * scale, PLOT_H - marginY - (n - minN) * scale];
  toScreen.scale = scale;
  return toScreen;
}

function svgEl(name, attrs, text) {
  const el = document.createElementNS(SVG_NS, name);
  Object.entries(attrs).forEach(([k, v]) => el.setAttribute(k, v));
  if (text != null) el.textContent = text;
  return el;
}

// Where to draw each leveled point: at its Northing/Easting when they all
// have one of their own, otherwise spread around an oval.
function levelPositions(points, edges) {
  const byId = worldPoints();
  const placed = points.map((p) => byId[p.id]);
  const spots = new Set(placed.map((p) => `${p.easting},${p.northing}`));
  if (placed.every(hasPosition) && spots.size === points.length && points.length > 1) {
    const toScreen = fitToPlot(placed, 110, 60);
    return { pos: Object.fromEntries(placed.map((p) => [p.id, toScreen(p.easting, p.northing)])), toScale: true };
  }
  const n = points.length;
  const start = -Math.PI / 2 - Math.PI / n;
  const pos = {};
  levelDiagramOrder(points.map((p) => p.id), edges).forEach((id, i) => {
    const angle = start + (2 * Math.PI * i) / n;
    pos[id] = [PLOT_W / 2 + 290 * Math.cos(angle), PLOT_H / 2 + 230 * Math.sin(angle)];
  });
  return { pos, toScale: false };
}

function renderLevelPlot() {
  const edges = levelEdges();
  const leveled = new Set(edges.flatMap((o) => [o.from_point, o.to_point]));
  const points = state.points.filter((p) => p.id && (leveled.has(p.id) || p.elevation_kind));
  if (!points.length) {
    levelPlot.draw(svgEl("text", { x: PLOT_W / 2, y: PLOT_H / 2, "text-anchor": "middle", "font-size": 14, fill: "#5c6b73" },
      "Add points and leveling rows to see the network here."));
    setLegend("levelPlotLegend", [], []);
    return;
  }
  const { pos, toScale } = levelPositions(points, edges);
  const suspects = (state.lastLevelFailure && state.lastLevelFailure.suspects) || [];
  const world = svgEl("g", {});

  const seen = {}; // repeated runs between the same two points: spread their labels along the line
  edges.forEach((o) => {
    const [x1, y1] = pos[o.from_point], [x2, y2] = pos[o.to_point];
    const off = o.enabled === false;
    const color = off ? UNUSED_COLOR : suspects.includes(o.id) ? "#b3261e" : OBS_COLORS.leveling;
    const line = { x1, y1, x2, y2, stroke: color, "stroke-width": color === "#b3261e" ? 3 : 1.6 };
    if (off) line["stroke-dasharray"] = "5 5";
    world.appendChild(svgEl("line", line));

    const pair = [o.from_point, o.to_point].sort().join("\n");
    const k = (seen[pair] = (seen[pair] || 0) + 1);
    const forward = o.from_point < o.to_point;
    const along = Math.min(0.34 + 0.14 * (k - 1), 0.9); // off-centre, so crossing lines don't share a spot
    const t = k > 1 && !forward ? 1 - along : along;
    const x = x1 + (x2 - x1) * t, y = y1 + (y2 - y1) * t;
    const deg = (Math.atan2(y2 - y1, x2 - x1) * 180) / Math.PI;
    world.appendChild(svgEl("path", {
      d: "M8,0 L-6,-5 L-6,5 Z", fill: color, transform: `translate(${x},${y}) rotate(${deg})`,
    }));
    const value = Number.isFinite(o.value) ? `${o.value > 0 ? "+" : ""}${o.value.toFixed(4).replace(/0$/, "")}` : "";
    world.appendChild(svgEl("text", {
      x: x + 10, y: y - 10, "font-size": 12, fill: color,
      stroke: "#fcfdfd", "stroke-width": 4, "paint-order": "stroke",
    }, `${o.id}  ${value}`));
  });

  const adjusted = (state.lastLevelResult && state.lastLevelResult.points) || {};
  points.forEach((p) => {
    const [x, y] = pos[p.id];
    world.appendChild(pointMarker(x, y, p.elevation_kind === "fixed"));
    const elevation = adjusted[p.id] ? adjusted[p.id].elevation : p.elevation;
    // Labels go on the outer side of the oval, clear of the lines.
    const dx = x - PLOT_W / 2, above = y < PLOT_H / 2;
    const beside = Math.abs(dx) > 100;
    const at = {
      x: x + (beside ? Math.sign(dx) * 12 : 0),
      "text-anchor": !beside ? "middle" : dx < 0 ? "end" : "start",
      fill: "#1a2228", stroke: "#fcfdfd", "stroke-width": 4, "paint-order": "stroke",
    };
    const top = beside ? y - 3 : above ? y - 27 : y + 22;
    world.appendChild(svgEl("text", { ...at, y: top, "font-size": 14, "font-weight": 600 }, p.id));
    if (elevation != null && elevation !== "") {
      world.appendChild(svgEl("text", { ...at, y: top + 15, "font-size": 12 },
        `${Number(elevation).toFixed(4)} ${linearUnit()}`));
    }
  });

  levelPlot.draw(world);
  setLegend("levelPlotLegend", [
    ["Fixed benchmark", "#103049"], ["Free point", "#1b8a8a"],
    ["Leveling run (arrow: From → To)", OBS_COLORS.leveling],
    ...(suspects.length ? [["Likely cause of the failed test", "#b3261e"]] : []),
    ...(edges.some((o) => o.enabled === false) ? [["Not used", UNUSED_COLOR]] : []),
  ], toScale ? [] : ["Diagram only: positions are not to scale"]);
}

function pointMarker(x, y, fixed) {
  return fixed
    ? svgEl("rect", { x: x - 5, y: y - 5, width: 10, height: 10, fill: "#103049" })
    : svgEl("circle", { cx: x, cy: y, r: 4, fill: "#1b8a8a" });
}

const UNUSED_COLOR = "#9aa5ad";

// Arrowhead part way along a sight, pointing From -> To.
function drawLineArrow(group, [x1, y1], [x2, y2], along, color) {
  const length = Math.hypot(x2 - x1, y2 - y1);
  if (length < 1) return;
  const size = Math.min(1, length / 80);
  const deg = (Math.atan2(y2 - y1, x2 - x1) * 180) / Math.PI;
  group.appendChild(svgEl("path", {
    d: "M6,0 L-5,-4 L-5,4 Z", fill: color,
    transform: `translate(${x1 + (x2 - x1) * along},${y1 + (y2 - y1) * along}) rotate(${deg}) scale(${size})`,
  }));
}

// Curved arrow around the station, clockwise from backsight to foresight.
// Screen y runs down, so an increasing screen angle is clockwise.
function drawAngleArrow(group, [x, y], backsight, foresight, radius, color) {
  const legs = [backsight, foresight].map(([px, py]) => Math.hypot(px - x, py - y));
  const r = Math.min(radius, 0.4 * Math.min(...legs));
  if (r < 2) return;
  const start = Math.atan2(backsight[1] - y, backsight[0] - x);
  const end = Math.atan2(foresight[1] - y, foresight[0] - x);
  const turn = (end - start + 4 * Math.PI) % (2 * Math.PI);
  const head = Math.min(8, r / 2, r * turn * 0.6); // arrowhead length, measured along the arc
  if (head < 0.5) return;
  const at = (a) => `${x + r * Math.cos(a)},${y + r * Math.sin(a)}`;
  const base = start + turn - head / r;
  group.appendChild(svgEl("path", {
    d: `M${at(start)} A${r},${r} 0 ${base - start > Math.PI ? 1 : 0} 1 ${at(base)}`,
    fill: "none", stroke: color, "stroke-width": 1.4,
  }));
  const deg = ((start + turn - head / (2 * r)) * 180) / Math.PI + 90;
  group.appendChild(svgEl("path", {
    d: `M0,0 L${-head},${-head * 0.45} L${-head},${head * 0.45} Z`, fill: color,
    transform: `translate(${at(start + turn)}) rotate(${deg})`,
  }));
}

function renderMap() {
  const pts = worldPoints();
  // A point used only in the separate Leveling network (no Easting/Northing
  // at all -- see Point.easting in engine/model.py) has no horizontal
  // position to plot. Without this filter, its null coordinates coerce to 0
  // in the Math.min/max below and badly skew the plot's bounds for every
  // other point.
  const ids = Object.keys(pts).filter((id) => hasPosition(pts[id]));
  if (ids.length === 0) {
    mapPlot.draw(null);
    renderLegend([]);
    return;
  }

  const toScreen = fitToPlot(ids.map((id) => pts[id]), 50, 50);
  const scale = toScreen.scale;

  const svgns = SVG_NS;
  const world = document.createElementNS(svgns, "g");

  // Observation lines (drawn first, under the points).
  const obsGroup = document.createElementNS(svgns, "g");
  obsGroup.setAttribute("stroke-width", "1");
  const arrows = svgEl("g", {});
  const showArrows = $("showArrows").checked;
  const screenOf = (id) => (pts[id] && hasPosition(pts[id]) ? toScreen(pts[id].easting, pts[id].northing) : null);
  const anglesAt = {}; // how many angles are already drawn at each station
  state.observations.forEach((o) => {
    const color = o.enabled === false ? UNUSED_COLOR : OBS_COLORS[o.obs_type] || "#999";
    const from = screenOf(o.from_point), to = screenOf(o.to_point);
    const foresight = o.obs_type === "angle" ? screenOf(o.at_point) : null;
    [to, foresight].forEach((end) => {
      if (!from || !end) return;
      obsGroup.appendChild(svgEl("line", {
        x1: from[0], y1: from[1], x2: end[0], y2: end[1], stroke: color, "stroke-width": 1.1, opacity: 0.55,
      }));
    });
    if (!showArrows || !from || !to) return;
    if (o.obs_type !== "angle") {
      // Different spots, so a distance and an azimuth on the same line both show, in either direction.
      drawLineArrow(arrows, from, to, o.obs_type === "distance" ? 0.36 : 0.46, color);
    } else if (foresight) {
      const nth = (anglesAt[o.from_point] = (anglesAt[o.from_point] || 0) + 1);
      drawAngleArrow(arrows, from, to, foresight, 24 + 8 * (nth - 1), color);
    }
  });
  world.appendChild(obsGroup);
  world.appendChild(arrows);

  // Points (drawn before ellipses, so a small ellipse near marker size is
  // never fully hidden underneath an opaque point marker).
  ids.forEach((id) => {
    const p = pts[id];
    const [x, y] = toScreen(p.easting, p.northing);
    const g = document.createElementNS(svgns, "g");
    g.appendChild(pointMarker(x, y, p.kind === "fixed"));
    const label = document.createElementNS(svgns, "text");
    label.setAttribute("x", x + 8); label.setAttribute("y", y - 8);
    label.setAttribute("font-size", "12"); label.setAttribute("fill", "#1a2228");
    label.setAttribute("stroke", "#fcfdfd"); label.setAttribute("stroke-width", "3"); label.setAttribute("paint-order", "stroke");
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

  mapPlot.draw(world);
  renderLegend(ids.some((id) => pts[id].error_ellipse) ? [`ellipses magnified ${ellipseScale}× relative to the network — not true scale`] : []);
}

const OBS_COLORS = { distance: "#1b8a8a", azimuth: "#b3261e", angle: "#8a6d1b", leveling: "#6a4fb3" };

function renderLegend(extraNotes) {
  setLegend("plotLegend", [
    ["Fixed point", "#103049"],
    ["Free point", "#1b8a8a"],
    ["Distance (From → To)", OBS_COLORS.distance],
    ["Azimuth (From → To)", OBS_COLORS.azimuth],
    ["Angle (backsight → foresight)", OBS_COLORS.angle],
    ...(state.observations.some((o) => o.enabled === false) ? [["Not used", UNUSED_COLOR]] : []),
    ["Error ellipse (exaggerated)", "#b3261e"],
  ], extraNotes);
}

function setLegend(id, items, extraNotes) {
  $(id).innerHTML =
    items.map(([label, color]) => `<span class="legend-item"><span class="legend-swatch" style="background:${color}"></span>${label}</span>`).join("") +
    extraNotes.map((n) => `<span class="legend-item">⚠ ${escHtml(n)}</span>`).join("");
}

$("ellipseScale").addEventListener("input", () => {
  $("ellipseScaleLabel").textContent = $("ellipseScale").value + "×";
  renderPlot();
});

// -- pan & zoom ---------------------------------------------------------

function applyView({ svg, view }) {
  const world = svg.firstElementChild;
  if (world) world.setAttribute("transform", `translate(${view.tx},${view.ty}) scale(${view.scale})`);
}

function setupPlot(svgId, resetId) {
  const svg = $(svgId);
  const view = { scale: 1, tx: 0, ty: 0 };
  const plot = {
    svg, view,
    draw(world) { svg.replaceChildren(...(world ? [world] : [])); applyView(plot); },
  };
  let dragging = false, lastX = 0, lastY = 0;

  $(resetId).addEventListener("click", () => {
    Object.assign(view, { scale: 1, tx: 0, ty: 0 });
    applyView(plot);
  });
  svg.addEventListener("wheel", (e) => {
    e.preventDefault();
    const rect = svg.getBoundingClientRect();
    const mx = (e.clientX - rect.left) / rect.width * PLOT_W;
    const my = (e.clientY - rect.top) / rect.height * PLOT_H;
    const factor = e.deltaY < 0 ? 1.1 : 0.9;
    const newScale = Math.min(Math.max(view.scale * factor, 0.2), 20);
    // Keep the point under the cursor stationary while zooming.
    view.tx = mx - (mx - view.tx) * (newScale / view.scale);
    view.ty = my - (my - view.ty) * (newScale / view.scale);
    view.scale = newScale;
    applyView(plot);
  }, { passive: false });
  svg.addEventListener("mousedown", (e) => {
    dragging = true; lastX = e.clientX; lastY = e.clientY;
    svg.classList.add("dragging");
  });
  window.addEventListener("mousemove", (e) => {
    if (!dragging) return;
    const rect = svg.getBoundingClientRect();
    view.tx += (e.clientX - lastX) / rect.width * PLOT_W;
    view.ty += (e.clientY - lastY) / rect.height * PLOT_H;
    lastX = e.clientX; lastY = e.clientY;
    applyView(plot);
  });
  window.addEventListener("mouseup", () => { dragging = false; svg.classList.remove("dragging"); });
  return plot;
}

$("showArrows").addEventListener("change", renderPlot);
const mapPlot = setupPlot("networkPlot", "resetViewBtn");
const levelPlot = setupPlot("levelPlot", "resetLevelViewBtn");

// ---------------------------------------------------------------------
// Project files (.meridian) -- everything typed in: settings, points and
// observations, with their order, locks and unticked rows. Results are not
// saved; running again works them out from the data. engine/project_file.py
// describes the format and checks a file before it gets here.
// ---------------------------------------------------------------------

const SETTING_INPUTS = {
  project_name: "projName", linear_unit: "projLinearUnit", angular_display: "projAngularUnit",
  confidence_level: "projConfidence", chi_square_significance: "projChiSquare",
  coordinate_tolerance: "projCoordTol", max_iterations: "projMaxIter", flag_threshold: "optFlagThreshold",
  direction_std_dev_arcsec: "projDirectionArcsec", centering_std_dev: "projCenteringStdDev",
  distance_constant: "projDistConstant", distance_ppm: "projDistPpm",
  angle_arcsec: "projAngleArcsec", azimuth_arcsec: "projAzimuthArcsec", leveling_std_dev: "projLevelStdDev",
};

const readSettings = () =>
  Object.fromEntries(Object.entries(SETTING_INPUTS).map(([name, id]) => [name, $(id).value]));
const DEFAULT_SETTINGS = Object.fromEntries(Object.entries(SETTING_INPUTS).map(([name, id]) => {
  const el = $(id);
  return [name, el.tagName === "SELECT" ? [...el.options].find((o) => o.defaultSelected).value : el.defaultValue];
}));

function projectText() {
  const withLocks = (rows, items) => rows.map((row, i) => ({ ...row, locked: !!items[i].locked }));
  return JSON.stringify({
    format: "meridian-project",
    format_version: 1,
    saved_with: MERIDIAN_VERSION,
    settings: readSettings(),
    points: withLocks(existingPointsPayload(), state.points),
    observations: withLocks(existingObservationsPayload(), state.observations),
    level_observations: withLocks(existingLevelObservationsPayload(), state.levelObservations),
  }, null, 2) + "\n";
}

let projectFile = null; // the open file's name; null until first saved
let savedText = "";     // the project as last saved or opened
let unsaved = false;

// Only in the packaged Mac app, and only once its window has finished loading.
const macApp = () => window.pywebview && window.pywebview.api && window.pywebview.api.save_project && window.pywebview.api;

function setProjectFile(name, text = projectText()) {
  projectFile = name;
  savedText = text;
  if (!name && macApp()) macApp().forget_project();
  showProjectStatus(false);
}

function showProjectStatus(isUnsaved) {
  if (isUnsaved !== unsaved && macApp()) macApp().set_unsaved(isUnsaved);
  unsaved = isUnsaved;
  $("projectStatus").textContent = `${projectFile || "Untitled project"}${unsaved ? " \u2014 unsaved changes" : ""}`;
}

const checkUnsaved = () => showProjectStatus(projectText() !== savedText);

// Typing counts at once, before the field is left; the regular check picks up
// everything else (imports, moved rows, locks) and changes that were undone.
document.addEventListener("input", (e) => {
  if (e.target.matches("[data-f]") || Object.values(SETTING_INPUTS).includes(e.target.id)) showProjectStatus(true);
});
setInterval(() => {
  const el = document.activeElement;
  const typing = el && el.matches("input:not([type=checkbox])[data-f]");
  if (!typing) checkUnsaved();
}, 500);

const okToDiscardChanges = () => {
  finishTyping();
  checkUnsaved();
  return !unsaved || window.confirm("This project has unsaved changes. Continue without saving them?");
};

function finishTyping() {
  if (document.activeElement) document.activeElement.blur(); // a field's value is only taken when it is left
}

function showProjectErrors(title, errors) {
  $("projectErrors").textContent = errors.length ? `${title}\n${errors.map((e) => "  - " + e).join("\n")}` : "";
}

function loadProject(project, name) {
  clearNetwork();
  ["workbookFile", "pointsFile", "obsFile", "traverseFile"].forEach((id) => { $(id).value = ""; });
  Object.entries({ ...DEFAULT_SETTINGS, ...project.settings }).forEach(([key, value]) => { $(SETTING_INPUTS[key]).value = value; });
  currentLinearUnit = linearUnit(); // the numbers are already in this unit: nothing to convert
  unitSwitch = null;
  $("unitNotice").hidden = true;
  state.points = project.points;
  state.observations = project.observations.map(withArcsecStdDev);
  state.levelObservations = project.level_observations;
  renderUnitLabels();
  renderPointsTable();
  renderObsTables();
  renderLevelObsTable();
  renderPlot();
  $("resetViewBtn").click();
  $("resetLevelViewBtn").click();
  setProjectFile(name);
}

function goTo(name) {
  settingsNext = "import";
  $("startContinueBtn").textContent = "Continue \u2192";
  screen = name;
  renderScreen();
  window.scrollTo(0, 0);
}

function newProject() {
  if (!okToDiscardChanges()) return;
  showProjectErrors("", []);
  loadProject({ settings: {}, points: [], observations: [], level_observations: [] }, null);
  goTo("settings");
}

function showOpened(name, project) {
  loadProject(project, name);
  const levelingOnly = project.level_observations.length && !project.observations.length;
  goTo(levelingOnly ? "leveling" : "network");
}

async function openProject() {
  if (!macApp()) {
    $("projectFileInput").value = "";
    $("projectFileInput").click();
    return;
  }
  if (!okToDiscardChanges()) return;
  const opened = await macApp().open_project();
  if (!opened) return;
  showProjectErrors("Could not open the project:", opened.errors || []);
  if (!opened.errors) showOpened(opened.name, opened.project);
}

$("projectFileInput").addEventListener("change", async (e) => {
  const file = e.target.files[0];
  if (!file || !okToDiscardChanges()) return;
  const resp = await fetch("/api/project/read", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text: await readFileAsText(file) }),
  });
  const body = await resp.json();
  const errors = resp.ok ? [] : (body.detail && body.detail.errors) || ["The file could not be read."];
  showProjectErrors("Could not open the project:", errors);
  if (resp.ok) showOpened(file.name, body);
});

function suggestedFileName() {
  const name = $("projName").value.replace(/[\\/:*?"<>|]/g, "-").replace(/^[.\s]+/, "").trim();
  return projectFile || `${name || "Untitled"}.meridian`;
}

let saving = false;
async function saveProject(saveAs) {
  if (saving) return;
  finishTyping();
  if (document.querySelector("[data-f].field-error")) {
    showProjectErrors("Not saved:", ["An angle marked in red can't be read. Correct it, then save again."]);
    return;
  }
  const text = projectText();
  let saved;
  if (macApp()) {
    saving = true;
    try { saved = await macApp().save_project(suggestedFileName(), text, saveAs); } finally { saving = false; }
  } else {
    let name = suggestedFileName();
    if (saveAs) name = (window.prompt("Save the project as:", name) || "").trim();
    if (!name) return;
    if (!name.toLowerCase().endsWith(".meridian")) name += ".meridian";
    downloadText(name, text, "application/octet-stream");
    saved = { name };
  }
  if (!saved) return; // cancelled
  showProjectErrors("Not saved:", saved.errors || []);
  if (!saved.errors) {
    setProjectFile(saved.name, text);
    checkUnsaved();
  }
}

$("newProjectBtn").addEventListener("click", newProject);
$("openProjectBtn").addEventListener("click", openProject);
$("saveProjectBtn").addEventListener("click", () => saveProject(false));
$("saveAsProjectBtn").addEventListener("click", () => saveProject(true));

document.addEventListener("keydown", (e) => {
  if (!(/Mac/.test(navigator.platform) ? e.metaKey : e.ctrlKey) || e.altKey) return;
  const key = e.key.toLowerCase();
  const action = {
    s: () => saveProject(e.shiftKey),
    o: () => !e.shiftKey && openProject(),
    n: () => !e.shiftKey && macApp() && newProject(), // a browser keeps this one for its own new window
  }[key];
  if (!action || e.repeat) return;
  e.preventDefault();
  action();
});

// The Mac app asks for itself when it is quit (desktop/app.py, set_unsaved).
window.addEventListener("beforeunload", (e) => {
  if (unsaved && !macApp()) e.preventDefault();
});

// Initial render.
renderPointsTable();
renderObsTables();
renderPlot();
setProjectFile(null);
