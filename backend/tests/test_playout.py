# SPDX-License-Identifier: GPL-3.0-or-later
from datetime import datetime, timedelta

from sqlalchemy import select

from osm.events import EventBus
from osm.icy import decode_track_info, parse_metadata
from osm.library import scan_library
from osm.models import LogEntry
from osm.playout import (
    MetadataState,
    PlayoutEngine,
    choose_next,
    mark_started,
    request_uri,
    resolve_entry,
)
from osm.scheduler import regenerate_hour
from osm.seed import seed_defaults

HOUR = datetime(2026, 12, 15, 14, 0)


def prepare(db, cfg):
    with db.session() as s:
        scan_library(s, cfg)
        seed_defaults(s)
        regenerate_hour(s, cfg, HOUR)
        regenerate_hour(s, cfg, HOUR + timedelta(hours=1))


def test_sequence_and_bulletin_resolution(db, cfg, library):
    prepare(db, cfg)
    with db.session() as s:
        first = choose_next(s, cfg, HOUR)
        assert first.slot_type == "jingle" and first.hard
        assert resolve_entry(s, cfg, first) is not None
        first.status = "queued"
        mark_started(s, first.id, HOUR)
        second = choose_next(s, cfg, HOUR + timedelta(seconds=1))
        assert second.slot_type == "news"
        r = resolve_entry(s, cfg, second)
        assert r.path.endswith("news-latest.wav")
        assert 114 < second.duration < 116


def test_stale_news_is_skipped(db, cfg, library):
    cfg.bulletins.news_max_age_min = 0  # everything is too old
    prepare(db, cfg)
    with db.session() as s:
        news = s.scalar(select(LogEntry).where(LogEntry.slot_type == "news"))
        assert resolve_entry(s, cfg, news) is None


def test_song_dropped_when_running_late(db, cfg, library):
    prepare(db, cfg)
    with db.session() as s:
        entries = s.scalars(
            select(LogEntry).where(LogEntry.air_hour == HOUR).order_by(LogEntry.position)
        ).all()
        traffic = next(e for e in entries if e.slot_type == "traffic")
        before = [e for e in entries if e.position < traffic.position]
        # Pretend everything before the last pre-traffic song aired, and the
        # current item started so late that the next song would overrun :30.
        for e in before[:-2]:
            e.status = "played"
        playing = before[-2]
        playing.status = "playing"
        playing.started_at = traffic.planned_start - timedelta(seconds=playing.duration) + timedelta(seconds=60)
        s.flush()
        nxt = choose_next(s, cfg, playing.started_at + timedelta(seconds=5))
        if before[-1].slot_type == "song":
            assert before[-1].status == "skipped" and before[-1].note == "dropped for timing"
        assert nxt.id == traffic.id


def test_filler_inserted_when_early(db, cfg, library):
    prepare(db, cfg)
    with db.session() as s:
        entries = s.scalars(
            select(LogEntry).where(LogEntry.air_hour == HOUR).order_by(LogEntry.position)
        ).all()
        traffic = next(e for e in entries if e.slot_type == "traffic")
        for e in entries:
            if e.position < traffic.position:
                e.status = "played"
        # Last item finished 6 minutes before the :30 travel.
        now = traffic.planned_start - timedelta(minutes=6)
        nxt = choose_next(s, cfg, now)
        assert nxt.slot_type == "song" and nxt.note == "filler"
        assert nxt.position == traffic.position - 1
        assert nxt.duration <= 6 * 60 + cfg.scheduler.late_tolerance_s


def test_request_uri_escaping():
    e = LogEntry(id=7, slot_type="song", title='Say "Hi"', artist="A\\B")
    uri = request_uri(e, "/music/x.mp3", None)
    assert uri.startswith('annotate:osm_entry="7",title="Say \\"Hi\\"",artist="A\\\\B"')
    assert uri.endswith(":/music/x.mp3")


class FakeLiquidsoap:
    def __init__(self):
        self.commands: list[str] = []

    def ping(self):
        return True

    def command(self, cmd):
        self.commands.append(cmd)
        return "" if cmd.endswith(".queue") else "1"

    def close(self):
        pass


def test_engine_end_to_end(db, cfg, library):
    with db.session() as s:
        scan_library(s, cfg)
        seed_defaults(s)
    engine = PlayoutEngine(cfg, db, EventBus())
    engine.db = db
    fake = FakeLiquidsoap()
    engine.ls = fake
    engine.tick()
    pushes = [c for c in fake.commands if ".push " in c]
    assert len(pushes) == 1
    entry_id = int(pushes[0].split('osm_entry="')[1].split('"')[0])
    engine.tick()  # nothing more is pushed while one item is waiting
    assert len([c for c in fake.commands if ".push " in c]) == 1
    engine.on_started(entry_id)
    engine.tick()
    assert len([c for c in fake.commands if ".push " in c]) == 2
    np = engine.now_playing
    assert np["now"]["entry_id"] == entry_id
    fields = parse_metadata(engine.meta.text())
    items = decode_track_info(fields["track_info"])
    if np["now"]["type"] == "song":
        assert items[0]["status"] == "H" and items[0]["type"] == "T"
        items = items[1:]
    else:
        assert fields["StreamTitle"] == ""
    assert [i["status"] for i in items] == ["C"] * cfg.metadata.lookahead
    assert all(i["type"] == "T" for i in items)


