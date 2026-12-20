# SPDX-License-Identifier: GPL-3.0-or-later
"""Station settings edited from the web UI."""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..models import Media
from ..scheduler import HOUR, hour_floor
from ..settings import TopOfHour, save_top_of_hour, top_of_hour
from ..station import Station, get_station

router = APIRouter(prefix="/api/settings", tags=["settings"])


class TopOfHourIn(BaseModel):
    enabled: bool = False
    media_id: int | None = None


def _toh_dict(s, toh: TopOfHour) -> dict:
    media = s.get(Media, toh.media_id) if toh.media_id else None
    return {
        "enabled": toh.enabled,
        "media_id": toh.media_id,
        "media": None
        if media is None
        else {
            "id": media.id,
            "kind": media.kind,
            "title": media.title,
            "artist": media.artist,
            "duration": round(media.play_length, 2),
            "available": media.enabled and not media.missing,
        },
        "next_top": (hour_floor(datetime.now()) + HOUR).isoformat(timespec="seconds"),
    }


@router.get("/top-of-hour")
def get_top_of_hour(st: Station = Depends(get_station)):
    with st.db.session() as s:
        return _toh_dict(s, top_of_hour(s))


@router.put("/top-of-hour")
def put_top_of_hour(body: TopOfHourIn, st: Station = Depends(get_station)):
    with st.db.session() as s:
        if body.media_id is not None and s.get(Media, body.media_id) is None:
            raise HTTPException(404, "No such media item")
        if body.enabled and body.media_id is None:
            raise HTTPException(400, "Choose a file before enabling the top of hour")
        toh = TopOfHour(enabled=body.enabled, media_id=body.media_id)
        save_top_of_hour(s, toh)
        return _toh_dict(s, toh)
