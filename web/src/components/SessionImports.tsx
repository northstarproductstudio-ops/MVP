// The data this chat is working from.
//
// Imports belong to the workspace, but a conversation is about some of it, not all of it:
// a chat planning this month should not be answered from a file loaded for something else.
// So the chat picks, and it picks by upload — "the eight files from Monday" is one
// decision, not eight.
//
// A chat that has never picked reads everything, which is what every chat did before this
// existed. Clear all is a real choice and means none, which is why the server keeps the
// two apart.
import { useCallback, useEffect, useState } from "react";
import { Database, FileSpreadsheet, PanelRightClose, PanelRightOpen } from "lucide-react";
import { api, type Json } from "../api";
import { dateLabel, fmt } from "../components/common";
import { Button } from "./ui";

function useDataPanel(): [boolean, (v: boolean) => void] {
  const [open, setOpen] = useState<boolean>(() => {
    try { return localStorage.getItem("data-panel") !== "min"; } catch { return true; }
  });
  return [open, (v: boolean) => {
    setOpen(v);
    try { localStorage.setItem("data-panel", v ? "max" : "min"); } catch { /* storage off */ }
  }];
}

const TYPE = (f: Json) => String(f.file_name ?? "").split(".").pop()?.toUpperCase() ?? "";

export function SessionImports({ sessionId, onChanged }: {
  sessionId: string;
  onChanged?: () => void;
}) {
  const [open, setOpen] = useDataPanel();
  const [data, setData] = useState<Json | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    setError(null);
    api.sessionImports(sessionId).then(setData).catch((e) => setError(e.message));
  }, [sessionId]);
  useEffect(load, [load]);

  const batches: Json[] = data?.batches ?? [];
  const allIds = batches.flatMap((b: Json) => (b.files as Json[]).map((f) => String(f.id)));
  const selected = new Set<string>(((data?.selected_ids ?? []) as string[]).map(String));

  const save = async (ids: string[]) => {
    setSaving(true);
    setError(null);
    try {
      await api.setSessionImports(sessionId, ids);
      load();
      onChanged?.();
    } catch (e: any) {
      setError(e.message);
    } finally {
      setSaving(false);
    }
  };

  const toggleBatch = (b: Json) => {
    const ids = (b.files as Json[]).map((f) => String(f.id));
    const on = ids.every((i) => selected.has(i));
    const next = new Set(selected);
    ids.forEach((i) => (on ? next.delete(i) : next.add(i)));
    void save([...next]);
  };

  if (!open) {
    return (
      <aside className="datapanel min" aria-label="Data in this chat">
        <button type="button" className="iconbtn" title="Show the data this chat uses"
          aria-label="Show the data this chat uses" onClick={() => setOpen(true)}>
          <PanelRightOpen size={16} aria-hidden="true" />
        </button>
        <Database size={16} aria-hidden="true" className="muted" />
      </aside>
    );
  }

  return (
    <aside className="datapanel" aria-label="Data in this chat">
      <div className="datapanel-head">
        <span className="row" style={{ gap: 6 }}>
          <Database size={14} aria-hidden="true" />
          <span className="t-small strong">Data in this chat</span>
        </span>
        <button type="button" className="iconbtn" title="Hide this panel" aria-label="Hide this panel"
          onClick={() => setOpen(false)}><PanelRightClose size={16} aria-hidden="true" /></button>
      </div>

      <div className="row" style={{ gap: 6 }}>
        <Button size="sm" busy={saving} disabled={!allIds.length || allIds.every((i) => selected.has(i))}
          reason="Everything is already in use." onClick={() => save(allIds)}>Select all</Button>
        <Button size="sm" busy={saving} disabled={!selected.size}
          reason="Nothing is selected." onClick={() => save([])}>Clear all</Button>
      </div>

      <span className="t-caption muted">
        {data?.chosen === false
          ? "Using everything imported. Pick some to narrow this chat."
          : `${selected.size} of ${allIds.length} file${allIds.length === 1 ? "" : "s"} in use.`}
      </span>

      {error && <span className="t-caption risk" role="alert">{error}</span>}

      <div className="datapanel-list">
        {!data ? <span className="t-caption muted">Loading…</span>
          : !batches.length ? <span className="t-caption muted">Nothing imported yet.</span>
          : batches.map((b: Json) => {
            const files = b.files as Json[];
            const ids = files.map((f) => String(f.id));
            const on = ids.every((i) => selected.has(i));
            const part = !on && ids.some((i) => selected.has(i));
            return (
              <div key={String(b.at)} className={`dpbatch ${on ? "on" : ""}`}>
                <label className="dpbatch-head">
                  <input type="checkbox" checked={on}
                    ref={(el) => { if (el) el.indeterminate = part; }}
                    onChange={() => toggleBatch(b)} />
                  <span className="stack" style={{ gap: 0 }}>
                    <span className="t-small">{files.length} file{files.length === 1 ? "" : "s"}</span>
                    <span className="t-caption muted">{dateLabel(b.at)}</span>
                  </span>
                </label>
                {files.map((f) => (
                  <span key={String(f.id)} className="dpfile" title={String(f.file_name)}>
                    <FileSpreadsheet size={13} aria-hidden="true" className="muted" />
                    <span className="ellipsis grow">{String(f.file_name)}</span>
                    <span className="t-caption muted">{f.rows_read ? fmt(f.rows_read) : TYPE(f)}</span>
                  </span>
                ))}
              </div>
            );
          })}
      </div>
    </aside>
  );
}
