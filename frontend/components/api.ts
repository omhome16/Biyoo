export type Bot = {
  id: string; name: string; role: string; status: string; model_provider: string; model_name: string;
  team_role: "assistant" | "coordinator" | "researcher" | "writer";
  is_main: boolean; owner_id: string | null;
};
export type ModelOption = { id: string; label: string; model: string; configured: boolean };
export type SkillOption = { id: string; label: string };

export async function api<T>(path: string, body?: object, method = body === undefined ? "GET" : "POST"): Promise<T> {
  const response = await fetch(`/api/v1${path}`, {
    method, cache: "no-store", ...(body === undefined ? {} : {
      headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    }),
  });
  const result = await response.json();
  if (!response.ok) {
    const detail = result.detail;
    throw new Error(typeof detail === "string" ? detail : detail?.message ?? `The request failed (${response.status}).`);
  }
  return result as T;
}

export const errorMessage = (error: unknown) => error instanceof Error ? error.message : "The request failed.";

export function statusLabel(status: string) {
  const labels: Record<string, string> = {
    IDLE: "Ready", THINKING: "Thinking", WORKING: "Working", WAITING_APPROVAL: "Waiting for approval",
    WAITING_HANDOFF: "Waiting for specialist", BLOCKED: "Waiting for handback", ERROR: "Needs attention",
  };
  return labels[status] ?? status;
}
