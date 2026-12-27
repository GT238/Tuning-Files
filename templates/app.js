"use strict";

const state = { files: [], byPath: {}, usedBy: {}, tools: {}, q: "", maker: "all", type: "all", sort: "type", needsOnly: false, filesUrl: "/files/" };

const el = id => document.getElementById(id);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
}[c]));

function humanSize(b) {
  if (typeof b !== "number") return "—";
  if (b < 1024) return b + " B";
  const units = ["KB", "MB", "GB", "TB"];
  let i = -1, v = b;
  do { v /= 1024; i++; } while (v >= 1024 && i < units.length - 1);
  return (v >= 100 ? Math.round(v) : v.toFixed(1)) + " " + units[i];
}

const TYPE_LABELS = { stock: "Stock bin", tune: "Tuned bin", xdf: "XDF", tool: "Tool", doc: "Doc", other: "Other" };
function badge(t) {
  const label = TYPE_LABELS[t] || (t || "file");
  const cls = TYPE_LABELS[t] ? "t-" + t : "t-other";
  return `<span class="badge ${cls}">${esc(label)}</span>`;
}

function haystack(f) {
  return [f.name, f.path, f.manufacturer, f.ecu, f.module, f.os_id, f.cal_id,
          f.vehicle, f.engine, f.years, f.transmission, f.description, f.notes,
          f.author, f.source, (f.tags || []).join(" "), (f.aliases || []).join(" ")].join(" ").toLowerCase();
}

function filtered() {
  const tokens = state.q.toLowerCase().split(/\s+/).filter(Boolean);
  const typeMatch = f => {
    if (state.type === "all") return true;
    if (state.type === "bins") return f.type === "stock" || f.type === "tune";
    return f.type === state.type;
  };
  const out = state.files.filter(f => {
    if (state.maker !== "all" && f.manufacturer !== state.maker) return false;
    if (!typeMatch(f)) return false;
    if (state.needsOnly && !f.needs_metadata) return false;
    if (tokens.length && !tokens.every(t => haystack(f).includes(t))) return false;
    return true;
  });
  const coll = new Intl.Collator(undefined, { numeric: true, sensitivity: "base" });
  const sorts = {
    path:      (a, b) => coll.compare(a.path, b.path),
    type:      (a, b) => coll.compare(a.type, b.type) || coll.compare(a.path, b.path),
    "size-desc": (a, b) => b.size - a.size,
    "size-asc":  (a, b) => a.size - b.size,
    newest:    (a, b) => (b.modified || "").localeCompare(a.modified || ""),
  };
  return out.sort(sorts[state.sort] || sorts.path);
}

function refUrl(refPath) {
  const t = state.byPath[refPath];
  if (t) return t.download_url;
  return state.filesUrl + refPath.split("/").map(encodeURIComponent).join("/");
}

function chips(f) {
  let html = "";
  if (f.xdf) {
    const auto = f.xdf_suggested ? " (auto-linked by matching OS ID)" : "";
    html += ` <a class="xdf-link" href="${esc(refUrl(f.xdf))}" title="Compatible XDF definition${auto}">⧉ XDF</a>`;
  } else if (Array.isArray(f.xdf_candidates) && f.xdf_candidates.length) {
    html += ` <span class="xdf-link muted" title="Multiple XDF definitions exist for this OS ID - review in the repo and pick: ${esc(f.xdf_candidates.join(" | "))}">⧉ ${f.xdf_candidates.length} XDFs?</span>`;
  }
  for (const t of (f.tools || [])) {
    const tool = state.tools[t];
    if (tool) {
      // A tool from tools.yaml: its address is kept there, once, and links to the author's own page.
      const by = tool.by ? `, by ${tool.by}` : "";
      html += ` <a class="xdf-link" href="${esc(tool.url)}" target="_blank" rel="noopener"
        title="${esc(`${tool.name}${by}: ${tool.what || ""}\nOpens the author's page. All tools: see Tools at the bottom of this page.`)}">⛭ ${esc(tool.chip || tool.name)} ↗</a>`;
    } else if (/^https?:\/\//.test(t)) {
      html += ` <a class="xdf-link" href="${esc(t)}" target="_blank" rel="noopener" title="Related tool, on its author's site">⛭ tool ↗</a>`;
    } else {
      html += ` <a class="xdf-link" href="${esc(refUrl(t))}" title="Related tool: ${esc(t.split("/").pop())}">⛭ tool</a>`;
    }
  }
  return html;
}

