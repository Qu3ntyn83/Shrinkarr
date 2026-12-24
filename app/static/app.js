"use strict";
const $ = (s, r = document) => r.querySelector(s);
const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
const GB = 1024 ** 3;
const nf = (n, d = 1) => n.toLocaleString("de-DE", { minimumFractionDigits: d, maximumFractionDigits: d });
const size = b => b >= 1024 * GB ? nf(b / 1024 / GB, 2) + " TB" : b >= GB ? nf(b / GB) + " GB" : nf(b / 1024 ** 2, 0) + " MB";
const FILTERS = [["vorschlag", "Vorschläge"], ["geladen", "Unterwegs"], ["fertig", "Ersetzt"], ["offen", "Offen"], ["deutsch", "Ohne Deutsch"], ["aufwerten", "Aufwerten"], ["av1", "AV1"],
  ["kein_treffer", "Kein Treffer"], ["fehler", "Fehler"], ["ruht", "Nichts zu holen"], ["ausgeschlossen", "Ausgeschlossen"]];
const STATE = { neu: "offen", kein_treffer: "kein Treffer", vorschlag: "Vorschlag", geladen: "unterwegs", importiert: "ersetzt",
  warnung: "prüfen", fehler: "Fehler", ausgeschlossen: "ausgeschlossen" };
let filter = "vorschlag", status = null, timer = null;

async function api(path, opt = {}) {
  const r = await fetch("/api" + path, { headers: { "Content-Type": "application/json" }, ...opt });
  if (!r.ok) {
    let msg = "HTTP " + r.status;
    try { msg = (await r.json()).detail || msg; } catch (e) { /* kein JSON */ }
    throw new Error(msg);
  }
  return r.json();
}
function toast(msg) {
  const t = $("#toast"); t.textContent = msg; t.classList.add("show");
  clearTimeout(toast.t); toast.t = setTimeout(() => t.classList.remove("show"), 4200);
}

async function loadStatus() {
  status = await api("/status");
  const s = status, c = s.counts;
  const [num, unit] = size(s.saved).split(" ");
  $("#saved").innerHTML = ""; $("#saved").append(num, el("small", "", unit));
  $("#savedSub").textContent = (s.before ? `${nf(100 * s.saved / s.before, 0)} % der ersetzten Titel (vorher ${size(s.before)})`
    : "noch nichts verkleinert") + (s.upgraded ? ` · ${s.upgraded} aufgewertet (+${size(s.grown)})` : "")
    + (s.foreign_titles ? ` · ${s.foreign_titles} Titel ohne Deutsch` + (s.german_fixed ? ` (${s.german_fixed} nachgezogen)` : "") : "")
    + (s.recoded ? ` · ${s.recoded}× AV1 ersetzt (${s.recode_grown >= 0 ? "+" : "−"}${size(Math.abs(s.recode_grown))})` : "");
  $("#fLib").textContent = size(s.library);
  $("#fEl").textContent = `${s.eligible} von ${s.titles}`;
  $("#fProp").textContent = c.vorschlag ? `${c.vorschlag} · ${size(Math.max(0, s.proposed_savings))}` : "0";
  $("#fAct").textContent = c.geladen || 0;
  const mode = $("#mode");
  mode.textContent = s.dry_run ? "Testlauf" : "Automatik";
  mode.className = "tag" + (s.dry_run ? "" : " live");
  $("#btnRun").disabled = $("#btnScan").disabled = s.running;
  $("#btnRun").textContent = s.running ? "Läuft …" : "Lauf starten";
  const last = s.last_run ? `Letzter Lauf ${new Date(s.last_run * 1000).toLocaleString("de-DE", { dateStyle: "short", timeStyle: "short" })}: ${s.last_result}` : "";
  const next = s.auto_enabled ? `Täglich ${s.run_at} Uhr.` : "Zeitplan aus.";
  $("#runInfo").textContent = s.running ? s.step : !(s.configured.radarr || s.configured.sonarr)
    ? "Zuerst unter Einstellungen Radarr oder Sonarr eintragen." : `${next} ${last}`;
  $("#ver").textContent = "Shrinkarr " + s.version;
  const n = { deutsch: s.foreign_titles, vorschlag: c.vorschlag, geladen: c.geladen, fertig: (c.importiert || 0) + (c.warnung || 0), kein_treffer: c.kein_treffer,
    fehler: c.fehler, ausgeschlossen: c.ausgeschlossen };
  const chips = $("#chips"); chips.innerHTML = "";
  for (const [key, label] of FILTERS) {
    const b = el("button", "", label); b.type = "button"; b.setAttribute("aria-pressed", key === filter);
    if (n[key]) b.append(el("b", "", n[key]));
    b.onclick = () => { filter = key; loadStatus(); loadItems(); };
    chips.append(b);
  }
  clearTimeout(timer);
  timer = setTimeout(() => { loadStatus().catch(() => {}); if (s.running || c.geladen) loadItems().catch(() => {}); }, s.running ? 2500 : 20000);
}

