# SPDX-License-Identifier: GPL-3.0-or-later
"""Log generation: turns clocks + the weekly grid into a playout log.

* A *clock* is an ordered list of slots for one hour.
* The *grid* maps every hour of the week to a clock.
* A *block* is content for any stretch of the week (e.g. Mon-Fri 18:00-20:00);
  where a block runs it takes priority over the clocks.
* Gaps before fixed-time items and at the end of a block are covered with
  *filler* (station or block filler pools), using only items that fit.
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
import re
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .config import Config
from . import plugins, settings
from .models import Block, BlockItem, BlockSlot, Clock, ClockItem, Generated, GridSlot, LogEntry, Media

log = logging.getLogger(__name__)

HOUR = timedelta(hours=1)
LIBRARY_SLOTS = {"song": "song", "jingle": "jingle", "sting": "sting", "advert": "advert"}
MAX_ITEMS_PER_SEGMENT = 400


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
    # Last episode placed per series while generating (not yet in the database).
    series_last: dict[str, int] = field(default_factory=dict)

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


# ------------------------------------------------------------------ series
def _natural_key(text: str) -> list:
    """'Ep 2' sorts before 'Ep 10'; folders (e.g. 'Disc 1/') sort first."""
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", text.lower())]


def series_episodes(session: Session, series: str) -> list[Media]:
    """Episodes of a series in airing order: natural order of their file paths."""
    rows = session.scalars(
        select(Media).where(
            Media.kind == "programme",
            Media.category == series,
            Media.enabled.is_(True),
            Media.missing.is_(False),
        )
    )
    return sorted(rows, key=lambda m: _natural_key(m.path))


def last_episode_id(session: Session, series: str) -> int | None:
    """The latest aired or planned (not skipped) episode of a series."""
    return session.scalar(
        select(LogEntry.media_id)
        .join(Media, Media.id == LogEntry.media_id)
        .where(Media.kind == "programme", Media.category == series, LogEntry.status != "skipped")
        .order_by(LogEntry.planned_start.desc(), LogEntry.id.desc())
        .limit(1)
    )


def peek_next_episode(session: Session, series: str, rotation: Rotation | None = None) -> Media | None:
    episodes = series_episodes(session, series)
    if not episodes:
        return None
    override = settings.series_next(session).get(series)
    if override is not None:
        for m in episodes:
            if m.id == override:
                return m
    last = rotation.series_last.get(series) if rotation else None
    if last is None:
        last = last_episode_id(session, series)
    ids = [m.id for m in episodes]
    if last not in ids:
        return episodes[0]
    return episodes[(ids.index(last) + 1) % len(episodes)]  # wraps round at the end


def take_next_episode(session: Session, series: str, rotation: Rotation) -> Media | None:
    media = peek_next_episode(session, series, rotation)
    if media is not None:
        rotation.series_last[series] = media.id
        settings.clear_series_next(session, series)
    return media


def clock_for_hour(session: Session, hour_start: datetime) -> Clock | None:
    slot = session.scalar(
        select(GridSlot).where(GridSlot.weekday == hour_start.weekday(), GridSlot.hour == hour_start.hour)
    )
    if slot is not None:
        return session.get(Clock, slot.clock_id)
    return session.scalar(select(Clock).order_by(Clock.id).limit(1))


def _entry_from_media(
    hour_start: datetime, item: ClockItem | BlockItem | None, slot_type: str, media: Media, at: datetime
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


def show_entry(session: Session, hour_start: datetime, category: str, at: datetime,
               max_len: float | None = None) -> LogEntry | None:
    """A log entry for a plugin-supplied show.

    If the provider has no episode yet (e.g. its list is still being fetched)
    the entry is a placeholder with a nominal length; the provider may fill it
    in later, and the playout engine asks it again when the entry is queued.
    """
    found = plugins.active.show_provider(category)
    if found is None:
        log.warning("No show plugin is loaded for show '%s'", category)
        return None
    provider, show = found
    try:
        ep = provider.plan_episode(session, show, at)
    except Exception:
        log.exception("Show plugin failed to plan '%s'", category)
        ep = None
    if ep is not None and max_len is not None and ep.duration > max_len:
        return None
    if ep is None:
        nominal = plugins.active.nominal_show_s()
        if max_len is not None and nominal > max_len:
            return None
        return LogEntry(air_hour=hour_start, slot_type="show", category=category, planned_start=at,
                        duration=nominal, title=show, note="episode not chosen yet")
    return LogEntry(air_hour=hour_start, slot_type="show", category=category, planned_start=at,
                    duration=ep.duration, title=ep.title, artist=ep.artist or show, resolved_path=ep.path)


def _bulletin_entry(cfg: Config, hour_start: datetime, item: ClockItem | BlockItem, at: datetime) -> LogEntry:
    nominal = cfg.bulletins.nominal_news_s if item.slot_type == "news" else cfg.bulletins.nominal_traffic_s
    return LogEntry(
        air_hour=hour_start,
        slot_type=item.slot_type,
        category=item.category,
        planned_start=at,
        duration=float(nominal),
        title="News" if item.slot_type == "news" else "Traffic & Travel",
    )


# ------------------------------------------------------------------ filler
# Library kind -> log entry type for filler items.
FILLER_SLOT = {"song": "song", "jingle": "jingle", "sting": "sting", "advert": "advert"}


@dataclass
class FillerPool:
    kind: str
    category: str = ""


def filler_pools(session: Session, cfg: Config, block: Block | None = None,
                 fallback_category: str | None = None) -> list[FillerPool]:
    """The block's filler, else the station's, else songs (legacy behaviour)."""
    raw = (block.filler if block is not None else []) or settings.filler(session)
    pools = [FillerPool(p["kind"], p.get("category", "") or "") for p in raw if p.get("kind")]
    if pools:
        return pools
    return [FillerPool("song", fallback_category if fallback_category is not None else cfg.scheduler.filler_category)]


def pick_filler(
    session: Session,
    pools: list[FillerPool],
    at: datetime,
    rotation: Rotation,
    max_len: float,
    rng: random.Random | None = None,
) -> Media | None:
    """Least-recently-aired filler that fits in ``max_len`` seconds."""
    found: dict[int, Media] = {}
    for p in pools:
        q = select(Media).where(Media.kind == p.kind, Media.enabled.is_(True), Media.missing.is_(False))
        if p.category:
            q = q.where(Media.category == p.category)
        for m in session.scalars(q):
            if 0 < m.play_length <= max_len:
                found[m.id] = m
    candidates = list(found.values())
    if not candidates:
        return None
    (rng or random).shuffle(candidates)
    candidates.sort(key=lambda m: rotation.distance(m, at), reverse=True)
    # Filler never breaks artist/title separation: better a short gap.
    compliant = [m for m in candidates if not (m.kind == "song" and rotation.violates(m, at))]
    return compliant[0] if compliant else None


def filler_entry(hour_start: datetime, media: Media, at: datetime) -> LogEntry:
    e = _entry_from_media(hour_start, None, FILLER_SLOT.get(media.kind, "file"), media, at)
    e.note = "filler"
    return e


# ------------------------------------------------------------------ segments
REPEATABLE_CLOCK = {"song", "jingle", "sting"}
REPEATABLE_BLOCK = REPEATABLE_CLOCK | {"series", "show"}


@dataclass
class Segment:
    """A stretch of time to fill from one clock or block."""

    start: datetime
    end: datetime
    items: list  # ClockItem | BlockItem
    anchors: list  # datetime | None per item: fixed start times
    fill_with_repeat: bool
    repeatable: set[str]
    pools: list[FillerPool]
    source: str = ""
    air_hour: datetime | None = None  # fixed for clocks; per item for blocks


def droppable(e: LogEntry) -> bool:
    """Items that may be left out to keep to time."""
    return not e.hard and (e.slot_type == "song" or e.note == "filler")


def build_segment(
    session: Session, cfg: Config, seg: Segment, rotation: Rotation, rng: random.Random | None = None
) -> list[LogEntry]:
    late = timedelta(seconds=cfg.scheduler.late_tolerance_s)
    early = timedelta(seconds=cfg.scheduler.early_tolerance_s)
    min_gap = cfg.scheduler.filler_min_gap_s
    entries: list[LogEntry] = []
    cursor = seg.start
    hour0 = seg.air_hour or hour_floor(seg.start)

    def place(item, at: datetime, max_len: float | None = None) -> LogEntry | None:
        st = item.slot_type
        if st in ("news", "traffic"):
            return _bulletin_entry(cfg, hour0, item, at)
        if st == "file":
            media = session.get(Media, item.media_id) if item.media_id else None
            return _entry_from_media(hour0, item, "file", media, at) if media else None
        if st == "show":
            return show_entry(session, hour0, item.category, at, max_len)
        if st == "series":
            if max_len is not None:
                nxt = peek_next_episode(session, item.category, rotation)
                if nxt is None or nxt.play_length > max_len:
                    return None
            media = take_next_episode(session, item.category, rotation)
            if media is None:
                log.warning("Series '%s' has no episodes in the library", item.category)
                return None
            return _entry_from_media(hour0, item, "series", media, at)
        media = pick_media(session, st, item.category, at, rotation, max_len=max_len, rng=rng)
        if media is None:
            log.warning("No %s available in category '%s' for %s", st, item.category, at)
            return None
        return _entry_from_media(hour0, item, st, media, at)

    def fill_gap(target: datetime) -> None:
        nonlocal cursor
        while (target - cursor).total_seconds() > min_gap and len(entries) < MAX_ITEMS_PER_SEGMENT:
            gap = (target - cursor).total_seconds()
            media = pick_filler(session, seg.pools, cursor, rotation, gap + late.total_seconds(), rng)
            if media is None:
                break
            entries.append(filler_entry(hour0, media, cursor))
            rotation.add(media, cursor)
            cursor += timedelta(seconds=media.play_length)

    def trim_before(target: datetime) -> None:
        """Drop songs/filler after the last anchor until the plan reaches target in time."""
        nonlocal cursor
        while cursor - target > late:
            last_hard = max((i for i, e in enumerate(entries) if e.hard), default=-1)
            removable = [i for i, e in enumerate(entries) if i > last_hard and droppable(e)]
            if not removable:
                break
            overrun = (cursor - target).total_seconds()
            best = min(removable, key=lambda i: abs(overrun - entries[i].duration))
            if entries[best].duration - overrun > early.total_seconds():
                break  # removing it would leave too big a hole
            del entries[best]
            cursor = _replan(entries, seg.start)

    for item, anchor in zip(seg.items, seg.anchors):
        if anchor is not None:
            if cursor < anchor:
                fill_gap(anchor)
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
        if len(entries) >= MAX_ITEMS_PER_SEGMENT:
            break

    # Repeat the soft repeatable items until the segment is full.
    repeatable = [i for i, a in zip(seg.items, seg.anchors) if i.slot_type in seg.repeatable and a is None]
    if seg.fill_with_repeat and repeatable:
        idx = misses = 0
        while seg.end - cursor > early and len(entries) < MAX_ITEMS_PER_SEGMENT and misses < len(repeatable):
            item = repeatable[idx % len(repeatable)]
            idx += 1
            gap = (seg.end - cursor).total_seconds()
            fit = gap + late.total_seconds() if item.slot_type in ("song", "series", "show") else None
            e = place(item, cursor, max_len=fit)
            if e is None:
                misses += 1
                continue
            misses = 0
            entries.append(e)
            if e.media is not None:
                rotation.add(e.media, cursor)
            cursor += timedelta(seconds=e.duration)
    fill_gap(seg.end)
    trim_before(seg.end)

    for e in entries:
        e.source = seg.source
        e.air_hour = seg.air_hour or hour_floor(e.planned_start)
    return entries


def clock_segment(session: Session, cfg: Config, hour_start: datetime,
                  start: datetime, end: datetime) -> Segment | None:
    """The hour's clock, for the part of the hour [start, end) no block covers."""
    clock = clock_for_hour(session, hour_start)
    if clock is None or not clock.items:
        return None
    items, anchors = [], []
    for it in clock.items:
        if it.hard_minute is not None:
            anchor = hour_start + timedelta(minutes=it.hard_minute)
            if not start <= anchor < end:
                continue  # that part of the hour belongs to a block
            anchors.append(anchor)
        else:
            anchors.append(None)
        items.append(it)
    song_items = [i for i in clock.items if i.slot_type == "song"]
    pools = filler_pools(session, cfg, None, song_items[0].category if song_items else None)
    return Segment(start, end, items, anchors, clock.fill_with_repeat, REPEATABLE_CLOCK, pools, "", hour_start)


