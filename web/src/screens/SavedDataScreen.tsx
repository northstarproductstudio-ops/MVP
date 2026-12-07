// S-05: every file in the workspace, newest first.
//
// This listed datasets grouped by the chat they were imported into, which meant a file
// uploaded from this very page -- an import has no chat -- appeared nowhere on it. You
// could add eight files, watch them read, and still see only old chats. It reads the
// company's imports now, the same list the mapping screen and the history read.
import { useEffect, useState, type ReactNode } from "react";
import { api, type Json } from "../api";
import { DATASET_STATUS, dateLabel, fmt } from "../components/common";
import { Button, Empty, ErrorBlank, Loading, NoResults, SearchField, StateChip } from "../components/ui";
import { Eye, EyeOff } from "lucide-react";
import { UploadDrop } from "./UploadDrop";

const MAPPABLE = ["parsed", "mapped", "ready"];

export function SavedDataScreen({ sessions, onRefresh, onProcessed, onMapping, tabs }: {
  sessions: Json[];
  onRefresh: () => void;
  onProcessed?: () => void;
  onMapping: () => void;
  tabs?: ReactNode;
}) {
  const [rows, setRows] = useState<Json[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [showHidden, setShowHidden] = useState(false);

  // Hiding keeps the file and its rows; plans, chat and mapping stop counting it.
  const toggleHidden = async (d: Json) => {
    setBusy(String(d.id));
    try { await api.setImportHidden(String(d.id), !d.hidden); load(); onRefresh(); }
    catch (e: any) { setError(e.message); }
    finally { setBusy(null); }
  };

  const load = () => {
    setError(null);
    api.listImports(showHidden).then(setRows).catch((e) => setError(e.message));
  };
  useEffect(load, [showHidden]); // eslint-disable-line

  // Files imported into a chat keep its name; everything else came in through this page.
  const titleOf = (sid: string | null) =>
    (sid && sessions.find((s) => s.id === sid)?.title) || (sid ? "Untitled chat" : "Workspace");

  const query = q.toLowerCase();
  const list = (rows ?? []).filter((r) =>
    !query || `${r.file_name} ${r.file_type ?? ""} ${r.status} ${titleOf(r.session_id)}`.toLowerCase().includes(query));

  return (
    <main className="content">
      <div className="inner">
        {tabs}
        <div className="pagehead">
          <div className="stack">
            <h1>Import data</h1>
            <p className="muted">Every file in this workspace. Hiding one leaves its rows untouched but keeps it out of plans, chat and mapping.</p>
          </div>
          <span className="row" style={{ gap: 12 }}>
            <label className="row t-small muted" style={{ gap: 6 }}>
              <input type="checkbox" checked={showHidden} onChange={(e) => setShowHidden(e.target.checked)} />
              Show hidden
            </label>
            <SearchField value={q} onChange={setQ} placeholder="Filter files" width={220} />
          </span>
        </div>

        <UploadDrop onImported={() => { load(); onRefresh(); }} onProcessed={onProcessed} />

        <section className="card">
          {error ? <ErrorBlank text={`The files didn’t load. Nothing was changed. ${error}`} onAction={load} />
            : !rows ? <Loading text="Loading the files in this workspace." />
            : !rows.length ? <Empty text={showHidden ? "Nothing imported yet. Use the box above to add files."
                : "No files in use. Tick Show hidden to see the ones kept out of the way."} />
            : !list.length ? <NoResults count={`0 of ${rows.length} files`} text="No files match these filters." action="Clear filters" onAction={() => setQ("")} />
            : (
              <>
                <div className="tblwrap">
                  <table className="tbl">
                    <thead><tr><th>File</th><th className="ctr">Status</th><th>Type</th><th className="num">Rows</th>
                      <th>Imported into</th><th>Imported</th><th style={{ width: 230 }}>Actions</th></tr></thead>
                    <tbody>
                      {list.map((d) => {
                        const [label, tone] = DATASET_STATUS[d.status] ?? [d.status, "neutral"];
                        return (
                          <tr key={d.id} style={d.hidden ? { opacity: 0.55 } : undefined}>
                            <td className="strong" style={{ textDecoration: d.hidden ? "line-through" : undefined }}>{d.file_name}</td>
                            <td className="ctr">{d.hidden
                              ? <StateChip tone="ignored">Hidden</StateChip>
                              : <StateChip tone={tone}>{label}</StateChip>}</td>
                            <td>{d.file_type ?? <span className="muted">unassigned</span>}</td>
                            <td className="num">{fmt(d.rows_read)}</td>
                            <td className="muted">{titleOf(d.session_id)}</td>
                            <td className="muted">{dateLabel(d.created_at)}</td>
                            <td>
                              <span className="row" style={{ gap: 8 }}>
                                {!d.hidden && MAPPABLE.includes(d.status)
                                  ? <button type="button" className="linkbtn" onClick={onMapping}>
                                      {d.status === "ready" ? "Review mapping" : "Continue to mapping"}
                                    </button>
                                  : d.hidden ? null
                                  : d.status === "failed" ? <span className="muted">—</span>
                                  : <span className="muted">Still reading</span>}
                                <Button size="sm" icon={d.hidden ? Eye : EyeOff} busy={busy === String(d.id)}
                                  onClick={() => toggleHidden(d)}>{d.hidden ? "Use again" : "Hide"}</Button>
                              </span>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
                <div className="card-foot line">
                  <span>Showing {list.length} of {rows.length} files</span>
                  <span className="muted">Every file's fields are mapped together on Data mapping.</span>
                </div>
              </>
            )}
        </section>
      </div>
    </main>
  );
}
