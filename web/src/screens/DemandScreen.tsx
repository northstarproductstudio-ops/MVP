// Modules · Demand: every demand plan this workspace has generated, one row per run.
//
// A plan is a thing you made at a point in time, not a live table: you want to see the
// ones you have, hand one to someone, and look inside without losing your place. So the
// list stays on screen and the detail opens underneath it rather than taking over.
import { useEffect, useRef, useState } from "react";
import { Download, Table2 } from "lucide-react";
import { api, download, type Json } from "../api";
import { dateLabel, fmt, monthLabel } from "../components/common";
import type { Tone } from "../components/ui";
import { Button, Empty, ErrorBlank, Loading, NoResults, SearchField, StateChip } from "../components/ui";
import { ReportView } from "./ReportView";

const TONE: Record<string, [string, Tone]> = {
  succeeded: ["Generated", "good"],
  running: ["Running", "reading"],
  queued: ["Queued", "reading"],
  failed: ["Failed", "crit"],
  cancelled: ["Cancelled", "neutral"],
};

export function DemandScreen({ tabs, onEditLine }: {
  tabs?: React.ReactNode;
  onEditLine?: (runId: string, sessionId: string | null, text: string) => void;
}) {
  const [runs, setRuns] = useState<Json[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<Json | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const report = useRef<HTMLDivElement | null>(null);

  // The report opens under the list, and the list can be long: 24 plans is a lot to
  // scroll past to reach the one just asked for. Bring it up to the top of the view.
  useEffect(() => {
    if (!open) return;
    const t = setTimeout(() => report.current?.scrollIntoView({ block: "start", behavior: "smooth" }), 80);
    return () => clearTimeout(t);
  }, [open?.id]); // eslint-disable-line

  const load = () => {
    setError(null);
    api.listRuns().then(setRuns).catch((e) => setError(e.message));
  };
  useEffect(load, []); // eslint-disable-line

  const query = q.toLowerCase();
  const list = (runs ?? []).filter((r) =>
    !query || `${monthLabel(r.target_month)} ${r.status} ${r.chat_title ?? ""}`.toLowerCase().includes(query));

  const save = async (r: Json) => {
    setBusy(String(r.id));
    try {
      await download(`/runs/${r.id}/export/plan.xlsx`,
                     `demand-plan-${String(r.target_month).slice(0, 7)}.xlsx`);
    } catch (e: any) {
      setError(e.message);
    } finally {
      setBusy(null);
    }
  };

  return (
    <main className="content">
      <div className="inner" style={{ gap: 14 }}>
        <div className="pagehead">
          <div className="stack">
            <h1>Demand</h1>
            <p className="muted">Every demand plan generated here, newest first. Export one, or look inside it.</p>
          </div>
          <SearchField value={q} onChange={setQ} placeholder="Filter plans" width={220} />
        </div>
        {tabs}

        <section className="card">
          {error ? <ErrorBlank text={`The plans didn’t load. Nothing was changed. ${error}`} onAction={load} />
            : !runs ? <Loading text="Loading the plans generated here." rows={4} />
            : !runs.length ? <Empty text="No demand plan yet. Ask for one in a chat and it appears here." />
            : !list.length ? <NoResults count={`0 of ${runs.length} plans`} text="No plans match." action="Clear filter" onAction={() => setQ("")} />
            : (
              <>
                <div className="tblwrap">
                  <table className="tbl">
                    <thead><tr><th>Month planned</th><th className="ctr">State</th><th>Generated</th>
                      <th className="num">Lines</th><th className="num">Demand plan</th><th className="num">Order qty</th>
                      <th>From</th><th style={{ width: 230 }}>Actions</th></tr></thead>
                    <tbody>
                      {list.map((r) => {
                        const [label, tone] = TONE[r.status] ?? [r.status, "neutral" as Tone];
                        const done = r.status === "succeeded";
                        const on = open?.id === r.id;
                        return (
                          <tr key={r.id} className={on ? "sel" : undefined} aria-selected={on}>
                            <td className="strong">{monthLabel(r.target_month)}</td>
                            <td className="ctr"><StateChip tone={tone}>{label}</StateChip></td>
                            <td className="muted">{dateLabel(r.created_at)}</td>
                            <td className="num">{r.lines ? fmt(r.lines) : "—"}</td>
                            <td className="num">{r.dp_total == null ? "—" : fmt(r.dp_total)}</td>
                            <td className="num">{r.order_total == null ? "—" : fmt(r.order_total)}</td>
                            <td className="muted">{r.chat_title || "—"}</td>
                            <td>
                              <span className="row" style={{ gap: 6 }}>
                                <Button size="sm" icon={Table2} disabled={!done}
                                  reason="Only a finished plan has a table."
                                  onClick={() => setOpen(on ? null : r)}>
                                  {on ? "Hide table" : "View detailed table"}
                                </Button>
                                <Button size="sm" icon={Download} disabled={!done} busy={busy === String(r.id)}
                                  reason="Only a finished plan can be exported."
                                  onClick={() => save(r)}>Export</Button>
                              </span>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
                <div className="card-foot line"><span>Showing {list.length} of {runs.length} plans</span></div>
              </>
            )}
        </section>

        {open && (
          // The plan as the report shows it -- city tabs, patterns, the three DP columns
          // and the factor trail -- inside the page, so the list and the nav stay put.
          <div ref={report} style={{ scrollMarginTop: 12 }}>
            <ReportView runId={String(open.id)} session={null} embedded
              onBack={() => setOpen(null)}
              onEditLine={(text) => onEditLine?.(String(open.id), open.session_id ? String(open.session_id) : null, text)} />
          </div>
        )}
      </div>
    </main>
  );
}