# ------------------------------------------------------------------ blocks
@dataclass
class Occurrence:
    slot: BlockSlot
    block: Block
    start: datetime
    end: datetime

    @property
    def key(self) -> str:
        return block_key(self.slot.id, self.start)


def block_key(slot_id: int, start: datetime) -> str:
    return f"block:{slot_id}:{start:%Y-%m-%dT%H:%M}"


def hour_key(hour_start: datetime) -> str:
    return f"hour:{hour_start:%Y-%m-%dT%H}"


def block_occurrences(session: Session, start: datetime, end: datetime) -> list[Occurrence]:
    """Block occurrences overlapping [start, end), in time order."""
    slots = list(session.scalars(select(BlockSlot)))
    out: list[Occurrence] = []
    day = (start - timedelta(days=1)).date()
    while day <= end.date():
        midnight = datetime.combine(day, time())
        for s in slots:
            if s.weekday != day.weekday():
                continue
            o_start = midnight + timedelta(minutes=s.start_min)
            o_end = o_start + timedelta(minutes=s.duration_min)
            if o_start < end and o_end > start:
                out.append(Occurrence(s, s.block, o_start, o_end))
        day += timedelta(days=1)
    return sorted(out, key=lambda o: o.start)


def block_segment(session: Session, cfg: Config, occ: Occurrence) -> Segment:
    items = list(occ.block.items)
    anchors = [
        occ.start + timedelta(minutes=i.start_min) if i.start_min is not None else None for i in items
    ]
    return Segment(occ.start, occ.end, items, anchors, occ.block.fill_with_repeat, REPEATABLE_BLOCK,
                   filler_pools(session, cfg, occ.block), occ.key, None)


