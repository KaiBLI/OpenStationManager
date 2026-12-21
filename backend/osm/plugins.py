# SPDX-License-Identifier: GPL-3.0-or-later
"""Plugins.

A plugin is a Python module listed in ``[plugins] modules`` that provides::

    def setup(ctx: PluginContext) -> object

The returned object may implement any of these hooks:

* ``async run()``: a background task, started with the station's services.
* Show provider (``show_name`` plus ``plan_episode`` and ``resolve``):
  supplies episodes for ``show`` slots in clocks and blocks.  The slot's
  category is the show name; with several show providers it may be written
  ``"<show_name>:<show>"`` to pick one.

Hooks called from the scheduler and the playout engine (``plan_episode``,
``resolve``) run inside the playout loop and must not touch the network:
anything slow (fetching, downloading) belongs in ``run()``.
"""
from __future__ import annotations

import importlib
import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol, runtime_checkable

from sqlalchemy.orm import Session

from .config import Config

log = logging.getLogger(__name__)

# Planning length of a show slot whose episode is not known yet.
DEFAULT_SHOW_NOMINAL_S = 1800.0


@dataclass
class PluginContext:
    cfg: Config
    db: Any  # osm.db.Database
    name: str  # the module name
    options: dict[str, Any]  # this plugin's [plugins.<name>] table


@dataclass
class ShowEpisode:
    """An episode chosen for a show slot."""

    title: str
    path: str  # local file it plays from (may not be downloaded yet)
    duration: float  # seconds; an estimate is fine until the file exists
    artist: str = ""


@runtime_checkable
class ShowProvider(Protocol):
    show_name: str  # prefix used in "<show_name>:<show>" categories

    def plan_episode(self, session: Session, show: str, at: datetime) -> ShowEpisode | None:
        """Choose an episode to air at ``at``. None if none is known yet."""

    def resolve(self, session: Session, show: str, entry: Any) -> str | None:
        """Local file to play for this log entry now, or None to skip it."""


@dataclass
class Plugins:
    loaded: list[Any] = field(default_factory=list)
    show_providers: list[Any] = field(default_factory=list)

    def show_provider(self, category: str) -> tuple[Any, str] | None:
        """The provider for a show slot's category, and the show name."""
        if not self.show_providers:
            return None
        prefix, sep, rest = category.partition(":")
        if sep:
            for p in self.show_providers:
                if p.show_name == prefix:
                    return p, rest.strip()
        return self.show_providers[0], category.strip()

    def nominal_show_s(self) -> float:
        for p in self.show_providers:
            value = getattr(p, "nominal_s", None)
            if value:
                return float(value)
        return DEFAULT_SHOW_NOMINAL_S


# The plugins of the running station. Set by load_plugins(); empty in tests
# and tools that never load any.
active = Plugins()


def load_plugins(cfg: Config, db: Any) -> Plugins:
    """Import and set up the configured plugins. A broken plugin is logged, not fatal."""
    global active
    result = Plugins()
    for name in cfg.plugins.modules:
        try:
            module = importlib.import_module(name)
            short = name.rsplit(".", 1)[-1].removeprefix("osm_")
            options = cfg.plugins.options.get(short) or cfg.plugins.options.get(name) or {}
            plugin = module.setup(PluginContext(cfg=cfg, db=db, name=name, options=options))
        except Exception:
            log.exception("Plugin %s failed to load", name)
            continue
        result.loaded.append(plugin)
        if isinstance(plugin, ShowProvider):
            result.show_providers.append(plugin)
        log.info("Loaded plugin %s", name)
    active = result
    return result
