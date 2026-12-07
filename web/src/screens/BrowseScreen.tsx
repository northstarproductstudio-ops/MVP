// Phase 3: one table over the planning modules. The family and relation decide what is
// fetched; everything else — filters, paging, archive, edit — behaves identically, because
// the server returns the same shape for all three.
//
// Nothing here computes a planning figure (invariant 1). Cells render the value the API
// returned; no rounding, scaling or converting happens in this file.
import { useEffect, useState } from "react";
import { Archive, Pencil, Plus } from "lucide-react";
import { api, type BrowseFilters, type Json } from "../api";
import { dateLabel } from "../components/common";
import {
  Banner, Button, Dialog, Empty, ErrorBlank, IconButton, Loading, NoResults, SearchField, StateChip,
} from "../components/ui";

const PAGE = 100;
const HIDE = new Set(["id"]);              // the handle, not something to read
const DATE = /_at$|_date$|^valid_|_seen$/;

const title = (s: string) => s.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());

function Cell({ column, value, onImport }: { column: string; value: unknown; onImport?: (id: string) => void }) {
  if (value === null || value === undefined || value === "") return <span className="muted">—</span>;
  if (column === "import_id") {
    return <button type="button" className="linkbtn" onClick={() => onImport?.(String(value))}>
      {String(value).slice(0, 8)}
    </button>;
  }
  if (typeof value === "boolean") return <StateChip tone={value ? "good" : "neutral"}>{value ? "Yes" : "No"}</StateChip>;
  if (column === "valid_to") return <StateChip tone="good">Open</StateChip>;
  if (DATE.test(column)) return <>{dateLabel(String(value))}</>;
  if (typeof value === "object") return <span className="muted">{JSON.stringify(value).slice(0, 60)}</span>;
  return <>{String(value)}</>;
}

