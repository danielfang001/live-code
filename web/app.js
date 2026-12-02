// Live Code Interview - client
"use strict";

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const md = (s) => DOMPurify.sanitize(marked.parse(s || ""));
const clock = (sec) => { sec = Math.max(0, Math.floor(sec)); return `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, "0")}`; };

const EXAMPLES = [
  "Onsite bug squash: fix bugs in an unfamiliar codebase, then add a small feature",
  "CodeSignal industry coding assessment for a mid-level backend engineer: one system built over 4 progressive levels",
  "Big-tech algorithms round for a new grad: one medium problem with a harder follow-up",
  "Data scientist, product analytics: pandas notebook on e-commerce data, cleaning to recommendation",
  "Practical coding round: build a rate limiter, then extend it with new requirements",
  "Senior backend: implement an LRU cache with TTL, then make it thread-safe",
  "AI-enabled coding round: implement a feature from a spec in progressive parts, using an AI coding assistant",
];

const S = {
  id: null, ws: null, state: null, offset: 0,
  editor: null, monacoReady: null, suppressSend: false,
  cells: [], cellEditors: {}, focusedCell: null,
  files: {}, baseFiles: {}, models: {}, openTabs: [], activeFile: null, repoEditor: null, renderedRepo: false,
  uploads: [],
  micOn: false, voiceOn: true, ccOn: true,
  rec: null, ttsSpeaking: false, ttsQueue: [], capTimer: null,
  stageView: 0, lastStageIdx: -1, renderedNotebook: false,
  lastPing: 0, endArmed: false, viewStates: {},
};

// ------------------------------------------------------------------ Monaco
S.monacoReady = new Promise((resolve) => {
  const base = "https://cdn.jsdelivr.net/npm/monaco-editor@0.52.0/min/";
  window.MonacoEnvironment = {
    getWorkerUrl: () => `data:text/javascript;charset=utf-8,${encodeURIComponent(
      `self.MonacoEnvironment={baseUrl:'${base}'};importScripts('${base}vs/base/worker/workerMain.js');`)}`,
  };
  require.config({ paths: { vs: base + "vs" } });
  require(["vs/editor/editor.main"], () => {
    monaco.editor.defineTheme("lc", {
      base: "vs-dark", inherit: true, rules: [],
      colors: { "editor.background": "#0e1116", "editor.lineHighlightBackground": "#151a21" },
    });
    registerPythonNav();
    resolve();
  });
});

// ------------------------------------------------------------------ Setup screen
const FMT_LABEL = { coding: "Algorithm / single file", codebase: "Codebase: bugs + features", ai: "AI-assisted: spec + AI assistant", notebook: "Notebook (data)" };
const SPEAKS = { low: "rarely", normal: "sometimes", high: "often" };

function setupOptionsSummary() {
  const f = $("format").value;
  const fmt = f === "auto" ? "format picked for you" : (FMT_LABEL[f] || f).toLowerCase();
  const sysOk = f === "auto" || f === "codebase";
  $("systems-row").classList.toggle("hidden", !sysOk);
  const sys = sysOk && $("systems").checked;
  $("su-options-sum").textContent = `${$("duration").value} min, ${sys && f === "auto" ? "codebase" : fmt}${sys ? " with concurrency topics" : ""}${$("research").checked ? ", research on" : ", no research"}`;
  const style = $("style").selectedOptions[0]?.textContent || "";
  $("int-settings-sum").textContent = `${style} interviewer · speaks up ${SPEAKS[$("proactivity").value] || ""}`;
}

// The "New problem" form opens over the list; closing keeps what you typed.
function openNew() {
  $("new-panel").classList.remove("hidden");
  document.body.classList.add("modal-open");
  setTimeout(() => $("prompt").focus(), 0);
}
function closeNew() {
  if ($("new-panel").classList.contains("hidden")) return;
  $("new-panel").classList.add("hidden");
  document.body.classList.remove("modal-open");
  $("new-btn").focus();
}

function initHome() {
  $("new-btn").onclick = openNew;
  $("new-close").onclick = closeNew;
  $("new-backdrop").onclick = closeNew;
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !$("new-panel").classList.contains("hidden") && !$("setup").classList.contains("hidden")) { e.preventDefault(); closeNew(); }
  });
  // Interviewer settings: a small popover in the top bar, remembered in this browser.
  const pop = $("int-settings-pop"), btn = $("int-settings-btn");
  const setOpen = (open) => { pop.classList.toggle("hidden", !open); btn.setAttribute("aria-expanded", String(open)); };
  btn.onclick = () => setOpen(pop.classList.contains("hidden"));
  document.addEventListener("pointerdown", (e) => { if (!pop.contains(e.target) && !btn.contains(e.target)) setOpen(false); });
  pop.addEventListener("keydown", (e) => { if (e.key === "Escape") { e.stopPropagation(); setOpen(false); btn.focus(); } });
  for (const id of ["style", "proactivity"]) {
    try { const v = localStorage.getItem("lc-" + id); if (v && [...$(id).options].some((o) => o.value === v)) $(id).value = v; } catch (e) { /* storage blocked */ }
    $(id).addEventListener("change", () => { try { localStorage.setItem("lc-" + id, $(id).value); } catch (e) { /* storage blocked */ } });
  }
}

function setupError(msg) { $("create-error").textContent = msg || ""; }

function initSetup() {
  initHome();
  const ex = $("examples");
  EXAMPLES.forEach((t) => {
    const b = document.createElement("button");
    b.type = "button";
    const short = t.split(":")[0];
    b.className = "chip"; b.textContent = short.length > 44 ? short.slice(0, 42).trimEnd() + "..." : short; b.title = t;
    b.onclick = () => {
      $("prompt").value = t; setupError(); $("prompt").focus();
      if (/^AI-enabled/.test(t)) { $("format").value = "ai"; $("format").dispatchEvent(new Event("change")); }
    };
    ex.appendChild(b);
  });
  if (/Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent)) document.querySelectorAll("#setup .mod-key").forEach((k) => { k.textContent = "⌘"; });
  if (!(window.SpeechRecognition || window.webkitSpeechRecognition)) {
    $("browser-note").textContent = "This browser has no speech recognition. Use Chrome or Edge to talk to the interviewer; typing still works.";
  }
  for (const id of ["duration", "format", "style", "proactivity", "research", "systems"]) $(id).addEventListener("change", setupOptionsSummary);
  setupOptionsSummary();
  $("prompt").addEventListener("input", () => setupError());
  $("create").onclick = async () => {
    const prompt = $("prompt").value.trim();
    if (!prompt && !S.uploads.length) { setupError("Describe the interview you want, or attach a file."); $("prompt").focus(); return; }
    const btn = $("create");
    btn.disabled = true; btn.setAttribute("aria-busy", "true"); btn.textContent = "Starting...";
    setupError();
    try {
      const fd = new FormData();
      fd.append("config", JSON.stringify({
        prompt, company: $("company").value.trim(), role: $("role").value.trim(), research: $("research").checked,
        duration: +$("duration").value, format: $("format").value, style: $("style").value, proactivity: $("proactivity").value,
        systems: ["auto", "codebase"].includes($("format").value) && $("systems").checked,
      }));
      for (const f of S.uploads) fd.append("files", f, f.name);
      const r = await fetch("/api/sessions/upload", { method: "POST", body: fd });
      if (!r.ok) throw new Error(await r.text());
      const { id } = await r.json();
      closeNew();
      location.hash = "s=" + id;
      connect(id);
    } catch (e) {
      setupError("Couldn't start: " + e.message);
      btn.disabled = false; btn.removeAttribute("aria-busy"); btn.textContent = "Prepare interview";
    }
  };
  // attachments
  const dz = $("dropzone");
  const addFiles = (list) => { for (const f of list) if (!S.uploads.some((u) => u.name === f.name)) S.uploads.push(f); setupError(); drawUploads(); };
  $("pick-files").onclick = (e) => { e.preventDefault(); $("files").click(); };
  $("files").onchange = () => { addFiles($("files").files); $("files").value = ""; };
  dz.addEventListener("dragover", (e) => { e.preventDefault(); dz.classList.add("over"); });
  dz.addEventListener("dragleave", () => dz.classList.remove("over"));
  dz.addEventListener("drop", (e) => { e.preventDefault(); dz.classList.remove("over"); addFiles(e.dataTransfer.files); });
  // Cmd/Ctrl+Enter from any text field in the form starts the interview
  document.querySelector("#setup .new-card").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && /^(TEXTAREA|INPUT)$/.test(e.target.tagName)) { e.preventDefault(); $("create").click(); }
  });
  // library search and filters
  $("lib-q").addEventListener("input", () => { LIB.q = $("lib-q").value; renderLibrary(); });
  $("lib-q").addEventListener("keydown", (e) => { if (e.key === "Escape" && $("lib-q").value) { e.stopPropagation(); $("lib-q").value = ""; LIB.q = ""; renderLibrary(); } });
  $("lib-fmt").onchange = () => { LIB.fmt = $("lib-fmt").value; renderLibrary(); };
  $("lib-co").onchange = () => { LIB.co = $("lib-co").value; renderLibrary(); };
  $("lib-sort").onchange = () => { LIB.sort = $("lib-sort").value; renderLibrary(); };
  // "/" jumps to the library search
  document.addEventListener("keydown", (e) => {
    if (e.key !== "/" || e.metaKey || e.ctrlKey || e.altKey || $("setup").classList.contains("hidden") || $("lib-tools").classList.contains("hidden") || !$("new-panel").classList.contains("hidden")) return;
    if (/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName) || document.activeElement?.isContentEditable) return;
    e.preventDefault(); $("lib-q").focus();
  });
}

const LIB = { items: null, q: "", fmt: "", co: "", sort: "recent" };

function libAgo(ts) {
  const d = new Date(ts * 1000), now = new Date();
  const days = Math.round((new Date(now.getFullYear(), now.getMonth(), now.getDate()) - new Date(d.getFullYear(), d.getMonth(), d.getDate())) / 86400000);
  if (days <= 0) return "today";
  if (days === 1) return "yesterday";
  if (days < 7) return `${days} days ago`;
  return d.toLocaleDateString(undefined, d.getFullYear() === now.getFullYear() ? { month: "short", day: "numeric" } : { month: "short", day: "numeric", year: "numeric" });
}

function libRecClass(rec) {
  if (/^(Strong Hire|Hire)$/.test(rec || "")) return "good";
  if (rec === "Lean Hire") return "mid";
  if (/No Hire/.test(rec || "")) return "bad";
  return "none";
}

const attemptRef = (a) => (a.session_dir || "").split("/").filter(Boolean).pop() || "";

function libResult(m) {
  const atts = m.attempts || [];
  if (!atts.length) return `<div class="lib-result todo"><span class="lib-new">Not practiced yet</span></div>`;
  const last = atts[atts.length - 1];
  const marks = atts.slice(-12).map((a) => {
    const t = `${a.solo ? "Solo practice: " : a.partner ? "Practice with a partner: " : ""}${a.recommendation || "No report"}, ${a.stages_passed}/${a.num_stages} stages, ${a.minutes} min, ${libAgo(a.at)}. Click to see the feedback.`;
    const ref = attemptRef(a);
    return ref ? `<a class="lib-mark ${libRecClass(a.recommendation)}" href="#r=${esc(ref)}" title="${esc(t)}" aria-label="${esc(t)}"></a>`
      : `<i class="lib-mark ${libRecClass(a.recommendation)}" title="${esc(t)}"></i>`;
  }).join("");
  const lastRef = attemptRef(last);
  const open = lastRef ? ` <a class="lib-feedback" href="#r=${esc(lastRef)}">See feedback</a>` : "";
  let older = "";
  if (atts.length > 1) {
    const rows = atts.slice().reverse().map((a) => {
      const ref = attemptRef(a);
      const t = `${a.solo ? "solo, " : a.partner ? "with partner, " : ""}${esc(a.recommendation || "no report")}, ${a.stages_passed} of ${a.num_stages} stages, ${a.minutes} min, ${esc(libAgo(a.at))}`;
      return `<li>${ref ? `<a href="#r=${esc(ref)}">${t}</a>` : t}</li>`;
    }).join("");
    older = `<details class="lib-attempts"><summary>All ${atts.length} attempts</summary><ul>${rows}</ul></details>`;
  }
  return `<div class="lib-result">
      <span class="lib-marks">${marks}</span>
      <span>Last${last.solo ? " (solo)" : last.partner ? " (with partner)" : ""}: <b class="lib-rec ${libRecClass(last.recommendation)}">${esc(last.recommendation || "no report")}</b>, ${last.stages_passed} of ${last.num_stages} stages, ${last.minutes} min, ${libAgo(last.at)}.${open}</span>
    </div>${older}`;
}

function libCard(m, grouped) {
  const div = document.createElement("article");
  div.className = "lib-item";
  const tid = "lib-t-" + String(m.id).replace(/[^\w-]/g, "_");
  div.setAttribute("aria-labelledby", tid);
  const meta = [
    `<span class="lib-fmt">${esc(FMT_LABEL[m.format] || m.format)}${m.systems ? " · concurrency" : ""}</span>`,
    m.company ? `<span class="lib-co">${esc(m.company)}</span>` : "",
    m.role ? `<span class="lib-role" title="${esc(m.role)}">${esc(m.role)}</span>` : "",
    `<span>${m.num_stages} ${m.num_stages === 1 ? "stage" : "stages"} · ${m.duration} min</span>`,
    `<span title="${esc(new Date(m.created_at * 1000).toLocaleString())}">made ${esc(libAgo(m.created_at))}</span>`,
  ].filter(Boolean).join('<span class="sep" aria-hidden="true">·</span>');
  div.innerHTML = `
    <div class="lib-main">
      <h3 class="lib-title" id="${tid}">${esc(m.title)}</h3>
      <div class="lib-meta">${meta}</div>
      ${libResult(m)}
      <details class="lib-prompt"><summary>Details</summary><div>
        ${m.based_on ? `<p><b>Modeled on:</b> ${esc(m.based_on)}</p>` : ""}
        <p><b>Your request:</b> ${esc(m.prompt)}</p>
      </div></details>
    </div>
    <div class="lib-actions">
      <button type="button" class="primary go" aria-describedby="${tid}">Practice</button>
      <div class="lib-more">
        <button type="button" class="more ghost" aria-haspopup="menu" aria-expanded="false" aria-label="More actions" title="More">⋯</button>
        <div class="lib-menu hidden" role="menu">
          <button type="button" class="variant" role="menuitem" title="Write a different problem from the same request (keeps your attached files and the research)">Generate similar</button>
          <button type="button" class="del" role="menuitem">Delete</button>
        </div>
      </div>
    </div>`;
  div.querySelector(".go").onclick = async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true; btn.textContent = "Starting...";
    const r = await fetch(`/api/library/${m.id}/start`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ duration: m.duration, style: $("style").value, proactivity: $("proactivity").value }),
    });
    if (!r.ok) { alert("Couldn't start: " + (await r.text())); btn.disabled = false; btn.textContent = "Practice"; return; }
    const { id } = await r.json();
    location.hash = "s=" + id;
    connect(id);
  };
  const more = div.querySelector(".more"), menu = div.querySelector(".lib-menu");
  const setMenu = (open) => {
    document.querySelectorAll(".lib-menu:not(.hidden)").forEach((x) => { if (x !== menu) { x.classList.add("hidden"); x.previousElementSibling.setAttribute("aria-expanded", "false"); } });
    menu.classList.toggle("hidden", !open); more.setAttribute("aria-expanded", String(open));
    if (open) menu.querySelector("button").focus();
  };
  more.onclick = () => setMenu(menu.classList.contains("hidden"));
  menu.addEventListener("keydown", (e) => { if (e.key === "Escape") { e.stopPropagation(); setMenu(false); more.focus(); } });
  div.querySelector(".variant").onclick = () => { setMenu(false); newVariant(m.id, m.duration, m); };
  const del = div.querySelector(".del");
  del.onclick = async () => {
    if (!del.classList.contains("confirm")) {
      del.classList.add("confirm"); del.textContent = "Click again to delete";
      setTimeout(() => { del.classList.remove("confirm"); del.textContent = "Delete"; }, 3000);
      return;
    }
    await fetch(`/api/library/${m.id}`, { method: "DELETE" });
    loadLibrary();
  };
  return div;
}

