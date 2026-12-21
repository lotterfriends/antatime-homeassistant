"""Gemeinsame Fixtures.

Mit `ANTATIME_SERVER_DIR=<Klon von antatime-server>` laufen die Tests, die das
erlauben, zusätzlich gegen den echten Server (Node.js, Daten nur im RAM).
"""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import suppress
import json
import os
import socket
from typing import Any
from zoneinfo import ZoneInfo

import aiohttp
import pytest

from custom_components.antatime.crypto import SyncCrypto
from custom_components.antatime.model import Vault
from custom_components.antatime.sync import SyncClient, ws_url

from .server import FakeServer

CODE = "0123456789ABCDEFGHJKMNPQR"
BERLIN = ZoneInfo("Europe/Berlin")


@pytest.fixture(autouse=True)
def _custom_integrations(enable_custom_integrations: None) -> None:
    """Integration aus custom_components laden."""


@pytest.fixture(autouse=True)
def _no_heartbeat(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ohne Ping: aiohttp ließe nach dem Schließen einen Timer stehen."""
    monkeypatch.setattr("custom_components.antatime.sync.HEARTBEAT_S", None)


async def wait_for(check: Callable[[], Any]) -> None:
    async with asyncio.timeout(5):
        while not check():
            await asyncio.sleep(0.01)


class Phone:
    """Ein weiteres Gerät am selben Sync-Code."""

    def __init__(self, session: aiohttp.ClientSession, url: str) -> None:
        self.vault = Vault(BERLIN)
        self.client = SyncClient(
            session, ws_url(url), SyncCrypto(CODE), self.vault, None, lambda: None
        )

    async def put(self, name: str, value: Any, modified: int = 1) -> None:
        content = None if value is None else json.dumps(value)
        self.vault.apply_remote(name, modified, content)
        self.vault.records[name].pending = True
        await self.client.push()
        await wait_for(lambda: not self.vault.pending())


@pytest.fixture
async def start_server(
    aiohttp_server, socket_enabled
) -> AsyncIterator[Callable[[FakeServer], Awaitable[str]]]:
    servers: list[FakeServer] = []

    async def start(server: FakeServer) -> str:
        servers.append(server)
        return str((await aiohttp_server(server.app)).make_url("/"))

    yield start
    for server in servers:
        await server.disconnect()


@pytest.fixture
async def fake_server(start_server) -> FakeServer:
    server = FakeServer()
    server.url = await start_server(server)
    return server


@pytest.fixture(params=["fake", "real"])
async def server_url(
    request: pytest.FixtureRequest, start_server
) -> AsyncIterator[str]:
    if request.param == "fake":
        yield await start_server(FakeServer())
        return
    if not (directory := os.environ.get("ANTATIME_SERVER_DIR")):
        pytest.skip("ANTATIME_SERVER_DIR nicht gesetzt")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    process = await asyncio.create_subprocess_exec(
        "node",
        "src/main.ts",
        cwd=directory,
        env=os.environ
        | {"STORE": "memory", "WEB_DIR": "off", "HOST": "127.0.0.1", "PORT": str(port)},
        stdout=asyncio.subprocess.PIPE,
    )
    try:
        async with asyncio.timeout(10):
            while b"/health" not in await process.stdout.readline():
                pass
        yield f"http://127.0.0.1:{port}"
    finally:
        process.terminate()
        await process.communicate()


@pytest.fixture
async def new_phone(
    socket_enabled,
) -> AsyncIterator[Callable[[str], Awaitable[Phone]]]:
    tasks: list[asyncio.Task[None]] = []
    async with aiohttp.ClientSession() as session:

        async def create(url: str) -> Phone:
            phone = Phone(session, url)
            tasks.append(asyncio.create_task(phone.client.run()))
            await wait_for(lambda: phone.client.connected)
            return phone

        yield create
        for task in tasks:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
