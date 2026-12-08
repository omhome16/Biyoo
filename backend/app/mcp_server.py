import os
from itertools import islice
from pathlib import Path
from urllib.parse import quote
from uuid import UUID

import httpx
from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, Field, ValidationError

from .tools import GithubArgs

server = FastMCP("Biyoo reports")


class WorkspaceSummary(BaseModel):
    areas: list[str]


class Issue(BaseModel):
    number: int
    title: str


class GithubReport(BaseModel):
    ok: bool = True
    error: str | None = None
    repository: str | None = None
    issues: list[Issue] = Field(default_factory=list)


@server.tool()
def mcp_workspace_status() -> WorkspaceSummary:
    """List shared workspace areas and count entries in the current bot's folder and shared folder."""
    bot_id = os.getenv("BIYOO_REPORT_BOT_ID")
    folders = [("shared", Path("/workspace/shared"))]
    if bot_id:
        folders.append(("this bot's folder", Path("/workspace/bots") / str(UUID(bot_id))))
    areas = []
    for label, folder in folders:
        if folder.is_symlink() or folder.parent.is_symlink() or not folder.is_dir():
            areas.append(f"{label}: no folder yet")
            continue
        count = sum(1 for _ in islice(folder.iterdir(), 101))
        areas.append(f"{label}: {count if count <= 100 else '100+'} entries")
    return WorkspaceSummary(areas=areas)


@server.tool()
async def mcp_github_open_issues(repository: str, limit: int = 5) -> GithubReport:
    """Read recent open issues from a public GitHub repository in owner/repo format."""
    try:
        args = GithubArgs(repository=repository, limit=limit)
    except ValidationError:
        return GithubReport(ok=False, error="Provide a public repository as owner/repo and a limit from 1 to 10.")
    owner, repo = args.repository.split("/")
    if repo in {".", ".."}:
        return GithubReport(ok=False, error="Provide a valid public repository name.")
    url = f"https://api.github.com/repos/{quote(owner, safe='')}/{quote(repo, safe='')}/issues"
    try:
        async with httpx.AsyncClient(timeout=12, trust_env=False) as client:
            response = await client.get(url, params={"state": "open", "per_page": 30},
                                        headers={"Accept": "application/vnd.github+json", "User-Agent": "Biyoo"})
            response.raise_for_status()
            rows = response.json()
    except httpx.HTTPStatusError as exc:
        return GithubReport(ok=False, error=f"GitHub returned HTTP {exc.response.status_code} for this public repository.")
    except (httpx.RequestError, ValueError):
        return GithubReport(ok=False, error="GitHub did not return an issue list.")
    issues = [Issue(number=issue["number"], title=" ".join(issue["title"].split())[:240])
              for issue in rows if "pull_request" not in issue][:args.limit]
    return GithubReport(repository=args.repository, issues=issues)


if __name__ == "__main__":
    server.run(transport="stdio")
