"""Tests for S/R pivot ordering, OOS-gated stance, language routing, and null-safe engagement weight."""

from __future__ import annotations

import pandas as pd

from src.analytics import compute_classic_pivots, compute_oos_gated_position, rsi_regime, sentiment_price_divergence
from src.sentiment import compute_engagement_weight, detect_language_bucket
from src.validator import build_market_item


def test_classic_pivot_ordering():
    df = pd.DataFrame({"Open": [100.0], "High": [110.0], "Low": [94.0], "Close": [103.0], "Volume": [1000.0]})
    p = compute_classic_pivots(df)
    assert p["S2"] <= p["S1"] <= p["P"] <= p["R1"] <= p["R2"]


def test_rsi_regime_and_divergence():
    assert "Overbought" in rsi_regime(74.0)
    assert "Oversold" in rsi_regime(24.0)
    assert "Bullish Divergence" in sentiment_price_divergence(-0.04, 0.35, 1)
    assert "Bearish Divergence" in sentiment_price_divergence(0.05, -0.35, 1)
    assert sentiment_price_divergence(-0.04, 0.5, 0) == "No Recent Sentiment"


def test_oos_gated_position_defaults_flat_on_coinflip():
    pos, reason = compute_oos_gated_position(
        {
            "oos_roc_auc": 0.49,
            "oos_balanced_acc": 0.495,
            "oos_delta_rmse_vs_naive_pct": 0.4,
            "oos_spearman_ic": -0.02,
            "prob_up": 0.72,
            "pred_ret_pct": 1.2,
        }
    )
    assert pos == "Flat / No Trade"
    assert "unmet" in reason.lower()


def test_multilingual_script_routing():
    assert detect_language_bucket("Apple beats quarterly EPS estimates") == "en"
    assert detect_language_bucket("삼성전자 반도체 수익성 개선 전망") == "ko"
    assert detect_language_bucket("騰訊股價今日上漲") == "multi"
    assert detect_language_bucket("रिलायंस के शेयरों में तेजी") == "multi"


def test_engagement_weight_null_safe():
    news = build_market_item(
        ticker="AAPL",
        source="google_news_rss",
        source_type="news",
        title="Headline with no social counts",
        published_raw="2026-12-18T12:00:00Z",
    )
    social = build_market_item(
        ticker="AAPL",
        source="stocktwits",
        source_type="social",
        title="Popular bullish post",
        published_raw="2026-12-18T12:00:00Z",
        likes=10,
        author_followers=1000,
    )
    assert news is not None and compute_engagement_weight(news) == 1.0
    assert social is not None and compute_engagement_weight(social) > 1.0
