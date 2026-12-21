# SPDX-License-Identifier: GPL-3.0-or-later
"""Database engine and session helpers."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from .models import Base


class Database:
    def __init__(self, path: str):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.engine: Engine = create_engine(
            f"sqlite:///{path}",
            connect_args={"check_same_thread": False, "timeout": 15},
        )

        @event.listens_for(self.engine, "connect")
        def _pragmas(dbapi_conn, _record):  # pragma: no cover - trivial
            cur = dbapi_conn.cursor()
            if path != ":memory:":
                cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()

        self._migrate_before()
        Base.metadata.create_all(self.engine)
        self._migrate_after()
        self._factory = sessionmaker(self.engine, expire_on_commit=False)

    def _migrate_before(self) -> None:
        """Small in-place upgrades for databases made by older versions."""
        insp = inspect(self.engine)
        self._new_generated_table = not insp.has_table("generated")
        if insp.has_table("log_entries"):
            cols = {c["name"] for c in insp.get_columns("log_entries")}
            if "source" not in cols:
                with self.engine.begin() as conn:
                    conn.execute(text("ALTER TABLE log_entries ADD COLUMN source VARCHAR(80) NOT NULL DEFAULT ''"))

    def _migrate_after(self) -> None:
        if self._new_generated_table:
            # Hours generated before blocks existed count as generated.
            with self.engine.begin() as conn:
                conn.execute(text(
                    "INSERT OR IGNORE INTO generated (key) SELECT DISTINCT 'hour:' || "
                    "strftime('%Y-%m-%dT%H', air_hour) FROM log_entries"
                ))

    @contextmanager
    def session(self) -> Iterator[Session]:
        s = self._factory()
        try:
            yield s
            s.commit()
        except Exception:
            s.rollback()
            raise
        finally:
            s.close()
