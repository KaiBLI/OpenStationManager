# SPDX-License-Identifier: GPL-3.0-or-later
"""ICY in-stream metadata in the layout the PAD service (ODCC) consumes.

Observed reference (Global/DAX "Classic FM" stream), one block every
``icy-metaint`` (8000) bytes of audio::

    StreamTitle='Igor Stravinsky - The Princesses' Round Dance';StreamUrl='';
    inf='LZTHW';track_info='k4Smc3RhdHVz...';UTC='20261215T200805.695';

``track_info`` is base64-encoded MessagePack: an array of maps, one for the
item on air followed by the next items, each with keys in this order::

    {"status": "H", "@": 1797365206, "type": "T", "id": "400791"}

* ``status`` - ``H`` for the item on air, ``C`` for upcoming items
* ``@``      - unix time the item started / is expected to start
* ``type``   - item type (``T`` = track)
* ``id``     - catalogue identifier of the item

Values are written unescaped, exactly as the reference does (an apostrophe in
a title stays as-is); only the sequence ``';`` is defused because it would end
the field early for any parser.
"""
from __future__ import annotations

import base64
import struct
from dataclasses import dataclass
from datetime import datetime, timezone

import msgpack

MAX_BLOCK = 255 * 16


@dataclass
class TrackInfoItem:
    status: str
    start: float  # unix time
    type: str
    id: str


def _pack_str(s: str) -> bytes:
    b = s.encode("utf-8")
    n = len(b)
    if n < 32:
        return bytes([0xA0 | n]) + b
    if n < 256:
        return b"\xd9" + bytes([n]) + b
    return b"\xda" + struct.pack(">H", n) + b


def _pack_int(v: int) -> bytes:
    # The reference encoder writes timestamps as signed 32-bit (0xd2) even
    # though they are positive; a stock msgpack library would choose uint32
    # (0xce).  Match it byte-for-byte.
    if 0 <= v < 128:
        return bytes([v])
    if -(2**31) <= v < 2**31:
        return b"\xd2" + struct.pack(">i", v)
    return b"\xd3" + struct.pack(">q", v)


def encode_track_info(items: list[TrackInfoItem]) -> str:
    out = bytearray()
    n = len(items)
    out += bytes([0x90 | n]) if n < 16 else b"\xdc" + struct.pack(">H", n)
    for i in items:
        out.append(0x84)  # map of 4, keys in reference order
        out += _pack_str("status") + _pack_str(i.status)
        out += _pack_str("@") + _pack_int(int(i.start))
        out += _pack_str("type") + _pack_str(i.type)
        out += _pack_str("id") + _pack_str(str(i.id))
    return base64.b64encode(bytes(out)).decode("ascii")


def decode_track_info(value: str) -> list[dict]:
    return msgpack.unpackb(base64.b64decode(value), raw=False)


def _clean(value: str) -> str:
    value = value.replace("\r", " ").replace("\n", " ").replace("\0", "")
    while "';" in value:
        value = value.replace("';", "' ;")
    return value


def format_utc(now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    now = now.astimezone(timezone.utc)
    return now.strftime("%Y%m%dT%H%M%S") + f".{now.microsecond // 1000:03d}"


def build_metadata(
    stream_title: str,
    stream_url: str = "",
    inf: str = "",
    track_info: str = "",
    now: datetime | None = None,
) -> str:
    return (
        f"StreamTitle='{_clean(stream_title)}';"
        f"StreamUrl='{_clean(stream_url)}';"
        f"inf='{_clean(inf)}';"
        f"track_info='{track_info}';"
        f"UTC='{format_utc(now)}';"
    )


def metadata_block(text: str) -> bytes:
    """Encode a metadata string as an ICY block (length byte + padded body)."""
    raw = text.encode("utf-8")
    if len(raw) > MAX_BLOCK:
        raw = raw[:MAX_BLOCK]
    blocks = (len(raw) + 15) // 16
    return bytes([blocks]) + raw.ljust(blocks * 16, b"\0")


def parse_metadata(text: str) -> dict[str, str]:
    """Parse a metadata string (tolerates apostrophes inside values)."""
    out: dict[str, str] = {}
    pos = 0
    while pos < len(text):
        eq = text.find("='", pos)
        if eq < 0:
            break
        key = text[pos:eq]
        end = text.find("';", eq + 2)
        if end < 0:
            end = len(text)
        out[key] = text[eq + 2 : end]
        pos = end + 2
    return out
