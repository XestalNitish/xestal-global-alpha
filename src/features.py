"""Leak-free feature engineering: strict causal merge_asof(forward), post-close isolation, scale-free math."""

from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from typing import Dict, List, Tuple
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from src.validator import ResolvedAsset

# Conservative local regular-session close times (HH, MM) for daily bars
_EXCHANGE_CLOSE_LOCAL: Dict[str, Tuple[int, int]] = {
    "America/New_York": (16, 0),
    "America/Toronto": (16, 0),
    "America/Sao_Paulo": (17, 0),
    "Europe/London": (16, 35),
    "Europe/Berlin": (17, 30),
    "Europe/Paris": (17, 30),
    "Europe/Amsterdam": (17, 30),
    "Europe/Zurich": (17, 30),
    "Asia/Kolkata": (15, 30),
    "Asia/Hong_Kong": (16, 0),
    "Asia/Shanghai": (15, 0),
    "Asia/Tokyo": (15, 30),
    "Asia/Seoul": (15, 30),
    "Asia/Singapore": (17, 0),
    "Asia/Taipei": (13, 30),
    "Australia/Sydney": (16, 10),
    "UTC": (23, 59),
}

TECHNICAL_FEATURE_COLS: List[str] = [
    "ret_1b",
    "ret_3b",
    "ret_5b",
    "ret_10b",
    "ret_20b",
    "vol_5b",
    "vol_20b",
    "vol_ratio_5_20",
    "rsi_14_norm",
    "atr_14_pct",
    "hl_spread_pct",
    "close_loc",
    "vol_zscore_20",
    "trend_slope_10",
    "dist_sma_20_pct",
    "dist_sma_50_pct",
    "bench_ret_1b",
    "bench_ret_5b",
    "bench_vol_20b",
    "rel_strength_1b",
    "rel_strength_5b",
    "rel_strength_20b",
]

SENTIMENT_FEATURE_COLS: List[str] = [
    "sent_bar_wmean",
    "sent_roll_3b",
    "sent_roll_6b",
    "sent_roll_18b",
    "sent_momentum_3_18",
    "sent_vol_3b",
    "sent_vol_6b",
    "sent_vol_18b",
    "sent_pos_ratio_6b",
    "sent_neg_ratio_6b",
    "has_sent",
    "has_sent_6b",
]

ALL_FEATURE_COLS: List[str] = TECHNICAL_FEATURE_COLS + SENTIMENT_FEATURE_COLS


def _as_ns_utc(values) -> pd.DatetimeIndex:
    """Normalize any datetime sequence/Series/Index to uniform datetime64[ns, UTC] for pandas 3.x safety."""
    return pd.DatetimeIndex(pd.to_datetime(values, utc=True)).as_unit("ns")


def compute_bar_decision_times(
    index_utc: pd.DatetimeIndex,
    *,
    tz_name: str,
    interval: str,
    is_crypto: bool = False,
) -> pd.DatetimeIndex:
    """Compute conservative UTC close time (`decision_time_utc`) for each OHLCV bar.

    An item published at `t_item` can only be known by bar `b` if `t_item <= decision_time_utc(b)`.
    """
    idx = _as_ns_utc(index_utc)
    if interval == "1h":
        return (idx + pd.Timedelta(hours=1)).as_unit("ns")
    if is_crypto or tz_name == "UTC":
        # Crypto daily bar starts at 00:00 UTC and closes at 23:59:59 UTC
        return (idx.normalize() + pd.Timedelta(days=1) - pd.Timedelta(seconds=1)).as_unit("ns")

    tz = ZoneInfo(tz_name)
    hh, mm = _EXCHANGE_CLOSE_LOCAL.get(tz_name, (17, 0))
    decision_list: List[datetime] = []
    for ts in idx:
        local_dt = ts.to_pydatetime().astimezone(tz)
        local_close = datetime.combine(local_dt.date(), time(hh, mm), tzinfo=tz)
        decision_list.append(local_close.astimezone(timezone.utc))
    return _as_ns_utc(decision_list)


