# SPDX-License-Identifier: GPL-3.0-or-later
"""Bulletin URL sources from the web UI, and music beds."""
import os
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from osm import bulletins, settings
from osm.bulletins import BedSpec, BulletinFetcher
from osm.config import BulletinSource
from osm.library import scan_library
from osm.main import create_app
from osm.models import LogEntry, Media
from osm.playout import resolve_entry

from conftest import make_wav

# Mixing tests need a real ffmpeg: on PATH, or named by OSM_TEST_FFMPEG.
FFMPEG = os.environ.get("OSM_TEST_FFMPEG") or shutil.which("ffmpeg")
needs_ffmpeg = pytest.mark.skipif(not FFMPEG, reason="ffmpeg not available")


def client(cfg):
    return TestClient(create_app(cfg, start_services=False))


def jingle_id(db, title="ID 0"):
    with db.session() as s:
        return next(m.id for m in s.query(Media).filter(Media.kind == "jingle") if m.title == title)


def scan(db, cfg):
    with db.session() as s:
        scan_library(s, cfg)


def turn_on_bed(db, media_id, **kw):
    with db.session() as s:
        settings.save_bed(s, "news", settings.Bed(enabled=True, media_id=media_id, **kw))


def test_mix_command_timeline(tmp_path):
    spec = BedSpec(tmp_path / "bed.mp3", lead_in_s=4, level_pct=25, tail_s=3)
    cmd = bulletins.mix_command("ffmpeg", spec, tmp_path / "news.mp3", 100.0, tmp_path / "out.mp3")
    graph = cmd[cmd.index("-filter_complex") + 1]
    assert cmd[cmd.index("-stream_loop") + 1] == "-1"  # short beds loop
    assert "atrim=0:107.000" in graph  # lead-in + voice + tail
    assert "adelay=4000|4000" in graph  # voice starts after the lead-in
    assert "if(lt(t,3.400),1," in graph and ",0.250))" in graph  # dips to 25% as the voice starts
    assert "afade=t=out:st=104.000:d=3.000" in graph  # fades over the tail
    # No lead-in: the bed is under the voice from the start.
    spec0 = BedSpec(tmp_path / "bed.mp3", lead_in_s=0, level_pct=40, tail_s=0)
    graph0 = bulletins.mix_command("ffmpeg", spec0, tmp_path / "n.mp3", 10.0, tmp_path / "o.mp3")
    assert "adelay=0|0" in graph0[graph0.index("-filter_complex") + 1]


def test_sources_from_config_and_web(cfg, db):
    cfg.bulletins.sources = [BulletinSource(kind="traffic", url="http://example.test/t.mp3", interval_s=30)]
    with db.session() as s:
        settings.set_bulletin_sources(s, [{"kind": "news", "url": "http://example.test/n.mp3", "interval_s": 60}])
    got = [(src.kind, src.url, src.interval_s, origin) for src, origin in BulletinFetcher(cfg, db).sources()]
    assert got == [
        ("traffic", "http://example.test/t.mp3", 30, "config"),
        ("news", "http://example.test/n.mp3", 60, "web"),
    ]


def test_bulletin_sources_api(cfg):
    with client(cfg) as c:
        bad = c.put("/api/bulletins/sources", json=[{"kind": "news", "url": "ftp://x/y.mp3"}])
        assert bad.status_code == 400
        bad = c.put("/api/bulletins/sources", json=[{"kind": "weather", "url": "http://x/y.mp3"}])
        assert bad.status_code == 400
        bad = c.put("/api/bulletins/sources", json=[{"kind": "news", "url": "http://x/y.mp3", "interval_s": 5}])
        assert bad.status_code == 400
        url = "http://video.news.sky.com/snr/news/snrnews.mp3"
        r = c.put("/api/bulletins/sources", json=[{"kind": "news", "url": f"  {url} ", "interval_s": 60}])
        assert r.status_code == 200
        assert r.json()["sources"] == [
            {"kind": "news", "url": url, "interval_s": 60, "origin": "web", "last": ""}
        ]
        assert c.get("/api/bulletins").json()["sources"][0]["url"] == url
        assert c.put("/api/bulletins/sources", json=[]).json()["sources"] == []


def test_bed_api(cfg, library):
    with client(cfg) as c:
        c.post("/api/media/scan")
        assert c.get("/api/bulletins/news/bed").json()["enabled"] is False
        assert c.put("/api/bulletins/news/bed", json={"enabled": True}).status_code == 400
        assert c.put("/api/bulletins/news/bed", json={"media_id": 99999}).status_code == 404
        assert c.put("/api/bulletins/news/bed", json={"level_pct": 150}).status_code == 400
        assert c.put("/api/bulletins/weather/bed", json={}).status_code == 404
        mid = jingle_id(c.app.state.station.db)
        r = c.put("/api/bulletins/news/bed", json={"enabled": True, "media_id": mid, "lead_in_s": 5, "level_pct": 20, "tail_s": 2})
        body = r.json()
        assert r.status_code == 200
        assert body["enabled"] and body["media"]["title"] == "ID 0"
        assert (body["lead_in_s"], body["level_pct"], body["tail_s"]) == (5, 20, 2)
        assert c.get("/api/bulletins/traffic/bed").json()["enabled"] is False  # beds are per kind


