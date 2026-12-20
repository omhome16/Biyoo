"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { api, errorMessage, statusLabel, type Bot, type ModelOption, type SkillOption } from "./api";
import { BotSettings } from "./bot-settings";
import { Chat } from "./chat";
import { Computer } from "./computer";
import { Outputs } from "./outputs";
import { Welcome } from "./welcome";
import { WorkspaceDanger, type Removal } from "./workspace-danger";

export function Workspace({ desktopPort }: { desktopPort: string }) {
  const [bots, setBots] = useState<Bot[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [computer, setComputer] = useState(false);
  const [settings, setSettings] = useState(false);
  const [outputs, setOutputs] = useState(false);
  const [settingUp, setSettingUp] = useState(false);
  const [welcomeName, setWelcomeName] = useState("");
  const [removal, setRemoval] = useState<Removal | null>(null);
  const revision = useRef(0);
  const [models, setModels] = useState<ModelOption[]>([]);
  const [skills, setSkills] = useState<SkillOption[]>([]);
  const [error, setError] = useState("");
  const [rosterError, setRosterError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [loaded, setLoaded] = useState(false);

  useEffect(() => {
    let cancelled = false;
    let refreshing = false;
    async function refresh() {
      if (refreshing) return;
      refreshing = true;
      const startedAt = revision.current;
      try {
        const list = await api<Bot[]>("/bots");
        if (!cancelled && startedAt === revision.current) {
          setBots(list);
          setSelected(current => list.some(bot => bot.id === current) ? current : list[0]?.id ?? null);
          setRosterError("");
          setLoaded(true);
        }
      } catch (failure) {
        if (!cancelled && startedAt === revision.current) setRosterError(errorMessage(failure));
      } finally {
        refreshing = false;
      }
    }
    void refresh();
    void Promise.all([api<ModelOption[]>("/models"), api<SkillOption[]>("/skills")]).then(([availableModels, availableSkills]) => {
      if (!cancelled) { setModels(availableModels); setSkills(availableSkills); }
    }).catch(failure => { if (!cancelled) setError(errorMessage(failure)); });
    const poll = window.setInterval(refresh, 5000);
    return () => { cancelled = true; window.clearInterval(poll); };
  }, [attempt]);

  const onStatus = useCallback((id: string, status: string) => {
    setBots(list => list.map(bot => bot.id === id && bot.status !== status ? { ...bot, status } : bot));
  }, []);
  const main = bots.find(entry => entry.is_main);
  const bot = settingUp && !main ? undefined : bots.find(entry => entry.id === selected);

  function start(bot: Bot, name: string) {
    revision.current++;
    setBots(current => [bot, ...current.filter(item => item.id !== bot.id)]);
    setSelected(bot.id);
    setSettingUp(false);
    setWelcomeName(name);
  }

  function removed(ids: string[]) {
    revision.current++;
    setDrafts(current => Object.fromEntries(Object.entries(current).filter(([id]) => !ids.includes(id))));
    const remaining = bots.filter(entry => !ids.includes(entry.id));
    setBots(remaining);
    setSelected(current => remaining.some(entry => entry.id === current) ? current : remaining[0]?.id ?? null);
    setSettingUp(removal?.kind === "reset");
    setWelcomeName("");
    setRemoval(null);
    setSettings(false);
    setComputer(false);
    setOutputs(false);
  }

  return <main className="workspace">
    <aside className="roster" aria-label="Bot roster">
      <a className="brand" href="/" aria-label="Biyoo workspace"><span className="brand-mark" aria-hidden="true" /><span>Biyoo</span></a>
      <div className="roster-title"><h2>Bots</h2></div>
      {!main && bots.length > 0 && <button type="button" className="button add-bot" onClick={() => setSettingUp(true)}>Set up Biyoo</button>}
      {!loaded && !rosterError && <p className="roster-note">Loading bots…</p>}
      {loaded && rosterError && <p role="alert">Roster out of date. {rosterError}</p>}
      {error && <p className="error-text" role="alert">{error}</p>}
      <ul className="bot-list">
        {bots.map(entry => <li key={entry.id}><button className="bot-option" type="button" aria-pressed={entry.id === bot?.id}
          onClick={() => { setSelected(entry.id); setSettingUp(false); }}>
          <span className="bot-letter" aria-hidden="true">{[...entry.name][0]?.toUpperCase()}</span>
          <span className="bot-description"><b>{entry.name}</b>{drafts[entry.id] && <small>Draft</small>}<small><span className="status-dot" data-status={entry.status} />
            {entry.is_main ? "Main bot · " : entry.owner_id ? "Specialist · " : ""}{statusLabel(entry.status)}</small></span>
        </button></li>)}
      </ul>
      <button type="button" className="button add-bot reset-workspace" onClick={() => setRemoval({ kind: "reset" })}>Reset workspace</button>
    </aside>

    {bot ? <Chat key={bot.id} bot={bot}
      prompt={drafts[bot.id] ?? ""}
      setPrompt={(value, expected) => setDrafts(current =>
        expected !== undefined && current[bot.id] !== expected ? current : { ...current, [bot.id]: value })}
      skills={bot.team_role === "assistant" ? skills : []} onStatus={onStatus} welcomeName={welcomeName}
      onComputer={() => setComputer(true)} onSettings={() => setSettings(true)} onOutputs={() => setOutputs(true)}
      onDelete={() => setRemoval({ kind: "bot", bot })} onSelectBot={id => {
        if (bots.some(entry => entry.id === id)) setSelected(id);
        else void api<Bot[]>("/bots").then(list => {
          setBots(list);
          if (list.some(entry => entry.id === id)) setSelected(id);
        }).catch(failure => setError(errorMessage(failure)));
      }} />
      : loaded ? <Welcome models={models} onStart={start} />
      : <section className="chat no-bot"><div>{rosterError ? <>
          <h1>Can’t load your bots</h1><p role="alert">{rosterError}</p>
          <button className="button" onClick={() => { setRosterError(""); setError(""); setAttempt(n => n + 1); }}>Try again</button>
        </> : <p role="status">Opening workspace…</p>}</div></section>}

    <aside className="computer-pane" aria-label="Computer workspace">
      <h2>Computer</h2>
      <div className="computer-illustration" aria-hidden="true" />
      <p>Watch the shared Linux desktop or take control to open its apps.</p>
      <button type="button" className="button primary" disabled={!bot} onClick={() => setComputer(true)}>Open Computer</button>
    </aside>
    {computer && bot && <Computer key={bot.id} bot={bot} port={desktopPort} onClose={() => setComputer(false)} />}
    {settings && bot && <BotSettings key={bot.id} bot={bot} models={models} skills={bot.team_role === "assistant" ? skills : []}
      onClose={() => setSettings(false)} onBot={updated => setBots(list => list.map(item => item.id === updated.id ? updated : item))} />}
    {outputs && bot && <Outputs key={bot.id} bot={bot} onClose={() => setOutputs(false)} />}
    {removal && <WorkspaceDanger removal={removal} onClose={() => setRemoval(null)} onRemoved={removed} />}
  </main>;
}
