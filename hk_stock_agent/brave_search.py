"""Brave Search API helper — reuses key from ~/.openclaw/openclaw.json when present."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Optional

import requests

_UA = "openclaw-hk-stock-agent/0.2"


def _read_brave_key() -> str:
    env = (os.environ.get("BRAVE_API_KEY") or "").strip()
    if env:
        return env
    path = Path.home() / ".openclaw" / "openclaw.json"
    if not path.exists():
        return ""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        key = (
            data.get("plugins", {})
            .get("entries", {})
            .get("brave", {})
            .get("config", {})
            .get("webSearch", {})
            .get("apiKey")
        )
        return str(key or "").strip()
    except Exception:
        return ""


def brave_web_search(
    query: str,
    *,
    count: int = 8,
    freshness: Optional[str] = "pw",  # pd=day pw=week pm=month
    country: str = "US",
    search_lang: str = "en",
) -> list[dict[str, Any]]:
    """
    Return normalized web results:
      [{title, url, description, age, source}]
    """
    key = _read_brave_key()
    if not key:
        return []

    params: dict[str, Any] = {
        "q": query,
        "count": min(20, max(1, count)),
        "country": country,
        "search_lang": search_lang,
    }
    if freshness:
        params["freshness"] = freshness

    try:
        resp = requests.get(
            "https://api.search.brave.com/res/v1/web/search",
            headers={
                "Accept": "application/json",
                "Accept-Encoding": "gzip",
                "X-Subscription-Token": key,
                "User-Agent": _UA,
            },
            params=params,
            timeout=25,
        )
        if resp.status_code != 200:
            return []
        data = resp.json()
    except Exception:
        return []

    out: list[dict[str, Any]] = []
    for item in (data.get("web") or {}).get("results") or []:
        out.append(
            {
                "title": item.get("title") or "",
                "url": item.get("url") or "",
                "description": item.get("description") or "",
                "age": item.get("age"),
                "source": "brave",
            }
        )
    return out