def is_generated(session: Session, key: str) -> bool:
    return session.get(Generated, key) is not None


def generate_hour(
    session: Session,
    cfg: Config,
    hour_start: datetime,
    rotation: Rotation | None = None,
    rng: random.Random | None = None,
) -> list[LogEntry]:
    """Build (but do not persist) the log for one hour.

    Parts of the hour covered by a block come from the block; the rest from the
    hour's clock. A block is generated whole (its items may run into later
    hours) the first time an hour it covers is generated.
    """
    hour_start = hour_floor(hour_start)
    hour_end = hour_start + HOUR
    rotation = rotation or Rotation.load(session, cfg, hour_start)
    occs = block_occurrences(session, hour_start, hour_end)
    windows: list[tuple[datetime, datetime]] = []
    t = hour_start
    for o in occs:
        if o.start > t:
            windows.append((t, min(o.start, hour_end)))
        t = max(t, o.end)
    if t < hour_end:
        windows.append((t, hour_end))
    entries: list[LogEntry] = []
    for ws, we in windows:
        seg = clock_segment(session, cfg, hour_start, ws, we)
        if seg is not None:
            entries += build_segment(session, cfg, seg, rotation, rng)
    for o in occs:
        if not is_generated(session, o.key):
            entries += build_segment(session, cfg, block_segment(session, cfg, o), rotation, rng)
    entries.sort(key=lambda e: e.planned_start)
    counters: dict[datetime, int] = {}
    for e in entries:
        e.position = counters.get(e.air_hour, 0)
        counters[e.air_hour] = e.position + 1
    return entries


