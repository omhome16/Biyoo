import logging
from contextlib import asynccontextmanager
from uuid import UUID

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeout
from playwright.async_api import async_playwright
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from .browser import Browser, BrowserAction
from .desktop import Desktop, router as desktop_routes
from .files import MAX_FILE_BYTES, WorkspaceError, purge_workspace, read_file, workspace_path, write_file
from .shell import execute

logger = logging.getLogger("uvicorn.error")


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with async_playwright() as playwright:
        browser = Browser(playwright)
        app.state.browser = browser
        app.state.desktop = Desktop(browser)
        await browser.start()
        try:
            yield
        finally:
            await browser.close()


app = FastAPI(title="Biyoo Sandbox", lifespan=lifespan)
app.include_router(desktop_routes)


class ShellRequest(BaseModel):
    command: str = Field(min_length=1, max_length=32_768)
    cwd: str = Field(default="/workspace", min_length=1, max_length=4_096)
    timeout: int = Field(default=30, ge=1, le=60)


class FileRequest(BaseModel):
    path: str = Field(min_length=1, max_length=4_096)


class WriteRequest(FileRequest):
    content: str = Field(max_length=MAX_FILE_BYTES)


class PurgeRequest(BaseModel):
    reset: bool
    bot_ids: list[UUID]
    handoff_ids: list[UUID]


@app.exception_handler(WorkspaceError)
async def invalid_path(_request: Request, error: WorkspaceError):
    return JSONResponse(status_code=400, content={"detail": str(error)})


@app.exception_handler(FileNotFoundError)
async def missing_path(_request: Request, _error: FileNotFoundError):
    return JSONResponse(status_code=404, content={"detail": "Workspace path does not exist."})


@app.exception_handler(PermissionError)
async def inaccessible_path(_request: Request, _error: PermissionError):
    return JSONResponse(status_code=403, content={"detail": "Workspace path is inaccessible."})


@app.get("/health")
async def health(request: Request):
    if request.app.state.browser.context is None:
        raise HTTPException(503, "Chromium is not running.")
    return {"status": "ok"}


@app.post("/shell/exec")
async def shell(body: ShellRequest, request: Request):
    if "\0" in body.command:
        raise HTTPException(400, "A shell command cannot contain a null byte.")
    async with request.app.state.desktop.automatic_action():
        return await run_in_threadpool(execute, body.command, body.cwd, body.timeout)


@app.post("/files/read")
def get_file(body: FileRequest):
    path = workspace_path(body.path)
    return {"path": str(path), "content": read_file(path)}


@app.post("/files/write")
def put_file(body: WriteRequest):
    path = workspace_path(body.path)
    size = write_file(path, body.content)
    logger.info("Workspace file written: %r (%d bytes)", str(path), size)
    return {"path": str(path), "size_bytes": size}


@app.post("/files/purge")
async def purge_files(body: PurgeRequest, request: Request):
    async with request.app.state.desktop.automatic_action():
        await run_in_threadpool(purge_workspace, body.reset, body.bot_ids, body.handoff_ids)
    return {"purged": True}


@app.post("/browser/action")
async def browser_action(action: BrowserAction, request: Request):
    try:
        async with request.app.state.desktop.automatic_action():
            return await request.app.state.browser.perform(action)
    except PlaywrightTimeout as exc:
        raise HTTPException(504, str(exc)) from exc
    except PlaywrightError as exc:
        raise HTTPException(502, str(exc)) from exc