function caliper(it) {
  const wrap = el("div");
  const done = ["importiert", "warnung"].includes(it.state), up = it.kind !== "shrink";
  const from = done ? it.old_size : it.cur_size;
  const target = done ? it.new_size : it.cand ? it.cand.size : 0;
  const base = Math.max(from, up ? target : 0);              // beim Aufwerten ist die neue Datei der Maßstab
  const cal = el("div", "cal" + (up ? " up" : done ? " done" : ""));
  const pct = v => Math.max(0, Math.min(100, base ? 100 * v / base : 0));
  cal.append(el("div", "beam"));
  if (!up) { const floor = el("div", "floor"); floor.style.width = pct(it.floor_size) + "%"; cal.append(floor); }
  if (target) {
    const fill = el("div", "fill"), jaw = el("div", "jaw"), start = pct(from) + "%";
    fill.style.width = start; jaw.style.left = start;
    requestAnimationFrame(() => requestAnimationFrame(() => { fill.style.width = pct(target) + "%"; jaw.style.left = pct(target) + "%"; }));
    cal.append(fill, jaw);
    if (up) { const now = el("div", "now"); now.style.left = start; cal.append(now); }
  }
  cal.setAttribute("role", "img");
  cal.setAttribute("aria-label", target ? `${size(from)} wird ${size(target)}` : `${size(from)}, Untergrenze ${size(it.floor_size)}`);
  const nums = el("div", "nums");
  if (target) {
    nums.append(el("span", "", `${size(from)} → ${size(target)}` + (up && it.cand && !done ? ` · ${it.cand.quality || ""}` : "")));
    nums.append(el("strong", "", target < from ? `−${nf(100 * (from - target) / from, 0)} % · ${size(from - target)}` : `+${size(target - from)}`));
  } else {
    nums.append(el("span", "", it.kind === "upgrade" ? "unter der Zielauflösung" : it.kind === "recode" ? "AV1-Datei" : it.kind === "german" ? "ohne deutsche Tonspur" : `${nf(it.kbps / 1000)} Mbit/s`));
    nums.append(el("span", "", !up && it.floor_size ? `Untergrenze ${size(it.floor_size)}` : ""));
  }
  wrap.append(cal, nums);
  return wrap;
}

const LANG = { German: "DE", English: "EN", French: "FR", Spanish: "ES", Italian: "IT", Japanese: "JA", Korean: "KO", Dutch: "NL",
  Swedish: "SV", Danish: "DA", Norwegian: "NO", Polish: "PL", Russian: "RU", Turkish: "TR", Portuguese: "PT", Chinese: "ZH" };
function langLabel(it) {
  if (!it.langs) return "";
  const codes = it.langs.split(",").map(l => LANG[l] || l.slice(0, 3).toUpperCase()).join("+");
  if (it.system !== "sonarr") return "Ton " + codes;
  if (it.foreign_n && it.foreign_n < it.episodes) return `Ton über alle Folgen ${codes}, ${it.foreign_n} Folge${it.foreign_n > 1 ? "n" : ""} davon ohne DE`;
  return "Ton " + codes;
}

