# SPDX-License-Identifier: GPL-3.0-or-later
"""FastAPI application."""
from __future__ import annotations

import asyncio
import base64
import contextlib
import hmac
import logging
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import __version__
from .api import blocks, library, onair, plugins, schedule, series, settings
from .config import Config, load_config
from .station import Station

log = logging.getLogger(__name__)

# Reachable without the admin password: listeners, artwork for the PAD
# service, the now-playing feed and Liquidsoap's callback (token-checked).
PUBLIC_PREFIXES = ("/art/", "/api/nowplaying", "/api/playout/started", "/stream.m3u", "/listen.m3u")


def create_app(cfg: Config | None = None, start_services: bool = True) -> FastAPI:
    cfg = cfg or load_config()
    station = Station.create(cfg)

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        station.events.bind(asyncio.get_running_loop())
        tasks: list[asyncio.Task] = []
        if start_services:
            for d in (cfg.paths.music, cfg.paths.jingles, cfg.paths.adverts, cfg.paths.programmes, cfg.paths.news,
                      cfg.paths.traffic, cfg.paths.emergency, cfg.paths.art_cache):
                Path(d).mkdir(parents=True, exist_ok=True)
            await station.source.start()
            tasks.append(asyncio.create_task(station.engine.run(), name="playout"))
            tasks.append(asyncio.create_task(station.fetcher.run(), name="bulletins"))
            for plugin in station.plugins.loaded:
                if callable(getattr(plugin, "run", None)):
                    tasks.append(asyncio.create_task(plugin.run(), name=f"plugin:{type(plugin).__name__}"))
        try:
            yield
        finally:
            for t in tasks:
                t.cancel()
            if start_services:
                await station.source.stop()

    app = FastAPI(title="OpenStationManager", version=__version__, lifespan=lifespan)
    app.state.station = station

    @app.middleware("http")
    async def auth(request: Request, call_next):
        pw = cfg.web.admin_password
        path = request.url.path
        if not pw or path == cfg.stream.mount or path.startswith(PUBLIC_PREFIXES):
            return await call_next(request)
        header = request.headers.get("authorization", "")
        if header.lower().startswith("basic "):
            try:
                user, _, given = base64.b64decode(header[6:]).decode().partition(":")
            except Exception:
                user, given = "", ""
            if hmac.compare_digest(user, cfg.web.admin_user) and hmac.compare_digest(given, pw):
                return await call_next(request)
        return Response(status_code=401, headers={"WWW-Authenticate": 'Basic realm="OpenStationManager"'})

    app.include_router(library.router)
    app.include_router(schedule.router)
    app.include_router(onair.router)
    app.include_router(settings.router)
    app.include_router(series.router)
    app.include_router(blocks.router)
    app.include_router(plugins.router)

    @app.get(cfg.stream.mount, include_in_schema=False)
    async def stream(request: Request):
        return await onair.stream_response(request, station)

    dist = Path(cfg.web.frontend_dist)
    if (dist / "index.html").is_file():
        if (dist / "assets").is_dir():
            app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        async def spa(full_path: str):
            if full_path.startswith("api/"):
                return JSONResponse({"detail": "Not Found"}, status_code=404)
            candidate = (dist / full_path).resolve()
            if full_path and candidate.is_file() and dist.resolve() in candidate.parents:
                return FileResponse(candidate)
            return FileResponse(dist / "index.html")
    else:
        @app.get("/", include_in_schema=False)
        async def no_ui():
            return JSONResponse({
                "detail": "Web UI not built. Run `npm install && npm run build` in frontend/, "
                          "or use the Vite dev server (npm run dev).",
                "api_docs": "/docs",
            })

    return app


def app_factory() -> FastAPI:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    return create_app()
