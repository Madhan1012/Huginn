"use strict";
// Huginn Web Studio - minimal vertical slice (Milestone 2.3a).
// Talks to the same REST API as the CLI; SSE keeps it live-synced.
const WRITE_HEADERS = {"Content-Type": "application/json", "X-Huginn-Request": "1"};
let scope = "this_device";
let selectedFile = null;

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

async function loadState() {
  const s = await api("GET", "/api/state");
  $("project-name").textContent = s.project ? s.project.name : "(not initialized)";
  $("branch-badge").textContent = s.branch || "no branch";
  $("device-pill").textContent = s.profile ? s.profile.summary : "";
  const hb = $("handoff-banner");
  if (s.handoff) {
    hb.hidden = false;
    hb.textContent = `handoff: ${s.handoff.source_device} → ${s.handoff.target_device}: ${s.handoff.summary}`;
  } else hb.hidden = true;
  renderFiles(s.files || []);
  if (!s.docLoaded) { $("doc-text").value = s.doc || ""; }
  return s;
}

async function loadTasks() {
  const data = await api("GET", `/api/tasks?scope=${scope}`);
  const ul = $("task-list");
  ul.innerHTML = "";
  for (const t of data.tasks) {
    const li = document.createElement("li");
    const box = document.createElement("input");
    box.type = "checkbox"; box.checked = t.status === "done";
    box.title = `Status: ${t.status} (click to advance)`;
    box.onchange = async () => {
      const next = t.status === "todo" ? "in_progress" : t.status === "in_progress" ? "done" : "todo";
      await api("PATCH", `/api/tasks/${t.id}`, {status: next});
      loadTasks();
    };
    if (t.status === "done") box.classList.add("done");
    const label = document.createElement("span");
    label.textContent = `${t.id} [${t.status}] ${t.device} ${t.title}`;
    if (t.status === "done") label.classList.add("done");
    const del = document.createElement("button");
    del.textContent = "×"; del.title = "Delete task";
    del.onclick = async () => { await api("DELETE", `/api/tasks/${t.id}`); loadTasks(); };
    li.append(box, label, del);
    ul.append(li);
  }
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

async function selectFile(path) {
  selectedFile = path;
  $("note-panel").hidden = false;
  $("note-path").textContent = path;
  const data = await api("GET", `/api/files/note?path=${encodeURIComponent(path)}`);
  $("note-text").value = data.note || "";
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

function init() {
  $("scope-this").onclick = () => setScope("this_device");
  $("scope-all").onclick = () => setScope("all");
  document.querySelectorAll(".tab").forEach((btn) => {
    btn.onclick = () => {
      document.querySelectorAll(".tab").forEach((b) => b.classList.toggle("active", b === btn));
      for (const name of ["tasks", "doc", "scratch"]) {
        $("pane-" + name).hidden = name !== btn.dataset.tab;
      }
      if (btn.dataset.tab === "scratch") loadScratch();
    };
  });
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
  };
  document.addEventListener("keydown", (e) => {
    if (e.target.tagName === "INPUT" || e.target.tagName === "TEXTAREA") return;
    if (e.key === "n") { $("new-title").focus(); }
    if (e.key === "d") { setScope(scope === "this_device" ? "all" : "this_device"); }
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
