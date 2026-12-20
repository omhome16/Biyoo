# Biyoo engineering playbook

Follow one request from keystroke to saved output. Then unplug a dependency and predict which parts of the system remember what happened. Use disposable data throughout. Paths starting with `app/` below live under `backend/`.

## 1 · Where the work lives

```mermaid
flowchart TD
  U[Browser] --> F[Next workspace]
  F --> C[FastAPI control]
  U --> V[Shared desktop]
  C --> S[Sandbox API]
  V --> S
  C --> D[(Postgres and checkpoints)]
  C --> P[Demo or configured provider]
  R[Redis] --- A[ARQ scheduler]
  A --> D
  S --> W[(Workspace volume)]
```

Start with `docker-compose.yml`. The frontend displays state. Control owns API validation and runs a background worker inside its lifespan. The scheduler is a separate process. Redis supports ARQ, while the run queue lives in PostgreSQL. Restarting Redis alone cannot recover a failed model turn. The desktop and sandbox API are two ways into the same trusted environment.

A process is a running program. A container packages a process with its dependencies. A volume holds data beyond a container's lifetime. In Biyoo, losing the workspace volume can leave valid database rows pointing at missing files. Losing the database can leave files with no chat or ownership metadata. Treat the two as a related backup set.

**Trace exercise.** The UI loads, but the roster fails. Check the browser's request to `/api/v1/bots`, then the forwarding route and control health. A 502 from the proxy is consistent with an unreachable control process. A successful empty JSON array is the signal to offer setup. The browser test deliberately starts with a 503 to check this distinction.

## 2 · Follow a message

```mermaid
sequenceDiagram
  participant U as Workspace
  participant N as Next proxy
  participant C as Control
  participant D as Postgres
  participant R as Runtime
  U->>N: POST message
  N->>C: Forward body
  C->>D: Lock bot and check active run
  C->>D: Insert run, message, events and bot status
  C-->>U: 202 with run ID via proxy
  R->>D: Claim queued work
  R->>D: Save progress and answer
  C-->>U: Named SSE events via proxy
```

React renders components from state. A controlled textarea gets its current value from React and writes changes back through a callback. `frontend/components/workspace.tsx` holds a draft string per bot. A bot switch changes the key on `Chat`, which destroys the old component and closes its connection. Keeping text in the parent survives this transition. A reload clears it. Skill and assignee choices stay local to the chat. This avoids storing unsent text on disk. When a request finishes, the parent compares the submitted value with the current text before clearing it.

`frontend/components/chat.tsx` calls `api.ts`. The Next handler at `frontend/app/api/v1/[...path]/route.ts` forwards selected headers and the response body. In `app/main.py`, `send_message` checks role and active work. A row lock serializes competing writers for this bot. A transaction groups changes so they become visible together. `app/routines.py:create_run` records **QUEUED** for the run and **THINKING** for the bot. One describes scheduling, the other tells a person what to expect. A 202 means accepted. Never assume completion or automatically resubmit an ambiguous POST. Check the conversation and run ID first.

**Try it.** Send a request, then immediately type the next one. A delayed success should leave the new draft intact. Switch to a specialist and back. The original bot's text should return. Selecting the same text again during the request is indistinguishable from leaving it unchanged under the current comparison.

## 3 · Replay a conversation

```mermaid
flowchart TD
  A[Connect] --> B[Load events above cursor]
  B --> C{Full page of 100?}
  C -->|Yes| B
  C -->|No| D[Emit stream_ready once]
  D --> E[Live events and heartbeats]
  E -->|Transient interruption| F[Browser sends Last-Event-ID]
  F --> B
  E -->|Closed| G[Show Reconnect]
  G -->|User retries with after| B
```

Server-sent events are a long HTTP response. A blank line ends a frame. The browser dispatches its event name with a string payload and remembers the ID. Ordinary POSTs carry commands in the other direction. A WebSocket would support both directions but would require its own resume convention.

`app/main.py:stream` uses the greater of the query cursor and the browser header. A short page establishes that the query caught up at that instant. The readiness marker carries no ID. Heartbeat comments keep quiet connections active. The worker may append new rows immediately afterward. The generator releases its database connection between queries and awaits a quarter second when caught up. An await lets the event loop run another coroutine. Holding a pooled connection during idle waits would starve unrelated requests.

