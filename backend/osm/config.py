# SPDX-License-Identifier: GPL-3.0-or-later
"""Configuration loading.

Configuration lives in a TOML file (default ``/etc/osm/osm.toml``, override
with the ``OSM_CONFIG`` environment variable).  Every key has a default so a
development checkout runs with no config file at all.
"""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field, fields, is_dataclass
from pathlib import Path
from typing import Any


@dataclass
class StationConfig:
    name: str = "Open Station"
    description: str = "Open Station"
    genre: str = "Various"
    url: str = ""
    # Base URL the box is reachable at; used for the /stream.m3u playlist and
    # artwork URLs in the now-playing API (and StreamUrl if enabled).
    public_url: str = "http://localhost:8000"
    timezone: str = ""  # informational; the box's local time is used


@dataclass
class PathsConfig:
    data_dir: str = "./data"
    database: str = ""  # default: <data_dir>/osm.sqlite3
    art_cache: str = ""  # default: <data_dir>/art
    music: str = ""  # default: <data_dir>/library/music
    jingles: str = ""  # default: <data_dir>/library/jingles
    news: str = ""  # default: <data_dir>/bulletins/news
    traffic: str = ""  # default: <data_dir>/bulletins/traffic
    adverts: str = ""  # default: <data_dir>/library/adverts
    programmes: str = ""  # default: <data_dir>/library/programmes (<Series>/<episodes>)
    emergency: str = ""  # default: <data_dir>/emergency

    def resolve(self) -> "PathsConfig":
        base = Path(self.data_dir).expanduser()
        defaults = {
            "database": base / "osm.sqlite3",
            "art_cache": base / "art",
            "music": base / "library" / "music",
            "jingles": base / "library" / "jingles",
            "news": base / "bulletins" / "news",
            "traffic": base / "bulletins" / "traffic",
            "adverts": base / "library" / "adverts",
            "programmes": base / "library" / "programmes",
            "emergency": base / "emergency",
        }
        for key, default in defaults.items():
            if not getattr(self, key):
                setattr(self, key, str(default))
        return self


@dataclass
class SchedulerConfig:
    artist_separation_min: int = 60
    title_separation_min: int = 180
    # How far a hard-timed item (e.g. news at :00) may slip before songs are
    # dropped to catch up, and how early it may run before a filler is added.
    late_tolerance_s: int = 20
    early_tolerance_s: int = 90
    # Fallback filler when no filler pools are set in the web UI: songs from
    # this category ("" = any).
    filler_category: str = ""
    # Gaps shorter than this are left alone rather than filled.
    filler_min_gap_s: int = 30
    hours_ahead: int = 1  # logs generated ahead of the current hour


@dataclass
class BulletinSource:
    kind: str = "news"  # news | traffic
    url: str = ""
    interval_s: int = 60


@dataclass
class BulletinConfig:
    news_max_age_min: int = 70
    traffic_max_age_min: int = 30
    nominal_news_s: int = 120
    nominal_traffic_s: int = 60
    keep_hours: int = 24
    # Sources here are fixed; more can be added on the Bulletins page.
    sources: list[BulletinSource] = field(default_factory=list)
    # Used to mix music beds under bulletins (Debian package "ffmpeg").
    ffmpeg: str = "ffmpeg"


@dataclass
class MetadataConfig:
    """ICY metadata as consumed by the PAD service (ODCC).

    The block mirrors the layout used by Global/DAX streams, e.g.::

        StreamTitle='Artist - Title';StreamUrl='';inf='...';
        track_info='<base64 msgpack>';UTC='20261215T200805.695';
    """

    metaint: int = 8000
    title_format: str = "{artist} - {title}"
    # What StreamTitle shows while a non-music item (jingle, news, link) airs:
    #   "empty"   -> '' (what the reference stream does)
    #   "station" -> station name, "item" -> the item's title, "keep" -> last song
    non_music_title: str = "empty"
    # "" -> always empty (reference; ODCC fetches artwork itself)
    # "artwork" -> URL to the item's cover art, for other consumers
    stream_url: str = ""
    inf: str = ""
    # Number of upcoming items listed in track_info (reference: 2).
    lookahead: int = 2
    # Item types that count as "music": they get StreamTitle, an "H" entry
    # while on air, and are the only ones listed as upcoming. The reference
    # stream lists tracks only and drops "H" while jingles/links play.
    music_types: list[str] = field(default_factory=lambda: ["song"])
    status_now: str = "H"
    status_next: str = "C"
    type_codes: dict[str, str] = field(
        default_factory=lambda: {
            "song": "T",
            "jingle": "J",
            "sting": "J",
            "news": "N",
            "traffic": "N",
            "advert": "A",
            "file": "O",
        }
    )


