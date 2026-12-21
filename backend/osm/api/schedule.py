# SPDX-License-Identifier: GPL-3.0-or-later
"""Clocks, weekly grid and playout log endpoints."""
from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, update

from ..models import SLOT_TYPES, Clock, ClockItem, GridSlot, LogEntry, Media
from ..playout import entry_track_id, type_code
from ..scheduler import LogLocked, hour_floor, regenerate_hour, replan_hour, show_entry
from ..station import Station, get_station

router = APIRouter(prefix="/api", tags=["schedule"])


# ------------------------------------------------------------------ clocks
class ClockItemIn(BaseModel):
    slot_type: str = "song"
    category: str = ""
    media_id: int | None = None
    hard_minute: int | None = Field(default=None, ge=0, le=59)
    note: str = ""


class ClockIn(BaseModel):
    name: str
    color: str = "#3b82f6"
    fill_with_repeat: bool = True
    items: list[ClockItemIn] = []


def clock_dict(c: Clock) -> dict:
    return {
        "id": c.id,
        "name": c.name,
        "color": c.color,
        "fill_with_repeat": c.fill_with_repeat,
        "items": [
            {
                "id": i.id,
                "slot_type": i.slot_type,
                "category": i.category,
                "media_id": i.media_id,
                "hard_minute": i.hard_minute,
                "note": i.note,
            }
            for i in c.items
        ],
    }


def _apply_clock(c: Clock, body: ClockIn) -> None:
    for item in body.items:
        if item.slot_type not in SLOT_TYPES:
            raise HTTPException(400, f"slot_type must be one of {SLOT_TYPES}")
        if item.slot_type == "file" and not item.media_id:
            raise HTTPException(400, "file slots need a media_id")
        if item.slot_type == "show" and not item.category.strip():
            raise HTTPException(400, "show slots need a show name")
    c.name = body.name
    c.color = body.color
    c.fill_with_repeat = body.fill_with_repeat
    c.items.clear()
    for pos, item in enumerate(body.items):
        c.items.append(ClockItem(position=pos, **item.model_dump()))


@router.get("/clocks")
def list_clocks(st: Station = Depends(get_station)):
    with st.db.session() as s:
        return [clock_dict(c) for c in s.scalars(select(Clock).order_by(Clock.name))]


@router.post("/clocks")
def create_clock(body: ClockIn, st: Station = Depends(get_station)):
    with st.db.session() as s:
        c = Clock(name=body.name)
        _apply_clock(c, body)
        s.add(c)
        s.flush()
        return clock_dict(c)


@router.put("/clocks/{clock_id}")
def update_clock(clock_id: int, body: ClockIn, st: Station = Depends(get_station)):
    with st.db.session() as s:
        c = s.get(Clock, clock_id)
        if c is None:
            raise HTTPException(404)
        _apply_clock(c, body)
        s.flush()
        return clock_dict(c)


@router.delete("/clocks/{clock_id}")
def delete_clock(clock_id: int, st: Station = Depends(get_station)):
    with st.db.session() as s:
        s.execute(delete(GridSlot).where(GridSlot.clock_id == clock_id))
        c = s.get(Clock, clock_id)
        if c is not None:
            s.delete(c)
    return {"ok": True}


# ------------------------------------------------------------------ grid
class GridCell(BaseModel):
    weekday: int = Field(ge=0, le=6)
    hour: int = Field(ge=0, le=23)
    clock_id: int | None


@router.get("/grid")
def get_grid(st: Station = Depends(get_station)):
    with st.db.session() as s:
        return [
            {"weekday": g.weekday, "hour": g.hour, "clock_id": g.clock_id}
            for g in s.scalars(select(GridSlot))
        ]


@router.put("/grid")
def put_grid(cells: list[GridCell], st: Station = Depends(get_station)):
    with st.db.session() as s:
        for cell in cells:
            s.execute(delete(GridSlot).where(GridSlot.weekday == cell.weekday, GridSlot.hour == cell.hour))
            if cell.clock_id:
                s.add(GridSlot(weekday=cell.weekday, hour=cell.hour, clock_id=cell.clock_id))
    return get_grid(st)


# ------------------------------------------------------------------ log
def log_entry_dict(st: Station, e: LogEntry) -> dict:
    return {
        "id": e.id,
        "air_hour": e.air_hour.isoformat(timespec="seconds"),
        "position": e.position,
        "slot_type": e.slot_type,
        "type_code": type_code(st.cfg, e.slot_type),
        "category": e.category,
        "media_id": e.media_id,
        "track_id": entry_track_id(e),
        "planned_start": e.planned_start.isoformat(timespec="seconds"),
        "started_at": e.started_at.isoformat(timespec="seconds") if e.started_at else None,
        "duration": round(e.duration, 2),
        "hard": e.hard,
        "status": e.status,
        "title": e.title,
        "artist": e.artist,
        "note": e.note,
        "has_art": bool(e.media and e.media.art_file),
    }


def _parse_hour(value: str | None) -> datetime:
    if not value:
        return hour_floor(datetime.now())
    try:
        return hour_floor(datetime.fromisoformat(value))
    except ValueError as exc:
        raise HTTPException(400, "hour must be ISO format, e.g. 2026-12-15T14:00") from exc


