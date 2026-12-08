from typing import TypedDict
from uuid import UUID, uuid4, uuid5

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from pydantic import ValidationError

from .artifact_formats import html_document
from .browser_approvals import repeat_scope
from .providers import Proposal, Providers
from .tools import apply_edits, tools_for_skill

MAX_TOOL_STEPS = 32
BROWSER_PAGE_STEPS = {"browser_inspect", "browser_goto", "browser_click", "browser_submit"}


class RunState(TypedDict, total=False):
    run_id: str
    bot_id: str
    provider: str
    model: str
    role: str
    system_prompt: str
    history: list[dict]
    prompt: str
    skill: str | None
    skill_text: str
    team_role: str
    specialists: list[dict]
    handoff_id: str | None
    handoff_inputs: list[str]
    assignee: str | None
    direct_assignment: bool
    original_request: str | None
    artifact_format: str | None
    rejected: bool
    incomplete: bool
    steps: list[dict]
    action: dict | None
    answer: str | None


def step_result(state: RunState, action: dict, result: dict) -> dict:
    visible = {key: value for key, value in result.items() if key != "data"}
    return {"steps": [*state["steps"], {**action, "result": visible}], "action": None}


def inputs_read(state: RunState) -> bool:
    read = {step["arguments"]["handoff_id"] for step in state["steps"]
            if step["name"] == "read_handoff" and "content" in step["result"]}
    return set(state.get("handoff_inputs", [])) <= read


def handoff_draft(state: RunState, answer: str) -> Proposal | None:
    if not state.get("handoff_id") or any(step["name"] == "save_artifact" and step["result"].get("artifact_id")
                                          for step in state["steps"]):
        return None
    if state.get("team_role") == "researcher" and any(
        step["name"] in {"mcp_workspace_status", "mcp_github_open_issues", "browser_inspect"}
        and step["result"].get("ok", True) and not step["result"].get("error")
        for step in state["steps"]
    ):
        return Proposal("save_artifact", {"filename": "research.md", "content": f"# Research notes\n\n{answer}\n"})
    if (state.get("team_role") == "writer" and (state.get("handoff_inputs") or state.get("direct_assignment"))
            and inputs_read(state)):
        if state.get("artifact_format") == "html":
            document = html_document(answer)
            return Proposal("save_artifact", {"filename": "report.html", "content": document}) if document else None
        return Proposal("save_artifact", {"filename": "team-report.md", "content": f"# Team report\n\n{answer}\n"})
    return None


def assigned_turn(state: RunState) -> str | Proposal:
    assignee = state["assignee"]
    if not state["steps"]:
        return Proposal("delegate_task", {"specialist": assignee, "task": state["prompt"]})
    result = state["steps"][-1]["result"]
    name = assignee.capitalize()
    if not result.get("ok"):
        return f"The {name} could not finish this assignment. {result.get('error') or 'See the handoff for details.'}"
    return f"The {name} finished and saved an output. {result.get('summary') or ''}".strip()


def policy(state: RunState, repeat_approval_id: str | None = None) -> dict:
    action = state["action"]
    tools = tools_for_skill(state.get("skill"), state.get("team_role", "assistant"),
                            handoff_inputs=state.get("handoff_inputs", []))
    tool = tools.get(action["name"])
    if tool is None:
        return step_result(state, action, {"error": "This tool is not registered."})
    try:
        arguments = tool.validate(action["requested_args"])
    except ValidationError:
        return step_result(state, action, {"error": "Arguments do not match the registered tool schema."})

    if action["name"] == "save_artifact" and state.get("team_role") == "writer" and not inputs_read(state):
        return step_result(state, action, {"error": "Read all assigned handoff inputs before saving the report."})
    if action["name"] == "save_artifact" and state.get("artifact_format") == "html":
        document = html_document(arguments["content"])
        if not arguments["filename"].endswith(".html") or document is None:
            return step_result(state, action, {"error": "Save a full HTML document with a .html filename for this task."})
        arguments["content"] = document
    if action["name"] in {"browser_fill", "browser_click", "browser_submit"}:
        prior = next((step for step in reversed(state["steps"]) if step["name"] in BROWSER_PAGE_STEPS), None)
        if (prior is None or prior["name"] not in {"browser_inspect", "browser_submit"}
                or prior["result"].get("url") != arguments["page_url"] or prior["result"].get("ok") is False):
            return step_result(state, action, {"error": "Call browser_inspect first and use the exact URL it returns."})
    if repeat_approval_id:
        return {"action": {**action, "arguments": arguments, "repeat_approval_id": repeat_approval_id}}
    if tool.approval_reason:
        decision = interrupt({
            "approval_id": action["id"], "tool_name": action["name"], "risk_tier": tool.risk,
            "reason": tool.approval_reason, "proposed_args": arguments, "editable_fields": list(tool.editable_fields),
            "repeat_allowed": repeat_scope(action["name"], arguments) is not None,
        })
        if decision.get("decision") == "REJECTED":
            return {**step_result(state, action, {"error": "Approval rejected."}),
                    "rejected": True,
                    "answer": f"You rejected `{action['name']}`. I ended the run at that step."}
        if decision.get("decision") != "APPROVED" or decision.get("approval_id") != action["id"]:
            raise RuntimeError("An approved decision is required for this exact tool call.")
        arguments = apply_edits(action["name"], arguments, decision.get("modified_args"))
    return {"action": {**action, "arguments": arguments}}


