"""CLI entrypoint for Xestal Global Alpha."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from typing import List

from src.config import PRESETS, Settings
from src.pipeline import run_pipeline
from src.secrets_helper import install_log_redaction_filter


def _horizon_arg(raw: str) -> int:
    try:
        val = int(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Horizon must be an integer between 1 and 20.") from exc
    if val < 1 or val > 20:
        raise argparse.ArgumentTypeError(f"Horizon must be between 1 and 20 (got {val}).")
    return val


def _parse_args(argv: List[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="xestal-global-alpha",
        description="100% free-first global stock, ETF, and crypto sentiment + leak-free n+1 forecasting platform.",
    )
    src = parser.add_mutually_exclusive_group()
    src.add_argument(
        "--tickers",
        type=str,
        help='Comma-separated Yahoo symbols or company names, e.g. "AAPL,RELIANCE.NS,0700.HK,005930.KS,BTC-USD"',
    )
    src.add_argument(
        "--preset",
        choices=sorted(PRESETS.keys()),
        default="global_mix",
        help="Built-in global universe preset (default: global_mix).",
    )
    parser.add_argument("--interval", choices=("1d", "1h"), default="1d", help="Bar interval (default: 1d).")
    parser.add_argument(
        "--horizon",
        type=_horizon_arg,
        default=1,
        help="Forecast horizon from 1 to 20 trading days (1d) or bars (1h) (default: 1).",
    )
    parser.add_argument("--mode", choices=("live", "cached"), default="live", help="Data mode (default: live).")
    parser.add_argument("--skip-sentiment", action="store_true", help="Skip Hugging Face models for fast technical iteration.")
    parser.add_argument("--use-apify", action="store_true", help="Enable optional Apify Actor plug-in (requires .env keys).")
    parser.add_argument("--use-exa", action="store_true", help="Enable optional Exa.ai plug-in (requires .env key).")
    parser.add_argument("--serve", action="store_true", help="Launch the interactive local Institutional Web UI on http://127.0.0.1:8000.")
    parser.add_argument("--port", type=int, default=8000, help="Port for --serve (default: 8000).")
    parser.add_argument("--check-secrets", action="store_true", help="Print masked secret availability & source tags only (no values/lengths/prefixes).")
    parser.add_argument("--verbose", action="store_true", help="Enable verbose debug logging.")
    return parser.parse_args(argv)


def main(argv: List[str] | None = None) -> int:
    args = _parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%H:%M:%S",
    )
    settings = Settings.from_env()
    install_log_redaction_filter((settings.apify_token, settings.exa_api_key))

    if args.check_secrets:
        print(json.dumps(settings.secret_status(), indent=2))
        return 0

    if args.serve:
        import uvicorn

        uvicorn.run("src.server:app", host="127.0.0.1", port=args.port, reload=False)
        return 0

    if args.tickers:
        tickers = [t.strip() for t in args.tickers.split(",") if t.strip()]
    else:
        tickers = list(PRESETS[args.preset])

    result = run_pipeline(
        tickers,
        interval=args.interval,
        horizon=args.horizon,
        mode=args.mode,
        skip_sentiment=args.skip_sentiment,
        use_apify=args.use_apify,
        use_exa=args.use_exa,
    )

    manifest = result["manifest"]
    summary = result["summary_df"]
    print("\n=== Xestal Global Alpha Run Complete ===")
    print(f"Run Slug    : {manifest['run_slug']}")
    h_lbl = manifest.get("horizon_label") or f"+{manifest.get('horizon', 1)}{'d' if manifest.get('interval') == '1d' else 'h'}"
    print(f"Horizon     : {h_lbl} ({manifest.get('interval')})")
    print(f"Source Tier : {manifest['source_tier']}")
    print(f"Report HTML : {result['report_path']}")
    print(f"Data Dir    : {result['data_dir']}")
    print(f"Plugins     : {manifest['optional_plugins']}")
    print(f"Sent Models : {manifest['sentiment_models']}")
    if not summary.empty:
        if "model_status" in summary.columns:
            bad = summary[summary["model_status"] != "ok"]
            for _, br in bad.iterrows():
                print(f"[WARN] {br['ticker']} ({br['model_status']}): {br.get('status_message', '')}")
        cols = [
            "ticker",
            "currency",
            "horizon_label",
            "last_close",
            "pred_close",
            "pred_ret_pct",
            "oos_delta_rmse_vs_naive_pct",
            "oos_roc_auc",
            "oos_balanced_acc",
            "oos_spearman_ic",
            "sent_coverage_pct",
            "position",
        ]
        cols_present = [c for c in cols if c in summary.columns]
        print("\n" + summary[cols_present].to_string(index=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
