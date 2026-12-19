"""Regression tests for Phase 1 audit bug fixes & FastAPI backend security."""

from __future__ import annotations

import pandas as pd
from fastapi.testclient import TestClient

from src.features import align_items_causally, build_feature_frame, compute_bar_decision_times
from src.model import run_walk_forward_modeling
from src.resolver import resolve_symbol
from src.server import app
from src.utils import make_run_slug, redact_secrets, sanitize_http_url


def test_empty_feature_frame_no_crash():
    res = run_walk_forward_modeling(pd.DataFrame(), ticker="EMPTY", horizon=1)
    assert res["status"] == "insufficient_history"
    assert res["next_forecast"]["best_reg_model"] == "naive_persistence"
    assert "oos_price_rmse_pct" in res["next_forecast"]
    assert "majority_log_loss" in res["next_forecast"]


def test_missing_benchmark_marks_excess_unavailable():
    idx = pd.date_range("2026-06-01", periods=80, freq="B", tz="UTC")
    df = pd.DataFrame(
        {"Open": 100.0, "High": 101.0, "Low": 99.0, "Close": 100.0 + pd.Series(range(80), index=idx) * 0.2, "Volume": 1e6},
        index=idx,
    )
    df.index.name = "timestamp_utc"
    asset = resolve_symbol("RELIANCE.NS", offline=True)
    feat_df, _ = build_feature_frame(asset, df, pd.DataFrame(), pd.DataFrame(), interval="1d", horizon=1)
    assert (feat_df["bench_available"] == 0).all()
    assert feat_df["target_excess_ret"].isna().all()
    res = run_walk_forward_modeling(feat_df, ticker="RELIANCE.NS", horizon=1, n_splits=3)
    assert res["next_forecast"]["bench_available"] is False


def test_mixed_timestamp_resolutions_safe():
    bar_idx = pd.DatetimeIndex(["2026-12-16 05:00:00Z", "2026-12-17 05:00:00Z"]).as_unit("s")
    dec = compute_bar_decision_times(bar_idx, tz_name="America/New_York", interval="1d")
    scored = pd.DataFrame(
        [{"ticker": "AAPL", "published_utc": pd.Timestamp("2026-12-16 18:00:00Z").as_unit("us"), "effective_sentiment": 0.4, "engagement_weight": 1.0}]
    )
    aligned, ah = align_items_causally(scored, dec, ticker="AAPL")
    assert ah.empty
    assert int(aligned["has_sent"].sum()) == 1


def test_url_and_secret_sanitization():
    assert sanitize_http_url("https://example.com/news") == "https://example.com/news"
    assert sanitize_http_url("javascript:alert(1)") is None
    assert sanitize_http_url("data:text/html,<script>") is None
    scrubbed = redact_secrets("err apify_api_1234567890abcdef and Bearer secretTokenValue123456789", ("my_raw_secret",))
    assert "1234567890abcdef" not in scrubbed
    assert "secretTokenValue" not in scrubbed
    assert make_run_slug(["AAPL"], "1d", 1) != make_run_slug(["AAPL"], "1d", 1)


def test_api_health_research_and_traversal_guard():
    client = TestClient(app)
    h = client.get("/api/health")
    assert h.status_code == 200
    body = h.json()
    assert "apify_api_" not in str(body)
    assert "presets" in body and "global_mix" in body["presets"]

    res = client.get("/api/research")
    assert res.status_code == 200
    rj = res.json()
    for key in ("source_matrix", "field_availability", "anti_leakage_notes", "model_findings", "plugin_architecture"):
        assert key in rj and rj[key]

    bad = client.get("/api/runs/..%2F..%2F.env")
    assert bad.status_code in (400, 404)
    bad2 = client.get("/api/runs/invalid!slug/report")
    assert bad2.status_code == 400
