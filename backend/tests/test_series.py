# SPDX-License-Identifier: GPL-3.0-or-later
from datetime import datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select

from conftest import make_wav
from osm.library import scan_library
from osm.main import create_app
from osm.models import Clock, ClockItem, LogEntry
from osm.scheduler import peek_next_episode, regenerate_hour
from osm.settings import set_series_next

HOUR = datetime(2026, 12, 15, 18, 0)


def make_series(cfg, name="Comedy Show", n=3, seconds=20):
    folder = Path(cfg.paths.programmes) / name
    # Natural order: "Episode 2" before "Episode 10"; disc folders sort in order.
    names = [f"Disc 1/Episode {i}.wav" for i in (1, 2, 10)][:n]
    for rel in names:
        make_wav(folder / rel, seconds)
    return names


def series_clock(s, series="Comedy Show"):
    clock = Clock(name="Speech", fill_with_repeat=False, items=[
        ClockItem(position=0, slot_type="series", category=series, hard_minute=0),
        ClockItem(position=1, slot_type="series", category=series, hard_minute=30),
    ])
    s.add(clock)
    s.flush()


def aired_titles(s, hour):
    return [e.title for e in s.scalars(
        select(LogEntry).where(LogEntry.air_hour == hour).order_by(LogEntry.position))]


def test_series_play_in_order_and_wrap(db, cfg):
    make_series(cfg)
    with db.session() as s:
        assert scan_library(s, cfg).added == 3
        series_clock(s)
        regenerate_hour(s, cfg, HOUR)
        regenerate_hour(s, cfg, HOUR + timedelta(hours=1))
        first = aired_titles(s, HOUR)
        second = aired_titles(s, HOUR + timedelta(hours=1))
    assert [t[-2:].strip() for t in first + second] == ["1", "2", "10", "1"]


def test_series_skipped_episode_is_not_counted_and_override(db, cfg):
    make_series(cfg)
    with db.session() as s:
        scan_library(s, cfg)
        series_clock(s)
        regenerate_hour(s, cfg, HOUR)
        entries = s.scalars(select(LogEntry).where(LogEntry.air_hour == HOUR).order_by(LogEntry.position)).all()
        entries[1].status = "skipped"  # episode 2 never aired
        s.flush()
        assert peek_next_episode(s, "Comedy Show").title.endswith("2")
        # Ask for episode 1 next; it is used once, then order carries on.
        ep1_id = entries[0].media_id
        set_series_next(s, "Comedy Show", ep1_id)
        assert peek_next_episode(s, "Comedy Show").id == ep1_id
        regenerate_hour(s, cfg, HOUR + timedelta(hours=1))
        titles = aired_titles(s, HOUR + timedelta(hours=1))
        assert [t[-2:].strip() for t in titles] == ["1", "2"]


def test_series_api(cfg):
    make_series(cfg)
    with TestClient(create_app(cfg, start_services=False)) as c:
        c.post("/api/media/scan")
        series = c.get("/api/series").json()
        assert series[0]["name"] == "Comedy Show" and series[0]["episodes"] == 3
        assert series[0]["next"]["title"].endswith("1") and not series[0]["next_is_manual"]
        eps = c.get("/api/series/Comedy Show/episodes").json()
        assert [e["title"][-2:].strip() for e in eps] == ["1", "2", "10"]
        r = c.put("/api/series/next", json={"series": "Comedy Show", "media_id": eps[2]["id"]}).json()
        assert r["next"]["id"] == eps[2]["id"]
        assert c.get("/api/series").json()[0]["next_is_manual"]
        assert c.put("/api/series/next", json={"series": "Other", "media_id": eps[0]["id"]}).status_code == 400
        clock = c.post("/api/clocks", json={"name": "Speech", "items": [
            {"slot_type": "series", "category": "Comedy Show", "hard_minute": 0}]})
        assert clock.status_code == 200