function row(it) {
  const li = el("li", "row");
  const head = el("div");
  head.append(el("h2", "", it.title));
  const meta = el("div", "meta");
  meta.append(el("span", "st " + it.state, STATE[it.state] || it.state));
  if (it.kind !== "shrink") meta.append(el("span", "st up", { recode: "AV1 ersetzen", german: "Deutsch nachziehen" }[it.kind] || "aufwerten"));
  else if (it.foreign_n) meta.append(el("span", "st", it.system === "sonarr" && it.foreign_n < it.episodes
    ? `${it.foreign_n} von ${it.episodes} Folgen ohne DE` : "ohne DE"));
  meta.append([it.system === "radarr" ? "Film" : "Staffel", langLabel(it), it.quality, it.resolution ? (it.resolution < 700 ? "SD" : it.resolution + "p") + " gemessen" : "", it.codec, it.runtime_sec ? Math.round(it.runtime_sec / 60) + " min" : ""]
    .filter(Boolean).join(" · "));
  head.append(meta);
  const note = it.cand && it.state === "vorschlag" ? `${it.cand.title} (${it.cand.indexer || it.cand.protocol})`
    : (!it.eligible && ["neu", "kein_treffer"].includes(it.state) ? it.skip_reason : it.note);
  if (note) head.append(el("div", "note" + (["warnung", "fehler"].includes(it.state) ? " bad" : ""), note));
  const acts = el("div", "acts");
  const act = (label, path, cls) => {
    const b = el("button", cls || "", label); b.type = "button";
    b.onclick = async () => {
      b.disabled = true; const old = b.textContent; b.textContent = "…";
      try { await api(`/items/${it.id}/${path}`, { method: "POST" }); await Promise.all([loadStatus(), loadItems()]); }
      catch (e) { toast(e.message); b.disabled = false; b.textContent = old; }
    };
    acts.append(b);
  };
  if (it.state === "vorschlag") act("Laden", "grab", "primary");
  if (it.state !== "geladen" && !["importiert", "warnung", "ausgeschlossen"].includes(it.state)) act("Suchen", "search");
  if (!["geladen", "ausgeschlossen", "importiert", "warnung"].includes(it.state)) act("Ausschließen", "exclude");
  if (["ausgeschlossen", "fehler", "warnung", "importiert"].includes(it.state)) act("Zurücksetzen", "reset");
  const [num, unit] = size(it.cur_size).split(" ");
  const sz = el("div", "size", num + " " + unit);
  sz.append(el("small", "", it.kbps ? nf(it.kbps / 1000) + " Mbit/s" : ""));
  li.append(head, sz, caliper(it), acts);
  if (it.rejected && it.rejected.length && ["kein_treffer", "vorschlag"].includes(it.state)) {
    const d = el("details", "why"); d.append(el("summary", "", `${it.rejected.length} verworfene Releases`));
    const ul = el("ul");
    for (const r of it.rejected) ul.append(el("li", "", `${size(r.size)} · ${r.reason} · ${r.title}`));
    d.append(ul); li.append(d);
  }
  return li;
}

async function loadItems() {
  const p = new URLSearchParams({ state: filter, system: $("#fSystem").value, q: $("#fQ").value.trim(), sort: $("#fSort").value });
  const items = await api("/items?" + p);
  const list = $("#list"); list.innerHTML = "";
  items.forEach(it => list.append(row(it)));
  const empty = $("#empty"); empty.hidden = items.length > 0;
  empty.textContent = status && !status.titles ? "Noch nichts eingelesen. Verbindungen eintragen und „Nur einlesen“ starten."
    : "In dieser Ansicht liegt nichts.";
}

async function loadLog() {
  const rows = await api("/events?limit=300"), body = $("#log"); body.innerHTML = "";
  for (const e of rows) {
    const tr = el("tr", e.level);
    tr.append(el("td", "", new Date(e.ts * 1000).toLocaleString("de-DE", { dateStyle: "short", timeStyle: "medium" })),
      el("td", "", e.title || e.system || ""), el("td", "", e.msg));
    body.append(tr);
  }
}

