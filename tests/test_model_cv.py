"""Tests for purged chronological walk-forward CV overlap & honest baseline metrics."""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.features import build_feature_frame
from src.model import purged_walk_forward_splits, run_walk_forward_modeling
from src.resolver import resolve_symbol


def test_purged_walk_forward_zero_overlap_and_embargo():
    for horizon in (1, 3, 5):
        embargo = max(2, horizon)
        splits = purged_walk_forward_splits(240, n_splits=5, horizon=horizon, embargo=embargo)
        assert len(splits) >= 3
        for tr, te in splits:
            # Strict chronological ordering
            assert tr.max() < te.min()
            # Target window of tr[-1] ends at tr[-1] + horizon; must precede te[0] with embargo!
            gap_between = te.min() - tr.max() - 1
            assert gap_between >= horizon + embargo, f"Leakage! gap={gap_between}, need={horizon + embargo}"


def test_walk_forward_modeling_on_random_walk_is_honest():
    rng = np.random.default_rng(123)
    n = 180
    idx = pd.date_range("2025-10-01", periods=n, freq="B", tz="UTC")
    close = 200.0 * np.cumprod(1.0 + rng.normal(0.0, 0.012, size=n))
    df = pd.DataFrame(
        {"Open": close, "High": close * 1.01, "Low": close * 0.99, "Close": close, "Volume": np.full(n, 1e6)},
        index=idx,
    )
    df.index.name = "timestamp_utc"
    bench = df.copy()
    bench["Close"] = 5000.0 * np.cumprod(1.0 + rng.normal(0.0, 0.008, size=n))

    asset = resolve_symbol("AAPL", offline=True)
    empty_sent = pd.DataFrame(columns=["ticker", "published_utc", "effective_sentiment", "engagement_weight"])
    feat_df, _ = build_feature_frame(asset, df, bench, empty_sent, interval="1d", horizon=1)
    res = run_walk_forward_modeling(feat_df, ticker="AAPL", horizon=1, n_splits=4)

    assert res["status"] == "ok"
    nf = res["next_forecast"]
    assert nf["band_low"] <= nf["pred_close"] <= nf["band_high"]
    # Random walk must NOT yield fake 80-93% directional AUC
    assert 0.2 <= nf["oos_roc_auc"] <= 0.72
    assert any(m["model"] == "naive_persistence" for m in res["regression_metrics"])
    assert any(m["model"] == "majority_class" for m in res["classification_metrics"])
    assert any(m["model"] == "Ridge_excess" for m in res["regression_metrics"])
