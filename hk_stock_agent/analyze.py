from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Optional

from openai import OpenAI

from .config import LlmConfig
from .events import FutureEvent
from .news import NewsItem
from .prices import MoveEvent


@dataclass
class Analysis:
    likely_reasons: list[dict[str, Any]]
    short_term_bias: str  # bullish | bearish | neutral
    confidence: str  # low | medium | high
    rationale: str
    action_hint: str  # hold | reduce | add | wait — advisory only
    unknown_factors: list[str] = field(default_factory=list)
    event_impact_notes: list[str] = field(default_factory=list)
    model_used: str = "heuristic"
    raw_model_text: str = ""

    def as_dict(self) -> dict:
        return {
            "likely_reasons": self.likely_reasons,
            "short_term_bias": self.short_term_bias,
            "confidence": self.confidence,
            "rationale": self.rationale,
            "action_hint": self.action_hint,
            "unknown_factors": self.unknown_factors,
            "event_impact_notes": self.event_impact_notes,
            "model_used": self.model_used,
        }


def _heuristic(move: MoveEvent, news: list[NewsItem], events: list[FutureEvent]) -> Analysis:
    q = move.quote
    reasons: list[dict[str, Any]] = []
    for n in news[:5]:
        reasons.append(
            {
                "claim": n.title,
                "evidence_url": n.url,
                "source": n.source,
                "confidence": "low",
                "note": "Headline correlation only — not verified causation.",
            }
        )

    if not reasons:
        reasons.append(
            {
                "claim": "No clear public headline found for this move",
                "evidence_url": "",
                "source": "none",
                "confidence": "low",
                "note": "May be flow-driven, peer contagion, or following the index.",
            }
        )

    if move.benchmark_change_pct is not None and abs(q.change_pct) > 0:
        same_sign = (q.change_pct >= 0) == (move.benchmark_change_pct >= 0)
        if same_sign and abs(move.relative_change_pct or 0) < 1.5:
            reasons.insert(
                0,
                {
                    "claim": f"Likely following market ({move.benchmark_change_pct:+.2f}% bench)",
                    "evidence_url": "",
                    "source": "price",
                    "confidence": "medium",
                    "note": "Stock moved with the index; idiosyncratic news may be secondary.",
                },
            )

    if q.change_pct <= -3:
        bias, hint = "bearish", "wait"
    elif q.change_pct >= 3:
        bias, hint = "bullish", "wait"
    else:
        bias, hint = "neutral", "hold"

    event_notes = []
    for e in events[:6]:
        if e.kind in {"earnings", "dividend"}:
            event_notes.append(f"{e.date or '?'}: {e.title} — expect volatility into the print.")
        else:
            event_notes.append(f"{e.date or '?'}: {e.title}")

    return Analysis(
        likely_reasons=reasons,
        short_term_bias=bias,
        confidence="low",
        rationale=(
            f"{q.symbol} {q.change_pct:+.2f}% vs prev close {q.previous_close:.3f} → {q.last:.3f}. "
            "Heuristic path (LLM unavailable or disabled): treat as situational briefing only."
        ),
        action_hint=hint,
        unknown_factors=[
            "Order-flow / block trades not visible in public headlines",
            "Rumor quality unknown without primary-source confirmation",
        ],
        event_impact_notes=event_notes,
        model_used="heuristic",
    )


def _extract_json(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, flags=re.S)
        if not m:
            raise
        return json.loads(m.group(0))