@router.get("/log")
def get_log(hour: str | None = None, hours: int = 1, st: Station = Depends(get_station)):
    start = _parse_hour(hour)
    end = start + timedelta(hours=max(1, min(hours, 24)))
    with st.db.session() as s:
        rows = s.scalars(
            select(LogEntry)
            .where(LogEntry.air_hour >= start, LogEntry.air_hour < end)
            .order_by(LogEntry.air_hour, LogEntry.position)
        )
        return {"hour": start.isoformat(timespec="seconds"), "entries": [log_entry_dict(st, e) for e in rows]}


class GenerateIn(BaseModel):
    hour: str


@router.post("/log/generate")
def generate(body: GenerateIn, st: Station = Depends(get_station)):
    h = _parse_hour(body.hour)
    with st.db.session() as s:
        try:
            entries = regenerate_hour(s, st.cfg, h)
        except LogLocked as exc:
            raise HTTPException(409, str(exc)) from exc
        result = {"hour": h.isoformat(timespec="seconds"), "entries": [log_entry_dict(st, e) for e in entries]}
    st.engine.refresh()
    return result


class InsertIn(BaseModel):
    hour: str
    position: int = 0
    slot_type: str = "file"
    media_id: int | None = None
    category: str = ""


@router.post("/log/insert")
def insert(body: InsertIn, st: Station = Depends(get_station)):
    h = _parse_hour(body.hour)
    if body.slot_type not in SLOT_TYPES:
        raise HTTPException(400, f"slot_type must be one of {SLOT_TYPES}")
    with st.db.session() as s:
        e = LogEntry(
            air_hour=h,
            position=body.position,
            slot_type=body.slot_type,
            category=body.category,
            planned_start=h,
            status="scheduled",
            hard=False,
            note="manual",
        )
        if body.media_id:
            m = s.get(Media, body.media_id)
            if m is None:
                raise HTTPException(404, "media not found")
            e.media_id, e.title, e.artist, e.duration = m.id, m.title, m.artist, m.play_length
            e.category = m.category
            if body.slot_type == "file" and m.kind in ("song", "jingle", "sting", "advert"):
                e.slot_type = m.kind
        elif body.slot_type in ("news", "traffic"):
            e.title = "News" if body.slot_type == "news" else "Traffic & Travel"
            e.duration = float(
                st.cfg.bulletins.nominal_news_s if body.slot_type == "news" else st.cfg.bulletins.nominal_traffic_s
            )
        elif body.slot_type == "show":
            if not body.category.strip():
                raise HTTPException(400, "category (the show name) is required for a show")
            planned = show_entry(s, h, body.category.strip(), h)
            if planned is None:
                raise HTTPException(400, "No show plugin is loaded")
            e.title, e.artist, e.duration = planned.title, planned.artist, planned.duration
            e.resolved_path = planned.resolved_path
        else:
            raise HTTPException(400, "media_id is required for this slot type")
        s.execute(
            update(LogEntry)
            .where(LogEntry.air_hour == h, LogEntry.position >= body.position)
            .values(position=LogEntry.position + 1)
        )
        s.add(e)
        s.flush()
        replan_hour(s, h)
    st.engine.refresh()
    return {"ok": True}


@router.delete("/log/entries/{entry_id}")
def remove_entry(entry_id: int, st: Station = Depends(get_station)):
    with st.db.session() as s:
        e = s.get(LogEntry, entry_id)
        if e is None:
            raise HTTPException(404)
        if e.status not in ("scheduled",):
            raise HTTPException(409, "Only scheduled items can be removed")
        h = e.air_hour
        s.delete(e)
        s.flush()
        replan_hour(s, h)
    st.engine.refresh()
    return {"ok": True}


class ReorderIn(BaseModel):
    hour: str
    ids: list[int]


@router.post("/log/reorder")
def reorder(body: ReorderIn, st: Station = Depends(get_station)):
    h = _parse_hour(body.hour)
    with st.db.session() as s:
        entries = {e.id: e for e in s.scalars(select(LogEntry).where(LogEntry.air_hour == h))}
        if set(body.ids) != set(entries):
            raise HTTPException(400, "ids must list every entry of the hour exactly once")
        for pos, eid in enumerate(body.ids):
            e = entries[eid]
            if e.status != "scheduled" and e.position != pos:
                raise HTTPException(409, "Aired or queued items cannot be moved")
            e.position = pos
        s.flush()
        replan_hour(s, h)
    st.engine.refresh()
    return {"ok": True}


@router.get("/log/history")
def history(limit: int = 50, st: Station = Depends(get_station)):
    with st.db.session() as s:
        rows = s.scalars(
            select(LogEntry)
            .where(LogEntry.started_at.is_not(None))
            .order_by(LogEntry.started_at.desc())
            .limit(min(limit, 500))
        )
        return [log_entry_dict(st, e) for e in rows]


@router.get("/log/hours")
def log_hours(st: Station = Depends(get_station)):
    with st.db.session() as s:
        rows = s.execute(
            select(LogEntry.air_hour, func.count()).group_by(LogEntry.air_hour).order_by(LogEntry.air_hour.desc()).limit(72)
        ).all()
        return [{"hour": h.isoformat(timespec="seconds"), "count": n} for h, n in rows]