def _np(now_type, title="Song", artist="Artist"):
    def item(t, start, tid):
        return {"type": t, "type_code": {"song": "T", "jingle": "J"}[t], "title": title, "artist": artist,
                "start_unix": start, "track_id": tid, "artwork": "http://x/art/1"}
    return {
        "now": item(now_type, 1000, "1"),
        "next": [item("jingle", 1200, "j1"), item("song", 1206, "2"), item("jingle", 1400, "j2"),
                 item("song", 1406, "3"), item("song", 1600, "4")],
    }


def test_metadata_matches_reference_behaviour(cfg):
    m = MetadataState(cfg)
    m.update(_np("song"))
    f = parse_metadata(m.text())
    assert f["StreamTitle"] == "Artist - Song"
    assert f["StreamUrl"] == ""
    assert decode_track_info(f["track_info"]) == [
        {"status": "H", "@": 1000, "type": "T", "id": "1"},
        {"status": "C", "@": 1206, "type": "T", "id": "2"},
        {"status": "C", "@": 1406, "type": "T", "id": "3"},
    ]
    # A jingle/link on air: empty title, no "H", next two tracks only.
    m.update(_np("jingle"))
    f = parse_metadata(m.text())
    assert f["StreamTitle"] == "" and f["StreamUrl"] == ""
    assert [i["status"] for i in decode_track_info(f["track_info"])] == ["C", "C"]
    cfg.metadata.non_music_title = "keep"
    m.update(_np("jingle"))
    assert parse_metadata(m.text())["StreamTitle"] == "Artist - Song"
    cfg.metadata.stream_url = "artwork"
    m.update(_np("song"))
    assert parse_metadata(m.text())["StreamUrl"] == "http://x/art/1"


def _toh_engine(db, cfg, enabled=True):
    from osm.models import Media
    from osm.settings import TopOfHour, save_top_of_hour

    with db.session() as s:
        scan_library(s, cfg)
        seed_defaults(s)
        jingle = s.scalar(select(Media).where(Media.kind == "jingle"))
        save_top_of_hour(s, TopOfHour(enabled=enabled, media_id=jingle.id))
    engine = PlayoutEngine(cfg, db, EventBus())
    engine.ls = FakeLiquidsoap()
    return engine


def _pushed(fake, queue):
    return [int(c.split('osm_entry="')[1].split('"')[0]) for c in fake.commands if c.startswith(f"{queue}.push ")]


def test_top_of_hour_queued_once_before_the_hour(db, cfg, library):
    engine = _toh_engine(db, cfg)
    engine.tick(HOUR + timedelta(minutes=30))  # far from the hour: nothing
    assert _pushed(engine.ls, "osm_toh") == []
    before_top = HOUR + timedelta(minutes=59, seconds=30)
    engine.tick(before_top)
    engine.tick(before_top + timedelta(seconds=5))
    toh_ids = _pushed(engine.ls, "osm_toh")
    assert len(toh_ids) == 1
    with db.session() as s:
        nxt = s.scalars(
            select(LogEntry).where(LogEntry.air_hour == HOUR + timedelta(hours=1)).order_by(LogEntry.position)
        ).all()
        assert nxt[0].id == toh_ids[0] and nxt[0].slot_type == "toh" and nxt[0].status == "queued"
        assert nxt[0].planned_start == HOUR + timedelta(hours=1)
        assert [e.position for e in nxt] == list(range(len(nxt)))  # hour's log moved down one


def test_top_of_hour_cuts_current_item_but_keeps_main_queue(db, cfg, library):
    engine = _toh_engine(db, cfg)
    now = HOUR + timedelta(minutes=59, seconds=30)
    engine.tick(now)
    (main1,) = _pushed(engine.ls, "osm_queue")
    (toh,) = _pushed(engine.ls, "osm_toh")
    engine.on_started(main1)
    engine.tick(now)
    main2 = _pushed(engine.ls, "osm_queue")[-1]
    engine.on_started(toh)  # hh:00:00
    engine.tick(now)
    assert _pushed(engine.ls, "osm_queue") == [main1, main2]  # main2 still waiting, nothing extra
    with db.session() as s:
        assert s.get(LogEntry, main1).status == "played"
        assert s.get(LogEntry, main1).note == "faded for top of hour"
        assert s.get(LogEntry, main2).status == "queued"
        assert s.get(LogEntry, toh).status == "playing"
    assert engine.now_playing["now"]["type"] == "toh"
    assert parse_metadata(engine.meta.text())["StreamTitle"] == ""


def test_top_of_hour_disabled_or_unplayed(db, cfg, library):
    engine = _toh_engine(db, cfg, enabled=False)
    engine.tick(HOUR + timedelta(minutes=59, seconds=30))
    assert _pushed(engine.ls, "osm_toh") == []

    from osm.settings import TopOfHour, save_top_of_hour, top_of_hour

    with db.session() as s:
        save_top_of_hour(s, TopOfHour(enabled=True, media_id=top_of_hour(s).media_id))
    engine.tick(HOUR + timedelta(minutes=59, seconds=59))  # within 2 s of the hour: too late
    assert _pushed(engine.ls, "osm_toh") == []
    engine.tick(HOUR + timedelta(minutes=59, seconds=50))
    (toh,) = _pushed(engine.ls, "osm_toh")
    engine.tick(HOUR + timedelta(hours=1, seconds=40))  # Liquidsoap never started it
    with db.session() as s:
        assert s.get(LogEntry, toh).status == "skipped"
