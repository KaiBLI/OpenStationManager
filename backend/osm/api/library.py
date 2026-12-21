# SPDX-License-Identifier: GPL-3.0-or-later
"""Library endpoints."""
from __future__ import annotations

import os
import re
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy import func, or_, select

from ..library import import_file, is_audio, scan_library
from ..models import MEDIA_KINDS, Media
from ..station import Station, get_station

router = APIRouter(prefix="/api/media", tags=["library"])


def media_dict(m: Media) -> dict:
    return {
        "id": m.id,
        "path": m.path,
        "file": Path(m.path).name,
        "kind": m.kind,
        "category": m.category,
        "title": m.title,
        "artist": m.artist,
        "album": m.album,
        "year": m.year,
        "isrc": m.isrc,
        "external_id": m.external_id,
        "track_id": m.track_id,
        "duration": round(m.duration, 2),
        "cue_in": m.cue_in,
        "cue_out": m.cue_out,
        "intro": m.intro,
        "has_art": bool(m.art_file),
        "enabled": m.enabled,
        "missing": m.missing,
        "play_count": m.play_count,
        "last_played": m.last_played.isoformat(timespec="seconds") if m.last_played else None,
    }


@router.get("")
def list_media(
    kind: str = "",
    category: str | None = None,
    q: str = "",
    limit: int = 100,
    offset: int = 0,
    st: Station = Depends(get_station),
):
    with st.db.session() as s:
        stmt = select(Media)
        if kind:
            stmt = stmt.where(Media.kind == kind)
        if category is not None:
            stmt = stmt.where(Media.category == category)
        if q:
            like = f"%{q}%"
            stmt = stmt.where(or_(Media.title.ilike(like), Media.artist.ilike(like), Media.album.ilike(like)))
        total = s.scalar(select(func.count()).select_from(stmt.subquery()))
        rows = s.scalars(stmt.order_by(Media.artist, Media.title).limit(min(limit, 1000)).offset(offset))
        return {"total": total, "items": [media_dict(m) for m in rows]}


@router.get("/categories")
def categories(st: Station = Depends(get_station)):
    with st.db.session() as s:
        rows = s.execute(
            select(Media.kind, Media.category, func.count())
            .where(Media.missing.is_(False))
            .group_by(Media.kind, Media.category)
            .order_by(Media.kind, Media.category)
        ).all()
        return [{"kind": k, "category": c, "count": n} for k, c, n in rows]


class MediaPatch(BaseModel):
    kind: str | None = None
    category: str | None = None
    title: str | None = None
    artist: str | None = None
    album: str | None = None
    year: str | None = None
    isrc: str | None = None
    external_id: str | None = None
    cue_in: float | None = None
    cue_out: float | None = None
    intro: float | None = None
    enabled: bool | None = None


@router.patch("/{media_id}")
def patch_media(media_id: int, body: MediaPatch, st: Station = Depends(get_station)):
    data = body.model_dump(exclude_none=True)
    if "kind" in data and data["kind"] not in MEDIA_KINDS:
        raise HTTPException(400, f"kind must be one of {MEDIA_KINDS}")
    with st.db.session() as s:
        m = s.get(Media, media_id)
        if m is None:
            raise HTTPException(404)
        for k, v in data.items():
            setattr(m, k, v)
        s.flush()
        return media_dict(m)


@router.post("/scan")
def scan(st: Station = Depends(get_station)):
    with st.db.session() as s:
        return scan_library(s, st.cfg).as_dict()


_SAFE = re.compile(r"[^A-Za-z0-9 ._()&,'-]+")


def safe_name(name: str) -> str:
    name = _SAFE.sub("_", Path(name).name).strip(" .")
    return name or "upload"


@router.post("/upload")
async def upload(
    file: UploadFile = File(...),
    kind: str = Form("song"),
    category: str = Form(""),
    st: Station = Depends(get_station),
):
    if kind not in ("song", "jingle", "sting", "advert", "programme"):
        raise HTTPException(400, "kind must be song, jingle, sting, advert or programme")
    p = st.cfg.paths
    folders = {"song": p.music, "jingle": p.jingles, "sting": p.jingles, "advert": p.adverts, "programme": p.programmes}
    base = Path(folders[kind])
    folder = base / safe_name(category) if category else base
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / safe_name(file.filename or "upload.mp3")
    if not is_audio(dest):
        raise HTTPException(400, "Unsupported audio file type")
    tmp = dest.with_name(f".{dest.name}.part")
    with tmp.open("wb") as fh:
        while chunk := await file.read(1 << 20):
            fh.write(chunk)
    os.replace(tmp, dest)
    with st.db.session() as s:
        m = import_file(s, st.cfg, dest, kind, category)
        return media_dict(m)