document.addEventListener("pointerdown", (e) => {
  if (e.target.closest(".lib-more")) return;
  document.querySelectorAll(".lib-menu:not(.hidden)").forEach((x) => { x.classList.add("hidden"); x.previousElementSibling.setAttribute("aria-expanded", "false"); });
});

function libFillSelect(sel, allLabel, values, labels) {
  const cur = sel.value;
  sel.innerHTML = `<option value="">${esc(allLabel)}</option>` + values.map((v) => `<option value="${esc(v)}">${esc(labels ? labels[v] || v : v)}</option>`).join("");
  sel.value = values.includes(cur) ? cur : "";
  return sel.value;
}

async function loadLibrary() {
  const el = $("library");
  let items;
  try {
    const r = await fetch("/api/library");
    if (!r.ok) throw new Error(r.statusText);
    items = await r.json();
  } catch (e) {
    el.innerHTML = '<div class="lib-empty">Couldn\'t load your saved problems. Check that the server is running, then reload the page.</div>';
    return;
  }
  LIB.items = items;
  loadSaved();
  $("lib-tools").classList.toggle("hidden", items.length < 4);
  const fmts = [...new Set(items.map((m) => m.format).filter(Boolean))];
  LIB.fmt = libFillSelect($("lib-fmt"), "All formats", fmts, FMT_LABEL);
  $("lib-fmt").classList.toggle("hidden", fmts.length < 2);
  const cos = [...new Set(items.map((m) => (m.company || "").trim()).filter(Boolean))].sort((a, b) => a.localeCompare(b));
  LIB.co = libFillSelect($("lib-co"), "All companies", cos);
  $("lib-co").classList.toggle("hidden", !cos.length);
  renderLibrary();
}

// Practice sessions saved with "Save and exit": pick one up where you left off.
async function loadSaved() {
  const el = $("saved-list");
  let items = [];
  try { const r = await fetch("/api/saved"); if (r.ok) items = await r.json(); } catch (e) { /* the list is optional */ }
  el.classList.toggle("hidden", !items.length);
  if (!items.length) { el.innerHTML = ""; return; }
  const mins = (s) => Math.floor((s || 0) / 60);
  el.innerHTML = `<h3>Unfinished practice</h3>` + items.map((x) => `
    <div class="saved-item" data-id="${esc(x.id)}">
      <div class="saved-main"><b>${esc(x.title)}</b>
        <div class="muted small">${x.mode === "partner" ? "with partner" : "solo"} · stage ${x.stage_idx + 1} of ${x.num_stages}: ${esc(x.stage_title)} · ${mins(x.elapsed)} of ${x.duration} min used · saved ${x.saved_at ? libAgo(x.saved_at) : ""}</div>
      </div>
      <button type="button" class="primary resume">Resume</button>
      <button type="button" class="discard" title="Remove from this list. The transcript and code stay in sessions/.">Discard</button>
    </div>`).join("");
  el.querySelectorAll(".saved-item").forEach((row) => {
    const id = row.dataset.id;
    row.querySelector(".resume").onclick = async (e) => {
      e.target.disabled = true; e.target.textContent = "Resuming...";
      const r = await fetch(`/api/sessions/${id}/resume`, { method: "POST" });
      if (!r.ok) { e.target.disabled = false; e.target.textContent = "Resume"; alert("Couldn't resume it: " + ((await r.json().catch(() => ({}))).detail || r.statusText)); return; }
      location.hash = "#s=" + id; location.reload();
    };
    const del = row.querySelector(".discard");
    del.onclick = async () => {
      if (!del.classList.contains("confirm")) { del.classList.add("confirm"); del.textContent = "Click again to discard"; return; }
      await fetch(`/api/saved/${id}`, { method: "DELETE" });
      loadSaved();
    };
  });
}

function renderLibrary() {
  const el = $("library"), items = LIB.items || [];
  const count = $("lib-count");
  if (!items.length) {
    count.textContent = "";
    el.innerHTML = '<div class="lib-empty first"><p>No problems yet. Describe the interview you want and it writes one for you, modeled on real reports.</p><button type="button" class="primary big" id="first-new">+ New problem</button><p class="muted small">Every problem you make is kept here, so you can practice it again or ask for a similar one.</p></div>';
    $("first-new").onclick = openNew;
    return;
  }
  const words = LIB.q.toLowerCase().split(/\s+/).filter(Boolean);
  let list = items.map((m, i) => ({ m, i })).filter(({ m }) => {
    if (LIB.fmt && m.format !== LIB.fmt) return false;
    if (LIB.co && (m.company || "").trim() !== LIB.co) return false;
    if (!words.length) return true;
    const hay = [m.title, m.company, m.role, m.prompt, m.based_on, FMT_LABEL[m.format]].join(" ").toLowerCase();
    return words.every((w) => hay.includes(w));
  });
  if (LIB.sort === "new") list.sort((a, b) => b.m.created_at - a.m.created_at);
  else if (LIB.sort === "todo") list.sort((a, b) => (a.m.attempts.length ? 1 : 0) - (b.m.attempts.length ? 1 : 0) || a.i - b.i);
  count.textContent = list.length === items.length ? `${items.length} saved` : `${list.length} of ${items.length} shown`;
  el.innerHTML = "";
  if (!list.length) {
    el.innerHTML = '<div class="lib-empty">No problems match these filters. <button type="button" class="linkish" id="lib-clear">Clear filters</button></div>';
    $("lib-clear").onclick = () => {
      LIB.q = LIB.fmt = LIB.co = ""; $("lib-q").value = $("lib-fmt").value = $("lib-co").value = "";
      renderLibrary(); $("lib-q").focus();
    };
    return;
  }
  // Problems made from the same request share m.family; show them together, in the
  // position of the family's first problem in the sorted list.
  const groups = new Map();
  for (const { m } of list) {
    const k = m.family || m.id;
    if (!groups.has(k)) groups.set(k, []);
    groups.get(k).push(m);
  }
  for (const ms of groups.values()) {
    if (ms.length === 1) { el.appendChild(libCard(ms[0], false)); continue; }
    const g = document.createElement("div");
    g.className = "lib-family";
    g.setAttribute("role", "group");
    const label = `${ms.length} problems from the same request`;
    g.setAttribute("aria-label", label);
    g.innerHTML = `<div class="lib-family-head">${label}</div>`;
    for (const m of ms) g.appendChild(libCard(m, true));
    el.appendChild(g);
  }
}

function drawUploads() {
  const ul = $("file-list");
  ul.innerHTML = "";
  S.uploads.forEach((f, i) => {
    const li = document.createElement("li");
    li.innerHTML = `<span class="fname">${esc(f.name)}</span> <span class="muted">${Math.max(1, Math.round(f.size / 1024))} KB</span><button type="button" aria-label="Remove ${esc(f.name)}">Remove</button>`;
    li.querySelector("button").onclick = () => { S.uploads.splice(i, 1); drawUploads(); };
    ul.appendChild(li);
  });
}

function show(screen) {
  for (const id of ["setup", "lobby", "live", "report"]) $(id).classList.toggle("hidden", id !== screen);
  if (screen === "setup") setTabTitle("");
}

// The browser tab shows the interview's title, so several open interviews are easy to tell apart.
function setTabTitle(title, prefix = "") {
  document.title = title ? prefix + title : "Live Code Interview";
}

