from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .analyze import Analysis, analyze_move
from .config import AppConfig, WatchItem, load_config
from .events import FutureEvent, fetch_events
from .news import NewsItem, fetch_news
from .overnight import fetch_macro_context, fetch_overnight_leads, summarize_leads
from .prices import MoveEvent, evaluate_move, fetch_benchmark_change, fetch_quote
from .report import build_record, render_markdown, save_report
from .research import fetch_research_intel
from .social import fetch_social_intel


@dataclass
class StockResult:
    item: WatchItem
    move: MoveEvent
    news: list[NewsItem]
    events: list[FutureEvent]
    analysis: Optional[Analysis]
    record: Optional[dict]
    skipped: bool
    skip_reason: str = ""


def _parse_symbol_arg(raw: str) -> WatchItem:
    s = raw.strip().upper()
    if "." in s:
        code, mkt = s.rsplit(".", 1)
        return WatchItem(symbol=code, market=mkt, name=code)
    return WatchItem(symbol=s, market="HK", name=s)


def _match_key(item: WatchItem) -> str:
    return item.yahoo.upper()


def _match_symbols(watchlist: list[WatchItem], symbols: Optional[list[str]]) -> list[WatchItem]:
    if not symbols:
        return list(watchlist)

    by_yahoo = {_match_key(i): i for i in watchlist}
    by_bare = {}
    for i in watchlist:
        bare = i.symbol.strip().upper().split(".")[0]
        by_bare.setdefault(bare, i)
        by_bare.setdefault(bare.lstrip("0") or "0", i)

    out: list[WatchItem] = []
    seen: set[str] = set()
    for raw in symbols:
        candidate = _parse_symbol_arg(raw)
        key = _match_key(candidate)
        bare = candidate.symbol.strip().upper().split(".")[0]
        item = (
            by_yahoo.get(key)
            or by_bare.get(bare)
            or by_bare.get(bare.lstrip("0") or "0")
            or candidate
        )
        mk = _match_key(item)
        if mk in seen:
            continue
        seen.add(mk)
        out.append(item)
    return out


def run_pipeline(
    cfg: Optional[AppConfig] = None,
    *,
    symbols: Optional[list[str]] = None,
    force: bool = False,
    save: bool = True,
) -> list[StockResult]:
    cfg = cfg or load_config()
    items = _match_symbols(cfg.watchlist, symbols)
    if not items:
        raise SystemExit("No symbols to analyze. Edit config watchlist or pass --symbol.")

    # Shared US macro context once per run (Nasdaq / 10Y / China ETFs / semis).
    macro = fetch_macro_context()

    bench_cache: dict[str, Optional[float]] = {}
    results: list[StockResult] = []

    for item in items:
        bench_sym = cfg.benchmark_for(item)
        if bench_sym not in bench_cache:
            bench_cache[bench_sym] = fetch_benchmark_change(bench_sym)
        bench = bench_cache[bench_sym]
        quote = fetch_quote(item)
        move = evaluate_move(
            quote,
            trigger_pct=cfg.trigger_pct,
            relative_trigger_pct=cfg.relative_trigger_pct,
            benchmark_change_pct=bench,
            force=force or cfg.force_analyze_all,
        )

        if not move.triggered and not (force or cfg.force_analyze_all):
            results.append(
                StockResult(
                    item=item,
                    move=move,
                    news=[],
                    events=[],
                    analysis=None,
                    record=None,
                    skipped=True,
                    skip_reason=(
                        f"change {quote.change_pct:+.2f}% below trigger "
                        f"{cfg.trigger_pct}% / relative {cfg.relative_trigger_pct}%"
                    ),
                )
            )
            continue

        news = fetch_news(item, limit=cfg.news_limit)
        events = fetch_events(item, horizon_days=cfg.event_horizon_days)
        overnight = summarize_leads(
            fetch_overnight_leads(item),
            macro=macro,
            name=item.display,
        )
        social = fetch_social_intel(item, limit=cfg.social_limit) if cfg.social_enabled else None
        research = (
            fetch_research_intel(item, limit=cfg.research_limit)
            if cfg.research_enabled
            else None
        )
        analysis = analyze_move(
            move,
            news,
            events,
            cfg.llm,
            overnight=overnight,
            social=social,
            research=research,
        )
        record = build_record(
            item,
            move,
            news,
            events,
            analysis,
            cfg,
            overnight=overnight,
            social=social,
            research=research,
        )
        if save:
            save_report(record, cfg.output_dir)
        results.append(
            StockResult(
                item=item,
                move=move,
                news=news,
                events=events,
                analysis=analysis,
                record=record,
                skipped=False,
            )
        )
    return results


def print_results(results: list[StockResult]) -> None:
    for r in results:
        q = r.move.quote
        header = f"== {r.item.display} | {q.change_pct:+.2f}% | last {q.last:.3f} =="
        print(header)
        if r.skipped:
            print(f"  skip: {r.skip_reason}")
            print()
            continue
        assert r.record is not None
        print(render_markdown(r.record))
        print()
