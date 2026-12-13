import { useCallback, useEffect, useRef, useState } from "react";
import { api, nextStatus, type FileRow, type Task, type WorkspaceState } from "./api";
import { DocEditor } from "./DocEditor";

type Tab = "tasks" | "doc" | "scratch";
type View = "board" | "list";
const STATUSES = ["todo", "in_progress", "done"] as const;

interface PaletteCommand {
  label: string;
  run: () => void;
}

export default function App() {
  const [state, setState] = useState<WorkspaceState | null>(null);
  const [tasks, setTasks] = useState<Task[]>([]);
  const [scope, setScope] = useState<"this_device" | "all">("this_device");
  const [view, setView] = useState<View>("board");
  const [tab, setTab] = useState<Tab>("tasks");
  const [selectedFile, setSelectedFile] = useState<string | null>(null);
  const [noteText, setNoteText] = useState("");
  const [newTitle, setNewTitle] = useState("");
  const [newDevice, setNewDevice] = useState("");
  const [scratchTab, setScratchTab] = useState("shared");
  const [scratchText, setScratchText] = useState("");
  const [scratchStatus, setScratchStatus] = useState("");
  const [statusLine, setStatusLine] = useState("connecting…");
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [paletteQuery, setPaletteQuery] = useState("");
  const [dragOverStatus, setDragOverStatus] = useState<string | null>(null);
  const [wizard, setWizard] = useState({ name: "", device: "", mode: "working_tree" });
  const newTitleRef = useRef<HTMLInputElement>(null);

  const loadState = useCallback(async () => {
    const s = await api<WorkspaceState>("GET", "/api/state");
    setState(s);
    return s;
  }, []);

  const loadTasks = useCallback(async () => {
    const data = await api<{ tasks: Task[] }>("GET", `/api/tasks?scope=${scope}`);
    setTasks(data.tasks);
  }, [scope]);

  const loadScratch = useCallback(async (tabName?: string) => {
    const data = await api<{ scratchpads: Record<string, string> }>("GET", "/api/scratchpads");
    setScratchText(data.scratchpads[tabName ?? scratchTab] ?? "");
  }, [scratchTab]);

  const selectFile = useCallback(async (path: string) => {
    setSelectedFile(path);
    if (!path) return;
    const data = await api<{ note: string | null }>(
      "GET", `/api/files/note?path=${encodeURIComponent(path)}`,
    );
    setNoteText(data.note ?? "");
  }, []);

  const loadTasksRef = useRef(loadTasks);
  useEffect(() => {
    loadTasksRef.current = loadTasks;
  }, [loadTasks]);

  useEffect(() => {
    void loadState().then(() => loadTasks()).catch((e) => setStatusLine(String(e)));
  }, [loadState, loadTasks]);

  useEffect(() => {
    const events = new EventSource("/api/events");
    events.addEventListener("connected", () => setStatusLine("live"));
    for (const name of ["manifest_updated", "files_updated", "git_updated"]) {
      events.addEventListener(name, async () => {
        await loadState();
        await loadTasksRef.current();
      });
    }
    events.onerror = () => setStatusLine("reconnecting…");
    return () => events.close();
  }, [loadState]);

  const commands: PaletteCommand[] = [
    { label: "Go to Tasks", run: () => setTab("tasks") },
    { label: "Go to Document", run: () => setTab("doc") },
    { label: "Go to Scratchpad", run: () => { setTab("scratch"); void loadScratch(); } },
    { label: "Toggle This Device / All Devices", run: () =>
      setScope(scope === "this_device" ? "all" : "this_device") },
    { label: "New task", run: () => { setTab("tasks"); newTitleRef.current?.focus(); } },
    { label: "Toggle Board / List view", run: () =>
      setView(view === "board" ? "list" : "board") },
  ];
  const paletteMatches = commands.filter((c) =>
    !paletteQuery || c.label.toLowerCase().includes(paletteQuery.toLowerCase()));

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((open) => !open);
        setPaletteQuery("");
        return;
      }
      const target = e.target as HTMLElement;
      if (target.tagName === "INPUT" || target.tagName === "TEXTAREA" ||
          target.closest(".ProseMirror")) return;
      if (e.key === "n") { setTab("tasks"); newTitleRef.current?.focus(); }
      if (e.key === "d") setScope(scope === "this_device" ? "all" : "this_device");
      if (e.key === "1") setTab("tasks");
      if (e.key === "2") setTab("doc");
      if (e.key === "3") { setTab("scratch"); void loadScratch(); }
      if (e.key === "Escape") setPaletteOpen(false);
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [scope, loadScratch]);

  const patchTask = async (id: string, patch: Record<string, unknown>) => {
    await api("PATCH", `/api/tasks/${id}`, patch);
    await loadTasks();
  };

  const selectedRow: FileRow | null =
    state?.files.find((f) => f.path === selectedFile) ?? null;
  const linkedTasks = tasks.filter((t) => t.file === selectedFile);

  return (
    <>
      <header id="topbar">
        <strong>{state?.project?.name ?? "Huginn"}</strong>
        <span className="pill">{state?.branch ?? "no branch"}</span>
        <span className="pill">{state?.profile?.summary ?? ""}</span>
        {state?.handoff && (
          <span className="pill warn">
            handoff: {state.handoff.source_device} → {state.handoff.target_device}: {state.handoff.summary}
          </span>
        )}
        <span className="spacer" />
        <button className={scope === "this_device" ? "scope active" : "scope"}
          onClick={() => setScope("this_device")}>This Device</button>
        <button className={scope === "all" ? "scope active" : "scope"}
          onClick={() => setScope("all")}>All Devices</button>
      </header>

      <main id="layout">
        <aside id="sidebar">
          <h2>Files</h2>
          <ul id="file-tree">
            {(state?.files ?? []).filter((f) => !f.is_dir).map((f) => (
              <li key={f.path} onClick={() => void selectFile(f.path)}>
                {f.path}
                {(f.has_note || f.task_count > 0 || f.git_status === "dirty") && (
                  <span className="badge">
                    {[f.has_note ? "note" : "", f.task_count ? `task×${f.task_count}` : "",
                      f.git_status === "dirty" ? "dirty" : ""].filter(Boolean).join(" ")}
                  </span>
                )}
              </li>
            ))}
          </ul>
        </aside>

        <section id="workspace">
          <nav id="tabs">
            {(["tasks", "doc", "scratch"] as Tab[]).map((name) => (
              <button key={name} className={tab === name ? "tab active" : "tab"}
                onClick={() => { setTab(name); if (name === "scratch") void loadScratch(); }}>
                {name === "tasks" ? "Tasks" : name === "doc" ? "Document" : "Scratchpad"}
              </button>
            ))}
            <span className="spacer" />
            <button className={view === "board" ? "viewtoggle active" : "viewtoggle"}
              onClick={() => setView("board")}>Board</button>
            <button className={view === "list" ? "viewtoggle active" : "viewtoggle"}
              onClick={() => setView("list")}>List</button>
          </nav>

          {tab === "tasks" && (
            <div className="pane">
              <form onSubmit={(e) => {
                e.preventDefault();
                if (!newTitle.trim()) return;
                void api("POST", "/api/tasks", {
                  title: newTitle.trim(), device: newDevice.trim() || "@any",
                }).then(() => { setNewTitle(""); void loadTasks(); });
              }}>
                <input ref={newTitleRef} value={newTitle} placeholder="New task title… (n)"
                  onChange={(e) => setNewTitle(e.target.value)} />
                <input value={newDevice} placeholder="@any" size={8}
                  onChange={(e) => setNewDevice(e.target.value)} />
                <button type="submit">Add</button>
              </form>

              {view === "board" ? (
                <div id="board">
                  {STATUSES.map((status) => (
                    <div key={status}
                      className={`column${dragOverStatus === status ? " dragover" : ""}`}
                      data-status={status}
                      onDragOver={(e) => { e.preventDefault(); setDragOverStatus(status); }}
                      onDragLeave={() => setDragOverStatus(null)}
                      onDrop={(e) => {
                        e.preventDefault();
                        setDragOverStatus(null);
                        const id = e.dataTransfer.getData("text/plain");
                        if (id) void patchTask(id, { status });
                      }}>
                      <h3>{status === "in_progress" ? "In Progress" : status[0].toUpperCase() + status.slice(1)}</h3>
                      <div className="cards">
                        {tasks.filter((t) => t.status === status).map((t) => (
                          <div key={t.id} className="card" draggable
                            onDragStart={(e) => e.dataTransfer.setData("text/plain", t.id)}
                            onClick={() => { if (t.file) void selectFile(t.file); }}>
                            <div className={t.status === "done" ? "done" : ""}>{t.title}</div>
                            <div className="meta">
                              {t.id} · {t.device}
                              {t.assignee ? ` · @${t.assignee}` : ""}
                              {t.priority && t.priority !== "normal" ? ` · ${t.priority}` : ""}
                              {t.due ? ` · due ${t.due}` : ""}
                            </div>
                          </div>
                        ))}
                      </div>
                    </div>
                  ))}
                </div>
              ) : (
                <ul id="task-list">
                  {tasks.map((t) => (
                    <li key={t.id}>
                      <input type="checkbox" checked={t.status === "done"}
                        title={`Status: ${t.status} (click to advance)`}
                        onChange={() => void patchTask(t.id, { status: nextStatus(t.status) })} />
                      <span className={t.status === "done" ? "done" : ""}>
                        {t.id} [{t.status}] {t.device} {t.title}
                      </span>
                      <button title="Delete task"
                        onClick={() => void api("DELETE", `/api/tasks/${t.id}`).then(() => loadTasks())}>×</button>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}

          {tab === "doc" && (
            <div className="pane">
              <DocEditor
                markdown={state?.doc ?? ""}
                onSave={async (md) => { await api("PUT", "/api/doc", { content: md }); }}
              />
            </div>
          )}

          {tab === "scratch" && (
            <div className="pane">
              <label>
                Tab{" "}
                <input value={scratchTab} size={10}
                  onChange={(e) => setScratchTab(e.target.value)}
                  onBlur={() => void loadScratch()} />
              </label>
              <textarea rows={18} value={scratchText}
                onChange={(e) => setScratchText(e.target.value)}
                placeholder="Commands / snippets…" />
              <button onClick={() => void api("PUT", `/api/scratchpads/${scratchTab}`,
                { content: scratchText }).then(() => setScratchStatus("saved"))}>
                Save scratchpad
              </button>
              <span>{scratchStatus}</span>
            </div>
          )}
        </section>

        <aside id="inspector">
          <h2>Inspector</h2>
          {!selectedFile && (
            <div>Select a file to see its note, git status, and linked tasks.</div>
          )}
          {selectedFile && (
            <section>
              <h3>{selectedFile}</h3>
              <div>{selectedRow ? `git: ${selectedRow.git_status}` : ""}</div>
              <textarea rows={5} value={noteText} placeholder="File note (Markdown)…"
                onChange={(e) => setNoteText(e.target.value)} />
              <button onClick={() => void api("PUT", "/api/files/note",
                { path: selectedFile, note: noteText })
                .then(() => { setStatusLine(`note saved for ${selectedFile}`); return loadState(); })}>
                Save note
              </button>
              <h4>Linked tasks</h4>
              <ul>
                {linkedTasks.map((t) => (
                  <li key={t.id}>{t.id} [{t.status}] {t.title}</li>
                ))}
              </ul>
            </section>
          )}
        </aside>
      </main>

      {state && !state.initialized && (
        <div className="overlay">
          <form className="modal" onSubmit={(e) => {
            e.preventDefault();
            void api("POST", "/api/init", {
              name: wizard.name || undefined,
              device: wizard.device || undefined,
              storage_mode: wizard.mode,
            }).then(async () => { await loadState(); await loadTasks(); });
          }}>
            <h2>Welcome to Huginn</h2>
            <p>Set up this project. Everything stays in your repo&apos;s <code>.tasks</code> file.</p>
            <label>Project name
              <input value={wizard.name} onChange={(e) => setWizard({ ...wizard, name: e.target.value })} />
            </label>
            <label>Device alias
              <input value={wizard.device} onChange={(e) => setWizard({ ...wizard, device: e.target.value })} />
            </label>
            <label>Storage
              <select value={wizard.mode} onChange={(e) => setWizard({ ...wizard, mode: e.target.value })}>
                <option value="working_tree">Working tree (.tasks in repo)</option>
                <option value="shadow">Shadow (.tasks on refs/huginn/main)</option>
              </select>
            </label>
            <button type="submit">Initialize</button>
          </form>
        </div>
      )}

      {paletteOpen && (
        <div className="overlay" onClick={(e) => { if (e.target === e.currentTarget) setPaletteOpen(false); }}>
          <div className="modal">
            <input autoFocus placeholder="Type a command… (Esc to close)" value={paletteQuery}
              onChange={(e) => setPaletteQuery(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && paletteMatches.length > 0) {
                  setPaletteOpen(false);
                  paletteMatches[0].run();
                }
                if (e.key === "Escape") setPaletteOpen(false);
              }} />
            <ul id="palette-list">
              {paletteMatches.map((cmd, i) => (
                <li key={cmd.label} className={i === 0 ? "selected" : ""}
                  onClick={() => { setPaletteOpen(false); cmd.run(); }}>
                  {cmd.label}
                </li>
              ))}
            </ul>
          </div>
        </div>
      )}

      <footer>
        <span id="status-line">{statusLine}</span> · keys: <kbd>⌘K</kbd> commands ·{" "}
        <kbd>n</kbd> new task · <kbd>d</kbd> device filter · <kbd>1/2/3</kbd> tabs
      </footer>
    </>
  );
}
