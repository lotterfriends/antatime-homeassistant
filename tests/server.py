"""Kleiner Sync-Server für die Tests (Protokoll wie antatime-server, nur im RAM)."""

import hashlib
import hmac
import os

from aiohttp import WSMsgType, web
from cryptography.hazmat.primitives.asymmetric.x25519 import (
    X25519PrivateKey,
    X25519PublicKey,
)

from custom_components.antatime.crypto import _AUTH_SALT, _hkdf
from custom_components.antatime.protocol import Op, _Reader, _varint


class FakeServer:
    """Ein Vault je ID; Anmeldung nur mit `private_key`."""

    def __init__(self, private_key: X25519PrivateKey | None = None) -> None:
        self.private_key = private_key
        self.vaults: dict[bytes, dict[bytes, tuple[int, bytes]]] = {}
        self.url = ""
        self.epoch = 7
        self.deleted = False
        self.connections: list[web.WebSocketResponse] = []
        self.app = web.Application()
        self.app.router.add_get("/sync", self._handle)

    async def disconnect(self) -> None:
        for ws in list(self.connections):
            await ws.close()

    async def delete(self) -> None:
        self.deleted = True
        for ws in list(self.connections):
            await ws.send_bytes(bytes([Op.VAULT_DELETED]))

    async def _handle(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        nonce = None
        if self.private_key:
            nonce = os.urandom(32)
            await ws.send_bytes(bytes([Op.CHALLENGE]) + nonce)
        self.connections.append(ws)
        vault: dict[bytes, tuple[int, bytes]] = {}
        try:
            async for msg in ws:
                assert msg.type is WSMsgType.BINARY
                r = _Reader(msg.data)
                match r.u8():
                    case Op.PING:
                        await ws.send_bytes(bytes([Op.PONG]))
                    case Op.AUTH:
                        assert self.private_key and nonce
                        public = self.private_key.public_key().public_bytes_raw()
                        eph, mac = r.take(32), r.take(32)
                        shared = self.private_key.exchange(
                            X25519PublicKey.from_public_bytes(eph)
                        )
                        key = _hkdf(shared, _AUTH_SALT, nonce + eph + public)
                        if mac != hmac.digest(key, b"client" + nonce, hashlib.sha256):
                            await ws.send_bytes(bytes([Op.ERROR, 9]) + b"falsch")
                            break
                        proof = hmac.digest(key, b"server" + nonce, hashlib.sha256)
                        await ws.send_bytes(bytes([Op.AUTH_OK]) + proof)
                        nonce = None
                    case Op.HELLO:
                        if nonce:
                            await ws.send_bytes(bytes([Op.ERROR, 8]) + b"fehlt")
                            break
                        if self.deleted:
                            await ws.send_bytes(bytes([Op.VAULT_DELETED]))
                            break
                        assert r.u8() == 1
                        vault = self.vaults.setdefault(r.take(16), {})
                        last = r.varint()
                        new = [(s, k, d) for k, (s, d) in vault.items() if s > last]
                        if new:
                            await ws.send_bytes(_changes(sorted(new)))
                        head = max((s for s, _ in vault.values()), default=0)
                        await ws.send_bytes(
                            bytes([Op.SYNCED])
                            + _varint(head)
                            + _varint(1)
                            + _varint(self.epoch)
                        )
                    case Op.PUSH:
                        req_id = r.varint()
                        first = max((s for s, _ in vault.values()), default=0) + 1
                        records = []
                        for i in range(r.varint()):
                            key = r.take(16)
                            data = r.take(r.varint())
                            vault[key] = (first + i, data)
                            records.append((first + i, key, data))
                        for other in self.connections:
                            if other is not ws:
                                await other.send_bytes(_changes(records))
                        await ws.send_bytes(
                            bytes([Op.ACK]) + _varint(req_id) + _varint(first)
                        )
        finally:
            self.connections.remove(ws)
        await ws.close()
        return ws


def _changes(records: list[tuple[int, bytes, bytes]]) -> bytes:
    return (
        bytes([Op.CHANGES])
        + _varint(len(records))
        + b"".join(_varint(s) + k + _varint(len(d)) + d for s, k, d in records)
    )
