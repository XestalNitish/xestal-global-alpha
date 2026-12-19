"""Anti-leakage tests: causal merge_asof(forward), post-close isolation, scale-free invariance."""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.features import TECHNICAL_FEATURE_COLS, align_items_causally, build_feature_frame, compute_bar_decision_times
from src.resolver import resolve_symbol


def _synthetic_ohlcv(n: int = 80, scale: float = 1.0, start: str = "2026-09-01") -> pd.DataFrame:
    rng = np.random.default_rng(7)
    idx = pd.date_range(start, periods=n, freq="B", tz="UTC")
    rets = rng.normal(0.0005, 0.015, size=n)
    close = 100.0 * scale * np.cumprod(1.0 + rets)
    open_ = close * (1.0 + rng.normal(0, 0.003, size=n))
    high = np.maximum(open_, close) * (1.0 + np.abs(rng.normal(0, 0.008, size=n)))
    low = np.minimum(open_, close) * (1.0 - np.abs(rng.normal(0, 0.008, size=n)))
    vol = rng.integers(1_000_000, 5_000_000, size=n).astype(float)
    df = pd.DataFrame({"Open": open_, "High": high, "Low": low, "Close": close, "Volume": vol}, index=idx)
    df.index.name = "timestamp_utc"
    return df


def test_causal_merge_asof_no_backward_leak_and_after_hours_isolation():
    bar_idx = pd.DatetimeIndex(
        ["2026-12-16 05:00:00Z", "2026-12-17 05:00:00Z", "2026-12-18 05:00:00Z"]
    )
    decision = compute_bar_decision_times(bar_idx, tz_name="America/New_York", interval="1d")
    # In EST (UTC-5), 16:00 close == 21:00 UTC
    assert decision[0] == pd.Timestamp("2026-12-16 21:00:00Z")

    scored = pd.DataFrame(
        [
            # 1 minute BEFORE Dec 16 close -> allowed on Dec 16 bar
            {"ticker": "AAPL", "published_utc": "2026-12-16 20:59:00Z", "effective_sentiment": 0.5, "engagement_weight": 1.0},
            # 1 minute AFTER Dec 16 close -> MUST land on Dec 17 bar (NEVER Dec 16!)
            {"ticker": "AAPL", "published_utc": "2026-12-16 21:01:00Z", "effective_sentiment": -0.8, "engagement_weight": 1.0},
            # AFTER last completed bar (Dec 18 21:00 UTC) -> MUST go to after_hours_snapshot!
            {"ticker": "AAPL", "published_utc": "2026-12-18 22:30:00Z", "effective_sentiment": 0.9, "engagement_weight": 1.0},
        ]
    )

    aligned, ah = align_items_causally(scored, decision, ticker="AAPL")
    assert len(ah) == 1
    assert ah.iloc[0]["effective_sentiment"] == 0.9

    row_d16 = aligned[aligned["decision_time_utc"] == decision[0]].iloc[0]
    row_d17 = aligned[aligned["decision_time_utc"] == decision[1]].iloc[0]
    row_d18 = aligned[aligned["decision_time_utc"] == decision[2]].iloc[0]
    assert np.isclose(row_d16["sent_bar_wmean"], 0.5)
    assert np.isclose(row_d17["sent_bar_wmean"], -0.8)
    assert row_d18["has_sent"] == 0


def test_scale_free_features_invariant_to_currency_multiplier():
    asset = resolve_symbol("AAPL", offline=True)
    df1 = _synthetic_ohlcv(80, scale=1.0)
    df2 = _synthetic_ohlcv(80, scale=150.0)  # e.g., USD -> JPY price scale
    bench = _synthetic_ohlcv(80, scale=40.0)
    empty_sent = pd.DataFrame(columns=["ticker", "published_utc", "effective_sentiment", "engagement_weight"])

    f1, _ = build_feature_frame(asset, df1, bench, empty_sent, interval="1d", horizon=1)
    f2, _ = build_feature_frame(asset, df2, bench, empty_sent, interval="1d", horizon=1)

    for col in TECHNICAL_FEATURE_COLS:
        s1 = f1[col].dropna()
        s2 = f2[col].dropna()
        assert np.allclose(s1.to_numpy(), s2.to_numpy(), atol=1e-9, rtol=1e-7), f"Feature {col} not scale-free!"
