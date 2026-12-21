# SPDX-License-Identifier: GPL-3.0-or-later
import sys
import types
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import select

from conftest import make_wav
from osm import plugins
from osm.config import _build, Config
from osm.models import Clock, ClockItem, LogEntry
from osm.playout import resolve_entry
from osm.plugins import ShowEpisode, load_plugins
from osm.scheduler import regenerate_hour

HOUR = datetime(2026, 12, 15, 18, 0)


class FakeShows:
    show_name = "fake"
    nominal_s = 1500

    def __init__(self, ctx):
        self.ctx = ctx
        self.episodes: dict[str, ShowEpisode] = {}
        self.resolved: list[str] = []

    def plan_episode(self, session, show, at):
        return self.episodes.get(show)

    def resolve(self, session, show, entry):
        self.resolved.append(show)
        return entry.resolved_path or None


@pytest.fixture
def fake_plugin(cfg, db):
    module = types.ModuleType("osm_fake")
    module.setup = FakeShows
    sys.modules["osm_fake"] = module
    cfg.plugins.modules = ["osm_fake"]
    cfg.plugins.options = {"fake": {"colour": "blue"}}
    loaded = load_plugins(cfg, db)
    yield loaded.show_providers[0]
    plugins.active = plugins.Plugins()
    del sys.modules["osm_fake"]


def show_clock(s, show="Dead Ringers"):
    s.add(Clock(name="Shows", fill_with_repeat=False, items=[
        ClockItem(position=0, slot_type="show", category=show, hard_minute=0),
    ]))
    s.flush()


def test_plugins_config_tables():
    cfg = _build(Config, {"plugins": {"modules": ["osm_x"], "x": {"media_root": "~/media"}}})
    assert cfg.plugins.modules == ["osm_x"]
    assert cfg.plugins.options == {"x": {"media_root": "~/media"}}
    with pytest.raises(ValueError):
        _build(Config, {"plugins": {"modules": ["osm_x"], "stray": 1}})


def test_plugin_gets_its_options(fake_plugin):
    assert fake_plugin.ctx.options == {"colour": "blue"}


def test_broken_plugin_is_skipped(cfg, db):
    cfg.plugins.modules = ["osm_does_not_exist"]
    assert load_plugins(cfg, db).loaded == []
    plugins.active = plugins.Plugins()


def test_show_slot_uses_planned_episode(db, cfg, fake_plugin, tmp_path):
    path = make_wav(tmp_path / "media" / "ep1.wav", 12)
    fake_plugin.episodes["Dead Ringers"] = ShowEpisode("Series 1 Episode 1 - Pilot", str(path), 12.0)
    with db.session() as s:
        show_clock(s)
        regenerate_hour(s, cfg, HOUR)
        e = s.scalar(select(LogEntry).where(LogEntry.slot_type == "show"))
        assert (e.title, e.artist, e.resolved_path, e.duration) == (
            "Series 1 Episode 1 - Pilot", "Dead Ringers", str(path), 12.0)
        r = resolve_entry(s, cfg, e)
        assert r is not None and r.path == str(path)
    assert fake_plugin.resolved == ["Dead Ringers"]


def test_show_slot_placeholder_then_skipped_without_file(db, cfg, fake_plugin):
    with db.session() as s:
        show_clock(s, "fake:Unknown Show")
        regenerate_hour(s, cfg, HOUR)
        e = s.scalar(select(LogEntry).where(LogEntry.slot_type == "show"))
        assert (e.title, e.duration, e.resolved_path) == ("Unknown Show", 1500.0, "")
        assert resolve_entry(s, cfg, e) is None
        assert e.note == "episode not downloaded"


def test_show_slot_without_plugin_is_left_out(db, cfg):
    with db.session() as s:
        show_clock(s)
        regenerate_hour(s, cfg, HOUR)
        assert s.scalar(select(LogEntry).where(LogEntry.slot_type == "show")) is None
