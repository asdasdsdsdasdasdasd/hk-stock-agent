from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .analyze import Analysis
from .config import AppConfig, WatchItem
from .events import FutureEvent
from .news import NewsItem
from .prices import MoveEvent


def build_record(
    item: WatchItem,
    move: MoveEvent,
    news: list[NewsItem],
    events: list[FutureEvent],
    analysis: Analysis,
    cfg: AppConfig,
    overnight: dict | None = None,
    social: dict | None = None,
    research: dict | None = None,
) -> dict[str, Any]:
    q = move.quote
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "symbol": item.yahoo,
        "name": item.name,
        "price": {
            "last": q.last,
            "previous_close": q.previous_close,
            "change_pct": round(q.change_pct, 3),
            "day_high": q.day_high,
            "day_low": q.day_low,
            "volume": q.volume,
        },
        "benchmark": {
            "symbol": cfg.benchmark_for(item),
            "change_pct": move.benchmark_change_pct,
            "relative_change_pct": move.relative_change_pct,
        },
        "us_overnight_leads": overnight,
        "social_sentiment": social,
        "broker_research": research,
        "trigger": {
            "triggered": move.triggered,
            "reasons": move.reasons,
        },
        "analysis": analysis.as_dict(),
        "news": [n.as_dict() for n in news],
        "future_events": [e.as_dict() for e in events],
        "disclaimer": cfg.disclaimer,
    }


def render_markdown(record: dict[str, Any]) -> str:
    p = record["price"]
    b = record["benchmark"]
    a = record["analysis"]
    lines = [
        f"# {record['symbol']} — {record.get('name') or ''}".rstrip(),
        "",
        f"_Generated: {record['generated_at']}_",
        "",
        "## Price move",
        f"- Last: **{p['last']:.3f}** (prev {p['previous_close']:.3f})",
        f"- Change: **{p['change_pct']:+.2f}%**",
    ]
    if b.get("change_pct") is not None:
        lines.append(
            f"- Benchmark ({b['symbol']}): {b['change_pct']:+.2f}%"
        )
    else:
        lines.append("- Benchmark: n/a")
    if b.get("relative_change_pct") is not None:
        lines.append(f"- Relative: **{b['relative_change_pct']:+.2f}%**")
    lines.append(
        f"- Trigger: {'YES' if record['trigger']['triggered'] else 'no'} "
        f"({'; '.join(record['trigger']['reasons']) or 'none'})"
    )
    ov = record.get("us_overnight_leads")
    if ov:
        lines += ["", "## US overnight / ADR leads"]
        if ov.get("signal"):
            lines.append(f"- Signal: **{ov['signal']}** (drive {ov.get('drive_change_pct')})")
        if ov.get("adr_change_pct") is not None:
            lines.append(f"- ADR: **{ov['adr_change_pct']:+.2f}%**")
        if ov.get("avg_change_pct") is not None:
            lines.append(f"- Peers avg: **{ov['avg_change_pct']:+.2f}%**")
        if ov.get("nasdaq_change_pct") is not None:
            lines.append(f"- Nasdaq: **{ov['nasdaq_change_pct']:+.2f}%**")
        if ov.get("us10y_change_pct") is not None:
            lines.append(f"- US 10Y: **{ov['us10y_change_pct']:+.2f}%**")
        if ov.get("warning"):
            lines.append(f"- ⚠ {ov['warning']}")
        for lead in (ov.get("leads") or [])[:8]:
            lines.append(
                f"- {lead.get('label')} ({lead.get('yahoo')}): "
                f"{lead.get('change_pct'):+.2f}% [{lead.get('kind')}]"
            )

    social = record.get("social_sentiment")
    if social:
        lines += [
            "",
            "## Social sentiment (X / Weibo / forums)",
            f"- Tone: **{social.get('tone')}** "
            f"(bull {social.get('bullish_count')} / bear {social.get('bearish_count')} / "
            f"neutral {social.get('neutral_count')})",
        ]
        if social.get("note"):
            lines.append(f"- _{social['note']}_")
        for s in (social.get("items") or [])[:8]:
            lines.append(
                f"- [{s.get('platform')}|{s.get('sentiment')}] {s.get('title')}"
            )
            if s.get("url"):
                lines.append(f"  - {s['url']}")

    research = record.get("broker_research")
    if research:
        lines += [
            "",
            "## Broker research / PDFs",
            f"- Hits: {research.get('count')}",
        ]
        if research.get("note"):
            lines.append(f"- _{research['note']}_")
        for r in (research.get("items") or [])[:6]:
            hint = f" [{r['broker_hint']}]" if r.get("broker_hint") else ""
            lines.append(f"- {r.get('title')}{hint}")
            if r.get("url"):
                lines.append(f"  - {r['url']}")
            if r.get("pdf_excerpt"):
                lines.append(f"  - excerpt: {r['pdf_excerpt'][:280]}...")

    lines += [
        "",
        "## Likely reasons",
    ]
    for i, r in enumerate(a.get("likely_reasons") or [], 1):
        if isinstance(r, dict):
            claim = r.get("claim") or ""
            url = r.get("evidence_url") or ""
            src = r.get("source") or ""
            note = r.get("note") or ""
            conf = r.get("confidence") or ""
            lines.append(f"{i}. {claim}")
            meta = " | ".join(x for x in [src, conf, url] if x)
            if meta:
                lines.append(f"   - {meta}")
            if note:
                lines.append(f"   - {note}")
        else:
            lines.append(f"{i}. {r}")

    lines += [
        "",
        "## Short-term bias",
        f"- Bias: **{a.get('short_term_bias')}** (confidence: {a.get('confidence')})",
        f"- Action hint: `{a.get('action_hint')}` — advisory only, not a trade order",
        f"- Model: {a.get('model_used')}",
        "",
        a.get("rationale") or "",
        "",
        "## Unknown / unverified",
    ]
    for u in a.get("unknown_factors") or []:
        lines.append(f"- {u}")

    lines += ["", "## Future events that may matter"]
    for e in record.get("future_events") or []:
        lines.append(
            f"- `{e.get('date') or '?'}` [{e.get('kind')}] {e.get('title')}"
            + (f" — {e['detail']}" if e.get("detail") else "")
        )
    for note in a.get("event_impact_notes") or []:
        lines.append(f"- note: {note}")

    lines += [
        "",
        "## News / comments scraped",
    ]
    for n in record.get("news") or []:
        lines.append(f"- [{n.get('source')}] {n.get('title')}")
        if n.get("url"):
            lines.append(f"  - {n['url']}")

    lines += ["", f"_{record.get('disclaimer')}_", ""]
    return "\n".join(lines)


