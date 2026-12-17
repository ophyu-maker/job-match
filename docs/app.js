const PAGE = 60;
const LOCAL = /washington|\bdc\b|d\.c\.|arlington|alexandria|reston|mclean|tysons|herndon|virginia|, va\b|maryland|, md\b|bethesda|columbia, md|remote/i;
const $ = (id) => document.getElementById(id);
const marks = JSON.parse(localStorage.getItem("jobMarks") || "{}");
let jobs = [];
let shown = PAGE;

const keyOf = (j) => j.url;
const save = () => localStorage.setItem("jobMarks", JSON.stringify(marks));

function daysAgo(iso) {
  if (!iso) return "";
  const d = Math.round((Date.now() - new Date(iso + "T12:00:00Z")) / 864e5);
  return d <= 0 ? "today" : d === 1 ? "1 day ago" : `${d} days ago`;
}

function filtered() {
  const q = $("q").value.trim().toLowerCase();
  const type = $("type").value;
  const min = +$("min").value;
  return jobs.filter((j) => {
    const m = marks[keyOf(j)];
    if ($("savedOnly").checked && m !== "saved") return false;
    if ($("hideDone").checked && (m === "applied" || m === "dismissed")) return false;
    if (j.score < min) return false;
    if (type && j.type !== type) return false;
    const where = j.locations.join(" | ");
    if ($("local").checked && !LOCAL.test(where)) return false;
    if (q && !`${j.title} ${j.company} ${where}`.toLowerCase().includes(q)) return false;
    return true;
  });
}

function render() {
  const list = filtered();
  $("count").textContent = `${list.length} matching job${list.length === 1 ? "" : "s"}`;
  const ol = $("jobs");
  ol.replaceChildren();
  const tpl = $("tpl").content;
  for (const j of list.slice(0, shown)) {
    const li = tpl.firstElementChild.cloneNode(true);
    const mark = marks[keyOf(j)];
    if (mark) li.classList.add(mark);
    const sc = li.querySelector(".score");
    sc.classList.add(j.score >= 65 ? "high" : j.score >= 50 ? "mid" : "low");
    sc.querySelector("span").textContent = j.score;
    const a = li.querySelector(".title");
    a.href = j.url;
    a.textContent = j.title;
    li.querySelector(".company").textContent = j.company;
    const locs = j.locations.slice(0, 3).join(" · ") + (j.locations.length > 3 ? ` +${j.locations.length - 3}` : "");
    li.querySelector(".loc").textContent = locs ? `· ${locs}` : "";
    const tags = li.querySelector(".tags");
    const addTag = (text, cls) => {
      const s = document.createElement("span");
      s.className = "tag" + (cls ? " " + cls : "");
      s.textContent = text;
      tags.append(s);
    };
    addTag(j.type);
    if (j.posted) addTag(daysAgo(j.posted));
    if (j.terms && j.terms.length && !j.terms.includes("N/A")) addTag(j.terms.join(", "));
    if (j.resume) addTag("Use: " + j.resume, "resume");
    li.querySelector(".why").textContent = j.reasons.join(" · ");
    li.querySelectorAll("[data-mark]").forEach((b) => {
      if (b.dataset.mark === mark) b.classList.add("on");
      b.onclick = () => {
        marks[keyOf(j)] = mark === b.dataset.mark ? undefined : b.dataset.mark;
        if (!marks[keyOf(j)]) delete marks[keyOf(j)];
        save();
        render();
      };
    });
    ol.append(li);
  }
  $("more").hidden = list.length <= shown;
}

function rerender() { shown = PAGE; render(); }

["q", "type", "min", "local", "hideDone", "savedOnly"].forEach((id) =>
  $(id).addEventListener("input", () => { $("minOut").textContent = $("min").value; rerender(); }));
$("more").onclick = () => { shown += PAGE; render(); };

fetch("jobs.json", { cache: "no-cache" })
  .then((r) => r.json())
  .then((data) => {
    jobs = data.jobs;
    const when = new Date(data.updated).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
    $("meta").textContent = `Updated ${when} · ${data.scanned.toLocaleString()} postings scanned · ${jobs.length.toLocaleString()} kept`;
    render();
  })
  .catch(() => { $("meta").textContent = "Couldn't load jobs.json."; });
