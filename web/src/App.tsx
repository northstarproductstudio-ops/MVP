// Shell and routes. A chat runs Import → Map → Plan (planning happens inside Ask); Data and
// Data mapping are workspace pages; the report viewer is a full page opened from a report card.
import { useCallback, useEffect, useRef, useState } from "react";
import { Copy, LogIn, Trash2 } from "lucide-react";
import { api, type BrowseFilters, type Json } from "./api";
import { getToken, signIn, signOut, supabase, usesDevToken } from "./auth";
import { dateLabel, type Stage } from "./components/common";
import { ChatList, useChatPanel } from "./components/ChatList";
import { Sidebar, TopBar, useTheme, type NavId } from "./components/Shell";
import { Banner, Button, Dialog, ErrorBlank, Loading } from "./components/ui";
import { AskScreen } from "./screens/AskScreen";
import { BrowseScreen } from "./screens/BrowseScreen";
import { CrosswalkScreen } from "./screens/CrosswalkScreen";
import { ExportsScreen } from "./screens/ExportsScreen";
import { ImportScreen } from "./screens/ImportScreen";
import { MappingScreen } from "./screens/MappingScreen";
import { PipelineScreen } from "./screens/PipelineScreen";
import { ReportView } from "./screens/ReportView";
import { ImportsScreen } from "./screens/ImportsScreen";
import { SavedDataScreen } from "./screens/SavedDataScreen";
import { SettingsScreen } from "./screens/SettingsScreen";

const WORKSPACE = (import.meta.env.VITE_WORKSPACE_NAME as string) || "Workspace";

type Route =
  | { page: "chat"; sid: string; stage: Stage; field?: string }
  | { page: "report"; sid: string; rid: string }
  | { page: "data"; tab: "import" | "mapping"; field?: string }
  | { page: "settings" }
  | { page: "pipeline" }
  // Phase 3 flat routes. Channel, city, period and sku live in the query string, never
  // in the path, so a filtered view is a link anyone can paste.
  | { page: "browse"; name: string; filters: BrowseFilters }
  | { page: "io"; tab: "imports" | "exports"; id?: string }
  | { page: "home" };

const DEFAULT_MODULE = "sales";
const FILTER_KEYS = ["channel", "city", "period", "sku", "q", "include_archived"] as const;

function readFilters(hash: string): BrowseFilters {
  const qpos = hash.indexOf("?");
  if (qpos < 0) return {};
  const p = new URLSearchParams(hash.slice(qpos + 1));
  const out: BrowseFilters = {};
  for (const k of FILTER_KEYS) {
    const v = p.get(k);
    if (v) (out as Record<string, unknown>)[k] = k === "include_archived" ? v === "true" : v;
  }
  return out;
}

function browseHash(name: string, f: BrowseFilters): string {
  const p = new URLSearchParams();
  for (const k of FILTER_KEYS) {
    const v = (f as Record<string, unknown>)[k];
    if (v !== undefined && v !== null && v !== "" && v !== false) p.set(k, String(v));
  }
  const q = p.toString();
  return `#/modules/${name}${q ? `?${q}` : ""}`;
}