def save_report(record: dict[str, Any], output_dir: Path) -> tuple[Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    symbol = str(record["symbol"]).replace(".", "_")
    json_path = output_dir / f"{symbol}_{ts}.json"
    md_path = output_dir / f"{symbol}_{ts}.md"
    json_path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(render_markdown(record), encoding="utf-8")

    latest_json = output_dir / f"{symbol}_latest.json"
    latest_md = output_dir / f"{symbol}_latest.md"
    latest_json.write_text(json_path.read_text(encoding="utf-8"), encoding="utf-8")
    latest_md.write_text(md_path.read_text(encoding="utf-8"), encoding="utf-8")
    return json_path, md_path


def save_evaluation_bundle(
    records: list[dict[str, Any]],
    eval_root: Path,
    *,
    label: str,
) -> Path:
    """
    Freeze a dated bundle for later outcome scoring.
    Layout:
      evaluations/<timestamp>_<label>/
        manifest.json
        <SYMBOL>.json
        <SYMBOL>.md
        SCORECARD.md   # empty template for future evaluation
    """
    safe = re.sub(r"[^\w\-]+", "_", label.strip())[:60] or "run"
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    bundle = eval_root / f"{ts}_{safe}"
    bundle.mkdir(parents=True, exist_ok=True)

    entries: list[dict[str, Any]] = []
    for record in records:
        symbol = str(record["symbol"]).replace(".", "_")
        (bundle / f"{symbol}.json").write_text(
            json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (bundle / f"{symbol}.md").write_text(render_markdown(record), encoding="utf-8")
        a = record.get("analysis") or {}
        p = record.get("price") or {}
        entries.append(
            {
                "symbol": record.get("symbol"),
                "name": record.get("name"),
                "generated_at": record.get("generated_at"),
                "last": p.get("last"),
                "previous_close": p.get("previous_close"),
                "change_pct": p.get("change_pct"),
                "short_term_bias": a.get("short_term_bias"),
                "confidence": a.get("confidence"),
                "action_hint": a.get("action_hint"),
                "model_used": a.get("model_used"),
                "outcome": {
                    "checked_at": None,
                    "price_then": None,
                    "return_1d_pct": None,
                    "return_5d_pct": None,
                    "bias_was_correct": None,
                    "notes": "",
                },
            }
        )

    manifest = {
        "label": label,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "purpose": "Frozen prediction snapshot for later evaluation.",
        "entries": entries,
    }
    (bundle / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    scorecard = [
        f"# Scorecard — {label}",
        "",
        f"Created: {manifest['created_at']}",
        "",
        "Fill after 1d / 5d to judge whether bias/action_hint aged well.",
        "",
        "| Symbol | Bias | Action | Price@report | +1d % | +5d % | Correct? | Notes |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for e in entries:
        scorecard.append(
            f"| {e['symbol']} | {e['short_term_bias']} | {e['action_hint']} | "
            f"{e['last']} |  |  |  |  |"
        )
    scorecard += ["", ""]
    (bundle / "SCORECARD.md").write_text("\n".join(scorecard), encoding="utf-8")
    return bundle
