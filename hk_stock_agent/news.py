from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import quote_plus

import feedparser
import requests
import yfinance as yf

from .config import WatchItem

_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)


@dataclass
class NewsItem:
    title: str
    summary: str
    url: str
    source: str
    published: Optional[str] = None
    channel: str = "unknown"

    def as_dict(self) -> dict:
        return {
            "title": self.title,
            "summary": self.summary,
            "url": self.url,
            "source": self.source,
            "published": self.published,
            "channel": self.channel,
        }


def _clean(text: object) -> str:
    if text is None:
        return ""
    s = html.unescape(str(text))
    s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _from_yahoo(item: WatchItem, limit: int) -> list[NewsItem]:
    out: list[NewsItem] = []
    try:
        raw = yf.Ticker(item.yahoo).news or []
    except Exception:
        return out

    for entry in raw[:limit]:
        content = entry.get("content") if isinstance(entry, dict) else None
        if isinstance(content, dict):
            title = _clean(content.get("title"))
            summary = _clean(content.get("summary") or content.get("description"))
            provider = content.get("provider") or {}
            source = _clean(provider.get("displayName") or "Yahoo Finance")
            url = ""
            for key in ("canonicalUrl", "clickThroughUrl"):
                block = content.get(key) or {}
                if isinstance(block, dict) and block.get("url"):
                    url = str(block["url"])
                    break
            published = content.get("pubDate") or content.get("displayTime")
        else:
            title = _clean(entry.get("title"))
            summary = _clean(entry.get("summary") or entry.get("publisher"))
            source = _clean(entry.get("publisher") or "Yahoo Finance")
            url = str(entry.get("link") or "")
            published = entry.get("providerPublishTime")
            if isinstance(published, (int, float)):
                published = datetime.fromtimestamp(published, tz=timezone.utc).isoformat()

        if not title:
            continue
        out.append(
            NewsItem(
                title=title,
                summary=summary,
                url=url,
                source=source,
                published=str(published) if published else None,
                channel="yahoo",
            )
        )
    return out


def _google_rss(query: str, locale: str, limit: int, channel: str) -> list[NewsItem]:
    url = f"https://news.google.com/rss/search?q={quote_plus(query)}&{locale}"
    out: list[NewsItem] = []
    try:
        resp = requests.get(url, headers={"User-Agent": _UA}, timeout=20)
        resp.raise_for_status()
        feed = feedparser.parse(resp.content)
    except Exception:
        return out

    for entry in (feed.entries or [])[:limit]:
        title = _clean(getattr(entry, "title", ""))
        if not title:
            continue
        out.append(
            NewsItem(
                title=title,
                summary=_clean(getattr(entry, "summary", "")),
                url=str(getattr(entry, "link", "") or ""),
                source=_clean(
                    getattr(getattr(entry, "source", None), "title", None) or "Google News"
                ),
                published=str(getattr(entry, "published", "") or None),
                channel=channel,
            )
        )
    return out


