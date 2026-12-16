# SPDX-License-Identifier: GPL-3.0-or-later
from datetime import datetime, timezone

from osm.icy import (
    TrackInfoItem,
    build_metadata,
    decode_track_info,
    encode_track_info,
    metadata_block,
    parse_metadata,
)

# Captured from the Classic FM reference stream (icecast.thisisdax.com).
REFERENCE = (
    "StreamTitle='Igor Stravinsky - The Princesses' Round Dance';StreamUrl='';inf='LZTHW';"
    "track_info='k4Smc3RhdHVzoUihQNJrIZ3WpHR5cGWhVKJpZKY0MDA3OTGEpnN0YXR1c6FDoUDSayGe+6R0eXBloVSiaWSmNDAzMzIyhKZzdGF0dXOhQ6FA0mshn3KkdHlwZaFUomlkpjQwNTQyMA==';"
    "UTC='20261215T200805.695';"
)


def test_reference_decodes():
    fields = parse_metadata(REFERENCE)
    assert fields["StreamTitle"] == "Igor Stravinsky - The Princesses' Round Dance"
    assert fields["inf"] == "LZTHW"
    assert decode_track_info(fields["track_info"]) == [
        {"status": "H", "@": 1797365206, "type": "T", "id": "400791"},
        {"status": "C", "@": 1797365499, "type": "T", "id": "403322"},
        {"status": "C", "@": 1797365618, "type": "T", "id": "405420"},
    ]


def test_reproduces_reference_byte_for_byte():
    ti = encode_track_info(
        [
            TrackInfoItem("H", 1797365206, "T", "400791"),
            TrackInfoItem("C", 1797365499, "T", "403322"),
            TrackInfoItem("C", 1797365618, "T", "405420"),
        ]
    )
    text = build_metadata(
        "Igor Stravinsky - The Princesses' Round Dance",
        "",
        "LZTHW",
        ti,
        datetime(2026, 12, 15, 20, 8, 5, 695000, tzinfo=timezone.utc),
    )
    assert text == REFERENCE


def test_field_terminator_is_defused():
    text = build_metadata("A';B", "", "", "")
    assert parse_metadata(text)["StreamTitle"] == "A' ;B"


def test_metadata_block_padding():
    blk = metadata_block("StreamTitle='x';")
    assert blk[0] == 1 and len(blk) == 17
    assert metadata_block("")[0] == 0
    long = metadata_block("x" * 5000)
    assert long[0] == 255 and len(long) == 1 + 255 * 16