@dataclass
class StreamConfig:
    # Liquidsoap pushes the encoded MP3 here (Icecast source protocol).
    source_host: str = "127.0.0.1"
    source_port: int = 8010
    source_password: str = "hackme"
    mount: str = "/stream.mp3"
    bitrate: int = 128
    burst_bytes: int = 65536


@dataclass
class LiquidsoapConfig:
    telnet_host: str = "127.0.0.1"
    telnet_port: int = 1234
    queue_id: str = "osm_queue"
    # Queue that only plays exactly at the top of the hour.
    toh_queue_id: str = "osm_toh"
    playout_token: str = ""  # shared secret for /api/playout/started


@dataclass
class WebConfig:
    host: str = "0.0.0.0"
    port: int = 8000
    admin_user: str = "admin"
    admin_password: str = ""  # empty = no authentication (LAN/dev only)
    frontend_dist: str = ""  # default: <repo>/frontend/dist


@dataclass
class PluginsConfig:
    """Optional plugins, loaded at start-up.

    ``modules`` lists importable Python modules (installed in OSM's virtualenv)
    that each provide ``setup(ctx)``.  Any other table under ``[plugins]`` is
    that plugin's own settings, e.g. ``[plugins.radioechoes]`` arrives as
    ``options["radioechoes"]``.
    """

    modules: list[str] = field(default_factory=list)
    options: dict[str, dict[str, Any]] = field(default_factory=dict)


@dataclass
class Config:
    station: StationConfig = field(default_factory=StationConfig)
    paths: PathsConfig = field(default_factory=PathsConfig)
    scheduler: SchedulerConfig = field(default_factory=SchedulerConfig)
    bulletins: BulletinConfig = field(default_factory=BulletinConfig)
    metadata: MetadataConfig = field(default_factory=MetadataConfig)
    stream: StreamConfig = field(default_factory=StreamConfig)
    liquidsoap: LiquidsoapConfig = field(default_factory=LiquidsoapConfig)
    web: WebConfig = field(default_factory=WebConfig)
    plugins: PluginsConfig = field(default_factory=PluginsConfig)


def _build_plugins(data: dict[str, Any]) -> PluginsConfig:
    modules = data.get("modules", [])
    if not isinstance(modules, list) or not all(isinstance(m, str) for m in modules):
        raise ValueError("[plugins] modules must be a list of module names")
    options = {}
    for key, value in data.items():
        if key == "modules":
            continue
        if not isinstance(value, dict):
            raise ValueError(f"Unknown config key '{key}' in [plugins] (plugin settings go in [plugins.{key}])")
        options[key] = value
    return PluginsConfig(modules=list(modules), options=options)


def _build(cls: type, data: dict[str, Any]) -> Any:
    kwargs: dict[str, Any] = {}
    known = {f.name: f for f in fields(cls)}
    for key, value in data.items():
        if key not in known:
            raise ValueError(f"Unknown config key '{key}' in [{cls.__name__}]")
        f = known[key]
        default = f.default_factory() if callable(f.default_factory) else f.default  # type: ignore[misc]
        if isinstance(default, PluginsConfig) and isinstance(value, dict):
            value = _build_plugins(value)
        elif is_dataclass(default) and isinstance(value, dict):
            value = _build(type(default), value)
        elif key == "sources" and isinstance(value, list):
            value = [_build(BulletinSource, v) for v in value]
        elif key == "type_codes" and isinstance(value, dict):
            merged = dict(default)
            merged.update(value)
            value = merged
        kwargs[key] = value
    return cls(**kwargs)


def load_config(path: str | os.PathLike[str] | None = None) -> Config:
    if path is None:
        path = os.environ.get("OSM_CONFIG", "/etc/osm/osm.toml")
    p = Path(path)
    data: dict[str, Any] = {}
    if p.is_file():
        with p.open("rb") as fh:
            data = tomllib.load(fh)
    cfg = _build(Config, data)
    cfg.paths.resolve()
    if not cfg.web.frontend_dist:
        cfg.web.frontend_dist = str(Path(__file__).resolve().parents[2] / "frontend" / "dist")
    return cfg