def _from_google_multi(item: WatchItem, limit: int) -> list[NewsItem]:
    code = item.symbol.strip().upper().split(".")[0]
    name = item.name or code
    q_core = " OR ".join(
        str(p)
        for p in [item.yahoo, code, name, *item.aliases[:3]]
        if p
    )
    locales: list[tuple[str, str]] = []
    if item.is_hk:
        locales = [
            ("hl=zh-HK&gl=HK&ceid=HK:zh-Hant", "google_zh_hk"),
            ("hl=zh-CN&gl=CN&ceid=CN:zh-Hans", "google_zh_cn"),
            ("hl=en-US&gl=US&ceid=US:en", "google_en"),
        ]
    elif item.yahoo.endswith((".KS", ".KQ")):
        locales = [
            ("hl=en-US&gl=US&ceid=US:en", "google_en"),
            ("hl=ko&gl=KR&ceid=KR:ko", "google_ko"),
        ]
    else:
        locales = [("hl=en-US&gl=US&ceid=US:en", "google_en")]

    per = max(3, limit // max(1, len(locales)))
    merged: list[NewsItem] = []
    for locale, channel in locales:
        merged.extend(_google_rss(q_core, locale, per, channel))
    return merged


def _from_topic_queries(item: WatchItem, limit: int) -> list[NewsItem]:
    if not item.topic_aliases and not item.peers:
        # Still run a when: query for freshness on name alone
        topics = []
    else:
        topics = list(item.topic_aliases or [])

    # Always add a "this week" freshness query
    name = item.name or item.yahoo
    queries = [f"{name} when:7d"]
    for t in topics[:4]:
        queries.append(f"{name} {t}")
    # Peer names as news hooks
    for p in (item.peers or [])[:3]:
        queries.append(str(p))

    locale = (
        "hl=zh-CN&gl=CN&ceid=CN:zh-Hans"
        if item.is_hk
        else "hl=en-US&gl=US&ceid=US:en"
    )
    out: list[NewsItem] = []
    per = max(2, limit // max(1, len(queries)))
    for q in queries:
        out.extend(_google_rss(q, locale, per, "google_topic"))
    return out


def _from_aastocks_rss(item: WatchItem, limit: int) -> list[NewsItem]:
    code = item.symbol.strip().zfill(4)
    url = f"https://www.aastocks.com/tc/stocks/news/aafn-search/{code}/0"
    out: list[NewsItem] = []
    try:
        resp = requests.get(url, headers={"User-Agent": _UA}, timeout=20)
        if resp.status_code != 200:
            return out
        for m in re.finditer(
            r'href="(/tc/stocks/news/aafn-con/[^"]+)"[^>]*>([^<]{8,160})</a>',
            resp.text,
            flags=re.I,
        ):
            href, title = m.group(1), _clean(m.group(2))
            if not title or title.lower() in {"more", "詳情"}:
                continue
            out.append(
                NewsItem(
                    title=title,
                    summary="",
                    url="https://www.aastocks.com" + href,
                    source="AASTOCKS",
                    published=None,
                    channel="aastocks",
                )
            )
            if len(out) >= limit:
                break
    except Exception:
        return out
    return out


_NOISE_TITLE = re.compile(
    r"(Beautiful Sunday|聯播|節目表|天氣報告|交通消息|聽電台)",
    re.I,
)


def _relevant(item: WatchItem, news: NewsItem) -> bool:
    if _NOISE_TITLE.search(news.title):
        return False
    # Topic / yahoo / peer channels already scoped — keep.
    if news.channel in {"yahoo", "google_topic", "google_en", "google_zh_cn", "google_zh_hk", "google_ko"}:
        # Still drop pure radio noise
        return True
    hay = f"{news.title} {news.summary}".lower()
    code = item.symbol.strip().upper().split(".")[0]
    needles = [
        item.yahoo.lower(),
        code.lower(),
        code.lstrip("0").lower() or "0",
        (item.name or "").lower(),
        *[a.lower() for a in item.aliases],
        *[a.lower() for a in item.topic_aliases],
        *[str(p).lower() for p in (item.peers or [])],
    ]
    needles = [n for n in needles if n]
    return any(n and n in hay for n in needles)


def _dedupe(items: list[NewsItem]) -> list[NewsItem]:
    seen: set[str] = set()
    out: list[NewsItem] = []
    for item in items:
        key = re.sub(r"\W+", "", item.title.lower())[:80] or item.url
        if key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


def fetch_news(item: WatchItem, limit: int = 20) -> list[NewsItem]:
    """Wider net: Yahoo + multi-locale Google + topics + AAStocks(HK)."""
    per = max(5, limit // 2)
    merged = (
        _from_yahoo(item, per)
        + _from_google_multi(item, per)
        + _from_topic_queries(item, max(6, limit // 2))
    )
    if item.is_hk:
        merged += _from_aastocks_rss(item, max(4, limit // 3))
    filtered = [n for n in merged if _relevant(item, n)]
    return _dedupe(filtered)[:limit]
