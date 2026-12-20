# SPDX-License-Identifier: GPL-3.0-or-later
"""Database models."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

# Media kinds held in the library.
MEDIA_KINDS = ("song", "jingle", "sting", "advert", "news", "traffic", "other")

# Things a clock slot (and therefore a log entry) can ask for.
#   song/jingle/sting/advert -> pick from the library by category
#   news/traffic             -> newest bulletin, resolved when it is queued
#   file                     -> one fixed media item
SLOT_TYPES = ("song", "jingle", "sting", "advert", "news", "traffic", "file")

MUSIC_TYPES = ("song",)

# Log entry type of the station-wide top-of-hour file. It is not a clock slot:
# the engine adds it to the log just before each hour and Liquidsoap plays it
# from its own queue exactly on the hour, cutting whatever is on air.
TOH_TYPE = "toh"


class Base(DeclarativeBase):
    pass


class Media(Base):
    __tablename__ = "media"

    id: Mapped[int] = mapped_column(primary_key=True)
    path: Mapped[str] = mapped_column(String, unique=True)
    kind: Mapped[str] = mapped_column(String(16), index=True, default="song")
    category: Mapped[str] = mapped_column(String(64), index=True, default="")
    title: Mapped[str] = mapped_column(String, default="")
    artist: Mapped[str] = mapped_column(String, default="", index=True)
    album: Mapped[str] = mapped_column(String, default="")
    year: Mapped[str] = mapped_column(String(16), default="")
    isrc: Mapped[str] = mapped_column(String(16), default="")
    # Identifier sent in track_info; defaults to the local id when empty.
    external_id: Mapped[str] = mapped_column(String(64), default="")
    duration: Mapped[float] = mapped_column(Float, default=0.0)
    cue_in: Mapped[float] = mapped_column(Float, default=0.0)
    cue_out: Mapped[float] = mapped_column(Float, default=0.0)  # 0 = end of file
    intro: Mapped[float] = mapped_column(Float, default=0.0)
    art_file: Mapped[str] = mapped_column(String, default="")
    art_mime: Mapped[str] = mapped_column(String(32), default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    missing: Mapped[bool] = mapped_column(Boolean, default=False)
    play_count: Mapped[int] = mapped_column(Integer, default=0)
    last_played: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    file_mtime: Mapped[float] = mapped_column(Float, default=0.0)
    added_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)

    @property
    def track_id(self) -> str:
        return self.external_id or str(self.id)

    @property
    def play_length(self) -> float:
        end = self.cue_out if self.cue_out > 0 else self.duration
        return max(0.0, end - self.cue_in)


class Clock(Base):
    """An hour template: an ordered list of slots."""

    __tablename__ = "clocks"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    color: Mapped[str] = mapped_column(String(16), default="#3b82f6")
    # When the slots run out before the hour is full, repeat the clock's
    # song/sting slots (without its hard-timed items) to fill.
    fill_with_repeat: Mapped[bool] = mapped_column(Boolean, default=True)
    items: Mapped[list["ClockItem"]] = relationship(
        back_populates="clock",
        order_by="ClockItem.position",
        cascade="all, delete-orphan",
    )


class ClockItem(Base):
    __tablename__ = "clock_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    clock_id: Mapped[int] = mapped_column(ForeignKey("clocks.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer, default=0)
    slot_type: Mapped[str] = mapped_column(String(16), default="song")
    category: Mapped[str] = mapped_column(String(64), default="")
    media_id: Mapped[int | None] = mapped_column(ForeignKey("media.id"), nullable=True)
    # Minute past the hour this item should start (hard-timed), or None.
    hard_minute: Mapped[int | None] = mapped_column(Integer, nullable=True)
    note: Mapped[str] = mapped_column(String, default="")
    clock: Mapped[Clock] = relationship(back_populates="items")


class GridSlot(Base):
    """Which clock runs in a given hour of the week."""

    __tablename__ = "grid"
    __table_args__ = (UniqueConstraint("weekday", "hour"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    weekday: Mapped[int] = mapped_column(Integer)  # 0 = Monday
    hour: Mapped[int] = mapped_column(Integer)
    clock_id: Mapped[int] = mapped_column(ForeignKey("clocks.id", ondelete="CASCADE"))


class Setting(Base):
    """Station settings edited from the web UI (JSON values)."""

    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(String, default="")


class LogEntry(Base):
    """One line of the generated playout log."""

    __tablename__ = "log_entries"

    id: Mapped[int] = mapped_column(primary_key=True)
    air_hour: Mapped[datetime] = mapped_column(DateTime, index=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    slot_type: Mapped[str] = mapped_column(String(16))
    category: Mapped[str] = mapped_column(String(64), default="")
    media_id: Mapped[int | None] = mapped_column(ForeignKey("media.id"), nullable=True)
    planned_start: Mapped[datetime] = mapped_column(DateTime)
    duration: Mapped[float] = mapped_column(Float, default=0.0)
    hard: Mapped[bool] = mapped_column(Boolean, default=False)
    # scheduled -> queued -> playing -> played | skipped
    status: Mapped[str] = mapped_column(String(16), default="scheduled", index=True)
    queued_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    resolved_path: Mapped[str] = mapped_column(String, default="")
    title: Mapped[str] = mapped_column(String, default="")
    artist: Mapped[str] = mapped_column(String, default="")
    note: Mapped[str] = mapped_column(String, default="")
    media: Mapped[Media | None] = relationship(lazy="joined")
