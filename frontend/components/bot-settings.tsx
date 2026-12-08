"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { api, errorMessage, type Bot, type ModelOption, type SkillOption } from "./api";
import { ModelFields } from "./model-fields";

type Routine = {
  id: string; name: string; prompt: string; skill: string | null; trigger: "cron" | "webhook";
  cron: string | null; timezone: string; next_at: string | null; enabled: boolean; pending?: number;
  webhook_secret?: string;
};
type Tag = { source_tag: string; count: number };

export function BotSettings({ bot, models, skills, onClose, onBot }: {
  bot: Bot; models: ModelOption[]; skills: SkillOption[]; onClose: () => void; onBot: (bot: Bot) => void;
}) {
  const modal = useRef<HTMLDialogElement>(null);
  const base = `/bots/${bot.id}`;
  const [routines, setRoutines] = useState<Routine[]>([]);
  const [tags, setTags] = useState<Tag[]>([]);
  const [provider, setProvider] = useState(bot.model_provider);
  const [model, setModel] = useState(bot.model_name);
  const [wholeTeam, setWholeTeam] = useState(bot.team_role === "coordinator");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [creating, setCreating] = useState(false);
  const [trigger, setTrigger] = useState<"cron" | "webhook">("cron");
  const [name, setName] = useState(bot.team_role === "assistant" ? "Daily workspace check-in" : "");
  const [prompt, setPrompt] = useState(bot.team_role === "assistant" ? "Check my workspace and save a short Markdown report." : "");
  const [skill, setSkill] = useState(bot.team_role === "assistant" ? "workspace-report" : "");
  const [cron, setCron] = useState("0 8 * * *");
  const [timezone, setTimezone] = useState(() => Intl.DateTimeFormat().resolvedOptions().timeZone);
  const [webhook, setWebhook] = useState<{ id: string; secret: string } | null>(null);
  const [confirmTag, setConfirmTag] = useState("");

  useEffect(() => { modal.current?.showModal(); }, []);
  useEffect(() => {
    let open = true;
    const load = async () => {
      try {
        const [list, memory] = await Promise.all([api<Routine[]>(base + "/routines"), api<Tag[]>(base + "/memory-tags")]);
        if (open) { setRoutines(list); setTags(memory); }
      } catch (failure) { if (open) setError(errorMessage(failure)); }
    };
    void load();
    const timer = window.setInterval(load, 4000);
    return () => { open = false; window.clearInterval(timer); };
  }, [base]);

  async function action(work: () => Promise<void>) {
    if (busy) return;
    setBusy(true); setError(""); setNotice("");
    try { await work(); } catch (failure) { setError(errorMessage(failure)); }
    finally { setBusy(false); }
  }

  function saveModel(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void action(async () => {
      const selection = { model_provider: provider, ...(model.trim() ? { model_name: model } : {}) };
      if (wholeTeam) {
        const members = await api<Bot[]>(`/teams/${bot.id}/model`, selection, "PATCH");
        members.forEach(onBot);
        setModel(members.find(member => member.id === bot.id)?.model_name ?? model);
        setNotice("Model updated for the entire team.");
      } else {
        const updated = await api<Bot>(base + "/model", selection, "PATCH");
        onBot(updated);
        setModel(updated.model_name);
        setNotice("Model updated.");
      }
    });
  }

  function addRoutine(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void action(async () => {
      const routine = await api<Routine>(base + "/routines", { name, prompt, trigger, skill: skill || null,
        ...(trigger === "cron" ? { cron, timezone } : {}) });
      setRoutines(current => [...current.filter(item => item.id !== routine.id), routine]);
      if (routine.webhook_secret) setWebhook({ id: routine.id, secret: routine.webhook_secret });
      setCreating(false);
      setNotice("Routine saved.");
    });
  }

  return <dialog ref={modal} className="bot-settings" aria-labelledby="bot-settings-title" onClose={onClose}>
    <header><h2 id="bot-settings-title">{bot.name} settings</h2>
      <button type="button" className="button" onClick={() => modal.current?.close()} aria-label="Close bot settings">×</button></header>
    {error && <p className="error-text" role="alert">{error}</p>}
    {notice && <p className="settings-notice" role="status">{notice}</p>}
    <section className="settings-section">
      <div className="settings-heading"><h3>Routines</h3>
        <button type="button" className="button" aria-expanded={creating} onClick={() => setCreating(!creating)}>{creating ? "Cancel" : "New routine"}</button></div>
      {creating && <form className="settings-form" onSubmit={addRoutine}>
        <label>Routine name<input value={name} onChange={event => setName(event.target.value)} required maxLength={100} /></label>
        {skills.length > 0 && <label>Skill<select value={skill} onChange={event => setSkill(event.target.value)}>
          <option value="">No playbook</option>{skills.map(option => <option key={option.id} value={option.id}>{option.label}</option>)}
        </select></label>}
        <label>Task<textarea value={prompt} onChange={event => setPrompt(event.target.value)} rows={3} maxLength={24000} required /></label>
        {skill === "github-issues" && <p className="settings-hint">Include the public repository, for example owner/repo.</p>}
        <label>Trigger<select value={trigger} onChange={event => setTrigger(event.target.value === "cron" ? "cron" : "webhook")}>
          <option value="cron">Schedule</option><option value="webhook">Signed webhook</option>
        </select></label>
        {trigger === "cron" && <div className="schedule-fields">
          <label>Cron schedule<input value={cron} onChange={event => setCron(event.target.value)} required /></label>
          <label>Time zone<input value={timezone} onChange={event => setTimezone(event.target.value)} required /></label>
          <p className="settings-hint"><code>0 8 * * *</code> runs every day at 8 a.m.</p>
        </div>}
        <button type="submit" className="button primary" disabled={busy}>Save routine</button>
      </form>}
      {webhook && <div className="settings-notice">
        <p>Save this signing secret now. It is displayed once.</p>
        <code>{`/api/v1/webhooks/${webhook.id}`}</code><br /><code>{webhook.secret}</code>
      </div>}
      {!creating && routines.length === 0 && <p className="settings-hint">Schedule a task to run while this tab is closed.</p>}
      <ul className="settings-list">{routines.map(routine => <li key={routine.id}>
        <div><strong>{routine.name}</strong><p>{!routine.enabled ? "Paused" : routine.next_at
          ? `Next run ${new Date(routine.next_at).toLocaleString(undefined, { timeZone: routine.timezone })} · ${routine.timezone}`
          : "Signed webhook"}{routine.pending ? ` · ${routine.pending} queued` : ""}</p></div>
        <div className="actions">
          <button type="button" className="button" disabled={busy || !routine.enabled} onClick={() => void action(async () => {
            await api(`${base}/routines/${routine.id}/run`, {});
            setNotice("Run queued. Its activity will appear in chat.");
          })}>Run now</button>
          <button type="button" className="button" disabled={busy} onClick={() => void action(async () => {
            const updated = await api<Routine>(`${base}/routines/${routine.id}`, { enabled: !routine.enabled }, "PATCH");
            setRoutines(current => current.map(item => item.id === updated.id ? updated : item));
          })}>{routine.enabled ? "Pause" : "Enable"}</button>
        </div>
      </li>)}</ul>
    </section>
    <section className="settings-section"><h3>Model</h3>
      <form className="settings-form" onSubmit={saveModel}>
        <ModelFields models={models} provider={provider} model={model} onProvider={value => { setProvider(value); setModel(""); }} onModel={setModel} />
        {bot.team_role === "coordinator" && <label className="inline-option">
          <input type="checkbox" checked={wholeTeam} onChange={event => setWholeTeam(event.target.checked)} />
          Apply to the coordinator, researcher, and writer
        </label>}
        <button type="submit" className="button" disabled={busy}>Save model</button>
      </form>
    </section>
    <section className="settings-section"><h3>Memory</h3>
      {tags.length === 0 && <p className="settings-hint">This bot has no saved memories.</p>}
      <ul className="settings-list">{tags.map(tag => <li key={tag.source_tag}>
        <div><strong>{tag.source_tag}</strong><p>{tag.count} saved {tag.count === 1 ? "memory" : "memories"}</p></div>
        <div className="actions">
          <button type="button" className="button" disabled={busy} onClick={() => {
            if (confirmTag !== tag.source_tag) { setConfirmTag(tag.source_tag); return; }
            void action(async () => {
              const result = await api<{ deleted: number }>(`${base}/memory-tags/${encodeURIComponent(tag.source_tag)}`, undefined, "DELETE");
              setTags(current => current.filter(item => item.source_tag !== tag.source_tag));
              setConfirmTag("");
              setNotice(`${result.deleted} memories deleted.`);
            });
          }}>{confirmTag === tag.source_tag ? "Confirm deletion" : "Delete memories"}</button>
          {confirmTag === tag.source_tag && <button type="button" className="button" onClick={() => setConfirmTag("")}>Cancel</button>}
        </div>
      </li>)}</ul>
    </section>
  </dialog>;
}
