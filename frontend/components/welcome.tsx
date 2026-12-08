"use client";

import { useState, type FormEvent } from "react";
import { api, errorMessage, type Bot, type ModelOption } from "./api";
import { ModelFields } from "./model-fields";

export function Welcome({ models, onStart }: { models: ModelOption[]; onStart: (bot: Bot, name: string) => void }) {
  const [name, setName] = useState("");
  const [focus, setFocus] = useState("");
  const [provider, setProvider] = useState("local");
  const [model, setModel] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function start(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || !name.trim()) return;
    setBusy(true);
    setError("");
    try {
      const bot = await api<Bot>("/workspace/start", {
        display_name: name, focus, model_provider: provider, ...(model.trim() && { model_name: model.trim() }),
      });
      onStart(bot, name.trim());
    } catch (failure) {
      setError(errorMessage(failure));
      setBusy(false);
    }
  }

  return <section className="chat no-bot" aria-labelledby="welcome-title"><div className="welcome">
    <span className="brand-mark" aria-hidden="true" />
    <h1 id="welcome-title">Hi, I’m Biyoo.</h1>
    <p>Tell me a little about yourself. You can give me a job directly, and I’ll bring in a specialist when it helps.</p>
    <form className="settings-form" onSubmit={start}>
      <label>What should I call you?<input value={name} onChange={event => setName(event.target.value)} maxLength={80} required /></label>
      <label>What would you like help with? <span className="settings-hint">Optional</span>
        <textarea value={focus} onChange={event => setFocus(event.target.value)} rows={3} maxLength={1500} />
      </label>
      <details className="welcome-model"><summary>Choose a model</summary>
        <ModelFields models={models} provider={provider} model={model} onProvider={value => { setProvider(value); setModel(""); }} onModel={setModel} />
      </details>
      {error && <p className="error-text" role="alert">{error}</p>}
      <button className="button primary" type="submit" disabled={busy || !name.trim()}>{busy ? "Starting…" : "Start chatting"}</button>
    </form>
  </div></section>;
}
