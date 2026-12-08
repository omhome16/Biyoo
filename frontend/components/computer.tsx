"use client";

import { useEffect, useRef, useState } from "react";
import type RFB from "@novnc/novnc";
import { api, errorMessage, type Bot } from "./api";

type ScreenState = "connecting" | "connected" | "failed";
type Lease = { token: string; expires_in: number };
const apps = [
  { id: "browser", name: "Web Browser", icon: "▣" },
  { id: "files", name: "File Manager", icon: "▤" },
  { id: "terminal", name: "Terminal", icon: "〉_" },
] as const;

function Screen({ port, interactive }: { port: string; interactive: boolean }) {
  const screen = useRef<HTMLDivElement>(null);
  const client = useRef<RFB | null>(null);
  const canControl = useRef(interactive);
  const [state, setState] = useState<ScreenState>("connecting");
  const [attempt, retry] = useState(0);

  useEffect(() => {
    canControl.current = interactive;
    if (client.current) client.current.viewOnly = !interactive;
  }, [interactive]);

  useEffect(() => {
    let disposed = false;
    let connection: RFB | undefined;
    void import("@novnc/novnc").then(({ default: Vnc }) => {
      if (disposed || !screen.current) return;
      const address = new URL(window.location.href);
      address.protocol = address.protocol === "https:" ? "wss:" : "ws:";
      address.port = port;
      address.pathname = "/websockify";
      address.search = "";
      address.hash = "";
      connection = new Vnc(screen.current, address.toString(), { shared: true });
      connection.viewOnly = !canControl.current;
      connection.scaleViewport = true;
      client.current = connection;
      connection.addEventListener("connect", () => { if (!disposed) setState("connected"); });
      connection.addEventListener("disconnect", () => { if (!disposed) setState("failed"); });
      connection.addEventListener("securityfailure", () => { if (!disposed) setState("failed"); });
    }).catch(() => { if (!disposed) setState("failed"); });
    return () => {
      disposed = true;
      connection?.disconnect();
      client.current = null;
    };
  }, [port, attempt]);

  return <div className="desktop-screen" data-connection={state} data-mode={interactive ? "interactive" : "watching"}>
    <div className="vnc-canvas" ref={screen} role="region" aria-label="Live Linux desktop" />
    {state !== "connected" && <div className="screen-status" role="status">
      <span>{state === "connecting" ? "Connecting to the Linux desktop…" : "The desktop connection was interrupted."}</span>
      {state === "failed" && <button type="button" className="button" onClick={() => { setState("connecting"); retry(n => n + 1); }}>Reconnect</button>}
    </div>}
  </div>;
}

export function Computer({ bot, port, onClose }: { bot: Bot; port: string; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const owned = useRef<string | null>(null);
  const [lease, setLease] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [opened, setOpened] = useState("");
  const base = `/bots/${bot.id}/computer`;

  useEffect(() => {
    const element = dialog.current;
    if (element && !element.open) element.showModal();
    const handBack = () => {
      if (!owned.current) return;
      const token = owned.current;
      owned.current = null;
      void fetch(`/api/v1${base}/release`, { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ token }), keepalive: true }).catch(() => {});
    };
    window.addEventListener("pagehide", handBack);
    return () => {
      window.removeEventListener("pagehide", handBack);
      element?.close();
      handBack();
    };
  }, [base]);

  useEffect(() => {
    if (!lease) return;
    const interval = window.setInterval(() => {
      void api(`${base}/renew`, { token: lease }).catch(error => {
        if (owned.current !== lease) return;
        owned.current = null;
        setLease(null);
        setError(errorMessage(error));
      });
    }, 12_000);
    return () => window.clearInterval(interval);
  }, [base, lease]);

  async function take() {
    if (owned.current) return owned.current;
    const result = await api<Lease>(`${base}/takeover`, {});
    owned.current = result.token;
    setLease(result.token);
    return result.token;
  }

  async function release() {
    const token = owned.current;
    if (!token) return;
    setLease(null);
    try {
      await api(`${base}/release`, { token });
    } finally {
      owned.current = null;
    }
  }

  async function perform(action: () => Promise<unknown>) {
    setBusy(true);
    setError("");
    try { await action(); }
    catch (error) { setError(errorMessage(error)); }
    finally { setBusy(false); }
  }

  function close() {
    if (busy) return;
    if (!owned.current) { onClose(); return; }
    setBusy(true);
    void release().catch(() => {}).finally(onClose);
  }

  return <dialog className="computer-dialog" ref={dialog} aria-labelledby="computer-title"
    onCancel={event => { event.preventDefault(); close(); }}>
    <div className="computer-top">
      <div><div className="small-label">Shared Linux desktop</div><h2 id="computer-title">{bot.name}’s computer</h2></div>
      <button type="button" className="button close-button" aria-label="Close computer" onClick={close} disabled={busy}>×</button>
    </div>
    <div className="computer-tools">
      <div className="app-launchers" role="group" aria-label="Desktop apps">
        {apps.map(app => <button type="button" key={app.id} className="button" disabled={busy}
          onClick={() => void perform(async () => {
            const token = await take();
            await api(`${base}/apps/${app.id}`, { token });
            setOpened(app.name);
          })}><span aria-hidden="true">{app.icon}</span>{app.name}</button>)}
      </div>
      <button type="button" className="button primary" disabled={busy} onClick={() => void perform(lease ? release : take)}>
        {lease ? "Hand back control" : "Take control"}
      </button>
    </div>
    <Screen port={port} interactive={Boolean(lease)} />
    <div className="computer-footer" role="status">
      <span className={lease ? "control-badge human" : "control-badge"}>{lease ? "You have control" : "Watching"}</span>
      {error ? <span className="error-text">{error}</span> : <span>{lease ? (opened ? `${opened} opened on the shared desktop` : "Click or type on the Linux screen") : "Choose an app or take control to use the desktop."}</span>}
    </div>
  </dialog>;
}
