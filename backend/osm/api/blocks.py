# SPDX-License-Identifier: GPL-3.0-or-later
"""Programme blocks: content for stretches of the week, and filler."""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from ..models import SLOT_TYPES, Block, BlockItem, BlockSlot
from ..settings import FILLER_KINDS, filler, set_filler
from ..station import Station, get_station

router = APIRouter(prefix="/api", tags=["blocks"])

WEEK_MIN = 7 * 24 * 60


class FillerPoolIn(BaseModel):
    kind: str
    category: str = ""


class BlockItemIn(BaseModel):
    slot_type: str = "series"
    category: str = ""
    media_id: int | None = None
    start_min: int | None = Field(default=None, ge=0, le=24 * 60)
    note: str = ""


class BlockSlotIn(BaseModel):
    weekday: int = Field(ge=0, le=6)
    start_min: int = Field(ge=0, lt=24 * 60)
    duration_min: int = Field(ge=5, le=24 * 60)


class BlockIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    color: str = "#22c55e"
    fill_with_repeat: bool = False
    filler: list[FillerPoolIn] = []
    items: list[BlockItemIn] = []
    slots: list[BlockSlotIn] = []


def block_dict(b: Block) -> dict:
    return {
        "id": b.id,
        "name": b.name,
        "color": b.color,
        "fill_with_repeat": b.fill_with_repeat,
        "filler": b.filler,
        "items": [
            {"id": i.id, "slot_type": i.slot_type, "category": i.category, "media_id": i.media_id,
             "start_min": i.start_min, "note": i.note}
            for i in b.items
        ],
        "slots": [
            {"id": s.id, "weekday": s.weekday, "start_min": s.start_min, "duration_min": s.duration_min}
            for s in b.slots
        ],
    }


def _check_pools(pools: list[FillerPoolIn]) -> list[dict]:
    for p in pools:
        if p.kind not in FILLER_KINDS:
            raise HTTPException(400, f"filler kind must be one of {FILLER_KINDS}")
    return [{"kind": p.kind, "category": p.category} for p in pools]


def _ranges(weekday: int, start_min: int, duration_min: int) -> list[tuple[int, int]]:
    """Minutes-of-week ranges, split where the week wraps (Sunday -> Monday)."""
    a = weekday * 24 * 60 + start_min
    b = a + duration_min
    if b <= WEEK_MIN:
        return [(a, b)]
    return [(a, WEEK_MIN), (0, b - WEEK_MIN)]


def _fmt(weekday: int, start_min: int) -> str:
    days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    return f"{days[weekday]} {start_min // 60:02d}:{start_min % 60:02d}"


def _check(s, body: BlockIn, block_id: int | None) -> None:
    for item in body.items:
        if item.slot_type not in SLOT_TYPES:
            raise HTTPException(400, f"slot_type must be one of {SLOT_TYPES}")
        if item.slot_type == "series" and not item.category:
            raise HTTPException(400, "Choose a series for each series item")
        if item.slot_type == "show" and not item.category.strip():
            raise HTTPException(400, "Enter a show name for each show item")
        if item.slot_type == "file" and item.media_id is None:
            raise HTTPException(400, "Choose a file for each file item")
    shortest = min((x.duration_min for x in body.slots), default=None)
    for item in body.items:
        if item.start_min is not None and shortest is not None and item.start_min >= shortest:
            raise HTTPException(400, f"An item starts at +{item.start_min} min, after the block ends")
    taken: list[tuple[int, int, str]] = []
    others = s.scalars(select(BlockSlot).where(BlockSlot.block_id != (block_id or -1)))
    for o in others:
        for r in _ranges(o.weekday, o.start_min, o.duration_min):
            taken.append((*r, f"'{o.block.name}' ({_fmt(o.weekday, o.start_min)})"))
    for x in body.slots:
        for a, b in _ranges(x.weekday, x.start_min, x.duration_min):
            for ta, tb, label in taken:
                if a < tb and ta < b:
                    raise HTTPException(409, f"{_fmt(x.weekday, x.start_min)} overlaps {label}")
            taken.append((a, b, f"this block ({_fmt(x.weekday, x.start_min)})"))


def _apply(b: Block, body: BlockIn) -> None:
    b.name, b.color, b.fill_with_repeat = body.name, body.color, body.fill_with_repeat
    b.filler_json = json.dumps(_check_pools(body.filler)) if body.filler else ""
    b.items = [
        BlockItem(position=n, slot_type=i.slot_type, category=i.category, media_id=i.media_id,
                  start_min=i.start_min, note=i.note)
        for n, i in enumerate(body.items)
    ]
    b.slots = [BlockSlot(weekday=x.weekday, start_min=x.start_min, duration_min=x.duration_min) for x in body.slots]


@router.get("/blocks")
def list_blocks(st: Station = Depends(get_station)):
    with st.db.session() as s:
        return [block_dict(b) for b in s.scalars(select(Block).order_by(Block.name))]


@router.post("/blocks")
def create_block(body: BlockIn, st: Station = Depends(get_station)):
    with st.db.session() as s:
        _check(s, body, None)
        b = Block()
        _apply(b, body)
        s.add(b)
        s.flush()
        return block_dict(b)


@router.put("/blocks/{block_id}")
def update_block(block_id: int, body: BlockIn, st: Station = Depends(get_station)):
    with st.db.session() as s:
        b = s.get(Block, block_id)
        if b is None:
            raise HTTPException(404, "No such block")
        _check(s, body, block_id)
        _apply(b, body)
        s.flush()
        return block_dict(b)


@router.delete("/blocks/{block_id}")
def delete_block(block_id: int, st: Station = Depends(get_station)):
    with st.db.session() as s:
        b = s.get(Block, block_id)
        if b is None:
            raise HTTPException(404, "No such block")
        s.delete(b)
    return {"ok": True}


@router.get("/settings/filler")
def get_filler(st: Station = Depends(get_station)):
    with st.db.session() as s:
        return {"pools": filler(s), "fallback_song_category": st.cfg.scheduler.filler_category,
                "min_gap_s": st.cfg.scheduler.filler_min_gap_s}


class FillerIn(BaseModel):
    pools: list[FillerPoolIn] = []


@router.put("/settings/filler")
def put_filler(body: FillerIn, st: Station = Depends(get_station)):
    with st.db.session() as s:
        set_filler(s, _check_pools(body.pools))
        return {"pools": filler(s), "fallback_song_category": st.cfg.scheduler.filler_category,
                "min_gap_s": st.cfg.scheduler.filler_min_gap_s}
