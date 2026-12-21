"""Verbindung zum Sync-Server: Anmeldung, Abgleich, Neuverbinden."""

import asyncio
from collections.abc import Callable
from enum import StrEnum
import hmac
import random

from aiohttp import (
    ClientError,
    ClientSession,
    ClientWebSocketResponse,
    ClientWSTimeout,
    WSMsgType,
)
from cryptography.exceptions import InvalidTag
from yarl import URL

from .const import LOGGER
from .crypto import OVERHEAD, SyncCrypto, answer_challenge
from .model import Vault, parse_payload
from .protocol import (
    PING,
    Ack,
    AuthOk,
    Challenge,
    Changes,
    ErrorCode,
    Pong,
    ProtocolError,
    ServerError,
    ServerMessage,
    Synced,
    VaultDeleted,
    WireRecord,
    decode_server_message,
    encode_auth,
    encode_hello,
    encode_push,
)

# Wie in der App: Zu große Datensätze ließen den ganzen PUSH scheitern.
MAX_RECORD_BYTES = 16 * 1024
MAX_PER_PUSH = 500
CONNECT_TIMEOUT_S = 15
RETRY_S = (1, 2, 5, 10, 30, 60)
# Nach Fehlern, die sich nicht von selbst beheben (Server voll, Schlüssel).
BLOCKED_RETRY_S = 300
HEARTBEAT_S = 20
# Größer als jede Sequenznummer: Der Server schickt dann nur SYNCED.
_NO_RECORDS_SEQ = 2**53 - 1


class Problem(StrEnum):
    """Gründe, aus denen der Server die Integration nicht hereinlässt."""

    KEY_REQUIRED = "key_required"
    KEY_WRONG = "key_wrong"
    KEY_UNUSED = "key_unused"
    SERVER_UNVERIFIED = "server_unverified"
    SERVER_FULL = "server_full"
    QUOTA = "quota"
    DELETED = "deleted"

    @property
    def needs_user(self) -> bool:
        """Lässt es sich nur mit anderen Zugangsdaten beheben?"""
        return self not in (Problem.SERVER_FULL, Problem.QUOTA)


_ERROR_PROBLEMS = {
    ErrorCode.QUOTA_EXCEEDED: Problem.QUOTA,
    ErrorCode.AUTH_REQUIRED: Problem.KEY_REQUIRED,
    ErrorCode.AUTH_FAILED: Problem.KEY_WRONG,
    ErrorCode.SERVER_FULL: Problem.SERVER_FULL,
}

# Fehler einer Verbindung, nach denen ein neuer Versuch lohnt.
CONNECTION_ERRORS = (ClientError, OSError, TimeoutError, ProtocolError)


class SyncProblem(Exception):
    """Der Server lässt uns nicht herein."""

    def __init__(self, problem: Problem) -> None:
        """Fehler mit Grund."""
        super().__init__(problem.value)
        self.problem = problem


def ws_url(url: str) -> URL:
    """`https://host[/pfad]` → `wss://host[/pfad]/sync` (wie die App).

    Wirft `ValueError` bei einer ungültigen Adresse.
    """
    text = url.strip()
    if "://" not in text:
        text = f"https://{text}"
    parsed = URL(text)
    scheme = {"http": "ws", "https": "wss"}.get(parsed.scheme, parsed.scheme)
    if scheme not in ("ws", "wss") or not parsed.host:
        raise ValueError(f"Ungültige Adresse: {url}")
    path = parsed.path.rstrip("/")
    if not path.endswith("/sync"):
        path += "/sync"
    return parsed.with_scheme(scheme).with_path(path)


