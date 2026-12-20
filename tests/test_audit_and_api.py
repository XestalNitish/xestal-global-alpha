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
    assert "apify_actor_id" not in body.get("plugins", {})
    assert "secret_status" in body
    for info in body["secret_status"].values():
        assert set(info.keys()) == {"available", "source"}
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


def test_branding_verdict_logo_and_no_bare_profile_url():
    import ast
    from pathlib import Path
    from src.branding import AUTHOR_LINKS, LIVE_PROJECTS, LOGO_PATH, compute_verdict_and_move_range

    assert LOGO_PATH.exists() and "<svg" in LOGO_PATH.read_text(encoding="utf-8")
    assert len(LIVE_PROJECTS) == 7
    assert "Portfolio" in AUTHOR_LINKS
    for p in LIVE_PROJECTS:
        assert "share.streamlit.io/user/" not in p["url"]
    for u in AUTHOR_LINKS.values():
        assert "share.streamlit.io/user/" not in u

    vd_wait = compute_verdict_and_move_range(
        position="Flat / No Trade", last_close=100.0, pred_close=101.0, band_low=97.0, band_high=104.0, currency="USD"
    )
    assert vd_wait["verdict"] == "WAIT"
    assert vd_wait["upside_pct"] == 4.0 and vd_wait["downside_pct"] == -3.0

    vd_buy = compute_verdict_and_move_range(
        position="Long", last_close=100.0, pred_close=102.0, band_low=99.0, band_high=105.0, currency="INR"
    )
    assert vd_buy["verdict"] == "BUY"

    vd_sell = compute_verdict_and_move_range(
        position="Short", last_close=100.0, pred_close=98.0, band_low=95.0, band_high=101.0, currency="HKD"
    )
    assert vd_sell["verdict"] == "SELL"

    # Syntax check app.py cleanly
    app_src = Path("app.py").read_text(encoding="utf-8")
    ast.parse(app_src)

