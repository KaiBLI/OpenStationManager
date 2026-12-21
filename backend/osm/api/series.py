# SPDX-License-Identifier: GPL-3.0-or-later
"""Programme series: episodes in order and which one plays next."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select

from ..models import Media
from ..scheduler import last_episode_id, peek_next_episode, series_episodes
from ..settings import series_next, set_series_next
from ..station import Station, get_station

router = APIRouter(prefix="/api/series", tags=["series"])


def _ep(m: Media | None) -> dict | None:
    if m is None:
        return None
    return {"id": m.id, "title": m.title, "duration": round(m.play_length, 2), "last_played": m.last_played}


@router.get("")
def list_series(st: Station = Depends(get_station)):
    with st.db.session() as s:
        names = s.scalars(
            select(Media.category)
            .where(Media.kind == "programme", Media.category != "")
            .group_by(Media.category)
            .order_by(func.lower(Media.category))
        ).all()
        overrides = series_next(s)
        out = []
        for name in names:
            episodes = series_episodes(s, name)
            last = last_episode_id(s, name)
            out.append({
                "name": name,
                "episodes": len(episodes),
                "last": _ep(s.get(Media, last)) if last else None,
                "next": _ep(peek_next_episode(s, name)),
                "next_is_manual": name in overrides,
            })
        return out


@router.get("/{name}/episodes")
def episodes(name: str, st: Station = Depends(get_station)):
    with st.db.session() as s:
        return [_ep(m) for m in series_episodes(s, name)]


class NextIn(BaseModel):
    series: str
    media_id: int | None = None  # None: go back to carrying on in order


@router.put("/next")
def set_next(body: NextIn, st: Station = Depends(get_station)):
    with st.db.session() as s:
        if body.media_id is not None and body.media_id not in {m.id for m in series_episodes(s, body.series)}:
            raise HTTPException(400, "That file is not an episode of this series")
        set_series_next(s, body.series, body.media_id)
        return {"series": body.series, "next": _ep(peek_next_episode(s, body.series))}
