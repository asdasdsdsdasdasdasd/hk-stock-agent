from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import yfinance as yf

from .config import WatchItem


@dataclass
class Quote:
    symbol: str
    name: str
    last: float
    previous_close: float
    change_pct: float
    day_high: Optional[float] = None
    day_low: Optional[float] = None
    volume: Optional[float] = None

    @property
    def direction(self) -> str:
        if self.change_pct > 0.15:
            return "up"
        if self.change_pct < -0.15:
            return "down"
        return "flat"


@dataclass
class MoveEvent:
    quote: Quote
    benchmark_change_pct: Optional[float]
    relative_change_pct: Optional[float]
    triggered: bool
    reasons: list[str]


def _safe_float(value: object) -> Optional[float]:
    try:
        if value is None:
            return None
        f = float(value)
        if f != f:  # NaN
            return None
        return f
    except (TypeError, ValueError):
        return None


def fetch_quote(item: WatchItem) -> Quote:
    t = yf.Ticker(item.yahoo)
    fast = t.fast_info
    last = _safe_float(getattr(fast, "last_price", None))
    prev = _safe_float(getattr(fast, "previous_close", None))

    if last is None or prev is None or prev == 0:
        hist = t.history(period="5d")
        if hist is None or hist.empty:
            raise RuntimeError(f"No price data for {item.yahoo}")
        last = float(hist["Close"].iloc[-1])
        if len(hist) >= 2:
            prev = float(hist["Close"].iloc[-2])
        else:
            prev = last

    change_pct = ((last - prev) / prev) * 100.0
    return Quote(
        symbol=item.yahoo,
        name=item.name or item.symbol,
        last=last,
        previous_close=prev,
        change_pct=change_pct,
        day_high=_safe_float(getattr(fast, "day_high", None)),
        day_low=_safe_float(getattr(fast, "day_low", None)),
        volume=_safe_float(getattr(fast, "last_volume", None)),
    )


def fetch_benchmark_change(yahoo_symbol: str) -> Optional[float]:
    t = yf.Ticker(yahoo_symbol)
    fast = t.fast_info
    last = _safe_float(getattr(fast, "last_price", None))
    prev = _safe_float(getattr(fast, "previous_close", None))
    if last is None or prev is None or prev == 0:
        hist = t.history(period="5d")
        if hist is None or hist.empty or len(hist) < 2:
            return None
        last = float(hist["Close"].iloc[-1])
        prev = float(hist["Close"].iloc[-2])
    return ((last - prev) / prev) * 100.0


def evaluate_move(
    quote: Quote,
    *,
    trigger_pct: float,
    relative_trigger_pct: float,
    benchmark_change_pct: Optional[float],
    force: bool = False,
) -> MoveEvent:
    reasons: list[str] = []
    abs_move = abs(quote.change_pct)
    relative = None
    if benchmark_change_pct is not None:
        relative = quote.change_pct - benchmark_change_pct

    if abs_move >= trigger_pct:
        reasons.append(f"absolute move {quote.change_pct:+.2f}% >= {trigger_pct:.2f}%")
    if relative is not None and abs(relative) >= relative_trigger_pct:
        reasons.append(
            f"vs benchmark {relative:+.2f}% >= {relative_trigger_pct:.2f}% "
            f"(bench {benchmark_change_pct:+.2f}%)"
        )
    if force and not reasons:
        reasons.append("forced analysis")

    return MoveEvent(
        quote=quote,
        benchmark_change_pct=benchmark_change_pct,
        relative_change_pct=relative,
        triggered=bool(reasons),
        reasons=reasons,
    )
