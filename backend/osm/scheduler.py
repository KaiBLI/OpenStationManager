# SPDX-License-Identifier: GPL-3.0-or-later
"""Log generation: turns clocks + the weekly grid into a playout log.

* A *clock* is an ordered list of slots for one hour.
* The *grid* maps every hour of the week to a clock.
* Songs are chosen by least-recent rotation within a category, honouring
  artist and title separation against both what has aired and what is
  already planned.
* Hard-timed slots (``hard_minute``) are anchored to that minute; songs before
  them are trimmed or padded so the plan lands close to the mark.  The live
  playout engine corrects any remaining drift (see ``playout.py``).
* News and traffic slots are placeholders; the newest bulletin is resolved
  only when the item is queued to air.
"""
from __future__ import annotations

import logging
import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .config import Config
from .models import Clock, ClockItem, GridSlot, LogEntry, Media

log = logging.getLogger(__name__)

HOUR = timedelta(hours=1)
LIBRARY_SLOTS = {"song": "song", "jingle": "jingle", "sting": "sting", "advert": "advert"}
REPEATABLE = {"song", "jingle", "sting"}
MAX_ITEMS_PER_HOUR = 200


def hour_floor(dt: datetime) -> datetime:
    return dt.replace(minute=0, second=0, microsecond=0)


def norm_artist(name: str) -> str:
    return " ".join(name.lower().split())


@dataclass
class Rotation:
    """Airings (past and planned) used for separation and least-recent order."""

    artist_sep: timedelta
    title_sep: timedelta
    by_media: dict[int, list[datetime]] = field(default_factory=dict)
    by_artist: dict[str, list[datetime]] = field(default_factory=dict)

    @classmethod
    def load(cls, session: Session, cfg: Config, around: datetime) -> "Rotation":
        rot = cls(
            artist_sep=timedelta(minutes=cfg.scheduler.artist_separation_min),
            title_sep=timedelta(minutes=cfg.scheduler.title_separation_min),
        )
        window = max(rot.artist_sep, rot.title_sep, timedelta(hours=24))
        rows = session.execute(
            select(LogEntry.media_id, LogEntry.started_at, LogEntry.planned_start, Media.artist)
            .join(Media, Media.id == LogEntry.media_id)
            .where(
                LogEntry.status != "skipped",
                LogEntry.planned_start >= around - window,
                LogEntry.planned_start <= around + window,
            )
        ).all()
        for media_id, started, planned, artist in rows:
            rot._add(media_id, artist, started or planned)
        return rot

    def _add(self, media_id: int, artist: str, at: datetime) -> None:
        self.by_media.setdefault(media_id, []).append(at)
        if artist:
            self.by_artist.setdefault(norm_artist(artist), []).append(at)

    def add(self, media: Media, at: datetime) -> None:
        self._add(media.id, media.artist, at)

    def distance(self, media: Media, at: datetime) -> float:
        """Seconds to the nearest airing of this item (inf if never)."""
        times = list(self.by_media.get(media.id, []))
        if media.last_played:
            times.append(media.last_played)
        if not times:
            return float("inf")
        return min(abs((at - t).total_seconds()) for t in times)

    def violates(self, media: Media, at: datetime) -> bool:
        if self.distance(media, at) < self.title_sep.total_seconds():
            return True
        if media.artist:
            for t in self.by_artist.get(norm_artist(media.artist), []):
                if abs(at - t) < self.artist_sep:
                    return True
        return False


def pick_media(
    session: Session,
    slot_type: str,
    category: str,
    at: datetime,
    rotation: Rotation,
    max_len: float | None = None,
    rng: random.Random | None = None,
) -> Media | None:
    """Least-recently-aired item of a kind/category that respects separation.

    With ``max_len`` an item that fits is preferred among compliant ones.
    """
    kind = LIBRARY_SLOTS.get(slot_type)
    if kind is None:
        return None
    q = select(Media).where(Media.kind == kind, Media.enabled.is_(True), Media.missing.is_(False))
    if category:
        q = q.where(Media.category == category)
    candidates = list(session.scalars(q))
    if not candidates:
        return None
    rng = rng or random
    rng.shuffle(candidates)
    candidates.sort(key=lambda m: rotation.distance(m, at), reverse=True)
    check_sep = slot_type == "song"
    compliant = [m for m in candidates if not (check_sep and rotation.violates(m, at))]
    pool = compliant or candidates
    if max_len is not None:
        fitting = [m for m in pool if 0 < m.play_length <= max_len]
        if fitting:
            return fitting[0]
    return pool[0]


