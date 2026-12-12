"use strict";
// Huginn Web Studio - polished slice (Phase 5.1): kanban board with
// drag-and-drop, list view, onboarding wizard, command palette,
// inspector panel, live SSE sync. Talks to the same REST API as the CLI.
const WRITE_HEADERS = {"Content-Type": "application/json", "X-Huginn-Request": "1"};
let scope = "this_device";
let taskView = "board";
let selectedFile = null;
let currentTasks = [];
let currentState = null;

const $ = (id) => document.getElementById(id);
const api = async (method, url, body) => {
  const resp = await fetch(url, {
    method,
    headers: body !== undefined ? WRITE_HEADERS : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  if (!resp.ok) throw new Error(`${resp.status} ${await resp.text()}`);
  return resp.json();
};
const setStatus = (msg) => { $("status-line").textContent = msg; };
const nextStatus = (s) => (s === "todo" ? "in_progress" : s === "in_progress" ? "done" : "todo");

async function loadState() {
  const s = await api("GET", "/api/state");
  currentState = s;
  $("project-name").textContent = s.project ? s.project.name : "(not initialized)";
  $("branch-badge").textContent = s.branch || "no branch";
  $("device-pill").textContent = s.profile ? s.profile.summary : "";
  const hb = $("handoff-banner");
  if (s.handoff) {
    hb.hidden = false;
    hb.textContent = `handoff: ${s.handoff.source_device} → ${s.handoff.target_device}: ${s.handoff.summary}`;
  } else hb.hidden = true;
  $("wizard-overlay").hidden = !!s.initialized;
  if (s.initialized) {
    $("doc-text").value = s.doc || "";
    renderFiles(s.files || []);
    if (selectedFile) selectFile(selectedFile, s);
  }
  return s;
}

function renderFiles(files) {
  const ul = $("file-tree");
  ul.innerHTML = "";
  for (const f of files) {
    if (f.is_dir) continue;
    const li = document.createElement("li");
    li.textContent = f.path;
    const badges = [];
    if (f.has_note) badges.push("note");
    if (f.task_count) badges.push(`task×${f.task_count}`);
    if (f.git_status === "dirty") badges.push("dirty");
    if (badges.length) {
      const b = document.createElement("span");
      b.className = "badge"; b.textContent = badges.join(" ");
      li.append(" ", b);
    }
    li.onclick = () => selectFile(f.path);
    ul.append(li);
  }
}

async function selectFile(path, state) {
  selectedFile = path;
  $("inspector-empty").hidden = true;
  $("note-panel").hidden = false;
  $("note-path").textContent = path;
  const data = await api("GET", `/api/files/note?path=${encodeURIComponent(path)}`);
  $("note-text").value = data.note || "";
  const s = state || currentState;
  const row = s && s.files ? s.files.find((f) => f.path === path) : null;
  $("note-git").textContent = row ? `git: ${row.git_status}` : "";
  const ul = $("linked-tasks");
  ul.innerHTML = "";
  for (const t of currentTasks.filter((t) => t.file === path)) {
    const li = document.createElement("li");
    li.textContent = `${t.id} [${t.status}] ${t.title}`;
    ul.append(li);
  }
}

function taskCard(t) {
  const card = document.createElement("div");
  card.className = "card";
  card.draggable = true;
  card.dataset.id = t.id;
  const title = document.createElement("div");
  title.textContent = t.title;
  if (t.status === "done") title.classList.add("done");
  const meta = document.createElement("div");
  meta.className = "meta";
  meta.textContent = `${t.id} · ${t.device}` +
    (t.assignee ? ` · @${t.assignee}` : "") +
    (t.priority && t.priority !== "normal" ? ` · ${t.priority}` : "") +
    (t.due ? ` · due ${t.due}` : "");
  card.append(title, meta);
  card.addEventListener("dragstart", (e) => e.dataTransfer.setData("text/plain", t.id));
  card.addEventListener("click", () => selectFile(t.file || ""));
  return card;
}

async function loadTasks() {
  const data = await api("GET", `/api/tasks?scope=${scope}`);
  currentTasks = data.tasks;
  // Board columns
  for (const col of document.querySelectorAll("#board .column")) {
    const holder = col.querySelector(".cards");
    holder.innerHTML = "";
    for (const t of currentTasks.filter((t) => t.status === col.dataset.status)) {
      holder.append(taskCard(t));
    }
  }
  // List view
  const ul = $("task-list");
  ul.innerHTML = "";
  for (const t of currentTasks) {
    const li = document.createElement("li");
    const box = document.createElement("input");
    box.type = "checkbox"; box.checked = t.status === "done";
    box.title = `Status: ${t.status} (click to advance)`;
    box.onchange = async () => {
      await api("PATCH", `/api/tasks/${t.id}`, {status: nextStatus(t.status)});
      loadTasks();
    };
    const label = document.createElement("span");
    label.textContent = `${t.id} [${t.status}] ${t.device} ${t.title}`;
    if (t.status === "done") label.classList.add("done");
    const del = document.createElement("button");
    del.textContent = "×"; del.title = "Delete task";
    del.onclick = async () => { await api("DELETE", `/api/tasks/${t.id}`); loadTasks(); };
    li.append(box, label, del);
    ul.append(li);
  }
  if (selectedFile) selectFile(selectedFile);
}

async function loadScratch() {
  const tab = $("scratch-tab").value || "shared";
  const data = await api("GET", "/api/scratchpads");
  $("scratch-text").value = data.scratchpads[tab] || "";
}

function setScope(next) {
  scope = next;
  $("scope-this").classList.toggle("active", scope === "this_device");
  $("scope-all").classList.toggle("active", scope === "all");
  loadTasks();
}

function setTaskView(view) {
  taskView = view;
  $("view-board").classList.toggle("active", view === "board");
  $("view-list").classList.toggle("active", view === "list");
  $("board").hidden = view !== "board";
  $("task-list").hidden = view !== "list";
}

function switchTab(name) {
  document.querySelectorAll(".tab").forEach((b) =>
    b.classList.toggle("active", b.dataset.tab === name));
  for (const n of ["tasks", "doc", "scratch"]) $("pane-" + n).hidden = n !== name;
  if (name === "scratch") loadScratch();
}

// --- command palette -------------------------------------------------------
const COMMANDS = [
  {label: "Go to Tasks", run: () => switchTab("tasks")},
  {label: "Go to Document", run: () => switchTab("doc")},
  {label: "Go to Scratchpad", run: () => switchTab("scratch")},
  {label: "Toggle This Device / All Devices", run: () =>
    setScope(scope === "this_device" ? "all" : "this_device")},
  {label: "New task", run: () => { switchTab("tasks"); $("new-title").focus(); }},
  {label: "Toggle Board / List view", run: () =>
    setTaskView(taskView === "board" ? "list" : "board")},
  {label: "Save document", run: () => $("doc-save").click()},
];

function renderPalette(filter) {
  const ul = $("palette-list");
  ul.innerHTML = "";
  const matches = COMMANDS.filter((c) =>
    !filter || c.label.toLowerCase().includes(filter.toLowerCase()));
  matches.forEach((cmd, i) => {
    const li = document.createElement("li");
    li.textContent = cmd.label;
    if (i === 0) li.classList.add("selected");
    li.onclick = () => { closePalette(); cmd.run(); };
    ul.append(li);
  });
  return matches;
}
let paletteMatches = [];
function openPalette() {
  $("palette-overlay").hidden = false;
  $("palette-input").value = "";
  paletteMatches = renderPalette("");
  $("palette-input").focus();
}
function closePalette() { $("palette-overlay").hidden = true; }

function init() {
  $("scope-this").onclick = () => setScope("this_device");
  $("scope-all").onclick = () => setScope("all");
  $("view-board").onclick = () => setTaskView("board");
  $("view-list").onclick = () => setTaskView("list");
  document.querySelectorAll(".tab").forEach((btn) => {
    btn.onclick = () => switchTab(btn.dataset.tab);
  });

  // Drag-and-drop between board columns.
  for (const col of document.querySelectorAll("#board .column")) {
    col.addEventListener("dragover", (e) => { e.preventDefault(); col.classList.add("dragover"); });
    col.addEventListener("dragleave", () => col.classList.remove("dragover"));
    col.addEventListener("drop", async (e) => {
      e.preventDefault();
      col.classList.remove("dragover");
      const id = e.dataTransfer.getData("text/plain");
      if (id) { await api("PATCH", `/api/tasks/${id}`, {status: col.dataset.status}); loadTasks(); }
    });
  }

  $("add-form").onsubmit = async (e) => {
    e.preventDefault();
    const title = $("new-title").value.trim();
    if (!title) return;
    await api("POST", "/api/tasks", {title, device: $("new-device").value.trim() || "@any"});
    $("new-title").value = "";
    loadTasks();
  };
  $("doc-save").onclick = async () => {
    await api("PUT", "/api/doc", {content: $("doc-text").value});
    $("doc-status").textContent = "saved";
  };
  $("scratch-save").onclick = async () => {
    const tab = $("scratch-tab").value || "shared";
    await api("PUT", `/api/scratchpads/${tab}`, {content: $("scratch-text").value});
    $("scratch-status").textContent = "saved";
  };
  $("scratch-tab").onchange = loadScratch;
  $("note-save").onclick = async () => {
    await api("PUT", "/api/files/note", {path: selectedFile, note: $("note-text").value});
    setStatus(`note saved for ${selectedFile}`);
    loadState();
  };

  $("wizard-form").onsubmit = async (e) => {
    e.preventDefault();
    await api("POST", "/api/init", {
      name: $("wizard-name").value.trim() || undefined,
      device: $("wizard-device").value.trim() || undefined,
      storage_mode: $("wizard-mode").value,
    });
    $("wizard-overlay").hidden = true;
    await loadState();
    loadTasks();
  };

  $("palette-input").addEventListener("input", (e) => {
    paletteMatches = renderPalette(e.target.value);
  });
  $("palette-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && paletteMatches.length) {
      closePalette();
      paletteMatches[0].run();
    }
    if (e.key === "Escape") closePalette();
  });
  $("palette-overlay").addEventListener("click", (e) => {
    if (e.target.id === "palette-overlay") closePalette();
  });

  document.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      $("palette-overlay").hidden ? openPalette() : closePalette();
      return;
    }
    if (e.target.tagName === "INPUT" || e.target.tagName === "TEXTAREA") return;
    if (e.key === "n") { switchTab("tasks"); $("new-title").focus(); }
    if (e.key === "d") setScope(scope === "this_device" ? "all" : "this_device");
    if (e.key === "1") switchTab("tasks");
    if (e.key === "2") switchTab("doc");
    if (e.key === "3") switchTab("scratch");
    if (e.key === "Escape") closePalette();
  });

  const events = new EventSource("/api/events");
  events.addEventListener("connected", () => setStatus("live"));
  for (const name of ["manifest_updated", "files_updated", "git_updated"]) {
    events.addEventListener(name, async () => { await loadState(); loadTasks(); });
  }
  events.onerror = () => setStatus("reconnecting…");

  loadState().then(loadTasks).catch((e) => setStatus(String(e)));
}
init();
