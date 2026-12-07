// Fields the import agent could not map to a variable, across every chat's datasets.
//
// A field left on needs_decision blocks that file's mapping from being saved, which means
// the data never reaches a plan. This lists them so the gap is visible before anyone opens
// a chat, and each one links straight to that field in the Map screen rather than leaving
// you to find it.
import { useEffect, useState } from "react";
import { ArrowRight } from "lucide-react";
import { api, type Json } from "../api";
import { Button, ErrorBlank, Loading, StateChip } from "../components/ui";

const MAPPABLE = ["parsed", "mapped", "ready"];

type Missing = {
  key: string;            // the row key MappingScreen uses: importId|sheet|source_field
  sessionId: string;
  sessionTitle: string;
  fileName: string;
  sheet: string;
  sourceField: string;
  inferredType?: string;
  samples: string[];
};

export function MissingVariables({ sessions, onOpenField }: {
  sessions: Json[];
  onOpenField: (sessionId: string, key: string) => void;
}) {
  const [rows, setRows] = useState<Missing[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = () => {
    setError(null);
    (async () => {
      const out: Missing[] = [];
      for (const s of sessions) {
        const full: Json = await api.session(s.id);
        for (const d of (full.datasets ?? []).filter((x: Json) => MAPPABLE.includes(x.status))) {
          // A file still being read has no proposal yet; skip it rather than fail the list.
          const m = await api.mapping(d.id).catch(() => null) as Json | null;
          for (const f of m?.proposal?.fields ?? []) {
            if (f.state !== "needs_decision") continue;
            out.push({
              key: `${d.id}|${f.sheet}|${f.source_field}`,
              sessionId: s.id, sessionTitle: s.title || "Untitled chat",
              fileName: d.file_name, sheet: f.sheet, sourceField: f.source_field,
              inferredType: f.inferred_type, samples: (f.sample_values ?? []).slice(0, 3).map(String),
            });
          }
        }
      }
      setRows(out);
    })().catch((e) => setError(e.message));
  };
  useEffect(load, [sessions.map((s) => s.id).join()]); // eslint-disable-line

  if (error) {
    return <section className="card">
      <ErrorBlank text={`The mapping review didn’t load. Nothing was changed. ${error}`} onAction={load} />
    </section>;
  }
  if (!rows) return <section className="card"><Loading text="Checking what the agent could not map." rows={2} /></section>;

  return (
    <section className="card">
      <div className="card-head">
        <span className="stack" style={{ gap: 2 }}>
          <h2>Missing variable mapping</h2>
          <span className="t-caption muted">
            {rows.length
              ? "These fields have no variable, so their file cannot be saved and its rows never reach a plan."
              : "Every field the agent read is mapped to a variable."}
          </span>
        </span>
        {rows.length ? <StateChip tone="warn">{rows.length} to decide</StateChip> : <StateChip tone="good">All mapped</StateChip>}
      </div>
      {rows.length ? (
        <>
          <div className="tblwrap">
            <table className="tbl">
              <thead><tr><th>Field</th><th>File</th><th>Sheet</th><th>Type</th><th>Sample values</th><th>Chat</th><th /></tr></thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.key}>
                    <td className="strong">{r.sourceField}</td>
                    <td>{r.fileName}</td>
                    <td className="muted">{r.sheet}</td>
                    <td className="muted">{r.inferredType || "Text"}</td>
                    <td className="muted">{r.samples.join(" · ") || "—"}</td>
                    <td className="muted">{r.sessionTitle}</td>
                    <td>
                      <Button size="sm" iconRight={ArrowRight} onClick={() => onOpenField(r.sessionId, r.key)}>
                        Show field
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="card-foot line">
            <span>Showing {rows.length} of {rows.length} rows</span>
            <span className="muted">Show field opens that row in Map with the cursor in its variable box.</span>
          </div>
        </>
      ) : null}
    </section>
  );
}