def clock_for_hour(session: Session, hour_start: datetime) -> Clock | None:
    slot = session.scalar(
        select(GridSlot).where(GridSlot.weekday == hour_start.weekday(), GridSlot.hour == hour_start.hour)
    )
    if slot is not None:
        return session.get(Clock, slot.clock_id)
    return session.scalar(select(Clock).order_by(Clock.id).limit(1))


def _entry_from_media(
    hour_start: datetime, item: ClockItem | None, slot_type: str, media: Media, at: datetime
) -> LogEntry:
    return LogEntry(
        air_hour=hour_start,
        slot_type=slot_type,
        category=item.category if item else media.category,
        media_id=media.id,
        media=media,
        planned_start=at,
        duration=media.play_length,
        title=media.title,
        artist=media.artist,
    )


def _bulletin_entry(cfg: Config, hour_start: datetime, item: ClockItem, at: datetime) -> LogEntry:
    nominal = cfg.bulletins.nominal_news_s if item.slot_type == "news" else cfg.bulletins.nominal_traffic_s
    return LogEntry(
        air_hour=hour_start,
        slot_type=item.slot_type,
        category=item.category,
        planned_start=at,
        duration=float(nominal),
        title="News" if item.slot_type == "news" else "Traffic & Travel",
    )


def generate_hour(
    session: Session,
    cfg: Config,
    hour_start: datetime,
    rotation: Rotation | None = None,
    rng: random.Random | None = None,
) -> list[LogEntry]:
    """Build (but do not persist) the log for one hour."""
    hour_start = hour_floor(hour_start)
    hour_end = hour_start + HOUR
    clock = clock_for_hour(session, hour_start)
    if clock is None or not clock.items:
        return []
    rotation = rotation or Rotation.load(session, cfg, hour_start)
    late = timedelta(seconds=cfg.scheduler.late_tolerance_s)
    early = timedelta(seconds=cfg.scheduler.early_tolerance_s)
    entries: list[LogEntry] = []
    cursor = hour_start

    def place(item: ClockItem, at: datetime, max_len: float | None = None) -> LogEntry | None:
        st = item.slot_type
        if st in ("news", "traffic"):
            return _bulletin_entry(cfg, hour_start, item, at)
        if st == "file":
            media = session.get(Media, item.media_id) if item.media_id else None
            return _entry_from_media(hour_start, item, "file", media, at) if media else None
        media = pick_media(session, st, item.category, at, rotation, max_len=max_len, rng=rng)
        if media is None:
            log.warning("No %s available in category '%s' for %s", st, item.category, at)
            return None
        return _entry_from_media(hour_start, item, st, media, at)

    def fill_until(target: datetime, filler_item: ClockItem) -> None:
        nonlocal cursor
        guard = 0
        while target - cursor > early and guard < MAX_ITEMS_PER_HOUR:
            guard += 1
            gap = (target - cursor).total_seconds()
            e = place(filler_item, cursor, max_len=gap + late.total_seconds())
            if e is None or e.duration <= 0:
                break
            entries.append(e)
            if e.media is not None:
                rotation.add(e.media, cursor)
            cursor += timedelta(seconds=e.duration)

    def trim_before(target: datetime) -> None:
        """Drop songs after the last anchor until the plan reaches target in time."""
        nonlocal cursor
        while cursor - target > late:
            removable = [
                i for i, e in enumerate(entries) if e.slot_type == "song" and not e.hard
            ]
            # only consider songs after the last hard anchor
            last_hard = max((i for i, e in enumerate(entries) if e.hard), default=-1)
            removable = [i for i in removable if i > last_hard]
            if not removable:
                break
            # remove the song whose removal lands closest to the target
            overrun = (cursor - target).total_seconds()
            best = min(removable, key=lambda i: abs(overrun - entries[i].duration))
            if entries[best].duration - overrun > early.total_seconds():
                break  # removing it would leave too big a hole
            del entries[best]
            cursor = _replan(entries, hour_start)

    filler = ClockItem(slot_type="song", category=cfg.scheduler.filler_category)
    song_items = [i for i in clock.items if i.slot_type == "song"]

    for item in clock.items:
        if item.hard_minute is not None:
            anchor = hour_start + timedelta(minutes=item.hard_minute)
            if cursor < anchor:
                fill_until(anchor, song_items[0] if song_items else filler)
            elif cursor > anchor:
                trim_before(anchor)
            e = place(item, anchor)
            if e is None:
                continue
            e.hard = True
            e.planned_start = anchor
            cursor = anchor + timedelta(seconds=e.duration)
        else:
            e = place(item, cursor)
            if e is None:
                continue
            cursor += timedelta(seconds=e.duration)
        entries.append(e)
        if e.media is not None:
            rotation.add(e.media, e.planned_start)
        if len(entries) >= MAX_ITEMS_PER_HOUR:
            break

    # Repeat the clock's soft song/sting/jingle slots until the hour is full.
    repeatable = [i for i in clock.items if i.slot_type in REPEATABLE and i.hard_minute is None]
    if clock.fill_with_repeat and repeatable:
        idx = 0
        while hour_end - cursor > early and len(entries) < MAX_ITEMS_PER_HOUR:
            item = repeatable[idx % len(repeatable)]
            idx += 1
            gap = (hour_end - cursor).total_seconds()
            e = place(item, cursor, max_len=gap + late.total_seconds() if item.slot_type == "song" else None)
            if e is None:
                if idx > len(repeatable) * 2 and not any(x.slot_type == "song" for x in entries):
                    break
                continue
            entries.append(e)
            if e.media is not None:
                rotation.add(e.media, cursor)
            cursor += timedelta(seconds=e.duration)
    trim_before(hour_end)

    for pos, e in enumerate(entries):
        e.position = pos
    return entries


