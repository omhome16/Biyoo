"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import Markdown from "react-markdown";
import { api, errorMessage, statusLabel, type Bot, type SkillOption } from "./api";
import { TeamWork } from "./team-work";

type Values = Record<string, unknown>;
type TimelineItem =
  | { kind: "user" | "assistant" | "draft" | "error"; id: string; run: string; text: string; assignee?: "researcher" | "writer" }
  | { kind: "routine"; id: string; run: string; name: string; text: string }
  | { kind: "handoff"; id: string; run: string; name: string; status: string; task: string; summary?: string; specialist?: string }
  | { kind: "artifact"; id: string; run: string; filename: string; bytes: number }
  | { kind: "tool"; id: string; run: string; name: string; args: Values; result?: Values; status: string }
  | { kind: "approval"; id: string; run: string; name: string; args: Values; reason: string; editable: string[];
      decision?: string; specialist?: string; repeatAllowed?: boolean; repeated?: boolean };

type Payload = {
  bot_id: string; run_id: string; content?: string; draft_id?: string; status?: string;
  tool_name?: string; execution_id?: string; arguments?: Values; result?: Values;
  approval_id?: string; proposed_args?: Values; editable_fields?: string[]; reason?: string; decision?: string; error?: string;
  name?: string; artifact_id?: string; filename?: string; size_bytes?: number;
  handoff_id?: string; specialist_name?: string; specialist_bot_id?: string; summary?: string;
  repeat_allowed?: boolean; repeat_for_run?: boolean;
  assignee?: "researcher" | "writer";
};

const events = ["status_change", "user_message", "token", "assistant_message", "tool_start", "tool_end",
  "approval_required", "approval_resolved", "run_failed", "routine_started", "artifact",
  "handoff_assignment", "handoff_queued", "handoff_started", "handoff_finished", "chat_deleted"];
const demo = "Create a file called hello.txt and then run a mock external send tool.";
const teamDemo = "Ask the researcher to count workspace entries. Pass the research handoff to the writer and return a short Markdown report.";
const active = new Set(["THINKING", "WORKING", "WAITING_APPROVAL", "WAITING_HANDOFF", "BLOCKED"]);

function record(previous: TimelineItem[], id: string, kind: string, payload: Payload): TimelineItem[] {
  const run = payload.run_id;
  if (kind === "user_message") return [...previous, { kind: "user", id, run, text: payload.content ?? "", assignee: payload.assignee }];
  if (kind === "routine_started") return [...previous, { kind: "routine", id, run, name: payload.name ?? "Routine", text: payload.content ?? "" }];
  if (kind === "handoff_assignment") return [...previous,
    { kind: "routine", id, run, name: `Assignment from ${payload.name ?? "the coordinator"}`, text: payload.content ?? "" }];
  if (kind === "handoff_queued" && payload.handoff_id) return [...previous,
    { kind: "handoff", id: payload.handoff_id, run, name: payload.specialist_name ?? "Specialist",
      task: payload.content ?? "", status: "QUEUED" }];
  if (kind === "handoff_started" || kind === "handoff_finished") return previous.map(item =>
    item.kind === "handoff" && item.id === payload.handoff_id ? {
      ...item, status: payload.status ?? item.status, summary: payload.summary,
      specialist: payload.specialist_bot_id ?? item.specialist,
    } : item);
  if (kind === "artifact" && payload.artifact_id && payload.filename) return [...previous,
    { kind: "artifact", id: payload.artifact_id, run, filename: payload.filename, bytes: payload.size_bytes ?? 0 }];
  if (kind === "assistant_message" || kind === "run_failed") {
    const clean = previous.filter(item => item.kind !== "draft" || item.run !== run);
    return [...clean, { kind: kind === "assistant_message" ? "assistant" : "error", id, run, text: payload.content ?? payload.error ?? "Run failed." }];
  }
  if (kind === "token") {
    const old = previous.find(item => item.kind === "draft" && item.id === payload.draft_id);
    const clean = previous.filter(item => item.kind !== "draft" || item.run !== run);
    return [...clean, { kind: "draft", id: payload.draft_id ?? id, run, text: (old && "text" in old ? old.text : "") + (payload.content ?? "") }];
  }
  if (kind === "tool_start") {
    const clean = previous.filter(item => item.kind !== "draft" || item.run !== run);
    return [...clean, { kind: "tool", id: payload.execution_id ?? id, run, name: payload.tool_name ?? "Tool", args: payload.arguments ?? {}, status: "STARTED" }];
  }
  if (kind === "tool_end") return previous.map(item => item.kind === "tool" && item.id === payload.execution_id
    ? { ...item, status: payload.status ?? "COMPLETED", result: payload.result ?? {} } : item);
  if (kind === "approval_required") {
    const clean = previous.filter(item => item.kind !== "draft" || item.run !== run);
    return [...clean, { kind: "approval", id: payload.approval_id ?? id, run, name: payload.tool_name ?? "Tool",
      args: payload.proposed_args ?? {}, reason: payload.reason ?? "This action requires your approval.",
      editable: payload.editable_fields ?? [], specialist: payload.specialist_name, repeatAllowed: payload.repeat_allowed }];
  }
  if (kind === "approval_resolved") return previous.map(item => item.kind === "approval" && item.id === payload.approval_id
    ? { ...item, decision: payload.decision, repeated: payload.repeat_for_run } : item);
  return previous;
}

