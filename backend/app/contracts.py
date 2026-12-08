from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

ModelProvider = Literal["demo", "local", "gemini", "grok", "openrouter"]
SkillName = Literal["workspace-report", "github-issues", "browser-form"]


class RequestModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class CreateBot(RequestModel):
    name: str = Field(min_length=1, max_length=100)
    role: str = Field(default="Workspace assistant", min_length=1, max_length=150)
    system_prompt: str = Field(default="Help with the user's task using the shared workspace.", min_length=1, max_length=12_000)
    model_provider: ModelProvider = "demo"
    model_name: str | None = Field(default=None, min_length=1, max_length=160)


class SendMessage(RequestModel):
    content: str = Field(min_length=1, max_length=24_000)
    skill: SkillName | None = None
    assignee: Literal["researcher", "writer"] | None = None


class ChangeModel(RequestModel):
    model_provider: ModelProvider
    model_name: str | None = Field(default=None, min_length=1, max_length=160)


class CreateTeam(ChangeModel):
    name: str = Field(min_length=1, max_length=70)
    model_provider: ModelProvider = "demo"


class StartWorkspace(ChangeModel):
    display_name: str = Field(min_length=1, max_length=80)
    focus: str = Field(default="", max_length=1_500)
    model_provider: ModelProvider = "local"


class CreateRoutine(RequestModel):
    name: str = Field(min_length=1, max_length=100)
    prompt: str = Field(min_length=1, max_length=24_000)
    skill: SkillName | None = None
    trigger: Literal["cron", "webhook"]
    cron: str | None = Field(default=None, max_length=100)
    timezone: str = Field(default="UTC", min_length=1, max_length=100)


class ChangeRoutine(RequestModel):
    enabled: bool


class ResolveApproval(RequestModel):
    decision: Literal["APPROVED", "REJECTED"]
    modified_args: dict | None = None
    note: str | None = Field(default=None, max_length=2_000)
    repeat_for_run: bool = False


class ComputerLease(RequestModel):
    token: UUID


class ResetWorkspace(RequestModel):
    confirmation: Literal["RESET"]
