# SPDX-License-Identifier: GPL-3.0-or-later
"""On-air endpoints: now playing, playout control, bulletins, stream, artwork."""
from __future__ import annotations

import asyncio
import hmac
import os
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, File, Header, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse

from .. import __version__, bulletins
from ..icy import parse_metadata, decode_track_info
from ..models import Media
from ..station import Station, get_station
from .library import safe_name

router = APIRouter(tags=["on-air"])


# ------------------------------------------------------------ now playing
@router.get("/api/nowplaying")
def now_playing(st: Station = Depends(get_station)):
    np = dict(st.engine.now_playing)
    np["icy"] = st.engine.meta.text()
    return np


@router.get("/api/status")
def status(st: Station = Depends(get_station)):
    return {
        "version": __version__,
        "station": st.cfg.station.name,
        "liquidsoap": st.engine.status.liquidsoap,
        "last_error": st.engine.status.last_error,
        "last_push": st.engine.status.last_push,
        "source_connected": st.hub.source_connected,
        "source_info": st.hub.source_info,
        "listeners": st.hub.listener_count,
        "bytes_in": st.hub.bytes_in,
        "stream_url": f"{st.cfg.station.public_url.rstrip('/')}{st.cfg.stream.mount}",
        "server_time": datetime.now().isoformat(timespec="seconds"),
    }


@router.get("/api/metadata")
def metadata_preview(st: Station = Depends(get_station)):
    text = st.engine.meta.text()
    fields = parse_metadata(text)
    decoded = decode_track_info(fields["track_info"]) if fields.get("track_info") else []
    return {
        "icy": text,
        "fields": fields,
        "track_info": decoded,
        "metaint": st.cfg.metadata.metaint,
        "config": {
            "title_format": st.cfg.metadata.title_format,
            "non_music_title": st.cfg.metadata.non_music_title,
            "stream_url": st.cfg.metadata.stream_url,
            "inf": st.cfg.metadata.inf,
            "lookahead": st.cfg.metadata.lookahead,
            "music_types": st.cfg.metadata.music_types,
            "type_codes": st.cfg.metadata.type_codes,
        },
    }


# ------------------------------------------------------------ playout control
@router.post("/api/playout/started")
def playout_started(
    entry: str = "",
    title: str = "",
    artist: str = "",
    x_osm_token: str = Header(default=""),
    st: Station = Depends(get_station),
):
    token = st.cfg.liquidsoap.playout_token
    if token and not hmac.compare_digest(token, x_osm_token):
        raise HTTPException(403)
    # Emergency-playlist tracks carry no osm_entry; they arrive as entry="".
    st.engine.on_started(int(entry) if entry.isdigit() else 0, title, artist)
    return {"ok": True}


@router.post("/api/playout/skip")
def playout_skip(st: Station = Depends(get_station)):
    try:
        return {"ok": True, "reply": st.engine.skip()}
    except OSError as exc:
        raise HTTPException(503, f"Liquidsoap unreachable: {exc}") from exc


# ------------------------------------------------------------ bulletins
@router.get("/api/bulletins")
def bulletin_status(st: Station = Depends(get_station)):
    out = {}
    for kind in ("news", "traffic"):
        items = bulletins.list_bulletins(st.cfg, kind)
        latest = bulletins.latest_bulletin(st.cfg, kind)
        out[kind] = {
            "folder": str(bulletins.folder_for(st.cfg, kind)),
            "max_age_min": bulletins.max_age_s(st.cfg, kind) / 60,
            "current": latest.as_dict() if latest else None,
            "files": [b.as_dict() for b in items[:20]],
        }
    out["sources"] = [
        {"kind": s.kind, "url": s.url, "interval_s": s.interval_s, "last": st.fetcher.last_result.get(s.url, "")}
        for s in st.cfg.bulletins.sources
    ]
    return out


@router.post("/api/bulletins/{kind}/upload")
async def bulletin_upload(kind: str, file: UploadFile = File(...), st: Station = Depends(get_station)):
    if kind not in ("news", "traffic"):
        raise HTTPException(404)
    folder = bulletins.folder_for(st.cfg, kind)
    folder.mkdir(parents=True, exist_ok=True)
    ext = Path(file.filename or "x.mp3").suffix.lower() or ".mp3"
    name = safe_name(f"{kind}-{datetime.now():%Y%m%d-%H%M%S}{ext}")
    tmp = folder / f".{name}.part"
    with tmp.open("wb") as fh:
        while chunk := await file.read(1 << 20):
            fh.write(chunk)
    os.replace(tmp, folder / name)
    return {"ok": True, "file": name}


@router.post("/api/bulletins/fetch")
async def bulletin_fetch(st: Station = Depends(get_station)):
    results = []
    for src in st.cfg.bulletins.sources:
        try:
            p = await asyncio.to_thread(st.fetcher.fetch_once, src)
            results.append({"url": src.url, "saved": p.name if p else None})
        except Exception as exc:
            results.append({"url": src.url, "error": str(exc)})
    return results


# ------------------------------------------------------------ stream + art
@router.get("/stream.m3u")
@router.get("/listen.m3u")
def playlist(st: Station = Depends(get_station)):
    url = f"{st.cfg.station.public_url.rstrip('/')}{st.cfg.stream.mount}"
    return PlainTextResponse(f"{url}\n", media_type="audio/x-mpegurl")


async def stream_response(request: Request, st: Station) -> StreamingResponse:
    want_meta = request.headers.get("icy-metadata", "0").strip() == "1"
    headers = {
        "Cache-Control": "no-cache, no-store",
        "Pragma": "no-cache",
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Expose-Headers": "Icy-MetaInt,Icy-Br,Icy-Description,Icy-Genre,Icy-Name,Ice-Audio-Info,Icy-Url",
        "icy-br": str(st.cfg.stream.bitrate),
        "icy-description": st.cfg.station.description,
        "icy-genre": st.cfg.station.genre,
        "icy-name": st.cfg.station.name,
        "icy-pub": "1",
        "icy-url": st.cfg.station.url,
        "ice-audio-info": f"ice-channels=2;ice-bitrate={st.cfg.stream.bitrate};ice-samplerate=44100;",
    }
    if want_meta:
        headers["icy-metaint"] = str(st.cfg.metadata.metaint)
    return StreamingResponse(
        st.hub.listen(want_meta, st.engine.meta.text), media_type="audio/mpeg", headers=headers
    )


@router.get("/art/{media_id}")
def artwork(media_id: str, st: Station = Depends(get_station)):
    mid = media_id.split(".")[0]
    if not mid.isdigit():
        raise HTTPException(404)
    with st.db.session() as s:
        m = s.get(Media, int(mid))
        if m is None or not m.art_file:
            raise HTTPException(404)
        path = Path(st.cfg.paths.art_cache) / m.art_file
        mime = m.art_mime or "image/jpeg"
    if not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, media_type=mime, headers={"Cache-Control": "public, max-age=3600"})


# ------------------------------------------------------------ live events
@router.websocket("/api/ws")
async def ws(websocket: WebSocket):
    st: Station = websocket.app.state.station
    await websocket.accept()
    q = st.events.subscribe()
    try:
        np = dict(st.engine.now_playing)
        np["icy"] = st.engine.meta.text()
        await websocket.send_json({"type": "nowplaying", "data": np})
        while True:
            msg = await q.get()
            await websocket.send_text(msg)
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        st.events.unsubscribe(q)