def align_items_causally(
    scored_items: pd.DataFrame,
    bar_decision_times: pd.DatetimeIndex,
    *,
    ticker: str,
) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """Strictly align news/social items to bars using `merge_asof(direction='forward')`.

    Returns:
      (aligned_bar_sentiment_df, after_hours_snapshot_df)
    Any item published strictly AFTER `bar_decision_times.max()` is isolated into
    `after_hours_snapshot_df` so it NEVER contaminates training features.
    """
    bar_dt_ns = _as_ns_utc(bar_decision_times)
    empty_bars = pd.DataFrame(
        {
            "decision_time_utc": bar_dt_ns,
            "sent_bar_wmean": 0.0,
            "sent_post_count": 0,
            "sent_pos_count": 0,
            "sent_neg_count": 0,
            "sent_eng_sum": 0.0,
            "has_sent": 0,
        }
    )

    if scored_items is None or scored_items.empty or len(bar_dt_ns) == 0:
        return empty_bars, pd.DataFrame()

    tk_items = scored_items[scored_items["ticker"] == ticker].copy()
    if tk_items.empty:
        return empty_bars, pd.DataFrame()

    tk_items["published_utc"] = pd.to_datetime(tk_items["published_utc"], utc=True).dt.as_unit("ns")
    tk_items = tk_items.sort_values("published_utc")

    last_decision = bar_dt_ns.max()
    after_hours = tk_items[tk_items["published_utc"] > last_decision].copy()
    historical = tk_items[tk_items["published_utc"] <= last_decision].copy()

    if historical.empty:
        return empty_bars, after_hours

    bars_lookup = pd.DataFrame({"decision_time_utc": bar_dt_ns}).drop_duplicates("decision_time_utc").sort_values("decision_time_utc")
    # CRITICAL: direction="forward" maps item timestamp t -> FIRST bar close >= t
    merged = pd.merge_asof(
        historical.sort_values("published_utc"),
        bars_lookup,
        left_on="published_utc",
        right_on="decision_time_utc",
        direction="forward",
    )
    merged = merged.dropna(subset=["decision_time_utc"])

    # Keep only rows that carry a valid numeric sentiment score
    valid_sent = merged[merged["effective_sentiment"].notna()].copy()
    if valid_sent.empty:
        return empty_bars, after_hours

    valid_sent["eff"] = pd.to_numeric(valid_sent["effective_sentiment"], errors="coerce")
    valid_sent["w"] = pd.to_numeric(valid_sent["engagement_weight"], errors="coerce").fillna(1.0).clip(lower=0.1)
    valid_sent["ws"] = valid_sent["eff"] * valid_sent["w"]
    valid_sent["is_pos"] = (valid_sent["eff"] > 0.10).astype(int)
    valid_sent["is_neg"] = (valid_sent["eff"] < -0.10).astype(int)

    agg = (
        valid_sent.groupby("decision_time_utc", as_index=False)
        .agg(
            sent_eng_sum=("w", "sum"),
            sent_ws_sum=("ws", "sum"),
            sent_post_count=("eff", "count"),
            sent_pos_count=("is_pos", "sum"),
            sent_neg_count=("is_neg", "sum"),
        )
    )
    agg["sent_bar_wmean"] = np.where(
        agg["sent_eng_sum"] > 0, agg["sent_ws_sum"] / agg["sent_eng_sum"], 0.0
    )
    agg["has_sent"] = 1

    out = bars_lookup.merge(
        agg[["decision_time_utc", "sent_bar_wmean", "sent_post_count", "sent_pos_count", "sent_neg_count", "sent_eng_sum", "has_sent"]],
        on="decision_time_utc",
        how="left",
    )
    for col in ("sent_bar_wmean", "sent_eng_sum"):
        out[col] = out[col].fillna(0.0)
    for col in ("sent_post_count", "sent_pos_count", "sent_neg_count", "has_sent"):
        out[col] = out[col].fillna(0).astype(int)
    return out, after_hours


