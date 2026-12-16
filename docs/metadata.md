# PAD metadata format

OpenStationManager (OSM) sends now-playing data in the MP3 stream as ICY
in-stream metadata. The layout matches the Global/DAX streams that the PAD
service (ODCC) already reads, so ODCC can build the DLS+ text and pick album
artwork the same way it does for those streams.

## How the format was worked out

We captured the public Classic FM stream
(`http://icecast.thisisdax.com/ClassicFMMP3`) for 15 minutes on 2026-12-15,
across several track changes and the links between them. No ODCC code or
documentation was used. `backend/tests/test_icy.py` checks that OSM rebuilds
a captured block byte for byte.

## Transport

| Header | Value |
|---|---|
| `content-type` | `audio/mpeg` (128 kbit/s, 44.1 kHz, stereo) |
| `icy-metaint` | `8000` (sent only if the client asks with `Icy-MetaData: 1`) |
| `icy-name` / `icy-description` / `icy-genre` / `icy-br` / `icy-url` / `ice-audio-info` | from `[station]` / `[stream]` |

A metadata block follows every 8000 bytes of audio. The full block is resent
every time, even when nothing has changed; only the `UTC` field moves on.

## Block layout

```
StreamTitle='<artist> - <title>';StreamUrl='<url>';inf='<code>';track_info='<base64>';UTC='YYYYMMDDTHHMMSS.mmm';
```

| Field | Meaning |
|---|---|
| `StreamTitle` | `title_format` (default `{artist} - {title}`) while music plays; empty while a jingle, link or bulletin plays (`non_music_title = "empty"`) |
| `StreamUrl` | Empty by default, as in the reference stream: ODCC fetches artwork from its own sources. Set `stream_url = "artwork"` to send a cover-art URL (`<public_url>/art/<media id>`) for other consumers |
| `inf` | Fixed station code from `[metadata] inf`. Its meaning in the reference stream (`LZTHW`) is unknown, so it is passed through as-is |
| `track_info` | Base64 MessagePack array (see below) |
| `UTC` | Time the block was sent, in UTC, to the millisecond |

Values are not escaped: an apostrophe in a title stays as-is, just as in the
reference (`'Adam lay y-bounden'`). The only change OSM makes is to turn `';`
into `' ;`, because `';` would end the field early.

## `track_info`

Each element is a map with exactly these keys, in this order:

```json
{"status": "H", "@": 1797365206, "type": "T", "id": "400791"}
```

| Key | Meaning |
|---|---|
| `status` | `H` = on air now, `C` = coming next |
| `@` | Unix start time: the actual start for `H`, the current estimate for `C` (estimates are updated as timing drifts) |
| `type` | Item type code. Music is `T`. Codes for other types are in `[metadata] type_codes` |
| `id` | Catalogue id. This is the media item's **PAD track id** (Library → edit) if set, otherwise OSM's internal id |

Timestamps are packed as **signed int32** (`0xd2`), as the reference does.
A stock MessagePack library would write uint32 (`0xce`) instead.

Behaviour copied from the reference:

* While a music item plays: `[H, C, C]`, i.e. the item on air plus the next
  two music items.
* While a non-music item plays: `[C, C]`. The `H` entry is dropped and
  `StreamTitle` is empty.
* Jingles, stings, adverts and bulletins are never listed as upcoming.
  `[metadata] music_types` (default `["song"]`) sets what counts as music.

## Artwork and extra data for ODCC

* `GET /art/<media id>` returns the cover art (embedded in the file, or
  `cover.jpg`/`folder.jpg` from the same folder). No login is needed.
* `GET /api/nowplaying` returns JSON with artist, title, album, year, ISRC,
  track id, artwork URL, the current item and the next items, for consumers
  that prefer JSON to ICY.
