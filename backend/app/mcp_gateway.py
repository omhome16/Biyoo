import asyncio
import sys
from contextlib import asynccontextmanager

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from .tools import Arguments, GithubArgs, TOOLS, Tool

READ_TOOLS = {"mcp_workspace_status": Arguments, "mcp_github_open_issues": GithubArgs}


@asynccontextmanager
async def session(bot_id: str = ""):
    server = StdioServerParameters(command=sys.executable, args=["-m", "app.mcp_server"],
                                   env={"BIYOO_REPORT_BOT_ID": bot_id})
    async with asyncio.timeout(25), stdio_client(server) as (read, write), ClientSession(read, write) as client:
        await client.initialize()
        yield client


async def discover():
    async with session() as client:
        tools = await client.list_tools()
    for remote in tools.tools:
        if schema := READ_TOOLS.get(remote.name):
            TOOLS[remote.name] = Tool(remote.description or remote.name, schema, "READ_ONLY",
                                      discovered_schema=remote.inputSchema)


async def call_tool(bot_id: str, name: str, arguments: dict) -> dict:
    try:
        async with session(bot_id) as client:
            result = await client.call_tool(name, arguments)
        if not result.isError and isinstance(result.structuredContent, dict):
            return result.structuredContent
    except (TimeoutError, OSError, ExceptionGroup):
        return {"ok": False, "error": "The local MCP server could not complete the tool call."}
    return {"ok": False, "error": "The MCP tool did not return a structured result."}