// The Tools section: every tool in tools.yaml, described once.
function renderTools(tools) {
  const list = el("tools-list");
  if (!list) return;
  if (!tools.length) {
    el("tools").hidden = true;
    return;
  }
  list.innerHTML = tools.map(t => `<li><a href="${esc(t.url)}" target="_blank" rel="noopener">${esc(t.name)}</a>${
    t.by ? ` <span class="sub">by ${esc(t.by)}${t.license ? ", " + esc(t.license) : ""}</span>` : (t.license ? ` <span class="sub">${esc(t.license)}</span>` : "")
  }<br>${esc(t.what || "")}</li>`).join("");
}

// What PCM Hammer's own file check said about a bin. This is not a test on a car: nothing here says a file was ever used.
function checkNote(f) {
  if (f.type !== "stock" && f.type !== "tune") return "";
  const when = f.file_check_date ? ` on ${f.file_check_date}` : "";
  const status = {
    valid: ["chk-valid", "✓ file check: valid", `PCM Hammer's file check${when}: a recognised image with correct checksums. Does not mean the file has been tested on a car.`],
    invalid: ["chk-invalid", "✗ fails file check", `PCM Hammer's file check${when} rejects this file. Do not flash it.`],
    "not-supported": ["chk-na", "not checkable", `PCM Hammer does not check this kind of file${when}, so its soundness is unknown.`],
  }[f.file_check];
  // A file with no file check result still shows what the other checks found (CVN, VIN).
  const badge = status ? `<span class="badge ${status[0]}" title="${esc(status[2])}">${status[1]}</span>` : "";
  const rest = `${cvnNote(f)} ${vinNote(f)}`.trim();
  if (!badge && !rest) return "";
  return `<div class="sub">${badge} ${rest} ${(f.reports || []).length ? "" : '<span class="untested">not tested on a car</span>'}</div>`;
}

// What the BIN's own VIN says (vin.py, spec/vin_rules.json): make, model year and engine, against the vehicle, years and engine on the entry.
// The VIN's serial number (last 6 characters) is never published: only these facts and the VIN with the serial masked.
function vinNote(f) {
  if (f.vin_check !== "match" && f.vin_check !== "mismatch") return "";
  const says = f.vin_says || {};
  const facts = [says.year, says.division, says.engine].filter(Boolean).join(" ") + (f.vin_masked ? " (VIN " + f.vin_masked + ")" : "");
  if (f.vin_check === "match") {
    return `<span class="badge chk-valid" title="${esc("The VIN inside the file says: " + facts + ".\nThat agrees with this entry's vehicle, years and engine.\nA VIN shows which vehicle the PCM came from, not that the calibration is stock.")}">✓ VIN matches</span>`;
  }
  const lines = (f.vin_problems || []).map(p =>
    `${p.field}: entry says "${p.entry}", the VIN says ${p.vin_says}${p.calibration ? " (the calibration itself says otherwise: the PCM may have been reflashed or moved from another vehicle)" : ""}`).join("\n");
  return `<span class="badge chk-na" title="${esc("The VIN inside the file says: " + facts + ".\n\n" + lines)}">⚠ VIN differs</span>`;
}

// Factory CVN check (cvn.py): does each calibration segment match GM's record for its part number?
function cvnNote(f) {
  if (!f.cvn) return "";
  const segs = (f.cvn_segments || []).map(s =>
    `${s.name}: part ${s.pn}, CVN ${s.cvn} - ${s.result}${s.expected ? " (GM: " + s.expected.join(", ") + ")" : ""}`).join("\n");
  const status = {
    match: ["chk-valid", "✓ matches GM CVN", "Every segment with a GM record is byte for byte what GM released.\n(Segments could still have been swapped in from another genuine calibration.)"],
    modified: f.type === "tune"
      ? ["chk-na", "modified from GM", "Some segments differ from GM's CVN, as expected for a tune."]
      : ["chk-invalid", "≠ GM CVN", "Some segments differ from GM's CVN record: this is not a stock file."],
    candidate: ["chk-na", "≈ candidate CVN", "GM has no record for these part numbers, but the segments match CVNs the archive has seen in other files believed to be stock. This is not confirmed by GM or by a CVN read from a car."],
    unknown: ["chk-na", "no GM CVN record", "The segments' part numbers are not in the archive's CVN reference list."],
  }[f.cvn];
  if (!status) return "";
  return `<span class="badge ${status[0]}" title="${esc(status[2] + "\n\n" + segs)}">${status[1]}</span>`;
}

