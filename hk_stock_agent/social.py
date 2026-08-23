"""X / Weibo / forum sentiment scoop (best-effort, multi-source)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import quote_plus

import feedparser
import requests

from .brave_search import brave_web_search
from .config import WatchItem

_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

_BULL = re.compile(
    r"(买入|增持|看多|暴涨|大涨|突破|利好|bullish|buy|long|moon|rocket|强推|加仓)",
    re.I,
)
_BEAR = re.compile(
    r"(卖出|减持|看空|暴跌|大跌|破位|利空|bearish|sell|short|崩|清仓|砍仓|风险警示)",
    re.I,
)


@dataclass
class SocialItem:
    platform: str
    title: str
    snippet: str
    url: str
    sentiment: str = "neutral"  # bullish | bearish | neutral
    source: str = ""

    def as_dict(self) -> dict:
        return {
            "platform": self.platform,
            "title": self.title,
            "snippet": self.snippet,
            "url": self.url,
            "sentiment": self.sentiment,
            "source": self.source,
        }


def _score(text: str) -> str:
    b = len(_BULL.findall(text or ""))
    s = len(_BEAR.findall(text or ""))
    if b > s and b > 0:
        return "bullish"
    if s > b and s > 0:
        return "bearish"
    return "neutral"


def _google_rss(query: str, locale: str, limit: int) -> list[dict]:
    url = f"https://news.google.com/rss/search?q={quote_plus(query)}&{locale}"
    out: list[dict] = []
    try:
        resp = requests.get(url, headers={"User-Agent": _UA}, timeout=20)
        resp.raise_for_status()
        feed = feedparser.parse(resp.content)
    except Exception:
        return out
    for entry in (feed.entries or [])[:limit]:
        title = str(getattr(entry, "title", "") or "")
        if not title:
            continue
        out.append(
            {
                "title": title,
                "snippet": str(getattr(entry, "summary", "") or ""),
                "url": str(getattr(entry, "link", "") or ""),
                "source": "google_rss",
            }
        )
    return out


def _nitter_rss(query: str, limit: int = 8) -> list[dict]:
    """Best-effort public Nitter RSS mirrors (often flaky)."""
    mirrors = [
        "https://nitter.net",
        "https://nitter.privacydev.net",
        "https://nitter.poast.org",
    ]
    path = f"/search/rss?f=tweets&q={quote_plus(query)}"
    for base in mirrors:
        try:
            resp = requests.get(
                base + path,
                headers={"User-Agent": _UA},
                timeout=12,
            )
            if resp.status_code != 200:
                continue
            feed = feedparser.parse(resp.content)
            out = []
            for entry in (feed.entries or [])[:limit]:
                title = str(getattr(entry, "title", "") or "")
                if not title:
                    continue
                out.append(
                    {
                        "title": title,
                        "snippet": str(getattr(entry, "summary", "") or "")[:400],
                        "url": str(getattr(entry, "link", "") or ""),
                        "source": f"nitter:{base}",
                    }
                )
            if out:
                return out
        except Exception:
            continue
    return []


def _name_terms(item: WatchItem) -> list[str]:
    terms = [
        item.name,
        item.yahoo,
        item.symbol,
        item.symbol.lstrip("0") or "0",
        *item.aliases[:4],
        *[(p if isinstance(p, str) else "") for p in (item.us_leads or [])[:3]],
    ]
    # ADR tickers from us_leads may be dicts
    for p in item.us_leads or []:
        if isinstance(p, dict):
            terms.append(str(p.get("yahoo") or ""))
        elif isinstance(p, str):
            terms.append(p)
    out = []
    seen = set()
    for t in terms:
        s = str(t or "").strip()
        if len(s) < 2:
            continue
        key = s.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(s)
    return out


def _relevant_social(item: WatchItem, title: str, snippet: str) -> bool:
    hay = f"{title} {snippet}".lower()
    for t in _name_terms(item):
        if t.lower() in hay:
            return True
    # ticker patterns like 000660, 1211, SKHY
    code = item.symbol.strip().upper().split(".")[0]
    if code.lower() in hay or code.lstrip("0").lower() in hay:
        return True
    return False


def _name_query(item: WatchItem) -> str:
    terms = _name_terms(item)[:5]
    # Prefer quoted company name + ticker for precision
    parts = []
    if item.name:
        parts.append(f'"{item.name}"')
    parts.append(item.yahoo)
    if item.symbol:
        parts.append(item.symbol)
    for a in item.aliases[:2]:
        parts.append(f'"{a}"' if " " in a or any("\u4e00" <= c <= "\u9fff" for c in a) else a)
    return " OR ".join(parts)


def fetch_social_intel(item: WatchItem, *, limit: int = 15) -> dict:
    q = _name_query(item)
    items: list[SocialItem] = []

    def add(platform: str, title: str, snippet: str, url: str, source: str) -> None:
        if not title or not _relevant_social(item, title, snippet):
            return
        text = f"{title} {snippet}"
        items.append(
            SocialItem(
                platform=platform,
                title=title[:240],
                snippet=re.sub(r"<[^>]+>", " ", snippet or "")[:300],
                url=url,
                sentiment=_score(text),
                source=source,
            )
        )

    # --- X / Twitter ---
    for raw in brave_web_search(
        f"({q}) (site:x.com OR site:twitter.com)",
        count=8,
        freshness="pw",
        country="US",
        search_lang="en",
    ):
        add("x", raw["title"], raw["description"], raw["url"], "brave")
    for raw in _nitter_rss(q, limit=8):
        add("x", raw["title"], raw["snippet"], raw["url"], raw["source"])
    for raw in _google_rss(
        f"({q}) (site:x.com OR Twitter)",
        "hl=en-US&gl=US&ceid=US:en",
        5,
    ):
        add("x", raw["title"], raw["snippet"], raw["url"], "google")

    # --- Weibo / Xueqiu ---
    for raw in brave_web_search(
        f"({q}) (site:weibo.com OR site:xueqiu.com OR 微博 OR 雪球)",
        count=8,
        freshness="pw",
        country="CN",
        search_lang="zh-hans",
    ):
        plat = "xueqiu" if "xueqiu" in (raw.get("url") or "") else "weibo"
        add(plat, raw["title"], raw["description"], raw["url"], "brave")
    for raw in _google_rss(
        f"({q}) (微博 OR 雪球 OR site:weibo.com OR site:xueqiu.com)",
        "hl=zh-CN&gl=CN&ceid=CN:zh-Hans",
        6,
    ):
        plat = "xueqiu" if "雪球" in raw["title"] or "xueqiu" in raw.get("url", "") else "weibo"
        add(plat, raw["title"], raw["snippet"], raw["url"], "google")

    # --- HK/CN retail forums ---
    for raw in brave_web_search(
        f"({q}) (site:discuss.com.hk OR site:uwants.com OR site:forum.hkgolden.com OR 股评)",
        count=5,
        freshness="pw",
        country="HK",
        search_lang="zh-hant",
    ):
        add("forum", raw["title"], raw["description"], raw["url"], "brave")

    # Dedupe by title
    seen: set[str] = set()
    deduped: list[SocialItem] = []
    for it in items:
        key = re.sub(r"\W+", "", it.title.lower())[:70]
        if not key or key in seen:
            continue
        seen.add(key)
        deduped.append(it)
    deduped = deduped[:limit]

    bull = sum(1 for x in deduped if x.sentiment == "bullish")
    bear = sum(1 for x in deduped if x.sentiment == "bearish")
    if bull > bear + 1:
        tone = "bullish"
    elif bear > bull + 1:
        tone = "bearish"
    else:
        tone = "mixed"

    return {
        "tone": tone,
        "bullish_count": bull,
        "bearish_count": bear,
        "neutral_count": sum(1 for x in deduped if x.sentiment == "neutral"),
        "items": [x.as_dict() for x in deduped],
        "note": (
            "Heuristic keyword sentiment on public snippets (Brave/Google/Nitter). "
            "Not a full firehose. Secondary signal only."
        ),
    }