function ValueRows({ values }: { values: Values }) {
  return <dl className="value-rows">{Object.entries(values).map(([key, value]) => <div key={key}>
    <dt>{key}</dt><dd>{typeof value === "string" ? value : JSON.stringify(value)}</dd>
  </div>)}</dl>;
}

function Approval({ entry }: { entry: Extract<TimelineItem, { kind: "approval" }> }) {
  const [editing, setEditing] = useState(false);
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState("");
  const [repeat, setRepeat] = useState(false);
  const [error, setError] = useState("");
  const decision = entry.decision ?? saved;

  async function resolve(choice: "APPROVED" | "REJECTED") {
    setBusy(true);
    setError("");
    try {
      await api(`/approvals/${entry.id}/resolve`, { decision: choice,
        ...(choice === "APPROVED" && editing ? { modified_args: edits } : {}),
        ...(choice === "APPROVED" && repeat ? { repeat_for_run: true } : {}),
      });
      setSaved(choice);
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setBusy(false); }
  }

  return <section className="approval" id={`approval-${entry.id}`} tabIndex={-1} aria-label="Approval request">
    <div className="approval-heading"><h3>{entry.name.replaceAll("_", " ")}</h3>
      <span className="control-badge">{decision === "APPROVED" ? entry.repeated ? "Approved for this run" : "Approved" : decision === "REJECTED" ? "Rejected" : "Approval required"}</span></div>
    {entry.specialist && <p><strong>{entry.specialist}</strong></p>}
    <p>{entry.reason}</p>
    <ValueRows values={entry.args} />
    {!decision && <>
      {entry.repeatAllowed && <label className="inline-option approval-repeat">
        <input type="checkbox" checked={repeat} onChange={event => setRepeat(event.target.checked)} />
        <span>Allow repeat submissions for this run<small>The bot may submit different values through this exact field and button on this page.</small></span>
      </label>}
      {editing && <div className="approval-fields">{entry.editable.map(field => <label key={field}>
        {field}<textarea value={edits[field] ?? String(entry.args[field] ?? "")} rows={field === "body" ? 3 : 1}
          onChange={event => setEdits({ ...edits, [field]: event.target.value })} />
      </label>)}</div>}
      <div className="actions approval-actions">
        <button type="button" className="button primary" disabled={busy} onClick={() => void resolve("APPROVED")}>{editing ? "Approve with edits" : "Approve"}</button>
        {entry.editable.length > 0 && <button type="button" className="button" disabled={busy} onClick={() => { setEditing(!editing); setEdits({}); }}>{editing ? "Cancel edits" : "Edit"}</button>}
        <button type="button" className="button" disabled={busy} onClick={() => void resolve("REJECTED")}>Reject</button>
      </div>
    </>}
    {error && <p className="error-text" role="alert">{error}</p>}
  </section>;
}

