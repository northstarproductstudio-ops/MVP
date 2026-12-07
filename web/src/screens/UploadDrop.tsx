// The dropzone on the Import Data screen. Imports go to the workspace, not to a chat:
// data belongs to the company, and starting a conversation is a separate act.
import { useEffect, useRef, useState } from "react";
import { FileUp } from "lucide-react";
import { api, type Json } from "../api";
import { bytes } from "../components/common";
import { Banner, StateChip } from "../components/ui";

const ALLOWED = [".csv", ".xlsx", ".xlsm", ".xls"];

const PENDING = ["uploaded", "parsing"];

export function UploadDrop({ onImported, onProcessed }: {
  onImported: () => void;
  // Called once every file in this upload has been read. Mapping is the next thing the
  // person has to do, so the screen goes there rather than leaving them on the dropzone.
  onProcessed?: () => void;
}) {
  const [over, setOver] = useState(false);
  const [busy, setBusy] = useState(false);
  const [reading, setReading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<Json[]>([]);
  const input = useRef<HTMLInputElement>(null);
  const alive = useRef(true);
  // Set on mount as well as cleared on unmount: a remount reuses the ref, and leaving it
  // false stops the watch below before its first look.
  useEffect(() => {
    alive.current = true;
    return () => { alive.current = false; };
  }, []);

  // Reading happens in the worker, so there is nothing to await: ask until the files are
  // no longer pending. Gives up quietly after about two minutes and leaves the person here.
  const watch = async (ids: string[]) => {
    setReading(true);
    for (let i = 0; i < 48 && alive.current; i++) {
      await new Promise((r) => setTimeout(r, 2500));
      if (!alive.current) return;
      const all: Json[] = await api.listImports().catch(() => []);
      const mine = all.filter((d) => ids.includes(d.id));
      if (mine.length === ids.length && mine.every((d) => !PENDING.includes(d.status))) {
        if (!alive.current) return;
        setReading(false);
        onImported();
        onProcessed?.();
        return;
      }
    }
    if (alive.current) setReading(false);
  };

  const send = (files: File[]) => {
    const ok = files.filter((f) => ALLOWED.some((e) => f.name.toLowerCase().endsWith(e)));
    if (!ok.length) {
      setError("Only CSV and XLSX files are supported.");
      return;
    }
    setBusy(true);
    setError(null);
    api.uploadToWorkspace(ok)
      .then((r: Json) => {
        const files: Json[] = r.files ?? [];
        setDone(files);
        onImported();
        if (!onProcessed) return;
        // A file whose bytes are already in the workspace is handed back as a duplicate:
        // no second import, nothing to wait for. It is still imported, and its fields
        // still need mapping, so re-adding it goes to the mapping page like any other.
        const fresh = files.filter((f) => f.status === "uploaded" && f.import_id).map((f) => f.import_id as string);
        const known = files.some((f) => ["uploaded", "duplicate"].includes(f.status) && f.import_id);
        if (fresh.length) void watch(fresh);
        else if (known) onProcessed();
      })
      .catch((e) => setError(e.message))
      .finally(() => setBusy(false));
  };

  return (
    <section className="card">
      <div className="card-head">
        <span className="stack" style={{ gap: 2 }}>
          <h2>Import files</h2>
          <span className="t-caption muted">
            Platform sales exports from Blinkit, Zepto or BigBasket, plus any inventory, purchase-order
            or market files. Each file is read, then you map its fields.
          </span>
        </span>
      </div>

      <div style={{ padding: "0 16px 16px" }}>
        <div className={`dropzone ${over ? "over" : ""}`}
          onDragOver={(e) => { e.preventDefault(); setOver(true); }}
          onDragLeave={() => setOver(false)}
          onDrop={(e) => { e.preventDefault(); setOver(false); send([...e.dataTransfer.files]); }}>
          <FileUp size={20} aria-hidden="true" />
          <span className="t-body-lg">
            Drop files here, or{" "}
            <button type="button" className="linkbtn" disabled={busy} onClick={() => input.current?.click()}>
              choose files
            </button>
          </span>
          <span className="t-caption muted">CSV or XLSX · imported into the workspace, available in every chat</span>
          <input ref={input} type="file" hidden multiple accept={ALLOWED.join(",")}
            onChange={(e) => { send([...(e.target.files ?? [])]); e.target.value = ""; }} />
        </div>

        {busy && <Banner tone="info" role="status">Uploading the files…</Banner>}
        {reading && (
          <Banner tone="info" role="status">
            Reading the files. Variable mapping opens as soon as they are read.
          </Banner>
        )}
        {error && <Banner tone="crit" role="alert">{error}</Banner>}
        {done.length > 0 && (
          <div className="tblwrap" style={{ marginTop: 12 }}>
            <table className="tbl">
              <thead><tr><th>File</th><th className="ctr">Status</th><th className="num">Size</th><th>Note</th></tr></thead>
              <tbody>
                {done.map((f, i) => (
                  <tr key={`${f.file_name}-${i}`}>
                    <td className="strong">{f.file_name}</td>
                    <td className="ctr">
                      <StateChip tone={f.status === "uploaded" ? "good" : f.status === "duplicate" ? "neutral" : "crit"}>
                        {f.status === "uploaded" ? "Reading" : f.status === "duplicate" ? "Already imported" : "Refused"}
                      </StateChip>
                    </td>
                    <td className="num">{f.size ? bytes(f.size) : "—"}</td>
                    <td className="muted">{f.error ?? "Map its fields once it is read."}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </section>
  );
}
