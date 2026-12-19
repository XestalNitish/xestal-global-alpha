"""Technical analytics, S/R pivots, catalysts, divergence badge, and OOS-gated trade signal."""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from src.utils import sanitize_http_url


def compute_classic_pivots(ohlcv: pd.DataFrame) -> Dict[str, float]:
    """Compute Classic Floor Pivots from the latest completed bar (guaranteed S2 <= S1 <= P <= R1 <= R2)."""
    if ohlcv is None or ohlcv.empty:
        return {"S2": 0.0, "S1": 0.0, "P": 0.0, "R1": 0.0, "R2": 0.0}
    last = ohlcv.iloc[-1]
    h = float(max(last["High"], last["Low"], last["Close"]))
    l = float(min(last["High"], last["Low"], last["Close"]))
    c = float(last["Close"])
    p = (h + l + c) / 3.0
    r1 = 2.0 * p - l
    s1 = 2.0 * p - h
    r2 = p + (h - l)
    s2 = p - (h - l)
    # Enforce monotonic ordering defensively even on degenerate bars
    s2, s1 = min(s2, s1, p), min(max(s2, s1), p)
    r1, r2 = max(p, min(r1, r2)), max(p, r1, r2)
    return {
        "S2": round(s2, 4),
        "S1": round(s1, 4),
        "P": round(p, 4),
        "R1": round(r1, 4),
        "R2": round(r2, 4),
    }


def compute_swing_levels(ohlcv: pd.DataFrame, *, lookback: int = 40) -> Dict[str, Optional[float]]:
    """Compute recent swing low/high support & resistance bounds."""
    if ohlcv is None or ohlcv.empty:
        return {"swing_low": None, "swing_high": None}
    sub = ohlcv.tail(lookback)
    return {
        "swing_low": round(float(sub["Low"].min()), 4),
        "swing_high": round(float(sub["High"].max()), 4),
    }


def rsi_regime(rsi_val: float) -> str:
    if rsi_val >= 70.0:
        return "Overbought (>=70)"
    if rsi_val >= 60.0:
        return "Bullish Momentum (60-70)"
    if rsi_val <= 30.0:
        return "Oversold (<=30)"
    if rsi_val <= 40.0:
        return "Bearish Momentum (30-40)"
    return "Neutral (40-60)"


def sentiment_price_divergence(ret_5b: float, sent_roll_6b: float, has_sent_6b: int) -> str:
    """Detect honest divergence between recent 5-bar price move and 6-bar sentiment."""
    if not has_sent_6b:
        return "No Recent Sentiment"
    if ret_5b <= -0.02 and sent_roll_6b >= 0.15:
        return "Bullish Divergence (Price↓ Sent↑)"
    if ret_5b >= 0.02 and sent_roll_6b <= -0.15:
        return "Bearish Divergence (Price↑ Sent↓)"
    if ret_5b >= 0.015 and sent_roll_6b >= 0.15:
        return "Aligned Bullish"
    if ret_5b <= -0.015 and sent_roll_6b <= -0.15:
        return "Aligned Bearish"
    return "Neutral / Mixed"


def extract_top_catalysts(
    scored_items: pd.DataFrame,
    ticker: str,
    *,
    top_n: int = 3,
) -> Tuple[List[Dict], List[Dict]]:
    """Extract top real bullish and bearish items for a ticker (ZERO fabrication)."""
    if scored_items is None or scored_items.empty:
        return [], []
    sub = scored_items[(scored_items["ticker"] == ticker) & (scored_items["effective_sentiment"].notna())].copy()
    if sub.empty:
        return [], []
    sub["eff"] = pd.to_numeric(sub["effective_sentiment"], errors="coerce")
    sub = sub.dropna(subset=["eff"])

    def _pack(df: pd.DataFrame) -> List[Dict]:
        out = []
        for _, r in df.iterrows():
            out.append(
                {
                    "title": str(r.get("title", ""))[:180],
                    "source": str(r.get("source", "")),
                    "publisher": str(r.get("publisher") or r.get("source") or ""),
                    "published_utc": str(r.get("published_utc", ""))[:19],
                    "sentiment": round(float(r["eff"]), 3),
                    "url": sanitize_http_url(str(r.get("url") or "") if pd.notna(r.get("url")) else "") or "",
                    "source_type": str(r.get("source_type", "news")),
                    "timestamp_precision": str(r.get("timestamp_precision", "exact")),
                    "likes": int(r["likes"]) if pd.notna(r.get("likes")) else None,
                    "views": int(r["views"]) if pd.notna(r.get("views")) else None,
                    "author_followers": int(r["author_followers"]) if pd.notna(r.get("author_followers")) else None,
                }
            )
        return out

    bulls = _pack(sub[sub["eff"] > 0.05].sort_values("eff", ascending=False).head(top_n))
    bears = _pack(sub[sub["eff"] < -0.05].sort_values("eff", ascending=True).head(top_n))
    return bulls, bears