def _compute_rsi(close: pd.Series, window: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = -delta.clip(upper=0.0)
    avg_gain = gain.ewm(alpha=1.0 / window, min_periods=window, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1.0 / window, min_periods=window, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0.0, np.nan)
    rsi = 100.0 - (100.0 / (1.0 + rs))
    return rsi.fillna(50.0)


def _compute_atr_pct(df: pd.DataFrame, window: int = 14) -> pd.Series:
    prev_close = df["Close"].shift(1)
    tr = pd.concat(
        [
            df["High"] - df["Low"],
            (df["High"] - prev_close).abs(),
            (df["Low"] - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    atr = tr.ewm(alpha=1.0 / window, min_periods=window, adjust=False).mean()
    return (atr / df["Close"].replace(0.0, np.nan)).fillna(0.0)


def _rolling_slope_norm(close: pd.Series, window: int = 10) -> pd.Series:
    """Scale-free OLS slope of close/mean(close) over rolling window."""
    x = np.arange(window, dtype=float)
    x_c = x - x.mean()
    denom = float((x_c ** 2).sum())

    def _slope(arr: np.ndarray) -> float:
        m = arr.mean()
        if m <= 0:
            return 0.0
        y = arr / m
        return float((x_c * (y - y.mean())).sum() / denom)

    return close.rolling(window, min_periods=window).apply(_slope, raw=True).fillna(0.0)


def _volume_zscore(df: pd.DataFrame, interval: str, window: int = 20) -> pd.Series:
    """Seasonal hour-of-day Volume Z-score for 1h bars when enough history exists; else rolling 20b."""
    vol = df["Volume"].astype(float)
    if (vol == 0).all():
        return pd.Series(0.0, index=df.index)

    if interval == "1h" and len(df) >= 120:
        # Causal expanding seasonal mean/std per UTC hour-of-day (shifted by 1 to avoid peeking!)
        hrs = df.index.hour
        out = pd.Series(np.nan, index=df.index, dtype=float)
        for hr in np.unique(hrs):
            mask = hrs == hr
            sub = vol[mask]
            mu = sub.shift(1).expanding(min_periods=5).mean()
            sd = sub.shift(1).expanding(min_periods=5).std().replace(0.0, np.nan)
            out.loc[mask] = ((sub - mu) / sd).clip(-5.0, 5.0)
        fallback_mu = vol.shift(1).rolling(window, min_periods=5).mean()
        fallback_sd = vol.shift(1).rolling(window, min_periods=5).std().replace(0.0, np.nan)
        fallback = ((vol - fallback_mu) / fallback_sd).clip(-5.0, 5.0)
        return out.fillna(fallback).fillna(0.0)

    mu = vol.shift(1).rolling(window, min_periods=5).mean()
    sd = vol.shift(1).rolling(window, min_periods=5).std().replace(0.0, np.nan)
    return ((vol - mu) / sd).clip(-5.0, 5.0).fillna(0.0)


def build_feature_frame(
    asset: ResolvedAsset,
    ohlcv: pd.DataFrame,
    bench_ohlcv: pd.DataFrame,
    scored_items: pd.DataFrame,
    *,
    interval: str = "1d",
    horizon: int = 1,
    bench_tz: str = "America/New_York",
    bench_is_crypto: bool = False,
) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """Build leak-free scale-free feature frame + isolated after-hours snapshot."""
    df = ohlcv.copy().sort_index()
    if df.empty or len(df) < max(35, int(horizon) + 20):
        return pd.DataFrame(), pd.DataFrame()

    df["decision_time_utc"] = compute_bar_decision_times(
        df.index, tz_name=asset.timezone, interval=interval, is_crypto=asset.is_crypto
    )
    close = df["Close"].astype(float)

    # Scale-free technical features
    df["ret_1b"] = close.pct_change(1)
    df["ret_3b"] = close.pct_change(3)
    df["ret_5b"] = close.pct_change(5)
    df["ret_10b"] = close.pct_change(10)
    df["ret_20b"] = close.pct_change(20)

    df["vol_5b"] = df["ret_1b"].rolling(5, min_periods=3).std()
    df["vol_20b"] = df["ret_1b"].rolling(20, min_periods=10).std()
    df["vol_ratio_5_20"] = (df["vol_5b"] / df["vol_20b"].replace(0.0, np.nan)).clip(0.0, 5.0)

    rsi_raw = _compute_rsi(close, 14)
    df["rsi_14_raw"] = rsi_raw
    df["rsi_14_norm"] = (rsi_raw - 50.0) / 50.0
    df["atr_14_pct"] = _compute_atr_pct(df, 14)

    spread = (df["High"] - df["Low"]).clip(lower=0.0)
    df["hl_spread_pct"] = spread / close.replace(0.0, np.nan)
    df["close_loc"] = ((close - df["Low"]) / spread.replace(0.0, np.nan)).clip(0.0, 1.0).fillna(0.5)
    df["vol_zscore_20"] = _volume_zscore(df, interval=interval, window=20)
    df["trend_slope_10"] = _rolling_slope_norm(close, window=10)

    sma_20 = close.rolling(20, min_periods=10).mean()
    sma_50 = close.rolling(50, min_periods=20).mean()
    df["dist_sma_20_pct"] = close / sma_20 - 1.0
    df["dist_sma_50_pct"] = close / sma_50 - 1.0

    # Causal benchmark alignment (direction="backward": only COMPLETED benchmark bars!)
    if bench_ohlcv is not None and not bench_ohlcv.empty:
        bdf = bench_ohlcv[["Close"]].copy().sort_index()
        bdf["bench_decision_utc"] = compute_bar_decision_times(
            bdf.index, tz_name=bench_tz, interval=interval, is_crypto=bench_is_crypto
        )
        bdf = bdf.rename(columns={"Close": "bench_close"}).sort_values("bench_decision_utc")
        left_align = pd.DataFrame(
            {
                "timestamp_utc": df.index,
                "decision_time_utc": _as_ns_utc(df["decision_time_utc"]),
            }
        )
        bdf["bench_decision_utc"] = _as_ns_utc(bdf["bench_decision_utc"])
        merged_b = pd.merge_asof(
            left_align.sort_values("decision_time_utc"),
            bdf[["bench_decision_utc", "bench_close"]],
            left_on="decision_time_utc",
            right_on="bench_decision_utc",
            direction="backward",
        ).set_index("timestamp_utc").reindex(df.index)
        df["bench_close"] = merged_b["bench_close"].ffill()
    else:
        df["bench_close"] = np.nan

    bclose = df["bench_close"]
    df["bench_ret_1b"] = bclose.pct_change(1).fillna(0.0)
    df["bench_ret_5b"] = bclose.pct_change(5).fillna(0.0)
    bench_ret_20b = bclose.pct_change(20).fillna(0.0)
    df["bench_vol_20b"] = df["bench_ret_1b"].rolling(20, min_periods=10).std().fillna(0.0)

    df["rel_strength_1b"] = (df["ret_1b"] - df["bench_ret_1b"]).fillna(0.0)
    df["rel_strength_5b"] = (df["ret_5b"] - df["bench_ret_5b"]).fillna(0.0)
    df["rel_strength_20b"] = (df["ret_20b"] - bench_ret_20b).fillna(0.0)

    # Strict causal forward news/social sentiment alignment
    sent_bar, after_hours = align_items_causally(
        scored_items, pd.DatetimeIndex(df["decision_time_utc"]), ticker=asset.ticker
    )
    sent_bar = sent_bar.set_index("decision_time_utc")
    joined = df.reset_index().merge(
        sent_bar.reset_index(), on="decision_time_utc", how="left"
    ).set_index("timestamp_utc")

    ws_bar = joined["sent_bar_wmean"] * joined["sent_eng_sum"]
    for w in (3, 6, 18):
        sum_w = joined["sent_eng_sum"].rolling(w, min_periods=1).sum()
        sum_ws = ws_bar.rolling(w, min_periods=1).sum()
        joined[f"sent_roll_{w}b"] = np.where(sum_w > 0, sum_ws / sum_w, 0.0)
        joined[f"sent_vol_{w}b"] = joined["sent_post_count"].rolling(w, min_periods=1).sum()

    joined["sent_momentum_3_18"] = joined["sent_roll_3b"] - joined["sent_roll_18b"]
    pos_6 = joined["sent_pos_count"].rolling(6, min_periods=1).sum()
    neg_6 = joined["sent_neg_count"].rolling(6, min_periods=1).sum()
    cnt_6 = joined["sent_vol_6b"].replace(0.0, np.nan)
    joined["sent_pos_ratio_6b"] = (pos_6 / cnt_6).fillna(0.0)
    joined["sent_neg_ratio_6b"] = (neg_6 / cnt_6).fillna(0.0)
    joined["has_sent_6b"] = (joined["sent_vol_6b"] > 0).astype(int)

    # Forward targets (strictly shifted -horizon; NEVER included in feature matrix X)
    joined["current_close"] = joined["Close"].astype(float)
    joined["target_close"] = joined["Close"].shift(-horizon)
    joined["target_ret"] = joined["target_close"] / joined["current_close"] - 1.0
    bench_available = joined["bench_close"].notna().any()
    if bench_available:
        joined["target_bench_ret"] = joined["bench_close"].shift(-horizon) / joined["bench_close"] - 1.0
        joined["target_excess_ret"] = joined["target_ret"] - joined["target_bench_ret"]
        joined["target_excess_dir"] = np.where(
            joined["target_excess_ret"].notna(), (joined["target_excess_ret"] > 0).astype(float), np.nan
        )
    else:
        joined["target_bench_ret"] = np.nan
        joined["target_excess_ret"] = np.nan
        joined["target_excess_dir"] = np.nan
    joined["bench_available"] = int(bench_available)
    joined["target_dir"] = np.where(joined["target_ret"].notna(), (joined["target_ret"] > 0).astype(float), np.nan)

    # Replace infs created by zero denominators cleanly
    for col in ALL_FEATURE_COLS:
        joined[col] = pd.to_numeric(joined[col], errors="coerce").replace([np.inf, -np.inf], np.nan)

    return joined, after_hours
