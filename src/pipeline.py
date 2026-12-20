"""End-to-end pipeline orchestrator writing isolated runs under data/runs/ and reports/runs/."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional

import numpy as np
import pandas as pd

from src.analytics import build_ticker_analytics
from src.config import DATA_RUNS_DIR, REPORTS_RUNS_DIR, Settings, ensure_dirs
from src.features import build_feature_frame
from src.ingestion.news_free import collect_free_news
from src.ingestion.prices import fetch_ohlcv
from src.ingestion.social_optional import collect_optional_sources, determine_source_tier
from src.model import run_walk_forward_modeling, validate_horizon
from src.report import generate_html_report
from src.resolver import resolve_many, resolve_symbol
from src.secrets_helper import install_log_redaction_filter, redact_sensitive_text
from src.sentiment import score_items
from src.utils import make_run_slug, sanitize_http_url, write_json
from src.validator import validate_and_deduplicate_items

logger = logging.getLogger(__name__)

ProgressCB = Callable[[str, int, str], None]
LogCB = Callable[[str, str], None]


def _clean_float(val, digits: int = 6) -> Optional[float]:
    if val is None or (isinstance(val, float) and (np.isnan(val) or np.isinf(val))):
        return None
    try:
        f = float(val)
        return None if (np.isnan(f) or np.isinf(f)) else round(f, digits)
    except Exception:
        return None


def _serialize_ohlcv_tail(ohlcv: pd.DataFrame, feat_df: pd.DataFrame, tail_n: int = 120) -> List[Dict]:
    if ohlcv is None or ohlcv.empty:
        return []
    sub = ohlcv.tail(tail_n)
    ftail = feat_df.reindex(sub.index) if (feat_df is not None and not feat_df.empty) else pd.DataFrame(index=sub.index)
    rows: List[Dict] = []
    for ts, r in sub.iterrows():
        fr = ftail.loc[ts] if ts in ftail.index else {}
        sent_val = fr.get("sent_roll_6b") if hasattr(fr, "get") else None
        post_cnt = fr.get("sent_post_count") if hasattr(fr, "get") else 0
        rows.append(
            {
                "ts": pd.Timestamp(ts).tz_convert("UTC").strftime("%Y-%m-%dT%H:%M:%SZ")
                if pd.Timestamp(ts).tzinfo is not None
                else pd.Timestamp(ts, tz="UTC").strftime("%Y-%m-%dT%H:%M:%SZ"),
                "open": _clean_float(r.get("Open"), 4),
                "high": _clean_float(r.get("High"), 4),
                "low": _clean_float(r.get("Low"), 4),
                "close": _clean_float(r.get("Close"), 4),
                "volume": _clean_float(r.get("Volume"), 0),
                "sent_roll_6b": _clean_float(sent_val, 4) if sent_val is not None else 0.0,
                "sent_post_count": int(post_cnt) if (post_cnt is not None and pd.notna(post_cnt)) else 0,
            }
        )
    return rows


def _serialize_oos_series(oos_df: pd.DataFrame) -> List[Dict]:
    if oos_df is None or oos_df.empty:
        return []
    rows: List[Dict] = []
    for _, r in oos_df.iterrows():
        ts = pd.Timestamp(r["timestamp_utc"])
        ts_str = (
            ts.tz_convert("UTC").strftime("%Y-%m-%dT%H:%M:%SZ")
            if ts.tzinfo is not None
            else ts.tz_localize("UTC").strftime("%Y-%m-%dT%H:%M:%SZ")
        )
        rows.append(
            {
                "ts": ts_str,
                "fold": int(r["fold"]),
                "current_close": _clean_float(r["current_close"], 4),
                "actual_close": _clean_float(r["actual_close"], 4),
                "pred_close_best": _clean_float(r["pred_close_best"], 4),
                "actual_ret": _clean_float(r["actual_ret"], 6),
                "pred_ret_best": _clean_float(r["pred_ret_best"], 6),
                "actual_excess_ret": _clean_float(r["actual_excess_ret"], 6),
                "pred_excess_ridge": _clean_float(r["pred_excess_ridge"], 6),
                "actual_dir": int(r["actual_dir"]),
                "prob_up_best": _clean_float(r["prob_up_best"], 4),
            }
        )
    return rows


def _serialize_after_hours(ah_df: pd.DataFrame, limit: int = 20) -> List[Dict]:
    if ah_df is None or ah_df.empty:
        return []
    out: List[Dict] = []
    for _, r in ah_df.sort_values("published_utc", ascending=False).head(limit).iterrows():
        out.append(
            {
                "ticker": str(r.get("ticker", "")),
                "source": str(r.get("source", "")),
                "source_type": str(r.get("source_type", "news")),
                "publisher": str(r.get("publisher") or r.get("source") or ""),
                "title": str(r.get("title", ""))[:220],
                "url": sanitize_http_url(str(r.get("url") or "") if pd.notna(r.get("url")) else "") or "",
                "published_utc": str(r.get("published_utc", ""))[:19],
                "timestamp_precision": str(r.get("timestamp_precision", "exact")),
                "sentiment": _clean_float(r.get("effective_sentiment"), 3),
                "likes": int(r["likes"]) if pd.notna(r.get("likes")) else None,
                "views": int(r["views"]) if pd.notna(r.get("views")) else None,
                "author_followers": int(r["author_followers"]) if pd.notna(r.get("author_followers")) else None,
            }
        )
    return out


def run_pipeline(
    raw_tickers: List[str],
    *,
    interval: str = "1d",
    horizon: int = 1,
    mode: str = "live",
    skip_sentiment: bool = False,
    use_apify: bool = False,
    use_exa: bool = False,
    settings: Optional[Settings] = None,
    progress_cb: Optional[ProgressCB] = None,
    log_cb: Optional[LogCB] = None,
) -> Dict:
    """Execute complete leak-free global research, modeling, and reporting run."""
    ensure_dirs()
    horizon = validate_horizon(horizon)
    horizon_unit = "d" if interval == "1d" else "h"
    horizon_label = f"+{horizon}{horizon_unit}"
    cfg = settings if settings is not None else Settings.from_env()
    secret_tuple = (cfg.apify_token, cfg.exa_api_key)
    install_log_redaction_filter(secret_tuple)
    offline = mode == "cached"

    def _emit_stage(stage: str, pct: int, msg: str) -> None:
        safe_msg = redact_sensitive_text(msg, secret_tuple)
        logger.info(safe_msg)
        if progress_cb:
            progress_cb(stage, pct, safe_msg)
        if log_cb:
            log_cb("INFO", f"[{stage}] {safe_msg}")

    def _emit_warn(msg: str) -> None:
        safe_msg = redact_sensitive_text(msg, secret_tuple)
        logger.warning(safe_msg)
        if log_cb:
            log_cb("WARN", safe_msg)

    _emit_stage("resolve", 5, f"Resolving {len(raw_tickers)} input symbol(s) (mode={mode})...")
    assets = resolve_many(raw_tickers, offline=offline)
    if not assets:
        raise ValueError("No valid tickers resolved.")

    run_slug = make_run_slug([a.ticker for a in assets], interval, horizon)
    data_out = DATA_RUNS_DIR / run_slug
    rep_out = REPORTS_RUNS_DIR / run_slug
    data_out.mkdir(parents=True, exist_ok=True)
    rep_out.mkdir(parents=True, exist_ok=True)

    pd.DataFrame([a.model_dump() for a in assets]).to_csv(data_out / "resolved_assets.csv", index=False)

    # Fetch unique benchmark indices once
    _emit_stage("prices", 18, f"Fetching OHLCV prices & benchmarks ({interval})...")
    unique_benchmarks = sorted({a.benchmark_index for a in assets})
    bench_map: Dict[str, tuple[pd.DataFrame, str, bool]] = {}
    for bsym in unique_benchmarks:
        b_meta = resolve_symbol(bsym, offline=True)
        bdf, b_audit = fetch_ohlcv(bsym, interval=interval, mode=mode)
        bench_map[bsym] = (bdf, b_meta.timezone, b_meta.is_crypto)
        _emit_stage("prices", 22, f"Benchmark {bsym}: {len(bdf)} bars ({b_audit.get('source')})")

    # Fetch OHLCV for each target asset
    ohlcv_by_ticker: Dict[str, pd.DataFrame] = {}
    price_audits: Dict[str, Dict] = {}
    for asset in assets:
        df, audit = fetch_ohlcv(asset.ticker, interval=interval, mode=mode)
        if df.empty:
            _emit_warn(f"Skipping {asset.ticker} — no OHLCV data returned ({audit.get('error', 'empty')}).")
            continue
        ohlcv_by_ticker[asset.ticker] = df
        price_audits[asset.ticker] = audit

    active_assets = [a for a in assets if a.ticker in ohlcv_by_ticker]
    if not active_assets:
        raise RuntimeError("No market price series could be retrieved for any requested ticker.")

    # Free zero-key news & filings
    _emit_stage("news_free", 36, f"Collecting free news & filings for {len(active_assets)} asset(s)...")
    free_items, free_source_counts = collect_free_news(
        active_assets, mode=mode, sec_user_agent=cfg.sec_user_agent
    )

    # Optional plug-ins (Apify / Exa) — obey mode='cached' (0 network / 0 credits)
    _emit_stage("optional", 48, "Running optional social/news plug-ins...")
    opt_items, opt_status = collect_optional_sources(
        active_assets, cfg, mode=mode, use_apify=use_apify, use_exa=use_exa
    )

    _emit_stage("validate", 56, "Validating schema, UTC normalization (+24h shift), spam & dedup...")
    valid_items, val_stats = validate_and_deduplicate_items(free_items + opt_items)
    source_tier = determine_source_tier(valid_items)
    _emit_stage(
        "validate",
        60,
        f"Validated {val_stats['valid_count']} items (raw={val_stats['raw_count']}, dupes={val_stats['dropped_dupes']}, spam={val_stats['dropped_spam']}, tier={source_tier})",
    )

    # Multilingual sequential CPU sentiment scoring
    if skip_sentiment:
        _emit_stage("sentiment", 68, "Sentiment scoring skipped (--skip-sentiment).")
    else:
        _emit_stage("sentiment", 66, f"Scoring {len(valid_items)} items sequentially on CPU (EN/KO/Multi)...")
    scored_df, model_status = score_items(valid_items, skip_sentiment=skip_sentiment)
    scored_df.to_csv(data_out / "scored_items.csv", index=False)

    summary_rows: List[Dict] = []
    forecast_rows: List[Dict] = []
    after_hours_frames: List[pd.DataFrame] = []
    oos_metrics_all: Dict[str, Dict] = {}
    bundle_by_ticker: Dict[str, Dict] = {}
    ui_ticker_artifacts: Dict[str, Dict] = {}

    _emit_stage("modeling", 78, f"Building leak-free features & running purged walk-forward CV ({len(active_assets)} assets)...")
    for idx_a, asset in enumerate(active_assets):
        tk = asset.ticker
        ohlcv = ohlcv_by_ticker[tk]
        bench_df, bench_tz, bench_is_crypto = bench_map.get(asset.benchmark_index, (pd.DataFrame(), "UTC", False))

        feat_df, ah_df = build_feature_frame(
            asset,
            ohlcv,
            bench_df,
            scored_df,
            interval=interval,
            horizon=horizon,
            bench_tz=bench_tz,
            bench_is_crypto=bench_is_crypto,
        )
        if not ah_df.empty:
            after_hours_frames.append(ah_df)

        mr = run_walk_forward_modeling(feat_df, ticker=tk, horizon=horizon, n_splits=5)
        an = build_ticker_analytics(
            ticker=tk,
            ohlcv=ohlcv,
            feat_df=feat_df,
            scored_items=scored_df,
            after_hours_df=ah_df,
            model_result=mr,
        )
        nf = mr["next_forecast"]

        oos_metrics_all[tk] = {
            "status": mr["status"],
            "status_message": mr.get("status_message", ""),
            "horizon": horizon,
            "n_trainable": mr["n_trainable"],
            "n_oos": mr.get("n_oos", 0),
            "sent_coverage_pct": mr["sent_coverage_pct"],
            "fold_bounds": mr.get("fold_bounds", []),
            "regression_metrics": mr["regression_metrics"],
            "classification_metrics": mr["classification_metrics"],
        }
        if mr["status"] != "ok":
            _emit_warn(f"{tk}: {mr.get('status_message') or mr['status']}")

        forecast_row = {
            "ticker": tk,
            "asset_name": asset.asset_name,
            "exchange_label": asset.exchange_label,
            "currency": asset.currency,
            "horizon_bars": horizon,
            "horizon_label": horizon_label,
            "interval": interval,
            "model_status": mr["status"],
            "status_message": mr.get("status_message", ""),
            "last_bar_utc": nf.get("last_bar_utc", str(ohlcv.index[-1])),
            "last_close": nf["last_close"],
            "pred_close": nf["pred_close"],
            "pred_ret_pct": nf["pred_ret_pct"],
            "band_low": nf["band_low"],
            "band_high": nf["band_high"],
            "oos_rmse_band": nf.get("oos_rmse_band", 0.0),
            "prob_up": nf["prob_up"],
            "best_reg_model": nf["best_reg_model"],
            "best_clf_model": nf["best_clf_model"],
            "after_hours_count": an["after_hours_count"],
            "after_hours_mean_sent": an["after_hours_mean_sent"],
            "source_tier": source_tier,
            "position": an["position"],
        }
        forecast_rows.append(forecast_row)

        summary_rows.append(
            {
                **forecast_row,
                "benchmark_index": asset.benchmark_index,
                "timezone": asset.timezone,
                "resolution_note": asset.resolution_note,
                "bars_clean": len(ohlcv),
                "bench_available": bool(nf.get("bench_available", False)),
                "sent_coverage_pct": mr["sent_coverage_pct"],
                "oos_price_rmse_pct": nf.get("oos_price_rmse_pct", 0.0),
                "oos_delta_rmse_vs_naive_pct": nf.get("oos_delta_rmse_vs_naive_pct", 0.0),
                "oos_mae_native": nf.get("oos_mae_native", 0.0),
                "oos_scale_sanity_1_minus_mape_pct": nf.get("oos_scale_sanity_1_minus_mape_pct", 0.0),
                "oos_spearman_ic": nf.get("oos_spearman_ic", 0.0),
                "oos_roc_auc": nf.get("oos_roc_auc", 0.5),
                "oos_balanced_acc": nf.get("oos_balanced_acc", 0.5),
                "oos_brier": nf.get("oos_brier", 0.25),
                "oos_log_loss": nf.get("oos_log_loss", 0.6931),
                "majority_brier": nf.get("majority_brier", 0.25),
                "majority_log_loss": nf.get("majority_log_loss", 0.6931),
                "oos_calib_gap": nf.get("oos_calib_gap", 0.0),
                "excess_delta_rmse_pct": nf.get("excess_delta_rmse_pct", 0.0),
                "excess_roc_auc": nf.get("excess_roc_auc", 0.5),
                "excess_spearman_ic": nf.get("excess_spearman_ic", 0.0),
                "rsi_14": an["rsi_14"],
                "rsi_regime": an["rsi_regime"],
                "atr_14_pct": an["atr_14_pct"],
                "S2": an["pivots"]["S2"],
                "S1": an["pivots"]["S1"],
                "P": an["pivots"]["P"],
                "R1": an["pivots"]["R1"],
                "R2": an["pivots"]["R2"],
                "swing_low": an["swings"]["swing_low"],
                "swing_high": an["swings"]["swing_high"],
                "divergence_badge": an["divergence_badge"],
                "position_reason": an["position_reason"],
            }
        )

        bundle_by_ticker[tk] = {
            "asset": asset,
            "ohlcv": ohlcv,
            "feat_df": feat_df,
            "model": mr,
            "analytics": an,
        }
        ui_ticker_artifacts[tk] = {
            "ohlcv_tail": _serialize_ohlcv_tail(ohlcv, feat_df, tail_n=120),
            "oos_series": _serialize_oos_series(mr.get("oos_predictions")),
            "analytics": an,
            "after_hours_items": _serialize_after_hours(ah_df, limit=20),
        }
        pct_now = 78 + int(((idx_a + 1) / max(len(active_assets), 1)) * 12)
        _emit_stage("modeling", pct_now, f"Modeled {tk} ({mr['status']}, n_oos={mr.get('n_oos', 0)})")

    # Isolated post-close snapshot CSV
    _emit_stage("report", 93, "Writing isolated run artifacts & HTML dashboard...")
    ah_all = pd.concat(after_hours_frames, ignore_index=True) if after_hours_frames else pd.DataFrame(columns=scored_df.columns)
    ah_all.to_csv(data_out / "after_hours_snapshot.csv", index=False)

    forecast_df = pd.DataFrame(forecast_rows)
    summary_df = pd.DataFrame(summary_rows)
    forecast_df.to_csv(data_out / "next_bar_forecast.csv", index=False)
    summary_df.to_csv(data_out / "ticker_summary.csv", index=False)
    forecast_df.to_csv(rep_out / "next_bar_forecast.csv", index=False)
    summary_df.to_csv(rep_out / "ticker_summary.csv", index=False)
    write_json(data_out / "oos_metrics.json", oos_metrics_all)
    write_json(data_out / "ui_bundle.json", ui_ticker_artifacts)

    manifest = {
        "run_slug": run_slug,
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "mode": mode,
        "interval": interval,
        "horizon": horizon,
        "horizon_unit": horizon_unit,
        "horizon_label": horizon_label,
        "skip_sentiment": skip_sentiment,
        "source_tier": source_tier,
        "tickers_resolved": [a.ticker for a in active_assets],
        "free_source_counts": free_source_counts,
        "optional_plugins": opt_status,
        "validation_stats": val_stats,
        "sentiment_models": model_status,
        "secret_status": cfg.secret_status(),
        "price_audits": price_audits,
        "data_dir": str(data_out),
        "report_path": str(rep_out / "report.html"),
    }
    write_json(data_out / "manifest.json", manifest)

    generate_html_report(
        rep_out / "report.html",
        manifest=manifest,
        summary_rows=summary_rows,
        bundle_by_ticker=bundle_by_ticker,
    )
    _emit_stage("done", 100, f"Run complete: {run_slug} ({source_tier})")

    return {
        "manifest": manifest,
        "summary_df": summary_df,
        "forecast_df": forecast_df,
        "report_path": Path(rep_out / "report.html"),
        "data_dir": data_out,
    }
