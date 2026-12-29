"""A tiny, deliberately fake LDAP directory for the delta-aggregation smoke (Phase O2).

Serves just enough of LDAPv3 to exercise the Simplified-IAM LDAP connector's delta path:
simple bind, subtree search with a ``modifyTimestamp`` / ``uSNChanged`` high-water filter,
and unbind. Entries carry a ``modifyTimestamp`` so the connector's generic delta filter can
be proven live (glauth does not populate ``modifyTimestamp``, so the real directory demo
cannot demonstrate the filter path).

An HTTP admin API on a second port mutates entries (bumping ``modifyTimestamp``), removes
entries and reports how many entries each search served — mirroring the mock-entra pattern.

This is demo/mock only. It must never be reachable from the public internet.
"""

from __future__ import annotations

import asyncio
import copy
import os
import re
import threading
from datetime import UTC, datetime
from typing import Any

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

# --- LDAP BER codec (the minimal subset the connector uses) -----------------

_TAG_SEQUENCE = 0x30
_TAG_BIND_REQUEST = 0x60
_TAG_BIND_RESPONSE = 0x61
_TAG_SEARCH_REQUEST = 0x63
_TAG_SEARCH_ENTRY = 0x64
_TAG_SEARCH_DONE = 0x65
_TAG_UNBIND = 0x42
_TAG_INTEGER = 0x02
_TAG_OCTET = 0x04


def _read_length(data: bytes, offset: int) -> tuple[int, int]:
    first = data[offset]
    if first < 0x80:
        return first, offset + 1
    count = first & 0x7F
    length = int.from_bytes(data[offset + 1 : offset + 1 + count], "big")
    return length, offset + 1 + count


def _read_tlv(data: bytes, offset: int) -> tuple[int, bytes, int]:
    tag = data[offset]
    length, value_start = _read_length(data, offset + 1)
    return tag, data[value_start : value_start + length], value_start + length


def _encode_length(length: int) -> bytes:
    if length < 0x80:
        return bytes([length])
    raw = length.to_bytes((length.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(raw)]) + raw


def _tlv(tag: int, value: bytes) -> bytes:
    return bytes([tag]) + _encode_length(len(value)) + value


def _octet(value: str) -> bytes:
    return _tlv(_TAG_OCTET, value.encode())


