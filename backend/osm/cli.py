# SPDX-License-Identifier: GPL-3.0-or-later
"""Command line entry point: ``osm serve | scan | seed | generate``."""
from __future__ import annotations

import argparse
import logging
from datetime import datetime

from .config import load_config


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="osm", description="OpenStationManager")
    parser.add_argument("--config", help="path to osm.toml (default $OSM_CONFIG or /etc/osm/osm.toml)")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve", help="run the web app, scheduler and stream relay")
    sub.add_parser("scan", help="scan the library folders")
    sub.add_parser("seed", help="create a starter clock and fill the weekly grid with it")
    gen = sub.add_parser("generate", help="(re)generate the log for an hour")
    gen.add_argument("hour", help="ISO hour, e.g. 2026-12-15T14:00")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = load_config(args.config)

    if args.cmd == "serve":
        import uvicorn

        from .main import create_app

        uvicorn.run(create_app(cfg), host=cfg.web.host, port=cfg.web.port, log_level="info")
        return

    from .db import Database

    db = Database(cfg.paths.database)
    if args.cmd == "scan":
        from .library import scan_library

        with db.session() as s:
            print(scan_library(s, cfg).as_dict())
    elif args.cmd == "seed":
        from .seed import seed_defaults

        with db.session() as s:
            print(seed_defaults(s))
    elif args.cmd == "generate":
        from .scheduler import regenerate_hour

        with db.session() as s:
            entries = regenerate_hour(s, cfg, datetime.fromisoformat(args.hour))
            for e in entries:
                print(f"{e.planned_start:%H:%M:%S} {'H' if e.hard else ' '} {e.slot_type:8} {e.duration:6.1f}s  {e.artist} - {e.title}")


if __name__ == "__main__":
    main()
