from __future__ import annotations

import argparse
from pathlib import Path

from .config import AGENT_ROOT, load_config
from .pipeline import print_results, run_pipeline
from .report import save_evaluation_bundle


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "HK stock volatility desk: detect big moves, scrape news, "
            "attribute reasons, short-term bias, future events."
        )
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Path to config.json (default: hk-stock-agent/config.json)",
    )
    parser.add_argument(
        "--symbol",
        action="append",
        default=[],
        help="Symbol to analyze (repeatable), e.g. --symbol 0700 --symbol 9988",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Analyze even if move is below trigger threshold",
    )
    parser.add_argument(
        "--no-save",
        action="store_true",
        help="Do not write reports under output/",
    )
    parser.add_argument(
        "--no-llm",
        action="store_true",
        help="Skip LLM; use heuristic attribution only",
    )
    parser.add_argument(
        "--eval",
        metavar="LABEL",
        default=None,
        help=(
            "Also freeze analyzed reports into evaluations/<timestamp>_<LABEL>/ "
            "with manifest + SCORECARD for later outcome checks"
        ),
    )
    args = parser.parse_args(argv)

    cfg = load_config(args.config)
    if args.no_llm:
        cfg.llm.enabled = False

    results = run_pipeline(
        cfg,
        symbols=args.symbol or None,
        force=args.force,
        save=not args.no_save,
    )
    print_results(results)

    analyzed = sum(1 for r in results if not r.skipped)
    skipped = sum(1 for r in results if r.skipped)
    print(f"Done. analyzed={analyzed} skipped={skipped} output={cfg.output_dir}")

    if args.eval:
        records = [r.record for r in results if r.record is not None]
        if not records:
            print("Eval archive skipped: no analyzed records.")
        else:
            bundle = save_evaluation_bundle(
                records,
                AGENT_ROOT / "evaluations",
                label=args.eval,
            )
            print(f"Evaluation bundle saved: {bundle}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