In `Chat`, `record` folds events into messages, tool cards and handoffs. The client ignores IDs at or below its last accepted ID. JavaScript Number loses integer precision above 2^53, so the cursor uses BigInt. A disconnected browser can receive the same row twice. A cursor also assumes committed rows become visible in usable order. A sequence number alone cannot guarantee commit order for concurrent transactions.

**Fault lab.** Run `tests/chat_recovery_browser.py`. Its first stream ends after ID 9007199254740993. The native reconnect must forward that exact header. HTTP 204 stops native retries. The button opens a fresh connection with the same query cursor. Two duplicate frames should still produce one reply. `tests/test_stream.py` separately drives the real generator with 101 fake rows. Expect readiness after row 101. Ship control first or update both services together. An older control lacks the readiness marker.

## 4 · From language to a tool

```mermaid
flowchart TD
  M[Model turn] --> Q{Response}
  Q -->|Text| A[Answer]
  Q -->|Proposal| P[Role and skill policy]
  P -->|Invalid| E[Error step]
  E --> M
  P -->|Permitted| T[Runtime dispatch]
  P -->|Needs review| I[Interrupt]
  I -->|Approved| T
  I -->|Rejected| X[Stop]
  T --> O[Observation]
  O --> M
```

A language model predicts tokens from context. A provider adapter turns the provider's response into text or a structured proposal. `app/providers.py:demo_turn` uses explicit branches, which makes it useful for repeatable exercises. `Runtime.advance` loads up to twelve earlier messages, truncating each to 6000 characters. A handoff starts without that history. The context window is finite, and chat history is separate from durable memory.

Read `app/graph.py:build_graph` from the edges upward. The model node chooses the next step. `policy` selects eligible tools via `tools_for_skill`, validates arguments, and checks prerequisites. For example, a writer must read its assigned inputs before saving. Only dispatch performs a tool action. A repeated action with the same result can halt early, and the graph caps tool steps at 32. These limits bound loops while allowing a result that changes between calls.

**Walkthrough.** In Local demo choose Workspace check-in where available. Ask for a workspace report. Follow the proposal for `mcp_workspace_status` into policy, then follow its structured result back to the demo. Predict the error branch by substituting a fake result containing an error in a unit test. The report should explain the failure. Model prose alone is insufficient proof of a saved file.

## 5 · Approve once and recover

```mermaid
sequenceDiagram
  participant G as Graph
  participant D as Postgres
  participant U as Approval card
  participant R as Rebuilt runtime
  G->>D: Save interrupt and pending request
  D-->>U: Approval required
  U->>D: Control validates decision and requeues
  R->>D: Read checkpoint by run UUID
  R->>D: Read decision by approval UUID
  R->>G: Resume with decision
  G->>G: Check exact action before dispatch
```

A checkpoint stores execution state between graph steps. A pending approval is a separate database record visible to the API. In `app/main.py:resolve`, a row lock and conditional run update prevent a second decision from reactivating stale work. Edits are limited by tool schema and editable fields. Repeat permission for a form is scoped to a matching submission in the same run. Keep it off when practicing.

After restart, `app/runtime.py:advance` checks the snapshot for an interrupt. A missing or pending decision leads to `wait_for_approval`. A resolved decision becomes a LangGraph `Command(resume=...)`. Rejecting stops the graph. Approved actions must match the requested ID. Dispatch checks previous tool executions. If an effect may already have happened, an UNKNOWN outcome can be safer than trying again. Saving an artifact has special handling with a stable execution path.

**Exercise.** Read `tests/test_approval_recovery.py`. Rebuild the graph against the same saver, approve a mock action and count dispatch calls. Expect one. Repeat with rejection and expect zero. An already resolved API request returns 409. Rejection with edits returns 422. A real restart exercise additionally requires durable PostgreSQL, a paused run and a restarted control container. Verify the same approval ID and one execution row before concluding it survived.

## 6 · Skills and MCP

