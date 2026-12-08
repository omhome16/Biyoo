import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
from shutil import which
from time import monotonic
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from .browser import Browser
from .files import WORKSPACE, open_parent

LEASE_SECONDS = 45
DesktopApp = Literal["browser", "files", "terminal"]
router = APIRouter(prefix="/desktop")


@dataclass
class Lease:
    bot_id: UUID
    token: UUID
    until: float


class Desktop:
    def __init__(self, browser: Browser):
        self.browser = browser
        self.lock = asyncio.Lock()
        self.lease: Lease | None = None

    @property
    def owner(self) -> Lease | None:
        if self.lease and self.lease.until > monotonic():
            return self.lease
        return None

    @asynccontextmanager
    async def automatic_action(self):
        async with self.lock:
            if self.owner:
                raise HTTPException(423, "The shared computer is under human control.")
            yield

    async def acquire(self, bot_id: UUID) -> Lease:
        if self.lock.locked() and self.owner is None:
            raise HTTPException(409, "The computer is finishing an action. Try again in a moment.")
        async with self.lock:
            if self.owner:
                raise HTTPException(409, "Someone already has control of the shared computer.")
            self.lease = Lease(bot_id, uuid4(), monotonic() + LEASE_SECONDS)
            return self.lease

    def require_owner(self, bot_id: UUID, token: UUID) -> Lease:
        lease = self.owner
        if lease is None or lease.bot_id != bot_id or lease.token != token:
            raise HTTPException(409, "Your control of the shared computer has ended.")
        return lease

    async def launch(self, bot_id: UUID, token: UUID, app: DesktopApp):
        async with self.lock:
            self.require_owner(bot_id, token)
            if app == "browser":
                await self.browser.show()
                focus = await asyncio.create_subprocess_exec("wmctrl", "-x", "-a", "chromium", stdout=asyncio.subprocess.DEVNULL,
                                                            stderr=asyncio.subprocess.DEVNULL)
                await focus.wait()
                return {"app": app}

            folder = WORKSPACE / "bots" / str(bot_id)
            with open_parent(folder / "placeholder", create=True):
                pass
            if app == "files":
                command = ["pcmanfm", "--new-win", str(folder)]
                if bus := which("dbus-run-session"):
                    command = [bus, "--", *command]
            else:
                command = ["xterm", "-T", "Biyoo Terminal", "-e", "/bin/bash", "-l"]
            process = await asyncio.create_subprocess_exec(*command, cwd=folder, stdin=asyncio.subprocess.DEVNULL,
                                                           stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
            # These are normal desktop apps. Leaving them open lets the user return to their work.
            return {"app": app, "path": str(folder), "pid": process.pid}


class OwnerRequest(BaseModel):
    bot_id: UUID


class LeaseRequest(OwnerRequest):
    token: UUID


@router.get("/status")
async def status(request: Request):
    owner = request.app.state.desktop.owner
    return {"occupied": owner is not None, "bot_id": owner.bot_id if owner else None}


@router.post("/takeover")
async def takeover(body: OwnerRequest, request: Request):
    lease = await request.app.state.desktop.acquire(body.bot_id)
    return {"token": lease.token, "expires_in": LEASE_SECONDS}


@router.post("/renew")
async def renew(body: LeaseRequest, request: Request):
    desktop = request.app.state.desktop
    async with desktop.lock:
        lease = desktop.require_owner(body.bot_id, body.token)
        lease.until = monotonic() + LEASE_SECONDS
    return {"expires_in": LEASE_SECONDS}


@router.post("/release")
async def release(body: LeaseRequest, request: Request):
    desktop = request.app.state.desktop
    async with desktop.lock:
        desktop.require_owner(body.bot_id, body.token)
        desktop.lease = None
    return {"released": True}


@router.post("/apps/{app}")
async def launch(app: DesktopApp, body: LeaseRequest, request: Request):
    return await request.app.state.desktop.launch(body.bot_id, body.token, app)
