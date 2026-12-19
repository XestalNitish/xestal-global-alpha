"""Market OHLCV & real benchmark ingestion via yfinance with UTC normalization & gap checks."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Dict, Optional, Tuple

import pandas as pd
import yfinance as yf

from src.config import CACHE_DIR
from src.utils import retry_call

logger = logging.getLogger(__name__)

INTERVAL_PERIOD_DEFAULT = {
    "1d": "2y",
    "1h": "60d",  # Yahoo caps 1h intraday lookback at 730d, 60d keeps CPU & rate limits lean
}

REQUIRED_COLS = ["Open", "High", "Low", "Close", "Volume"]


def _cache_path(symbol: str, interval: str) -> Path:
    safe = symbol.replace("^", "IDX_").replace("/", "_").replace("=", "_")
    return CACHE_DIR / "prices" / f"{safe}_{interval}.csv"


def clean_ohlcv(df: pd.DataFrame) -> Tuple[pd.DataFrame, Dict[str, int]]:
    """Normalize index to UTC, deduplicate timestamps, coerce numeric, audit gaps."""
    audit = {"raw_rows": 0, "clean_rows": 0, "dropped_dupes": 0, "dropped_na": 0, "large_gaps": 0}
    if df is None or df.empty:
        return pd.DataFrame(columns=REQUIRED_COLS), audit

    out = df.copy()
    audit["raw_rows"] = len(out)

    # Flatten MultiIndex columns if returned by yfinance
    if isinstance(out.columns, pd.MultiIndex):
        out.columns = [c[0] for c in out.columns]

    keep_cols = [c for c in REQUIRED_COLS if c in out.columns]
    if "Close" not in keep_cols:
        return pd.DataFrame(columns=REQUIRED_COLS), audit
    out = out[keep_cols].copy()
    for c in REQUIRED_COLS:
        if c not in out.columns:
            out[c] = 0.0

    out = out[REQUIRED_COLS]
    for c in REQUIRED_COLS:
        out[c] = pd.to_numeric(out[c], errors="coerce")

    idx = pd.to_datetime(out.index, utc=True)
    out.index = idx
    out.index.name = "timestamp_utc"

    before_na = len(out)
    out = out.dropna(subset=["Close"])
    out = out[out["Close"] > 0]
    audit["dropped_na"] = before_na - len(out)

    before_dup = len(out)
    out = out[~out.index.duplicated(keep="last")].sort_index()
    audit["dropped_dupes"] = before_dup - len(out)

    # Fill missing O/H/L from Close defensively if vendor sent partial bar
    for c in ("Open", "High", "Low"):
        out[c] = out[c].fillna(out["Close"])
    out["Volume"] = out["Volume"].fillna(0.0).clip(lower=0.0)

    if len(out) >= 3:
        diffs_hours = out.index.to_series().diff().dt.total_seconds() / 3600.0
        median_h = diffs_hours.median()
        if pd.notna(median_h) and median_h > 0:
            # Flag unusual outages (> 5x normal spacing, excludes standard weekends for 1d)
            threshold = max(median_h * 5.0, 24.0 * 7 if median_h >= 20 else 72.0)
            audit["large_gaps"] = int((diffs_hours > threshold).sum())

    audit["clean_rows"] = len(out)
    return out, audit


def fetch_ohlcv(
    symbol: str,
    *,
    interval: str = "1d",
    period: Optional[str] = None,
    mode: str = "live",
) -> Tuple[pd.DataFrame, Dict]:
    """Fetch UTC-normalized OHLCV bars for `symbol` (live or cached)."""
    chosen_period = period or INTERVAL_PERIOD_DEFAULT.get(interval, "2y")
    cpath = _cache_path(symbol, interval)

    if mode == "cached" and cpath.exists():
        cached_df = pd.read_csv(cpath, index_col=0, parse_dates=True)
        cleaned, audit = clean_ohlcv(cached_df)
        audit["source"] = "cache"
        audit["symbol"] = symbol
        return cleaned, audit

    def _download() -> pd.DataFrame:
        tk = yf.Ticker(symbol)
        return tk.history(
            period=chosen_period,
            interval=interval,
            auto_adjust=True,
            actions=False,
        )

    try:
        raw = retry_call(_download, retries=3, base_delay=1.0, max_delay=10.0)
        cleaned, audit = clean_ohlcv(raw)
        if not cleaned.empty:
            cpath.parent.mkdir(parents=True, exist_ok=True)
            cleaned.to_csv(cpath)
        audit["source"] = "yfinance_live"
        audit["symbol"] = symbol
        return cleaned, audit
    except Exception as exc:
        logger.warning("Failed live OHLCV fetch for %s (%s): %s", symbol, interval, exc)
        if cpath.exists():
            cached_df = pd.read_csv(cpath, index_col=0, parse_dates=True)
            cleaned, audit = clean_ohlcv(cached_df)
            audit["source"] = "cache_fallback"
            audit["symbol"] = symbol
            audit["error"] = str(exc)
            return cleaned, audit
        return pd.DataFrame(columns=REQUIRED_COLS), {
            "symbol": symbol,
            "source": "failed",
            "error": str(exc),
            "clean_rows": 0,
        }
