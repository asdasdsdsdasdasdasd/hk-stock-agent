from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

import yfinance as yf

from .config import WatchItem


@dataclass
class FutureEvent:
    title: str
    date: Optional[str]
    kind: str
    detail: str = ""
    source: str = "yahoo"

    def as_dict(self) -> dict:
        return {
            "title": self.title,
            "date": self.date,
            "kind": self.kind,
            "detail": self.detail,
            "source": self.source,
        }


def _to_date_str(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, (list, tuple)) and value:
        return _to_date_str(value[0])
    text = str(value).strip()
    if not text or text.lower() == "nan":
        return None
    # pandas Timestamp / ISO
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        pass
    try:
        return str(value)[:10]
    except Exception:
        return None


def _within_horizon(date_str: Optional[str], horizon_days: int, *, allow_past_days: int = 2) -> bool:
    if not date_str:
        return True
    try:
        d = date.fromisoformat(date_str[:10])
    except ValueError:
        return True
    today = datetime.now(timezone.utc).date()
    return today - timedelta(days=allow_past_days) <= d <= today + timedelta(days=horizon_days)


def fetch_events(item: WatchItem, horizon_days: int = 60) -> list[FutureEvent]:
    t = yf.Ticker(item.yahoo)
    events: list[FutureEvent] = []

    try:
        calendar = t.calendar or {}
    except Exception:
        calendar = {}

    if isinstance(calendar, dict):
        earn = calendar.get("Earnings Date")
        if earn:
            ds = _to_date_str(earn)
            if _within_horizon(ds, horizon_days):
                avg = calendar.get("Earnings Average")
                detail = f"EPS consensus avg={avg}" if avg is not None else ""
                events.append(
                    FutureEvent(
                        title=f"{item.display} earnings",
                        date=ds,
                        kind="earnings",
                        detail=detail,
                    )
                )
        ex_div = calendar.get("Ex-Dividend Date")
        if ex_div:
            ds = _to_date_str(ex_div)
            if _within_horizon(ds, horizon_days, allow_past_days=0):
                events.append(
                    FutureEvent(
                        title=f"{item.display} ex-dividend",
                        date=ds,
                        kind="dividend",
                    )
                )

    try:
        ed = t.earnings_dates
    except Exception:
        ed = None

    if ed is not None and hasattr(ed, "iterrows"):
        for idx, row in ed.head(8).iterrows():
            ds = _to_date_str(idx)
            if not _within_horizon(ds, horizon_days):
                continue
            est = row.get("EPS Estimate") if hasattr(row, "get") else None
            reported = row.get("Reported EPS") if hasattr(row, "get") else None
            if reported is not None and str(reported) != "nan":
                # already reported — skip unless very recent
                continue
            detail = f"EPS estimate={est}" if est is not None and str(est) != "nan" else ""
            title = f"{item.display} earnings window"
            if any(e.date == ds and e.kind == "earnings" for e in events):
                continue
            events.append(
                FutureEvent(title=title, date=ds, kind="earnings", detail=detail)
            )

    # Generic macro / market events that often move HK tech names.
    today = datetime.now(timezone.utc).date()
    macros = [
        ("US CPI release window (approx mid-month)", "macro", 14),
        ("FOMC / Fed decision window (check calendar)", "macro", 30),
        ("HKEX index rebalancing effective window (quarterly)", "index", 45),
        ("US-China tech / tariff headline risk (ongoing)", "geopolitics", 7),
    ]
    for title, kind, offset in macros:
        ds = (today + timedelta(days=offset)).isoformat()
        if _within_horizon(ds, horizon_days):
            events.append(
                FutureEvent(
                    title=title,
                    date=ds,
                    kind=kind,
                    detail="Approximate horizon — verify exact date before trading.",
                    source="template",
                )
            )

    events.sort(key=lambda e: e.date or "9999-99-99")
    return events
