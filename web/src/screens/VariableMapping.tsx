// Variable mapping for the workspace, across every imported file at once.
//
// An import belongs to the company, not to a chat, so this reads /imports rather than one
// chat's datasets. Every field the agent read is listed here — the ones it placed and the
// ones it could not — because the question this page answers is "is my data understood
// yet", and that is only answerable over the whole import, not one file at a time.
//
// A field left without a variable blocks the save: its rows never reach a plan, and the
// agent never invents a value. Save and continue stores every file's mapping and opens a
// new chat, which is the point of importing in the first place.
import { Fragment, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { ArrowRight, PencilLine } from "lucide-react";
import { api, type Json } from "../api";
import { fmt } from "../components/common";
import { Banner, Button, ErrorBlank, Loading, NoResults, SearchField } from "../components/ui";
import { MapRow, type Row } from "./MappingScreen";

const MAPPABLE = ["parsed", "mapped", "ready"];
const PENDING = ["uploaded", "parsing"];

export function VariableMapping({ onContinue, onRefresh, tabs }: {
  onContinue: (sessionId: string) => void;
  onRefresh?: () => void;
  tabs?: ReactNode;
}) {
  const [files, setFiles] = useState<Json[] | null>(null);
  const [notes, setNotes] = useState<Json[]>([]);
  const [rows, setRows] = useState<Row[] | null>(null);
  const [vars, setVars] = useState<Json[]>([]);
  const [cats, setCats] = useState<string[]>([]);
  const [sel, setSel] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loadErr, setLoadErr] = useState<string | null>(null);
  const [jump, setJump] = useState<string | null>(null);
  const tick = useRef(0);

  const load = () => {
    setLoadErr(null);
    (async () => {
      const [all, bulk] = await Promise.all([api.listImports(), api.mappingFields()]);
      setFiles(all as Json[]);
      const m = bulk as Json;
      setVars(m.variables ?? []);
      setCats(m.categories ?? []);
      const out: Row[] = [];
      // What the reader had to say about each file: corrections it made, things it could
      // not decide. Losing these meant a file could be quietly misread and nobody saw it.
      setNotes(((m.files ?? []) as Json[])
        .map((d) => ({ did: d.id, file: d.file_name,
                       warnings: d.proposal?.warnings ?? [],
                       question: d.proposal?.ask_user ? d.proposal?.question : null }))
        .filter((n) => (n.warnings as string[]).length || n.question));
      for (const d of (m.files ?? []) as Json[]) {
        (d.proposal?.fields ?? []).forEach((f: Json, j: number) => {
          out.push({
            ...f, did: d.id, file: d.file_name, n: j + 1,
            key: `${d.id}|${f.sheet}|${f.source_field}`, orig: { ...f },
          });
        });
      }
      // Keep edits in progress: a background refresh must not wipe what is being typed.
      setRows((cur) => (cur ? out.map((r) => cur.find((c) => c.key === r.key) ?? r) : out));
    })().catch((e) => setLoadErr(e.message));
  };
  useEffect(load, []); // eslint-disable-line

  // Files are read in the background. While any is still being read, keep looking: the
  // fields of a file that finishes appear without the page being reloaded by hand.
  useEffect(() => {
    if (!files?.some((d) => PENDING.includes(d.status))) return;
    const t = setTimeout(() => { tick.current += 1; load(); }, 2500);
    return () => clearTimeout(t);
  }, [files]); // eslint-disable-line

  useEffect(() => {
    if (!jump) return;
    const tr = document.querySelector<HTMLElement>(`tr[data-key="${CSS.escape(jump)}"]`);
    if (!tr) return;
    tr.scrollIntoView({ block: "center", behavior: "smooth" });
    tr.querySelector<HTMLInputElement>("input")?.focus({ preventScroll: true });
    setJump(null);
  }, [jump, rows, q]);

  const varInfo = useMemo(() => Object.fromEntries(vars.map((v) => [v.name, v])), [vars]);
  const live = (r: Row) => r.state !== "not_stored" && r.variable;

  // Two fields in one sheet claiming the same tier-1 variable: one of them is wrong, and
  // only the person who knows the file can say which.
  const conflicts = useMemo(() => {
    const by = new Map<string, Row[]>();
    (rows ?? []).forEach((r) => {
      if (live(r) && varInfo[r.variable]?.tier === 1) {
        const k = `${r.did}|${r.sheet}|${r.variable}`;
        by.set(k, [...(by.get(k) ?? []), r]);
      }
    });
    const out = new Map<string, Row[]>();
    by.forEach((list) => { if (list.length > 1) list.forEach((r) => out.set(r.key, list.filter((x) => x.key !== r.key))); });
    return out;
  }, [rows, varInfo]);

  const stateOf = (r: Row) => (conflicts.has(r.key) ? "conflict" : r.state);
  const update = (key: string, patch: Json) => {
    setDirty(true);
    setRows((rs) => (rs ?? []).map((r) => (r.key === key ? { ...r, ...patch } : r)));
  };

  if (loadErr) {
    return <main className="content"><div className="inner" style={{ gap: 14 }}>{tabs}<section className="card">
      <ErrorBlank text={`The mapping didn’t load. Your files and any saved mapping are safe. ${loadErr}`}
        onAction={load} details={loadErr} />
    </section></div></main>;
  }
  if (!rows || !files) return <main className="content"><div className="inner" style={{ gap: 14 }}>{tabs}<section className="card"><Loading text="Reading what each file contains." rows={6} /></section></div></main>;

  const reading = files.filter((d) => PENDING.includes(d.status));
  if (!rows.length) {
    return <main className="content"><div className="inner" style={{ gap: 14 }}>{tabs}<section className="card">
      <div className="card-head"><span className="stack" style={{ gap: 2 }}>
        <h2>Variable mapping</h2>
        <span className="t-caption muted">Every field from every imported file, and what it is stored as.</span>
      </span></div>
      <div className="blank">
        <span>{reading.length
          ? `Reading ${reading.length} file${reading.length > 1 ? "s" : ""}. Their fields appear here as each one finishes.`
          : "Nothing imported yet. Add files on the Import tab and their fields appear here."}</span>
      </div>
    </section></div></main>;
  }

  const needs = rows.filter((r) => stateOf(r) === "needs_decision");
  const issues = rows.filter((r) => ["needs_decision", "conflict"].includes(stateOf(r)));
  const confirmed = rows.filter((r) => ["confirmed", "recognised"].includes(stateOf(r))).length;
  const proposed = rows.filter((r) => ["proposed", "new_category"].includes(stateOf(r))).length;
  const custom = rows.filter((r) => stateOf(r) === "custom").length;
  const ignored = rows.filter((r) => stateOf(r) === "not_stored").length;
  const nConf = new Set(rows.filter((r) => conflicts.has(r.key)).map((r) => `${r.did}|${r.sheet}|${r.variable}`)).size;

  const shown = rows.filter((r) => !q || `${r.source_field} ${r.variable ?? ""} ${r.file}`.toLowerCase().includes(q.toLowerCase()));
  const byFile: [string, Row[]][] = [];
  shown.forEach((r) => {
    const last = byFile[byFile.length - 1];
    if (last && last[0] === r.did) last[1].push(r);
    else byFile.push([r.did, [r]]);
  });

  // Walk the fields that need typing in, one per press, wrapping at the end.
  const goToIssue = () => {
    if (!issues.length) return;
    setQ("");
    const at = issues.findIndex((r) => r.key === sel);
    const next = at >= 0 ? issues[(at + 1) % issues.length] : issues[0];
    setSel(next.key);
    setJump(next.key);
  };

  const kept = (r: Json) => (!r.variable || r.state === "not_stored" ? "-"
    : `${r.state === "custom" ? "custom" : "confirmed"}:${r.variable}:${r.category ?? ""}:${r.new_variable ? JSON.stringify(r.new_variable) : ""}`);

  const saveAndContinue = async () => {
    setSaving(true);
    setError(null);
    try {
      for (const d of readyFiles) {
        const mine = rows.filter((r) => r.did === d.id);
        if (!mine.length) continue;
        // A stored file left exactly as it was keeps its rows; saving again re-stores them.
        if (["ready", "mapped"].includes(d.status) && mine.every((r) => kept(r) === kept(r.orig))) continue;
        await api.saveMapping(d.id, mine.map((r) => ({
          sheet: r.sheet, source_field: r.source_field,
          variable: r.state === "not_stored" ? null : r.variable,
          category: r.category ?? varInfo[r.variable]?.category ?? null,
          state: r.state, new_variable: r.new_variable ?? null,
        })));
      }
      setDirty(false);
      const s: Json = await api.createSession("Demand planning");
      onRefresh?.();
      onContinue(s.id);
    } catch (e: any) {
      setError(e.message);
    } finally {
      setSaving(false);
    }
  };

  // A file saves on its own. One unresolved field used to hold back every other file,
  // which meant a freshly imported file could not be stored while an old one still had
  // a column nobody had decided on.
  const unresolved = new Set(issues.map((r) => r.did));
  const readyFiles = files.filter((d) => MAPPABLE.includes(d.status) && d.has_proposal
    && !unresolved.has(d.id) && rows.some((r) => r.did === d.id));
  const waiting = new Set(issues.map((r) => r.did)).size;
  const block = readyFiles.length ? "" : "Fill in at least one file's fields to continue.";
  const note = waiting
    ? `${waiting} file${waiting > 1 ? "s" : ""} still need a field filled in; ${readyFiles.length} ready to save.`
    : "";

  return (
    <>
    <main className="content"><div className="inner" style={{ gap: 14 }}>
      {tabs}
      <section className="card">
      <div className="card-head">
        <span className="stack" style={{ gap: 2 }}>
          <h2>Variable mapping</h2>
          <span className="t-caption muted">
            Every field from every imported file, and what it is stored as. Fields the agent
            could not place need you to name the variable — it never invents one.
          </span>
        </span>
        <span className="row">
          <Button disabled={!proposed}
            reason="Nothing is waiting to be confirmed."
            onClick={() => setRows((rs) => { setDirty(true); return (rs ?? []).map((r) =>
              ["proposed", "new_category"].includes(stateOf(r)) ? { ...r, state: "confirmed" } : r); })}>
            Confirm all proposed{proposed ? ` (${proposed})` : ""}
          </Button>
          <Button disabled={!needs.length}
            reason="No field is waiting on a decision."
            onClick={() => setRows((rs) => { setDirty(true); return (rs ?? []).map((r) =>
              stateOf(r) === "needs_decision" ? { ...r, state: "not_stored", variable: null } : r); })}>
            Ignore all undecided{needs.length ? ` (${needs.length})` : ""}
          </Button>
          <Button icon={PencilLine} disabled={!issues.length}
            reason="Every field has a variable."
            onClick={goToIssue}>
            {issues.length ? `${issues.length} to fill in` : "Nothing to fill in"}
          </Button>
          <SearchField value={q} onChange={setQ} placeholder="Find a field" width={190} />
        </span>
      </div>

      <div className="row wrap muted" style={{ gap: 12, padding: "0 16px 10px" }}>
        <span>{needs.length} need a decision · {nConf} conflict · {proposed} proposed · {confirmed} confirmed · {custom} custom · {ignored} ignored</span>
        {dirty && <span className="t-small">Unsaved changes</span>}
      </div>

      {notes.length > 0 && (
        <div className="stack g8" style={{ padding: "0 16px 10px" }}>
          {notes.map((n) => (
            <Banner key={String(n.did)} tone="warn">
              <div className="stack" style={{ gap: 2 }}>
                <span className="strong">{String(n.file)}</span>
                {n.question ? <span>{String(n.question)}</span> : null}
                {((n.warnings ?? []) as string[]).map((w) => <span key={w} className="t-small">{w}</span>)}
              </div>
            </Banner>
          ))}
        </div>
      )}

      {reading.length > 0 && (
        <div style={{ padding: "0 16px 10px" }}>
          <Banner tone="info" role="status">
            Still reading {reading.map((d) => d.file_name).join(", ")}. Their fields appear here as each one finishes.
          </Banner>
        </div>
      )}
      {error && <div style={{ padding: "0 16px 10px" }}><Banner tone="crit" role="alert">{error}</Banner></div>}

      {!shown.length ? (
        <NoResults count={`0 of ${rows.length} fields`} text="No field names match." action="Clear search" onAction={() => setQ("")} />
      ) : (
        <div className="tblwrap">
          <table className="tbl top dense">
            <thead><tr>
              <th style={{ width: 130 }}>Source field</th><th>Sample values</th><th style={{ width: 180 }}>Mapped variable</th>
              <th style={{ width: 64 }}>Type</th><th className="ctr" style={{ width: 150 }}>State</th><th style={{ width: 200 }}>Actions</th>
            </tr></thead>
            <tbody>
              {byFile.map(([did, list]) => (
                <Fragment key={did}>
                  <tr>
                    <td colSpan={6} className="strong" style={{ background: "var(--soft)" }}>
                      {list[0].file}
                      <span className="t-caption muted" style={{ fontWeight: 400 }}>
                        {" · "}{list.length} field{list.length > 1 ? "s" : ""}
                        {` · ${fmt(files.find((d) => d.id === did)?.rows_read ?? 0)} rows`}
                      </span>
                    </td>
                  </tr>
                  {list.map((r) => (
                    <MapRow key={r.key} r={r} state={stateOf(r)} others={conflicts.get(r.key) ?? []}
                      selected={sel === r.key} onSelect={() => setSel(r.key)} update={update} varInfo={varInfo} />
                  ))}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <div className="card-foot line">
        <span>Showing {shown.length} of {rows.length} fields across {byFile.length || 0} file{byFile.length === 1 ? "" : "s"} · ignored fields stay listed</span>
        <span className="muted">Every field keeps its own variable; ignored fields stay listed so nothing disappears.</span>
      </div>

      <datalist id="vars">{vars.map((v) => <option key={v.name} value={v.name}>{v.category}</option>)}</datalist>
      <datalist id="cats">{cats.map((c) => <option key={c} value={c} />)}</datalist>
      </section>
    </div></main>
    <footer className="footbar end">
      {(block || note) && <button type="button" id="vm-reason" className="linkbtn" onClick={goToIssue}
        >{block || note}</button>}
      <Button variant="primary" iconRight={ArrowRight} busy={saving} disabled={Boolean(block)}
        reason={block} describedBy={block || note ? "vm-reason" : undefined} onClick={saveAndContinue}>
        {readyFiles.length && waiting ? `Save ${readyFiles.length} file${readyFiles.length > 1 ? "s" : ""} and continue` : "Save and continue"}
      </Button>
    </footer>
    </>
  );
}
