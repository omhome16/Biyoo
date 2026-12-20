# Biyoo

[Engineering playbook](docs/Biyoo-playbook.md) · Follow a message, debug recovery and run the local exercises.

Biyoo is a Grok Bot alternative built around persistent bots that work in a single shared Linux workspace. Phase 1 gives that workspace an HTTP API, a Chromium browser, and a live desktop you can open from your host browser.

## Start with the main bot

Open the [workspace](http://127.0.0.1:3000) and complete the welcome form. Start with one main bot. It can answer directly or create a named specialist with its own instructions, assign it a task, and bring back the output in the main chat. **Specialist work** shows assignments and takes you to any pending approval.

- **Chat actions → Delete chat** clears a conversation and its run context. Saved files remain in Outputs.
- **Chat actions → Delete bot** removes a bot and its chat, routines, memory, and owned files. The main bot’s action includes its specialists. Fixed teams created in the earlier interface have a **Delete team** action.
- **Reset workspace** clears all bots, runs, and workspace files. Type `RESET` to confirm. The workspace returns to onboarding and keeps its model connections, bundled skills, and desktop browser profile.

To verify these flows, start a disposable Compose project named `biyoo-reset-proof` with control port `38700` and sandbox port `38781`. Run `pwsh -NoProfile -File ./tests/smoke-workspace-reset.ps1 -LocalModel` while the local model is running.

## Start Phase 5

```powershell
docker compose up --build --detach --wait
```

**Forms.** Select a regular bot using **Local model** or another configured model. In chat, select **Fill a web form** and give the bot the URL, field labels, and desired values. Ask for submission explicitly if you want it to submit the form. For a single-field submission, Biyoo fills, verifies, clicks, and reads the result in one tool call. The approval card can grant repeat use of that exact page, field, and button for the current run. The bot can use different values within that scope.

**Teams.** Select **New team** and choose a name and model. Biyoo creates a coordinator, researcher, and writer. In the coordinator's chat, choose **Use a team example** to have the researcher check workspace entries and the writer turn those findings into a report. **Local demo** supports the sample workflow. For custom requests, use **Local model** or a configured hosted model. The coordinator's **Bot settings** can switch all three roles together. Use **Outputs** to find saved artifacts, including requested HTML files, without scrolling back through chat.

- **One owner per task.** Use **Assign to** in a team chat when you know who should do the work. Biyoo passes that message directly to the selected model-backed specialist. Choose **Coordinator plans** for a task that needs multiple stages. **Team work** shows who owns each assignment, approvals waiting for you, and saved outputs. This follows the ownership and handoff patterns in [Grok Bot’s public collaboration guide](https://docs.grok.com/grok-bot/chat-and-collaboration#direct-a-message).
- **Delete chat.** Open **Chat actions (⋯) → Delete chat** and confirm. This clears that bot’s messages, tool history, approval records, and saved model context. You can start a fresh chat with the same bot. Saved artifacts stay in **Outputs**. Memory and routines have their own settings. Work in progress needs to finish before the chat can be deleted.
- The coordinator queues a handoff and pauses. The ARQ scheduler starts a normal specialist run when that bot is free. PostgreSQL links the two runs so they can resume after the service restarts.
- Specialist artifacts live in `/workspace/shared/<handoff-id>/`. The coordinator receives a path and a short summary. A writer opens the input by its handoff ID. The coordinator's chat displays progress, specialist approval requests, and download links.
- The coordinator can assign work to its own researcher and writer. Specialists have role-specific tools. A coordinator run can create at most four handoffs.
- Runs allow up to 32 tool steps. Repeating the same action with identical results stops the run with a progress message. Qwen receives recent tool results in full or shortened form and a compact list of earlier actions.

Run `pwsh -NoProfile -File ./tests/smoke-phase5.ps1` for the isolated browser and team checks. Add `-LocalModel -LocalTeam` to verify both workflows with your running Qwen endpoint.

Against a disposable `biyoo-chat-proof` stack on control port `38700`, run `pwsh -NoProfile -File ./tests/smoke-chat-coordination.ps1 -LocalModel` to check chat deletion, artifact retention, direct assignments, and approval handback.

## Start Phase 4

```powershell
docker compose up --build --detach --wait
```

Select a bot in the [workspace](http://127.0.0.1:3000), then open **Bot settings → New routine**. The workspace check-in preset saves a Markdown report and puts a download card in chat. Choose **Run now** to try it immediately. A public GitHub report uses the **Public GitHub issues** skill and a task that names a repository as `owner/repo`. The Local demo driver supports both report skills. The browser tab can be closed while Compose and the selected model are running.

- **Routines.** The Redis-backed ARQ service checks PostgreSQL every ten seconds. Due schedules and webhook deliveries are saved in PostgreSQL, and the existing worker runs them through the approval gate. Schedules use five-field cron and an IANA time zone. When the bot is busy or the scheduler was offline, missed cron occurrences are combined into one pending run. Pausing a routine holds its pending triggers and leaves an in-progress run to finish.
- **Skills and MCP.** Edit the Markdown playbooks under `sandbox/skills/`. Biyoo mounts them at `/workspace/skills` and loads the selected playbook into the run. The two report skills expose only their read tool and the report writer. A bundled local MCP process serves workspace counts and public GitHub issue titles.
- **Memory and artifacts.** A model can save short facts with a source tag and search that bot’s saved facts by meaning. Embeddings run locally using MiniLM and are compared in PostgreSQL with `pgvector`. Use **Bot settings → Memory** to delete a tag from the searchable store. Chat and run history have separate retention. Reports are UTF-8 files under `/workspace/artifacts/<bot-id>/<run-id>/`.

### Models and keys

Model providers and model IDs can be changed per bot in **Bot settings**. The deterministic Local demo needs no credentials. On Windows, Biyoo defaults to `http://host.docker.internal:1234/v1` with the model ID `qwen3.5:4b`. For the existing GGUF on this machine, start the host process with:

```powershell
& 'D:/llama.cpp/llama-server.exe' --model 'D:/llama.cpp/models/Qwen3.5-4B-Q4_K_M.gguf' --alias 'qwen3.5:4b' --jinja --reasoning-budget 0 --ctx-size 8192 --parallel 1 --host 127.0.0.1 --port 1234
```

Set `BIYOO_LOCAL_MODEL_URL` and `BIYOO_LOCAL_MODEL` in the local `.env` if another OpenAI-compatible server is preferred. For hosted models, set `GEMINI_API_KEY` for Gemini (defaults to `gemini-3.1-flash-lite`), `XAI_API_KEY` for Grok (requires API credits), or `OPENROUTER_API_KEY` for OpenRouter. Run `docker compose up -d control` after changing environment settings. Enter an OpenRouter model ID in the UI to select another supported model when its key is available.

### Signed webhooks

Create a **Signed webhook** routine and copy the signing secret shown once. Send a POST to the displayed route with an ASCII `X-Biyoo-Delivery` ID and an `X-Biyoo-Signature` header. The signature is `sha256=` followed by the hexadecimal HMAC-SHA256 of the delivery ID, a literal dot, and the exact request body bytes, keyed with the routine’s secret. Retrying a delivery ID returns its original trigger. Webhooks start the routine’s saved prompt. The Compose ports are bound to this machine.

Run `pwsh -NoProfile -File ./tests/smoke-phase4.ps1` for the isolated scheduled report, webhook replay, and approval checks. Add `-LocalModel` when the local endpoint is running to also check Qwen’s tool calls and semantic memory, or `-GitHub` to check the public GitHub API.

## Start Phase 3

Start Docker Desktop in Linux-container mode, then run this from the project folder.

```powershell
docker compose up --build --detach --wait frontend
```

Open the [Biyoo workspace](http://127.0.0.1:3000). Select a bot from the roster or create one with the local demo model. The chat shows messages, approval cards, and shell results. Try `Create a file called hello.txt and then run a mock external send tool.` or `Run the shell command: ls -la` to see both kinds of tool output. Shell commands still require approval.

**Open Computer** shows the shared Linux desktop. Selecting **Web Browser**, **File Manager**, or **Terminal** takes control and opens the corresponding Linux app. File Manager and Terminal start in the selected bot’s folder under `/workspace/bots/<bot-id>/`. The file manager can also browse to `/workspace/shared/`. Press **Hand back control** to let waiting desktop actions continue.

Open a `.txt` file in File Manager to edit it in Mousepad. The sandbox sets Mousepad as the default plain-text editor when it builds the desktop image.

The UI listens to the Phase 2 event stream through a same-origin Next.js route. noVNC opens a separate WebSocket to the sandbox and paints its screen. While a person has control, the sandbox refuses automated browser and shell requests. The worker keeps the waiting graph step and tries it again after handback. A closing tab attempts to release its token, and the token expires after 45 seconds without a renewal.

The workspace uses host port `3000` by default. Set `BIYOO_WORKSPACE_PORT` if you need another port. Run `pwsh -NoProfile -File ./tests/smoke-phase3.ps1` for the isolated takeover and app-launch test.

## Start Phase 2

Start Docker Desktop in Linux-container mode and run the command from the project folder.

```powershell
docker compose up --build --detach --wait control
```

Open the [control API docs](http://127.0.0.1:8000/docs). Compose starts PostgreSQL and the shared Phase 1 sandbox alongside the control API. The sandbox API stays on `8081`, and the control API uses `8000` by default. Set `BIYOO_CONTROL_PORT` if you need another host port.

### Try one bot, a file, and an approval

Run these commands in PowerShell. The default demo bot follows the example workflow without a model provider or key.

```powershell
$control = 'http://127.0.0.1:8000/api/v1'
function Send-BotRequest($route, $body) {
    Invoke-RestMethod "$control/$route" -Method Post -ContentType 'application/json' `
        -Body ($body | ConvertTo-Json -Depth 5)
}

$bot = Send-BotRequest 'bots' @{ name = 'First bot' }
$job = Send-BotRequest "bots/$($bot.id)/messages" @{
    content = 'Create a file called hello.txt and then run a mock external send tool.'
}
$runUrl = "$control/runs/$($job.run_id)"
```

Run `Invoke-RestMethod $runUrl` until the run says `WAITING_APPROVAL`. The bot has saved `hello.txt` at `/workspace/bots/<bot-id>/hello.txt`. Record the approval ID and restart the control service to try the durability check.

```powershell
$pending = Invoke-RestMethod $runUrl
docker compose restart control
docker compose up --detach --wait control
Invoke-RestMethod "$control/approvals/$($pending.approval_id)"
```

The approval still says `PENDING`. Approve it, then inspect the run and the recorded tool results. Use `REJECTED` in a fresh run to see the other branch.

```powershell
Send-BotRequest "approvals/$($pending.approval_id)/resolve" @{ decision = 'APPROVED' }
Invoke-RestMethod $runUrl
Invoke-RestMethod "$runUrl/tools"
```

The run may briefly show `QUEUED` or `RUNNING` before it reaches `COMPLETED`. The mock send creates a local receipt in PostgreSQL. To view live events in another terminal, use `curl.exe -N "http://127.0.0.1:8000/api/v1/bots/<bot-id>/stream"` with the real bot ID.

### How the Phase 2 backend works

- **FastAPI and PostgreSQL.** The control API queues prompts and stores chat history, approvals, tool results, and a record of events. Alembic applies the database schema as the service starts. The event stream uses Server-Sent Events to send status, tool activity, and reply text. It can replay saved events after a disconnect.
- **LangGraph and decisions.** The run loops through model, policy, and tool steps. A risky call pauses at the policy step. LangGraph stores that checkpoint in PostgreSQL. The run worker resumes it after the API records an approval or rejection.
- **Tools and risk.** Text files can be read and written in the bot folder or in `shared/`. The runtime requires approval for shell commands, browser navigation, and the mock send. If a sandbox tool loses its connection before reporting a result, the runtime records an unknown outcome and avoids retrying the call automatically.
- **Optional model.** The `demo` provider is a deterministic driver for the documented workflow. For OpenRouter, set `OPENROUTER_API_KEY` and `BIYOO_OPENROUTER_MODEL` in the gitignored `.env` before starting Compose, then create a bot with `model_provider: "openrouter"`. Use a tool-capable model. The provider receives the prompt and relevant tool results when it makes decisions. [OpenRouter tool calling](https://openrouter.ai/docs/guides/features/tool-calling)

Run the Phase 2 acceptance test with `pwsh -NoProfile -File ./tests/smoke-phase2.ps1`. It creates a separate Docker project and checks file creation, approval across a restart, replayed events, and rejection.

## Start Phase 1

Start Docker Desktop in Linux-container mode. From the project directory, run:

```powershell
docker compose up --build --detach --wait sandbox-dev
```

Open the [live desktop](http://127.0.0.1:6081/vnc.html?autoconnect=true&resize=scale) and the [API documentation](http://127.0.0.1:8081/docs). If either host port is already in use, set `BIYOO_DESKTOP_PORT` or `BIYOO_API_PORT` before running Compose.

## Try it yourself

- Check that the daemon and Chromium are ready.

  ```powershell
  $api = 'http://127.0.0.1:8081'
  Invoke-RestMethod "$api/health"
  ```

- Save a note in a bot's folder. The response includes the full saved path and byte count. Read it back or find it using the shell endpoint.

  ```powershell
  function Send-SandboxRequest($route, $body) {
      Invoke-RestMethod "$api/$route" -Method Post -ContentType 'application/json' `
          -Body ($body | ConvertTo-Json -Depth 4)
  }

  $file = Send-SandboxRequest 'files/write' @{ path = 'bots/research/hello.txt'; content = 'Hello from Biyoo' }
  Send-SandboxRequest 'files/read' @{ path = $file.path }
  Send-SandboxRequest 'shell/exec' @{ command = 'pwd; cat hello.txt'; cwd = '/workspace/bots/research' }
  ```

- Watch Chromium navigate in the live desktop. In the following request, port `8080` is the daemon as seen from **inside** the container. PowerShell sends the request to host port `8081`.

  ```powershell
  Send-SandboxRequest 'browser/action' @{ action = 'goto'; args = @{ url = 'http://127.0.0.1:8080/docs' } }
  ```

- Run the same end-to-end test used during development. It uses its own Compose project, host ports `18081` and `16081`, and disposable test volumes. It checks the VNC WebSocket, shell and file operations, browser actions, and whether a workspace file and a Chromium cookie survive a container restart. The script requires PowerShell 7.

  ```powershell
  pwsh -NoProfile -File ./tests/smoke-phase1.ps1
  ```

To stop the development sandbox and keep its data for the next run, use `docker compose stop sandbox-dev`. For startup diagnostics, use `docker compose logs --tail 100 sandbox-dev`.

## How it works

- **Docker and Compose.** The Dockerfile builds an Ubuntu image with Chromium and the Linux desktop tools. Compose runs a single `sandbox-dev` service and maps its API and desktop ports to the host's loopback interface. Chromium gets 2 GB of shared memory for browser processes.
- **Volumes.** The `workspace` volume holds `/workspace/bots/<bot-id>/` for each bot's work and `/workspace/shared/` for handoffs. These are folder conventions inside one shared workspace. The `chrome_profile` volume holds the shared Chromium profile at `/data/chrome-profile`. Both volumes survive container restarts.
- **Linux desktop.** Xvfb provides a virtual screen and Openbox manages its windows. x11vnc reads that display. Websockify carries the VNC protocol over a WebSocket, and noVNC draws the desktop in your browser. Supervisor starts these processes and the API, and restarts them when they exit unexpectedly.
- **HTTP and shell.** FastAPI runs in a Python virtual environment and validates incoming JSON. `/shell/exec` starts Bash in the requested workspace directory and returns stdout, stderr, and the exit code. It keeps the last 10,000 bytes of each output stream and stops commands after the requested timeout, up to 60 seconds.
- **Files.** `/files/read` and `/files/write` handle UTF-8 text under `/workspace`. Writes create missing directories and replace the destination atomically so readers see a complete file. The daemon reports the saved path in the response and logs.
- **Browser automation.** `/browser/action` queues individual actions against one visible Chromium profile. It supports navigation, clicking, filling input fields, reading visible text, and taking screenshots. Playwright saves browser data to the profile volume, so persistent cookies and site storage can be used after a restart. Session cookies still follow the site's own lifetime rules. [Playwright persistent browser contexts](https://playwright.dev/python/docs/api/class-browsertype#browser-type-launch-persistent-context)
- **Current access boundary.** The shared profile also shares signed-in browser sessions. The API and desktop are for trusted local development. Bot identity, approvals, and browser takeover controls belong to later phases.

## Local learning guide

Open `biyoo-guide.html` directly in your browser. At the end of each phase, update this gitignored guide with the aim, why we chose the design, what later phases will reuse, and how the code works. Keep an interactive walkthrough, link the main source files, and explain what the tests proved. Discuss unresolved design choices with the project owner before starting a new phase.
