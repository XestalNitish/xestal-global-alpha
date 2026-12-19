"""Brand identity, portfolio links, live projects, and honest one-word verdict helper."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

LOGO_PATH = Path(__file__).resolve().parent.parent / "assets" / "logo.svg"

BRAND_NAME = "Xestal Global Alpha"
BRAND_TAGLINE = "Global Stock, ETF & Crypto Sentiment + Leak-Free n+1 Forecasting"

AUTHOR_LINKS: Dict[str, str] = {
    "Portfolio": "https://xestal-nitish-portfolio.streamlit.app",
    "GitHub": "https://github.com/XestalNitish",
    "LinkedIn": "https://www.linkedin.com/in/nitish-kumar-ai",
    "Instagram": "https://www.instagram.com/x_estal_nitish",
}

LIVE_PROJECTS: List[Dict[str, str]] = [
    {
        "name": "Ultimate Coding Agent",
        "url": "https://ultimate-coding-agent-by-x-estal-nitish.streamlit.app",
        "description": "Autonomous multi-step coding assistant for planning, generating, and debugging code.",
    },
    {
        "name": "X-Estal Enterprise Hybrid RAG Engine",
        "url": "https://xestal-enterprise-rag-engine-by-x-estal-nitish.streamlit.app",
        "description": "Hybrid dense + lexical retrieval engine for grounded enterprise Q&A over documents.",
    },
    {
        "name": "Invoice & Document Processing Agent",
        "url": "https://invoice-processing-agent-by-x-estal-nitish.streamlit.app",
        "description": "Structured extraction and validation pipeline for invoices and business documents.",
    },
    {
        "name": "X-Estal Research Agent",
        "url": "https://xestal-research-agent-by-x-estal-nitish.streamlit.app",
        "description": "Automated research synthesis agent producing structured, cited briefs.",
    },
    {
        "name": "Code Dev Agent",
        "url": "https://code-dev-agent-by-x-estal-nitish.streamlit.app",
        "description": "Focused developer workflow agent for rapid prototyping and code reviews.",
    },
    {
        "name": "Brain Tumor Classifier",
        "url": "https://brain-tumor-classifier-by-x-estal-nitish.streamlit.app",
        "description": "Medical imaging classification app for MRI brain tumor screening research.",
    },
    {
        "name": "Bitcoin Close Price Predictor",
        "url": "https://x-estal-nitish-bit-coin-price-predictor.streamlit.app",
        "description": "BTC next-bar close forecasting research app with honest baseline comparisons.",
    },
]


def load_logo_svg() -> str:
    """Return raw logo SVG string if present."""
    if LOGO_PATH.exists():
        return LOGO_PATH.read_text(encoding="utf-8")
    return ""


def compute_verdict_and_move_range(
    *,
    position: str,
    last_close: Optional[float],
    pred_close: Optional[float],
    band_low: Optional[float],
    band_high: Optional[float],
    currency: str = "",
) -> Dict[str, Any]:
    """Compute honest one-word verdict + OOS ±1×RMSE upside/downside move estimate.

    Strictly derived from real model outputs & OOS gate:
      - OOS-gated `Long`  -> `BUY`
      - OOS-gated `Short` -> `SELL`
      - Otherwise         -> `WAIT` (honest default when OOS edge is unmet)

    `upside_*` ("kitna badh sakta hai") and `downside_*` ("kitna gir sakta hai")
    correspond strictly to the ±1×OOS RMSE band around `pred_close` relative to
    `last_close` — NEVER presented as guaranteed future gain or loss.
    """
    pos_norm = str(position or "Flat / No Trade").strip().lower()
    if pos_norm == "long":
        verdict = "BUY"
    elif pos_norm == "short":
        verdict = "SELL"
    else:
        verdict = "WAIT"

    if last_close is None or pred_close is None or last_close <= 0:
        return {
            "verdict": verdict,
            "tilt": "Neutral",
            "currency": currency,
            "expected_change_ccy": 0.0,
            "expected_change_pct": 0.0,
            "upside_ccy": 0.0,
            "upside_pct": 0.0,
            "downside_ccy": 0.0,
            "downside_pct": 0.0,
            "caveat": "OOS ±1×RMSE uncertainty range (not guaranteed).",
        }

    lc = float(last_close)
    pc = float(pred_close)
    bl = float(band_low) if band_low is not None else pc
    bh = float(band_high) if band_high is not None else pc

    exp_ccy = pc - lc
    exp_pct = (exp_ccy / lc) * 100.0
    up_ccy = max(0.0, bh - lc)
    up_pct = (up_ccy / lc) * 100.0
    down_ccy = min(0.0, bl - lc)
    down_pct = (down_ccy / lc) * 100.0

    if exp_pct >= 0.25:
        tilt = "Slightly Up"
    elif exp_pct <= -0.25:
        tilt = "Slightly Down"
    else:
        tilt = "Flat / Sideways"

    return {
        "verdict": verdict,
        "tilt": tilt,
        "currency": currency,
        "expected_change_ccy": round(exp_ccy, 4),
        "expected_change_pct": round(exp_pct, 3),
        "upside_ccy": round(up_ccy, 4),
        "upside_pct": round(up_pct, 3),
        "downside_ccy": round(down_ccy, 4),
        "downside_pct": round(down_pct, 3),
        "caveat": "OOS ±1×RMSE uncertainty band — NOT guaranteed gain/loss.",
    }
