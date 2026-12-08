"use client";

import { useEffect, useRef, useState } from "react";
import { api, errorMessage } from "./api";

type WorkItem = {
  id: string; task: string; state: "QUEUED" | "WORKING" | "COMPLETED" | "FAILED";
  specialist_name: string; specialist_id: string; summary: string | null;
  approval_id: string | null; filename: string | null; artifact_id: string | null;
};

const labels = { QUEUED: "Queued", WORKING: "In progress", COMPLETED: "Finished", FAILED: "Needs attention" };

export function TeamWork({ botId, title, onClose, onReview, onSelectBot }: {
  botId: string; title: string; onClose: () => void; onReview: (approvalId: string) => void; onSelectBot: (botId: string) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [items, setItems] = useState<WorkItem[] | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    dialog.current?.showModal();
    let open = true;
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      try {
        const rows = await api<WorkItem[]>(`/teams/${botId}/work`);
        if (open) { setItems(rows); setError(""); }
      } catch (failure) {
        if (open) setError(errorMessage(failure));
      }
      if (open) timer = setTimeout(refresh, 3500);
    }
    void refresh();
    return () => { open = false; clearTimeout(timer); };
  }, [botId]);

  return <dialog ref={dialog} className="bot-settings" aria-labelledby="team-work-title" onClose={onClose}>
    <header>
      <h2 id="team-work-title">{title}</h2>
      <button type="button" className="button" onClick={() => dialog.current?.close()} aria-label="Close assignments">×</button>
    </header>
    {error && <p className="error-text" role="alert">{error}</p>}
    {items === null && !error && <p className="settings-hint" role="status">Loading assignments…</p>}
    {items?.length === 0 && <p className="settings-hint">Assignments will appear here when this bot hands off work.</p>}
    <ul className="team-work-list">{items?.map(item => <li key={item.id} className="handoff-card">
      <div className="settings-heading">
        <strong>{item.specialist_name}</strong>
        <span className="control-badge">{item.approval_id ? "Waiting for approval" : labels[item.state]}</span>
      </div>
      <p>{item.task}</p>
      {item.summary && <p>{item.summary}</p>}
      <div className="actions">
        {item.approval_id && <button type="button" className="button primary" onClick={() => {
          dialog.current?.close();
          onReview(item.approval_id!);
        }}>Review in chat</button>}
        {item.artifact_id && item.filename && <a className="button"
          href={`/api/v1/bots/${botId}/artifacts/${item.artifact_id}`} download={item.filename}>{item.filename}</a>}
        <button type="button" className="button" onClick={() => {
          dialog.current?.close();
          onSelectBot(item.specialist_id);
        }}>Open specialist</button>
      </div>
    </li>)}</ul>
  </dialog>;
}
