"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { api, errorMessage, type Bot } from "./api";

export type Removal = { kind: "reset" } | { kind: "bot"; bot: Bot };

export function WorkspaceDanger({ removal, onClose, onRemoved }: {
  removal: Removal; onClose: () => void; onRemoved: (ids: string[]) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [confirmation, setConfirmation] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const target = removal.kind === "bot" ? removal.bot : null;
  const team = target && target.team_role !== "assistant";
  const action = !target ? "Reset workspace" : team ? "Delete team" : "Delete bot";

  useEffect(() => { dialog.current?.showModal(); }, []);

  async function remove(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || (!target && confirmation !== "RESET")) return;
    setBusy(true);
    setError("");
    try {
      const result = target
        ? await api<{ deleted_bot_ids: string[] }>(`/bots/${target.id}`, undefined, "DELETE")
        : await api<{ deleted_bot_ids: string[] }>("/workspace/reset", { confirmation });
      onRemoved(result.deleted_bot_ids);
    } catch (failure) {
      setError(errorMessage(failure));
      setBusy(false);
    }
  }

  return <dialog ref={dialog} className="bot-settings delete-chat-dialog" aria-labelledby="workspace-danger-title"
    onClose={onClose} onCancel={event => { if (busy) event.preventDefault(); }}>
    <header><h2 id="workspace-danger-title">{action}?</h2></header>
    {target ? <>
      <p>{team ? <>This permanently deletes the coordinator, researcher, and writer on <strong>{target.name}’s team</strong>.</>
        : <>This permanently deletes <strong>{target.name}</strong>{target.is_main ? " and all the specialists it created" : ""}.</>}</p>
      <p>Their chats, pending approvals, routines, memory, and saved outputs are removed. General shared files stay available.</p>
    </> : <>
      <p>This permanently deletes every bot, chat, pending approval, routine, memory, download, and file in the shared workspace.</p>
      <p>Biyoo will return to the welcome screen. Model connections and the desktop browser profile stay available.</p>
    </>}
    {error && <p className="error-text" role="alert">{error}</p>}
    <form className="settings-form" onSubmit={remove}>
      {!target && <label>Type RESET to confirm
        <input value={confirmation} onChange={event => setConfirmation(event.target.value)} disabled={busy}
          spellCheck={false} autoComplete="off" />
      </label>}
      <div className="actions">
        <button type="button" className="button" disabled={busy} autoFocus onClick={() => dialog.current?.close()}>Cancel</button>
        <button type="submit" className="button danger" disabled={busy || (!target && confirmation !== "RESET")}>
          {busy ? "Working…" : action}
        </button>
      </div>
    </form>
  </dialog>;
}
