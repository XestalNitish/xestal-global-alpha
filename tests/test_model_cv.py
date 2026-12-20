"""Tests for purged chronological walk-forward CV overlap & honest baseline metrics."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.features import build_feature_frame
from src.model import purged_walk_forward_splits, run_walk_forward_modeling, validate_horizon
from src.resolver import resolve_symbol


def test_validate_horizon_bounds():
    assert validate_horizon(1) == 1
    assert validate_horizon(10) == 10
    assert validate_horizon(20) == 20
    with pytest.raises(ValueError):
        validate_horizon(0)
    with pytest.raises(ValueError):
        validate_horizon(21)


def test_purged_walk_forward_zero_overlap_and_embargo():
    for horizon in (1, 5, 10, 20):
        embargo = max(2, horizon)
        splits = purged_walk_forward_splits(360, n_splits=5, horizon=horizon, embargo=embargo)
        assert len(splits) >= 3
        for tr, te in splits:
            # Strict chronological ordering
            assert tr.max() < te.min()
            # Target window of tr[-1] ends at tr[-1] + horizon; must precede te[0] with embargo!
            gap_between = te.min() - tr.max() - 1
            assert gap_between >= horizon + embargo, f"Leakage! gap={gap_between}, need={horizon + embargo}"


def test_short_series_high_horizon_warns_without_clamping():
    rng = np.random.default_rng(7)
    n = 90
    idx = pd.date_range("2026-07-01", periods=n, freq="B", tz="UTC")
    close = 100.0 * np.cumprod(1.0 + rng.normal(0.0, 0.01, size=n))
    df = pd.DataFrame(
        {"Open": close, "High": close * 1.01, "Low": close * 0.99, "Close": close, "Volume": np.full(n, 1e6)},
        index=idx,
    )
    df.index.name = "timestamp_utc"
    asset = resolve_symbol("AAPL", offline=True)
    empty_sent = pd.DataFrame(columns=["ticker", "published_utc", "effective_sentiment", "engagement_weight"])
    feat_df, _ = build_feature_frame(asset, df, pd.DataFrame(), empty_sent, interval="1d", horizon=20)
    res = run_walk_forward_modeling(feat_df, ticker="AAPL", horizon=20, n_splits=5)
    assert res["status"] == "insufficient_history_for_horizon"
    assert res["horizon"] == 20
    assert res["next_forecast"]["horizon"] == 20
    assert "not clamped" in res["status_message"].lower()


def test_multi_day_horizon_20_walk_forward_runs_cleanly():
    rng = np.random.default_rng(99)
    n = 420
    idx = pd.date_range("2025-01-01", periods=n, freq="B", tz="UTC")
    close = 150.0 * np.cumprod(1.0 + rng.normal(0.0, 0.012, size=n))
    df = pd.DataFrame(
        {"Open": close, "High": close * 1.01, "Low": close * 0.99, "Close": close, "Volume": np.full(n, 1e6)},
        index=idx,
    )
    df.index.name = "timestamp_utc"
    bench = df.copy()
    bench["Close"] = 5000.0 * np.cumprod(1.0 + rng.normal(0.0, 0.008, size=n))
    asset = resolve_symbol("AAPL", offline=True)
    empty_sent = pd.DataFrame(columns=["ticker", "published_utc", "effective_sentiment", "engagement_weight"])
    feat_df, _ = build_feature_frame(asset, df, bench, empty_sent, interval="1d", horizon=20)
    res = run_walk_forward_modeling(feat_df, ticker="AAPL", horizon=20, n_splits=5)
    assert res["status"] == "ok"
    assert res["horizon"] == 20
    assert res["next_forecast"]["horizon"] == 20
    assert len(res["fold_bounds"]) >= 3
    for fb in res["fold_bounds"]:
        assert fb["gap_bars"] >= 40  # purge (20) + embargo (20)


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
