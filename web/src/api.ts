// Thin client for the fmcg-api endpoints and SSE streams.
import { getToken } from "./auth";

export const API = (import.meta.env.VITE_API_URL as string) || "http://localhost:8000";

export type Json = Record<string, any>;

// Channel, city, period and sku are query parameters on every screen, never path segments.
export type BrowseFilters = {
  channel?: string; city?: string; period?: string; sku?: string; q?: string;
  include_archived?: boolean; limit?: number; offset?: number;
};

const qs = (f: BrowseFilters) => {
  const p = new URLSearchParams();
  Object.entries(f).forEach(([k, v]) => {
    if (v !== undefined && v !== null && v !== "") p.set(k, String(v));
  });
  const s = p.toString();
  return s ? `?${s}` : "";
};

async function req<T = Json>(path: string, init: RequestInit = {}): Promise<T> {
  const token = await getToken();
  let res: Response;
  try {
    res = await fetch(`${API}${path}`, {
      ...init,
      headers: {
        ...(init.body && !(init.body instanceof FormData) ? { "Content-Type": "application/json" } : {}),
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        ...(init.headers || {}),
      },
    });
  } catch {
    // the browser hides the reason: API down, wrong VITE_API_URL, or blocked by CORS
    throw new Error(`Can't reach the planning service at ${API}. Check that it is running and that this site is allowed to call it.`);
  }
  if (!res.ok) {
    let detail = res.statusText;
    try {
      detail = (await res.json()).detail ?? detail;
    } catch {
      /* not json */
    }
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  const ct = res.headers.get("content-type") || "";
  return (ct.includes("application/json") ? res.json() : res.text()) as Promise<T>;
}

export const api = {
  createSession: (title?: string) => req("/sessions", { method: "POST", body: JSON.stringify({ title }) }),
  listSessions: () => req<Json[]>("/sessions"),
  session: (id: string) => req(`/sessions/${id}`),
  deleteSession: (id: string) => req(`/sessions/${id}`, { method: "DELETE" }),
  // Which imports a chat works from, and setting them. An empty list means none.
  sessionImports: (id: string) => req<Json>(`/sessions/${id}/imports`),
  setSessionImports: (id: string, import_ids: string[]) =>
    req(`/sessions/${id}/imports`, { method: "PUT", body: JSON.stringify({ import_ids }) }),
  // Import without a chat: the Import Data screen's dropzone.
  uploadToWorkspace: (files: File[]) => {
    const fd = new FormData();
    files.forEach((f) => fd.append("files", f, f.name));
    return req("/imports", { method: "POST", body: fd });
  },
  // Every file in the workspace. Imports have no chat, so this is the mapping screen's source.
  listImports: (includeHidden = false) =>
    req<Json[]>(`/imports${includeHidden ? "?include_hidden=true" : ""}`),
  // Every readable file's proposal plus the variable catalogue, in one request.
  mappingFields: () => req<Json>("/mapping/fields"),
  // Hide a file from plans, chat and mapping without deleting it.
  setImportHidden: (did: string, hidden: boolean) =>
    req(`/imports/${did}/hidden`, { method: "PUT", body: JSON.stringify({ hidden }) }),
  importStatus: (did: string) => req(`/imports/${did}`),
  mapping: (did: string) => req(`/imports/${did}/mapping`),
  saveMapping: (did: string, fields: Json[], note?: string) =>
    req(`/imports/${did}/mapping`, { method: "PUT", body: JSON.stringify({ fields, note }) }),
  setType: (did: string, file_type: string, custom_name?: string) =>
    req(`/imports/${did}/type`, { method: "PATCH", body: JSON.stringify({ file_type, custom_name }) }),
  suggestions: (sid: string) => req(`/sessions/${sid}/suggestions`),
  // Every plan this workspace has generated, newest first.
  listRuns: () => req<Json[]>("/runs"),
  run: (rid: string) => req(`/runs/${rid}`),
  retry: (rid: string) => req(`/runs/${rid}/retry`, { method: "POST" }),
  cancel: (rid: string) => req(`/runs/${rid}/cancel`, { method: "POST" }),
  plan: (rid: string, page = 1, version?: number) =>
    req(`/runs/${rid}/plan?page=${page}&page_size=200${version !== undefined ? `&version=${version}` : ""}`),
  reasoning: (rid: string, page = 1, version?: number) =>
    req(`/runs/${rid}/reasoning?page=${page}&page_size=200${version !== undefined ? `&version=${version}` : ""}`),
  versions: (rid: string) => req<Json[]>(`/runs/${rid}/versions`),
  undo: (rid: string) => req(`/runs/${rid}/undo`, { method: "POST" }),
  crosswalk: (status?: string) => req(`/crosswalk${status ? `?status=${status}` : ""}`),
  confirmCrosswalk: (rows: Json[]) => req("/crosswalk", { method: "POST", body: JSON.stringify(rows) }),
  uploadCrosswalk: (file: File) => {
    const fd = new FormData();
    fd.append("file", file, file.name);
    return req("/crosswalk", { method: "POST", body: fd });
  },
  // Phase 3: one table endpoint behind every data, link and master screen.
  browseFamilies: () => req<{ modules: { name: string; label: string }[] }>("/browse"),
  browse: (family: string, name: string, f: BrowseFilters = {}) =>
    req(`/browse/${family}/${name}${qs(f)}`),
  archiveRow: (family: string, name: string, id: string) =>
    req(`/browse/${family}/${name}/${id}/archive`, { method: "POST" }),
  createMaster: (name: string, values: Json) =>
    req(`/browse/masters/${name}`, { method: "POST", body: JSON.stringify({ values }) }),
  editMaster: (name: string, id: string, values: Json) =>
    req(`/browse/masters/${name}/${id}`, { method: "PATCH", body: JSON.stringify({ values }) }),
  readiness: () => req("/readiness"),
  // Phase 4: exports are artifacts with a checksum. Generating and delivering are
  // separate calls because they are separate decisions.
  exports: (runId?: string) => req(`/exports${runId ? `?run_id=${runId}` : ""}`),
  exportDetail: (id: string) => req(`/exports/${id}`),
  generateExport: (runId: string, artifact_type: string, report_version?: number) =>
    req(`/runs/${runId}/exports`, { method: "POST", body: JSON.stringify({ artifact_type, report_version }) }),
  deliverExport: (id: string, destination: string, consumer?: string) =>
    req(`/exports/${id}/deliver`, { method: "POST", body: JSON.stringify({ destination, consumer }) }),
  exportOutcome: (id: string, status: "acknowledged" | "rejected", reason?: string) =>
    req(`/exports/${id}/outcome`, { method: "POST", body: JSON.stringify({ status, reason }) }),
  settings: () => req("/settings"),
  setPlanningAgent: (enabled: boolean) =>
    req("/settings/planning-agent", { method: "PUT", body: JSON.stringify({ enabled }) }),
};

export async function download(path: string, filename: string) {
  const token = await getToken();
  const res = await fetch(`${API}${path}`, { headers: token ? { Authorization: `Bearer ${token}` } : {} });
  if (!res.ok) throw new Error(`Download failed (${res.status})`);
  const blob = await res.blob();
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  a.click();
  URL.revokeObjectURL(a.href);
}

export type SseEvent = { id: string; type: string; [k: string]: any };

// SSE over fetch so we can POST and send the Authorization header; reconnects with Last-Event-ID.
export async function stream(
  path: string,
  body: Json | null,
  onEvent: (e: SseEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  let lastId = "";
  let failures = 0;
  let finished = false;
  const terminal = new Set(["report_card", "run_failed", "message_done"]);
  // AppSail closes responses at ~30 s, so GET streams are resumed until a terminal event arrives.
  while (!finished && failures < 5) {
    const token = await getToken();
    try {
      const res = await fetch(`${API}${path}`, {
        method: body ? "POST" : "GET",
        body: body ? JSON.stringify(body) : undefined,
        signal,
        headers: {
          Accept: "text/event-stream",
          ...(body ? { "Content-Type": "application/json" } : {}),
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
          ...(lastId ? { "Last-Event-ID": lastId } : {}),
        },
      });
      if (!res.ok || !res.body) throw new Error(`stream failed (${res.status})`);
      const reader = res.body.getReader();
      const dec = new TextDecoder();
      let buf = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        let idx;
        while ((idx = buf.indexOf("\n\n")) >= 0) {
          const chunk = buf.slice(0, idx);
          buf = buf.slice(idx + 2);
          const data = chunk.split("\n").find((l) => l.startsWith("data: "));
          if (!data) continue;
          const ev = JSON.parse(data.slice(6)) as SseEvent;
          lastId = ev.id || lastId;
          if (terminal.has(ev.type)) finished = true;
          onEvent(ev);
        }
      }
      if (body) return; // never replay a POST (it would re-send the question)
      failures = 0;
    } catch (e) {
      if (signal?.aborted || body) throw e;
      failures++;
      await new Promise((r) => setTimeout(r, 1000 * failures));
    }
  }
}
