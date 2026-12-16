# SPDX-License-Identifier: GPL-3.0-or-later
"""Starter data so a fresh install has something on air."""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import Clock, ClockItem, GridSlot


def seed_defaults(session: Session) -> str:
    if session.scalar(select(func.count()).select_from(Clock)):
        return "Clocks already exist; nothing seeded."
    clock = Clock(name="Standard hour", color="#2563eb")
    layout = [
        ("jingle", "", 0, "Top of hour ID"),
        ("news", "", None, "News"),
        ("sting", "", None, "Out of news"),
        ("song", "", None, ""),
        ("song", "", None, ""),
        ("jingle", "", None, ""),
        ("song", "", None, ""),
        ("song", "", None, ""),
        ("traffic", "", 30, "Half-hour travel"),
        ("sting", "", None, ""),
        ("song", "", None, ""),
        ("song", "", None, ""),
        ("jingle", "", None, ""),
        ("song", "", None, ""),
    ]
    for pos, (slot, cat, hard, note) in enumerate(layout):
        clock.items.append(ClockItem(position=pos, slot_type=slot, category=cat, hard_minute=hard, note=note))
    session.add(clock)
    session.flush()
    for wd in range(7):
        for h in range(24):
            session.add(GridSlot(weekday=wd, hour=h, clock_id=clock.id))
    return f"Created clock '{clock.name}' and assigned it to all 168 hours."