// Reports from people who used the file. Self-reported: shown as reports, never as a guarantee.
function reportNote(f) {
  if (f.type !== "stock" && f.type !== "tune") return "";
  const reps = f.reports || [];
  const ok = reps.filter(r => r.result === "worked");
  const bad = reps.filter(r => r.result === "problem");
  const line = r => `${r.who}${r.vehicle ? ", " + r.vehicle : ""}${r.how ? ", " + r.how : ""}${r.date ? " (" + r.date + ")" : ""}${r.note ? ": " + r.note : ""}`;
  let html = "";
  if (ok.length) html += ` <span class="badge chk-valid" title="${esc(ok.map(line).join("\n"))}">✓ used OK by ${ok.length}</span>`;
  if (bad.length) html += ` <span class="badge chk-invalid" title="${esc(bad.map(line).join("\n"))}">⚠ ${bad.length} problem report${bad.length > 1 ? "s" : ""}</span>`;
  if (state.reportUrl) {
    const q = new URLSearchParams({ template: "used-this-file.yml", title: `Report: ${f.name}`, file: f.path, sha256: f.sha256 });
    html += ` <a class="xdf-link" href="${esc(state.reportUrl + "?" + q)}" title="Tell others whether this file worked for you">I used this file</a>`;
  }
  return html ? `<div class="sub">${html}</div>` : "";
}

function idCell(f) {
  let html = `<span class="mono">${esc([f.os_id, f.cal_id].filter(Boolean).join(" / ") || "—")}</span>`;
  // The text scan below only finds a part number written inside the file. For some files (the V6 P04 ones) that is the calibration
  // number, not the OS. When PCM Hammer's file check accepted the image it has read the OS ID itself, so the scan's doubt is dropped.
  if (f.os_id && f.os_id_in_bin === false && f.file_check !== "valid") {
    html += ` <span class="badge t-missing" title="OS ID from metadata not found as text inside the bin — filename may be wrong, verify before use">ID?</span>`;
  }
  return html;
}

function usedByCell(f) {
  const list = state.usedBy[f.path] || [];
  if (!list.length) return "";
  const shown = list.slice(0, 3).map(u => `<a href="${esc(u.download_url)}">${esc(u.name)}</a>`).join(", ");
  const more = list.length > 3 ? ` <span class="sub">+${list.length - 3} more</span>` : "";
  return `<div class="sub">used by: ${shown}${more}</div>`;
}

function vehicleCell(f) {
  const vehicle = [f.vehicle, f.engine, f.years].filter(Boolean);
  if (vehicle.length) return esc(vehicle.join(" · "));
  if (f.type === "xdf" && f.os_id) return `<span class="sub">any vehicle running OS ${esc(f.os_id)}</span>`;
  return "—";
}

// Less-used detail (where the file came from, maintainer notes, which bins use it) sits behind a "more" toggle.
function moreDetails(f) {
  const parts = [
    f.source ? `<div class="sub">source: ${esc(f.source)}</div>` : "",
    f.notes ? `<div class="sub">${esc(f.notes)}</div>` : "",
    usedByCell(f),
  ].filter(Boolean);
  return parts.length ? `<details class="more"><summary>more</summary>${parts.join("")}</details>` : "";
}

function dateOnly(iso) { return (iso || "").slice(0, 10); }

function rowHtml(f) {
  const canon = f.duplicate_of ? state.byPath[f.duplicate_of] : null;
  const dup = f.duplicate_of
    ? `<div class="sub"><a class="dup-link" href="${esc(canon ? canon.download_url : "#")}" title="Byte-identical to this file">⧉ duplicate of ${esc(f.duplicate_of.split("/").pop())}</a></div>`
    : "";
  return `<tr>
    <td class="file">${badge(f.type)}<br>
      <a href="${esc(f.download_url)}" download title="${esc(f.path)}">${esc(f.name)}</a>
      <div class="path">${esc(f.path)}</div>
      ${(f.aliases || []).length ? `<div class="sub">aka: ${esc(f.aliases.join(" · "))}</div>` : ""}
      ${f.needs_metadata ? '<span class="badge t-missing">needs info</span>' : ""}
      ${f.verified ? '<span class="badge t-stock">verified</span>' : ""}
    </td>
    <td class="vehicle" data-label="Vehicle">${vehicleCell(f)}</td>
    <td data-label="ECU">${esc([f.manufacturer, f.ecu, f.module].filter(Boolean).join(" / ") || "—")}</td>
    <td data-label="OS / Cal ID">${idCell(f)}</td>
    <td class="num" data-label="Size">${humanSize(f.size)}
      ${f.modified ? `<div class="sub" title="Last changed in the archive">${esc(dateOnly(f.modified))}</div>` : ""}</td>
    <td class="mono hash" data-label="SHA-256"><span title="${esc(f.sha256)}">${esc(f.sha256.slice(0, 12))}…</span>
      <button class="copy" data-hash="${esc(f.sha256)}" title="Copy full SHA-256">copy</button></td>
    <td class="notes" data-label="Notes">${esc(f.description || "")}
      ${checkNote(f)}
      ${reportNote(f)}
      ${chips(f)}
      ${f.author ? `<div class="sub">by ${esc(f.author)}</div>` : ""}
      ${dup}
      ${moreDetails(f)}
    </td>
  </tr>`;
}