// ------------------------------------------------------------------ WebSocket
function connect(id) {
  S.id = id;
  show("lobby");
  const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws/${id}`);
  S.ws = ws;
  ws.onmessage = (ev) => onMessage(JSON.parse(ev.data));
  ws.onclose = () => {
    if (S.state && S.state.status !== "ended") setTimeout(() => { if (S.ws === ws) connect(id); }, 1500);
  };
}
function send(msg) { if (S.ws && S.ws.readyState === 1) S.ws.send(JSON.stringify(msg)); }

function onMessage(m) {
  switch (m.type) {
    case "gone":
      location.hash = ""; show("setup"); break;
    case "state":
      applyState(m); break;
    case "status":
      $("lobby-status").textContent = m.message;
      if (S.state) S.state.status_message = m.message;
      break;
    case "transcript":
      S.state.transcript.push(m.entry);
      addTranscript(m.entry, true);
      break;
    case "thinking":
      setThinking(m.on); break;
    case "test_results":
      renderTests(m.result); break;
    case "run_output":
      renderRunOutput(m.result); break;
    case "highlight":
      showInterviewerHighlight(m.highlight); break;
    case "interviewer_edit":
      showHlPopup(m.edit, S.state?.interviewer_name || "Interviewer", "suggested a change to", true); break;
    case "edit_decision":
      for (const e of S.state?.transcript || []) if (e.proposal?.id === m.id) { e.proposal.status = m.status; drawAiEdit(e.proposal, "int"); }
      break;
    case "running":
      if (m.what === "tests") { switchConsole("tests"); $("console-tests").innerHTML = '<div class="muted">Running tests...</div>'; }
      else { switchConsole("output"); $("console-output").innerHTML = '<div class="muted">Running...</div>'; }
      break;
    case "code_replace":
      if (S.editor) { S.suppressSend = true; S.editor.setValue(m.code); S.suppressSend = false; }
      break;
    case "cell_output":
      onCellOutput(m); break;
    case "listing":
      S.listing = m.listing;
      for (const [p, c] of Object.entries(m.new_files || {})) if (!S.models[p]) { S.files[p] = c; makeModel(p, c); }
      if (S.renderedRepo) drawTree();
      break;
    case "ai_msg":
      if (S.state) {
        (S.state.ai_chat ||= []).push(m.entry); addAiMsg(m.entry, true);
        const first = (m.entry.edits || []).find((ed) => ed.status === "proposed");
        if (first && !S.diffShown) showDiffInFile(first, "ai");
      }
      break;
    case "ai_busy":
      if (S.state) S.state.ai_busy = m.on;
      setAiBusy(m.on); break;
    case "ai_edit":
      for (const e of S.state?.ai_chat || []) for (const ed of e.edits || []) if (ed.id === m.id) { ed.status = m.status; drawAiEdit(ed); }
      break;
    case "cells_cleared":
      for (const c of S.cells) { c.outputs = []; c.count = null; c.running = false; drawOutputs(c); }
      break;
  }
}

// ------------------------------------------------------------------ State
async function applyState(st) {
  const prev = S.state;
  if (st.status === "saved") { location.hash = ""; location.reload(); return; }  // saved and exited: back to your problems
  S.state = st;
  S.offset = st.server_now - Date.now() / 1000;
  setTabTitle(st.title || (st.status === "preparing" ? "Preparing interview..." : ""), st.status === "ended" ? "Feedback: " : "");

  if (st.status === "preparing" || st.status === "error" || (st.status === "ready")) {
    show("lobby");
    $("lobby-loading").classList.toggle("hidden", st.status !== "preparing");
    $("lobby-ready").classList.toggle("hidden", st.status !== "ready");
    $("lobby-error").classList.toggle("hidden", st.status !== "error");
    $("lobby-status").textContent = st.status_message || "Preparing...";
    if (st.status === "error") $("lobby-error-text").textContent = st.error;
    if (st.status === "ready") {
      $("lobby-title").textContent = st.title;
      $("regen-keep-row").classList.toggle("hidden", st.format !== "codebase");
      const fmtName = st.ai ? "AI-assisted: build from a spec with an AI assistant" : st.systems ? "multi-file codebase with concurrency: bugs + features" : { notebook: "Jupyter notebook", codebase: "multi-file codebase: bugs + features", coding: "Python editor with tests" }[st.format];
      $("lobby-meta").textContent = `${st.config.duration} minutes · ${st.num_stages} ${st.num_stages === 1 ? "stage" : "stages"} · ${fmtName} · interviewer: ${st.interviewer_name}`;
      $("lobby-based").textContent = !st.based_on ? "" : /^(modeled|based)/i.test(st.based_on) ? st.based_on : "Modeled on: " + st.based_on;
      const v = st.variant;
      $("lobby-variant").classList.toggle("hidden", !v);
      if (v) {
        const modeName = { close: "Close", balanced: "Balanced", different: "Very different" }[v.similarity] || "Balanced";
        $("lobby-variant").innerHTML = `<div class="vb-head">Why this problem <span class="muted small">· ${modeName} variant${v.notes ? ` · you asked: "${esc(v.notes)}"` : ""}</span></div>
          ${v.pitch ? `<p>${esc(v.pitch)}</p>` : ""}
          ${v.weak_spots.length ? `<div class="vb-label">Weak spots it drills, from your earlier reports</div><ul>${v.weak_spots.map((w) => `<li>${esc(w)}</li>`).join("")}</ul>` : ""}
          <div class="vb-foot">Checked against ${v.of.length} earlier problem${v.of.length === 1 ? "" : "s"} from the same request${v.rewritten ? "; the first draft was too similar and was rewritten" : ""}.</div>`;
      }
      $("lobby-overview").innerHTML = md(st.overview);
      const r = st.research;
      $("lobby-research").classList.toggle("hidden", !r);
      if (r) {
        let h = `<p><b>${esc(r.company)} · ${esc(r.role)} · ${esc(r.round)}</b> <span class="muted">(confidence: ${esc(r.confidence)})</span></p><p>${esc(r.interview_process)}</p>`;
        if (r.sources?.length) h += `<p class="muted">Sources:</p><ul>${r.sources.map((x) => `<li><a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.title || x.url)}</a></li>`).join("")}</ul>`;
        $("lobby-research-body").innerHTML = h;
      }
    }
    return;
  }
  if (st.status === "ended") {
    stopMic(); speechSynthesis.cancel();
    if (S.leaveOnEnd && st.report?.no_feedback) { S.leaveOnEnd = false; location.hash = ""; location.reload(); return; }
    renderReport(st);
    show("report");
    return;
  }
  // live or ending
  show("live");
  $("ending").classList.toggle("hidden", st.status !== "ending");
  if (st.status === "ending") { stopMic(); }
  $("live-title").textContent = st.title;
  $("int-name").textContent = st.interviewer_name + (st.partner ? " (practice partner)" : " (interviewer)");
  $("int-avatar").textContent = (st.interviewer_name || "?")[0];
  setupWorkArea(st);
  renderStages(st);
  drawSoloBar(st);
  // "I'm done": notebook answers, and stages the interviewer judges (no automatic finish when tests pass).
  const cur = (st.stages || [])[st.stage_idx];
  const judged = st.format !== "notebook" && cur && cur.completion === "interviewer";
  if (st.format !== "notebook") $("btn-submit").classList.toggle("hidden", !judged);
  $("btn-submit").textContent = st.format === "notebook" ? "Submit answer" : "I'm done";
  $("btn-submit").title = judged ? "Tell the interviewer this stage is finished. It checks your work and decides." : "";
  if (st.solo) $("btn-submit").classList.add("hidden");
  if (!prev || prev.transcript.length !== st.transcript.length || !$("transcript").childElementCount) {
    $("transcript").innerHTML = "";
    st.transcript.forEach((e) => addTranscript(e, false));
  }
  setThinking(st.thinking);
  if (st.last_test) renderTests(publicTests(st.last_test));
  drawAiPanel(st, prev);
}

function publicTests(res) {
  return {
    load_error: res.load_error, load_stdout: res.load_stdout,
    results: (res.results || []).map((r) => ({ name: r.label || r.name, stage: r.stage, hidden: r.hidden, status: r.status, error: r.hidden ? null : r.error, line: r.hidden ? null : r.line, stdout: r.hidden ? "" : r.stdout })),
  };
}

// ------------------------------------------------------------------ Lobby
async function startLive(extra = {}) {
  S.micOn = $("lobby-mic").checked;
  S.voiceOn = $("lobby-voice").checked;
  // Unlock audio + mic permission inside the click.
  try { speechSynthesis.speak(new SpeechSynthesisUtterance("")); } catch (e) {}
  if (S.micOn) {
    try { const s = await navigator.mediaDevices.getUserMedia({ audio: true }); s.getTracks().forEach((t) => t.stop()); }
    catch (e) { S.micOn = false; alert("Microphone permission was denied. You can still type to the interviewer."); }
  }
  updateToggles();
  send({ type: "mic", on: S.micOn });
  send({ type: "start", ...extra });
  if (S.micOn) startMic();
}
$("start").onclick = () => startLive();
// Practice with a partner: same mic and voice as an interview, but the other side helps you.
$("start-partner").onclick = () => startLive({ partner: true });

// Solo practice: no interviewer, no mic or voice.
$("start-solo").onclick = () => {
  S.micOn = false; S.voiceOn = false;
  updateToggles();
  send({ type: "mic", on: false });
  send({ type: "start", solo: true });
};

$("btn-pause").onclick = () => { if (S.state?.solo || S.state?.partner) send({ type: "pause", paused: !S.state.paused }); };

let nextArmed = null;
$("btn-next").onclick = () => {
  const st = S.state;
  if (!st?.solo && !st?.partner) return;
  const passed = st.stages?.[st.stage_idx]?.status === "passed";
  if (!passed && !nextArmed) {
    // Skipping an unsolved stage takes a second click (no blocking dialog).
    const btn = $("btn-next");
    btn.textContent = "Click again to skip";
    btn.classList.add("armed");
    nextArmed = setTimeout(() => { nextArmed = null; btn.classList.remove("armed"); drawSoloBar(S.state); }, 3000);
    return;
  }
  clearTimeout(nextArmed); nextArmed = null;
  $("btn-next").classList.remove("armed");
  send({ type: "next_stage" });
};

function drawSoloBar(st) {
  const solo = !!st.solo, practice = solo || !!st.partner;
  $("live").classList.toggle("solo", solo);
  for (const id of ["btn-pause", "btn-next"]) $(id).classList.toggle("hidden", !practice || st.status !== "live");
  for (const id of ["btn-mic", "btn-voice", "btn-cc"]) $(id).classList.toggle("hidden", solo);
  if (!practice) return;
  $("btn-pause").innerHTML = st.paused ? "▶ <span>Resume</span>" : "⏸ <span>Pause</span>";
  $("btn-pause").classList.toggle("on", !!st.paused);
  if (nextArmed) return;
  const passed = st.stages?.[st.stage_idx]?.status === "passed";
  const last = st.stage_idx === st.num_stages - 1;
  const btn = $("btn-next");
  btn.textContent = last ? (passed ? "Finish and get feedback" : "Skip and finish") : (passed ? "Next stage →" : "Skip stage");
  btn.classList.toggle("go", passed);
  btn.title = passed ? "" : "Move on without solving this stage";
}

// ------------------------------------------------------------------ Work area
async function setupWorkArea(st) {
  const nb = st.format === "notebook";
  const repo = st.format === "codebase";
  for (const id of ["btn-run", "btn-tests", "ctab-tests"]) $(id).classList.toggle("hidden", nb);
  $("btn-run").classList.toggle("hidden", nb || repo);
  $("btn-runfile").classList.toggle("hidden", !repo);
  for (const id of ["btn-interrupt", "btn-restart", "btn-addcell", "btn-submit"]) $(id).classList.toggle("hidden", !nb);
  $("console-hint").textContent = nb ? "Shift+Enter: run cell and go to next · ⌘/Ctrl+Enter: run in place"
    : repo ? "⌘/Ctrl+Enter: run tests · ⌘/Ctrl-click: go to definition · ⇧F12: references" : "⌘/Ctrl+Enter runs tests";

  $("btn-submit").disabled = st.phase !== "working";
  $("console").classList.toggle("nb", nb);
  if (repo) {
    $("editor").classList.add("hidden"); $("notebook").classList.add("hidden"); $("codebase").classList.remove("hidden");
    await renderRepo(st);
  } else if (nb) {
    // The notebook sits in the same frame as the codebase view: file panel on the left, tabs on top.
    $("editor").classList.add("hidden"); $("codebase").classList.remove("hidden");
    if ($("notebook").parentElement !== $("nb-host")) $("nb-host").appendChild($("notebook"));
    $("notebook").classList.remove("hidden");
    $("search").placeholder = "Search in text files";
    await renderRepo(st);
    if (!S.renderedNotebook) { switchConsole("output"); $("console-output").innerHTML = '<div class="muted">When you have an answer for the current question, say it out loud or type it, then press Submit answer.</div>'; }
    await renderNotebook(st.cells);
  } else {
    $("notebook").classList.add("hidden"); $("editor").classList.remove("hidden");
    await S.monacoReady;
    if (!S.editor) {
      S.editor = monaco.editor.create($("editor"), {
        value: st.code, language: "python", theme: "lc", fontSize: 14, fontFamily: "JetBrains Mono, SF Mono, Menlo, monospace",
        minimap: { enabled: false }, automaticLayout: true, scrollBeyondLastLine: false, tabSize: 4, insertSpaces: true,
        padding: { top: 10, bottom: 140 }, renderWhitespace: "none", wordWrap: "off",
      });
      let t = null;
      S.editor.onDidChangeModelContent(() => {
        if (S.suppressSend) return;
        clearTimeout(t);
        t = setTimeout(() => send({ type: "code", code: S.editor.getValue() }), 600);
      });
      S.editor.addCommand(monaco.KeyMod.CtrlCmd | monaco.KeyCode.Enter, () => runTests());
      trackSelection(S.editor, () => "solution.py");
      S.editor.focus();
    }
  }
}

function runTests() {
  if (S.editor) send({ type: "code", code: S.editor.getValue() });
  flushRepo();
  send({ type: "run_tests" });
}
$("btn-tests").onclick = runTests;
$("btn-run").onclick = () => { if (S.editor) send({ type: "code", code: S.editor.getValue() }); send({ type: "run_code" }); };
document.querySelectorAll(".ctab").forEach((b) => (b.onclick = () => switchConsole(b.dataset.tab)));
function switchConsole(tab) {
  $("ctab-tests").classList.toggle("on", tab === "tests");
  $("ctab-output").classList.toggle("on", tab === "output");
  $("console-tests").classList.toggle("hidden", tab !== "tests");
  $("console-output").classList.toggle("hidden", tab !== "output");
}

function renderTests(r) {
  const el = $("console-tests");
  if (r.load_error) {
    el.innerHTML = `<div class="test-summary fail">Your code didn't load</div><pre class="err">${esc(r.load_error)}</pre>`;
    return;
  }
  const passed = r.results.filter((x) => x.status === "passed").length;
  const all = passed === r.results.length;
  let html = `<div class="test-summary ${all ? "pass" : "fail"}">${passed} / ${r.results.length} tests passed</div>`;
  if (r.load_stdout) html += `<pre class="out">${esc(r.load_stdout)}</pre>`;
  for (const t of r.results) {
    const mark = t.status === "passed" ? "✓" : "✗";
    const name = t.hidden ? "Hidden test" : t.name;
    html += `<div class="test ${t.status}"><span class="st">${mark}</span><span class="name">${esc(name)}</span><span class="stage-tag">stage ${t.stage + 1}${t.status !== "passed" ? " · " + t.status : ""}</span>`;
    if (!t.hidden && t.status !== "passed") {
      if (t.line) html += `<pre class="line">${esc(t.line)}</pre>`;
      if (t.error) html += `<pre>${esc(t.error)}</pre>`;
    }
    if (!t.hidden && t.stdout) html += `<pre class="out">${esc(t.stdout)}</pre>`;
    html += `</div>`;
  }
  el.innerHTML = html;
  switchConsole("tests");
}

function renderRunOutput(r) {
  let html = "";
  if (r.pytest) html += `<div class="${r.ok ? "pass" : "fail"}"><b>pytest: ${esc(r.summary || (r.ok ? "passed" : "failed"))}</b></div>`;
  if (r.stdout) html += `<pre class="${r.pytest && !r.ok ? "err" : "out"}">${esc(r.stdout)}</pre>`;
  if (r.stderr) html += `<pre class="err">${esc(r.stderr)}</pre>`;
  if (!html) html = `<div class="muted">${r.ok ? "The file ran without errors but printed nothing." : "Failed."}</div>`;
  $("console-output").innerHTML = html;
  switchConsole("output");
}

// ------------------------------------------------------------------ Codebase
const langOf = (p) => p.endsWith(".py") ? "python" : p.endsWith(".md") ? "markdown" : p.endsWith(".json") ? "json" : p.match(/\.ya?ml$/) ? "yaml" : p.endsWith(".toml") ? "ini" : "plaintext";
const pendingFiles = new Set();
let repoTimer = null;

const NB = "@notebook";  // the notebook's tab in the file tab bar
const isNbMode = () => S.state && S.state.format === "notebook";

async function renderRepo(st) {
  await S.monacoReady;
  if (st.format === "notebook") S.listing = st.listing || [];
  if (S.renderedRepo) { drawTree(); return; }
  S.renderedRepo = true;
  S.files = { ...st.files };
  S.baseFiles = { ...st.base_files };
  S.repoEditor = monaco.editor.create($("repo-editor"), {
    model: null, theme: "lc", fontSize: 14, fontFamily: "JetBrains Mono, SF Mono, Menlo, monospace",
    minimap: { enabled: false }, automaticLayout: true, scrollBeyondLastLine: false, tabSize: 4, insertSpaces: true,
    padding: { top: 8, bottom: 140 },
  });
  S.repoEditor.addCommand(monaco.KeyMod.CtrlCmd | monaco.KeyCode.Enter, () => runTests());
  S.repoEditor.addCommand(monaco.KeyMod.CtrlCmd | monaco.KeyMod.Shift | monaco.KeyCode.KeyF, () => $("search").focus());
  trackSelection(S.repoEditor, () => S.activeFile !== NB ? S.activeFile : null);
  for (const [p, c] of Object.entries(S.files)) makeModel(p, c);
  drawTree();
  if (st.format === "notebook") { S.openTabs = [NB]; openFile(NB); return; }
  const first = Object.keys(S.files).find((p) => p.toLowerCase() === "readme.md") || Object.keys(S.files)[0];
  if (first) openFile(first);
}

function fmtSize(b) {
  return b < 1024 ? b + " B" : b < 1048576 ? Math.round(b / 1024) + " KB" : (b / 1048576).toFixed(1) + " MB";
}

function showView(v) {
  $("repo-editor").classList.toggle("hidden", v !== "editor");
  $("file-preview").classList.toggle("hidden", v !== "preview");
  $("nb-host").classList.toggle("hidden", v !== "nb");
  if (v !== "diff" && S.diffShown) closeDiffView(true);
}

function loadSnippet(path) {
  const ext = path.split(".").pop().toLowerCase();
  if (ext === "csv") return `pd.read_csv("${path}")`;
  if (ext === "tsv") return `pd.read_csv("${path}", sep="\\t")`;
  if (ext === "xlsx" || ext === "xls") return `pd.read_excel("${path}")`;
  if (ext === "parquet") return `pd.read_parquet("${path}")`;
  if (ext === "jsonl") return `pd.read_json("${path}", lines=True)`;
  if (ext === "json") return `pd.read_json("${path}")`;
  return "";
}

async function loadPreview(path) {
  const box = $("file-preview");
  box.innerHTML = '<div class="muted">Loading...</div>';
  let d;
  try { d = await (await fetch(`/api/sessions/${S.id}/preview?path=${encodeURIComponent(path)}`)).json(); }
  catch (e) { d = { error: String(e) }; }
  if (S.activeFile !== path) return;
  if (d.error) { box.innerHTML = `<div class="muted">Can't preview ${esc(path)}: ${esc(d.error)}</div>`; return; }
  if (d.kind === "table") {
    const snip = loadSnippet(path);
    box.innerHTML = `<div class="fp-head"><b>${esc(path)}</b><span class="muted small">${d.rows ?? "?"} rows × ${d.columns.length} columns${d.rows > 100 ? " · showing the first 100" : ""}${snip ? ` · load with <code>${esc(snip)}</code>` : ""}</span></div>
      <div class="fp-cols">${d.columns.map((c) => `<span>${esc(c.name)} <i>${esc(c.dtype)}</i></span>`).join("")}</div>
      ${DOMPurify.sanitize(d.html)}`;
  } else {
    box.innerHTML = `<div class="fp-head"><b>${esc(path)}</b></div><pre></pre>`;
    box.querySelector("pre").textContent = d.text;
  }
}

