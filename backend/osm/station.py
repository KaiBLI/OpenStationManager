# SPDX-License-Identifier: GPL-3.0-or-later
"""The running station: wires configuration, database and services together."""
from __future__ import annotations

from dataclasses import dataclass

from fastapi import Request

from .bulletins import BulletinFetcher
from .config import Config
from .db import Database
from .events import EventBus
from .playout import PlayoutEngine
from .plugins import Plugins, load_plugins
from .streamer import SourceServer, StreamHub


@dataclass
class Station:
    cfg: Config
    db: Database
    events: EventBus
    hub: StreamHub
    source: SourceServer
    engine: PlayoutEngine
    fetcher: BulletinFetcher
    plugins: Plugins

    @classmethod
    def create(cls, cfg: Config) -> "Station":
        db = Database(cfg.paths.database)
        events = EventBus()
        hub = StreamHub(cfg.metadata.metaint, cfg.stream.burst_bytes)
        source = SourceServer(hub, cfg.stream.source_host, cfg.stream.source_port, cfg.stream.source_password)
        engine = PlayoutEngine(cfg, db, events)
        plugins = load_plugins(cfg, db)
        return cls(cfg, db, events, hub, source, engine, BulletinFetcher(cfg, db), plugins)


def get_station(request: Request) -> Station:
    return request.app.state.station