def stopped_answer(state: RunState, why: str) -> str:
    last = next((step for step in reversed(state["steps"]) if step["name"] != "browser_screenshot"), None)
    if last is None:
        return why
    result = last["result"]
    if result.get("error"):
        return f"{why}\n\nThe last action reported: {result['error']}"
    if result.get("submitted"):
        return f"{why}\n\nThe last recorded submission was `{result['submitted']}`."
    return f"{why}\n\nLast action: `{last['name']}`. Its result is in the run history."


def build_graph(checkpointer, providers: Providers, dispatch, token, repeat_approval):
    async def model(state: RunState) -> dict:
        if len(state["steps"]) >= MAX_TOOL_STEPS:
            return {"answer": stopped_answer(state, f"Stopped after {MAX_TOOL_STEPS} tool steps. You can ask to continue from the current state."),
                    "incomplete": True}
        draft_id = str(uuid4())

        async def emit_text(content: str):
            await token(state["bot_id"], state["run_id"], draft_id, content)

        response = assigned_turn(state) if state.get("assignee") else await providers.turn(state, emit_text)
        draft = ""
        if isinstance(response, str):
            draft = response
            response = handoff_draft(state, draft)
            if response is None:
                return {"answer": draft}
        recent = state["steps"][-2:]
        if (len(recent) == 2 and all(step["name"] == response.name and step["requested_args"] == response.arguments
                                    for step in recent) and recent[0]["result"] == recent[1]["result"]):
            return {"answer": stopped_answer(state, "Stopped because the same action returned the same result twice."),
                    "incomplete": True}
        call_id = str(uuid5(UUID(state["run_id"]), str(len(state["steps"]))))
        return {"action": {"id": call_id, "name": response.name, "requested_args": response.arguments,
                           "provider_id": response.provider_id, "provider_context": response.provider_context,
                           **({"draft_answer": draft} if draft else {})}}

    async def tool(state: RunState) -> dict:
        action = state["action"]
        result = await dispatch(state, action)
        update = step_result(state, action, result)
        if action.get("draft_answer") and result.get("artifact_id"):
            update["answer"] = action["draft_answer"]
        return update

    async def authorize(state: RunState) -> dict:
        action = state["action"]
        approval = await repeat_approval(state, action) if repeat_scope(action["name"], action["requested_args"]) else None
        return policy(state, approval)

    def after_policy(state: RunState) -> str:
        if state.get("answer") is not None:
            return END
        return "tool" if state.get("action") is not None else "model"

    builder = StateGraph(RunState)
    builder.add_node("model", model)
    builder.add_node("policy", authorize)
    builder.add_node("tool", tool)
    builder.add_edge(START, "model")
    builder.add_conditional_edges("model", lambda state: END if state.get("answer") is not None else "policy",
                                  [END, "policy"])
    builder.add_conditional_edges("policy", after_policy, [END, "tool", "model"])
    builder.add_conditional_edges("tool", lambda state: END if state.get("answer") is not None else "model",
                                  [END, "model"])
    return builder.compile(checkpointer=checkpointer)