function makeModel(path, content) {
  const m = monaco.editor.createModel(content, langOf(path), monaco.Uri.parse("file:///" + path));
  m.onDidChangeContent(() => {
    S.files[path] = m.getValue();
    pendingFiles.add(path);
    clearTimeout(repoTimer);
    repoTimer = setTimeout(flushRepo, 600);
    markModified(path);
  });
  S.models[path] = m;
  return m;
}

function flushRepo() {
  clearTimeout(repoTimer);
  for (const p of pendingFiles) send({ type: "file", path: p, content: S.files[p] });
  pendingFiles.clear();
}

function markModified(path) {
  const mod = S.files[path] !== S.baseFiles[path];
  document.querySelectorAll(`[data-path="${CSS.escape(path)}"]`).forEach((e) => e.classList.toggle("mod", mod));
}

function drawTree() {
  const tree = $("file-tree");
  tree.innerHTML = "";
  const nbMode = isNbMode();
  const info = {};
  if (nbMode) {
    for (const f of S.listing || []) info[f.path] = f;
    for (const p of Object.keys(S.files)) if (!info[p]) info[p] = { path: p, kind: "text", size: S.files[p].length };
    const el = document.createElement("div");
    el.className = "tree-file nbfile" + (S.activeFile === NB ? " on" : "");
    el.textContent = "📓 notebook.ipynb";
    el.onclick = () => openFile(NB);
    tree.appendChild(el);
  }
  const paths = (nbMode ? Object.keys(info) : Object.keys(S.files)).sort((a, b) => {
    const da = a.includes("/"), db = b.includes("/");
    return da === db ? a.localeCompare(b) : (da ? -1 : 1);
  });
  let lastDir = null;
  for (const p of paths) {
    const parts = p.split("/");
    const dir = parts.slice(0, -1).join("/");
    if (dir !== lastDir && dir) tree.insertAdjacentHTML("beforeend", `<div class="tree-dir">📁 ${esc(dir)}/</div>`);
    lastDir = dir;
    const el = document.createElement("div");
    const f = info[p];
    const isText = !f || f.kind === "text";
    el.className = "tree-file" + (p === S.activeFile ? " on" : "") + (isText && S.files[p] !== S.baseFiles[p] ? " mod" : "") + (isText ? "" : " data");
    el.dataset.path = p;
    el.style.paddingLeft = (10 + (parts.length - 1) * 12) + "px";
    el.textContent = parts[parts.length - 1];
    if (f && !isText) el.insertAdjacentHTML("beforeend", `<span class="sz">${fmtSize(f.size)}</span>`);
    el.title = p;
    el.onclick = () => openFile(p);
    tree.appendChild(el);
  }
}

function drawTabs() {
  const bar = $("file-tabs");
  bar.innerHTML = "";
  for (const p of S.openTabs) {
    const t = document.createElement("div");
    if (p === NB) {
      t.className = "ftab pin" + (p === S.activeFile ? " on" : "");
      t.innerHTML = '<span class="n">📓 notebook.ipynb</span>';
      t.onclick = () => openFile(NB);
      bar.appendChild(t);
      continue;
    }
    const text = !!S.models[p];
    t.className = "ftab" + (p === S.activeFile ? " on" : "") + (text && S.files[p] !== S.baseFiles[p] ? " mod" : "");
    t.dataset.path = p;
    t.innerHTML = `<span class="n">${esc(p.split("/").pop())}</span><span class="x" title="Close">✕</span>`;
    t.title = p;
    t.onclick = (e) => {
      if (e.target.classList.contains("x")) { closeTab(p); e.stopPropagation(); } else openFile(p);
    };
    bar.appendChild(t);
  }
}

function isTestFile(p) { const n = (p || "").split("/").pop(); return n.endsWith(".py") && (n.startsWith("test_") || n.endsWith("_test.py")); }
function labelRunFile(p) {
  const t = isTestFile(p);
  $("btn-runfile").textContent = t ? "Run this test file" : "Run this file";
  $("btn-runfile").title = t ? "Runs pytest on just this file, so you can run tests you wrote" : "Runs the open file as a script (python -m for files inside a package)";
}
function openFile(path, line) {
  labelRunFile(path);
  let view;
  if (path === NB) view = "nb";
  else if (S.models[path]) view = "editor";
  else if (isNbMode() && (S.listing || []).some((f) => f.path === path)) view = "preview";
  else return;
  if (!S.openTabs.includes(path)) S.openTabs.push(path);
  // Remember where you were in the file you're leaving (scroll, cursor, folds), and restore it when you come back.
  const cur = S.repoEditor?.getModel();
  if (cur) S.viewStates[cur.uri.toString()] = S.repoEditor.saveViewState();
  const cameFrom = S.activeFile;
  S.activeFile = path;
  showView(view);
  if (view === "editor") {
    const model = S.models[path];
    if (S.repoEditor.getModel() !== model) {
      S.repoEditor.setModel(model);
      const vs = S.viewStates[model.uri.toString()];
      if (vs) S.repoEditor.restoreViewState(vs);
    }
    if (line) { S.repoEditor.revealLineInCenter(line); S.repoEditor.setPosition({ lineNumber: line, column: 1 }); }
    S.repoEditor.focus();
    if (cameFrom !== path) reopenPendingDiff(path);
  } else if (view === "preview") loadPreview(path);
  else {
    requestAnimationFrame(relayoutEditors);
    if (view === "nb" && cameFrom !== path) for (const k of Object.keys(S.diffPending || {})) if (k.startsWith("cell:")) reopenPendingDiff(k);
  }
  drawTabs(); drawTree();
  send({ type: "active_file", path: path === NB ? "" : path });
}

function closeTab(path) {
  const i = S.openTabs.indexOf(path);
  if (i === -1 || path === NB) return;
  S.openTabs.splice(i, 1);
  if (S.activeFile === path) {
    const next = S.openTabs[Math.max(0, i - 1)];
    if (next) openFile(next); else { S.activeFile = null; S.repoEditor.setModel(null); drawTabs(); drawTree(); }
  } else drawTabs();
}

$("btn-newfile").onclick = () => {
  const p = (prompt("New file path (e.g. pkg/helpers.py)") || "").trim().replace(/^\/+/, "");
  if (!p || S.files[p] !== undefined || p.split("/").includes("..")) return;
  S.files[p] = "";
  makeModel(p, "");
  send({ type: "file", path: p, content: "" });
  drawTree(); openFile(p);
};

let searchTimer = null;
$("search").addEventListener("input", () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => {
    const q = $("search").value;
    const out = $("search-results");
    out.innerHTML = "";
    if (q.length < 2) return;
    let n = 0;
    for (const [p, c] of Object.entries(S.files)) {
      c.split("\n").forEach((line, i) => {
        if (n >= 80 || !line.toLowerCase().includes(q.toLowerCase())) return;
        n++;
        const d = document.createElement("div");
        d.className = "hit";
        d.innerHTML = `<div class="p">${esc(p)}:${i + 1}</div><code>${esc(line.trim())}</code>`;
        d.onclick = () => openFile(p, i + 1);
        out.appendChild(d);
      });
    }
    if (!n) out.innerHTML = '<div class="hit muted">No matches</div>';
  }, 150);
});
$("search").addEventListener("keydown", (e) => { if (e.key === "Escape") { $("search").value = ""; $("search-results").innerHTML = ""; } });
$("btn-runfile").onclick = () => { flushRepo(); if (S.activeFile) send({ type: "run_file", path: S.activeFile }); };

// ------------------------------------------------------------------ Code navigation
// ⌘/Ctrl-click or F12: go to definition. Shift+F12: find references. Hover: signature and docstring.
// The server answers with jedi; project files are Monaco models named file:///<path>.
function navPath(model) {
  return model.uri.scheme === "file" ? model.uri.path.replace(/^\//, "") : null;  // null: a notebook cell or the single-file editor
}

function navUri(model, path) {
  if (path === "__cell__.py" || path === "solution.py") return model.uri;  // same cell / same file
  return monaco.Uri.parse("file:///" + path);
}

async function navCall(action, model, pos) {
  if (!S.id || !model.getWordAtPosition(pos)) return null;
  flushRepo();
  try {
    const r = await fetch(`/api/sessions/${S.id}/nav`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action, path: navPath(model), source: model.getValue(), line: pos.lineNumber, column: pos.column - 1 }),
    });
    return r.ok ? await r.json() : null;
  } catch (e) { return null; }
}

// Monaco rejects promises with "Canceled" when a hover or lookup is dismissed; that's not an error.
window.addEventListener("unhandledrejection", (e) => { if (e.reason && e.reason.name === "Canceled") e.preventDefault(); });

function registerPythonNav() {
  monaco.languages.registerDefinitionProvider("python", {
    async provideDefinition(model, pos) {
      const d = await navCall("definition", model, pos);
      return (d?.results || []).map((x) => ({
        uri: navUri(model, x.path), range: new monaco.Range(x.line, x.column + 1, x.line, x.column + 1),
      }));
    },
  });
  monaco.languages.registerReferenceProvider("python", {
    async provideReferences(model, pos) {
      const d = await navCall("references", model, pos);
      return (d?.results || []).map((x) => ({
        uri: navUri(model, x.path), range: new monaco.Range(x.line, x.column + 1, x.line, x.column + 1 + x.length),
      }));
    },
  });
  // Suggestions as you type: after "." and on names. Notebook cells ask the live kernel (it knows df's columns).
  const KIND = { function: "Function", method: "Method", class: "Class", module: "Module", instance: "Variable", statement: "Variable",
    keyword: "Keyword", param: "Variable", property: "Property", path: "File", magic: "Function" };
  monaco.languages.registerCompletionItemProvider("python", {
    triggerCharacters: ["."],
    async provideCompletionItems(model, pos) {
      if (!S.id) return { suggestions: [] };
      flushRepo();
      const cell = S.cells.find((c) => S.cellEditors[c.id]?.getModel() === model);
      const before = cell ? S.cells.slice(0, S.cells.indexOf(cell)).map((c) => S.cellEditors[c.id]?.getValue() ?? c.source).join("\n") : "";
      let d = null;
      try {
        const r = await fetch(`/api/sessions/${S.id}/nav`, {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ action: "complete", path: cell ? null : navPath(model), source: model.getValue(), before, line: pos.lineNumber, column: pos.column - 1 }),
        });
        d = r.ok ? await r.json() : null;
      } catch (e) { d = null; }
      const items = d?.items || [];
      return {
        suggestions: items.map((x, i) => ({
          label: x.label, insertText: x.label, sortText: String(i).padStart(4, "0"),
          kind: monaco.languages.CompletionItemKind[KIND[x.type] || "Text"],
          range: new monaco.Range(pos.lineNumber, Math.max(1, pos.column - (x.replace || 0)), pos.lineNumber, pos.column),
        })),
      };
    },
  });
  monaco.languages.registerHoverProvider("python", {
    async provideHover(model, pos) {
      const d = await navCall("hover", model, pos);
      return d?.text ? { contents: [{ value: d.text }] } : null;
    },
  });
  // Jumping to another file: open it in our tabbed editor instead of Monaco's default (which does nothing).
  monaco.editor.registerEditorOpener({
    openCodeEditor(source, resource, sel) {
      const p = resource.scheme === "file" ? resource.path.replace(/^\//, "") : null;
      if (!p || !S.models[p]) return false;
      openFile(p, sel ? (sel.startLineNumber || sel.lineNumber) : undefined);
      return true;
    },
  });
}

// ------------------------------------------------------------------ Notebook
async function renderNotebook(cells) {
  await S.monacoReady;
  if (!S.renderedNotebook) {
    S.cells = cells.map((c) => ({ ...c }));
    $("notebook").innerHTML = "";
    S.cells.forEach((c) => mountCell(c, null));
    S.renderedNotebook = true;
    if (S.cells[0]) focusCell(S.cells[S.cells.length - 1].id);
  } else {
    // Fill in outputs the server has that we don't (e.g. after a page reload). Never wipe local outputs here;
    // a kernel restart clears them through its own message.
    const byId = Object.fromEntries(cells.map((c) => [c.id, c]));
    for (const c of S.cells) {
      const sc = byId[c.id];
      if (sc && !c.running && !(c.outputs || []).length && (sc.outputs || []).length) { c.outputs = sc.outputs; c.count = sc.count; drawOutputs(c); }
    }
  }
}

function mountCell(cell, afterId) {
  const el = document.createElement("div");
  el.className = "cell"; el.id = "cell-" + cell.id;
  el.innerHTML = `
    <div class="cell-gutter"><span class="cell-count">[${cell.count ?? " "}]</span><button class="cell-run" title="Run (Shift+Enter)">▶</button></div>
    <div class="cell-box">
      <div class="cell-tools"><button data-a="top" title="Run from the top: every cell above, then this one (stops at an error)">⤒▶</button><button data-a="up" title="Move up">↑</button><button data-a="down" title="Move down">↓</button><button data-a="add" title="Add cell below">+</button><button data-a="del" title="Delete">✕</button></div>
      <div class="cell-editor"></div>
      <div class="cell-outputs"></div>
    </div>`;
  const nb = $("notebook");
  if (afterId && $("cell-" + afterId)) $("cell-" + afterId).after(el); else nb.appendChild(el);

  const edEl = el.querySelector(".cell-editor");
  const ed = monaco.editor.create(edEl, {
    value: cell.source, language: "python", theme: "lc", fontSize: 13.5, fontFamily: "JetBrains Mono, SF Mono, Menlo, monospace",
    minimap: { enabled: false }, scrollBeyondLastLine: false, lineNumbers: "off", glyphMargin: false, folding: false,
    lineDecorationsWidth: 10, overviewRulerLanes: 0, renderLineHighlight: "none", wordWrap: "on",
    scrollbar: { vertical: "hidden", alwaysConsumeMouseWheel: false }, padding: { top: 4, bottom: 4 }, automaticLayout: false,
    fixedOverflowWidgets: true,  // suggestions and hovers float over the cells below instead of being cut off by this cell
  });
  const fit = () => { const h = Math.max(30, ed.getContentHeight()); edEl.style.height = h + "px"; ed.layout({ width: edEl.clientWidth, height: h }); };
  ed.onDidContentSizeChange(fit);
  new ResizeObserver(() => ed.layout({ width: edEl.clientWidth, height: Math.max(30, ed.getContentHeight()) })).observe(edEl);
  fit();
  let t = null;
  ed.onDidChangeModelContent(() => { cell.source = ed.getValue(); clearTimeout(t); t = setTimeout(sendCells, 700); });
  ed.onDidFocusEditorText(() => focusCell(cell.id, false));
  // Per-editor key handling. (Monaco's addCommand only reaches the last-created editor when there are several.)
  ed.onKeyDown((e) => {
    if (e.keyCode !== monaco.KeyCode.Enter) return;
    if (e.shiftKey && !e.ctrlKey && !e.metaKey) { e.preventDefault(); e.stopPropagation(); runCell(cell.id, true); }
    else if (e.ctrlKey || e.metaKey) { e.preventDefault(); e.stopPropagation(); runCell(cell.id, false); }
  });
  S.cellEditors[cell.id] = ed;
  trackSelection(ed, () => { const i = S.cells.findIndex((x) => x.id === cell.id); return i >= 0 ? `cell ${i + 1}` : null; });

  el.querySelector(".cell-run").onclick = () => runCell(cell.id, false);
  el.querySelectorAll(".cell-tools button").forEach((b) => (b.onclick = () => cellAction(cell.id, b.dataset.a)));
  drawOutputs(cell);
}

