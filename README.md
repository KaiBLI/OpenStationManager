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
  URL (set on the Bulletins page), optionally over a **music bed** with a
  lead-in, and skips the slot rather than air a stale one (see
  [Bulletins](#bulletins));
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
   `.../traffic/`, or add a bulletin URL on the **Bulletins** page.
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

## Bulletins

News and traffic slots air the newest bulletin in their folder that is not
older than `news_max_age_min` / `traffic_max_age_min`. If there is none, the
slot is skipped.

**Bulletin sources.** On the Bulletins page, add the web address of a
provider's "latest bulletin" file and how often to check it. OSM asks with
`If-Modified-Since`/`If-None-Match`, so a check costs one small request and
the file is only downloaded when it has changed. Fixed sources can also go in
`osm.toml` as `[[bulletins.sources]]`; they show on the page as `osm.toml`.

A provider that replaces its file a few minutes after the hour (Sky News
Radio's appears at about hh:02) needs the news slot after that. A slot at
:00 would air the previous hour's bulletin, because it is still within
`news_max_age_min`. Put the news item a few minutes into the hour, or lower
the maximum age.

**Music bed.** Each bulletin kind can have a bed: choose a library file
(usually a jingle) on the Bulletins page and set

* **lead-in**: seconds the bed plays alone, at full level, before the voice;
* **bed level**: how loud the bed stays under the voice (% of full);
* **tail**: seconds the bed carries on after the voice while it fades out.

A bed shorter than the bulletin loops. When a new bulletin arrives, OSM mixes
it over the bed in the background with ffmpeg (about a second for a
two-minute bulletin) into `<bulletin folder>/.mixed/`, and the mixed copy
airs. Until the mix is ready, or if ffmpeg is missing or fails, the plain
bulletin airs, so a bed never holds up the news. The log notes which one
aired (`… + bed` or `… (bed not ready)`). The Debian installer installs
ffmpeg; on an existing box run `sudo apt install ffmpeg`.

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
| `backend/osm/bulletins.py` | news/traffic resolution, URL fetcher and music-bed mixing |
| `backend/osm/library.py` | folder scan, tags, artwork |
| `backend/osm/plugins.py` | plugin loading and the show-provider interface |
| `liquidsoap/osm.liq` | playout script |
| `frontend/` | Vite + React UI |
| `deploy/debian/` | installer, systemd units, example config |
