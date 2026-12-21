# OpenStationManager

Automated radio playout for a single station, running on a Debian box. It:

* keeps a **music library** with categories, rotation, artist and title
  separation, and cover art;
* builds the **schedule** from hour templates ("clocks") and a weekly grid,
  with hard-timed items such as news at :00 and travel at :30;
* inserts **jingles and stings** from the library;
* runs **programme blocks**: named stretches of the week (e.g. Mon-Fri
  18:00-20:00) with their own running order of programmes and songs, pinned
  start times, and **filler** (trails, interludes, music) to cover the gaps;
* plays **programme series** in order: a "series" slot in a clock airs the
  next episode each time, carrying on where it left off (episodes go in
  `library/programmes/<Series>/` and play in filename order);
* can play a **top-of-hour file** (e.g. an ident) that starts exactly at
  hh:00:00, fading out whatever is on air (set it on the Grid page);
* supports **plugins**, e.g. a show source that supplies episodes for
  `show` slots (see [Plugins](#plugins));
* airs the newest **news and traffic bulletin** from a drop folder or a polled
  URL, and skips the slot rather than air a stale one;
* outputs a **128 kbit/s MP3 stream** whose ICY metadata matches the layout
  the PAD service (ODCC) reads (`StreamTitle`, `StreamUrl`, `inf`,
  `track_info`, `UTC`), so ODCC can produce DLS+ text and artwork. See
  [docs/metadata.md](docs/metadata.md);
* has a **web UI** (Vite + React) for On Air, Log, Library, Clocks, Grid,
  Bulletins and PAD Metadata.

Licensed under the **GNU GPL v3 or later** (see [LICENSE](LICENSE)). The
project contains no ODCC code. The metadata format was taken from a public
reference stream (see [docs/metadata.md](docs/metadata.md)).

## Architecture

```
             ┌────────────── OSM backend (Python / FastAPI) ───────────────┐
 browser ──▶ │ web UI + REST + WebSocket                                   │
             │ scheduler (clocks, grid, rotation)  ─┐                      │
             │ playout engine  ── telnet push ──────┼──▶ Liquidsoap        │
             │      ▲  POST /api/playout/started ◀──┼─── (crossfade, cue,  │
             │      │                               │     emergency, MP3)  │
             │ stream relay  ◀── Icecast source ────┘          │           │
             │   └─ /stream.mp3 + ICY metadata ──▶ listeners / ODCC       │
             └─────────────────────────────────────────────────────────────┘
```

* The backend decides what plays. It keeps one item queued in Liquidsoap. As
  each item starts, Liquidsoap reports back and the backend picks the next
  one, using live timing:
  * it drops songs that would make a hard-timed item late;
  * it adds a filler song when a hard-timed item would otherwise start early.
* Liquidsoap only plays audio. It handles crossfades and cue points, falls
  back to an emergency playlist if the backend is down, and encodes MP3.
* The stream relay is built in because standard Icecast can only set
  `StreamTitle`. The PAD layout needs the extra fields.

## Install on Debian

```sh
git clone <this repo> osm && cd osm
sudo sh deploy/debian/install.sh
```

The installer:

1. installs `python3-venv`, `liquidsoap`, `nodejs`/`npm`;
2. creates the `osm` user;
3. puts the app in `/opt/osm` and data in `/var/lib/osm`;
4. builds the UI;
5. writes `/etc/osm/osm.toml` and `/etc/osm/liquidsoap.env` with random
   secrets, and prints the admin password;
6. enables `osm.service` and `osm-liquidsoap.service`.

Then:

1. Copy music into `/var/lib/osm/library/music/<Category>/`. The sub-folder
   becomes the category, for example `A-List`, `Gold` or `Recurrent`.
2. Copy jingles into `/var/lib/osm/library/jingles/` and a few safe tracks
   into `/var/lib/osm/emergency/`.
3. In the UI: **Library → Rescan folders**.
4. In **Clocks**, edit "Standard hour" or add more clocks. In **Grid**, paint
   them across the week.
5. Have the newsroom drop bulletins into `/var/lib/osm/bulletins/news/` and
   `.../traffic/`, or add `[[bulletins.sources]]` URLs.
6. Point ODCC at `http://<host>:8000/stream.mp3`.

All settings are in [deploy/debian/osm.toml.example](deploy/debian/osm.toml.example).

## Development

```sh
# backend
python3 -m venv .venv && . .venv/bin/activate
pip install -e "backend[dev]"
cd backend && pytest
OSM_CONFIG=./dev.toml osm serve      # no config file = defaults, data in ./data

# frontend (proxies /api, /art and /stream.mp3 to :8000)
cd frontend && npm install && npm run dev
```

Useful commands:

* `osm scan`: scan the library folders
* `osm seed`: create a starter clock
* `osm generate 2026-12-15T14:00`: print the log for an hour

## Plugins

A plugin is a Python module installed in OSM's virtualenv and listed in
`osm.toml`:

```toml
[plugins]
modules = ["osm_example"]

[plugins.example]        # the plugin's own settings ("osm_" prefix dropped)
some_setting = "value"
```

The module provides `setup(ctx)`, which returns the plugin object. It may have:

* `async run()`: a background task, started with the station.
* `status()`: a dict shown at `GET /api/plugins`.
* `show_name`, `plan_episode(session, show, at)` and
  `resolve(session, show, entry)`: a **show provider**. A `show` slot in a
  clock or block, with the show name as its category, gets its episode from
  this plugin. `plan_episode` picks an episode when the log is generated.
  `resolve` returns the local file when the item is queued; returning None
  skips the item. If no episode is known yet, the slot is planned with a
  nominal length and filled in later. With several show providers, write
  the category as `<show_name>:<show>` to choose one.

`plan_episode` and `resolve` run inside the playout loop, so they must not
use the network. Fetching and downloading belong in `run()`. A plugin that
fails to load is logged and left out; the station still starts.

## Layout

| Path | What |
|---|---|
| `backend/osm/scheduler.py` | clocks, grid and rotation → log |
| `backend/osm/playout.py` | live queue decisions, Liquidsoap client, now-playing, metadata state |
| `backend/osm/icy.py` | PAD/ICY metadata encoder |
| `backend/osm/streamer.py` | Icecast-source ingest and the listener relay with metadata insertion |
| `backend/osm/bulletins.py` | news/traffic resolution and URL fetcher |
| `backend/osm/library.py` | folder scan, tags, artwork |
| `backend/osm/plugins.py` | plugin loading and the show-provider interface |
| `liquidsoap/osm.liq` | playout script |
| `frontend/` | Vite + React UI |
| `deploy/debian/` | installer, systemd units, example config |
