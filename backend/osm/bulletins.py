# SPDX-License-Identifier: GPL-3.0-or-later
"""News and traffic bulletins.

Bulletins are audio files dropped into ``paths.news`` / ``paths.traffic``
(by a newsroom, an FTP upload, the web UI, or the built-in URL fetcher).
When a news/traffic log item is queued, the newest file that is not older
than the configured maximum age is used; if there is none the item is
skipped rather than airing a stale bulletin.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import mutagen

from .config import BulletinSource, Config
from .library import is_audio

log = logging.getLogger(__name__)


@dataclass
class Bulletin:
    path: Path
    mtime: float
    duration: float

    @property
    def age_s(self) -> float:
        return time.time() - self.mtime

    def as_dict(self) -> dict:
        return {
            "file": self.path.name,
            "modified": datetime.fromtimestamp(self.mtime).isoformat(timespec="seconds"),
            "age_s": round(self.age_s),
            "duration": round(self.duration, 1),
        }


def folder_for(cfg: Config, kind: str) -> Path:
    if kind == "news":
        return Path(cfg.paths.news)
    if kind == "traffic":
        return Path(cfg.paths.traffic)
    raise ValueError(f"unknown bulletin kind {kind}")


def max_age_s(cfg: Config, kind: str) -> float:
    minutes = cfg.bulletins.news_max_age_min if kind == "news" else cfg.bulletins.traffic_max_age_min
    return minutes * 60.0


def duration_of(path: Path) -> float:
    try:
        f = mutagen.File(path)
        if f is not None and f.info is not None:
            return float(f.info.length or 0.0)
    except Exception:
        pass
    return 0.0


def list_bulletins(cfg: Config, kind: str) -> list[Bulletin]:
    folder = folder_for(cfg, kind)
    if not folder.is_dir():
        return []
    items = []
    for p in folder.iterdir():
        if p.is_file() and is_audio(p) and not p.name.startswith("."):
            items.append(Bulletin(p, p.stat().st_mtime, 0.0))
    items.sort(key=lambda b: b.mtime, reverse=True)
    return items


def latest_bulletin(cfg: Config, kind: str, with_duration: bool = True) -> Bulletin | None:
    for b in list_bulletins(cfg, kind):
        if b.age_s > max_age_s(cfg, kind):
            return None
        if with_duration:
            b.duration = duration_of(b.path)
            if b.duration <= 0:
                continue  # unreadable or still being written
        return b
    return None


def prune(cfg: Config, kind: str) -> int:
    cutoff = time.time() - cfg.bulletins.keep_hours * 3600
    removed = 0
    for b in list_bulletins(cfg, kind)[1:]:  # always keep the newest
        if b.mtime < cutoff:
            try:
                b.path.unlink()
                removed += 1
            except OSError:
                pass
    return removed


class BulletinFetcher:
    """Polls configured URLs and stores new bulletins in the drop folders."""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._validators: dict[str, tuple[str, str]] = {}
        self.last_result: dict[str, str] = {}

    def fetch_once(self, src: BulletinSource) -> Path | None:
        headers = {"User-Agent": "OpenStationManager"}
        etag, modified = self._validators.get(src.url, ("", ""))
        if etag:
            headers["If-None-Match"] = etag
        if modified:
            headers["If-Modified-Since"] = modified
        req = urllib.request.Request(src.url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = resp.read()
                self._validators[src.url] = (
                    resp.headers.get("ETag", ""),
                    resp.headers.get("Last-Modified", ""),
                )
                ctype = resp.headers.get("Content-Type", "")
        except urllib.error.HTTPError as exc:
            if exc.code == 304:
                self.last_result[src.url] = "not modified"
                return None
            self.last_result[src.url] = f"HTTP {exc.code}"
            raise
        ext = Path(urllib.parse.urlparse(src.url).path).suffix.lower()
        if not ext or ext not in (".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac"):
            ext = ".wav" if "wav" in ctype else ".mp3"
        folder = folder_for(self.cfg, src.kind)
        folder.mkdir(parents=True, exist_ok=True)
        newest = list_bulletins(self.cfg, src.kind)
        if newest and newest[0].path.stat().st_size == len(data) and newest[0].path.read_bytes() == data:
            self.last_result[src.url] = "unchanged"
            return None
        name = f"{src.kind}-{datetime.now():%Y%m%d-%H%M%S}{ext}"
        tmp = folder / f".{name}.part"
        tmp.write_bytes(data)
        os.replace(tmp, folder / name)
        self.last_result[src.url] = f"saved {name}"
        log.info("Fetched %s bulletin %s", src.kind, name)
        return folder / name

    async def run(self) -> None:
        next_due: dict[int, float] = {}
        while True:
            now = time.monotonic()
            for idx, src in enumerate(self.cfg.bulletins.sources):
                if not src.url or now < next_due.get(idx, 0):
                    continue
                next_due[idx] = now + max(15, src.interval_s)
                try:
                    await asyncio.to_thread(self.fetch_once, src)
                except Exception as exc:
                    log.warning("Bulletin fetch %s failed: %s", src.url, exc)
                    self.last_result[src.url] = f"error: {exc}"
            for kind in ("news", "traffic"):
                await asyncio.to_thread(prune, self.cfg, kind)
            await asyncio.sleep(5)