function ToolResult({ entry }: { entry: Extract<TimelineItem, { kind: "tool" }> }) {
  const shell = entry.name === "exec_shell";
  const result = entry.result;
  const label = shell ? "Shell result" : entry.name.replaceAll("_", " ");
  const status = entry.status === "STARTED" ? "Running" : entry.status === "COMPLETED" ? "Finished" : entry.status === "UNKNOWN" ? "Outcome unknown" : "Failed";
  return <details className="tool-result" open={shell || undefined}>
    <summary><span>{label}</span><span className="tool-status">{status}</span></summary>
    <div className="tool-body">
      {shell ? <>
        <ValueRows values={{ command: entry.args.command ?? "", directory: entry.args.cwd ?? ".", ...(result?.exit_code !== undefined ? { exit_code: result.exit_code } : {}), ...(result?.timed_out ? { timeout: "Command timed out" } : {}) }} />
        {typeof result?.stdout === "string" && result.stdout && <><div className="small-label">Output</div><pre>{result.stdout}</pre></>}
        {typeof result?.stderr === "string" && result.stderr && <><div className="small-label">Errors</div><pre>{result.stderr}</pre></>}
        {result?.error !== undefined && <p>{JSON.stringify(result.error)}</p>}
      </> : <><ValueRows values={entry.args} />{result && <><div className="small-label">Result</div><ValueRows values={result} /></>}</>}
    </div>
  </details>;
}

