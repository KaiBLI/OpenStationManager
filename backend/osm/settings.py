# SPDX-License-Identifier: GPL-3.0-or-later
"""Station settings stored in the database and edited from the web UI."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from typing import Any

from sqlalchemy.orm import Session

from .models import Setting

TOP_OF_HOUR = "top_of_hour"
SERIES_NEXT = "series_next"
FILLER = "filler"
FILLER_KINDS = ("song", "jingle", "sting", "advert", "programme", "other")


def get_json(session: Session, key: str, default: Any = None) -> Any:
    row = session.get(Setting, key)
    if row is None or not row.value:
        return default
    try:
        return json.loads(row.value)
    except ValueError:
        return default


def set_json(session: Session, key: str, value: Any) -> None:
    row = session.get(Setting, key)
    if row is None:
        row = Setting(key=key)
        session.add(row)
    row.value = json.dumps(value)


@dataclass
class TopOfHour:
    """One audio file played exactly at hh:00:00, every hour."""

    enabled: bool = False
    media_id: int | None = None


def top_of_hour(session: Session) -> TopOfHour:
    raw = get_json(session, TOP_OF_HOUR, {}) or {}
    media_id = raw.get("media_id")
    return TopOfHour(enabled=bool(raw.get("enabled")), media_id=int(media_id) if media_id else None)


def save_top_of_hour(session: Session, value: TopOfHour) -> None:
    set_json(session, TOP_OF_HOUR, asdict(value))


def series_next(session: Session) -> dict[str, int]:
    """Manual "play this episode next" choices, by series name."""
    return {k: int(v) for k, v in (get_json(session, SERIES_NEXT, {}) or {}).items()}


def set_series_next(session: Session, series: str, media_id: int | None) -> None:
    value = series_next(session)
    if media_id is None:
        value.pop(series, None)
    else:
        value[series] = media_id
    set_json(session, SERIES_NEXT, value)


def clear_series_next(session: Session, series: str) -> None:
    if series in series_next(session):
        set_series_next(session, series, None)


def filler(session: Session) -> list[dict]:
    """Station filler pools: [{"kind": "jingle", "category": "Trails"}, ...]."""
    value = get_json(session, FILLER, []) or []
    return [p for p in value if isinstance(p, dict) and p.get("kind") in FILLER_KINDS]


def set_filler(session: Session, pools: list[dict]) -> None:
    set_json(session, FILLER, pools)


BULLETIN_SOURCES = "bulletin_sources"
BULLETIN_BEDS = "bulletin_beds"
BULLETIN_KINDS = ("news", "traffic")


def bulletin_sources(session: Session) -> list[dict]:
    """URLs entered in the web UI: [{"kind", "url", "interval_s"}, ...]."""
    value = get_json(session, BULLETIN_SOURCES, []) or []
    out = []
    for v in value:
        if isinstance(v, dict) and v.get("kind") in BULLETIN_KINDS and v.get("url"):
            out.append({"kind": v["kind"], "url": str(v["url"]), "interval_s": int(v.get("interval_s") or 60)})
    return out


def set_bulletin_sources(session: Session, sources: list[dict]) -> None:
    set_json(session, BULLETIN_SOURCES, sources)


@dataclass
class Bed:
    """A music bed mixed under a bulletin.

    The bed plays alone at full level for ``lead_in_s``, dips to
    ``level_pct`` while the bulletin is read, then carries on for ``tail_s``
    after the voice ends while it fades out.
    """

    enabled: bool = False
    media_id: int | None = None
    lead_in_s: float = 4.0
    level_pct: int = 25
    tail_s: float = 3.0


def bed(session: Session, kind: str) -> Bed:
    raw = (get_json(session, BULLETIN_BEDS, {}) or {}).get(kind) or {}
    if not isinstance(raw, dict):
        return Bed()
    media_id = raw.get("media_id")
    d = Bed()
    return Bed(
        enabled=bool(raw.get("enabled")),
        media_id=int(media_id) if media_id else None,
        lead_in_s=float(raw.get("lead_in_s", d.lead_in_s)),
        level_pct=int(raw.get("level_pct", d.level_pct)),
        tail_s=float(raw.get("tail_s", d.tail_s)),
    )


def save_bed(session: Session, kind: str, value: Bed) -> None:
    beds = get_json(session, BULLETIN_BEDS, {}) or {}
    beds[kind] = asdict(value)
    set_json(session, BULLETIN_BEDS, beds)
