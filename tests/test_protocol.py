"""Verschlüsselung und Protokoll; die festen Werte stammen vom Widget (Node.js)."""

from cryptography.exceptions import InvalidTag
import pytest

from custom_components.antatime import protocol as p
from custom_components.antatime.crypto import (
    SyncCrypto,
    decode_server_key,
    normalize_code,
)
from custom_components.antatime.sync import ws_url

from .conftest import CODE


def test_crypto_matches_widget() -> None:
    c = SyncCrypto(CODE)
    assert c.vault_id.hex() == "2415ad730697d4a7bb9f01f54f58e649"
    key = c.record_key("s:abc")
    assert key.hex() == "04f22e96d9b9ba53dbe30ad3c02599f8"
    box = bytes.fromhex(
        "40ccf75e588303492ba222cb75747ad92701b9ab6b440111c65823076bf80f7012b6"
    )
    assert c.decrypt(box, key).decode() == "hallö"
    assert c.decrypt(c.encrypt(b"x", key), key) == b"x"
    with pytest.raises(InvalidTag):
        c.decrypt(box, c.record_key("s:xyz"))
    with pytest.raises(ValueError):
        c.decrypt(b"kurz", key)


def test_codes_and_keys() -> None:
    assert normalize_code("abcde-fghjk-mnpqr-stvwx-yz0o1") == (
        "ABCDEFGHJKMNPQRSTVWXYZ001"
    )
    assert normalize_code("zu kurz") is None
    key = decode_server_key(
        "4yyx-7twy-w339-s6ch-bmjn-kb2n-csbx-k7wc-3zgq-639q-cz43-k2y2-wgs0"
    )
    assert key and key.hex() == (
        "27bdd3eb9ee0c69c99915d2559ac556657d99f8c1fe1730d3767c8398bc2e432"
    )
    assert decode_server_key("O" * 52) == bytes(32)
    assert decode_server_key("0" * 51 + "1") is None


def test_frames() -> None:
    vault, key = bytes([7] * 16), bytes([1] * 16)
    assert p.encode_hello(vault, 300) == b"\x01\x01" + vault + b"\xac\x02"
    assert p.encode_push(5, [(key, b"\x09\x08")]) == (
        b"\x02\x05\x01" + key + b"\x02\x09\x08"
    )
    decode = p.decode_server_message
    assert decode(b"\x81\x01\x80\x01" + key + b"\x02\x05\x06") == p.Changes(
        [p.WireRecord(128, key, b"\x05\x06")]
    )
    assert decode(b"\x82\x04") == p.Synced(4, None)
    assert decode(b"\x82\x04\x09\x00") == p.Synced(4, 0)
    assert decode(b"\x83\x02\x0a") == p.Ack(2, 10)
    assert decode(b"\x8f\x04zu") == p.ServerError(4, "zu")
    for broken in (b"", b"\x81\x01\x01", b"\x42", b"\x86\x01\x02"):
        with pytest.raises(p.ProtocolError):
            decode(broken)


def test_ws_url() -> None:
    assert str(ws_url("antatime.de")) == "wss://antatime.de/sync"
    assert str(ws_url("http://localhost:8080/")) == "ws://localhost:8080/sync"
    assert str(ws_url("https://example.org/zeit/")) == "wss://example.org/zeit/sync"
    assert str(ws_url("https://example.org/sync")) == "wss://example.org/sync"
    for bad in ("ftp://example.org", "https://", ""):
        with pytest.raises(ValueError):
            ws_url(bad)
