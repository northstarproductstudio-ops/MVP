// Phase 4: the export artifact log. Each row is a file that was generated, with the
// contract version that produced it and the sha256 of its bytes.
//
// Regenerate and Re-deliver are separate buttons on purpose: one produces bytes from the
// run's frozen snapshot, the other records that somebody received them. Nothing in this
// build sends anything — there is no delivery worker — so "Mark delivered" says what it
// does rather than implying a transfer happened.
import { useEffect, useState, type ReactNode } from "react";
import { ArrowLeft, RefreshCw, Send } from "lucide-react";
import { api, type Json } from "../api";
import { bytes, dateLabel } from "../components/common";
import type { Tone } from "../components/ui";
import { Banner, Button, Dialog, Empty, ErrorBlank, Loading, StateChip } from "../components/ui";

const TONE: Record<string, [string, Tone]> = {
  generating: ["Generating", "reading"],
  generated: ["Generated", "neutral"],
  delivered: ["Delivered", "proposed"],
  acknowledged: ["Acknowledged", "good"],
  rejected: ["Rejected", "crit"],
};

const chip = (s: string) => {
  const [label, tone] = TONE[s] ?? [s, "neutral" as Tone];
  return <StateChip tone={tone}>{label}</StateChip>;
};

export function ExportsScreen({ id, onOpen, tabs }: {
  id?: string; onOpen: (exportId: string | null) => void; tabs?: ReactNode;
}) {
  const [rows, setRows] = useState<Json[] | null>(null);
  const [detail, setDetail] = useState<Json | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [deliverTo, setDeliverTo] = useState<Json | null>(null);

  const load = () => {
    setError(null);
    if (id) api.exportDetail(id).then(setDetail).catch((e) => setError(e.message));
    else api.exports().then((r) => setRows(r.rows)).catch((e) => setError(e.message));
  };
  useEffect(load, [id]); // eslint-disable-line

  const regenerate = (row: Json) => {
    setBusy(true);
    setNote(null);
    api.generateExport(row.run_id, row.artifact_type, row.report_version ?? undefined)
      .then((r: Json) => setNote(r.already_running
        ? "That export is already being generated; this request joined it rather than starting a second."
        : r.checksum === row.checksum
          ? `Regenerated from the same snapshot. The checksum is unchanged: ${String(r.checksum).slice(0, 16)}…`
          : `Regenerated, and the checksum changed: ${String(r.checksum).slice(0, 16)}… — the inputs are not what they were.`))
      .catch((e) => setError(e.message))
      .finally(() => { setBusy(false); load(); });
  };

  if (id) {
    return (
      <main className="content">
        <div className="inner">
          {tabs}
          <div className="pagehead">
            <div className="stack">
              <Button size="sm" icon={ArrowLeft} onClick={() => onOpen(null)}>All exports</Button>
              <h1>{detail?.artifact_type ?? "Export"}</h1>
            </div>
            {detail ? (
              <span className="row">
                <Button icon={RefreshCw} busy={busy} onClick={() => regenerate(detail)}>Regenerate</Button>
                <Button variant="primary" icon={Send} disabled={detail.status === "generating"}
                  reason="Wait for the file to finish generating."
                  onClick={() => setDeliverTo(detail)}>Mark delivered</Button>
              </span>
            ) : null}
          </div>
          {note ? <Banner tone="info" role="status">{note}</Banner> : null}
          {error ? <ErrorBlank text={`That export didn’t load. ${error}`} onAction={load} />
            : !detail ? <Loading text="Loading the export." />
            : (
              <section className="card">
                <div className="tblwrap">
                  <table className="tbl">
                    <tbody>
                      <Row label="Status" value={chip(detail.status)} />
                      <Row label="Contract version" value={detail.contract_version} />
                      <Row label="Checksum (sha256)" value={<code>{detail.checksum || "—"}</code>} />
                      <Row label="Size" value={detail.byte_size ? bytes(detail.byte_size) : "—"} />
                      <Row label="Generated" value={dateLabel(detail.generated_at)} />
                      <Row label="Destination" value={detail.destination ?? <span className="muted">not sent</span>} />
                      <Row label="Consumer" value={detail.consumer ?? "—"} />
                      <Row label="Delivered" value={detail.delivered_at ? dateLabel(detail.delivered_at) : "—"} />
                      {detail.rejection_reason ? <Row label="Rejection reason" value={detail.rejection_reason} /> : null}
                      <Row label="Run" value={<code>{String(detail.run_id).slice(0, 8)}</code>} />
                      <Row label="Snapshot" value={<code>{detail.snapshot_id ? String(detail.snapshot_id).slice(0, 8) : "—"}</code>} />
                      <Row label="Planning agent" value={detail.agent_enabled ? "On for this run" : "Off for this run"} />
                    </tbody>
                  </table>
                </div>
                <div className="card-foot line">
                  <span className="muted">
                    Regenerating reads the run’s frozen snapshot, so the checksum should not move.
                    Marking delivered records what happened; this build does not transfer files.
                  </span>
                </div>
              </section>
            )}
          {deliverTo ? <DeliverDialog row={deliverTo} onClose={() => setDeliverTo(null)}
            onDone={() => { setDeliverTo(null); load(); }} /> : null}
        </div>
      </main>
    );
  }

  return (
    <main className="content">
      <div className="inner">
        {tabs}
        <div className="pagehead">
          <div className="stack">
            <h1>Exports</h1>
            <p className="muted">Every artifact generated, with the contract version and checksum it was made with.</p>
          </div>
        </div>
        {note ? <Banner tone="info" role="status">{note}</Banner> : null}
        <section className="card">
          {error ? <ErrorBlank text={`The export log didn’t load. ${error}`} onAction={load} />
            : !rows ? <Loading text="Loading exports." />
            : !rows.length ? <Empty text="No exports generated yet." />
            : (
              <>
                <div className="tblwrap">
                  <table className="tbl">
                    <thead><tr><th>Artifact</th><th className="ctr">Status</th><th>Contract</th><th>Checksum</th>
                      <th className="num">Size</th><th>Destination</th><th>Generated</th><th>Actions</th></tr></thead>
                    <tbody>
                      {rows.map((r) => (
                        <tr key={r.id}>
                          <td className="strong">
                            <button type="button" className="linkbtn" style={{ textDecoration: "none", fontWeight: 500 }}
                              onClick={() => onOpen(r.id)}>{r.artifact_type}</button>
                          </td>
                          <td className="ctr">{chip(r.status)}</td>
                          <td>{r.contract_version}</td>
                          <td><code>{r.checksum ? String(r.checksum).slice(0, 12) : "—"}</code></td>
                          <td className="num">{r.byte_size ? bytes(r.byte_size) : "—"}</td>
                          <td>{r.destination ?? <span className="muted">not sent</span>}</td>
                          <td className="muted">{dateLabel(r.generated_at)}</td>
                          <td>
                            <span className="row" style={{ gap: 4 }}>
                              <Button size="sm" icon={RefreshCw} busy={busy} onClick={() => regenerate(r)}>Regenerate</Button>
                              <Button size="sm" icon={Send} onClick={() => setDeliverTo(r)}>Mark delivered</Button>
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <div className="card-foot line"><span>Showing {rows.length} of {rows.length} rows</span></div>
              </>
            )}
        </section>
        {deliverTo ? <DeliverDialog row={deliverTo} onClose={() => setDeliverTo(null)}
          onDone={() => { setDeliverTo(null); load(); }} /> : null}
      </div>
    </main>
  );
}

function DeliverDialog({ row, onClose, onDone }: { row: Json; onClose: () => void; onDone: () => void }) {
  const [destination, setDestination] = useState(String(row.destination ?? ""));
  const [consumer, setConsumer] = useState(String(row.consumer ?? ""));
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const save = () => {
    setBusy(true);
    setError(null);
    api.deliverExport(String(row.id), destination.trim(), consumer.trim() || undefined)
      .then(onDone)
      .catch((e) => { setError(e.message); setBusy(false); });
  };

  return (
    <Dialog title="Mark delivered" onClose={onClose}
      footer={<><Button onClick={onClose}>Cancel</Button>
        <Button variant="primary" busy={busy} disabled={!destination.trim()}
          reason="Say where it went." onClick={save}>Mark delivered</Button></>}>
      <div className="stack" style={{ gap: 10 }}>
        {error ? <Banner tone="crit" role="alert">{error}</Banner> : null}
        <Banner tone="info">
          This records that the file was sent. It does not send it — this build has no delivery worker.
        </Banner>
        <label className="stack" style={{ gap: 4 }}>
          <span className="t-caption">Destination</span>
          <span className="field block"><input value={destination} placeholder="sftp://partner/inbox"
            onChange={(e) => setDestination(e.target.value)} /></span>
        </label>
        <label className="stack" style={{ gap: 4 }}>
          <span className="t-caption">Consumer</span>
          <span className="field block"><input value={consumer} placeholder="Supply planning"
            onChange={(e) => setConsumer(e.target.value)} /></span>
        </label>
      </div>
    </Dialog>
  );
}

function Row({ label, value }: { label: string; value: ReactNode }) {
  return <tr><th style={{ width: 200, textAlign: "left" }}>{label}</th><td>{value}</td></tr>;
}
