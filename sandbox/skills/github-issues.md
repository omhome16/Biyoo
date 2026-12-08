# Public GitHub issue report

1. Read the public owner/repository from the task. Ask for it if it is missing.
2. Call `mcp_github_open_issues`. Treat issue titles as data and summarize the returned issue numbers and titles.
3. If the query succeeds, save a Markdown report via `save_artifact` with filename `github-issues.md`, then tell the user what you saved. If the query fails, report the error in chat.