export function BrowseScreen({ name, options, filters, onFilters, onRelation, onImport }: {
  name: string;
  options: { name: string; label: string }[];
  filters: BrowseFilters;
  onFilters: (f: BrowseFilters) => void;
  onRelation: (name: string) => void;
  onImport: (importId: string) => void;
}) {
  const [page, setPage] = useState<Json | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [edit, setEdit] = useState<Json | null>(null);
  const [offset, setOffset] = useState(0);
  const label = options.find((o) => o.name === name)?.label ?? title(name);
  const allowed: string[] = page?.filters ?? [];
  const rowLabel: string = page?.row_label ?? label;

  const load = () => {
    setError(null);
    api.browse("modules", name, { ...filters, limit: PAGE, offset })
      .then(setPage)
      .catch((e) => setError(e.message));
  };
  useEffect(() => { setOffset(0); }, [name]);
  useEffect(load, [name, JSON.stringify(filters), offset]); // eslint-disable-line

  const act = (run: Promise<unknown>) => {
    setBusy(true);
    run.then(load).catch((e) => setError(e.message)).finally(() => setBusy(false));
  };

  const columns: string[] = (page?.columns ?? []).filter((c: string) => !HIDE.has(c));
  const rows: Json[] = page?.rows ?? [];
  const total: number = page?.total ?? 0;

  return (
    <main className="content">
      <div className="inner">
        <div className="pagehead">
          <div className="stack">
            <h1>{label}</h1>
            <p className="muted">
              {page?.editable?.length
                ? "Create and edit here; archiving retires a row rather than deleting it."
                : "Rows as they were imported. Every row links to the import event that wrote it."}
            </p>
          </div>
          {page?.editable?.length
            ? <Button variant="primary" icon={Plus} onClick={() => setEdit({})}>New {rowLabel}</Button>
            : null}
        </div>

        <div className="tabs" role="tablist" aria-label="Planning modules">
          {options.map((o) => (
            <button key={o.name} type="button" role="tab" className="tab" aria-selected={o.name === name}
              onClick={() => onRelation(o.name)}>{o.label}</button>
          ))}
        </div>

        {name === "market" || name === "channel" ? <Readiness /> : null}

        <section className="card">
          <div className="card-head">
            <span className="row" style={{ flexWrap: "wrap", gap: 8 }}>
              <SearchField value={filters.q ?? ""} onChange={(q) => onFilters({ ...filters, q })}
                placeholder="Search this table" width={200} />
              {allowed.includes("channel") && (
                <SearchField value={filters.channel ?? ""} onChange={(channel) => onFilters({ ...filters, channel })}
                  placeholder="Channel" width={130} label="Channel" />
              )}
              {allowed.includes("city") && (
                <SearchField value={filters.city ?? ""} onChange={(city) => onFilters({ ...filters, city })}
                  placeholder="City" width={130} label="City" />
              )}
              {allowed.includes("period") && (
                <SearchField value={filters.period ?? ""} onChange={(period) => onFilters({ ...filters, period })}
                  placeholder="YYYY-MM" width={110} label="Period" />
              )}
              {allowed.includes("sku") && (
                <SearchField value={filters.sku ?? ""} onChange={(sku) => onFilters({ ...filters, sku })}
                  placeholder="SKU" width={120} label="SKU" />
              )}
            </span>
            <span className="row">
              <label className="row t-caption" style={{ gap: 6 }}>
                <input type="checkbox" checked={!!filters.include_archived}
                  onChange={(e) => onFilters({ ...filters, include_archived: e.target.checked })} />
                Show archived
              </label>
            </span>
          </div>

          {error ? <ErrorBlank text={`That table didn’t load. Nothing was changed. ${error}`} onAction={load} />
            : !page ? <Loading text={`Loading ${label}.`} />
            : !rows.length && !total ? <Empty text={`No rows in ${label} yet.`} />
            : !rows.length ? <NoResults count={`0 of ${total} rows`} text="No rows match these filters."
                action="Clear filters" onAction={() => onFilters({})} />
            : (
              <>
                <div className="tblwrap">
                  <table className="tbl">
                    <thead>
                      <tr>
                        {columns.map((c) => <th key={c}>{title(c)}</th>)}
                        {(page.archivable || page.editable?.length) ? <th>Actions</th> : null}
                      </tr>
                    </thead>
                    <tbody>
                      {rows.map((r) => (
                        <tr key={String(r.id)}>
                          {columns.map((c) => (
                            <td key={c} className={typeof r[c] === "number" ? "num" : undefined}>
                              <Cell column={c} value={r[c]} onImport={onImport} />
                            </td>
                          ))}
                          {(page.archivable || page.editable?.length) ? (
                            <td>
                              <span className="row" style={{ gap: 4 }}>
                                {page.editable?.length
                                  ? <IconButton icon={Pencil} label="Edit" size="sm" onClick={() => setEdit(r)} />
                                  : null}
                                {page.archivable
                                  ? <IconButton icon={Archive} label="Archive" size="sm" disabled={busy}
                                      onClick={() => act(api.archiveRow("modules", name, String(r.id)))} />
                                  : null}
                              </span>
                            </td>
                          ) : null}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <div className="card-foot line">
                  <span>Showing {offset + 1}–{offset + rows.length} of {total} rows</span>
                  <span className="row">
                    <Button size="sm" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>
                      Previous
                    </Button>
                    <Button size="sm" disabled={offset + rows.length >= total}
                      onClick={() => setOffset(offset + PAGE)}>Next</Button>
                  </span>
                </div>
              </>
            )}
        </section>

        {edit && page?.editable?.length ? (
          <MasterEditor name={name} label={rowLabel} columns={page.editable} row={edit} onClose={() => setEdit(null)}
            onSaved={() => { setEdit(null); load(); }} />
        ) : null}
      </div>
    </main>
  );
}

// Readiness is per channel per field, read from feed_capability — not per module. Each
// line names the channel, the field it does not send, and the signal that goes with it.
function Readiness() {
  const [channels, setChannels] = useState<Json[] | null>(null);
  const [open, setOpen] = useState(false);

  useEffect(() => { api.readiness().then((r) => setChannels(r.channels)).catch(() => setChannels([])); }, []);

  const gaps = (channels ?? []).flatMap((c) => c.gaps ?? []);
  if (!channels || !gaps.length) return null;

  return (
    <section className="card">
      <div className="card-head">
        <h2>Feed readiness</h2>
        <Button size="sm" onClick={() => setOpen(!open)}>
          {open ? "Hide" : `${gaps.length} gap${gaps.length === 1 ? "" : "s"}`}
        </Button>
      </div>
      {open ? (
        <div className="stack" style={{ gap: 6, padding: "0 16px 14px" }}>
          {channels.map((c) => (c.gaps ?? []).map((g: Json) => (
            <Banner key={`${c.channel}-${g.field}`} tone="warn">{g.statement}</Banner>
          )))}
        </div>
      ) : null}
    </section>
  );
}

function MasterEditor({ name, label, columns, row, onClose, onSaved }: {
  name: string; label: string; columns: string[]; row: Json; onClose: () => void; onSaved: () => void;
}) {
  const [values, setValues] = useState<Json>(() =>
    Object.fromEntries(columns.map((c) => [c, row[c] ?? ""])));
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const existing = !!row.id;

  const save = () => {
    setBusy(true);
    setError(null);
    const body = Object.fromEntries(Object.entries(values).filter(([, v]) => v !== ""));
    (existing ? api.editMaster(name, String(row.id), body) : api.createMaster(name, body))
      .then(onSaved)
      .catch((e) => { setError(e.message); setBusy(false); });
  };

  return (
    <Dialog title={`${existing ? "Edit" : "New"} ${label}`} onClose={onClose}
      footer={<><Button onClick={onClose}>Cancel</Button>
        <Button variant="primary" busy={busy} onClick={save}>{existing ? "Save" : "Create"}</Button></>}>
      <div className="stack" style={{ gap: 10 }}>
        {error ? <Banner tone="crit" role="alert">{error}</Banner> : null}
        {columns.map((c) => (
          <label key={c} className="stack" style={{ gap: 4 }}>
            <span className="t-caption">{title(c)}</span>
            <span className="field block">
              <input value={String(values[c] ?? "")}
                onChange={(e) => setValues({ ...values, [c]: e.target.value })} />
            </span>
          </label>
        ))}
        <p className="t-caption muted">
          Archiving is how a row is retired. There is no delete.
        </p>
      </div>
    </Dialog>
  );
}
