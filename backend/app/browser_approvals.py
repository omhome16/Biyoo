import json
from urllib.parse import urlsplit

from .db import one


def repeat_scope(tool_name: str, arguments: dict) -> dict | None:
    if tool_name != "browser_submit":
        return None
    scope = {key: arguments.get(key) for key in ("page_url", "label", "button")}
    if not all(isinstance(value, str) and value for value in scope.values()):
        return None
    try:
        url = urlsplit(scope["page_url"])
        if url.scheme in {"http", "https"} and url.hostname and not url.username and not url.password:
            return scope
    except ValueError:
        pass
    return None


async def matching_approval(connection, bot_id, run_id, tool_name, arguments, *, exclude):
    scope = repeat_scope(tool_name, arguments)
    if scope is None:
        return None
    return await one(connection, """
        SELECT id FROM approval_requests
        WHERE run_id = :run AND bot_id = :bot AND tool_name = :tool AND status = 'APPROVED' AND id <> :exclude
          AND repeat_for_run AND proposed_args @> CAST(:scope AS jsonb)
        ORDER BY resolved_at, id LIMIT 1
    """, run=run_id, bot=bot_id, tool=tool_name, scope=json.dumps(scope), exclude=exclude)
