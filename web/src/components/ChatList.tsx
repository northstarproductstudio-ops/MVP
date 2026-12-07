// The chat history panel: a second column inside the Chats module, between the nav and the
// conversation. Maximised by default; minimised it keeps only the new-chat button and a
// way back, so the conversation gets the width.
//
// Flat on purpose — no grouping, no sections. A chat is named after the question that
// opened it (api/services/ask_agent.chat_title), so the list reads as what was asked.
import { useEffect, useState } from "react";
import { PanelLeftClose, PanelLeftOpen, Plus, Trash2 } from "lucide-react";
import type { Json } from "../api";
import { IconButton } from "./ui";

const KEY = "chat-panel";

const when = (iso: string) => {
  const d = new Date(iso);
  const today = d.toDateString() === new Date().toDateString();
  return today ? d.toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit" })
    : d.toLocaleDateString("en-IN", { day: "numeric", month: "short" });
};

export function useChatPanel(): [boolean, (open: boolean) => void] {
  const [open, setOpen] = useState<boolean>(() => {
    try { return localStorage.getItem(KEY) !== "min"; } catch { return true; }  // maximised by default
  });
  useEffect(() => {
    try { localStorage.setItem(KEY, open ? "max" : "min"); } catch { /* storage off */ }
  }, [open]);
  return [open, setOpen];
}

export function ChatList({ sessions, currentSid, open, onToggle, onOpen, onNew, onDelete }: {
  sessions: Json[];
  currentSid: string | null;
  open: boolean;
  onToggle: (open: boolean) => void;
  onOpen: (sid: string) => void;
  onNew: () => void;
  onDelete: (s: Json) => void;
}) {
  return (
    <aside className={`chatpanel ${open ? "" : "min"}`} aria-label="Chat history">
      <div className="chatpanel-head">
        {open && <span className="caption">Chats</span>}
        <span className="row" style={{ gap: 2 }}>
          <IconButton icon={Plus} label="New chat" size="sm" onClick={onNew} />
          <IconButton icon={open ? PanelLeftClose : PanelLeftOpen} size="sm"
            label={open ? "Minimise chat history" : "Maximise chat history"}
            onClick={() => onToggle(!open)} />
        </span>
      </div>
      {open && (
        <div className="chatpanel-list">
          {sessions.length === 0 && <p className="t-caption muted" style={{ padding: "8px 10px" }}>No chats yet.</p>}
          {sessions.map((s) => (
            <div key={s.id} className={`chatrow ${s.id === currentSid ? "active" : ""}`}>
              <a href={`#/s/${s.id}/ask`} className="chatrow-open"
                aria-current={s.id === currentSid ? "page" : undefined}
                onClick={(e) => { e.preventDefault(); onOpen(s.id); }}>
                <span className="title">{s.title || "New chat"}</span>
                <span className="when">{when(s.created_at)}</span>
              </a>
              <IconButton icon={Trash2} size="sm" label={`Delete ${s.title || "New chat"}`}
                onClick={() => onDelete(s)} />
            </div>
          ))}
        </div>
      )}
    </aside>
  );
}
