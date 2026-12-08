"use client";

import { useId } from "react";
import type { ModelOption } from "./api";

export function ModelFields({ models, provider, model, onProvider, onModel }: {
  models: ModelOption[]; provider: string; model: string;
  onProvider: (provider: string) => void; onModel: (model: string) => void;
}) {
  const id = useId();
  return <>
    <label htmlFor={id}>Model provider</label>
    <select id={id} value={provider} onChange={event => onProvider(event.target.value)}>
      {models.map(option => <option key={option.id} value={option.id} disabled={!option.configured && option.id !== provider}>
        {option.label}{!option.configured ? " · API key needed" : ""}
      </option>)}
    </select>
    {provider !== "demo" && <>
      <label htmlFor={id + "-name"}>Model name</label>
      <input id={id + "-name"} value={model} onChange={event => onModel(event.target.value)}
        placeholder={models.find(option => option.id === provider)?.model || "Enter the provider’s model ID"}
        maxLength={160} />
    </>}
  </>;
}