function sendCells() { send({ type: "cells", cells: S.cells.map((c) => ({ id: c.id, source: c.source })) }); }
function focusCell(id, focusEditor = true) {
  S.focusedCell = id;
  document.querySelectorAll(".cell").forEach((e) => e.classList.toggle("focused", e.id === "cell-" + id));
  if (focusEditor && S.cellEditors[id]) S.cellEditors[id].focus();
}
function newCell(afterId) {
  const c = { id: Math.random().toString(36).slice(2, 10), source: "", outputs: [], count: null };
  const i = S.cells.findIndex((x) => x.id === afterId);
  S.cells.splice(i + 1, 0, c);
  mountCell(c, afterId);
  sendCells();
  focusCell(c.id);
  return c;
}
function cellAction(id, a) {
  const i = S.cells.findIndex((c) => c.id === id);
  if (a === "top") runFromTop(id);
  else if (a === "add") newCell(id);
  else if (a === "del") {
    if (S.cells.length === 1) return;
    S.cellEditors[id].dispose(); delete S.cellEditors[id];
    $("cell-" + id).remove(); S.cells.splice(i, 1); sendCells();
  } else if (a === "up" && i > 0) {
    [S.cells[i - 1], S.cells[i]] = [S.cells[i], S.cells[i - 1]];
    $("cell-" + S.cells[i].id).before($("cell-" + id)); sendCells();
  } else if (a === "down" && i < S.cells.length - 1) {
    [S.cells[i + 1], S.cells[i]] = [S.cells[i], S.cells[i + 1]];
    $("cell-" + S.cells[i].id).after($("cell-" + id)); sendCells();
  }
}
// Run every cell from the top down to this one, in order; the server stops at the first error.
function runFromTop(id) {
  for (const c of S.cells) if (S.cellEditors[c.id]) c.source = S.cellEditors[c.id].getValue();
  const i = S.cells.findIndex((x) => x.id === id);
  if (i < 0) return;
  send({ type: "run_cells", ids: S.cells.slice(0, i + 1).map((x) => x.id), cells: S.cells.map((x) => ({ id: x.id, source: x.source })) });
}
function runCell(id, advance) {
  const c = S.cells.find((x) => x.id === id);
  if (!c) return;
  c.source = S.cellEditors[id].getValue();
  send({ type: "run_cell", id, cells: S.cells.map((x) => ({ id: x.id, source: x.source })) });
  if (advance) {
    const i = S.cells.findIndex((x) => x.id === id);
    if (i === S.cells.length - 1) newCell(id); else focusCell(S.cells[i + 1].id);
  }
}
function onCellOutput(m) {
  const c = S.cells.find((x) => x.id === m.id);
  if (!c) return;
  c.outputs = m.outputs; c.count = m.count; c.running = m.running;
  drawOutputs(c);
}
function drawOutputs(c) {
  const el = $("cell-" + c.id);
  if (!el) return;
  el.classList.toggle("running", !!c.running);
  el.querySelector(".cell-count").textContent = `[${c.count ?? " "}]`;
  const out = el.querySelector(".cell-outputs");
  out.innerHTML = "";
  for (const o of c.outputs || []) {
    if (o.type === "stream") out.insertAdjacentHTML("beforeend", `<pre class="${o.name === "stderr" ? "err" : "out"}">${esc(o.text)}</pre>`);
    else if (o.type === "error") out.insertAdjacentHTML("beforeend", `<pre class="err">${esc(o.text)}</pre>`);
    else if (o.type === "data") {
      if (o.png) out.insertAdjacentHTML("beforeend", `<img src="data:image/png;base64,${o.png}">`);
      else if (o.html) out.insertAdjacentHTML("beforeend", `<div>${DOMPurify.sanitize(o.html)}</div>`);
      else if (o.text) out.insertAdjacentHTML("beforeend", `<pre class="out">${esc(o.text)}</pre>`);
    }
  }
}
$("btn-addcell").onclick = () => newCell(S.focusedCell || S.cells[S.cells.length - 1]?.id);
$("btn-interrupt").onclick = () => send({ type: "interrupt" });
$("btn-restart").onclick = () => send({ type: "restart_kernel" });
$("btn-submit").onclick = () => { if (S.state?.format === "notebook") sendCells(); send({ type: "submit" }); };

// ------------------------------------------------------------------ Problem panel
function renderStages(st) {
  const n = st.num_stages, cur = st.stage_idx;
  const dots = $("stage-dots");
  dots.innerHTML = "";
  for (let i = 0; i < n; i++) {
    const s = st.stages[i];
    const d = document.createElement("span");
    const status = s ? s.status : "locked";
    d.className = "sdot " + (i === cur ? "current " : "") + status;
    d.textContent = (status === "passed" ? "✓ " : "") + ({ notebook: "Q", codebase: "Ticket " }[st.format] || "Level ") + (i + 1);
    dots.appendChild(d);
  }
  if (st.phase === "followup") dots.insertAdjacentHTML("beforeend", `<span class="phase-pill">discussion</span>`);

  const newStage = cur !== S.lastStageIdx;
  if (newStage) S.stageView = cur;
  const tabs = $("stage-tabs");
  tabs.innerHTML = "";
  tabs.insertAdjacentHTML("beforeend", `<button class="tab ${S.stageView === -1 ? "on" : ""}" data-i="-1">Overview</button>`);
  for (let i = 0; i < n; i++) {
    const locked = i >= st.stages.length;
    tabs.insertAdjacentHTML("beforeend", `<button class="tab ${i === S.stageView ? "on" : ""} ${locked ? "locked" : ""}" data-i="${i}">${locked ? "🔒 " : ""}${{ notebook: "Q", codebase: "Ticket " }[st.format] || "Level "}${i + 1}</button>`);
  }
  tabs.querySelectorAll(".tab").forEach((b) => (b.onclick = () => {
    const i = +b.dataset.i;
    if (i >= st.stages.length) return;
    S.stageView = i; renderStages(S.state);
  }));
  const body = $("problem-body");
  if (S.stageView === -1) {
    body.innerHTML = `<div class="md">${md(st.overview)}</div>`;
  } else {
    const s = st.stages[S.stageView];
    let html = `<div class="stage-title">${esc(s.title)}</div><div class="md">${md(s.prompt_markdown)}</div>`;
    if (s.visible_tests.length || s.hidden_count) {
      html += `<div class="sample-tests md"><h4>Sample tests</h4>`;
      for (const t of s.visible_tests) html += `<pre><code>${esc("# " + t.name + "\n" + t.code)}</code></pre>`;
      if (s.hidden_count) html += `<p class="muted small">+ ${s.hidden_count} hidden ${s.hidden_count === 1 ? "test" : "tests"}</p>`;
      html += `</div>`;
    }
    if (s.completion === "interviewer" && st.format !== "notebook" && s.status === "in_progress")
      html += `<p class="muted small done-note">Passing the checks doesn't end this one. When you think it's done, press <b>I'm done</b> or tell ${esc(st.interviewer_name || "the interviewer")}.</p>`;
    body.innerHTML = html;
  }
  if (newStage && S.lastStageIdx !== -1) { body.classList.remove("flash"); void body.offsetWidth; body.classList.add("flash"); }
  S.lastStageIdx = cur;
}

// ------------------------------------------------------------------ Highlights
// The candidate's selection goes to the interviewer; the interviewer can point at lines on the candidate's screen.
let lastSelKey = "";
function trackSelection(ed, targetOf) {
  let t = null;
  ed.onDidChangeCursorSelection(() => {
    clearTimeout(t);
    t = setTimeout(() => {
      const sel = ed.getSelection();
      const model = ed.getModel();
      const target = targetOf();
      let msg = { type: "selection", target: null, text: "" };
      if (sel && model && target && !sel.isEmpty()) {
        const text = model.getValueInRange(sel);
        if (text.trim()) msg = { type: "selection", target, start_line: sel.startLineNumber, end_line: sel.endLineNumber, text };
      }
      const key = msg.text ? `${msg.target}:${msg.start_line}:${msg.end_line}:${msg.text.length}` : "";
      if (key === lastSelKey) return;
      lastSelKey = key;
      S.sel = msg.text ? msg : null;
      drawAiCtx();
      send(msg);
    }, 350);
  });
}

let ihl = null;  // {model, ids, timer}
// Esc in any editor clears the interviewer's highlight (Esc still closes suggestions etc. as usual).
let ihlEscHooked = false;
function hookIhlEsc() {
  if (ihlEscHooked || !window.monaco) return;
  ihlEscHooked = true;
  const hook = (ed) => ed.onKeyDown((e) => { if (e.keyCode === monaco.KeyCode.Escape && ihl) { clearInterviewerHighlight(); hideHlPopup(); } });
  monaco.editor.getEditors?.().forEach(hook);
  monaco.editor.onDidCreateEditor(hook);
}
function clearInterviewerHighlight() {
  if (!ihl) return;
  clearTimeout(ihl.timer);
  try { ihl.model.deltaDecorations(ihl.ids, []); } catch {}
  ihl = null;
}
// Where a highlight lives: the editor and model it's in, and whether you can see it right now.
function hlTarget(h) {
  if (h.cell_id || /^cell \d+$/.test(h.target)) {
    const id = h.cell_id && S.cellEditors[h.cell_id] ? h.cell_id : S.cells[Number(h.target.split(" ")[1]) - 1]?.id;
    const ed = S.cellEditors[id];
    return ed ? { ed, model: ed.getModel(), cellId: id, onScreen: S.activeFile === NB || !S.openTabs.includes(NB) } : null;
  }
  if (S.state?.format === "coding") return S.editor ? { ed: S.editor, model: S.editor.getModel(), onScreen: true } : null;
  const model = S.models[h.target];
  return model ? { ed: S.repoEditor, model, onScreen: S.activeFile === h.target } : null;
}

// The interviewer pointed at code. Mark the lines quietly (no file switch, no scrolling, cursor untouched)
// and show a small popup at the side; you choose whether to go look.
async function showInterviewerHighlight(h, verb = "highlighted") {
  if (!h) return;
  await S.monacoReady;
  const t = hlTarget(h);
  if (!t || !t.model) return;
  hookIhlEsc();
  clearInterviewerHighlight();
  const who = S.state?.interviewer_name || "Interviewer";
  // The name label is drawn by CSS (Monaco's injected text didn't render here).
  let st = $("ihl-style");
  if (!st) { st = document.createElement("style"); st.id = "ihl-style"; document.head.appendChild(st); }
  st.textContent = `.monaco-editor .ihl-label::after { content: "   ◂ ${who.replace(/["\\]/g, "")}"; }`;
  const model = t.model;
  const end = Math.min(h.end_line, model.getLineCount());
  const ids = model.deltaDecorations([], [{
    range: new monaco.Range(h.start_line, 1, end, model.getLineMaxColumn(end)),
    options: {
      isWholeLine: true, className: "ihl-line", linesDecorationsClassName: "ihl-gutter",
      hoverMessage: { value: `Highlighted by ${who}. Press Esc to clear.` },
      overviewRuler: { color: "#e0a63a", position: monaco.editor.OverviewRulerLane.Full },
    },
  }, {
    range: new monaco.Range(h.start_line, model.getLineMaxColumn(h.start_line), h.start_line, model.getLineMaxColumn(h.start_line)),
    options: { afterContentClassName: "ihl-label" },
  }]);
  ihl = { model, ids, timer: setTimeout(clearInterviewerHighlight, 90000) };
  showHlPopup(h, who, verb);
}

// The interviewer typed a small fix into your code (an import, a typo). It goes in as one normal edit,
// so Cmd/Ctrl+Z undoes it, and the changed lines are marked like a highlight.
// Where the interviewer's suggested edit goes in the file as it is now, or null if those lines changed.
function planInterviewerEdit(ed, model) {
  const n = model.getLineCount();
  const lineAt = (i) => (i >= 1 && i <= n ? model.getLineContent(i) : null);
  // You may have typed since the interviewer looked, so find the lines again near where they were.
  const want = ed.mode === "replace" ? ed.old_text.split("\n") : (ed.anchor == null ? null : [ed.anchor]);
  const matchesAt = (a) => want.every((l, k) => lineAt(a + k) === l);
  let a = ed.start_line;
  if (want && !matchesAt(a)) {
    let found = 0;
    for (let d = 1; d <= n && !found; d++) {
      if (matchesAt(a - d)) found = a - d; else if (matchesAt(a + d)) found = a + d;
    }
    if (found) a = found;
    else if (ed.mode === "replace") return null;  // the code changed under it; don't guess
  }
  let range, text;
  const newLines = ed.new_text === "" ? [] : ed.new_text.split("\n");
  if (ed.mode === "insert") {
    if (a > n) { range = new monaco.Range(n, model.getLineMaxColumn(n), n, model.getLineMaxColumn(n)); text = "\n" + ed.new_text; }
    else { range = new monaco.Range(a, 1, a, 1); text = ed.new_text + "\n"; }
  } else {
    const b = a + (ed.end_line - ed.start_line);
    if (newLines.length) { range = new monaco.Range(a, 1, b, model.getLineMaxColumn(b)); text = ed.new_text; }
    else if (b < n) { range = new monaco.Range(a, 1, b + 1, 1); text = ""; }
    else if (a > 1) { range = new monaco.Range(a - 1, model.getLineMaxColumn(a - 1), b, model.getLineMaxColumn(b)); text = ""; }
    else { range = new monaco.Range(a, 1, b, model.getLineMaxColumn(b)); text = ""; }
  }
  return { range, text, a, n, newLines };
}

