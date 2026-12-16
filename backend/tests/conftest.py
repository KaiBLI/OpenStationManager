# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import annotations

import wave
from pathlib import Path

import pytest

from osm.config import Config, PathsConfig
from osm.db import Database


def make_wav(path: Path, seconds: float, rate: int = 8000) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(1)
        w.setframerate(rate)
        w.writeframes(b"\x80" * int(seconds * rate))
    return path


@pytest.fixture
def cfg(tmp_path: Path) -> Config:
    c = Config()
    c.paths = PathsConfig(data_dir=str(tmp_path / "data")).resolve()
    c.web.frontend_dist = str(tmp_path / "no-ui")
    return c


@pytest.fixture
def db(cfg: Config) -> Database:
    return Database(cfg.paths.database)


@pytest.fixture
def library(cfg: Config) -> Path:
    """30 artists x 2 songs (~3m20s each), jingles, stings and a news bulletin."""
    music = Path(cfg.paths.music)
    for a in range(30):
        for t in range(2):
            make_wav(music / ("A-List" if a % 2 else "Gold") / f"Artist {a:02d} - Song {t}.wav", 190 + (a * 7 + t * 13) % 40)
    jingles = Path(cfg.paths.jingles)
    for j in range(4):
        make_wav(jingles / f"ID {j}.wav", 6)
    make_wav(Path(cfg.paths.news) / "news-latest.wav", 115)
    make_wav(Path(cfg.paths.traffic) / "traffic-latest.wav", 45)
    return music
