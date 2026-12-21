"""Binäres Sync-Protokoll v1 (Client-Seite).

Siehe antatime-server/src/protocol.ts: Erstes Byte = Opcode, Zahlen als
LEB128-Varint, Schlüssel 16 Byte.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from enum import IntEnum

PROTOCOL_VERSION = 1


class Op(IntEnum):
    """Opcodes."""

    HELLO = 0x01
    PUSH = 0x02
    PING = 0x04
    AUTH = 0x05
    CHANGES = 0x81
    SYNCED = 0x82
    ACK = 0x83
    PONG = 0x84
    VAULT_DELETED = 0x85
    CHALLENGE = 0x86
    AUTH_OK = 0x87
    ERROR = 0x8F


class ErrorCode(IntEnum):
    """Fehlercodes des Servers, die die Integration unterscheidet."""

    QUOTA_EXCEEDED = 7
    AUTH_REQUIRED = 8
    AUTH_FAILED = 9
    SERVER_FULL = 10


class ProtocolError(Exception):
    """Unverständliche Nachricht."""


@dataclass(frozen=True, slots=True)
class WireRecord:
    """Verschlüsselter Datensatz."""

    seq: int
    key: bytes
    data: bytes


@dataclass(frozen=True, slots=True)
class Changes:
    """Geänderte Datensätze."""

    records: list[WireRecord]


@dataclass(frozen=True, slots=True)
class Synced:
    """Nachholen abgeschlossen."""

    head_seq: int
    epoch: int | None


@dataclass(frozen=True, slots=True)
class Ack:
    """PUSH gespeichert."""

    req_id: int
    first_seq: int


@dataclass(frozen=True, slots=True)
class Pong:
    """Antwort auf PING."""


@dataclass(frozen=True, slots=True)
class VaultDeleted:
    """Die Synchronisation wurde auf einem anderen Gerät beendet."""


@dataclass(frozen=True, slots=True)
class Challenge:
    """Der Server verlangt eine Anmeldung."""

    nonce: bytes


@dataclass(frozen=True, slots=True)
class AuthOk:
    """Anmeldung angenommen."""

    proof: bytes


@dataclass(frozen=True, slots=True)
class ServerError:
    """Fehlermeldung; der Server trennt danach."""

    code: int
    message: str


type ServerMessage = (
    Changes | Synced | Ack | Pong | VaultDeleted | Challenge | AuthOk | ServerError
)


class _Reader:
    def __init__(self, buf: bytes) -> None:
        self._buf = buf
        self._pos = 0

    @property
    def done(self) -> bool:
        return self._pos >= len(self._buf)

    def take(self, count: int) -> bytes:
        end = self._pos + count
        if end > len(self._buf):
            raise ProtocolError("Nachricht zu kurz")
        out = self._buf[self._pos : end]
        self._pos = end
        return out

    def u8(self) -> int:
        return self.take(1)[0]

    def varint(self) -> int:
        result = 0
        for shift in range(0, 56, 7):
            byte = self.u8()
            result |= (byte & 0x7F) << shift
            if not byte & 0x80:
                return result
        raise ProtocolError("Zahl zu groß")

    def rest(self) -> bytes:
        return self.take(len(self._buf) - self._pos)


def decode_server_message(buf: bytes) -> ServerMessage:
    """Nachricht des Servers lesen."""
    r = _Reader(buf)
    match op := r.u8():
        case Op.CHANGES:
            return Changes(
                [
                    WireRecord(r.varint(), r.take(16), r.take(r.varint()))
                    for _ in range(r.varint())
                ]
            )
        case Op.SYNCED:
            head_seq = r.varint()
            if not r.done:
                r.varint()  # Uhrzeit des Servers
            return Synced(head_seq, None if r.done else r.varint())
        case Op.ACK:
            return Ack(r.varint(), r.varint())
        case Op.PONG:
            return Pong()
        case Op.VAULT_DELETED:
            return VaultDeleted()
        case Op.CHALLENGE:
            return Challenge(r.take(32))
        case Op.AUTH_OK:
            return AuthOk(r.take(32))
        case Op.ERROR:
            return ServerError(r.u8(), r.rest().decode(errors="replace"))
    raise ProtocolError(f"Unbekannter Opcode {op}")


def _varint(value: int) -> bytes:
    out = bytearray()
    while value >= 0x80:
        out.append(value & 0x7F | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def encode_hello(vault_id: bytes, last_seq: int) -> bytes:
    """HELLO: Änderungen ab der Sequenznummer anfordern."""
    return bytes([Op.HELLO, PROTOCOL_VERSION]) + vault_id + _varint(last_seq)


def encode_push(req_id: int, records: Iterable[tuple[bytes, bytes]]) -> bytes:
    """PUSH: Datensätze (Schlüssel, Chiffretext) hochladen."""
    items = [key + _varint(len(data)) + data for key, data in records]
    return bytes([Op.PUSH]) + _varint(req_id) + _varint(len(items)) + b"".join(items)


def encode_auth(eph_pub: bytes, mac: bytes) -> bytes:
    """AUTH: Antwort auf CHALLENGE."""
    return bytes([Op.AUTH]) + eph_pub + mac


PING = bytes([Op.PING])
