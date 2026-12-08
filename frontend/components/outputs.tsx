"use client";

import { useEffect, useRef, useState } from "react";
import { api, errorMessage, type Bot } from "./api";

type Artifact = { id: string; filename: string; path: string; author: string; size_bytes: number };

export function Outputs({ bot, onClose }: { bot: Bot; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [files, setFiles] = useState<Artifact[] | null>(null);
  const [error, setError] = useState("");
  const path = `/bots/${bot.id}/artifacts`;
  useEffect(() => {
    dialog.current?.showModal();
    let open = true;
    api<Artifact[]>(path).then(items => { if (open) setFiles(items); })
      .catch(failure => { if (open) setError(errorMessage(failure)); });
    return () => { open = false; };
  }, [path]);

  return <dialog ref={dialog} className="bot-settings" aria-labelledby="outputs-title" onClose={onClose}>
    <header><h2 id="outputs-title">Outputs</h2>
      <button type="button" className="button" onClick={() => dialog.current?.close()} aria-label="Close outputs">×</button></header>
    {error ? <p className="error-text" role="alert">{error}</p> : files === null
      ? <p className="settings-hint" role="status">Loading files…</p>
      : files.length === 0 ? <p className="settings-hint">No saved outputs yet.</p>
      : <ul className="settings-list">{files.map(file => <li key={file.id}>
        <div><strong>{file.filename}</strong><p>{file.author} · {file.size_bytes.toLocaleString()} bytes</p>
          <p className="output-path"><code>{file.path}</code></p></div>
        <a className="button" href={`/api/v1${path}/${file.id}`} download={file.filename}>Download</a>
      </li>)}</ul>}
  </dialog>;
}
