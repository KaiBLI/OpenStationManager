# SPDX-License-Identifier: GPL-3.0-or-later
import base64
from datetime import datetime

from fastapi.testclient import TestClient

from osm.main import create_app


def client(cfg):
    return TestClient(create_app(cfg, start_services=False))


def test_library_clock_grid_log_flow(cfg, library):
    with client(cfg) as c:
        assert c.post("/api/media/scan").json()["added"] == 64
        cats = c.get("/api/media/categories").json()
        assert {"kind": "song", "category": "Gold", "count": 30} in cats
        songs = c.get("/api/media", params={"kind": "song", "q": "Artist 05"}).json()
        assert songs["total"] == 2
        mid = songs["items"][0]["id"]
        patched = c.patch(f"/api/media/{mid}", json={"external_id": "400791"}).json()
        assert patched["track_id"] == "400791"

        clock = c.post("/api/clocks", json={
            "name": "Test",
            "items": [
                {"slot_type": "jingle", "hard_minute": 0},
                {"slot_type": "news"},
                {"slot_type": "song", "category": "A-List"},
                {"slot_type": "song", "category": "Gold"},
            ],
        }).json()
        assert len(clock["items"]) == 4
        c.put("/api/grid", json=[{"weekday": d, "hour": h, "clock_id": clock["id"]}
                                 for d in range(7) for h in range(24)])
        hour = "2026-12-15T10:00:00"
        log = c.post("/api/log/generate", json={"hour": hour}).json()["entries"]
        assert log[0]["slot_type"] == "jingle" and log[1]["slot_type"] == "news"
        cats_used = {e["category"] for e in log if e["slot_type"] == "song"}
        assert cats_used == {"A-List", "Gold"}

        # insert, reorder, delete
        c.post("/api/log/insert", json={"hour": hour, "position": 2, "slot_type": "file", "media_id": mid})
        log2 = c.get("/api/log", params={"hour": hour}).json()["entries"]
        assert log2[2]["media_id"] == mid and len(log2) == len(log) + 1
        ids = [e["id"] for e in log2]
        ids[2], ids[3] = ids[3], ids[2]
        assert c.post("/api/log/reorder", json={"hour": hour, "ids": ids}).status_code == 200
        assert c.delete(f"/api/log/entries/{ids[3]}").status_code == 200
        assert len(c.get("/api/log", params={"hour": hour}).json()["entries"]) == len(log)

        assert c.get("/api/bulletins").json()["news"]["current"]["file"] == "news-latest.wav"
        md = c.get("/api/metadata").json()
        assert md["fields"]["StreamTitle"] == ""  # nothing on air yet
        assert c.get("/stream.m3u").text.strip().endswith("/stream.mp3")


def test_admin_password(cfg):
    cfg.web.admin_password = "secret"
    with client(cfg) as c:
        assert c.get("/api/clocks").status_code == 401
        auth = {"Authorization": "Basic " + base64.b64encode(b"admin:secret").decode()}
        assert c.get("/api/clocks", headers=auth).status_code == 200
        assert c.get("/api/nowplaying").status_code == 200  # public


def test_playout_token(cfg):
    cfg.liquidsoap.playout_token = "tok"
    with client(cfg) as c:
        assert c.post("/api/playout/started?entry=0").status_code == 403
        assert c.post("/api/playout/started?entry=0", headers={"X-OSM-Token": "tok"}).status_code == 200


def test_top_of_hour_settings(cfg, library):
    with client(cfg) as c:
        c.post("/api/media/scan")
        r = c.get("/api/settings/top-of-hour").json()
        assert r["enabled"] is False and r["media"] is None
        assert c.put("/api/settings/top-of-hour", json={"enabled": True}).status_code == 400
        assert c.put("/api/settings/top-of-hour", json={"enabled": True, "media_id": 99999}).status_code == 404
        jingle = c.get("/api/media", params={"kind": "jingle"}).json()["items"][0]
        r = c.put("/api/settings/top-of-hour", json={"enabled": True, "media_id": jingle["id"]}).json()
        assert r["enabled"] and r["media"]["title"] == jingle["title"] and r["media"]["available"]
        assert c.get("/api/settings/top-of-hour").json()["media_id"] == jingle["id"]
