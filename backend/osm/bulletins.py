# SPDX-License-Identifier: GPL-3.0-or-later
"""News and traffic bulletins.

Bulletins are audio files dropped into ``paths.news`` / ``paths.traffic``
(by a newsroom, an FTP upload, the web UI, or the built-in URL fetcher).
When a news/traffic log item is queued, the newest file that is not older
than the configured maximum age is used; if there is none the item is
skipped rather than airing a stale bulletin.

URL sources come from ``osm.toml`` and from the Bulletins page.  A bulletin
kind can have a music bed: when a new bulletin arrives, ffmpeg mixes it over
the bed in the background (``<folder>/.mixed/``) and the mixed copy airs.
Until the mix is ready, or if it fails, the plain bulletin airs instead, so
a bed never delays or stops the news.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import shutil
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

import mutagen
from sqlalchemy.orm import Session

from . import settings
from .config import BulletinSource, Config
from .library import is_audio
from .models import Media

if TYPE_CHECKING:
    from .db import Database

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
    # Mixed copies go when their bulletin has gone (or with age, for copies
    # made with old bed settings). Names are "<bulletin stem>.<signature>.mp3".
    folder = folder_for(cfg, kind)
    mixed = folder / MIXED_DIR
    if mixed.is_dir():
        stems = {p.stem for p in folder.iterdir() if p.is_file()}
        for p in mixed.iterdir():
            if not p.is_file():
                continue
            old = p.stat().st_mtime < cutoff
            if p.name.startswith("."):  # a mix in progress, or one left by a crash
                gone = old
            else:
                gone = old or p.name.removesuffix(".mp3").rsplit(".", 1)[0] not in stems
            if gone:
                try:
                    p.unlink()
                    removed += 1
                except OSError:
                    pass
    return removed


# ------------------------------------------------------------------ beds
MIXED_DIR = ".mixed"
DUCK_RAMP_S = 0.6  # how long the bed takes to dip under the voice


@dataclass
class BedSpec:
    """A bed that is switched on and has a playable file."""

    path: Path
    lead_in_s: float
    level_pct: int
    tail_s: float

    @property
    def signature(self) -> str:
        """Changes whenever the bed file or any bed setting changes."""
        try:
            mtime = self.path.stat().st_mtime
        except OSError:
            mtime = 0
        raw = f"{self.path}|{mtime}|{self.lead_in_s}|{self.level_pct}|{self.tail_s}"
        return hashlib.sha1(raw.encode()).hexdigest()[:10]


def bed_spec(session: Session, kind: str) -> BedSpec | None:
    b = settings.bed(session, kind)
    if not b.enabled or not b.media_id:
        return None
    media = session.get(Media, b.media_id)
    if media is None or media.missing or not media.enabled or not Path(media.path).is_file():
        return None
    return BedSpec(Path(media.path), b.lead_in_s, b.level_pct, b.tail_s)


def mixed_path(cfg: Config, kind: str, bulletin: Bulletin, spec: BedSpec) -> Path:
    return folder_for(cfg, kind) / MIXED_DIR / f"{bulletin.path.stem}.{spec.signature}.mp3"


def ffmpeg_path(cfg: Config) -> str | None:
    return shutil.which(cfg.bulletins.ffmpeg)


def mix_command(ffmpeg: str, spec: BedSpec, voice: Path, voice_s: float, out: Path) -> list[str]:
    """ffmpeg arguments that lay ``voice`` over the bed.

    Timeline: bed alone at full level for the lead-in, a short dip to the bed
    level as the voice starts, the voice over the bed, then the bed fades
    out over the tail.  A bed shorter than all that is looped.
    """
    lead = max(0.0, spec.lead_in_s)
    tail = max(0.0, spec.tail_s)
    level = min(100, max(0, spec.level_pct)) / 100
    total = lead + voice_s + tail
    dip = max(0.0, lead - DUCK_RAMP_S)
    ramp = max(0.001, lead - dip)
    fmt = "aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo"
    volume = f"if(lt(t,{dip:.3f}),1,if(lt(t,{lead:.3f}),1-{1 - level:.3f}*(t-{dip:.3f})/{ramp:.3f},{level:.3f}))"
    delay_ms = round(lead * 1000)
    graph = (
        f"[0:a]{fmt},atrim=0:{total:.3f},volume='{volume}':eval=frame,"
        f"afade=t=out:st={lead + voice_s:.3f}:d={max(tail, 0.05):.3f}[bed];"
        f"[1:a]{fmt},adelay={delay_ms}|{delay_ms}[voice];"
        f"[bed][voice]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95[out]"
    )
    return [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
        "-stream_loop", "-1", "-i", str(spec.path),
        "-i", str(voice),
        "-filter_complex", graph,
        "-map", "[out]", "-c:a", "libmp3lame", "-b:a", "128k", "-ar", "44100", "-f", "mp3",
        str(out),
    ]


def mix_bulletin(ffmpeg: str, spec: BedSpec, bulletin: Bulletin, out: Path) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f".{out.name}.part")
    cmd = mix_command(ffmpeg, spec, bulletin.path, bulletin.duration, tmp)
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    if proc.returncode != 0 or not tmp.is_file() or duration_of(tmp) <= 0:
        tmp.unlink(missing_ok=True)
        detail = (proc.stderr or "").strip().splitlines()
        raise RuntimeError(detail[-1] if detail else f"ffmpeg exited with {proc.returncode}")
    os.replace(tmp, out)
    return out


def with_bed(session: Session, cfg: Config, kind: str, bulletin: Bulletin) -> tuple[Path, float, str]:
    """What to air for ``bulletin``: the mixed copy if it is ready."""
    spec = bed_spec(session, kind)
    if spec is None:
        return bulletin.path, bulletin.duration, bulletin.path.name
    mixed = mixed_path(cfg, kind, bulletin, spec)
    if mixed.is_file():
        length = duration_of(mixed)
        if length > 0:
            return mixed, length, f"{bulletin.path.name} + bed"
    return bulletin.path, bulletin.duration, f"{bulletin.path.name} (bed not ready)"


class BulletinFetcher:
    """Polls URL sources, stores new bulletins and mixes their beds."""

    RETRY_FAILED_MIX_S = 300

    def __init__(self, cfg: Config, db: "Database | None" = None):
        self.cfg = cfg
        self.db = db
        self._validators: dict[str, tuple[str, str]] = {}
        self.last_result: dict[str, str] = {}
        self.bed_status: dict[str, str] = {}
        self._mix_failed: dict[Path, float] = {}

    def sources(self) -> list[tuple[BulletinSource, str]]:
        """Every URL source with where it comes from: "config" or "web"."""
        out = [(s, "config") for s in self.cfg.bulletins.sources if s.url]
        if self.db is not None:
            with self.db.session() as s:
                for v in settings.bulletin_sources(s):
                    out.append((BulletinSource(kind=v["kind"], url=v["url"], interval_s=v["interval_s"]), "web"))
        return out

    def ensure_mixed(self, kind: str) -> Path | None:
        """Mix the newest bulletin over its bed, if that is not done yet."""
        if self.db is None:
            return None
        with self.db.session() as s:
            spec = bed_spec(s, kind)
            enabled = settings.bed(s, kind).enabled
        if spec is None:
            self.bed_status[kind] = "bed file missing or disabled" if enabled else "off"
            return None
        b = latest_bulletin(self.cfg, kind)
        if b is None:
            self.bed_status[kind] = "waiting for a current bulletin"
            return None
        out = mixed_path(self.cfg, kind, b, spec)
        if out.is_file():
            self.bed_status[kind] = f"ready: {b.path.name}"
            return out
        ffmpeg = ffmpeg_path(self.cfg)
        if ffmpeg is None:
            self.bed_status[kind] = "ffmpeg is not installed; bulletins air without the bed"
            return None
        if time.time() - self._mix_failed.get(out, 0) < self.RETRY_FAILED_MIX_S:
            return None
        try:
            mix_bulletin(ffmpeg, spec, b, out)
        except Exception as exc:
            self._mix_failed[out] = time.time()
            self.bed_status[kind] = f"mix failed, airing without the bed: {exc}"
            log.warning("Could not mix %s bulletin %s over its bed: %s", kind, b.path.name, exc)
            return None
        self.bed_status[kind] = f"ready: {b.path.name}"
        log.info("Mixed %s bulletin %s over its bed", kind, b.path.name)
        return out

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
        next_due: dict[tuple[str, str], float] = {}
        while True:
            now = time.monotonic()
            try:
                sources = await asyncio.to_thread(self.sources)
            except Exception:
                log.exception("Could not read bulletin sources")
                sources = []
            for src, _origin in sources:
                key = (src.kind, src.url)
                if now < next_due.get(key, 0):
                    continue
                next_due[key] = now + max(15, src.interval_s)
                try:
                    await asyncio.to_thread(self.fetch_once, src)
                except Exception as exc:
                    log.warning("Bulletin fetch %s failed: %s", src.url, exc)
                    self.last_result[src.url] = f"error: {exc}"
            for kind in ("news", "traffic"):
                try:
                    await asyncio.to_thread(self.ensure_mixed, kind)
                    await asyncio.to_thread(prune, self.cfg, kind)
                except Exception:
                    log.exception("Bulletin housekeeping for %s failed", kind)
            await asyncio.sleep(5)
