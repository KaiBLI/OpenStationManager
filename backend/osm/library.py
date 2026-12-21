# SPDX-License-Identifier: GPL-3.0-or-later
"""Media library: scanning folders, reading tags and extracting cover art."""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path

import mutagen
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import Config
from .models import Media

log = logging.getLogger(__name__)

AUDIO_EXTS = {".mp3", ".flac", ".ogg", ".oga", ".opus", ".m4a", ".mp4", ".aac", ".wav", ".aiff", ".aif"}
COVER_NAMES = ("cover.jpg", "cover.png", "folder.jpg", "folder.png", "front.jpg", "front.png")


@dataclass
class ScanRoot:
    path: Path
    kind: str
    # When true the first sub-folder under the root becomes the category,
    # e.g. music/A-List/song.mp3 -> category "A-List".
    category_from_folder: bool = True


@dataclass
class ScanResult:
    added: int = 0
    updated: int = 0
    unchanged: int = 0
    missing: int = 0
    errors: int = 0

    def as_dict(self) -> dict[str, int]:
        return self.__dict__.copy()


def scan_roots(cfg: Config) -> list[ScanRoot]:
    p = cfg.paths
    return [
        ScanRoot(Path(p.music), "song"),
        ScanRoot(Path(p.jingles), "jingle"),
        ScanRoot(Path(p.adverts), "advert"),
        # programmes/<Series>/... -> category is the series name
        ScanRoot(Path(p.programmes), "programme"),
    ]


def is_audio(path: Path) -> bool:
    return path.suffix.lower() in AUDIO_EXTS


def _first(tags, *keys: str) -> str:
    if not tags:
        return ""
    for key in keys:
        try:
            val = tags.get(key)
        except (KeyError, ValueError):
            val = None
        if val:
            if isinstance(val, (list, tuple)):
                val = val[0]
            return str(val).strip()
    return ""


@dataclass
class TagInfo:
    title: str = ""
    artist: str = ""
    album: str = ""
    year: str = ""
    isrc: str = ""
    duration: float = 0.0
    art: bytes | None = None
    art_mime: str = ""


def read_tags(path: Path) -> TagInfo:
    info = TagInfo()
    try:
        easy = mutagen.File(path, easy=True)
    except Exception as exc:  # mutagen raises many types
        log.warning("Could not read %s: %s", path, exc)
        easy = None
    if easy is not None:
        if easy.info is not None:
            info.duration = float(getattr(easy.info, "length", 0.0) or 0.0)
        tags = easy.tags
        info.title = _first(tags, "title")
        info.artist = _first(tags, "artist", "albumartist", "composer")
        info.album = _first(tags, "album")
        info.year = _first(tags, "date", "year")[:4]
        info.isrc = _first(tags, "isrc")
    if not info.title:
        stem = path.stem
        if " - " in stem and not info.artist:
            info.artist, info.title = (s.strip() for s in stem.split(" - ", 1))
        else:
            info.title = stem
    info.art, info.art_mime = read_embedded_art(path)
    if info.art is None:
        for name in COVER_NAMES:
            cover = path.parent / name
            if cover.is_file():
                info.art = cover.read_bytes()
                info.art_mime = "image/png" if name.endswith(".png") else "image/jpeg"
                break
    return info


def read_embedded_art(path: Path) -> tuple[bytes | None, str]:
    try:
        f = mutagen.File(path)
    except Exception:
        return None, ""
    if f is None:
        return None, ""
    # FLAC / Ogg (FLAC pictures)
    pictures = getattr(f, "pictures", None)
    if pictures:
        pic = next((p for p in pictures if p.type == 3), pictures[0])
        return pic.data, pic.mime or "image/jpeg"
    tags = f.tags
    if tags is None:
        return None, ""
    # ID3 (MP3, AIFF, WAV)
    if hasattr(tags, "getall"):
        apics = tags.getall("APIC")
        if apics:
            pic = next((p for p in apics if p.type == 3), apics[0])
            return pic.data, pic.mime or "image/jpeg"
    # MP4
    covr = tags.get("covr") if hasattr(tags, "get") else None
    if covr:
        cover = covr[0]
        fmt = getattr(cover, "imageformat", 13)
        return bytes(cover), "image/png" if fmt == 14 else "image/jpeg"
    # Vorbis comment METADATA_BLOCK_PICTURE
    if hasattr(tags, "get"):
        b64 = tags.get("metadata_block_picture")
        if b64:
            import base64

            from mutagen.flac import Picture

            try:
                pic = Picture(base64.b64decode(b64[0]))
                return pic.data, pic.mime or "image/jpeg"
            except Exception:
                pass
    return None, ""


def store_art(cfg: Config, media: Media, data: bytes | None, mime: str) -> None:
    if not data:
        media.art_file = ""
        media.art_mime = ""
        return
    ext = ".png" if mime == "image/png" else ".jpg"
    cache = Path(cfg.paths.art_cache)
    cache.mkdir(parents=True, exist_ok=True)
    name = f"{media.id}{ext}"
    tmp = cache / (name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, cache / name)
    media.art_file = name
    media.art_mime = mime or "image/jpeg"


def _category_for(root: ScanRoot, path: Path) -> str:
    if not root.category_from_folder:
        return ""
    rel = path.relative_to(root.path)
    return rel.parts[0] if len(rel.parts) > 1 else ""


def import_file(session: Session, cfg: Config, path: Path, kind: str, category: str) -> Media:
    """Add or refresh a single file."""
    key = str(path.resolve())
    media = session.scalar(select(Media).where(Media.path == key))
    tags = read_tags(path)
    if media is None:
        media = Media(path=key, kind=kind, category=category)
        session.add(media)
    media.title = tags.title
    media.artist = tags.artist
    media.album = tags.album
    media.year = tags.year
    media.isrc = tags.isrc
    media.duration = tags.duration
    media.missing = False
    media.file_mtime = path.stat().st_mtime
    session.flush()  # assigns id for the art file name
    store_art(cfg, media, tags.art, tags.art_mime)
    return media


def scan_library(session: Session, cfg: Config, roots: list[ScanRoot] | None = None) -> ScanResult:
    result = ScanResult()
    roots = roots if roots is not None else scan_roots(cfg)
    existing = {m.path: m for m in session.scalars(select(Media))}
    seen: set[str] = set()
    for root in roots:
        if not root.path.is_dir():
            root.path.mkdir(parents=True, exist_ok=True)
            continue
        for dirpath, _dirs, files in os.walk(root.path):
            for name in files:
                path = Path(dirpath) / name
                if not is_audio(path):
                    continue
                key = str(path.resolve())
                seen.add(key)
                media = existing.get(key)
                try:
                    mtime = path.stat().st_mtime
                    if media is not None and abs(media.file_mtime - mtime) < 0.001 and not media.missing:
                        result.unchanged += 1
                        continue
                    category = media.category if media is not None else _category_for(root, path)
                    kind = media.kind if media is not None else root.kind
                    import_file(session, cfg, path, kind, category)
                    if media is None:
                        result.added += 1
                    else:
                        result.updated += 1
                except Exception as exc:
                    log.exception("Failed to import %s: %s", path, exc)
                    result.errors += 1
    root_prefixes = [str(r.path.resolve()) for r in roots]
    for key, media in existing.items():
        if key in seen or media.missing:
            continue
        if any(key.startswith(prefix) for prefix in root_prefixes):
            media.missing = True
            result.missing += 1
    return result
