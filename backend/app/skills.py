from pathlib import Path


SKILLS = {
    "workspace-report": "Workspace check-in",
    "github-issues": "Public GitHub issues",
    "browser-form": "Fill a web form",
}


def load_skill(name: str) -> str:
    if name not in SKILLS:
        raise ValueError("This skill is not available.")
    with (Path("/workspace/skills") / f"{name}.md").open(encoding="utf-8") as file:
        return file.read(8_000)
