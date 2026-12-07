// Phase 3: the import event log. One row per attempt at importing a file; the detail says
// which template matched, which mapping was applied, how many rows were written and how
// many were rejected. A rejected row was quarantined with the step that failed, not
// dropped; it stays in raw.quarantine_row until the link it needs exists.
import { useEffect, useState, type ReactNode } from "react";
import { ArrowLeft } from "lucide-react";
import { api, type Json } from "../api";
import { bytes, dateLabel, DATASET_STATUS, fmt } from "../components/common";
import { Button, Empty, ErrorBlank, Loading, SearchField, StateChip } from "../components/ui";

export function ImportsScreen({ id, sessions, onOpen, tabs }: {
  id?: string; sessions: Json[]; onOpen: (importId: string | null) => void; tabs?: ReactNode;
}) {
  const [rows, setRows] = useState<Json[] | null>(null);
  const [detail, setDetail] = useState<Json | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [q, setQ] = useState("");

  // The event log is assembled from the chats' own import lists: one row per import event.
  useEffect(() => {
    setError(null);
    Promise.all(sessions.map((s) => api.session(s.id).then((full: Json) =>
      (full.datasets ?? []).map((d: Json) => ({ ...d, session_id: s.id, session_title: s.title })))))
      .then((all) => setRows(all.flat().sort((a, b) => String(b.created_at).localeCompare(String(a.created_at)))))
      .catch((e) => setError(e.message));
  }, [sessions.map((s) => s.id).join()]); // eslint-disable-line

  useEffect(() => {
    if (!id) { setDetail(null); return; }
    api.importStatus(id).then(setDetail).catch((e) => setError(e.message));
  }, [id]);

  if (id) {
    return (
      <main className="content">
        <div className="inner">
          {tabs}
          <div className="pagehead">
            <div className="stack">
              <Button size="sm" icon={ArrowLeft} onClick={() => onOpen(null)}>All imports</Button>
              <h1>{detail?.file_name ?? "Import"}</h1>
            </div>
          </div>
          {error ? <ErrorBlank text={`That import didn’t load. ${error}`} onAction={() => onOpen(id)} />
            : !detail ? <Loading text="Loading the import event." />
            : (
              <section className="card">
                <div className="tblwrap">
                  <table className="tbl">
                    <tbody>
                      <Row label="Status" value={<StateChip tone={(DATASET_STATUS[detail.status] ?? ["", "neutral"])[1]}>
                        {(DATASET_STATUS[detail.status] ?? [detail.status])[0]}</StateChip>} />
                      <Row label="Template matched" value={detail.file_type ?? "none — the file is still unassigned"} />
                      <Row label="Module" value={detail.module ?? "—"} />
                      <Row label="Mode" value={detail.mode ?? "—"} />
                      <Row label="File size" value={bytes(detail.file_size)} />
                      <Row label="Rows read" value={fmt(detail.rows_read)} />
                      <Row label="Rows written" value={fmt(detail.rows_written)} />
                      <Row label="Rows rejected" value={
                        detail.rows_rejected
                          ? <>{fmt(detail.rows_rejected)} <span className="muted">— quarantined, not dropped</span></>
                          : <span className="muted">0</span>} />
                      <Row label="Arrived" value={dateLabel(detail.created_at)} />
                      {detail.error ? <Row label="Error" value={detail.error} /> : null}
                    </tbody>
                  </table>
                </div>
                <div className="card-foot line">
                  <span className="muted">
                    Rejected rows were quarantined with the step that failed, never dropped. They are
                    replayed as soon as the link they need exists.
                  </span>
                </div>
              </section>
            )}
        </div>
      </main>
    );
  }

  const query = q.toLowerCase();
  const list = (rows ?? []).filter((r) =>
    !query || `${r.file_name} ${r.file_type ?? ""} ${r.session_title ?? ""}`.toLowerCase().includes(query));

  return (
    <main className="content">
      <div className="inner">
        {tabs}
        <div className="pagehead">
          <div className="stack">
            <h1>Imports</h1>
            <p className="muted">One row per import event. A file imported twice shows the first event, not a second.</p>
          </div>
          <SearchField value={q} onChange={setQ} placeholder="Filter imports" width={220} />
        </div>
        <section className="card">
          {error ? <ErrorBlank text={`The import log didn’t load. ${error}`} onAction={() => location.reload()} />
            : !rows ? <Loading text="Loading imports." />
            : !list.length ? <Empty text="No imports yet." />
            : (
              <>
                <div className="tblwrap">
                  <table className="tbl">
                    <thead><tr><th>File</th><th className="ctr">Status</th><th>Template</th><th className="num">Read</th>
                      <th className="num">Written</th><th className="num">Rejected</th><th>Chat</th><th>Arrived</th></tr></thead>
                    <tbody>
                      {list.map((r) => {
                        const [label, tone] = DATASET_STATUS[r.status] ?? [r.status, "neutral"];
                        return (
                          <tr key={r.id} className="clickable" onClick={() => onOpen(r.id)}>
                            <td className="strong">
                              <button type="button" className="linkbtn" style={{ textDecoration: "none", fontWeight: 500 }}
                                onClick={() => onOpen(r.id)}>{r.file_name}</button>
                            </td>
                            <td className="ctr"><StateChip tone={tone}>{label}</StateChip></td>
                            <td>{r.file_type ?? <span className="muted">unassigned</span>}</td>
                            <td className="num">{fmt(r.rows_read)}</td>
                            <td className="num">{r.rows_written == null ? "—" : fmt(r.rows_written)}</td>
                            <td className="num">{r.rows_rejected ? fmt(r.rows_rejected) : "—"}</td>
                            <td className="muted">{r.session_title || "Untitled chat"}</td>
                            <td className="muted">{dateLabel(r.created_at)}</td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
                <div className="card-foot line"><span>Showing {list.length} of {rows.length} rows</span></div>
              </>
            )}
        </section>
      </div>
    </main>
  );
}

function Row({ label, value }: { label: string; value: ReactNode }) {
  return <tr><th style={{ width: 200, textAlign: "left" }}>{label}</th><td>{value}</td></tr>;
}