def _merge_into_log(session: Session, entries: list[LogEntry]) -> None:
    """Add entries, slotting them into each hour's existing order by time."""
    by_hour: dict[datetime, list[LogEntry]] = {}
    for e in entries:
        by_hour.setdefault(e.air_hour, []).append(e)
    for h, new in by_hour.items():
        existing = list(session.scalars(
            select(LogEntry).where(LogEntry.air_hour == h).order_by(LogEntry.position, LogEntry.id)
        ))
        new.sort(key=lambda e: e.planned_start)
        merged: list[LogEntry] = []
        i = j = 0
        while i < len(existing) or j < len(new):
            if j >= len(new) or (i < len(existing) and existing[i].planned_start <= new[j].planned_start):
                merged.append(existing[i])
                i += 1
            else:
                merged.append(new[j])
                j += 1
        for pos, e in enumerate(merged):
            e.position = pos
    session.add_all(entries)
    session.flush()


def _persist(session: Session, hour_start: datetime, entries: list[LogEntry]) -> None:
    _merge_into_log(session, entries)
    keys = {hour_key(hour_start)} | {e.source for e in entries if e.source}
    for k in keys:
        session.merge(Generated(key=k))
    session.flush()


def _replan(entries: list[LogEntry], start: datetime) -> datetime:
    cursor = start
    for e in entries:
        if e.hard:
            cursor = max(cursor, e.planned_start)
        e.planned_start = cursor
        cursor += timedelta(seconds=e.duration)
    return cursor


def ensure_logs(session: Session, cfg: Config, now: datetime) -> list[datetime]:
    """Generate logs for the current hour and the configured hours ahead."""
    made = []
    base = hour_floor(now)
    rotation: Rotation | None = None
    for k in range(cfg.scheduler.hours_ahead + 1):
        h = base + k * HOUR
        if is_generated(session, hour_key(h)):
            continue
        rotation = rotation or Rotation.load(session, cfg, h)
        entries = generate_hour(session, cfg, h, rotation)
        _persist(session, h, entries)
        if entries:
            made.append(h)
    return made


class LogLocked(Exception):
    pass


def regenerate_hour(session: Session, cfg: Config, hour_start: datetime) -> list[LogEntry]:
    """Rebuild an hour's clock content and any block starting in it."""
    hour_start = hour_floor(hour_start)
    keys = [o.key for o in block_occurrences(session, hour_start, hour_start + HOUR)
            if hour_start <= o.start < hour_start + HOUR]
    target = (LogEntry.air_hour == hour_start) & (LogEntry.source == "")
    if keys:
        target = target | LogEntry.source.in_(keys)
    target = target & (LogEntry.slot_type != "toh")
    aired = session.scalar(select(func.count()).select_from(LogEntry).where(target, LogEntry.status != "scheduled"))
    if aired:
        raise LogLocked("This hour has already started airing; edit individual items instead.")
    session.execute(delete(LogEntry).where(target))
    if keys:
        session.execute(delete(Generated).where(Generated.key.in_(keys)))
    session.flush()
    entries = generate_hour(session, cfg, hour_start)
    _persist(session, hour_start, entries)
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
