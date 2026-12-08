from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Annotated, Literal
from uuid import UUID

import httpx
from pydantic import AnyHttpUrl, BaseModel, BeforeValidator, ConfigDict, Field


def relative_path(value: str) -> str:
    if not isinstance(value, str) or not value or len(value) > 1_000 or "\0" in value or "\\" in value:
        raise ValueError("Use a relative POSIX workspace path.")
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts:
        raise ValueError("Use a relative path without '..'.")
    return str(path)


WorkspacePath = Annotated[str, BeforeValidator(relative_path)]


class Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PathArgs(Arguments):
    path: WorkspacePath = Field(description="Relative to the bot folder, or shared/<path> for shared files.")


class WriteArgs(PathArgs):
    content: str = Field(max_length=100_000)


class ShellArgs(Arguments):
    command: str = Field(min_length=1, max_length=8_000)
    cwd: WorkspacePath = Field(default=".", description="Relative to the bot folder, or shared/<path>.")
    timeout: int = Field(default=15, ge=1, le=60)


class BrowserArgs(Arguments):
    url: AnyHttpUrl


class BrowserTarget(Arguments):
    page_url: str = Field(min_length=1, max_length=2048, description="Exact URL from the latest browser_inspect result.")


class FillField(BrowserTarget):
    label: str = Field(min_length=1, max_length=180, description="Exact field label or placeholder from browser_inspect.")
    text: str = Field(max_length=5_000)


class ClickTarget(BrowserTarget):
    label: str = Field(min_length=1, max_length=180, description="Exact button or link name from browser_inspect.")
    role: Literal["button", "link"] = "button"


class SubmitField(FillField):
    button: str = Field(min_length=1, max_length=180, description="Exact submit button name from browser_inspect.")


class DelegateArgs(Arguments):
    specialist: Literal["researcher", "writer"]
    task: str = Field(min_length=1, max_length=24_000)
    inputs: list[UUID] = Field(default_factory=list, max_length=4, description="Completed handoff IDs from this run.")


class SpecialistArgs(Arguments):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=80, description="A short specialist name. An existing name reuses that bot.")
    instructions: str = Field(min_length=1, max_length=1_500, description="The new specialist's lasting role and responsibilities.")
    task: str = Field(min_length=1, max_length=24_000, description="The specific assignment, expected output, and constraints.")
    inputs: list[UUID] = Field(default_factory=list, max_length=4, description="Completed handoff IDs from this run.")


class HandoffArgs(Arguments):
    handoff_id: UUID


class MockSendArgs(Arguments):
    recipient: str = Field(min_length=1, max_length=200)
    subject: str = Field(min_length=1, max_length=300)
    body: str = Field(max_length=4_000)


class SaveMemoryArgs(Arguments):
    content: str = Field(min_length=1, max_length=1_000)
    source_tag: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")


class SearchMemoryArgs(Arguments):
    query: str = Field(min_length=1, max_length=1_000)


class ArtifactArgs(Arguments):
    filename: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}\.(md|txt|csv|json|html)$",
                          description="File name without a folder, such as checklist.md. Use the requested name when supplied.")
    content: str = Field(max_length=100_000, description="The complete text to save in the file.")


class GithubArgs(Arguments):
    repository: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9-]{0,38}/[a-zA-Z0-9_.-]{1,100}$")
    limit: int = Field(default=5, ge=1, le=10)


@dataclass(frozen=True)
class Tool:
    description: str
    schema: type[Arguments]
    risk: str
    approval_reason: str = ""
    editable_fields: tuple[str, ...] = ()
    discovered_schema: dict | None = None

    @property
    def input_schema(self) -> dict:
        return self.discovered_schema if self.discovered_schema is not None else self.schema.model_json_schema()

    def validate(self, value: dict) -> dict:
        return self.schema.model_validate(value).model_dump(mode="json")


TOOLS = {
    "read_file": Tool("Read a UTF-8 workspace file.", PathArgs, "READ_ONLY"),
    "write_file": Tool("Save UTF-8 text to a workspace file.", WriteArgs, "WRITE_LOCAL"),
    "exec_shell": Tool("Run Bash in the shared sandbox.", ShellArgs, "UNRESTRICTED",
                       "Shell commands can modify files, use credentials, or contact other services."),
    "browser_goto": Tool("Navigate Chromium to an HTTP or HTTPS URL.", BrowserArgs, "WRITE_EXTERNAL",
                         "Navigation uses the shared browser session and can contact other services."),
    "browser_screenshot": Tool("Capture a screenshot of the visible Chromium page.", Arguments, "READ_ONLY"),
    "browser_inspect": Tool("Read the current browser URL, visible page text, field labels and named buttons or links.",
                            Arguments, "READ_ONLY"),
    "browser_fill": Tool("Fill a text input or textarea by its exact label or placeholder from browser_inspect.",
                         FillField, "WRITE_EXTERNAL", "Entering text on a website can trigger an automatic save."),
    "browser_click": Tool("Click a named button or link from browser_inspect. A submit button can send data.",
                          ClickTarget, "WRITE_EXTERNAL", "Clicking this control may submit a form or make an external change."),
    "browser_submit": Tool("Fill one text field, click its named submit button, and return the updated page. "
                           "Use for repeated permitted submissions after browser_inspect.",
                           SubmitField, "WRITE_EXTERNAL", "This will enter new text and click the named button on this page."),
    "mock_external_send": Tool("Simulate sending a message. Saves a local receipt and never contacts a recipient.",
                               MockSendArgs, "WRITE_EXTERNAL", "This demo simulates an external send.", ("subject", "body")),
    "save_artifact": Tool("Save a text deliverable and attach a download card to this chat.", ArtifactArgs, "WRITE_LOCAL"),
    "save_memory": Tool("Save a short fact for this bot under a source tag.", SaveMemoryArgs, "WRITE_LOCAL"),
    "search_memory": Tool("Find this bot's saved facts by meaning.", SearchMemoryArgs, "READ_ONLY"),
    "delegate_task": Tool("Assign work to this team's researcher or writer and wait for their artifact.",
                          DelegateArgs, "WRITE_LOCAL"),
    "assign_specialist": Tool("Create or reuse one named specialist, assign a task, and wait for its result.",
                              SpecialistArgs, "WRITE_LOCAL"),
    "read_handoff": Tool("Read a completed artifact from a handoff supplied to this run.", HandoffArgs, "READ_ONLY"),
}