function parse(): Route {
  const h = window.location.hash;
  let m = h.match(/^#\/s\/([0-9a-f-]+)\/report\/([0-9a-f-]+)/);
  if (m) return { page: "report", sid: m[1], rid: m[2] };
  m = h.match(/^#\/s\/([0-9a-f-]+)\/(import|map|ask)(?:\?field=([^&]+))?/);
  if (m) return { page: "chat", sid: m[1], stage: m[2] as Stage,
                  field: m[3] ? decodeURIComponent(m[3]) : undefined };
  // Import and the mapping review are one module with two tabs. The old paths still land.
  if (h.startsWith("#/crosswalk") || h.startsWith("#/data/mapping")) return { page: "data", tab: "mapping" };
  if (h.startsWith("#/saved") || h.startsWith("#/data")) return { page: "data", tab: "import" };
  if (h.startsWith("#/settings")) return { page: "settings" };
  if (h.startsWith("#/pipeline")) return { page: "pipeline" };
  m = h.match(/^#\/modules(?:\/([a-z_]+))?/);
  if (m) return { page: "browse", name: m[1] ?? DEFAULT_MODULE, filters: readFilters(h) };
  // Import and Export are one module with two tabs; the old paths stay so links keep working.
  m = h.match(/^#\/(imports|exports)(?:\/([0-9a-f-]+))?/);
  if (m) return { page: "io", tab: m[1] as "imports" | "exports", id: m[2] };
  return { page: "home" };
}

function useRoute(): [Route, (hash: string) => void] {
  const [r, setR] = useState<Route>(parse);
  useEffect(() => {
    const on = () => setR(parse());
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  return [r, (hash) => { window.location.hash = hash; }];
}

// Which chat was open last and the stage each chat was left on, so Chats and the app start
// return there rather than to the newest chat; the recent list opens a chat's conversation. Kept in
// this browser; storage may be off.
type Places = { last?: string; stage: Record<string, Stage> };
function readPlaces(): Places {
  try { return { stage: {}, ...JSON.parse(localStorage.getItem("chat-places") || "{}") }; } catch { return { stage: {} }; }
}
function writePlaces(p: Places) {
  try { localStorage.setItem("chat-places", JSON.stringify(p)); } catch { /* storage off */ }
}
const chatHash = (s: Json) => `#/s/${s.id}/${readPlaces().stage[s.id] ?? "ask"}`;
const lastChat = (list: Json[]) => list.find((s) => s.id === readPlaces().last) ?? list[0];

// Slate serves index.html with a one-year cache, so a tab (or a cached load) can keep running
// an old bundle after a deploy. Fetching the page with cache "reload" reads the live bundle name
// and refreshes the cached copy; a stale bundle reloads once at start, later it offers Reload.
function useNewBuild(): boolean {
  const [stale, setStale] = useState(false);
  useEffect(() => {
    const mine = document.querySelector<HTMLScriptElement>('script[type="module"][src*="/assets/"]')?.getAttribute("src");
    if (!mine) return; // dev server
    const check = (atStart: boolean) => fetch(location.pathname, { cache: "reload" }).then((r) => r.text()).then((html) => {
      const live = html.match(/\/assets\/index-[\w-]+\.js/)?.[0];
      if (!live || mine.endsWith(live)) return;
      let tried: string | null = null;
      try { tried = sessionStorage.getItem("reloaded-for"); sessionStorage.setItem("reloaded-for", live); } catch { /* storage off */ }
      if (atStart && tried !== live) location.reload();
      else setStale(true);
    }).catch(() => undefined);
    check(true);
    const t = setInterval(() => check(false), 5 * 60 * 1000);
    const onVis = () => { if (document.visibilityState === "visible") check(false); };
    document.addEventListener("visibilitychange", onVis);
    return () => { clearInterval(t); document.removeEventListener("visibilitychange", onVis); };
  }, []);
  return stale;
}

export default function App() {
  const [authed, setAuthed] = useState<boolean | null>(null);
  const theme = useTheme();
  useEffect(() => {
    getToken().then((t) => setAuthed(Boolean(t)));
    const sub = supabase?.auth.onAuthStateChange((_e, s) => setAuthed(Boolean(s) || usesDevToken));
    return () => sub?.data.subscription.unsubscribe();
  }, []);
  if (authed === null) return <div className="signin-page"><main className="signin"><Loading text="Checking your session." rows={2} /></main></div>;
  if (!authed) return <SignIn onDone={() => setAuthed(true)} />;
  return <Workspace theme={theme} />;
}

// S-01: idle, submitting (Cancel after 10 s), rejected, service unavailable.
function SignIn({ onDone }: { onDone: () => void }) {
  const [email, setEmail] = useState("");
  const [pw, setPw] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [slow, setSlow] = useState(false);
  const cancelled = useRef(false);
  const unavailable = !supabase && !usesDevToken;
  const ref = "AUTH-CONFIG";

  const submit = async () => {
    setErr(null);
    setBusy(true);
    setSlow(false);
    cancelled.current = false;
    const t = setTimeout(() => setSlow(true), 10000);
    try {
      await signIn(email, pw);
      if (!cancelled.current) onDone();
    } catch (x: any) {
      if (!cancelled.current) setErr(/invalid/i.test(x.message) ? `${email || "This account"} couldn't be signed in. Check the email and password, or ask your admin to add you to this workspace.` : x.message);
    } finally {
      clearTimeout(t);
      setBusy(false);
    }
  };

  return (
    <div className="signin-page">
      <main className="signin">
        <h1>Demand Planning</h1>
        <p className="muted" style={{ marginBottom: unavailable || err ? 8 : 16 }}>Plan monthly purchase orders for quick-commerce channels from your own sales exports.</p>
        {unavailable ? (
          <>
            <div role="alert" className="banner crit" style={{ flexDirection: "column" }}>
              <span>Sign-in is unavailable — this workspace is missing its connection settings. Send your admin reference {ref}.</span>
              <span className="row between" style={{ padding: "6px 8px", background: "var(--surface)", borderRadius: 4, width: "100%" }}>
                <code className="mono t-small">{ref}</code>
                <Button size="sm" icon={Copy} onClick={() => navigator.clipboard?.writeText(ref)}>Copy reference</Button>
              </span>
            </div>
            <Button variant="primary" size="lg" disabled reason="Sign-in can't start until an admin adds the connection settings." className="lg">Sign in with your work account</Button>
          </>
        ) : (
          <form className="stack g8" onSubmit={(e) => { e.preventDefault(); if (!busy) submit(); }}>
            {err && <Banner tone="crit" role="alert">{err}</Banner>}
            <label className="stack"><span className="t-small muted">Work email</span>
              <span className="field block"><input type="email" autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} required /></span></label>
            <label className="stack"><span className="t-small muted">Password</span>
              <span className="field block"><input type="password" autoComplete="current-password" value={pw} onChange={(e) => setPw(e.target.value)} required /></span></label>
            <Button type="submit" variant="primary" size="lg" icon={LogIn} busy={busy} className="lg">{busy ? "Signing in" : err ? "Sign in with another account" : "Sign in with your work account"}</Button>
            {busy && slow && (
              <span role="status" className="t-small muted" style={{ textAlign: "center" }}>
                Waiting for your account to confirm. <button type="button" className="linkbtn" onClick={() => { cancelled.current = true; setBusy(false); }}>Cancel</button>
              </span>
            )}
          </form>
        )}
      </main>
    </div>
  );
}

function Workspace({ theme: [theme, toggleTheme] }: { theme: ReturnType<typeof useTheme> }) {
  const [route, go] = useRoute();
  const [sessions, setSessions] = useState<Json[]>([]);
  const [session, setSession] = useState<Json | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [cwCount, setCwCount] = useState<number | null>(null);
  // What the one table component can be pointed at.
  const [modules, setModules] = useState<{ name: string; label: string }[]>([]);
  const [pending, setPending] = useState<string | null>(null);
  const [draft, setDraft] = useState<string | null>(null);
  const sid = route.page === "chat" || route.page === "report" ? route.sid : null;
  const stale = useNewBuild();
  const creating = useRef(false);
  const [delAsk, setDelAsk] = useState<Json | null>(null);
  const [delErr, setDelErr] = useState<string | null>(null);
  const [panelOpen, setPanelOpen] = useChatPanel();
  const [deleting, setDeleting] = useState(false);

  const loadSessions = useCallback(() => api.listSessions().then(setSessions), []);
  const loadCw = useCallback(() => api.crosswalk("review").then((c) => setCwCount((c.rows ?? []).length)).catch(() => setCwCount(null)), []);
  useEffect(() => {
    loadSessions().catch((e) => setError(e.message));
    loadCw();
    api.browseFamilies().then((r) => setModules(r.modules ?? [])).catch(() => setModules([]));
  }, [loadSessions, loadCw]);

  const newChat = async () => {
    if (creating.current) return; // one chat per press, even when pressed again while it is being made
    creating.current = true;
    try {
      const s = await api.createSession("Demand planning");
      await loadSessions();
      go(`#/s/${s.id}/ask`);
    } finally {
      creating.current = false;
    }
  };

  const deleteChat = async () => {
    if (!delAsk) return;
    setDeleting(true);
    setDelErr(null);
    try {
      await api.deleteSession(delAsk.id);
      const list: Json[] = await api.listSessions();
      setSessions(list);
      const p = readPlaces();
      delete p.stage[delAsk.id];
      writePlaces({ ...p, last: p.last === delAsk.id ? undefined : p.last });
      if (sid === delAsk.id) { const next = lastChat(list); go(next ? chatHash(next) : "#/"); }
      setDelAsk(null);
    } catch (e: any) {
      setDelErr(e.message);
    } finally {
      setDeleting(false);
    }
  };

  useEffect(() => {
    if (route.page !== "home") return;
    api.listSessions().then(async (list) => {
      const s = lastChat(list);
      if (s) go(chatHash(s));
      else await newChat();
    }).catch((e) => setError(e.message));
  }, [route.page]); // eslint-disable-line

  // remember where each chat was left
  useEffect(() => {
    if (route.page !== "chat") return;
    const p = readPlaces();
    writePlaces({ last: route.sid, stage: { ...p.stage, [route.sid]: route.stage } });
  }, [route.page === "chat" ? `${route.sid}/${route.stage}` : ""]); // eslint-disable-line

  const refresh = useCallback(async () => {
    if (sid) setSession(await api.session(sid));
  }, [sid]);
  useEffect(() => {
    setSession((s) => (s?.id === sid ? s : null));
    refresh().catch((e) => setError(e.message));
  }, [refresh, route.page === "chat" ? route.stage : route.page]); // eslint-disable-line
  // keep dataset statuses fresh while files are being stored
  useEffect(() => {
    if (!session?.datasets?.some((d: Json) => ["uploaded", "parsing", "mapped"].includes(d.status))) return;
    const t = setTimeout(() => refresh().catch(() => undefined), 2500);
    return () => clearTimeout(t);
  }, [session, refresh]);

  if (route.page === "report") {
    return <ReportView runId={route.rid} session={session} onBack={() => go(`#/s/${route.sid}/ask`)}
      onEditLine={(text) => { setDraft(text); go(`#/s/${route.sid}/ask`); }} />;
  }

  const active: NavId = route.page === "data" ? "saved"
    : route.page === "settings" ? "settings" : route.page === "pipeline" ? "pipeline"
    : route.page === "browse" ? "browse"
    : route.page === "io" ? "io" : "chats";
  const datasets: Json[] = session?.datasets ?? [];
  const here = route.page === "data" ? (route.tab === "import" ? "Import data" : "Import data · Data mapping")
    : route.page === "settings" ? "Settings" : route.page === "pipeline" ? "Pipeline"
    : route.page === "browse" ? `Modules · ${modules.find((m) => m.name === route.name)?.label ?? route.name}`
    : route.page === "io" ? (route.tab === "imports" ? "Import / Export · Import" : "Import / Export · Export")
    : session ? (session.title || "New chat") : "Chat";

  let body;
  if (error) body = <div className="content"><div className="inner"><div className="card"><ErrorBlank text={`This page didn’t load. ${error}`} onAction={() => location.reload()} /></div></div></div>;
  else if (route.page === "data") {
    const tabs = (
      <div className="tabs" role="tablist" aria-label="Import and mapping">
        {([["import", "Import"], ["mapping", "Data mapping"]] as const).map(([t, lbl]) => (
          <button key={t} type="button" role="tab" className="tab" aria-selected={t === route.tab}
            onClick={() => go(t === "import" ? "#/data" : "#/data/mapping")}>{lbl}</button>
        ))}
      </div>
    );
    body = route.tab === "import"
      ? <SavedDataScreen sessions={sessions} tabs={tabs} onOpen={(id, st) => go(`#/s/${id}/${st}`)}
          onRefresh={loadSessions}
          onPlan={(id) => { setPending("Create a demand plan for next month"); go(`#/s/${id}/ask`); }} />
      : <CrosswalkScreen onChanged={loadCw} tabs={tabs} sessions={sessions}
          onOpenField={(sid, key) => go(`#/s/${sid}/map?field=${encodeURIComponent(key)}`)} />;
  }
  else if (route.page === "settings") body = <SettingsScreen />;
  else if (route.page === "pipeline") body = <PipelineScreen />;
  else if (route.page === "browse") body = (
    <BrowseScreen name={route.name} options={modules} filters={route.filters}
      onFilters={(f) => go(browseHash(route.name, f))}
      onRelation={(n) => go(browseHash(n, route.filters))}
      onImport={(importId) => go(`#/imports/${importId}`)} />
  );
  else if (route.page === "io") {
    const tabs = (
      <div className="tabs" role="tablist" aria-label="Import and export history">
        {(["imports", "exports"] as const).map((t) => (
          <button key={t} type="button" role="tab" className="tab" aria-selected={t === route.tab}
            onClick={() => go(`#/${t}`)}>{t === "imports" ? "Import" : "Export"}</button>
        ))}
      </div>
    );
    body = route.tab === "imports"
      ? <ImportsScreen id={route.id} sessions={sessions} tabs={tabs}
          onOpen={(i) => go(i ? `#/imports/${i}` : "#/imports")} />
      : <ExportsScreen id={route.id} tabs={tabs} onOpen={(e) => go(e ? `#/exports/${e}` : "#/exports")} />;
  }
  else if (route.page !== "chat" || !session) body = <div className="content"><div className="inner"><div className="card"><Loading text="Restoring this chat: messages, cards and where you were." /></div></div></div>;
  else {
    const stage = route.stage;
    body = (
      <>
        {stage === "import" && <ImportScreen sessionId={session.id} datasets={datasets} sessions={sessions} onRefresh={refresh}
          onContinue={() => go(`#/s/${sid}/map`)} onUseSaved={(id) => go(`#/s/${id}/map`)} />}
        {stage === "map" && <MappingScreen datasets={datasets} onCrosswalk={() => go("#/data/mapping")}
          onImport={() => go(`#/s/${sid}/import`)} onSavedData={() => go("#/data")} onRefresh={refresh} focusField={route.field}
          onSaved={async () => { await refresh(); loadCw(); go(`#/s/${sid}/ask`); }} />}
        {stage === "ask" && <AskScreen session={session} crosswalkCount={cwCount} pendingQuestion={pending} draft={draft}
          onConsumed={() => { setPending(null); setDraft(null); }} onOpenReport={(rid) => go(`#/s/${sid}/report/${rid}`)}
          onGoImport={() => go(`#/s/${sid}/import`)} onGoMap={() => go(`#/s/${sid}/map`)} onGoCrosswalk={() => go("#/data/mapping")} onTitle={loadSessions} />}
      </>
    );
  }

  return (
    <div className="app">
      <Sidebar active={active} workspace={WORKSPACE} crosswalkCount={cwCount}
        onNav={(n) => {
          if (n === "saved") go("#/data");
          else if (n === "settings") go("#/settings");
          else if (n === "pipeline") go("#/pipeline");
          else if (n === "browse") go("#/modules");
          else if (n === "io") go("#/imports");
          else { const s = lastChat(sessions); go(s ? chatHash(s) : "#/"); }
        }}
        theme={theme} onTheme={toggleTheme}
        onSignOut={usesDevToken ? undefined : () => signOut().then(() => location.reload())} />
      {route.page === "chat" && (
        <ChatList sessions={sessions} currentSid={sid} open={panelOpen} onToggle={setPanelOpen}
          onOpen={(id: string) => go(`#/s/${id}/ask`)} onNew={newChat}
          onDelete={(c: Json) => { setDelErr(null); setDelAsk(c); }} />
      )}
      <div className="maincol">
        <TopBar workspace={WORKSPACE} here={here} />
        {stale && (
          <div style={{ padding: "12px var(--page-margin) 0" }}>
            <Banner tone="info" role="status">A newer version of this app is available.{" "}
              <button type="button" className="linkbtn" onClick={() => location.reload()}>Reload</button> to use it.</Banner>
          </div>
        )}
        {body}
      </div>
      {delAsk && (
        <Dialog title="Delete this chat?" onClose={() => setDelAsk(null)}
          footer={<><Button onClick={() => setDelAsk(null)}>Cancel</Button>
            <Button variant="danger" icon={Trash2} busy={deleting} onClick={deleteChat}>Delete chat</Button></>}>
          <p>“{delAsk.title || "Untitled chat"}”, started {dateLabel(delAsk.created_at)}, is deleted with its files, field mapping,
            plans and messages. This can’t be undone.</p>
          {delErr && <Banner tone="crit" role="alert">{delErr}</Banner>}
        </Dialog>
      )}
    </div>
  );
}