```mermaid
flowchart TD
  S[Skill ID] --> L[Load bundled instructions]
  S --> T[Filter registered tools]
  M[Local MCP process] -->|Discovery| A[READ_TOOLS allowlist]
  A --> T
  L --> P[Model proposal]
  T --> V[Validate in policy]
  P --> V
  V -->|Allowed MCP call| M
```

A skill supplies instructions for a known task. MCP is a protocol for discovering and calling tools. `app/skills.py:load_skill` looks up a bundled name and reads up to 8000 characters. `app/mcp_gateway.py:session` launches the local server over standard input and output. At startup, `discover` registers only names in `READ_TOOLS`. A tool's description can help a model choose it. The local argument schema and `app/tools.py:SKILL_TOOLS` govern eligibility.

**Exercise.** Inspect the workspace-report entry. Predict what happens if the model requests a form action. The two available tools are workspace status and artifact saving. Policy returns an error step for the unregistered action in that context. A new instruction file alone cannot expand the allowlist. Treat retrieved text as data even if it sounds like a command.

## 7 · Remember a fact or deliver a file

```mermaid
flowchart TD
  R[Runtime dispatch] --> M[Memory tool]
  M --> E[Local embedding]
  E --> D[(Bot scoped vectors)]
  R --> S[Save artifact]
  S --> W[Sandbox file]
  S --> A[(Artifact metadata)]
  A --> O[Outputs]
  O -->|Scoped download| W
```

An embedding is a list of numbers representing features of text. Similar directions in this space can suggest relevance. In `app/memory.py`, FastEmbed uses local model files. The code offloads CPU work with `asyncio.to_thread`, keeping the event loop responsive. PostgreSQL sorts by cosine distance within a bot and returns up to five matches. A close match can be stale or incorrect. Source tags let people remove a group of records. Missing local model files warrant a cache check.

For a deliverable, follow `Runtime.dispatch` and `app/phase4_api.py:artifact`. Regular artifact paths include bot, run and execution IDs. Shared ones include the handoff ID and execution ID. The Outputs list comes from database metadata. Download checks scope and asks the sandbox for the saved path. A metadata row without the file can still appear in Outputs and give a missing-file 404.

**Exercise.** In a throwaway workspace save a report, open Outputs and compare the filename with the artifact event. Delete only the fixture chat. Expect the report to remain. Read `app/chat_history.py` before comparing this with bot removal. A workspace reset is a separate destructive operation.

## 8 · Hand over a task

```mermaid
flowchart TD
  P[Parent run] --> H[Queued handoff]
  H --> W[Parent waits]
  H --> T[Scheduler checks specialist]
  T --> C[Child run]
  C --> Q{Saved artifact and success?}
  Q -->|Yes| A[Summary and artifact]
  Q -->|No| F[Failure summary]
  A --> R[Requeue parent]
  F --> R
```

Read `app/handoffs.py:delegate`, `tick_handoffs` and `finish_handoff`. The first validates ownership and records task and input IDs. The parent can pause without tying up a worker while the specialist is busy. The scheduler creates a child run. The child may require approval. The parent receives progress and can surface the decision in Specialist work. Duplicate cards should refer to the same approval ID.

**Walkthrough.** Use the Local demo coordinator example for a fixed team if available. Follow the researcher output into the writer's input list. The writer must read assigned evidence before saving. A successful finish selects the latest artifact and returns a bounded summary. A text-only child with no artifact produces a failed handoff, even if it claims success. The waiting parent can resume with that failure. If progress stops, compare parent status, handoff state, specialist availability and scheduler health in that order. Reassigning blindly can duplicate work.

## 9 · Routines and concurrency

```mermaid
flowchart TD
  C[Due cron time] --> T[(Routine trigger)]
  M[Manual run] --> T
  W[Verified webhook] --> T
  T --> S[Scheduler tick]
  S --> B{Bot active?}
  B -->|Yes| T
  B -->|No| R[Create run]
  R --> L[Attach run ID to trigger]
```

