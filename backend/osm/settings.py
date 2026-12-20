# SPDX-License-Identifier: GPL-3.0-or-later
"""Station settings stored in the database and edited from the web UI."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from typing import Any

from sqlalchemy.orm import Session

from .models import Setting

TOP_OF_HOUR = "top_of_hour"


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