async function applyInterviewerEdit(ed) {
  if (!ed) return;
  await S.monacoReady;
  const t = hlTarget(ed);
  if (!t || !t.model) return false;
  const model = t.model;
  const plan = planInterviewerEdit(ed, model);
  if (!plan) return false;
  const { range, text, a, n, newLines } = plan;
  model.pushStackElement();
  model.pushEditOperations([], [{ range, text, forceMoveMarkers: true }], () => null);
  model.pushStackElement();
  const start = ed.mode === "insert" ? Math.min(a, n + 1) : a;
  if (newLines.length) {
    await showInterviewerHighlight({ ...ed, start_line: start, end_line: start + newLines.length - 1 }, "suggested a change you applied at");
  } else {
    showHlPopup({ ...ed, start_line: Math.max(1, start - 1), end_line: Math.max(1, start - 1) }, S.state?.interviewer_name || "Interviewer", "deleted a line near");
  }
  return true;
}

// Jump to a highlight. Only ever runs because you clicked something.
function goToHighlight(h) {
  const t = hlTarget(h);
  if (!t) return;
  if (t.cellId) {
    if (S.activeFile !== NB && S.openTabs.includes(NB)) openFile(NB);
    $("cell-" + t.cellId)?.scrollIntoView({ block: "center", behavior: "smooth" });
  } else if (S.state?.format !== "coding" && S.activeFile !== h.target) {
    openFile(h.target);
  }
  t.ed.revealLinesInCenterIfOutsideViewport(h.start_line, h.end_line);
  // Re-mark it if it already faded.
  if (!ihl || ihl.model !== t.model) showInterviewerHighlight(h).then(hideHlPopup);
  hideHlPopup();
}

function hideHlPopup() { $("hl-pop")?.classList.add("hidden"); }
function showHlPopup(h, who, verb = "highlighted", suggestion = false) {
  let pop = $("hl-pop");
  if (!pop) {
    pop = document.createElement("div");
    pop.id = "hl-pop";
    pop.className = "hl-pop hidden";
    pop.setAttribute("role", "status");
    pop.innerHTML = `<div class="hl-pop-text"></div><div class="hl-pop-actions"><button type="button" class="hl-go">Go there</button><button type="button" class="hl-x" aria-label="Dismiss highlight" title="Dismiss highlight (Esc)">✕</button></div>`;
    document.querySelector(".editor-col").appendChild(pop);
    pop.querySelector(".hl-x").onclick = () => { hideHlPopup(); clearInterviewerHighlight(); };
  }
  const lines = h.end_line <= h.start_line ? `line ${h.start_line}` : `lines ${h.start_line}-${h.end_line}`;
  const where = S.state?.format === "coding" ? lines : `${h.target}, ${lines}`;
  pop.querySelector(".hl-pop-text").innerHTML = `<b>${esc(who)}</b> ${esc(verb)} <span class="hl-where">${esc(where)}</span>`;
  const go = pop.querySelector(".hl-go");
  go.textContent = suggestion ? "Review" : "Go there";
  go.onclick = suggestion ? () => { hideHlPopup(); reviewProposal(h.id); } : () => goToHighlight(h);
  pop.classList.remove("hidden");
  clearTimeout(S.hlPopTimer);
  S.hlPopTimer = setTimeout(hideHlPopup, 20000);
}

// ------------------------------------------------------------------ Transcript + captions
function addTranscript(e, live) {
  const el = document.createElement("div");
  if (e.role === "system") {
    el.className = "msg system"; el.textContent = `${clock(e.t)} · ${e.text}`;
  } else {
    const me = e.role === "candidate";
    el.className = `msg ${e.role} ${e.kind}`;
    const who = me ? (e.kind === "chat" ? "You (typed)" : "You (spoken)") : (S.state.interviewer_name || "Interviewer");
    el.innerHTML = `<div class="who">${esc(who)} · ${clock(e.t)}</div><div class="bubble">${esc(e.text)}</div>`;
    if (e.highlight) {
      const tag = document.createElement(e.highlight_ref ? "button" : "div");
      tag.className = "hl-tag";
      tag.textContent = (me ? "while highlighting " : "pointed at ") + e.highlight;
      if (e.highlight_ref) { tag.type = "button"; tag.title = "Show it again"; tag.onclick = () => goToHighlight(e.highlight_ref); }
      el.appendChild(tag);
    }
    if (e.proposal) el.appendChild(aiEditCard(e.proposal, "int"));
    else if (e.edit) {
      const tag = document.createElement("div");
      tag.className = "hl-tag";
      tag.textContent = e.edit;
      tag.title = e.edit_text || "";
      el.appendChild(tag);
    }
  }
  const tr = $("transcript");
  const atBottom = tr.scrollHeight - tr.scrollTop - tr.clientHeight < 80;
  tr.appendChild(el);
  if (atBottom || live) tr.scrollTop = tr.scrollHeight;
  if (live && e.role === "interviewer" && e.live) interviewerSpeaks(e.text);
}

function setThinking(on) {
  $("int-status").innerHTML = on ? '<span class="thinking-dots">thinking</span>' : (S.ttsSpeaking ? "speaking" : "watching");
}

function showCaption(text) {
  clearTimeout(S.capTimer);
  $("cap-who").textContent = S.state.interviewer_name || "Interviewer";
  $("cap-text").textContent = text;
  const c = $("cap-int");
  c.classList.remove("hidden", "fading");
}
function hideCaptionLater(ms) {
  clearTimeout(S.capTimer);
  S.capTimer = setTimeout(() => $("cap-int").classList.add("fading"), ms);
}

function pickVoice() {
  const vs = speechSynthesis.getVoices().filter((v) => v.lang && v.lang.startsWith("en"));
  const prefs = ["Google US English", "Samantha", "Microsoft Aria", "Microsoft Jenny", "Alex", "Daniel", "Karen"];
  for (const p of prefs) { const v = vs.find((x) => x.name.includes(p)); if (v) return v; }
  return vs.find((v) => v.localService) || vs[0] || null;
}

function interviewerSpeaks(text) {
  showCaption(text);
  const estMs = (text.split(/\s+/).length / 2.6) * 1000 + 1500;
  if (!S.voiceOn) { hideCaptionLater(estMs + 6000); return; }
  speechSynthesis.cancel();
  S.ttsSpeaking = true;
  $("int-avatar").classList.add("speaking"); setThinking(false);
  pauseMicForTTS();
  const u = new SpeechSynthesisUtterance(text);
  const v = pickVoice(); if (v) u.voice = v;
  u.rate = 1.05;
  let done = false;
  const finish = () => {
    if (done) return; done = true;
    S.ttsSpeaking = false;
    $("int-avatar").classList.remove("speaking"); setThinking(false);
    hideCaptionLater(4500);
    resumeMicAfterTTS();
  };
  u.onend = finish; u.onerror = finish;
  setTimeout(finish, estMs + 4000); // Chrome sometimes never fires onend
  speechSynthesis.speak(u);
}
speechSynthesis.onvoiceschanged = () => {};
// Captions never block the mouse (pointer-events: none). When the pointer is over one, fade it so the code shows.
document.addEventListener("mousemove", (e) => {
  const caps = $("captions");
  let over = false;
  for (const el of [$("cap-int"), $("cap-me")]) {
    if (el.classList.contains("hidden") || el.classList.contains("fading")) continue;
    const r = el.getBoundingClientRect();
    if (e.clientX >= r.left && e.clientX <= r.right && e.clientY >= r.top && e.clientY <= r.bottom) over = true;
  }
  caps.classList.toggle("peek", over);
});

// ------------------------------------------------------------------ Mic / speech recognition
const SR = window.SpeechRecognition || window.webkitSpeechRecognition;

function startMic() {
  if (!SR || !S.micOn || S.ttsSpeaking || S.rec) return;
  const rec = new SR();
  rec.continuous = true; rec.interimResults = true; rec.lang = "en-US";
  rec.onresult = (e) => {
    let interim = "";
    for (let i = e.resultIndex; i < e.results.length; i++) {
      const r = e.results[i];
      if (r.isFinal) {
        const text = r[0].transcript.trim();
        if (text) send({ type: "speech_final", text });
      } else interim += r[0].transcript;
    }
    const cap = $("cap-me");
    if (interim.trim()) {
      cap.textContent = interim.trim(); cap.classList.remove("hidden");
      if (Date.now() - S.lastPing > 1000) { S.lastPing = Date.now(); send({ type: "speech_interim" }); }
    } else cap.classList.add("hidden");
  };
  rec.onerror = (e) => {
    if (e.error === "not-allowed" || e.error === "service-not-allowed") { S.micOn = false; updateToggles(); send({ type: "mic", on: false }); }
  };
  rec.onend = () => {
    if (S.rec === rec) S.rec = null;
    $("cap-me").classList.add("hidden");
    if (S.micOn && !S.ttsSpeaking) setTimeout(startMic, 200);
    updateToggles();
  };
  try { rec.start(); S.rec = rec; } catch (e) { S.rec = null; }
  updateToggles();
}
function stopMic() {
  const r = S.rec; S.rec = null;
  if (r) { try { r.abort(); } catch (e) {} }
  $("cap-me").classList.add("hidden");
  updateToggles();
}
function pauseMicForTTS() { if (S.rec) stopMic(); }
function resumeMicAfterTTS() { if (S.micOn) startMic(); }

function updateToggles() {
  const m = $("btn-mic");
  m.classList.toggle("on", S.micOn);
  m.classList.toggle("listening", !!S.rec);
  m.querySelector("span").textContent = !S.micOn ? "Mic off" : (S.rec ? "Listening" : "Mic paused");
  $("btn-voice").classList.toggle("on", S.voiceOn);
  $("btn-voice").querySelector("span").textContent = S.voiceOn ? "Voice on" : "Voice off";
  $("btn-cc").classList.toggle("on", S.ccOn);
  $("captions").classList.toggle("off", !S.ccOn);
}
$("btn-mic").onclick = () => {
  if (!SR) { alert("Speech recognition needs Chrome or Edge. You can type to the interviewer instead."); return; }
  S.micOn = !S.micOn;
  send({ type: "mic", on: S.micOn });
  if (S.micOn) startMic(); else stopMic();
  updateToggles();
};
$("btn-voice").onclick = () => { S.voiceOn = !S.voiceOn; if (!S.voiceOn) speechSynthesis.cancel(); updateToggles(); };
$("btn-cc").onclick = () => { S.ccOn = !S.ccOn; updateToggles(); };
$("btn-end").onclick = (ev) => {
  const b = $("btn-end");
  if (S.state?.solo || S.state?.partner) { toggleEndMenu(); return; }
  if (!S.endArmed) {
    S.endArmed = true; b.classList.add("confirm"); b.textContent = "Click to confirm";
    setTimeout(() => { S.endArmed = false; b.classList.remove("confirm"); b.textContent = "End"; }, 3000);
    return;
  }
  send({ type: "end" });
};

// chat
$("chat-form").onsubmit = (e) => {
  e.preventDefault();
  const t = $("chat-text").value.trim();
  if (!t) return;
  send({ type: "chat", text: t });
  $("chat-text").value = "";
};
$("chat-text").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("chat-form").requestSubmit(); }
});
// Esc stops the interviewer talking.
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && S.ttsSpeaking) speechSynthesis.cancel(); });

// ------------------------------------------------------------------ Timer
const lobbyStart = Date.now();
setInterval(() => {
  const st = S.state;
  if (st && st.status === "preparing") $("lobby-elapsed").textContent = "(" + clock((Date.now() - lobbyStart) / 1000) + ")";
  if (!st || !st.started_at) return;
  const nowS = Date.now() / 1000 + S.offset;
  // The server sends elapsed time (paused time excluded); count forward from it unless paused or ended.
  const running = !st.paused && !st.ended_at && st.status === "live";
  const elapsed = (st.elapsed ?? 0) + (running ? Math.max(0, nowS - st.server_now) : 0);
  const left = st.config.duration * 60 - elapsed;
  const el = $("timer");
  el.textContent = (st.paused ? "⏸ " : "") + clock(left);
  el.classList.toggle("low", left < 300);
  el.classList.toggle("paused", !!st.paused);
}, 500);

// ------------------------------------------------------------------ Report
function renderReport(st) {
  setTabTitle(st.title, "Feedback: ");
  const r = st.report;
  const el = $("report-body");
  if (!r) {
    el.innerHTML = `<h1>${esc(st.title)}</h1><h2>No report</h2><p class="muted">This interview ended without a report. The transcript is in <code>${esc(st.dir || "")}</code>.</p>${st.past ? `<button class="primary" onclick="location.hash=''">Back to your problems</button>` : ""}`;
    return;
  }
  if (r.error) {
    el.innerHTML = `<h1>${esc(st.title)}</h1><p>${esc(r.error)}</p>${st.past ? `<button class="primary" onclick="location.hash=''">Back to your problems</button>` : ""}<p class="muted">Transcript saved in <code>${esc(st.dir)}</code></p><button onclick="location.hash='';location.reload()" class="primary">New interview</button>`;
    return;
  }
  const cls = /Strong Hire|^Hire/.test(r.recommendation) ? "good" : r.recommendation === "Lean Hire" ? "mid" : "bad";
  let html = `<div class="brand"><span class="dot"></span> Interview feedback</div><h1>${esc(st.title)}</h1>`;
  html += `<div class="rec ${cls}">${esc(r.recommendation)}</div><p>${esc(r.summary)}</p>`;
  html += `<h2>Scores</h2><div class="dims">`;
  for (const d of r.dimensions) {
    html += `<div class="dim"><div class="dim-head"><span>${esc(d.name)}</span><span>${d.score} / 4</span></div><div class="bar"><div style="width:${d.score * 25}%"></div></div><p>${esc(d.evidence)}</p></div>`;
  }
  html += `</div>`;
  if (r.skills?.length) {
    html += `<h2>What this round tested</h2><div class="skills">`;
    for (const k of r.skills) html += `<div class="skill"><span class="skill-v ${esc(k.verdict.replace(" ", "-"))}">${esc(k.verdict)}</span><b>${esc(k.skill)}</b><p>${esc(k.evidence)}</p></div>`;
    html += `</div>`;
  }
  html += `<h2>Stages</h2><table class="stats"><tr><th>Stage</th><th>Result</th><th>Time</th><th>Hints</th><th>Comment</th></tr>`;
  r.stages.forEach((s, i) => {
    const stat = (r.stats || [])[i] || {};
    html += `<tr><td>${esc(s.title)}</td><td>${esc(s.rating)}</td><td>${stat.time ? esc(stat.time) + (stat.budget ? ` / ${stat.budget}m` : "") : "-"}</td><td>${stat.hints ?? "-"}</td><td>${esc(s.comment)}</td></tr>`;
  });
  html += `</table><h2>Strengths</h2><ul>${r.strengths.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>`;
  html += `<h2>What to practice</h2><ul>${r.improvements.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>`;
  html += `<h2>Moments to review</h2>`;
  for (const m of r.moments) html += `<div class="moment"><div class="t">${esc(m.time)}</div><div>${esc(m.what_happened)}</div><div class="muted">Better: ${esc(m.better)}</div></div>`;
  html += `<details style="margin-top:20px"><summary>Full transcript</summary><div style="margin-top:10px">`;
  for (const e of st.transcript) html += `<div class="small"><span class="muted">${clock(e.t)}</span> <b>${esc(e.role)}</b>: ${esc(e.text)}</div>`;
  html += `</div></details>`;
  html += `<p class="muted small" style="margin-top:20px">Saved to <code>${esc(st.dir)}</code> (report.md, session.json)</p>`;
  if (st.past && st.ended_at) html += `<p class="muted small">Interview from ${esc(new Date(st.ended_at * 1000).toLocaleString())}</p>`;
  const first = st.past ? `<button class="primary big" onclick="location.hash=''">Back to your problems</button>`
    : `<button class="primary big" onclick="location.hash='';location.reload()">New interview</button>`;
  const again = !st.past || st.library_id ? `<button class="big" onclick="practiceAgain()">Practice this problem again</button>` : "";
  html += `<div style="display:flex;gap:10px;flex-wrap:wrap">${first}${again}${st.library_id ? `<button class="big" onclick="newVariant('${esc(st.library_id)}', ${Number(st.duration || 0) || "null"})">Generate a similar problem</button>` : ""}</div>`;
  el.innerHTML = html;
}

