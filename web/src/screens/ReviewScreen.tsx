// Phase 3: four queues, one component. The list, the filter, the bulk select and the count
// behave identically; only the resolve action differs, and the screen says which row each
// queue writes so nobody has to guess what confirming does.
import { useEffect, useState } from "react";
import { Check } from "lucide-react";
import { api, type Json } from "../api";
import { dateLabel } from "../components/common";
import { Banner, Button, Empty, ErrorBlank, Loading, NoResults, SearchField } from "../components/ui";

// What each queue asks for, and what it writes when answered.
const ASKS: Record<string, { label: string; placeholder: string; writes: string }> = {
  unmatched_items: { label: "SKU code", placeholder: "SKU1", writes: "a listing" },
  unresolved_stores: { label: "City code", placeholder: "bangalore", writes: "the store's city" },
  unresolved_cities: { label: "City code", placeholder: "bangalore", writes: "a city alias" },
  unmapped_routes: { label: "Destination facility id", placeholder: "uuid", writes: "a supply route" },
};

const title = (s: string) => s.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());
const DATE = /_at$|_seen$/;

export function ReviewScreen({ queue, onQueue }: { queue: string; onQueue: (q: string) => void }) {
  const [counts, setCounts] = useState<Json[] | null>(null);
  const [page, setPage] = useState<Json | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [q, setQ] = useState("");
  const [sel, setSel] = useState<Set<string>>(new Set());
  const [answer, setAnswer] = useState("");

  const load = () => {
    setError(null);
    api.reviewCounts().then((c) => setCounts(c.queues)).catch((e) => setError(e.message));
    api.reviewQueue(queue, { q }).then((p) => { setPage(p); setSel(new Set()); })
      .catch((e) => setError(e.message));
  };
  useEffect(load, [queue, q]); // eslint-disable-line

  const rows: Json[] = page?.rows ?? [];
  const columns: string[] = (page?.columns ?? []).filter((c: string) => c !== "id");
  const ask = ASKS[queue] ?? ASKS.unmatched_items;

  const resolve = () => {
    if (!sel.size || !answer.trim()) return;
    setBusy(true);
    setError(null);
    const body = [...sel].map((id) => {
      const row = rows.find((r) => String(r.id) === id) ?? {};
      return { id, value: answer.trim(), extra: { raw_value: row.raw_value, from_facility_id: row.facility_id } };
    });
    api.resolveReview(queue, body)
      .then((r: Json) => { setNote(`Resolved ${r.resolved} row${r.resolved === 1 ? "" : "s"}.`); setAnswer(""); load(); })
      .catch((e) => setError(e.message))
      .finally(() => setBusy(false));
  };

  const toggle = (id: string) => {
    const next = new Set(sel);
    if (next.has(id)) next.delete(id); else next.add(id);
    setSel(next);
  };

  return (
    <main className="content">
      <div className="inner">
        <div className="pagehead">
          <div className="stack">
            <h1>Review</h1>
            <p className="muted">
              Rows that cannot be planned until someone says what they are. Nothing here was dropped on
              import — each row kept its place and is waiting on an answer.
            </p>
          </div>
        </div>

        <div className="tabs" role="tablist" aria-label="Review queues">
          {(counts ?? []).map((c) => (
            <button key={c.queue} type="button" role="tab" className="tab" aria-selected={c.queue === queue}
              onClick={() => onQueue(c.queue)}>
              {c.title} {c.count ? <span className="count">{c.count}</span> : null}
            </button>
          ))}
        </div>

        <section className="card">
          <div className="card-head">
            <SearchField value={q} onChange={setQ} placeholder="Search this queue" width={240} />
            <span className="row" style={{ gap: 8 }}>
              <label className="field" style={{ width: 220 }}>
                <span className="sr-only">{ask.label}</span>
                <input value={answer} placeholder={ask.placeholder} onChange={(e) => setAnswer(e.target.value)} />
              </label>
              <Button variant="primary" icon={Check} busy={busy} disabled={!sel.size || !answer.trim()}
                reason={!sel.size ? "Select at least one row." : "Enter a value to apply."}
                onClick={resolve}>
                Resolve {sel.size || ""} — writes {ask.writes}
              </Button>
            </span>
          </div>

          {note ? <Banner tone="info" role="status">{note}</Banner> : null}
          {error ? <ErrorBlank text={`The queue didn’t load. Nothing was changed. ${error}`} onAction={load} />
            : !page || !counts ? <Loading text="Loading the queue." />
            : !rows.length && !page.total ? <Empty text="Nothing is waiting in this queue." />
            : !rows.length ? <NoResults count={`0 of ${page.total} rows`} text="No rows match this search."
                action="Clear search" onAction={() => setQ("")} />
            : (
              <>
                <div className="tblwrap">
                  <table className="tbl">
                    <thead>
                      <tr>
                        <th style={{ width: 36 }}>
                          <input type="checkbox" aria-label="Select all"
                            checked={sel.size === rows.length && rows.length > 0}
                            onChange={(e) => setSel(e.target.checked ? new Set(rows.map((r) => String(r.id))) : new Set())} />
                        </th>
                        {columns.map((c) => <th key={c}>{title(c)}</th>)}
                      </tr>
                    </thead>
                    <tbody>
                      {rows.map((r) => (
                        <tr key={String(r.id)} className={sel.has(String(r.id)) ? "sel" : undefined}>
                          <td>
                            <input type="checkbox" aria-label={`Select ${r.id}`}
                              checked={sel.has(String(r.id))} onChange={() => toggle(String(r.id))} />
                          </td>
                          {columns.map((c) => (
                            <td key={c}>
                              {r[c] === null || r[c] === undefined || r[c] === "" ? <span className="muted">—</span>
                                : DATE.test(c) ? dateLabel(String(r[c]))
                                : typeof r[c] === "object" ? <span className="muted">{JSON.stringify(r[c]).slice(0, 60)}</span>
                                : String(r[c])}
                            </td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <div className="card-foot line">
                  <span>Showing {rows.length} of {page.total} rows</span>
                  <span className="muted">Resolving writes {ask.writes}. It never deletes the row.</span>
                </div>
              </>
            )}
        </section>
      </div>
    </main>
  );
}