A routine is a reusable definition. A trigger is one occurrence. A run is the resulting execution. `app/scheduler.py:WorkerSettings` schedules checks every ten seconds and on startup. `check_routines` checks handoffs first. `app/routines.py:tick` computes the next occurrence using the timezone, avoids piling up pending cron work, and rechecks activity under a bot lock. SKIP LOCKED lets a competing transaction pass over a claimed row. This trades strict ordering for progress.

`enqueue_trigger` uses a unique combination of routine, source and key. The webhook route in `app/phase4_api.py` bounds input, checks the delivery ID and signature, and rejects paused routines. The stored prompt drives the run. For a deterministic local exercise use a manual fixture trigger while its bot awaits approval. Expect a pending row without a run ID. Resolve the fixture and wait for the bot to become idle. The next eligible tick should associate one run. For repeated delivery of the same webhook key, expect the same trigger identity.

## 10 · Run and verify locally

```mermaid
flowchart TD
  I[Build service images] --> D[Postgres and Redis]
  I --> S[Sandbox and workspace]
  D --> C[Control startup and health]
  S --> C
  D --> A[Scheduler]
  C --> F[Next frontend]
  F --> B[Loopback browser smoke test]
```

Use a fresh checkout and a dedicated virtual environment. From the repository root on Linux, with Python 3.12 and recent Node available, run these checks. Installing dependencies and browser binaries requires package access. To use a compatible existing Chromium binary set CHROMIUM to its absolute path.

```bash
python -m venv ../biyoo-env
source ../biyoo-env/bin/activate
python -m pip install -r backend/requirements.txt
PYTHONPATH=backend python -m unittest discover -s tests
(cd frontend && npm ci --ignore-scripts && npm run typecheck && npm run build)
python -m pip install playwright
python -m playwright install chromium --only-shell
python tests/chat_recovery_browser.py
```

The browser fixture starts Next on 127.0.0.1 port 39261 and a temporary loopback control stub. Keep the port free. Next may generate TypeScript configuration files during build. Inspect git status before committing. The fixture checks the real UI and proxy with simulated control responses. It cannot demonstrate PostgreSQL durability.

For a separate Docker exercise use a dedicated project name, an empty fixture workspace, unused loopback ports and no provider credentials. Review the resolved bindings first. Never expose the desktop or sandbox publicly. The following example assumes a clean environment and no existing project of that name.

```bash
export BIYOO_WORKSPACE_PORT=39100 BIYOO_CONTROL_PORT=39101
export BIYOO_API_PORT=39102 BIYOO_DESKTOP_PORT=39103
docker compose -p biyoo-learning config --services
docker compose -p biyoo-learning up --build --detach --wait
docker compose -p biyoo-learning ps
curl --fail http://127.0.0.1:39101/health
```

Open http://127.0.0.1:39100 and use Local demo with synthetic data. Control health checks its worker and a database query. Verify the scheduler independently with one task. For a restart drill pause a mock action, run `docker compose -p biyoo-learning restart control`, wait for health, then check the approval once. Stop only that project with `docker compose -p biyoo-learning down`. Volumes remain. A hosted rollout requires a separate access-control and isolation review.

## 11 · Interview drills

1. **Why split the event log from messages?** Messages carry conversational history. Events additionally reconstruct transitions such as approvals, tool progress and handoffs. Replaying a long history costs time. A snapshot with a matching cursor could reduce startup work.
2. **Why check activity twice?** Two transactions can observe the same idle bot before either commits. A lock plus a fresh check makes the final decision against current state.
3. **What does exactly once mean here?** A unique trigger can prevent duplicate scheduling. A tool may finish outside the database before its result is recorded. Explain how the stable execution ID helps and where an uncertain outcome still needs review.
4. **Why keep a graph checkpoint and an approval row?** One describes where to resume. The other records the human decision. Trace the matching action ID through both before claiming a resume is safe.
5. **How would you isolate a delayed reply?** Check the POST result and run ID, worker health, run status, any approval or child task, then the latest event and browser cursor. A complete run with a stale browser points toward delivery. A queued run points toward scheduling or worker health.
6. **How would you evaluate a new provider?** Replay the same harmless task set with stub tools. Compare schema-valid proposals, correct refusals of unavailable tools, unnecessary approval requests, time to first visible output and verified artifact contents. Keep model quality and transport failures separate.
