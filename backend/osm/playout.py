# SPDX-License-Identifier: GPL-3.0-or-later
"""Playout engine.

Keeps exactly one item waiting in Liquidsoap's request queue.  Liquidsoap
reports each item as it starts (``POST /api/playout/started``) and the engine
then decides and pushes the next one, so choices are made with up-to-date
timing:

* a song that would make the next hard-timed item late is dropped;
* if a hard-timed item would start too early, a filler song is inserted;
* news/traffic resolve to the newest bulletin at queue time.

The optional top-of-hour file is separate: shortly before each hour it is
pushed to a second Liquidsoap queue that only plays from hh:00:00 exactly,
cutting whatever is on air; the normal queue then carries on after it.
"""
from __future__ import annotations

import asyncio
import logging
import socket
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from pathlib import Path

from . import bulletins, plugins, settings
from .config import Config
from .db import Database
from .events import EventBus
from .icy import TrackInfoItem, build_metadata, encode_track_info
from .models import MUSIC_TYPES, TOH_TYPE, ClockItem, LogEntry, Media
from .models import Block, BlockSlot
from .scheduler import HOUR, Rotation, droppable, ensure_logs, filler_entry, filler_pools, hour_floor, pick_filler

log = logging.getLogger(__name__)

HARD_SKIP_AFTER_S = 300  # a hard item this late is dropped (e.g. stale news)

# Top of hour: the file is pushed between TOH_LEAD_S and TOH_MIN_LEAD_S before
# the hour. Liquidsoap plays it only during the first TOH_WINDOW_S seconds of
# the hour (see osm.liq), so a push that came too late is never aired late.
TOH_LEAD_S = 45
TOH_MIN_LEAD_S = 2
TOH_WINDOW_S = 30


# ---------------------------------------------------------------- liquidsoap
class LiquidsoapClient:
    """Minimal blocking client for Liquidsoap's telnet server."""

    def __init__(self, host: str, port: int, timeout: float = 3.0):
        self.host, self.port, self.timeout = host, port, timeout
        self._sock: socket.socket | None = None
        self._lock = threading.Lock()

    def close(self) -> None:
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass
        self._sock = None

    def command(self, cmd: str) -> str:
        with self._lock:
            for attempt in (1, 2):
                try:
                    if self._sock is None:
                        self._sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
                    self._sock.sendall(cmd.encode("utf-8") + b"\n")
                    buf = b""
                    while not buf.endswith(b"END\r\n") and not buf.endswith(b"END\n"):
                        chunk = self._sock.recv(4096)
                        if not chunk:
                            raise ConnectionError("closed")
                        buf += chunk
                    text = buf.decode("utf-8", "replace")
                    return text.rsplit("END", 1)[0].strip()
                except OSError:
                    self.close()
                    if attempt == 2:
                        raise
        raise ConnectionError("unreachable")

    def ping(self) -> bool:
        try:
            self.command("version")
            return True
        except OSError:
            return False


