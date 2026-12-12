export interface Task {
  id: string;
  title: string;
  status: string;
  device: string;
  tags: string[];
  file: string | null;
  assignee: string | null;
  priority: string | null;
  due: string | null;
  runnable_here: boolean;
}

export interface FileRow {
  path: string;
  is_dir: boolean;
  git_status: string;
  has_note: boolean;
  task_count: number;
}

export interface Handoff {
  source_device: string;
  target_device: string;
  branch: string;
  summary: string;
  dirty_files: string[];
}

export interface WorkspaceState {
  initialized: boolean;
  project: { name: string; version: string; storage_mode: string } | null;
  storage_mode: string;
  branch: string | null;
  profile: {
    hostname: string;
    os: string;
    ram_gb: number;
    summary: string;
    matched_alias: string | null;
  } | null;
  handoff: Handoff | null;
  files: FileRow[];
  doc: string;
}

const WRITE_HEADERS: Record<string, string> = {
  "Content-Type": "application/json",
  "X-Huginn-Request": "1",
};

export async function api<T>(method: string, url: string, body?: unknown): Promise<T> {
  const resp = await fetch(url, {
    method,
    headers: body !== undefined ? WRITE_HEADERS : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  if (!resp.ok) throw new Error(`${resp.status} ${await resp.text()}`);
  return (await resp.json()) as T;
}

export async function uploadAsset(file: File): Promise<{ url: string; markdown: string }> {
  const form = new FormData();
  form.append("file", file);
  const resp = await fetch("/api/assets", {
    method: "POST",
    headers: {"X-Huginn-Request": "1"},
    body: form,
  });
  if (!resp.ok) throw new Error(`${resp.status} ${await resp.text()}`);
  return resp.json();
}

export const nextStatus = (s: string): string =>
  s === "todo" ? "in_progress" : s === "in_progress" ? "done" : "todo";
