from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


AGENT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = AGENT_ROOT / "config.json"
EXAMPLE_CONFIG_PATH = AGENT_ROOT / "config.example.json"


@dataclass
class WatchItem:
    symbol: str
    name: str = ""
    aliases: list[str] = field(default_factory=list)
    # HK | KS | KQ | US | ...  (ignored if symbol already has a Yahoo suffix)
    market: str = "HK"
    benchmark: str = ""  # optional per-name override, e.g. ^KS11
    topic_aliases: list[str] = field(default_factory=list)  # extra news search terms
    us_leads: list = field(default_factory=list)  # ADR / US peers for overnight
    peers: list[str] = field(default_factory=list)  # names/tickers for news hooks

    @property
    def yahoo(self) -> str:
        raw = self.symbol.strip().upper()
        if "." in raw:
            return raw
        market = (self.market or "HK").upper()
        if market == "HK":
            digits = "".join(c for c in raw if c.isdigit())
            if digits:
                # 00100 / 100 / 0100 all map to Yahoo 0100.HK
                return f"{int(digits):04d}.HK"
            return f"{raw}.HK"
        if market in {"KS", "KQ"}:
            return f"{raw.zfill(6)}.{market}"
        if market in {"US", "NYSE", "NASDAQ"}:
            return raw
        return f"{raw}.{market}"

    @property
    def display(self) -> str:
        label = self.name or self.symbol
        return f"{self.yahoo} ({label})"

    @property
    def is_hk(self) -> bool:
        return self.yahoo.endswith(".HK")


def _read_openclaw_deepseek_key() -> str:
    """Reuse the DeepSeek key already configured for OpenClaw, if present."""
    path = Path.home() / ".openclaw" / "openclaw.json"
    if not path.exists():
        return ""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        key = (
            data.get("models", {})
            .get("providers", {})
            .get("deepseek", {})
            .get("apiKey")
        )
        return str(key or "").strip()
    except Exception:
        return ""


@dataclass
class LlmConfig:
    base_url: str = "https://api.deepseek.com/v1"
    api_key_env: str = "DEEPSEEK_API_KEY"
    api_key_fallback: str = ""
    model: str = "deepseek-chat"
    timeout_seconds: int = 120
    enabled: bool = True
    use_openclaw_key: bool = True

    def api_key(self) -> str:
        env_key = (os.environ.get(self.api_key_env) or "").strip()
        if env_key:
            return env_key
        if self.api_key_fallback:
            return self.api_key_fallback
        if self.use_openclaw_key:
            oc_key = _read_openclaw_deepseek_key()
            if oc_key:
                return oc_key
        return ""


@dataclass
class AppConfig:
    watchlist: list[WatchItem]
    benchmark: str = "HSI"
    trigger_pct: float = 3.0
    relative_trigger_pct: float = 2.0
    news_limit: int = 20
    social_limit: int = 15
    research_limit: int = 8
    social_enabled: bool = True
    research_enabled: bool = True
    event_horizon_days: int = 60
    force_analyze_all: bool = False
    llm: LlmConfig = field(default_factory=LlmConfig)
    output_dir: Path = field(default_factory=lambda: AGENT_ROOT / "output")
    disclaimer: str = "Not investment advice."

    @property
    def benchmark_yahoo(self) -> str:
        return resolve_benchmark(self.benchmark)

    def benchmark_for(self, item: WatchItem) -> str:
        if item.benchmark:
            return resolve_benchmark(item.benchmark)
        # Sensible default by listing venue
        if item.yahoo.endswith(".KS") or item.yahoo.endswith(".KQ"):
            return "^KS11"
        if item.is_hk:
            return resolve_benchmark(self.benchmark or "HSI")
        return resolve_benchmark(self.benchmark or "HSI")


def resolve_benchmark(raw: str) -> str:
    b = (raw or "HSI").strip().upper()
    if b.endswith(".HK") or b.startswith("^"):
        return b
    aliases = {
        "HSI": "^HSI",
        "KOSPI": "^KS11",
        "KS11": "^KS11",
        "SPX": "^GSPC",
        "IXIC": "^IXIC",
    }
    return aliases.get(b, b)


def _as_watch(item: Any) -> WatchItem:
    if isinstance(item, str):
        # Allow "000660.KS" shorthand
        s = item.strip().upper()
        if "." in s:
            code, mkt = s.rsplit(".", 1)
            return WatchItem(symbol=code, market=mkt)
        return WatchItem(symbol=item)
    return WatchItem(
        symbol=str(item["symbol"]),
        name=str(item.get("name") or ""),
        aliases=[str(a) for a in item.get("aliases") or []],
        market=str(item.get("market") or "HK"),
        benchmark=str(item.get("benchmark") or ""),
        topic_aliases=[str(a) for a in item.get("topic_aliases") or []],
        us_leads=list(item.get("us_leads") or []),
        peers=[str(a) for a in item.get("peers") or []],
    )


def load_config(path: Path | None = None) -> AppConfig:
    cfg_path = path or DEFAULT_CONFIG_PATH
    if not cfg_path.exists():
        if EXAMPLE_CONFIG_PATH.exists():
            cfg_path = EXAMPLE_CONFIG_PATH
        else:
            raise FileNotFoundError(f"No config at {DEFAULT_CONFIG_PATH}")

    raw = json.loads(cfg_path.read_text(encoding="utf-8"))
    llm_raw = raw.get("llm") or {}
    out = raw.get("output_dir") or "output"
    out_path = Path(out)
    if not out_path.is_absolute():
        out_path = AGENT_ROOT / out_path

    return AppConfig(
        watchlist=[_as_watch(x) for x in raw.get("watchlist") or []],
        benchmark=str(raw.get("benchmark") or "HSI"),
        trigger_pct=float(raw.get("trigger_pct") or 3.0),
        relative_trigger_pct=float(raw.get("relative_trigger_pct") or 2.0),
        news_limit=int(raw.get("news_limit") or 20),
        social_limit=int(raw.get("social_limit") or 15),
        research_limit=int(raw.get("research_limit") or 8),
        social_enabled=bool(raw.get("social_enabled", True)),
        research_enabled=bool(raw.get("research_enabled", True)),
        event_horizon_days=int(raw.get("event_horizon_days") or 60),
        force_analyze_all=bool(raw.get("force_analyze_all") or False),
        llm=LlmConfig(
            base_url=str(llm_raw.get("base_url") or "https://api.deepseek.com/v1"),
            api_key_env=str(llm_raw.get("api_key_env") or "DEEPSEEK_API_KEY"),
            api_key_fallback=str(llm_raw.get("api_key_fallback") or ""),
            model=str(llm_raw.get("model") or "deepseek-chat"),
            timeout_seconds=int(llm_raw.get("timeout_seconds") or 120),
            enabled=bool(llm_raw.get("enabled", True)),
            use_openclaw_key=bool(llm_raw.get("use_openclaw_key", True)),
        ),
        output_dir=out_path,
        disclaimer=str(raw.get("disclaimer") or "Not investment advice."),
    )