def _llm_analyze(
    move: MoveEvent,
    news: list[NewsItem],
    events: list[FutureEvent],
    llm: LlmConfig,
    overnight: Optional[dict] = None,
    social: Optional[dict] = None,
    research: Optional[dict] = None,
) -> Analysis:
    q = move.quote
    payload = {
        "symbol": q.symbol,
        "name": q.name,
        "last": q.last,
        "previous_close": q.previous_close,
        "change_pct": q.change_pct,
        "benchmark_change_pct": move.benchmark_change_pct,
        "relative_change_pct": move.relative_change_pct,
        "trigger_reasons": move.reasons,
        "news": [n.as_dict() for n in news],
        "future_events": [e.as_dict() for e in events],
        "us_overnight_leads": overnight,
        "social_sentiment": social,
        "broker_research": research,
    }

    system = (
        "You are a skeptical equity desk analyst (HK / KR). "
        "Never invent facts. Every claimed reason MUST cite an evidence_url from the provided news/social/research, "
        "or explicitly say the reason is unverified / market-flow / overnight-lead / social-noise. "
        "us_overnight_leads is CRITICAL for the NEXT Asia session when present: "
        "if signal is risk_off_hard / risk_off, or adr_change_pct / avg_change_pct <= -3, "
        "you MUST NOT keep a bullish bias just because Asia already closed green — "
        "prefer bearish / reduce / wait. "
        "if signal is risk_on_hard, overweight that similarly. "
        "Always mention overnight ADR/peers/Nasdaq/10Y when provided. "
        "social_sentiment is retail color (X/Weibo/forums) — use as secondary signal, "
        "never override hard overnight dumps or audited earnings. "
        "broker_research may include PDF excerpts — extract rating/target if present, "
        "note if paywalled/absent. "
        "Do NOT give price targets of your own. "
        "short_term_bias must be one of: bullish, bearish, neutral. "
        "confidence must be one of: low, medium, high. "
        "action_hint must be one of: hold, reduce, add, wait. "
        "Prefer wait/hold when evidence is thin. "
        "Reply with JSON only."
    )
    user = (
        "Analyze this stock and return JSON with keys:\n"
        "likely_reasons: [{claim, evidence_url, source, confidence, note}],\n"
        "short_term_bias, confidence, rationale, action_hint,\n"
        "unknown_factors: [str], event_impact_notes: [str].\n\n"
        f"DATA:\n{json.dumps(payload, ensure_ascii=False, indent=2)}"
    )

    client = OpenAI(
        base_url=llm.base_url,
        api_key=llm.api_key(),
        timeout=llm.timeout_seconds,
    )
    resp = client.chat.completions.create(
        model=llm.model,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        temperature=0.2,
    )
    text = resp.choices[0].message.content or ""
    data = _extract_json(text)

    bias = str(data.get("short_term_bias") or "neutral").lower()
    if bias not in {"bullish", "bearish", "neutral"}:
        bias = "neutral"
    conf = str(data.get("confidence") or "low").lower()
    if conf not in {"low", "medium", "high"}:
        conf = "low"
    hint = str(data.get("action_hint") or "wait").lower()
    if hint not in {"hold", "reduce", "add", "wait"}:
        hint = "wait"

    reasons = data.get("likely_reasons") or []
    if not isinstance(reasons, list):
        reasons = []

    return Analysis(
        likely_reasons=reasons,
        short_term_bias=bias,
        confidence=conf,
        rationale=str(data.get("rationale") or ""),
        action_hint=hint,
        unknown_factors=[str(x) for x in (data.get("unknown_factors") or [])],
        event_impact_notes=[str(x) for x in (data.get("event_impact_notes") or [])],
        model_used=llm.model,
        raw_model_text=text,
    )


def _overnight_hard_off(overnight: Optional[dict]) -> bool:
    if not overnight:
        return False
    if str(overnight.get("signal") or "") == "risk_off_hard":
        return True
    for key in ("avg_change_pct", "adr_change_pct", "drive_change_pct"):
        val = overnight.get(key)
        if val is not None and float(val) <= -3:
            return True
    return False


def analyze_move(
    move: MoveEvent,
    news: list[NewsItem],
    events: list[FutureEvent],
    llm: LlmConfig,
    overnight: Optional[dict] = None,
    social: Optional[dict] = None,
    research: Optional[dict] = None,
) -> Analysis:
    if not llm.enabled:
        base = _heuristic(move, news, events)
        if _overnight_hard_off(overnight):
            base.short_term_bias = "bearish"
            base.confidence = "high"
            base.action_hint = "reduce"
            base.rationale = (overnight or {}).get("warning", "") + " " + base.rationale
            base.model_used = "heuristic+us-overnight"
        return base
    if not llm.api_key():
        fallback = _heuristic(move, news, events)
        fallback.rationale = (
            "No DeepSeek API key (set DEEPSEEK_API_KEY or configure "
            "~/.openclaw/openclaw.json). " + fallback.rationale
        )
        fallback.model_used = "heuristic(missing-api-key)"
        return fallback
    try:
        return _llm_analyze(
            move,
            news,
            events,
            llm,
            overnight=overnight,
            social=social,
            research=research,
        )
    except Exception as exc:
        fallback = _heuristic(move, news, events)
        if _overnight_hard_off(overnight):
            fallback.short_term_bias = "bearish"
            fallback.action_hint = "reduce"
            fallback.confidence = "medium"
            fallback.rationale = (overnight or {}).get("warning", "") + " " + fallback.rationale
        fallback.rationale = (
            f"LLM failed ({exc}); fell back to heuristic. " + fallback.rationale
        )
        fallback.model_used = f"heuristic(fallback after {type(exc).__name__})"
        return fallback