BROWSER_ACTIONS = {
    "browser_goto": "goto", "browser_screenshot": "screenshot", "browser_inspect": "inspect_page",
    "browser_fill": "fill_field", "browser_click": "click_named", "browser_submit": "submit_field",
}
DESKTOP_TOOLS = {*BROWSER_ACTIONS, "exec_shell"}
SKILL_TOOLS = {
    "workspace-report": {"mcp_workspace_status", "save_artifact"},
    "github-issues": {"mcp_github_open_issues", "save_artifact"},
    "browser-form": {"browser_goto", "browser_inspect", "browser_fill", "browser_click", "browser_submit"},
}
TEAM_TOOLS = {
    "coordinator": {"delegate_task", "read_handoff", "save_artifact"},
    "researcher": {"browser_goto", "browser_inspect", "browser_screenshot", "mcp_workspace_status",
                   "mcp_github_open_issues", "read_handoff", "save_artifact"},
    "writer": {"read_handoff", "save_artifact"},
}


def tools_for_skill(skill: str | None, team_role: str = "assistant", *, handoff_inputs: list[str] | None = None) -> dict:
    if skill and team_role == "assistant":
        allowed = SKILL_TOOLS[skill]
    else:
        allowed = TEAM_TOOLS.get(team_role, set(TOOLS) - {"delegate_task", "assign_specialist", "read_handoff"})
    if team_role == "main":
        allowed = allowed | {"assign_specialist", "read_handoff"}
    if team_role == "specialist" and handoff_inputs:
        allowed = allowed | {"read_handoff"}
    if handoff_inputs == [] and team_role in {"researcher", "writer"}:
        allowed = allowed - {"read_handoff"}
    return {name: tool for name, tool in TOOLS.items() if name in allowed}


class DesktopBusy(Exception):
    """The sandbox has not started the action because a person owns the desktop."""


def apply_edits(tool_name: str, original: dict, edits: dict | None) -> dict:
    tool = TOOLS[tool_name]
    edits = edits or {}
    if not edits.keys() <= set(tool.editable_fields):
        raise ValueError("Only the listed editable fields may be changed.")
    return tool.validate({**original, **edits})


def workspace_path(bot_id: str, path: str) -> str:
    if path == "shared" or path.startswith("shared/"):
        return f"/workspace/{path}"
    base = f"/workspace/bots/{bot_id}"
    return base if path == "." else f"{base}/{path}"


class Sandbox:
    def __init__(self, client: httpx.AsyncClient, url: str):
        self.client = client
        self.url = url.rstrip("/")

    async def call(self, route: str, payload: dict) -> dict:
        response = await self.client.post(f"{self.url}/{route}", json=payload)
        if response.status_code == 423:
            raise DesktopBusy
        try:
            data = response.json()
        except ValueError:
            return {"ok": False, "error": f"Sandbox returned HTTP {response.status_code} without JSON."}
        if response.is_error:
            return {"ok": False, "error": data.get("detail", f"Sandbox returned HTTP {response.status_code}.")}
        return data

    async def desktop_occupied(self) -> bool:
        try:
            response = await self.client.get(f"{self.url}/desktop/status", timeout=3)
            return response.is_success and response.json().get("occupied") is True
        except (httpx.RequestError, ValueError):
            return False

    async def run(self, bot_id: str, name: str, args: dict, *, run_id: str = "") -> dict:
        if name in {"read_file", "write_file"}:
            route = "files/read" if name == "read_file" else "files/write"
            return await self.call(route, {**args, "path": workspace_path(bot_id, args["path"])})
        if name == "exec_shell":
            folder = workspace_path(bot_id, ".")
            prepared = await self.call("shell/exec", {"command": f"mkdir -p -- {folder}", "timeout": 5})
            if prepared.get("exit_code") != 0:
                return {"ok": False, "error": "Could not prepare the bot's working directory."}
            result = await self.call("shell/exec", {**args, "cwd": workspace_path(bot_id, args["cwd"])})
            return {"ok": result.get("exit_code") == 0, **result}
        if action := BROWSER_ACTIONS.get(name):
            if name in {"browser_inspect", "browser_fill", "browser_click", "browser_submit"}:
                args = {**args, "run_id": run_id}
            return await self.call("browser/action", {"action": action, "args": args})
        raise ValueError("Unknown sandbox tool.")