// Lobby: throw this problem away and write a new one from the same request, with the candidate's comment.
$("regen-go").onclick = async () => {
  const btn = $("regen-go");
  btn.disabled = true; $("regen-msg").textContent = "Starting...";
  const r = await fetch(`/api/sessions/${S.id}/regenerate`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ notes: $("regen-notes").value, remove_rejected: $("regen-remove").checked, keep_project: S.state?.format === "codebase" && $("regen-keep").checked }),
  });
  btn.disabled = false;
  if (!r.ok) { $("regen-msg").textContent = "Couldn't regenerate: " + (await r.text()); return; }
  const { id } = await r.json();
  $("regen-notes").value = ""; $("regen-msg").textContent = ""; $("regen-box").open = false;
  const old = S.ws; S.ws = null; S.state = null; try { old?.close(); } catch {}
  $("lobby-ready").classList.add("hidden"); $("lobby-loading").classList.remove("hidden");
  $("lobby-status").textContent = "Writing a new problem...";
  location.hash = "s=" + id;
  connect(id);
};

async function retryPrep() {
  const r = await fetch(`/api/sessions/${S.id}/retry`, { method: "POST" });
  if (!r.ok) { location.hash = ""; location.reload(); return; }
  const { id } = await r.json();
  location.hash = "s=" + id;
  location.reload();
}

// "Generate similar" asks how similar first, then starts the variant pipeline (server/variants.py).
function newVariant(pid, duration, meta) {
  const d = $("variant-dialog");
  d.dataset.pid = pid;
  $("vd-sub").textContent = meta ? `From the same request as "${meta.title}".` : "From the same request as this problem.";
  $("vd-duration").value = duration || (meta && meta.duration) || 45;
  const tried = meta ? meta.attempts.length > 0 : true;
  // Concurrency topics: codebase problems only; starts as the original request had it.
  const isCb = !!meta && meta.format === "codebase";  // from a report page (no meta) the original setting is kept
  $("vd-systems-row").classList.toggle("hidden", !isCb);
  $("vd-systems").checked = !!(meta && (meta.systems || meta.request?.systems));
  $("vd-weak-note").textContent = tried ? "(taken from your interview reports)" : "(no reports yet for this problem; uses any from related problems)";
  let stale = 7;
  try { stale = Number(localStorage.getItem("lc-stale-days") ?? 7); } catch (e) {}
  $("vd-stale").value = Number.isFinite(stale) ? stale : 7;
  $("vd-error").classList.add("hidden");
  $("vd-go").disabled = false; $("vd-go").textContent = "Generate";
  d.showModal();
}

$("vd-cancel").onclick = () => $("variant-dialog").close();
$("vd-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const d = $("variant-dialog");
  $("vd-go").disabled = true; $("vd-go").textContent = "Starting...";
  const body = {
    duration: Number($("vd-duration").value) || null,
    style: $("style") ? $("style").value : "neutral", proactivity: $("proactivity") ? $("proactivity").value : "normal",
    similarity: (d.querySelector("input[name=vd-sim]:checked") || {}).value || "balanced",
    weak_spots: $("vd-weak").checked, notes: $("vd-notes").value,
    systems: $("vd-systems-row").classList.contains("hidden") ? null : $("vd-systems").checked,
    stale_days: Math.max(0, Math.round(Number($("vd-stale").value) || 0)),
  };
  try { localStorage.setItem("lc-stale-days", String(body.stale_days)); } catch (e) {}
  try {
    const r = await fetch(`/api/library/${d.dataset.pid}/variant`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    });
    if (!r.ok) throw new Error(await r.text());
    const { id } = await r.json();
    location.hash = "s=" + id;
    location.reload();
  } catch (err) {
    $("vd-error").textContent = "Couldn't start: " + err.message;
    $("vd-error").classList.remove("hidden");
    $("vd-go").disabled = false; $("vd-go").textContent = "Generate";
  }
});

async function practiceAgain() {
  if (S.past) {
    // A saved report: start the same problem from the library.
    const r = await fetch(`/api/library/${S.past.library_id}/start`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ duration: S.past.duration || null, style: $("style").value, proactivity: $("proactivity").value }),
    });
    if (!r.ok) { alert("Couldn't start: " + (await r.text())); return; }
    const { id } = await r.json();
    S.past = null;
    location.hash = "s=" + id;
    connect(id);
    return;
  }
  const r = await fetch(`/api/sessions/${S.id}/again`, { method: "POST" });
  if (!r.ok) { alert("Couldn't restart this problem (the server may have restarted)."); return; }
  const { id } = await r.json();
  location.hash = "s=" + id;
  location.reload();
}

// ------------------------------------------------------------------ Resizable panels
// Each divider resizes one panel. Sizes are saved in localStorage; double-click resets.
function makeSplitter(gutterId, paneId, { axis, side, min, maxFrac, key }) {
  const g = $(gutterId), pane = $(paneId);
  const prop = axis === "x" ? "width" : "height";
  const saved = localStorage.getItem("lc-size-" + key);
  if (saved) pane.style[prop] = saved;
  g.addEventListener("pointerdown", (e) => {
    e.preventDefault();
    g.setPointerCapture(e.pointerId);
    g.classList.add("dragging");
    document.body.classList.add("resizing", axis === "x" ? "col" : "row");
    const start = axis === "x" ? e.clientX : e.clientY;
    const startSize = pane.getBoundingClientRect()[prop];
    const parentSize = pane.parentElement.getBoundingClientRect()[prop];
    const move = (ev) => {
      const d = (axis === "x" ? ev.clientX : ev.clientY) - start;
      // side "before": the pane is before the divider, so dragging toward the end grows it.
      let size = side === "before" ? startSize + d : startSize - d;
      size = Math.max(min, Math.min(parentSize * maxFrac, size));
      pane.style[prop] = size + "px";
      pane.style.flexBasis = "auto";
    };
    const up = () => {
      g.releasePointerCapture(e.pointerId);
      g.classList.remove("dragging");
      document.body.classList.remove("resizing", "col", "row");
      g.removeEventListener("pointermove", move);
      g.removeEventListener("pointerup", up);
      localStorage.setItem("lc-size-" + key, pane.style[prop]);
      relayoutEditors();
    };
    g.addEventListener("pointermove", move);
    g.addEventListener("pointerup", up);
  });
  g.addEventListener("dblclick", () => {
    pane.style[prop] = "";  // back to the stylesheet default
    localStorage.removeItem("lc-size-" + key);
    relayoutEditors();
  });
}

function relayoutEditors() {
  if (S.editor) S.editor.layout();
  if (S.repoEditor) S.repoEditor.layout();
  for (const ed of Object.values(S.cellEditors)) { const el = ed.getContainerDomNode(); ed.layout({ width: el.clientWidth, height: el.clientHeight }); }
}

makeSplitter("g-problem", "pane-problem", { axis: "x", side: "before", min: 0, maxFrac: 0.6, key: "problem" });
makeSplitter("g-chat", "pane-chat", { axis: "x", side: "after", min: 0, maxFrac: 0.5, key: "chat" });
makeSplitter("g-console", "console", { axis: "y", side: "after", min: 36, maxFrac: 0.85, key: "console" });
// AI-assisted rounds: the divider between the interviewer and the AI assistant. If "Show all" is open,
// start the drag from the size you see.
$("g-int").addEventListener("pointerdown", () => {
  if (!$("live").classList.contains("int-open")) return;
  $("int-box").style.height = $("int-box").getBoundingClientRect().height + "px";
  setIntOpen(false);
});
makeSplitter("g-int", "int-box", { axis: "y", side: "before", min: 90, maxFrac: 0.85, key: "int" });
makeSplitter("g-explorer", "pane-explorer", { axis: "x", side: "before", min: 0, maxFrac: 0.5, key: "explorer" });
window.addEventListener("resize", relayoutEditors);

// ------------------------------------------------------------------ boot
initSetup();
loadLibrary();
updateToggles();
async function openPastReport(ref) {
  const r = await fetch(`/api/reports/${encodeURIComponent(ref)}`);
  if (!r.ok) { alert("Couldn't find that interview's saved feedback."); location.hash = ""; return; }
  const st = { ...(await r.json()), past: true };
  S.past = st;
  renderReport(st);
  show("report");
  window.scrollTo(0, 0);
}

// #r=<folder> shows a saved report; clearing the hash from it goes back to the main page.
window.addEventListener("hashchange", () => {
  const r = location.hash.match(/r=([\w-]+)/);
  if (r) { openPastReport(r[1]); return; }
  if (!location.hash.replace("#", "") && S.past) { S.past = null; show("setup"); loadLibrary(); }
});

const m = location.hash.match(/s=([a-f0-9]+)/);
const pr = location.hash.match(/r=([\w-]+)/);
if (m) connect(m[1]); else if (pr) openPastReport(pr[1]); else show("setup");


// ------------------------------------------------------------------ AI assistant (AI-assisted rounds)
// The assistant suggests changes; you look at the diff and press Apply. The interviewer sees the whole conversation.
function drawAiPanel(st, prev) {
  const on = !!st.ai;
  $("live").classList.toggle("ai", on);
  $("ai-panel").classList.toggle("hidden", !on);
  $("int-toggle").classList.toggle("hidden", !on);
  if (!on) return;
  const n = (st.ai_chat || []).length;
  if (!prev || !prev.ai || (prev.ai_chat || []).length !== n || !$("ai-log").childElementCount) {
    $("ai-log").innerHTML = "";
    if (!n) $("ai-log").innerHTML = '<div class="ai-empty">Ask it to explain code, plan a part, or write it. It sees the project and what you have selected, but not the spec: paste the parts it needs. Its changes show as a diff; nothing changes until you press Apply.</div>';
    (st.ai_chat || []).forEach((e) => addAiMsg(e, false));
  }
  setAiBusy(st.ai_busy);
  drawAiCtx();
}

$("int-toggle").onclick = () => setIntOpen(!$("live").classList.contains("int-open"));
function setIntOpen(open) {
  $("live").classList.toggle("int-open", open);
  $("int-toggle").textContent = open ? "Show less ▴" : "Show all ▾";
  $("int-toggle").setAttribute("aria-expanded", String(open));
  const tr = $("transcript"); tr.scrollTop = tr.scrollHeight;
}

function setAiBusy(on) {
  $("ai-send").disabled = !!on;
  $("ai-status").innerHTML = on ? '<span class="thinking-dots">writing</span>' : "sees your project files, not the spec";
}

function aiSelLabel(sel) {
  if (!sel) return "";
  const lines = sel.start_line === sel.end_line ? `line ${sel.start_line}` : `lines ${sel.start_line}-${sel.end_line}`;
  return sel.target === "solution.py" && S.state?.format === "coding" ? lines : `${sel.target}, ${lines}`;
}
function drawAiCtx() {
  const box = $("ai-ctx");
  if (!S.state?.ai || !S.sel) { box.classList.add("hidden"); return; }
  box.classList.remove("hidden");
  box.innerHTML = `Includes your selection: <b>${esc(aiSelLabel(S.sel))}</b> <button type="button" class="mini" title="Don't include it">✕</button>`;
  box.querySelector("button").onclick = () => { S.sel = null; drawAiCtx(); };
}

function addAiMsg(e, live) {
  const log = $("ai-log");
  log.querySelector(".ai-empty")?.remove();
  const el = document.createElement("div");
  el.className = `ai-msg ${e.role}`;
  if (e.role === "user") {
    el.innerHTML = `<div class="who">You · ${clock(e.t)}</div><div class="bubble">${esc(e.text)}</div>`
      + (e.selection ? `<div class="ctx">with ${esc(e.selection)} selected</div>` : "");
  } else {
    el.innerHTML = `<div class="who">AI assistant · ${clock(e.t)}</div>`
      + (e.error ? `<div class="err">${esc(e.error)}</div>` : `<div class="bubble md">${md(e.text)}</div>`);
    for (const ed of e.edits || []) el.appendChild(aiEditCard(ed));
  }
  const atBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 80;
  log.appendChild(el);
  if (atBottom || live) log.scrollTop = log.scrollHeight;
}

// kind "ai": a change from the AI assistant (replaces the file). kind "int": a small change the interviewer suggests.
function aiEditCard(ed, kind = "ai") {
  const card = document.createElement("div");
  card.className = "ai-edit";
  card.id = "aie-" + ed.id;
  const diff = (ed.diff || "").split("\n").map((l) => {
    const cls = l.startsWith("@@") ? "hunk" : l.startsWith("+") ? "add" : l.startsWith("-") ? "del" : "";
    return `<div class="${cls}">${esc(l) || " "}</div>`;
  }).join("");
  card.dataset.kind = kind;
  card.innerHTML = `<div class="ai-edit-head">
      <span class="path" title="${esc(ed.path)}">${esc(ed.path)}${ed.new_file ? " (new file)" : ""}</span>
      <span class="counts"><span class="a">+${ed.added}</span> <span class="r">-${ed.removed}</span></span>
      <button type="button" class="mini diff-t" title="Show or hide the change">Diff</button>
      <button type="button" class="mini infile" title="Show this change inside the file">In file</button>
      <span class="acts"></span>
    </div><pre class="ai-diff">${diff}</pre>`;
  card.querySelector(".diff-t").onclick = () => card.classList.toggle("collapsed");
  card.querySelector(".infile").onclick = () => showDiffInFile(ed, kind);
  if (ed.status !== "proposed") card.classList.add("collapsed");
  fillAiEditActs(card, ed, kind);
  return card;
}