class _Connection:
    """Eine WebSocket-Verbindung, bis zum HELLO angemeldet."""

    def __init__(self, ws: ClientWebSocketResponse) -> None:
        self._ws = ws

    @classmethod
    async def open(
        cls,
        session: ClientSession,
        url: URL,
        crypto: SyncCrypto,
        last_seq: int,
        server_key: bytes | None,
    ) -> _Connection:
        """Verbinden, bei Bedarf anmelden und HELLO senden."""
        async with asyncio.timeout(CONNECT_TIMEOUT_S):
            ws = await session.ws_connect(
                url,
                heartbeat=HEARTBEAT_S,
                # Beim ersten Abgleich kommen bis zu 500 × 16 KB am Stück.
                max_msg_size=0,
                timeout=ClientWSTimeout(ws_close=2),
            )
            conn = cls(ws)
            try:
                if server_key is not None:
                    await conn._login(server_key)
                await conn.send(encode_hello(crypto.vault_id, last_seq))
            except BaseException:
                await conn.close()
                raise
        return conn

    async def _login(self, server_key: bytes) -> None:
        # Der Server schickt von sich aus eine CHALLENGE. Das PING zeigt, ob er
        # überhaupt eine Anmeldung kennt: Kommt zuerst PONG, verwendet er
        # keinen Schlüssel.
        await self.send(PING)
        proof: bytes | None = None
        while True:
            match await self.receive():
                case Challenge(nonce):
                    try:
                        answer = answer_challenge(server_key, nonce)
                    except ValueError as err:
                        raise SyncProblem(Problem.KEY_WRONG) from err
                    proof = answer.proof
                    await self.send(encode_auth(answer.eph_pub, answer.mac))
                case AuthOk(got) if proof is not None:
                    if not hmac.compare_digest(got, proof):
                        raise SyncProblem(Problem.SERVER_UNVERIFIED)
                    return
                case Pong() if proof is None:
                    raise SyncProblem(Problem.KEY_UNUSED)

    async def send(self, frame: bytes) -> None:
        await self._ws.send_bytes(frame)

    async def receive(self) -> ServerMessage:
        """Nächste Nachricht; Fehler des Servers werden zu Ausnahmen."""
        while True:
            msg = await self._ws.receive()
            if msg.type is WSMsgType.BINARY:
                break
            if msg.type is not WSMsgType.TEXT:
                raise ConnectionResetError("Verbindung beendet")
        message = decode_server_message(msg.data)
        if isinstance(message, VaultDeleted):
            raise SyncProblem(Problem.DELETED)
        if isinstance(message, ServerError):
            if problem := _ERROR_PROBLEMS.get(message.code):
                raise SyncProblem(problem)
            raise ProtocolError(f"Fehler {message.code}: {message.message}")
        return message

    async def close(self) -> None:
        await self._ws.close()


async def async_check(
    session: ClientSession, url: URL, crypto: SyncCrypto, server_key: bytes | None
) -> bool:
    """Zugangsdaten prüfen; gibt zurück, ob es unter dem Sync-Code Daten gibt."""
    conn = await _Connection.open(session, url, crypto, _NO_RECORDS_SEQ, server_key)
    try:
        async with asyncio.timeout(CONNECT_TIMEOUT_S):
            while True:
                message = await conn.receive()
                if isinstance(message, Synced):
                    return message.head_seq > 0
    finally:
        await conn.close()


