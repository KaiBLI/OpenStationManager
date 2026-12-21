# SPDX-License-Identifier: GPL-3.0-or-later
"""Loaded plugins and their status."""
from __future__ import annotations

from fastapi import APIRouter, Depends

from ..station import Station, get_station

router = APIRouter(prefix="/api/plugins", tags=["plugins"])


@router.get("")
def list_plugins(st: Station = Depends(get_station)):
    out = []
    for p in st.plugins.loaded:
        status_fn = getattr(p, "status", None)
        try:
            status = status_fn() if callable(status_fn) else {}
        except Exception as exc:  # a plugin's status must not break the API
            status = {"error": str(exc)}
        out.append({
            "name": getattr(p, "show_name", None) or type(p).__module__,
            "show_provider": p in st.plugins.show_providers,
            "status": status,
        })
    return out