const RES = ["2160", "1080", "720", "480"], COD = ["h264", "h265", "av1"];
async function loadSettings() {
  const cfg = await api("/settings"), f = $("#form");
  for (const [k, v] of Object.entries(cfg)) {
    const i = f.elements[k]; if (!i) continue;
    if (i.type === "checkbox") i.checked = v; else i.value = v;
  }
  for (const s of ["radarr", "sonarr"]) f.elements[s + "_api_key"].placeholder = cfg[s + "_api_key_set"] ? "gespeichert, leer lassen zum Behalten" : "";
  const t = $("#floors"); t.innerHTML = "";
  const hr = el("tr"); hr.append(el("th", "", ""), ...COD.map(c => el("th", "", c.toUpperCase()))); t.append(hr);
  for (const r of RES) {
    const tr = el("tr"); tr.append(el("th", "", r === "480" ? "SD" : r + "p"));
    for (const c of COD) { const td = el("td"), i = el("input"); i.type = "number"; i.min = 100; i.dataset.floor = r + "." + c; i.value = cfg.floors[r][c]; i.setAttribute("aria-label", `${r}p ${c}`); td.append(i); tr.append(td); }
    t.append(tr);
  }
}
function formData() {
  const f = $("#form"), out = { floors: {} };
  for (const i of f.elements) {
    if (i.dataset.floor) { const [r, c] = i.dataset.floor.split("."); (out.floors[r] ||= {})[c] = Number(i.value); }
    else if (i.name) out[i.name] = i.type === "checkbox" ? i.checked : i.type === "number" ? Number(i.value) : i.value;
  }
  return out;
}

document.querySelectorAll(".tabs button").forEach(b => b.onclick = () => {
  document.querySelectorAll(".tabs button").forEach(x => x.setAttribute("aria-selected", x === b));
  document.querySelectorAll(".view").forEach(v => v.hidden = v.id !== "view-" + b.dataset.view);
  if (b.dataset.view === "protokoll") loadLog().catch(e => toast(e.message));
  if (b.dataset.view === "einstellungen") loadSettings().catch(e => toast(e.message));
  if (b.dataset.view === "titel") loadItems().catch(e => toast(e.message));
});
$("#btnRun").onclick = () => api("/run", { method: "POST" }).then(loadStatus).catch(e => toast(e.message));
$("#btnScan").onclick = () => api("/run?scan_only=true", { method: "POST" }).then(() => { filter = "offen"; return loadStatus(); }).catch(e => toast(e.message));
$("#fSystem").onchange = $("#fSort").onchange = () => loadItems();
$("#fQ").oninput = () => { clearTimeout(loadItems.t); loadItems.t = setTimeout(loadItems, 250); };
$("#form").onsubmit = async ev => {
  ev.preventDefault(); const res = $("#saveRes");
  try { await api("/settings", { method: "PUT", body: JSON.stringify(formData()) }); res.className = "res ok"; res.textContent = "Gespeichert"; await loadSettings(); await loadStatus(); }
  catch (e) { res.className = "res bad"; res.textContent = e.message; }
};
document.querySelectorAll("[data-test]").forEach(b => b.onclick = async () => {
  const s = b.dataset.test, res = $("#res-" + s); res.className = "res"; res.textContent = "prüfe …";
  try {
    await api("/settings", { method: "PUT", body: JSON.stringify(formData()) });
    const r = await api("/test/" + s, { method: "POST" });
    res.className = "res " + (r.ok && r.recycle_bin ? "ok" : "bad");
    res.textContent = !r.ok ? r.msg : r.recycle_bin ? `${r.msg}, Papierkorb ${r.recycle_bin}` : `${r.msg}, aber kein Papierkorb eingerichtet`;
    await loadSettings();
  } catch (e) { res.className = "res bad"; res.textContent = e.message; }
});

(async () => {
  try {
    await loadStatus();
    const c = status.counts;
    filter = c.vorschlag ? "vorschlag" : c.geladen ? "geladen" : (c.importiert || c.warnung) ? "fertig" : "offen";
    await loadStatus(); await loadItems();
  } catch (e) { toast(e.message); }
})();