def _q(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")


def request_uri(entry: LogEntry, path: str, media: Media | None) -> str:
    ann: dict[str, str] = {
        "osm_entry": str(entry.id),
        "title": entry.title,
        "artist": entry.artist,
        "osm_type": entry.slot_type,
    }
    if media is not None:
        if media.cue_in > 0:
            ann["liq_cue_in"] = f"{media.cue_in:.3f}"
        if media.cue_out > 0:
            ann["liq_cue_out"] = f"{media.cue_out:.3f}"
    if entry.slot_type not in MUSIC_TYPES:
        # Speech and imaging should start clean rather than fade in.
        ann["liq_fade_in"] = "0."
    body = ",".join(f'{k}="{_q(v)}"' for k, v in ann.items())
    return f"annotate:{body}:{path}"


# ---------------------------------------------------------------- decisions
def playing_entry(session: Session) -> LogEntry | None:
    return session.scalar(
        select(LogEntry).where(LogEntry.status == "playing").order_by(LogEntry.started_at.desc()).limit(1)
    )


def queued_entries(session: Session) -> list[LogEntry]:
    return list(
        session.scalars(
            select(LogEntry)
            .where(LogEntry.status == "queued", LogEntry.slot_type != TOH_TYPE)
            .order_by(LogEntry.air_hour, LogEntry.position)
        )
    )


def expected_free_time(session: Session, now: datetime) -> datetime:
    t = now
    playing = playing_entry(session)
    if playing and playing.started_at:
        t = max(now, playing.started_at + timedelta(seconds=playing.duration))
    for q in queued_entries(session):
        t += timedelta(seconds=q.duration)
    return t


def upcoming_entries(session: Session, now: datetime, limit: int = 50) -> list[LogEntry]:
    return list(
        session.scalars(
            select(LogEntry)
            .where(LogEntry.status == "scheduled", LogEntry.air_hour >= hour_floor(now) - HOUR)
            .order_by(LogEntry.air_hour, LogEntry.position)
            .limit(limit)
        )
    )


def _block_of(session: Session, e: LogEntry) -> Block | None:
    if not e.source.startswith("block:"):
        return None
    slot = session.get(BlockSlot, int(e.source.split(":")[1]))
    return slot.block if slot else None


def _insert_filler(session: Session, cfg: Config, before: LogEntry, at: datetime, gap: float) -> LogEntry | None:
    rotation = Rotation.load(session, cfg, at)
    pools = filler_pools(session, cfg, _block_of(session, before))
    media = pick_filler(session, pools, at, rotation, gap + cfg.scheduler.late_tolerance_s)
    if media is None:
        return None
    session.execute(
        update(LogEntry)
        .where(LogEntry.air_hour == before.air_hour, LogEntry.position >= before.position)
        .values(position=LogEntry.position + 1)
    )
    filler = filler_entry(before.air_hour, media, at)
    filler.position = before.position - 1
    filler.status = "scheduled"
    filler.hard = False
    filler.source = before.source
    session.add(filler)
    session.flush()
    return filler


def choose_next(session: Session, cfg: Config, now: datetime) -> LogEntry | None:
    """Pick the next log entry to air, applying timing corrections."""
    ensure_logs(session, cfg, now)
    # Anything left over from hours before the previous one is history.
    session.execute(
        update(LogEntry)
        .where(LogEntry.status == "scheduled", LogEntry.air_hour < hour_floor(now) - HOUR)
        .values(status="skipped", note="expired")
    )
    late = cfg.scheduler.late_tolerance_s
    early = cfg.scheduler.early_tolerance_s
    t = expected_free_time(session, now)
    cold_start = playing_entry(session) is None and not queued_entries(session)
    candidates = upcoming_entries(session, now)
    for i, e in enumerate(candidates):
        if e.hard:
            lateness = (t - e.planned_start).total_seconds()
            if lateness > HARD_SKIP_AFTER_S:
                e.status, e.note = "skipped", "missed hard time"
                continue
            gap = -lateness
            if gap > early:
                filler = _insert_filler(session, cfg, e, t, gap)
                if filler is not None:
                    return filler
            return e
        planned_end = e.planned_start + timedelta(seconds=e.duration)
        if cold_start and planned_end < now:
            e.status, e.note = "skipped", "missed (start-up)"
            continue
        if droppable(e):
            nxt_hard = next((x for x in candidates[i + 1 :] if x.hard), None)
            if nxt_hard is not None:
                finish = t + timedelta(seconds=e.duration)
                if (finish - nxt_hard.planned_start).total_seconds() > late:
                    e.status, e.note = "skipped", "dropped for timing"
                    continue
        return e
    return None


@dataclass
class Resolved:
    path: str
    media: Media | None


def resolve_entry(session: Session, cfg: Config, e: LogEntry) -> Resolved | None:
    if e.slot_type in ("news", "traffic"):
        b = bulletins.latest_bulletin(cfg, e.slot_type)
        if b is None:
            return None
        path, length, note = bulletins.with_bed(session, cfg, e.slot_type, b)
        e.resolved_path = str(path)
        e.duration = length
        e.note = note
        return Resolved(str(path), None)
    if e.slot_type == "show":
        return resolve_show(session, e)
    media = session.get(Media, e.media_id) if e.media_id else None
    if media is None or media.missing or not media.enabled:
        return None
    e.resolved_path = media.path
    e.title, e.artist, e.duration = media.title, media.artist, media.play_length
    return Resolved(media.path, media)


def resolve_show(session: Session, e: LogEntry) -> Resolved | None:
    """Ask the show plugin for a local file (it never downloads here)."""
    found = plugins.active.show_provider(e.category)
    if found is None:
        e.note = "no show plugin loaded"
        return None
    provider, show = found
    try:
        path = provider.resolve(session, show, e)
    except Exception:
        log.exception("Show plugin failed to resolve '%s'", e.category)
        path = None
    if not path or not Path(path).is_file():
        e.note = e.note if e.note and e.note != "episode not chosen yet" else "episode not downloaded"
        return None
    e.resolved_path = str(path)
    length = bulletins.duration_of(Path(path))
    if length > 0:
        e.duration = length
    return Resolved(str(path), None)


def mark_started(session: Session, entry_id: int, now: datetime) -> LogEntry | None:
    e = session.get(LogEntry, entry_id) if entry_id else None
    for p in session.scalars(select(LogEntry).where(LogEntry.status == "playing")):
        p.status = "played"
        p.ended_at = now
        cut_short = p.started_at and p.started_at + timedelta(seconds=p.duration - 2) > now
        if e is not None and e.slot_type == TOH_TYPE and cut_short:
            p.note = "faded for top of hour"
    if e is None:
        return None
    # Anything queued ahead of it that never started was lost. The top-of-hour
    # file plays from its own queue, so what is waiting in the main queue
    # still airs after it.
    if e.slot_type != TOH_TYPE:
        for q in queued_entries(session):
            if q.id != e.id and (q.air_hour, q.position) < (e.air_hour, e.position):
                q.status, q.note = "skipped", "not aired"
    e.status = "playing"
    e.started_at = now
    if e.media_id:
        media = session.get(Media, e.media_id)
        if media:
            media.last_played = now
            media.play_count += 1
    return e


# ---------------------------------------------------------------- now playing
def type_code(cfg: Config, slot_type: str) -> str:
    return cfg.metadata.type_codes.get(slot_type, "O")


def entry_track_id(e: LogEntry) -> str:
    if e.media is not None:
        return e.media.track_id
    if e.resolved_path:
        from pathlib import Path

        return Path(e.resolved_path).stem
    return f"{e.slot_type}-{e.id}"


def entry_dict(cfg: Config, e: LogEntry, start: datetime | None = None) -> dict[str, Any]:
    art = bool(e.media and e.media.art_file)
    return {
        "entry_id": e.id,
        "type": e.slot_type,
        "type_code": type_code(cfg, e.slot_type),
        "category": e.category,
        "title": e.title,
        "artist": e.artist,
        "album": e.media.album if e.media else "",
        "year": e.media.year if e.media else "",
        "isrc": e.media.isrc if e.media else "",
        "track_id": entry_track_id(e),
        "media_id": e.media_id,
        "duration": round(e.duration, 2),
        "start": (start or e.started_at or e.planned_start).isoformat(timespec="seconds"),
        "start_unix": int((start or e.started_at or e.planned_start).timestamp()),
        "artwork": f"{cfg.station.public_url.rstrip('/')}/art/{e.media_id}" if art else "",
        "hard": bool(e.hard),
        "status": e.status,
    }


def build_now_playing(session: Session, cfg: Config, now: datetime) -> dict[str, Any]:
    playing = playing_entry(session)
    current = entry_dict(cfg, playing) if playing else None
    t = now
    if playing and playing.started_at:
        t = max(now, playing.started_at + timedelta(seconds=playing.duration))
    nxt = []
    # Enough items that the music-only lookahead in track_info can be filled.
    want = max(cfg.metadata.lookahead * 4, 10)
    for e in queued_entries(session) + upcoming_entries(session, now, limit=want):
        if len(nxt) >= want:
            break
        nxt.append(entry_dict(cfg, e, start=t))
        t += timedelta(seconds=e.duration)
    return {
        "station": cfg.station.name,
        "now": current,
        "next": nxt,
        "server_time": now.isoformat(timespec="seconds"),
    }


class MetadataState:
    """Turns now-playing into the ICY string; remembers the last song."""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.last_song_title = ""
        self.stream_title = ""
        self.stream_url = ""
        self.track_info = ""

    def _non_music_title(self, cur: dict[str, Any] | None) -> str:
        mode = self.cfg.metadata.non_music_title
        if mode == "item" and cur:
            return cur["title"]
        if mode == "keep" and self.last_song_title:
            return self.last_song_title
        if mode == "station":
            return self.cfg.station.name
        return ""

    def update(self, np: dict[str, Any]) -> None:
        m = self.cfg.metadata
        music = set(m.music_types)
        cur = np.get("now")
        items: list[TrackInfoItem] = []
        if cur is not None and cur["type"] in music:
            title = m.title_format.format(**cur).strip(" -")
            self.last_song_title = title
            self.stream_title = title
            self.stream_url = cur["artwork"] if m.stream_url == "artwork" else ""
            items.append(TrackInfoItem(m.status_now, cur["start_unix"], cur["type_code"], cur["track_id"]))
        else:
            self.stream_title = self._non_music_title(cur)
            self.stream_url = ""
        upcoming = [n for n in np.get("next", []) if n["type"] in music][: m.lookahead]
        for n in upcoming:
            items.append(TrackInfoItem(m.status_next, n["start_unix"], n["type_code"], n["track_id"]))
        self.track_info = encode_track_info(items) if items else ""

    def text(self, now: datetime | None = None) -> str:
        return build_metadata(
            self.stream_title,
            self.stream_url,
            self.cfg.metadata.inf,
            self.track_info,
            now or datetime.now(timezone.utc),
        )


# ---------------------------------------------------------------- engine
@dataclass
class EngineStatus:
    liquidsoap: bool = False
    last_error: str = ""
    last_push: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


class PlayoutEngine:
    def __init__(self, cfg: Config, db: Database, events: EventBus):
        self.cfg = cfg
        self.db = db
        self.events = events
        self.ls = LiquidsoapClient(cfg.liquidsoap.telnet_host, cfg.liquidsoap.telnet_port)
        self.status = EngineStatus()
        self.meta = MetadataState(cfg)
        self.now_playing: dict[str, Any] = {"station": cfg.station.name, "now": None, "next": []}
        self.external_now: dict[str, Any] | None = None
        self._lock = threading.Lock()

    # -- called from the API ------------------------------------------------
    def on_started(self, entry_id: int, title: str = "", artist: str = "") -> None:
        now = datetime.now()
        with self._lock, self.db.session() as s:
            e = mark_started(s, entry_id, now)
            self.external_now = None
            if e is None and (title or artist):
                self.external_now = {"title": title, "artist": artist, "start": now.isoformat(timespec="seconds")}
            self._refresh(s, now)
        self.wake()

    def skip(self) -> str:
        return self.ls.command("osm.skip")

    def refresh(self) -> None:
        with self._lock, self.db.session() as s:
            self._refresh(s, datetime.now())

    def wake(self) -> None:
        threading.Thread(target=self._tick_safe, daemon=True).start()

    # -- internals ----------------------------------------------------------
    def _refresh(self, s: Session, now: datetime) -> None:
        np = build_now_playing(s, self.cfg, now)
        if np["now"] is None and self.external_now:
            np["now"] = {
                "entry_id": None, "type": "file", "type_code": type_code(self.cfg, "file"),
                "category": "", "title": self.external_now["title"], "artist": self.external_now["artist"],
                "album": "", "year": "", "isrc": "", "track_id": "", "media_id": None, "duration": 0,
                "start": self.external_now["start"], "start_unix": int(now.timestamp()),
                "artwork": "", "hard": False, "status": "playing",
            }
        self.meta.update(np)
        np["icy"] = self.meta.text()
        changed = {k: v for k, v in np.items() if k not in ("server_time", "icy")} != {
            k: v for k, v in self.now_playing.items() if k not in ("server_time", "icy")
        }
        self.now_playing = np
        if changed:
            self.events.publish("nowplaying", np)

    def _tick_safe(self) -> None:
        try:
            self.tick()
            self.status.last_error = ""
        except Exception as exc:  # keep the loop alive
            log.exception("Playout tick failed")
            self.status.last_error = str(exc)

    def tick(self, now: datetime | None = None) -> None:
        with self._lock:
            alive = self.ls.ping()
            if alive != self.status.liquidsoap:
                self.status.liquidsoap = alive
                self.events.publish("status", {"liquidsoap": alive})
                if alive:
                    self._on_liquidsoap_connected()
            now = now or datetime.now()
            with self.db.session() as s:
                if alive:
                    self._expire_stuck(s, now)
                    self._top_of_hour(s, now)
                    if not queued_entries(s):
                        self._push_next(s, now)
                else:
                    ensure_logs(s, self.cfg, now)
                self._refresh(s, now)

    def _on_liquidsoap_connected(self) -> None:
        """After a (re)connect, re-sync our idea of the queue with Liquidsoap's."""
        try:
            pending = self.ls.command(f"{self.cfg.liquidsoap.queue_id}.queue").strip()
        except OSError:
            return
        if not pending:
            with self.db.session() as s:
                for q in queued_entries(s):
                    q.status, q.queued_at = "scheduled", None

    def _expire_stuck(self, s: Session, now: datetime) -> None:
        playing = playing_entry(s)
        for q in queued_entries(s):
            if q.queued_at is None:
                continue
            if playing and playing.started_at:
                deadline = playing.started_at + timedelta(seconds=playing.duration + 30)
            else:
                deadline = q.queued_at + timedelta(seconds=30)
            if now > deadline:
                q.status, q.note = "skipped", "liquidsoap did not play it"

    def _top_of_hour(self, s: Session, now: datetime) -> None:
        """Queue the top-of-hour file for the coming hour, once."""
        top = hour_floor(now) + HOUR
        # A previous one that Liquidsoap never started will not play now.
        for q in s.scalars(select(LogEntry).where(LogEntry.slot_type == TOH_TYPE, LogEntry.status == "queued")):
            if now > q.air_hour + timedelta(seconds=TOH_WINDOW_S + 5):
                q.status, q.note = "skipped", "liquidsoap did not play it"
        lead = (top - now).total_seconds()
        if not TOH_MIN_LEAD_S <= lead <= TOH_LEAD_S:
            return
        toh = settings.top_of_hour(s)
        if not toh.enabled or toh.media_id is None:
            return
        if s.scalar(select(LogEntry.id).where(LogEntry.slot_type == TOH_TYPE, LogEntry.air_hour == top)):
            return  # already handled for this hour
        ensure_logs(s, self.cfg, top)  # so the new entry goes ahead of the hour's log
        media = s.get(Media, toh.media_id)
        e = LogEntry(
            air_hour=top,
            position=0,
            slot_type=TOH_TYPE,
            category=media.category if media else "",
            media_id=media.id if media else None,
            planned_start=top,
            duration=media.play_length if media else 0.0,
            hard=True,
            title=media.title if media else "",
            artist=media.artist if media else "",
            note="top of hour",
            status="queued",
            queued_at=now,
        )
        queue = self.cfg.liquidsoap.toh_queue_id
        if media is None or media.missing or not media.enabled:
            e.status, e.note = "skipped", "top-of-hour file unavailable"
        elif self.ls.command(f"{queue}.queue").strip():
            e.status, e.note = "skipped", "previous top-of-hour file still waiting in Liquidsoap"
        s.execute(
            update(LogEntry).where(LogEntry.air_hour == top).values(position=LogEntry.position + 1)
        )
        s.add(e)
        s.flush()
        if e.status != "queued":
            log.warning("Top of hour %s skipped: %s", f"{top:%H:%M}", e.note)
            return
        e.resolved_path = media.path
        reply = self.ls.command(f"{queue}.push {request_uri(e, media.path, media)}")
        self.status.last_push = f"{now:%H:%M:%S} #{e.id} top of hour: {e.title} ({reply})"
        log.info("Queued top of hour #%s for %s: %s", e.id, f"{top:%H:%M}", e.title)

    def _push_next(self, s: Session, now: datetime) -> None:
        for _ in range(20):  # skip unresolvable items (e.g. no fresh news)
            e = choose_next(s, self.cfg, now)
            if e is None:
                return
            r = resolve_entry(s, self.cfg, e)
            if r is None:
                e.status = "skipped"
                e.note = e.note or "unavailable"
                if e.slot_type in ("news", "traffic"):
                    e.note = "no current bulletin"
                continue
            s.flush()
            uri = request_uri(e, r.path, r.media)
            reply = self.ls.command(f"{self.cfg.liquidsoap.queue_id}.push {uri}")
            e.status = "queued"
            e.queued_at = now
            self.status.last_push = f"{now:%H:%M:%S} #{e.id} {e.artist} - {e.title} ({reply})"
            log.info("Queued #%s %s: %s - %s", e.id, e.slot_type, e.artist, e.title)
            return

    async def run(self) -> None:
        while True:
            await asyncio.to_thread(self._tick_safe)
            await asyncio.sleep(1.0)