def _replan(entries: list[LogEntry], hour_start: datetime) -> datetime:
    cursor = hour_start
    for e in entries:
        if e.hard:
            cursor = max(cursor, e.planned_start)
        e.planned_start = cursor
        cursor += timedelta(seconds=e.duration)
    return cursor


def hour_has_log(session: Session, hour_start: datetime) -> bool:
    n = session.scalar(select(func.count()).select_from(LogEntry).where(LogEntry.air_hour == hour_start))
    return bool(n)


def ensure_logs(session: Session, cfg: Config, now: datetime) -> list[datetime]:
    """Generate logs for the current hour and the configured hours ahead."""
    made = []
    base = hour_floor(now)
    rotation: Rotation | None = None
    for k in range(cfg.scheduler.hours_ahead + 1):
        h = base + k * HOUR
        if hour_has_log(session, h):
            continue
        rotation = rotation or Rotation.load(session, cfg, h)
        entries = generate_hour(session, cfg, h, rotation)
        if entries:
            session.add_all(entries)
            session.flush()
            made.append(h)
    return made


class LogLocked(Exception):
    pass


def regenerate_hour(session: Session, cfg: Config, hour_start: datetime) -> list[LogEntry]:
    hour_start = hour_floor(hour_start)
    aired = session.scalar(
        select(func.count())
        .select_from(LogEntry)
        .where(LogEntry.air_hour == hour_start, LogEntry.status != "scheduled")
    )
    if aired:
        raise LogLocked("This hour has already started airing; edit individual items instead.")
    session.execute(delete(LogEntry).where(LogEntry.air_hour == hour_start))
    session.flush()
    entries = generate_hour(session, cfg, hour_start)
    session.add_all(entries)
    session.flush()
    return entries


def replan_hour(session: Session, hour_start: datetime) -> None:
    """Recompute planned start times after manual edits."""
    entries = list(
        session.scalars(
            select(LogEntry).where(LogEntry.air_hour == hour_start).order_by(LogEntry.position)
        )
    )
    cursor = hour_start
    for pos, e in enumerate(entries):
        e.position = pos
        if e.started_at:
            cursor = e.started_at
        elif e.hard:
            cursor = e.planned_start  # hard items keep their anchor
        e.planned_start = cursor
        cursor += timedelta(seconds=e.duration)