class SyncClient:
    """Hält den Stand mit dem Server abgeglichen.

    Holt Änderungen nach, übernimmt Live-Änderungen und lädt eigene hoch.
    """

    def __init__(
        self,
        session: ClientSession,
        url: URL,
        crypto: SyncCrypto,
        vault: Vault,
        server_key: bytes | None,
        on_change: Callable[[], None],
    ) -> None:
        """Client einrichten; `run` stellt die Verbindung her."""
        self._session = session
        self._url = url
        self._crypto = crypto
        self._vault = vault
        self._server_key = server_key
        self._on_change = on_change
        self._conn: _Connection | None = None
        self._inflight: tuple[int, list[tuple[str, int]]] | None = None
        self._req_id = 0
        self._attempt = 0
        # Abgleich abgeschlossen, Verbindung steht.
        self.connected = False
        # Warum uns der Server nicht hereinlässt.
        self.problem: Problem | None = None

    async def run(self) -> None:
        """Verbunden bleiben, bis die Synchronisation beendet wird."""
        while True:
            try:
                await self._sync()
                continue  # Vault neu angelegt: sofort von vorn.
            except SyncProblem as err:
                if err.problem != self.problem:
                    LOGGER.warning("Sync-Server: %s", err.problem)
                self.problem = err.problem
            except CONNECTION_ERRORS as err:
                # Nur den ersten Fehlschlag melden, nicht jeden weiteren Versuch.
                level = LOGGER.info if self._attempt == 0 else LOGGER.debug
                level("Keine Verbindung zum Sync-Server: %r", err)
            finally:
                self.connected = False
                self._conn = None
                self._inflight = None
            if self.problem is Problem.DELETED:
                self._vault.clear()
                self._on_change()
                return
            self._on_change()
            if self.problem:
                delay = BLOCKED_RETRY_S
            else:
                delay = RETRY_S[min(self._attempt, len(RETRY_S) - 1)]
                self._attempt += 1
            await asyncio.sleep(delay * random.uniform(0.75, 1.25))

    async def _sync(self) -> None:
        """Eine Verbindung bedienen; endet nur, wenn der Vault neu angelegt wurde."""
        conn = await _Connection.open(
            self._session, self._url, self._crypto, self._vault.seq, self._server_key
        )
        self._conn = conn
        try:
            while True:
                match await conn.receive():
                    case Changes(records):
                        self._apply(records)
                        self._on_change()
                    case Synced(epoch=epoch):
                        if epoch is not None:
                            if self._vault.epoch not in (None, epoch):
                                # Die Sequenznummern beginnen von vorn.
                                self._vault.reset_remote(epoch)
                                return
                            self._vault.epoch = epoch
                        self._attempt = 0
                        self.problem = None
                        self.connected = True
                        self._on_change()
                    case Ack(req_id, first_seq):
                        if not self._inflight or self._inflight[0] != req_id:
                            continue
                        sent = self._inflight[1]
                        self._inflight = None
                        self._vault.acked(sent)
                        # Alle kleineren Nummern hat der Server vorher zugestellt.
                        last = first_seq + len(sent) - 1
                        self._vault.seq = max(self._vault.seq, last)
                        self._on_change()
                    case _:
                        continue
                await self.push()
        finally:
            await conn.close()

    async def push(self) -> None:
        """Eigene Änderungen hochladen, soweit gerade möglich.

        Ohne Verbindung bleiben sie vorgemerkt und gehen beim nächsten Abgleich
        hinaus.
        """
        if not self._conn or not self.connected or self._inflight:
            return
        records: list[tuple[bytes, bytes]] = []
        sent: list[tuple[str, int]] = []
        for name in self._vault.pending()[:MAX_PER_PUSH]:
            plain = self._vault.payload(name).encode()
            if len(plain) + OVERHEAD > MAX_RECORD_BYTES:
                continue
            key = self._crypto.record_key(name)
            records.append((key, self._crypto.encrypt(plain, key)))
            sent.append((name, self._vault.records[name].modified))
        if not records:
            return
        self._req_id += 1
        self._inflight = (self._req_id, sent)
        try:
            await self._conn.send(encode_push(self._req_id, records))
        except CONNECTION_ERRORS as err:
            # Die Empfangsschleife bemerkt den Abbruch und verbindet neu.
            LOGGER.debug("Änderung nicht gesendet: %r", err)

    def _apply(self, records: list[WireRecord]) -> None:
        for record in records:
            try:
                plain = self._crypto.decrypt(record.data, record.key).decode()
                name, modified, content = parse_payload(plain)
                if self._crypto.record_key(name) != record.key:
                    raise ValueError("Schlüssel passt nicht")
                self._vault.apply_remote(name, modified, content)
            except (ValueError, InvalidTag) as err:
                LOGGER.warning("Datensatz %s übersprungen: %r", record.seq, err)
            self._vault.seq = max(self._vault.seq, record.seq)
