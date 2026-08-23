"""Broker / sell-side research discovery + PDF text extraction."""

from __future__ import annotations

import io
import re
from dataclasses import dataclass
from typing import Optional
from urllib.parse import quote_plus, urlparse

import requests

from .brave_search import brave_web_search
from .config import WatchItem

_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

_BROKER_HINT = re.compile(
    r"(研报|研究报告|research|initiation|upgrade|downgrade|目标价|target price|"
    r"中金|中信|高盛|摩根|Goldman|Morgan Stanley|Citi|UBS|JPMorgan|华泰|海通|国泰君安|"
    r"买入|增持|中性|减持|卖出|Buy|Hold|Sell|Overweight|Underweight)",
    re.I,
)


@dataclass
class ResearchItem:
    title: str
    url: str
    snippet: str
    broker_hint: str = ""
    pdf_excerpt: str = ""
    source: str = "brave"

    def as_dict(self) -> dict:
        return {
            "title": self.title,
            "url": self.url,
            "snippet": self.snippet,
            "broker_hint": self.broker_hint,
            "pdf_excerpt": self.pdf_excerpt,
            "source": self.source,
        }


def _extract_pdf_text(url: str, *, max_chars: int = 2500) -> str:
    if not url.lower().endswith(".pdf") and "pdf" not in url.lower():
        # still try if content-type later says pdf
        pass
    try:
        resp = requests.get(
            url,
            headers={"User-Agent": _UA},
            timeout=30,
            stream=True,
        )
        if resp.status_code != 200:
            return ""
        ctype = (resp.headers.get("Content-Type") or "").lower()
        data = resp.content[: 8_000_000]  # cap 8MB
        if "pdf" not in ctype and not data.startswith(b"%PDF"):
            return ""
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        chunks: list[str] = []
        for page in reader.pages[:6]:
            try:
                chunks.append(page.extract_text() or "")
            except Exception:
                continue
            if sum(len(c) for c in chunks) >= max_chars:
                break
        text = re.sub(r"\s+", " ", " ".join(chunks)).strip()
        return text[:max_chars]
    except Exception:
        return ""


def _rating_hint(text: str) -> str:
    m = _BROKER_HINT.search(text or "")
    return m.group(0) if m else ""


def fetch_research_intel(item: WatchItem, *, limit: int = 8) -> dict:
    name = item.name or item.yahoo
    code = item.symbol
    queries = [
        f"{name} {code} 研报 OR 研究报告 OR 目标价",
        f"{name} research report OR target price OR initiation filetype:pdf",
        f"{name} {code} (中金 OR 中信 OR 高盛 OR 华泰 OR Goldman OR UBS) 研报",
    ]
    if item.is_hk:
        queries.append(f"{code}.HK 研报 filetype:pdf")
    if item.yahoo.endswith(".KS"):
        queries.append(f"{name} HBM research report PDF")

    hits: list[ResearchItem] = []
    seen: set[str] = set()

    for q in queries:
        results = brave_web_search(
            q,
            count=6,
            freshness="pm",
            country="US" if not item.is_hk else "HK",
            search_lang="en" if item.yahoo.endswith((".KS", ".KQ")) else "zh-hans",
        )
        # Also Chinese country search for HK/CN names
        if item.is_hk or any("\u4e00" <= c <= "\u9fff" for c in name):
            results += brave_web_search(
                q,
                count=5,
                freshness="pm",
                country="CN",
                search_lang="zh-hans",
            )

        for raw in results:
            url = raw.get("url") or ""
            title = raw.get("title") or ""
            if not url or not title:
                continue
            # Skip generic research hubs with no stock-specific content
            if re.search(r"研报中心|数据- 东方财富|^Research Center", title):
                continue
            key = url.split("?")[0]
            if key in seen:
                continue
            blob = f"{title} {raw.get('description') or ''}"
            if not _BROKER_HINT.search(blob) and "pdf" not in url.lower():
                # keep PDFs even without broker keyword; drop pure noise
                if "研报" not in blob and "research" not in blob.lower():
                    continue
            seen.add(key)
            excerpt = ""
            if ".pdf" in url.lower() or "pdf" in url.lower():
                excerpt = _extract_pdf_text(url)
            hits.append(
                ResearchItem(
                    title=title,
                    url=url,
                    snippet=(raw.get("description") or "")[:400],
                    broker_hint=_rating_hint(blob + " " + excerpt),
                    pdf_excerpt=excerpt,
                    source="brave",
                )
            )
            if len(hits) >= limit:
                break
        if len(hits) >= limit:
            break

    # Eastmoney / Hibor style pages often aren't PDF — still useful titles
    return {
        "count": len(hits),
        "items": [h.as_dict() for h in hits],
        "note": (
            "Broker PDFs via Brave search + best-effort text extract. "
            "Paywalled/terminal-only notes will be missing. Verify before trading."
        ),
    }
