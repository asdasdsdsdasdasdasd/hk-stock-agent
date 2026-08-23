"""US overnight / ADR / sector leads that can invalidate Asia-close bias."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import yfinance as yf

from .config import WatchItem


@dataclass
class OvernightLead:
    label: str
    yahoo: str
    change_pct: float
    last: float
    previous_close: float
    kind: str = "peer"  # peer | adr | macro | sector

    def as_dict(self) -> dict:
        return {
            "label": self.label,
            "yahoo": self.yahoo,
            "change_pct": round(self.change_pct, 3),
            "last": self.last,
            "previous_close": self.previous_close,
            "kind": self.kind,
        }


# Always attach — Asia open cares about US risk tone.
MACRO_LEADS: list[tuple[str, str, str]] = [
    ("^IXIC", "Nasdaq", "macro"),
    ("^GSPC", "S&P 500", "macro"),
    ("^TNX", "US 10Y yield", "macro"),
    ("KWEB", "China Internet ETF", "sector"),
    ("FXI", "China Large-Cap ETF", "sector"),
    ("SOXX", "US Semis ETF", "sector"),
]

# Default ADR / peer map by normalized bare code (no leading zeros).
DEFAULT_LEADS: dict[str, list[tuple[str, str, str]]] = {
    "660": [  # SK hynix
        ("SKHY", "SK hynix ADR", "adr"),
        ("MU", "Micron", "peer"),
        ("WDC", "Western Digital", "peer"),
        ("STX", "Seagate", "peer"),
        ("SNDK", "SanDisk", "peer"),
    ],
    "700": [("TCEHY", "Tencent ADR", "adr"), ("BIDU", "Baidu", "peer")],
    "9988": [("BABA", "Alibaba ADR", "adr"), ("PDD", "PDD", "peer"), ("JD", "JD ADR", "peer")],
    "9618": [("JD", "JD ADR", "adr"), ("BABA", "Alibaba ADR", "peer"), ("PDD", "PDD", "peer")],
    "1810": [("XIACY", "Xiaomi OTC", "adr"), ("BABA", "Alibaba ADR", "peer")],
    "1211": [
        ("BYDDY", "BYD ADR", "adr"),
        ("TSLA", "Tesla", "peer"),
        ("LI", "Li Auto", "peer"),
        ("XPEV", "XPeng", "peer"),
        ("NIO", "NIO", "peer"),
    ],
    "3690": [("BABA", "Alibaba ADR", "peer"), ("JD", "JD ADR", "peer"), ("PDD", "PDD", "peer")],
    "9880": [("SOXX", "US Semis ETF", "sector"), ("BOTZ", "Robotics ETF", "sector")],
    "100": [  # MiniMax
        ("NVDA", "Nvidia", "peer"),
        ("MSFT", "Microsoft", "peer"),
        ("BABA", "Alibaba ADR", "peer"),
        ("SOXX", "US Semis ETF", "sector"),
        ("KWEB", "China Internet ETF", "sector"),
    ],
}


def _bare_code(item: WatchItem) -> str:
    return item.symbol.strip().upper().split(".")[0].lstrip("0") or "0"


def _quote_chg(yahoo: str, label: str, kind: str) -> Optional[OvernightLead]:
    try:
        t = yf.Ticker(yahoo)
        fi = t.fast_info
        last = getattr(fi, "last_price", None)
        prev = getattr(fi, "previous_close", None)
        if last is None or prev is None or float(prev) == 0:
            return None
        last_f, prev_f = float(last), float(prev)
        return OvernightLead(
            label=label,
            yahoo=yahoo,
            change_pct=((last_f - prev_f) / prev_f) * 100.0,
            last=last_f,
            previous_close=prev_f,
            kind=kind,
        )
    except Exception:
        return None


def fetch_macro_context() -> list[OvernightLead]:
    out: list[OvernightLead] = []
    for yahoo, label, kind in MACRO_LEADS:
        lead = _quote_chg(yahoo, label, kind)
        if lead:
            out.append(lead)
    return out


def fetch_overnight_leads(item: WatchItem) -> list[OvernightLead]:
    """
    Collect US-listed ADRs / peers for this name.
    Config `us_leads` overrides / extends defaults (list of yahoo symbols or {yahoo,label}).
    """
    out: list[OvernightLead] = []
    seen: set[str] = set()

    def add(yahoo: str, label: str, kind: str) -> None:
        key = yahoo.upper()
        if key in seen:
            return
        lead = _quote_chg(yahoo, label, kind)
        if lead is None:
            return
        seen.add(key)
        out.append(lead)

    # Config-specified leads first
    for raw in item.us_leads or []:
        if isinstance(raw, str):
            add(raw, raw, "peer")
        elif isinstance(raw, dict):
            add(
                str(raw.get("yahoo") or raw.get("symbol") or ""),
                str(raw.get("label") or raw.get("yahoo") or ""),
                str(raw.get("kind") or "peer"),
            )

    # Built-in map
    for yahoo, label, kind in DEFAULT_LEADS.get(_bare_code(item), []):
        add(yahoo, label, kind)

    return out


def summarize_leads(
    leads: list[OvernightLead],
    *,
    macro: Optional[list[OvernightLead]] = None,
    name: str = "",
) -> Optional[dict]:
    """
    Build overnight context. Always useful when macro is present even if no peers.
    """
    macro = macro or []
    all_leads = list(leads) + [m for m in macro if m.yahoo not in {x.yahoo for x in leads}]
    if not all_leads:
        return None

    peers = [x for x in leads if x.kind in {"peer", "adr", "sector"}]
    adrs = [x for x in leads if x.kind == "adr"]
    peer_avg = (sum(x.change_pct for x in peers) / len(peers)) if peers else None
    adr_chg = adrs[0].change_pct if adrs else None
    nasdaq = next((x for x in macro if x.yahoo == "^IXIC"), None)
    tnx = next((x for x in macro if x.yahoo == "^TNX"), None)

    # Signal strength for Asia open
    signal = "neutral"
    drive = peer_avg if peer_avg is not None else (nasdaq.change_pct if nasdaq else 0.0)
    if adr_chg is not None and abs(adr_chg) >= abs(drive or 0):
        drive = adr_chg
    if drive is not None:
        if drive <= -3:
            signal = "risk_off_hard"
        elif drive <= -1:
            signal = "risk_off"
        elif drive >= 3:
            signal = "risk_on_hard"
        elif drive >= 1:
            signal = "risk_on"

    worst = min(all_leads, key=lambda x: x.change_pct)
    best = max(all_leads, key=lambda x: x.change_pct)

    warning = None
    if signal in {"risk_off_hard", "risk_off"}:
        bits = []
        if adr_chg is not None:
            bits.append(f"ADR {adr_chg:+.2f}%")
        if peer_avg is not None:
            bits.append(f"peers avg {peer_avg:+.2f}%")
        if nasdaq:
            bits.append(f"Nasdaq {nasdaq.change_pct:+.2f}%")
        if tnx:
            bits.append(f"10Y {tnx.change_pct:+.2f}%")
        warning = (
            f"US overnight RISK-OFF for {name or 'name'}: "
            + ", ".join(bits)
            + ". Asia-close bullish bias may be OBSOLETE for next session."
        )
    elif signal in {"risk_on_hard", "risk_on"}:
        warning = (
            f"US overnight RISK-ON (drive {drive:+.2f}%). "
            "Asia-close bearish bias may be stale."
        )

    return {
        "signal": signal,
        "drive_change_pct": round(drive, 3) if drive is not None else None,
        "avg_change_pct": round(peer_avg, 3) if peer_avg is not None else None,
        "adr_change_pct": round(adr_chg, 3) if adr_chg is not None else None,
        "nasdaq_change_pct": round(nasdaq.change_pct, 3) if nasdaq else None,
        "us10y_change_pct": round(tnx.change_pct, 3) if tnx else None,
        "worst": worst.as_dict(),
        "best": best.as_dict(),
        "leads": [x.as_dict() for x in leads],
        "macro": [x.as_dict() for x in macro],
        "warning": warning,
    }