def compute_oos_gated_position(next_forecast: Dict) -> Tuple[str, str]:
    """Gate trade stance strictly on honest OOS skill vs baselines.

    Returns ("Long" | "Short" | "Flat / No Trade", reason).
    """
    auc = float(next_forecast.get("oos_roc_auc", 0.5))
    bal_acc = float(next_forecast.get("oos_balanced_acc", 0.5))
    delta_rmse = float(next_forecast.get("oos_delta_rmse_vs_naive_pct", 0.0))
    ic = float(next_forecast.get("oos_spearman_ic", 0.0))
    prob_up = float(next_forecast.get("prob_up", 0.5))
    pred_ret_pct = float(next_forecast.get("pred_ret_pct", 0.0))

    has_clf_edge = auc >= 0.53 and bal_acc >= 0.52
    has_reg_edge = delta_rmse <= -0.15 and ic >= 0.04

    if not (has_clf_edge or has_reg_edge):
        return (
            "Flat / No Trade",
            f"OOS gate unmet (AUC={auc:.3f}, BalAcc={bal_acc:.3f}, ΔRMSE={delta_rmse:+.2f}%, IC={ic:+.3f})",
        )

    if prob_up >= 0.56 and pred_ret_pct > 0.15:
        return ("Long", f"OOS-supported bullish tilt (p_up={prob_up:.2f}, ret={pred_ret_pct:+.2f}%)")
    if prob_up <= 0.44 and pred_ret_pct < -0.15:
        return ("Short", f"OOS-supported bearish tilt (p_up={prob_up:.2f}, ret={pred_ret_pct:+.2f}%)")
    return ("Flat / No Trade", f"Weak conviction band (p_up={prob_up:.2f}, ret={pred_ret_pct:+.2f}%)")


def build_ticker_analytics(
    *,
    ticker: str,
    ohlcv: pd.DataFrame,
    feat_df: pd.DataFrame,
    scored_items: pd.DataFrame,
    after_hours_df: pd.DataFrame,
    model_result: Dict,
) -> Dict:
    """Assemble full analytical snapshot for one ticker."""
    pivots = compute_classic_pivots(ohlcv)
    swings = compute_swing_levels(ohlcv)
    last_row = feat_df.iloc[-1] if feat_df is not None and not feat_df.empty else pd.Series(dtype=float)

    rsi_val = float(last_row.get("rsi_14_raw", 50.0)) if pd.notna(last_row.get("rsi_14_raw")) else 50.0
    atr_pct = float(last_row.get("atr_14_pct", 0.0) * 100.0) if pd.notna(last_row.get("atr_14_pct")) else 0.0
    ret_5b = float(last_row.get("ret_5b", 0.0)) if pd.notna(last_row.get("ret_5b")) else 0.0
    sent_6b = float(last_row.get("sent_roll_6b", 0.0)) if pd.notna(last_row.get("sent_roll_6b")) else 0.0
    has_sent_6b = int(last_row.get("has_sent_6b", 0)) if pd.notna(last_row.get("has_sent_6b")) else 0

    div_badge = sentiment_price_divergence(ret_5b, sent_6b, has_sent_6b)
    bulls, bears = extract_top_catalysts(scored_items, ticker, top_n=3)

    nf = model_result["next_forecast"]
    position, pos_reason = compute_oos_gated_position(nf)

    ah_count = int(len(after_hours_df)) if after_hours_df is not None else 0
    ah_sent = None
    if ah_count > 0 and "effective_sentiment" in after_hours_df.columns:
        valid_ah = pd.to_numeric(after_hours_df["effective_sentiment"], errors="coerce").dropna()
        if not valid_ah.empty:
            ah_sent = round(float(valid_ah.mean()), 3)

    return {
        "pivots": pivots,
        "swings": swings,
        "rsi_14": round(rsi_val, 2),
        "rsi_regime": rsi_regime(rsi_val),
        "atr_14_pct": round(atr_pct, 3),
        "ret_5b_pct": round(ret_5b * 100.0, 2),
        "sent_roll_6b": round(sent_6b, 3),
        "has_sent_6b": has_sent_6b,
        "divergence_badge": div_badge,
        "position": position,
        "position_reason": pos_reason,
        "top_bullish_catalysts": bulls,
        "top_bearish_catalysts": bears,
        "after_hours_count": ah_count,
        "after_hours_mean_sent": ah_sent,
    }
