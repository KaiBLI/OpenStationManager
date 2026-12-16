# SPDX-License-Identifier: GPL-3.0-or-later
import random
from datetime import datetime, timedelta

from sqlalchemy import select

from osm.library import scan_library
from osm.models import LogEntry, Media
from osm.scheduler import ensure_logs, generate_hour, norm_artist, regenerate_hour
from osm.seed import seed_defaults

HOUR = datetime(2026, 12, 15, 14, 0)


def setup(db, cfg):
    with db.session() as s:
        res = scan_library(s, cfg)
        assert res.added == 64 and res.errors == 0
        seed_defaults(s)


def test_scan_reads_files(db, cfg, library):
    setup(db, cfg)
    with db.session() as s:
        m = s.scalar(select(Media).where(Media.title == "Song 1", Media.artist == "Artist 03"))
        assert m.kind == "song" and m.category == "A-List"
        assert 190 <= m.duration <= 230
        jingles = s.scalars(select(Media).where(Media.kind == "jingle")).all()
        assert len(jingles) == 4
    with db.session() as s:  # rescan is incremental
        assert scan_library(s, cfg).unchanged == 64


def test_hour_is_filled_and_hard_items_anchored(db, cfg, library):
    setup(db, cfg)
    with db.session() as s:
        entries = generate_hour(s, cfg, HOUR, rng=random.Random(1))
    assert entries[0].slot_type == "jingle" and entries[0].hard and entries[0].planned_start == HOUR
    assert entries[1].slot_type == "news"
    traffic = [e for e in entries if e.slot_type == "traffic"]
    assert len(traffic) == 1 and traffic[0].planned_start == HOUR + timedelta(minutes=30)
    # the soft run before the :30 anchor lands within tolerance
    idx = entries.index(traffic[0])
    prev = entries[idx - 1]
    prev_end = prev.planned_start + timedelta(seconds=prev.duration)
    slip = (prev_end - traffic[0].planned_start).total_seconds()
    assert -cfg.scheduler.early_tolerance_s - 240 <= slip <= cfg.scheduler.late_tolerance_s
    last = entries[-1]
    end = last.planned_start + timedelta(seconds=last.duration)
    assert abs((end - (HOUR + timedelta(hours=1))).total_seconds()) < 240
    assert [e.position for e in entries] == list(range(len(entries)))


def test_artist_and_title_separation(db, cfg, library):
    setup(db, cfg)
    with db.session() as s:
        ensure_logs(s, cfg, HOUR)  # current + next hour
        songs = s.scalars(
            select(LogEntry).where(LogEntry.slot_type == "song").order_by(LogEntry.planned_start)
        ).all()
        assert len(songs) > 20
        seen_artist: dict[str, datetime] = {}
        seen_media: set[int] = set()
        for e in songs:
            a = norm_artist(e.artist)
            if a in seen_artist:
                assert e.planned_start - seen_artist[a] >= timedelta(minutes=cfg.scheduler.artist_separation_min)
            seen_artist[a] = e.planned_start
            assert e.media_id not in seen_media
            seen_media.add(e.media_id)


def test_regenerate_refuses_aired_hour(db, cfg, library):
    setup(db, cfg)
    with db.session() as s:
        entries = regenerate_hour(s, cfg, HOUR)
        entries[0].status = "played"
    with db.session() as s:
        try:
            regenerate_hour(s, cfg, HOUR)
        except Exception as exc:
            assert "already started" in str(exc)
        else:
            raise AssertionError("expected LogLocked")
