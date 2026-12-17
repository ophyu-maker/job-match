/* Job Match dashboard. Job data comes from jobs.json; everything personal (key dates,
   applications, saved/applied marks) is kept in this browser's localStorage only. */

const PAGE = 50;
const LOCAL = /washington|\bdc\b|d\.c\.|arlington|alexandria|reston|mclean|tysons|herndon|virginia|, va\b|maryland|, md\b|bethesda|remote/i;
const CLOSED = ["Not proceeding", "Not selected", "Withdrawn", "Offer declined", "Accepted offer"];
const STATUSES = ["Applied", "Screening", "Interviewing", "Offer", ...CLOSED];
const $ = (id) => document.getElementById(id);
const store = {
  get: (k, d) => { try { return JSON.parse(localStorage.getItem(k)) ?? d; } catch { return d; } },
  set: (k, v) => localStorage.setItem(k, JSON.stringify(v)),
};
const marks = store.get("jobMarks", {});
let apps = store.get("applications", []);
let jobs = [];
let tab = "top";
let shown = PAGE;

const el = (tag, props = {}, ...kids) => {
  const e = Object.assign(document.createElement(tag), props);
  e.append(...kids.filter((k) => k != null));
  return e;
};
const todayISO = () => new Date().toISOString().slice(0, 10);
const fmtDate = (iso) => (iso ? new Date(iso + "T12:00:00").toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" }) : "");
const addDays = (iso, n) => { const d = new Date(iso + "T12:00:00"); d.setDate(d.getDate() + n); return d.toISOString().slice(0, 10); };
const daysBetween = (a, b) => Math.round((new Date(b + "T12:00:00") - new Date(a + "T12:00:00")) / 864e5);
function businessDaysSince(iso) {
  let n = 0;
  const d = new Date(iso + "T12:00:00"), end = new Date();
  while (d < end) { d.setDate(d.getDate() + 1); const w = d.getDay(); if (w && w !== 6) n++; }
  return n;
}
function postedAgo(iso) {
  if (!iso) return "";
  const d = daysBetween(iso, todayISO());
  return d <= 0 ? "Posted today" : d === 1 ? "Posted 1 day ago" : `Posted ${d} days ago`;
}

/* ---------------------------------------------------------------- tabs */

const TABS = [
  ["top", "Top Matches", (j) => true],
  ["ai", "AI Engineer", (j) => j.group === "ai"],
  ["ml", "ML Engineer", (j) => j.group === "ml"],
  ["intern", "Internships", (j) => j.type === "Internship"],
  ["opt", "OPT / STEM OPT friendly", (j) => j.opt_ok || j.flag === "CAP-EXEMPT" || j.flag.includes("E-VERIFY")],
  ["cap", "Cap-Exempt & University", (j) => j.flag === "CAP-EXEMPT"],
  ["sponsors", "Sponsors", (j) => j.flag.startsWith("SPONSORS")],
  ["other", "All Other Qualified", (j) => j.group === "other" && j.type !== "Internship" && j.flag !== "CAP-EXEMPT" && !j.flag.startsWith("SPONSORS")],
  ["apps", "Applications", null],
];

function renderTabs() {
  const nav = $("tabs");
  nav.replaceChildren();
  for (const [id, label, test] of TABS) {
    const n = test ? jobs.filter((j) => test(j) && visible(j, true)).length : apps.filter((a) => !CLOSED.includes(a.status)).length;
    const b = el("button", { role: "tab", textContent: label }, el("span", { className: "n", textContent: n }));
    b.setAttribute("aria-selected", id === tab);
    b.onclick = () => { tab = id; shown = PAGE; render(); };
    nav.append(b);
  }
}

/* ---------------------------------------------------------------- jobs */

function visible(j, ignoreSearch = false) {
  const m = marks[j.url];
  if ($("hideDone").checked && (m === "applied" || m === "dismissed")) return false;
  if (ignoreSearch) return true;
  if (j.score < +$("min").value) return false;
  if ($("type").value && j.type !== $("type").value) return false;
  if ($("flag").value && j.flag !== $("flag").value) return false;
  const where = j.locations.join(" | ");
  if ($("local").checked && !LOCAL.test(where) && j.work_mode !== "Remote") return false;
  const q = $("q").value.trim().toLowerCase();
  return !q || `${j.title} ${j.company} ${where}`.toLowerCase().includes(q);
}

const SORTS = {
  new: [(a, b) => (b.posted || "").localeCompare(a.posted || "") || b.score - a.score, "newest posting first"],
  score: [(a, b) => b.score - a.score || (b.posted || "").localeCompare(a.posted || ""), "highest score first"],
  flag: [(a, b) => a.flag_rank - b.flag_rank || b.score - a.score,
    "CAP-EXEMPT → SPONSORS + E-VERIFY → SPONSORS → E-VERIFY → UNKNOWN → NO-H1B, then score"],
};

function listFor(tabId) {
  const test = TABS.find((t) => t[0] === tabId)[2];
  return jobs.filter((j) => test(j) && visible(j)).sort(SORTS[$("sort").value][0]);
}

function card(j) {
  const li = $("tpl").content.firstElementChild.cloneNode(true);
  const mark = marks[j.url];
  if (mark) li.classList.add(mark);
  const sc = li.querySelector(".score");
  sc.classList.add(j.score >= 80 ? "high" : j.score >= 70 ? "mid" : "low");
  sc.querySelector("span").textContent = j.score;
  const a = li.querySelector(".title");
  a.href = j.url;
  a.textContent = j.title;
  li.querySelector(".apply").href = j.url;
  li.querySelector(".company").textContent = j.company;
  const locs = j.locations.slice(0, 3).join(" · ") + (j.locations.length > 3 ? ` +${j.locations.length - 3} more` : "");
  li.querySelector(".loc").textContent = locs ? `· ${locs}` : "";

  const tags = li.querySelector(".tags");
  const tag = (text, cls = "", title = "") => tags.append(el("span", { className: "tag " + cls, textContent: text, title }));
  tag(j.flag, `flag flag-${j.flag_rank}`, j.flag_detail || "No official record found for this employer");
  if (j.opt_ok) tag("OPT / STEM OPT OK", "flag flag-0", "The posting says OPT / STEM OPT / F-1 candidates are welcome");
  if (j.enrollment_check) tag("ENROLLMENT CHECK", "warn", j.enrollment_check);
  if (j.timing) tag("TIMING", "warn", j.timing);
  tag(j.type);
  if (j.work_mode) tag(j.work_mode);
  if (j.level && j.level !== j.type) tag(j.level, j.level.startsWith("Mid") ? "warn" : "");
  if (j.salary) tag(j.salary);
  if (j.posted) tag(postedAgo(j.posted));
  if (j.resume) tag(j.resume, "resume");

  const q = li.querySelector(".quals");
  if (j.met.length || j.gaps.length) {
    q.append(el("b", { textContent: "Required qualifications met: " }), j.met.join(", ") || "none detected");
    if (j.gaps.length) q.append(" · ", el("b", { textContent: "Gaps: " }), el("span", { className: "gap", textContent: j.gaps.join(", ") }));
  }
  const notes = [...j.notes];
  if (j.flag_detail) notes.unshift(j.flag_detail);
  if (j.timing) notes.push(j.timing);
  if (j.enrollment_check) notes.push("Enrollment check: " + j.enrollment_check);
  li.querySelector(".notes").textContent = notes.join(" · ");

  li.querySelectorAll("[data-mark]").forEach((b) => {
    if (b.dataset.mark === mark) b.classList.add("on");
    b.onclick = () => {
      const next = mark === b.dataset.mark ? undefined : b.dataset.mark;
      if (next) marks[j.url] = next; else delete marks[j.url];
      store.set("jobMarks", marks);
      if (next === "applied" && !apps.some((x) => x.url === j.url)) {
        addApplication({ company: j.company, title: j.title, location: j.locations.join("; "), url: j.url, flag: j.flag, mf: false });
      }
      render();
    };
  });
  return li;
}

function renderJobs() {
  const list = listFor(tab);
  $("count").textContent = `${list.length} role${list.length === 1 ? "" : "s"}, ${SORTS[$("sort").value][1]}`;
  $("jobs").replaceChildren(...list.slice(0, shown).map(card));
  $("more").hidden = list.length <= shown;
}

/* ---------------------------------------------------------------- applications */

function addApplication(a) {
  const now = todayISO();
  apps.push({ id: crypto.randomUUID(), applied: now, status: "Applied", last_update: now, notes: "", ...a });
  store.set("applications", apps);
}

function renderApps() {
  const cols = ["Employer", "Position", "Applied", "Status", "Last update", "Notes", ""];
  const table = (rows, target) => {
    const t = $(target);
    t.replaceChildren(el("thead", {}, el("tr", {}, ...cols.map((c) => el("th", { textContent: c })))));
    const body = el("tbody");
    if (!rows.length) body.append(el("tr", {}, el("td", { className: "empty", colSpan: cols.length, textContent: "None yet." })));
    for (const a of rows) {
      const status = el("select", {}, ...STATUSES.map((s) => el("option", { textContent: s, selected: s === a.status })));
      status.onchange = () => { a.status = status.value; a.last_update = todayISO(); store.set("applications", apps); renderApps(); renderTabs(); };
      const notes = el("input", { value: a.notes || "", placeholder: "Notes" });
      notes.onchange = () => { a.notes = notes.value; a.last_update = todayISO(); store.set("applications", apps); };
      const del = el("button", { className: "btn", textContent: "Remove", title: "Remove from tracker" });
      del.onclick = () => { if (confirm(`Remove ${a.title} at ${a.company} from your tracker?`)) { apps = apps.filter((x) => x !== a); store.set("applications", apps); renderApps(); renderTabs(); } };
      const name = a.url ? el("a", { href: a.url, target: "_blank", rel: "noopener", textContent: a.title }) : el("span", { textContent: a.title });
      const stale = !CLOSED.includes(a.status) && businessDaysSince(a.last_update || a.applied) >= 30;
      body.append(el("tr", {},
        el("td", {}, a.company, a.mf ? el("span", { className: "mf", textContent: "MF", title: "Manually found" }) : null),
        el("td", {}, name),
        el("td", { textContent: fmtDate(a.applied) }),
        el("td", {}, status),
        el("td", {}, fmtDate(a.last_update), stale ? el("span", { className: "stale", textContent: "STALE" }) : null),
        el("td", {}, notes),
        el("td", {}, del)));
    }
    t.append(body);
  };
  const byDate = (a, b) => (b.applied || "").localeCompare(a.applied || "");
  const active = apps.filter((a) => !CLOSED.includes(a.status)).sort(byDate);
  const inactive = apps.filter((a) => CLOSED.includes(a.status)).sort(byDate);
  table(active, "activeTable");
  table(inactive, "inactiveTable");
  $("activeCount").textContent = `${active.length}`;
  $("inactiveCount").textContent = `${inactive.length}`;
}

let xlsxReady;
function loadXlsx() {
  xlsxReady ??= new Promise((ok, fail) => {
    const s = el("script", { src: "https://cdn.sheetjs.com/xlsx-0.20.3/package/dist/xlsx.full.min.js", onload: ok, onerror: fail });
    document.head.append(s);
  });
  return xlsxReady;
}

const SHEET_COLS = ["Employer", "Position", "Location", "Date applied", "Status", "Last update", "Flag", "Manually found", "Notes", "Link"];
const toRow = (a) => [a.company, a.title, a.location || "", a.applied || "", a.status, a.last_update || "", a.flag || "", a.mf ? "MF" : "", a.notes || "", a.url || ""];

async function exportXlsx() {
  await loadXlsx();
  const wb = XLSX.utils.book_new();
  const sheet = (rows) => XLSX.utils.aoa_to_sheet([SHEET_COLS, ...rows.map(toRow)]);
  XLSX.utils.book_append_sheet(wb, sheet(apps.filter((a) => !CLOSED.includes(a.status))), "ACTIVE");
  XLSX.utils.book_append_sheet(wb, sheet(apps.filter((a) => CLOSED.includes(a.status))), "INACTIVE");
  const years = [...new Set(apps.map((a) => (a.applied || "").slice(0, 4)).filter(Boolean))].sort().reverse();
  for (const y of years) XLSX.utils.book_append_sheet(wb, sheet(apps.filter((a) => (a.applied || "").startsWith(y))), `History ${y}`);
  XLSX.writeFile(wb, "applications.xlsx");
}

async function importXlsx(file) {
  await loadXlsx();
  const wb = XLSX.read(await file.arrayBuffer(), { cellDates: true });
  const pick = (row, ...names) => {
    for (const n of names) for (const k of Object.keys(row)) if (k.trim().toLowerCase() === n) return row[k];
    return "";
  };
  const iso = (v) => (v instanceof Date ? v.toISOString().slice(0, 10) : /^\d{4}-\d\d-\d\d/.test(String(v)) ? String(v).slice(0, 10) : "");
  let added = 0;
  const names = wb.SheetNames.filter((n) => !/^history/i.test(n));
  for (const name of names) {
    for (const row of XLSX.utils.sheet_to_json(wb.Sheets[name], { defval: "" })) {
      const company = String(pick(row, "employer", "company")).trim();
      const title = String(pick(row, "position", "title", "role")).trim().replace(/\s+/g, " ");
      if (!company || !title) continue;
      if (apps.some((a) => a.company === company && a.title === title)) continue;
      const applied = iso(pick(row, "date applied", "applied")) || todayISO();
      apps.push({
        id: crypto.randomUUID(), company, title, location: String(pick(row, "location")), url: String(pick(row, "link", "url")),
        applied, status: String(pick(row, "status")) || "Applied", last_update: iso(pick(row, "last update")) || applied,
        flag: String(pick(row, "flag")), mf: String(pick(row, "manually found")).toUpperCase() === "MF" || !pick(row, "flag"),
        notes: String(pick(row, "notes")),
      });
      added++;
    }
  }
  store.set("applications", apps);
  alert(`Imported ${added} application${added === 1 ? "" : "s"}.`);
  renderApps(); renderTabs();
}

/* ---------------------------------------------------------------- key dates */

const DATE_FIELDS = [
  ["coursework_end", "Coursework end (December 2026)", ""],
  ["i20_end", "I-20 program end date", ""],
  ["ead_start", "OPT EAD start date", ""],
  ["ead_end", "OPT EAD end date", ""],
  ["job_start", "First OPT job start (stops the counter)", ""],
  ["h1b_reg_start", "H-1B registration opens", ""],
  ["h1b_reg_end", "H-1B registration closes", ""],
  ["visa_exp", "F-1 visa expiration", ""],
];

function renderDates() {
  const d = store.get("keyDates", {});
  const box = $("dates");
  box.replaceChildren();
  for (const [k, label, def] of DATE_FIELDS) {
    const input = el("input", { type: "date", value: d[k] ?? def });
    input.onchange = () => { d[k] = input.value; store.set("keyDates", d); renderDates(); };
    box.append(el("label", {}, label, input));
  }
  const v = (k) => d[k] ?? DATE_FIELDS.find((f) => f[0] === k)[2];
  const calc = (label, text, warn = false) => box.append(el("label", {}, label, el("div", { className: "calc" + (warn ? " warn" : ""), textContent: text })));
  const today = todayISO();
  if (v("i20_end")) {
    const from = addDays(v("i20_end"), -90), to = addDays(v("i20_end"), 60);
    const left = daysBetween(today, to);
    calc("OPT application window", `${fmtDate(from)} – ${fmtDate(to)}` + (left >= 0 && today >= from ? ` (${left} days left)` : ""), left >= 0 && left < 21);
  } else calc("OPT application window", "Enter your I-20 program end date");
  if (v("ead_start")) {
    const end = v("job_start") && v("job_start") < today ? v("job_start") : today;
    const used = Math.max(0, daysBetween(v("ead_start"), end));
    calc("OPT unemployment days used", today < v("ead_start") ? "Starts on your EAD start date" : `${used} of 90${v("job_start") && v("job_start") <= today ? " (stopped: employed)" : ""}`, used >= 60);
  } else calc("OPT unemployment days used", "Enter your OPT EAD start date");
  if (v("ead_end")) {
    const from = addDays(v("ead_end"), -90);
    calc("STEM OPT extension filing window", `${fmtDate(from)} – ${fmtDate(v("ead_end"))}`, today >= from && today <= v("ead_end"));
  } else calc("STEM OPT extension filing window", "Enter your OPT EAD end date");
  calc("H-1B registration period", v("h1b_reg_start") ? `${fmtDate(v("h1b_reg_start"))} – ${fmtDate(v("h1b_reg_end"))}` : "Usually in March: enter the dates once USCIS announces them");
  const next = [["Coursework ends", v("coursework_end")], ["I-20 ends", v("i20_end")], ["F-1 visa expires", v("visa_exp")]]
    .filter(([, x]) => x && x >= today).sort((a, b) => a[1].localeCompare(b[1]))[0];
  $("datesSummary").textContent = next ? `· next: ${next[0]} ${fmtDate(next[1])}` : "";
}

/* ---------------------------------------------------------------- wiring */

function render() {
  renderTabs();
  const appsTab = tab === "apps";
  $("jobsView").hidden = appsTab;
  $("appsView").hidden = !appsTab;
  if (appsTab) renderApps(); else renderJobs();
}

["q", "type", "flag", "sort", "min", "local", "hideDone"].forEach((id) =>
  $(id).addEventListener("input", () => { $("minOut").textContent = $("min").value; shown = PAGE; render(); }));
$("more").onclick = () => { shown += PAGE; renderJobs(); };
$("addApp").onclick = () => { $("appForm").hidden = false; $("appForm").applied.value = todayISO(); $("appForm").company.focus(); };
$("cancelApp").onclick = () => { $("appForm").hidden = true; };
$("appForm").onsubmit = (e) => {
  e.preventDefault();
  const f = new FormData(e.target);
  addApplication({ company: f.get("company"), title: f.get("title"), location: f.get("location"), url: f.get("url"), mf: true });
  apps[apps.length - 1].applied = f.get("applied");
  apps[apps.length - 1].last_update = f.get("applied");
  store.set("applications", apps);
  e.target.reset(); e.target.hidden = true;
  render();
};
$("exportXlsx").onclick = () => exportXlsx().catch(() => alert("Couldn't load the spreadsheet library. Check your connection and try again."));
$("importXlsx").onchange = (e) => { if (e.target.files[0]) importXlsx(e.target.files[0]).catch((err) => alert("Import failed: " + err.message)); e.target.value = ""; };

renderDates();
fetch("jobs.json", { cache: "no-cache" })
  .then((r) => r.json())
  .then((data) => {
    jobs = data.jobs;
    $("refreshed").textContent = new Date(data.updated).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
    $("meta").textContent = `${data.scanned.toLocaleString()} postings scanned · ${jobs.length.toLocaleString()} qualified` +
      (data.sponsor_data ? ` · sponsor data ${data.sponsor_data}` : "") +
      (data.failed_sources?.length ? ` · ${data.failed_sources.length} source(s) failed` : "");
    render();
  })
  .catch(() => { $("refreshed").textContent = "Couldn't load jobs.json"; });