def test_bulletin_airs_plain_until_the_mix_is_ready(cfg, db, library):
    scan(db, cfg)
    turn_on_bed(db, jingle_id(db))
    with db.session() as s:
        e = LogEntry(air_hour=datetime(2026, 12, 21, 10), position=0, slot_type="news")
        r = resolve_entry(s, cfg, e)
    assert r.path.endswith("news-latest.wav")
    assert e.note == "news-latest.wav (bed not ready)"

    # Once a mixed copy exists for the current bed settings, that airs instead.
    with db.session() as s:
        spec = bulletins.bed_spec(s, "news")
    b = bulletins.latest_bulletin(cfg, "news")
    mixed = bulletins.mixed_path(cfg, "news", b, spec)
    make_wav(mixed, 122)
    with db.session() as s:
        e = LogEntry(air_hour=datetime(2026, 12, 21, 10), position=0, slot_type="news")
        r = resolve_entry(s, cfg, e)
    assert Path(r.path) == mixed
    assert e.note == "news-latest.wav + bed" and round(e.duration) == 122

    # Changing a bed setting makes that copy out of date.
    turn_on_bed(db, jingle_id(db), level_pct=10)
    with db.session() as s:
        e = LogEntry(air_hour=datetime(2026, 12, 21, 10), position=0, slot_type="news")
        r = resolve_entry(s, cfg, e)
    assert r.path.endswith("news-latest.wav")


def test_no_ffmpeg_means_no_bed_but_news_still_airs(cfg, db, library):
    scan(db, cfg)
    turn_on_bed(db, jingle_id(db))
    cfg.bulletins.ffmpeg = "no-such-ffmpeg-binary"
    f = BulletinFetcher(cfg, db)
    assert f.ensure_mixed("news") is None
    assert "ffmpeg is not installed" in f.bed_status["news"]
    assert f.ensure_mixed("traffic") is None and f.bed_status["traffic"] == "off"


@needs_ffmpeg
def test_fetcher_mixes_the_newest_bulletin(cfg, db, library):
    scan(db, cfg)
    turn_on_bed(db, jingle_id(db), lead_in_s=2, level_pct=25, tail_s=1)  # 6 s bed, looped
    cfg.bulletins.ffmpeg = FFMPEG
    f = BulletinFetcher(cfg, db)
    out = f.ensure_mixed("news")
    assert out is not None and out.is_file()
    assert f.bed_status["news"] == "ready: news-latest.wav"
    assert abs(bulletins.duration_of(out) - (2 + 115 + 1)) < 0.5
    assert f.ensure_mixed("news") == out  # done once, not every loop

    with db.session() as s:
        e = LogEntry(air_hour=datetime(2026, 12, 21, 10), position=0, slot_type="news")
        r = resolve_entry(s, cfg, e)
    assert Path(r.path) == out and e.note == "news-latest.wav + bed"


def test_failed_mix_is_not_retried_every_loop(cfg, db, library, monkeypatch):
    scan(db, cfg)
    turn_on_bed(db, jingle_id(db))
    calls = []

    def broken(*a, **kw):
        calls.append(1)
        raise RuntimeError("bad bed")

    cfg.bulletins.ffmpeg = sys.executable  # any program that exists; mixing is replaced
    monkeypatch.setattr(bulletins, "mix_bulletin", broken)
    f = BulletinFetcher(cfg, db)
    assert f.ensure_mixed("news") is None
    assert f.ensure_mixed("news") is None
    assert len(calls) == 1
    assert f.bed_status["news"] == "mix failed, airing without the bed: bad bed"


def test_prune_removes_mixes_of_removed_bulletins(cfg, library):
    folder = Path(cfg.paths.news)
    mixed = folder / bulletins.MIXED_DIR
    keep = make_wav(mixed / "news-latest.abcdef1234.mp3", 1)
    orphan = make_wav(mixed / "news-20261220-090000.abcdef1234.mp3", 1)
    working = make_wav(mixed / ".news-latest.abcdef1234.mp3.part", 1)
    dotted = make_wav(folder / "news.2026.12.21.wav", 1)
    dotted_mix = make_wav(mixed / "news.2026.12.21.abcdef1234.mp3", 1)
    old = time.time() - 2 * 86400
    os.utime(dotted, (old, old))
    bulletins.prune(cfg, "news")
    assert keep.exists() and working.exists()
    assert not orphan.exists()
    assert not dotted.exists() and not dotted_mix.exists()  # its bulletin aged out