function render() {
  const list = filtered();
  el("count").textContent = `Showing ${list.length} of ${state.files.length} files`;
  el("rows").innerHTML = list.map(rowHtml).join("");
  const empty = el("empty");
  if (state.files.length === 0) {
    empty.hidden = false;
    empty.textContent = "The archive is empty. Drop files into files/ on the server, add metadata, and rebuild.";
  } else if (list.length === 0) {
    empty.hidden = false;
    empty.textContent = "No files match — try clearing the search or filters.";
  } else {
    empty.hidden = true;
  }
}

function populateFilters(files) {
  const makers = [...new Set(files.map(f => f.manufacturer).filter(Boolean))]
    .sort((a, b) => a.localeCompare(b));
  el("f-maker").innerHTML = '<option value="all">All manufacturers</option>' +
    makers.map(m => `<option value="${esc(m)}">${esc(m)}</option>`).join("");

  const present = new Set(files.map(f => f.type).filter(Boolean));
  const known = ["stock", "tune", "xdf", "tool", "doc", "other"];
  const types = [...known.filter(t => present.has(t)),
                 ...[...present].filter(t => !known.includes(t)).sort()];
  const binCount = files.filter(f => f.type === "stock" || f.type === "tune").length;
  el("f-type").innerHTML = '<option value="all">All types</option>' +
    (binCount ? `<option value="bins">Bins (stock + tuned) — ${binCount}</option>` : "") +
    types.map(t => `<option value="${esc(t)}">${esc(TYPE_LABELS[t] || t)}</option>`).join("");
}

function wire() {
  el("search").addEventListener("input", e => { state.q = e.target.value; render(); });
  el("f-maker").addEventListener("change", e => { state.maker = e.target.value; render(); });
  el("f-type").addEventListener("change", e => { state.type = e.target.value; render(); });
  el("sort").addEventListener("change", e => { state.sort = e.target.value; render(); });
  el("f-needs").addEventListener("change", e => { state.needsOnly = e.target.checked; render(); });
  document.addEventListener("keydown", e => {
    const t = e.target;
    if (e.key === "/" && !e.ctrlKey && !e.metaKey && !e.altKey &&
        !(t instanceof HTMLInputElement || t instanceof HTMLSelectElement || t instanceof HTMLTextAreaElement || t.isContentEditable)) {
      e.preventDefault();
      el("search").focus();
    }
  });
  document.addEventListener("click", e => {
    const btn = e.target.closest("button.copy");
    if (btn) {
      if (navigator.clipboard) navigator.clipboard.writeText(btn.dataset.hash);
      btn.textContent = "copied";
      setTimeout(() => (btn.textContent = "copy"), 1200);
    }
  });
}

// The column headings pin just below the search bar while it is pinned (wide screens only).
function trackControlsHeight() {
  const controls = el("controls");
  const set = () => {
    const pinned = getComputedStyle(controls).position === "sticky";
    document.documentElement.style.setProperty("--controls-h", pinned ? controls.offsetHeight + "px" : "0px");
  };
  if (window.ResizeObserver) new ResizeObserver(set).observe(controls);
  window.addEventListener("resize", set);
  set();
}
trackControlsHeight();

// "no-cache" makes the browser ask the server whether the list changed (a cheap check), so a new file shows up
// without a hard refresh.
fetch("index.json", { cache: "no-cache" })
  .then(r => { if (!r.ok) throw new Error(r.status); return r.json(); })
  .then(data => {
    state.files = data.files || [];
    state.filesUrl = data.files_url || "/files/";
    state.reportUrl = data.report_url || "";
    state.tools = Object.fromEntries((data.tools || []).map(t => [t.id, t]));
    renderTools(data.tools || []);
    if (data.submit_url) {
      const h = document.getElementById("submit-header");
      if (h) h.href = data.submit_url;
    }
    state.byPath = Object.fromEntries(state.files.map(f => [f.path, f]));
    state.usedBy = {};
    for (const f of state.files) {
      const refs = [];
      if (f.xdf) refs.push(f.xdf);
      if (Array.isArray(f.tools)) refs.push(...f.tools);
      for (const r of refs) (state.usedBy[r] = state.usedBy[r] || []).push(f);
    }
    el("generated").textContent = "Catalog generated " + (data.generated || "");
    populateFilters(state.files);
    wire();
    render();
  })
  .catch(err => {
    el("empty").hidden = false;
    el("empty").textContent = "Could not load catalog/index.json — serve this page over HTTP " +
      "(e.g. python -m http.server), not file://. (" + err + ")";
  });
