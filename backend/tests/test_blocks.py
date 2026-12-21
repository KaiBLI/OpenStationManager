# SPDX-License-Identifier: GPL-3.0-or-later
from datetime import datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select

from conftest import make_wav
from osm.library import scan_library
from osm.main import create_app
from osm.models import Block, BlockItem, BlockSlot, LogEntry
from osm.scheduler import ensure_logs, regenerate_hour
from osm.seed import seed_defaults
from osm.settings import set_filler

DAY = datetime(2026, 12, 15)  # a Tuesday


def content(cfg):
    for show, n in (("Comedy A", 3), ("Comedy B", 3)):
        for i in range(1, n + 1):
            make_wav(Path(cfg.paths.programmes) / show / f"Episode {i}.wav", 25 * 60)  # 25 min
    for i, secs in enumerate((60, 45, 30, 20, 15)):
        make_wav(Path(cfg.paths.jingles) / "Trails" / f"Trail {i}.wav", secs)


def setup(db, cfg, start_min, duration_min):
    content(cfg)
    with db.session() as s:
        scan_library(s, cfg)
        seed_defaults(s)
        set_filler(s, [{"kind": "jingle", "category": "Trails"}])
        b = Block(name="Comedy", items=[
            BlockItem(position=0, slot_type="series", category="Comedy A", start_min=0),
            BlockItem(position=1, slot_type="series", category="Comedy B", start_min=30),
        ], slots=[BlockSlot(weekday=DAY.weekday(), start_min=start_min, duration_min=duration_min)])
        s.add(b)


def log(s):
    return s.scalars(select(LogEntry).order_by(LogEntry.air_hour, LogEntry.position)).all()


def test_block_replaces_clock_and_filler_covers_gaps(db, cfg, library):
    setup(db, cfg, 18 * 60, 60)
    at = DAY.replace(hour=18)
    with db.session() as s:
        ensure_logs(s, cfg, at)
        entries = [e for e in log(s) if e.air_hour == at]
        progs = [e for e in entries if e.slot_type == "series"]
        assert [(e.category, e.planned_start, e.hard) for e in progs] == [
            ("Comedy A", at, True), ("Comedy B", at + timedelta(minutes=30), True)]
        # No clock content in a block hour: only programmes and filler.
        assert {e.slot_type for e in entries if e.note != "filler"} == {"series"}
        fill = [e for e in entries if e.note == "filler"]
        assert fill and all(e.category == "Trails" for e in fill)
        # Each gap is covered to within the minimum gap, without overrunning.
        gap1 = [e for e in fill if e.planned_start < at + timedelta(minutes=30)]
        end1 = max(e.planned_start + timedelta(seconds=e.duration) for e in gap1)
        assert timedelta(0) <= at + timedelta(minutes=30) - end1 + timedelta(seconds=cfg.scheduler.late_tolerance_s)
        assert at + timedelta(minutes=30) - end1 <= timedelta(seconds=cfg.scheduler.filler_min_gap_s)
        assert [e.position for e in entries] == list(range(len(entries)))
        # The next hour is back on the clock.
        nxt = [e for e in log(s) if e.air_hour == at + timedelta(hours=1)]
        assert nxt[0].slot_type == "jingle" and any(e.slot_type == "song" for e in nxt)


def test_block_across_hours_generated_once(db, cfg, library):
    setup(db, cfg, 18 * 60 + 30, 60)  # 18:30-19:30
    h18, h19 = DAY.replace(hour=18), DAY.replace(hour=19)
    with db.session() as s:
        ensure_logs(s, cfg, h18)  # 18 and 19
        ensure_logs(s, cfg, h19)  # 19 already done, 20 new
        entries = log(s)
        progs = [e for e in entries if e.slot_type == "series"]
        assert [(e.category, e.planned_start) for e in progs] == [
            ("Comedy A", h18 + timedelta(minutes=30)), ("Comedy B", h19)]
        assert progs[1].air_hour == h19 and progs[0].source == progs[1].source != ""
        # Clock content only outside the block.
        for e in entries:
            if e.source == "" and e.air_hour in (h18, h19):
                end = e.planned_start + timedelta(seconds=e.duration)
                in_block = h18 + timedelta(minutes=30) <= e.planned_start < h19 + timedelta(minutes=30)
                assert not in_block, (e.slot_type, e.planned_start)
                assert end <= h19 + timedelta(minutes=31) or e.planned_start >= h19 + timedelta(minutes=30)
        hour19 = [e for e in entries if e.air_hour == h19]
        assert [e.position for e in hour19] == list(range(len(hour19)))
        starts = [e.planned_start for e in hour19]
        assert starts == sorted(starts)
        # Regenerating 18:00 rebuilds the block (it starts then) without duplicates.
        regenerate_hour(s, cfg, h18)
        progs = [e for e in log(s) if e.slot_type == "series"]
        assert len(progs) == 2


def test_blocks_api(cfg, library):
    content(cfg)
    with TestClient(create_app(cfg, start_services=False)) as c:
        c.post("/api/media/scan")
        body = {"name": "Comedy", "color": "#ff0000", "filler": [{"kind": "jingle", "category": "Trails"}],
                "items": [{"slot_type": "series", "category": "Comedy A", "start_min": 0},
                          {"slot_type": "series", "category": "Comedy B", "start_min": 30}],
                "slots": [{"weekday": d, "start_min": 18 * 60, "duration_min": 60} for d in range(5)]}
        b = c.post("/api/blocks", json=body).json()
        assert len(b["slots"]) == 5 and b["filler"] == [{"kind": "jingle", "category": "Trails"}]
        clash = dict(body, name="Late", items=[], slots=[{"weekday": 2, "start_min": 18 * 60 + 45, "duration_min": 30}])
        r = c.post("/api/blocks", json=clash)
        assert r.status_code == 409 and "Comedy" in r.json()["detail"]
        # Sunday 23:00 for 2 h wraps into Monday 01:00 - fine, nothing there.
        ok = dict(body, name="Overnight", slots=[{"weekday": 6, "start_min": 23 * 60, "duration_min": 120}])
        assert c.post("/api/blocks", json=ok).status_code == 200
        wrap = dict(body, name="Clash", items=[], slots=[{"weekday": 0, "start_min": 30, "duration_min": 30}])
        assert c.post("/api/blocks", json=wrap).status_code == 409
        late_item = dict(body, items=[{"slot_type": "series", "category": "Comedy A", "start_min": 90}])
        assert c.put(f"/api/blocks/{b['id']}", json=late_item).status_code == 400
        assert c.put(f"/api/blocks/{b['id']}", json=dict(body, name="Renamed")).json()["name"] == "Renamed"
        assert c.put("/api/settings/filler", json={"pools": [{"kind": "nope"}]}).status_code == 400
        assert c.put("/api/settings/filler", json={"pools": [{"kind": "song", "category": "Gold"}]}).json()["pools"] \
            == [{"kind": "song", "category": "Gold"}]
        assert c.delete(f"/api/blocks/{b['id']}").json() == {"ok": True}
        assert [x["name"] for x in c.get("/api/blocks").json()] == ["Overnight"]