def _integer(value: int) -> bytes:
    # BER INTEGER is signed (two's complement): a value whose high bit would be set needs a
    # leading 0x00 sign byte, otherwise the peer reads it as negative and the messageId
    # mismatch surfaces as "invalid messageId received" once the counter passes 127.
    length = max(1, (value.bit_length() + 8) // 8)
    raw = value.to_bytes(length, "big", signed=True)
    return _tlv(_TAG_INTEGER, raw)


def _enumerated(value: int) -> bytes:
    length = max(1, (value.bit_length() + 8) // 8)
    raw = value.to_bytes(length, "big", signed=True)
    return _tlv(0x0A, raw)


def _sequence(*items: bytes) -> bytes:
    return _tlv(_TAG_SEQUENCE, b"".join(items))


# --- Filter parsing (just enough to reconstruct the connector's filter string) ---


def _parse_filter(data: bytes, offset: int) -> tuple[str, int]:
    tag, value, end = _read_tlv(data, offset)
    if tag == 0xA3:  # equalityMatch
        return _parse_ava(value, "=", end)
    if tag == 0xA5:  # greaterOrEqual
        return _parse_ava(value, ">=", end)
    if tag == 0xA6:  # lessOrEqual
        return _parse_ava(value, "<=", end)
    if tag == 0xA7:  # present
        _, attr, _ = _read_tlv(value, 0)
        return f"({attr.decode()}=*)", end
    if tag == 0xA0:  # and
        sub_offset = 0
        parts: list[str] = []
        while sub_offset < len(value):
            part, sub_offset = _parse_filter(value, sub_offset)
            parts.append(part)
        return "(&" + "".join(parts) + ")", end
    if tag == 0xA1:  # or
        sub_offset = 0
        parts = []
        while sub_offset < len(value):
            part, sub_offset = _parse_filter(value, sub_offset)
            parts.append(part)
        return "(|" + "".join(parts) + ")", end
    if tag == 0xA2:  # not
        part, _ = _parse_filter(value, 0)
        return f"(!{part})", end
    return f"(filter={tag:#x})", end


def _parse_ava(value: bytes, op: str, end: int) -> tuple[str, int]:
    _, attr, after_attr = _read_tlv(value, 0)
    _, assertion, _ = _read_tlv(value, after_attr)
    return f"({attr.decode()}{op}{assertion.decode()})", end


def _extract_watermark(filter_string: str) -> str | None:
    match = re.search(r"(?:modifyTimestamp|uSNChanged)>=([^)]+)", filter_string)
    return match.group(1) if match else None


# --- The fake directory -----------------------------------------------------

_BASE_DN = "dc=corp,dc=example,dc=com"


def _entry(uid: str, cn: str, mail: str, modified: str) -> dict[str, list[str]]:
    return {
        "uid": [uid],
        "cn": [cn],
        "mail": [mail],
        "objectClass": ["posixAccount"],
        "modifyTimestamp": [modified],
    }


ENTRIES: dict[str, dict[str, list[str]]] = {
    uid: _entry(uid, cn, f"{uid}@corp.example.com", f"2024010{i}000000Z")
    for i, (uid, cn) in enumerate(
        [
            ("alice", "Alice Anderson"),
            ("bob", "Bob Brown"),
            ("carol", "Carol Clark"),
            ("dave", "Dave Davis"),
            ("erin", "Erin Evans"),
        ],
        start=1,
    )
}

SERVED: dict[str, int] = {"full": 0, "delta": 0, "id_read": 0}

# Pristine snapshot so ``/admin/reset`` can restore the directory between smoke runs.
_INITIAL_ENTRIES = copy.deepcopy(ENTRIES)


def _reset_entries() -> None:
    global ENTRIES, SERVED
    ENTRIES = copy.deepcopy(_INITIAL_ENTRIES)
    SERVED = {"full": 0, "delta": 0, "id_read": 0}


def _matches(entry: dict[str, list[str]], watermark: str | None) -> bool:
    if watermark is None:
        return True
    value = (entry.get("modifyTimestamp") or [None])[0]
    return value is not None and value >= watermark


# --- LDAP protocol server ---------------------------------------------------


def _decode_message(data: bytes) -> tuple[int, int, bytes]:
    """Return (message_id, op_tag, op_value)."""
    _, body, _ = _read_tlv(data, 0)
    _, message_id, after_id = _read_tlv(body, 0)
    op_tag, op_value, _ = _read_tlv(body, after_id)
    return int.from_bytes(message_id, "big"), op_tag, op_value


def _skip(data: bytes, offset: int) -> int:
    _, _, end = _read_tlv(data, offset)
    return end


def _handle_search(message_id: int, op_value: bytes) -> list[bytes]:
    offset = 0
    offset = _skip(op_value, offset)  # baseObject
    offset = _skip(op_value, offset)  # scope enum
    offset = _skip(op_value, offset)  # derefAliases enum
    offset = _skip(op_value, offset)  # sizeLimit integer
    offset = _skip(op_value, offset)  # timeLimit integer
    offset = _skip(op_value, offset)  # typesOnly boolean
    filter_string, offset = _parse_filter(op_value, offset)
    attributes: list[str] = []
    if offset < len(op_value):
        _, attr_list, _ = _read_tlv(op_value, offset)
        aoff = 0
        while aoff < len(attr_list):
            _, attr, aoff = _read_tlv(attr_list, aoff)
            attributes.append(attr.decode())
    watermark = _extract_watermark(filter_string)
    results: list[bytes] = []
    for uid, entry in ENTRIES.items():
        if not _matches(entry, watermark):
            continue
        dn = f"cn={entry['cn'][0]},{_BASE_DN}"
        results.append(_entry_response(message_id, dn, entry))
    if watermark is not None:
        SERVED["delta"] += len(results)
    elif "modifyTimestamp" in attributes and len(attributes) <= 4:
        SERVED["id_read"] += len(results)
    else:
        SERVED["full"] += len(results)
    return results


def _entry_response(message_id: int, dn: str, entry: dict[str, list[str]]) -> bytes:
    attrs = b"".join(
        _sequence(_octet(name) + _tlv(0x31, b"".join(_octet(value) for value in values)))
        for name, values in entry.items()
    )
    protocol_op = _tlv(_TAG_SEARCH_ENTRY, _octet(dn) + _sequence(attrs))
    return _sequence(_integer(message_id) + protocol_op)


def _search_done(message_id: int) -> bytes:
    done = _tlv(_TAG_SEARCH_DONE, _enumerated(0) + _octet("") + _octet(""))
    return _sequence(_integer(message_id) + done)


def _bind_response(message_id: int) -> bytes:
    response = _tlv(_TAG_BIND_RESPONSE, _enumerated(0) + _octet("") + _octet(""))
    return _sequence(_integer(message_id) + response)


async def _ldap_server_loop(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while True:
            try:
                first = await reader.readexactly(1)
                length_bytes = await reader.readexactly(1)
                length = length_bytes[0]
                extra = b""
                if length & 0x80:
                    count = length & 0x7F
                    extra = await reader.readexactly(count)
                    length = int.from_bytes(extra, "big")
                rest = await reader.readexactly(length)
                data = first + length_bytes + extra + rest
            except (asyncio.IncompleteReadError, ConnectionError):
                return
            try:
                message_id, op_tag, op_value = _decode_message(data)
            except Exception as exc:  # pragma: no cover - debug aid
                print(f"[mock-ldap] decode error: {exc!r}", flush=True)
                return
            if op_tag == _TAG_BIND_REQUEST:
                writer.write(_bind_response(message_id))
            elif op_tag == _TAG_SEARCH_REQUEST:
                try:
                    results = _handle_search(message_id, op_value)
                except Exception as exc:  # pragma: no cover - debug aid
                    print(f"[mock-ldap] search error: {exc!r}", flush=True)
                    return
                for entry in results:
                    writer.write(entry)
                writer.write(_search_done(message_id))
            elif op_tag == _TAG_UNBIND:
                await writer.drain()
                return
            await writer.drain()
    finally:
        try:
            writer.close()
            await writer.wait_closed()
        except Exception:
            pass


async def _run_ldap(host: str, port: int) -> None:
    server = await asyncio.start_server(_ldap_server_loop, host, port)
    async with server:
        await server.serve_forever()


def _start_ldap_thread(host: str, port: int) -> None:
    def runner() -> None:
        asyncio.run(_run_ldap(host, port))

    thread = threading.Thread(target=runner, daemon=True)
    thread.start()


# --- HTTP admin API ---------------------------------------------------------

app = FastAPI(title="mock-ldap", docs_url=None, redoc_url=None)


def _now_generalized() -> str:
    return datetime.now(UTC).strftime("%Y%m%d%H%M%SZ")


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok", "service": "mock-ldap"}


@app.post("/admin/entries/{uid}/touch")
async def touch(uid: str, request: Request) -> dict[str, Any]:
    if uid not in ENTRIES:
        return JSONResponse(status_code=404, content={"detail": "no such entry"})
    body = await request.json()
    for key, value in body.items():
        ENTRIES[uid][key] = [value]
    ENTRIES[uid]["modifyTimestamp"] = [_now_generalized()]
    dn = f"cn={ENTRIES[uid]['cn'][0]},{_BASE_DN}"
    return {"ok": True, "uid": uid, "dn": dn}


@app.delete("/admin/entries/{uid}")
async def remove(uid: str) -> dict[str, Any]:
    if uid not in ENTRIES:
        return JSONResponse(status_code=404, content={"detail": "no such entry"})
    dn = f"cn={ENTRIES[uid]['cn'][0]},{_BASE_DN}"
    ENTRIES.pop(uid)
    return {"ok": True, "uid": uid, "dn": dn}


@app.post("/admin/entries")
async def add(request: Request) -> dict[str, Any]:
    body = await request.json()
    uid = body["uid"]
    ENTRIES[uid] = _entry(
        uid, body.get("cn", uid), body.get("mail", f"{uid}@corp.example.com"), _now_generalized()
    )
    return {"ok": True, "uid": uid}


@app.get("/admin/stats")
async def stats() -> dict[str, Any]:
    return {**SERVED, "entries": len(ENTRIES)}


@app.post("/admin/reset")
async def reset() -> dict[str, Any]:
    _reset_entries()
    return {"ok": True, "entries": len(ENTRIES)}


if __name__ == "__main__":
    ldap_host = os.environ.get("LDAP_HOST", "0.0.0.0")
    ldap_port = int(os.environ.get("LDAP_PORT", "389"))
    _start_ldap_thread(ldap_host, ldap_port)
    uvicorn.run(app, host="0.0.0.0", port=8080)