export function Chat({ prompt, setPrompt, bot, skills, welcomeName, onStatus, onComputer, onSettings, onOutputs, onSelectBot, onDelete }: {
  prompt: string; setPrompt: (value: string, expected?: string) => void;
  bot: Bot; skills: SkillOption[]; onStatus: (id: string, status: string) => void; onComputer: () => void;
  welcomeName: string; onSettings: () => void; onOutputs: () => void; onSelectBot: (id: string) => void; onDelete: () => void;
}) {
  const [timeline, setTimeline] = useState<TimelineItem[]>([]);
  const [stream, setStream] = useState("Connecting");
  const [attempt, setAttempt] = useState(0);
  const [skill, setSkill] = useState("");
  const [assignee, setAssignee] = useState<"" | "researcher" | "writer">("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const [workOpen, setWorkOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState("");
  const [notice, setNotice] = useState("");
  const deleteDialog = useRef<HTMLDialogElement>(null);
  const menu = useRef<HTMLDetailsElement>(null);
  const scroll = useRef<HTMLDivElement>(null);
  const follow = useRef(true);
  const lastId = useRef(0n);
  const botId = bot.id;

  useEffect(() => {
    const after = lastId.current ? `?after=${lastId.current}` : "";
    const connection = new EventSource(`/api/v1/bots/${botId}/stream${after}`);
    connection.onopen = () => setStream("Syncing");
    connection.addEventListener("stream_ready", () => setStream("Live"));
    connection.onerror = () => setStream(connection.readyState === EventSource.CLOSED ? "Offline" : "Reconnecting");
    for (const kind of events) connection.addEventListener(kind, event => {
      const message = event as MessageEvent<string>;
      const eventId = BigInt(message.lastEventId);
      if (eventId <= lastId.current) return;
      lastId.current = eventId;
      if (kind === "chat_deleted") {
        setTimeline([]);
        setNotice("Chat deleted.");
        return;
      }
      const payload = JSON.parse(message.data) as Payload;
      if (kind === "status_change" && payload.status) onStatus(botId, payload.status);
      else setTimeline(items => record(items, message.lastEventId, kind, payload));
    });
    return () => connection.close();
  }, [botId, onStatus, attempt]);

  useEffect(() => {
    if (follow.current && scroll.current) scroll.current.scrollTop = scroll.current.scrollHeight;
  }, [timeline]);

  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!prompt.trim() || sending || deleting || active.has(bot.status)) return;
    setSending(true);
    setError("");
    setNotice("");
    try {
      await api(`/bots/${bot.id}/messages`, {
        content: prompt,
        ...(skill ? { skill } : {}),
        ...(assignee ? { assignee } : {}),
      });
      follow.current = true;
      setPrompt("", prompt);
      setAssignee("");
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setSending(false); }
  }

  async function removeChat(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (deleting || sending || active.has(bot.status)) return;
    setDeleting(true);
    setDeleteError("");
    try {
      const removed = await api<{ event_id: string }>(`/bots/${botId}/messages`, undefined, "DELETE");
      const resetId = BigInt(removed.event_id);
      if (lastId.current < resetId) {
        lastId.current = resetId;
        setTimeline([]);
      }
      setPrompt("", prompt);
      setAssignee("");
      setNotice("Chat deleted.");
      deleteDialog.current?.close();
    } catch (failure) {
      setDeleteError(errorMessage(failure));
    } finally {
      setDeleting(false);
    }
  }

  const blocked = active.has(bot.status);
  return <section className="chat" aria-label="Bot chat">
    <header className="chat-header">
      <div><h1>{bot.name}</h1><p>{bot.role} · {bot.model_provider === "demo" ? "Local demo (scripted)" : bot.model_name}</p></div>
      <div className="chat-controls"><span className="stream-indicator" data-live={stream === "Live"}>{stream}</span>
        <button type="button" className="button" onClick={onOutputs}>Outputs</button>
        {(bot.is_main || bot.team_role === "coordinator") && <button type="button" className="button" onClick={() => setWorkOpen(true)}>
          {bot.is_main ? "Specialist work" : "Team work"}</button>}
        <button type="button" className="button" onClick={onSettings}>Bot settings</button>
        <details ref={menu} className="chat-menu">
          <summary className="button" aria-label="Chat actions">⋯</summary>
          <div className="chat-menu-items">
            <button type="button" className="button chat-delete" onClick={() => {
              setDeleteError("");
              deleteDialog.current?.showModal();
              if (menu.current) menu.current.open = false;
            }}>Delete chat</button>
            <button type="button" className="button chat-delete" onClick={() => {
              if (menu.current) menu.current.open = false;
              onDelete();
            }}>{bot.team_role === "assistant" ? "Delete bot" : "Delete team"}</button>
          </div>
        </details>
        <button type="button" className="button mobile-computer" onClick={onComputer}>Open Computer</button></div>
    </header>
    <div className="chat-timeline" ref={scroll} onScroll={event => {
      const area = event.currentTarget;
      follow.current = area.scrollHeight - area.scrollTop - area.clientHeight < 110;
    }}>
      {stream === "Offline" ? <div className="blocked-note" role="alert">
        Chat updates stopped. <button className="button" onClick={() => {
          setStream("Connecting");
          setAttempt(n => n + 1);
        }}>Reconnect</button>
      </div> : stream !== "Live" && <p className="blocked-note" role="status">
        {stream === "Reconnecting" ? "Reconnecting to chat…" : "Loading conversation…"}
      </p>}
      {stream === "Live" && timeline.length === 0 && <div className="chat-empty">
        {bot.is_main ? <>
          <h2>{welcomeName ? <>Nice to meet you, <em>{welcomeName}</em>.</> : <>What can I help you with?</>}</h2>
          <p>Give me a task. I can work on it myself or bring in a specialist.</p>
        </> : <h2>What should <em>{bot.name}</em> work on?</h2>}
        {bot.team_role === "coordinator" && <button type="button" className="button" onClick={() => {
          setAssignee("");
          setPrompt(teamDemo);
        }}>Use a team example</button>}
        {!bot.is_main && bot.team_role === "assistant" && bot.model_provider === "demo" &&
          <button type="button" className="button" onClick={() => setPrompt(demo)}>Use the demo prompt</button>}
      </div>}
      <div className="chat-messages">
        {timeline.map(item => {
          if (item.kind === "approval") return <Approval key={item.id} entry={item} />;
          if (item.kind === "tool") return <ToolResult key={item.id} entry={item} />;
          if (item.kind === "handoff") return <article key={item.id} className="handoff-card" aria-label="Specialist handoff">
            <div className="settings-heading"><strong>{item.name}</strong><span className="control-badge">
              {item.status === "COMPLETED" ? "Finished" : item.status === "FAILED" ? "Needs attention" :
                item.status === "WORKING" ? "Assigned" : "Queued"}
            </span></div>
            <p>{item.task}</p>{item.summary && <p>{item.summary}</p>}
            {item.specialist && <button type="button" className="button" onClick={() => onSelectBot(item.specialist!)}>Open specialist</button>}
          </article>;
          if (item.kind === "routine") return <article key={item.id} className="routine-card"><strong>{item.name}</strong><p>{item.text}</p></article>;
          if (item.kind === "artifact") return <article key={item.id} className="artifact-card" aria-label="Saved artifact">
            <div><strong>{item.filename}</strong><p>{new Intl.NumberFormat().format(item.bytes)} bytes</p></div>
            <a className="button" href={`/api/v1/bots/${botId}/artifacts/${item.id}`} download={item.filename}>Download</a>
          </article>;
          return <article key={item.id} className={`message ${item.kind}`} aria-label={item.kind === "user" ? "Your message" : item.kind === "error" ? "Run error" : "Bot reply"}>
            {item.kind === "user" && item.assignee && <span className="message-owner">Assigned to {item.assignee}</span>}
            {item.kind === "user" || item.kind === "error" ? <p>{item.text}</p> : <Markdown disallowedElements={["img"]} skipHtml>{item.text}</Markdown>}
          </article>;
        })}
        {bot.status === "BLOCKED" && <p className="blocked-note" role="status">The run will continue after you hand back the shared computer.</p>}
      </div>
    </div>
    <form className="composer" onSubmit={send}>
      <label htmlFor="chat-prompt" className="sr-only">Message {bot.name}</label>
      <textarea id="chat-prompt" value={prompt} placeholder={`Message ${bot.name}`} onChange={event => setPrompt(event.target.value)} rows={2} maxLength={24_000} />
      <div className="composer-tools"><span role="status">{blocked ? statusLabel(bot.status) : error || notice}</span>
        {bot.team_role === "coordinator" && <select aria-label="Assign to" value={assignee} onChange={event => {
          const role = event.target.value;
          setAssignee(role === "researcher" || role === "writer" ? role : "");
        }}>
          <option value="">Coordinator plans</option><option value="researcher">Assign to researcher</option>
          <option value="writer">Assign to writer</option>
        </select>}
        {skills.length > 0 && <select aria-label="Use a skill" value={skill} onChange={event => setSkill(event.target.value)}>
          <option value="">No skill</option>{skills.map(option => <option key={option.id} value={option.id}>{option.label}</option>)}
        </select>}
        <button className="button primary" type="submit" disabled={sending || deleting || blocked || !prompt.trim()}>{sending ? "Sending…" : "Send"}</button></div>
      {blocked && error && <p className="error-text" role="alert">{error}</p>}
    </form>
    <dialog ref={deleteDialog} className="bot-settings delete-chat-dialog" aria-labelledby="delete-chat-title" onCancel={event => {
      if (deleting) event.preventDefault();
    }}>
      <header><h2 id="delete-chat-title">Delete this chat?</h2></header>
      <p>This permanently removes the messages, approval history, and saved conversation context for <strong>{bot.name}</strong>.</p>
      <p>Saved files stay available in Outputs. Memory and routines have separate settings.</p>
      {blocked && <p role="status">Finish the current run or resolve its approval before deleting this chat.</p>}
      {deleteError && <p className="error-text" role="alert">{deleteError}</p>}
      <form className="actions" onSubmit={removeChat}>
        <button type="button" className="button" disabled={deleting} autoFocus onClick={() => deleteDialog.current?.close()}>Cancel</button>
        <button type="submit" className="button danger" disabled={deleting || sending || blocked}>{deleting ? "Deleting…" : "Delete chat"}</button>
      </form>
    </dialog>
    {workOpen && <TeamWork botId={botId} title={bot.is_main ? "Specialist work" : "Team work"}
      onClose={() => setWorkOpen(false)} onSelectBot={onSelectBot} onReview={approvalId => {
      requestAnimationFrame(() => {
        const card = document.getElementById(`approval-${approvalId}`);
        card?.scrollIntoView({ block: "center" });
        card?.focus({ preventScroll: true });
      });
    }} />}
  </section>;
}