function fillAiEditActs(card, ed, kind = "ai") {
  const acts = card.querySelector(".acts");
  card.classList.toggle("applied", ed.status === "applied");
  card.querySelector(".infile").classList.toggle("hidden", ed.status !== "proposed" || !canShowInFile(ed, kind));
  if (ed.status === "applied") { acts.innerHTML = '<span class="state" title="Undo it with Cmd/Ctrl+Z in that file">Applied ✓</span>'; return; }
  if (ed.status === "rejected") { acts.innerHTML = '<span class="state">Rejected</span>'; return; }
  acts.innerHTML = '<button type="button" class="primary apply">Apply</button> <button type="button" class="reject">Reject</button>';
  if (kind === "int") {
    acts.querySelector(".apply").onclick = async () => {
      if (await applyInterviewerEdit(ed)) send({ type: "edit_decision", id: ed.id, status: "applied" });
      else { card.classList.add("conflict"); acts.querySelector(".apply").textContent = "Code changed; can't apply"; acts.querySelector(".apply").disabled = true; }
    };
    acts.querySelector(".reject").onclick = () => send({ type: "edit_decision", id: ed.id, status: "rejected" });
    return;
  }
  acts.querySelector(".apply").onclick = () => applyAiEdit(ed, card);
  acts.querySelector(".reject").onclick = () => send({ type: "ai_edit", id: ed.id, status: "rejected" });
}

function drawAiEdit(ed, kind = "ai") {
  if (ed.status !== "proposed" && S.diffShown?.ed.id === ed.id) closeDiffView();
  const card = $("aie-" + ed.id);
  if (!card) return;
  card.classList.remove("conflict");
  if (ed.status !== "proposed") card.classList.add("collapsed");
  fillAiEditActs(card, ed, kind);
}

// The interviewer's suggestion lives under its message in the conversation.
function reviewProposal(id) {
  const p = (S.state?.transcript || []).find((e) => e.proposal?.id === id)?.proposal;
  if (p && p.status === "proposed") showDiffInFile(p, "int");
  if ($("live").classList.contains("ai") && !$("live").classList.contains("int-open")) $("int-toggle").click();
  const card = $("aie-" + id);
  if (!card) return;
  card.classList.remove("collapsed");
  card.scrollIntoView({ block: "nearest", behavior: "smooth" });
}

async function applyAiEdit(ed, card, sawCurrent = false) {
  await S.monacoReady;
  let model = S.models[ed.path];
  const current = model ? model.getValue() : null;
  const base = ed.new_file ? null : ed.base;
  // You may have edited the file after the assistant read it. Applying replaces the whole file, so ask once.
  const changed = ed.new_file ? (current !== null && current !== "") : current !== base;
  if (changed && !sawCurrent && !card.classList.contains("conflict")) {
    card.classList.add("conflict");
    const b = card.querySelector(".apply");
    b.textContent = "File changed since. Apply anyway?";
    b.title = "You edited this file after the assistant read it. Applying replaces the whole file with its version (Cmd/Ctrl+Z undoes it).";
    return;
  }
  send({ type: "ai_edit", id: ed.id, status: "applied" });  // before the file update, so the server knows it came from the assistant
  if (!model) {
    S.files[ed.path] = "";
    model = makeModel(ed.path, "");
  }
  model.pushStackElement();
  model.pushEditOperations([], [{ range: model.getFullModelRange(), text: ed.content }], () => null);
  model.pushStackElement();
  flushRepo();
  drawTree();
  // Show where it changed.
  const a = (current ?? "").split("\n"), b = ed.content.split("\n");
  let first = 0;
  while (first < a.length && first < b.length && a[first] === b[first]) first++;
  openFile(ed.path, Math.min(first + 1, b.length));
}

$("ai-form").onsubmit = (e) => {
  e.preventDefault();
  const t = $("ai-text").value.trim();
  if (!t || S.state?.ai_busy) return;
  flushRepo();  // the assistant should see what you just typed
  send({ type: "ai_ask", text: t, active_file: S.activeFile && S.activeFile !== NB ? S.activeFile : null, selection: S.sel || null });
  $("ai-text").value = "";
};
$("ai-text").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("ai-form").requestSubmit(); }
});


// ------------------------------------------------------------------ Suggested changes, shown in the file
// A read-only diff in place of the editor: red lines go away, green lines come in. Nothing changes until Apply.
function canShowInFile(ed, kind) {
  return true;  // files open in the editor; notebook cells show the diff inside the cell
}

async function showDiffInFile(ed, kind = "ai") {
  await S.monacoReady;
  if (ed.status !== "proposed" || !canShowInFile(ed, kind)) return;
  const coding = S.state?.format === "coding";
  S.diffHome ||= $("diff-view").parentElement;  // where the diff view lives when it isn't inside a cell
  let before, after, lang, cellId = null;
  if (kind === "ai") {
    const model = S.models[ed.path];
    before = model ? model.getValue() : "";
    after = ed.content;
    lang = langOf(ed.path);
  } else {
    const t = hlTarget(ed);
    if (!t || !t.model) return;
    const plan = planInterviewerEdit(ed, t.model);
    const card = $("aie-" + ed.id);
    if (!plan) {
      if (card) { card.classList.add("conflict"); const b = card.querySelector(".apply"); if (b) { b.textContent = "Code changed; can't apply"; b.disabled = true; } }
      return;
    }
    before = t.model.getValue();
    cellId = t.cellId || null;
    const tmp = monaco.editor.createModel(before, "python");
    tmp.applyEdits([{ range: plan.range, text: plan.text, forceMoveMarkers: true }]);
    after = tmp.getValue();
    tmp.dispose();
    lang = coding ? "python" : langOf(ed.target);
  }
  const path = cellId ? "cell:" + cellId : kind === "ai" ? ed.path : (coding ? "solution.py" : ed.target);
  const label = cellId ? `cell ${S.cells.findIndex((c) => c.id === cellId) + 1}` : path;
  if (S.diffPending) delete S.diffPending[path];  // this one is being shown now
  // Codebase: the file's tab is the one you're looking at; the diff takes the editor's place.
  // Notebook cell: the notebook tab, and the diff takes the cell editor's place.
  if (cellId) { if (S.openTabs.includes(NB) && S.activeFile !== NB) openFile(NB); }
  else if (!coding && S.models[path] && S.activeFile !== path) openFile(path);
  const host = $("diff-view");
  if (S.diffShown?.cellId && S.diffShown.cellId !== cellId) closeDiffView(true);
  const cellEd = cellId ? $("cell-" + cellId)?.querySelector(".cell-editor") : null;
  if (cellEd) { cellEd.before(host); cellEd.classList.add("hidden"); }
  else if (coding) { if (host.parentElement !== $("work-main")) $("work-main").appendChild(host); }
  else if (host.parentElement !== S.diffHome) S.diffHome.appendChild(host);
  host.classList.toggle("over", coding);
  host.classList.toggle("in-cell", !!cellEd);
  if (!S.diffEd) {
    host.innerHTML = '<div class="diff-bar"></div><div class="diff-ed"></div>';
    S.diffEd = monaco.editor.createDiffEditor(host.querySelector(".diff-ed"), {
      theme: "lc", fontSize: 14, fontFamily: "JetBrains Mono, SF Mono, Menlo, monospace", readOnly: true, originalEditable: false,
      renderSideBySide: false, automaticLayout: true, minimap: { enabled: false }, scrollBeyondLastLine: false,
      renderOverviewRuler: true, padding: { top: 8, bottom: 60 },
    });
  }
  const old = S.diffShown;
  const orig = monaco.editor.createModel(before, lang), mod = monaco.editor.createModel(after, lang);
  S.diffEd.setModel({ original: orig, modified: mod });
  if (old) { old.orig.dispose(); old.mod.dispose(); }
  S.diffShown = { ed, kind, orig, mod, path, cellId: cellEd ? cellId : null };
  S.diffEd.updateOptions({ padding: { top: cellEd ? 4 : 8, bottom: cellEd ? 4 : 60 }, scrollbar: { alwaysConsumeMouseWheel: !cellEd }, wordWrap: cellEd ? "on" : "off" });
  if (cellEd) host.querySelector(".diff-ed").style.height = "120px";
  const who = kind === "ai" ? "AI assistant" : (S.state?.interviewer_name || "Interviewer");
  const bar = host.querySelector(".diff-bar");
  bar.innerHTML = `<span class="what"><b>${esc(who)}</b> suggests a change to <span class="path">${esc(label)}</span>${ed.new_file ? " (new file)" : ""}
      <span class="counts"><span class="a">+${ed.added}</span> <span class="r">-${ed.removed}</span></span></span>
    <button type="button" class="primary apply">Apply</button><button type="button" class="reject">Reject</button>
    <button type="button" class="back" title="Back to your ${cellEd ? "cell" : "file"}, without deciding (Esc)">Back to ${cellEd ? "cell" : "file"}</button>`;
  const card = () => $("aie-" + ed.id);
  bar.querySelector(".apply").onclick = async () => {
    if (kind === "ai") { if (card()) await applyAiEdit(ed, card(), true); }
    else if (await applyInterviewerEdit(ed)) send({ type: "edit_decision", id: ed.id, status: "applied" });
    else { closeDiffView(); showDiffInFile(ed, kind); return; }
    closeDiffView();
  };
  bar.querySelector(".reject").onclick = () => {
    send(kind === "ai" ? { type: "ai_edit", id: ed.id, status: "rejected" } : { type: "edit_decision", id: ed.id, status: "rejected" });
    closeDiffView();
  };
  bar.querySelector(".back").onclick = () => closeDiffView();
  if (!coding && !cellEd) showView("diff");
  host.classList.remove("hidden");
  // Scroll to the first change once the diff is worked out. In a cell, grow to fit the whole diff.
  const sub = S.diffEd.onDidUpdateDiff(() => {
    sub.dispose();
    if (cellEd) {
      // Measure after the editor has its real width, or wrapped lines make it look much taller.
      const box = host.querySelector(".diff-ed");
      S.diffEd.layout({ width: box.clientWidth, height: box.clientHeight });
      requestAnimationFrame(() => {
        box.style.height = Math.min(520, Math.max(60, S.diffEd.getModifiedEditor().getContentHeight())) + "px";
        S.diffEd.layout({ width: box.clientWidth, height: box.clientHeight });
        host.scrollIntoView({ block: "nearest" });
      });
      return;
    }
    const ch = S.diffEd.getLineChanges()?.[0];
    if (ch) S.diffEd.getModifiedEditor().revealLineInCenter(Math.max(1, ch.modifiedStartLineNumber || ch.originalStartLineNumber));
  });
  if (!S.diffEscHooked) {
    S.diffEscHooked = true;
    host.addEventListener("keydown", (e) => { if (e.key === "Escape") closeDiffView(); });
  }
}

// The current copy of a suggested change (the state can be redrawn, so look it up by id).
function findEdit(id, kind) {
  if (kind === "ai") {
    for (const e of S.state?.ai_chat || []) for (const ed of e.edits || []) if (ed.id === id) return ed;
  } else {
    for (const e of S.state?.transcript || []) if (e.proposal?.id === id) return e.proposal;
  }
  return null;
}

// Coming back to a file whose suggested change you left undecided shows the change again.
function reopenPendingDiff(path) {
  const p = S.diffPending?.[path];
  if (!p) return;
  delete S.diffPending[path];
  const ed = findEdit(p.id, p.kind);
  if (ed && ed.status === "proposed") showDiffInFile(ed, p.kind);
}

// fromShowView: another view is taking over already, so just tidy up.
function closeDiffView(fromShowView = false) {
  const d = S.diffShown;
  if (!d) return;
  S.diffShown = null;
  // Not decided yet: show it again when you come back to this file.
  if (d.ed.status === "proposed" && S.state?.format !== "coding") (S.diffPending ||= {})[d.path] = { id: d.ed.id, kind: d.kind };
  const host = $("diff-view");
  host.classList.add("hidden");
  S.diffEd?.setModel(null);
  d.orig.dispose(); d.mod.dispose();
  if (d.cellId) {
    // Put the cell's own editor back, and the diff view back where it lives.
    $("cell-" + d.cellId)?.querySelector(".cell-editor")?.classList.remove("hidden");
    host.classList.remove("in-cell");
    host.querySelector(".diff-ed").style.height = "";
    S.diffHome.appendChild(host);
    if (!fromShowView) S.cellEditors[d.cellId]?.focus();
    return;
  }
  if (fromShowView) return;
  if (S.state?.format === "coding") { S.editor?.focus(); return; }
  if (S.activeFile && S.activeFile !== NB && S.models[S.activeFile]) { showView("editor"); S.repoEditor.focus(); }
  else if (S.activeFile === NB) showView("nb");
  else showView("editor");
}


// Practice (solo or with a partner): End asks whether you want the feedback report.
function toggleEndMenu() {
  let menu = $("end-menu");
  if (menu && !menu.classList.contains("hidden")) { menu.classList.add("hidden"); return; }
  if (!menu) {
    menu = document.createElement("div");
    menu.id = "end-menu";
    menu.className = "end-menu hidden";
    menu.setAttribute("role", "menu");
    menu.innerHTML = `<div class="end-q">End this practice?</div>
      <button type="button" class="primary" data-fb="1" role="menuitem">End with feedback</button>
      <button type="button" data-fb="0" role="menuitem">End without feedback</button>
      <button type="button" class="save-exit" role="menuitem" title="Stops the clock and saves your code. Resume it from Your problems, even after a restart.">Save and exit</button>
      <button type="button" class="end-cancel" role="menuitem">Keep going</button>`;
    document.body.appendChild(menu);
    menu.querySelectorAll("[data-fb]").forEach((b) => b.onclick = () => {
      const fb = b.dataset.fb === "1";
      menu.classList.add("hidden");
      S.leaveOnEnd = !fb;
      send({ type: "end", feedback: fb });
    });
    menu.querySelector(".save-exit").onclick = () => { menu.classList.add("hidden"); send({ type: "save_exit" }); };
    menu.querySelector(".end-cancel").onclick = () => menu.classList.add("hidden");
    document.addEventListener("pointerdown", (e) => {
      if (!menu.classList.contains("hidden") && !menu.contains(e.target) && e.target !== $("btn-end")) menu.classList.add("hidden");
    });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape") menu.classList.add("hidden"); });
  }
  const r = $("btn-end").getBoundingClientRect();
  menu.style.top = r.bottom + 6 + "px";
  menu.style.right = Math.max(8, window.innerWidth - r.right) + "px";
  menu.classList.remove("hidden");
  menu.querySelector("[data-fb]").focus();
}
