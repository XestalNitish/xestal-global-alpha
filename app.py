

from __future__ import annotations

import csv
import html
import importlib.util
from pathlib import Path
from typing import Any, Dict, List, Optional

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import streamlit as st

from src import __version__
from src.branding import (
    AUTHOR_LINKS,
    BRAND_NAME,
    BRAND_TAGLINE,
    LIVE_PROJECTS,
    LOGO_PATH,
    compute_verdict_and_move_range,
    load_logo_svg,
)
from src.config import CACHE_DIR, DATA_RUNS_DIR, PRESETS, REPORTS_DIR, REPORTS_RUNS_DIR, Settings, ensure_dirs
from src.research_data import get_structured_research
from src.secrets_helper import install_log_redaction_filter, mask_secret_status, redact_sensitive_text
from src.utils import read_json, sanitize_http_url

ensure_dirs()
install_log_redaction_filter()

st.set_page_config(
    page_title=f"{BRAND_NAME} — Quantitative Terminal",
    page_icon=str(LOGO_PATH) if LOGO_PATH.exists() else None,
    layout="wide",
    initial_sidebar_state="expanded",
)

_HAS_HF_STACK = bool(importlib.util.find_spec("torch") and importlib.util.find_spec("transformers"))

# --- Spatial Glass + Sculpted Claymorphism CSS (Dark Obsidian Edition) ---
st.markdown(
    """
    <style>
      @keyframes floatGlow {
        0%, 100% { background-position: 0% 20%, 100% 80%, 50% 0%; }
        50% { background-position: 18% 40%, 82% 55%, 60% 18%; }
      }
      @keyframes riseIn {
        from { opacity: 0; transform: translateY(10px) scale(0.99); }
        to { opacity: 1; transform: translateY(0) scale(1); }
      }
      @keyframes pulseNode {
        0%, 100% { box-shadow: 0 0 0 0 rgba(16, 185, 129, 0.55); }
        50% { box-shadow: 0 0 0 7px rgba(16, 185, 129, 0); }
      }
      @keyframes logoLift {
        0%, 100% { transform: translateY(0); }
        50% { transform: translateY(-3px); }
      }
      .stApp {
        background:
          radial-gradient(ellipse 65% 50% at 10% 10%, rgba(14, 165, 233, 0.18), transparent 65%),
          radial-gradient(ellipse 55% 45% at 92% 85%, rgba(16, 185, 129, 0.14), transparent 62%),
          radial-gradient(ellipse 55% 40% at 50% 0%, rgba(29, 78, 216, 0.15), transparent 60%),
          #070b14;
        background-size: 130% 130%;
        animation: floatGlow 18s ease-in-out infinite;
        color: #eef4fb;
      }
      [data-testid="stAppViewContainer"] {
        background: transparent !important;
      }
      [data-testid="stDecoration"] {
        display: none !important;
      }
      header[data-testid="stHeader"],
      [data-testid="stHeader"] {
        background: transparent !important;
        backdrop-filter: none !important;
        -webkit-backdrop-filter: none !important;
        border-bottom: none !important;
        height: 2.85rem !important;
        z-index: 999 !important;
      }
      [data-testid="stToolbar"] {
        top: 0.25rem !important;
        right: 0.75rem !important;
        gap: 0.25rem !important;
        color: #cbd5e1 !important;
      }
      [data-testid="stToolbar"] button,
      [data-testid="stToolbar"] a,
      [data-testid="stExpandSidebarButton"] button,
      [data-testid="stExpandSidebarButton"] {
        color: #cbd5e1 !important;
        border-radius: 10px !important;
        transition: background 0.18s ease, color 0.18s ease, border-color 0.18s ease !important;
      }
      [data-testid="stToolbar"] button:hover,
      [data-testid="stToolbar"] a:hover,
      [data-testid="stExpandSidebarButton"] button:hover,
      [data-testid="stExpandSidebarButton"]:hover {
        background: rgba(56, 189, 248, 0.15) !important;
        color: #f8fafc !important;
      }
      [data-testid="stMainBlockContainer"],
      .main .block-container {
        padding-top: 2.6rem !important;
        padding-bottom: 2rem !important;
      }
      [data-testid="stSidebar"] {
        background: linear-gradient(180deg, rgba(19, 28, 46, 0.82), rgba(10, 15, 27, 0.88));
        backdrop-filter: blur(22px) saturate(150%);
        border-right: 1px solid rgba(255, 255, 255, 0.09);
      }
      .xa-header {
        display:flex; align-items:center; gap:15px; padding:16px 22px; margin-bottom:16px;
        border-radius:22px;
        background: linear-gradient(145deg, rgba(28, 40, 64, 0.78), rgba(13, 20, 35, 0.68));
        backdrop-filter: blur(24px) saturate(160%);
        border: 1px solid rgba(255, 255, 255, 0.11);
        box-shadow: 0 22px 46px -20px rgba(0, 0, 0, 0.78), inset 0 1px 0 rgba(255, 255, 255, 0.15);
        animation: riseIn 0.5s cubic-bezier(0.22, 1, 0.36, 1) both;
      }
      .xa-logo-wrap {
        position:relative; width:48px; height:48px; padding:3px; border-radius:15px;
        background: linear-gradient(155deg, rgba(32, 46, 72, 0.9), rgba(15, 22, 38, 0.95));
        box-shadow: 8px 12px 24px -10px rgba(0,0,0,0.75), inset 1.5px 1.5px 3px rgba(255,255,255,0.14), inset -2px -3px 7px rgba(0,0,0,0.5);
        animation: logoLift 4.8s ease-in-out infinite;
        flex-shrink:0;
      }
      .xa-logo {
        width: 48px; height: 48px; padding: 3px; border-radius: 14px; flex-shrink: 0;
        background: linear-gradient(155deg, rgba(32, 46, 72, 0.9), rgba(15, 22, 38, 0.95));
        box-shadow: 6px 10px 18px -8px rgba(0,0,0,0.72), inset 1px 1px 2px rgba(255,255,255,0.14), inset -2px -2px 5px rgba(0,0,0,0.48);
      }
      .xa-sidebar-brand {
        display: flex; align-items: center; gap: 12px; margin-bottom: 14px;
      }
      .xa-sidebar-brand-name { font-size: 15px; font-weight: 700; color: #eef4fb; line-height: 1.2; }
      .xa-sidebar-brand-meta { font-size: 11.5px; color: #9aa6b5; margin-top: 3px; font-family: ui-monospace, Consolas, monospace; }
      .xa-logo svg, .xa-logo-wrap svg { width:100%; height:100%; display:block; border-radius:12px; }
      .xa-live-dot {
        position:absolute; top:4px; right:4px; width:8px; height:8px; border-radius:50%;
        background:#10b981; animation: pulseNode 2.2s ease-in-out infinite;
      }
      .xa-title {
        margin:0; font-size:22px; font-weight:700; letter-spacing:-0.02em;
        background: linear-gradient(100deg, #f8fafc 18%, #7dd3fc 65%, #6ee7b7 100%);
        -webkit-background-clip: text; background-clip: text; color: transparent;
      }
      .xa-sub { margin:2px 0 0; font-size:12.5px; color:#a6b4c8; }
      .xa-pill {
        display:inline-flex; align-items:center; padding:5px 12px; border-radius:999px;
        font-size:11px; font-weight:650; border:1px solid rgba(255,255,255,0.14); margin-right:6px;
        box-shadow: inset 1px 1px 2px rgba(255,255,255,0.14), inset -2px -2px 5px rgba(0,0,0,0.35), 0 6px 14px -8px rgba(0,0,0,0.7);
      }
      .xa-pill-free { background: linear-gradient(145deg, rgba(14,116,180,0.42), rgba(12,48,86,0.68)); border-color: rgba(56,189,248,0.38); color:#bae6fd; }
      .xa-pill-social { background: linear-gradient(145deg, rgba(16,185,129,0.36), rgba(8,56,44,0.7)); border-color: rgba(52,211,153,0.42); color:#a7f3d0; }
      .xa-pill-buy { background: linear-gradient(145deg, rgba(16,185,129,0.40), rgba(6,78,59,0.75)); border-color: rgba(52,211,153,0.48); color:#a7f3d0; }
      .xa-pill-sell { background: linear-gradient(145deg, rgba(239,68,68,0.38), rgba(100,22,28,0.74)); border-color: rgba(248,113,113,0.45); color:#fecaca; }
      .xa-pill-wait { background: linear-gradient(145deg, rgba(45,58,82,0.82), rgba(20,28,44,0.9)); border-color: rgba(148,163,184,0.28); color:#dbeafe; }
      .xa-card {
        background: linear-gradient(155deg, rgba(30, 42, 66, 0.86), rgba(15, 22, 38, 0.90));
        backdrop-filter: blur(18px);
        border: 1px solid rgba(255, 255, 255, 0.09);
        border-radius: 20px; padding: 15px 17px; margin-bottom: 12px;
        box-shadow: 10px 14px 26px -12px rgba(0,0,0,0.72), inset 1.5px 1.5px 3px rgba(255,255,255,0.13), inset -3px -4px 8px rgba(0,0,0,0.48);
        transition: transform 0.24s cubic-bezier(0.22,1,0.36,1), border-color 0.2s ease, box-shadow 0.24s ease;
        animation: riseIn 0.48s cubic-bezier(0.22,1,0.36,1) both;
      }
      .xa-card:hover {
        transform: translateY(-4px) scale(1.015);
        border-color: rgba(56,189,248,0.32);
        box-shadow: 0 18px 34px -12px rgba(2,132,199,0.28), inset 1.5px 1.5px 4px rgba(255,255,255,0.19), inset -2px -3px 8px rgba(0,0,0,0.42);
      }
      .xa-kpi-label { font-size:10.5px; text-transform:uppercase; letter-spacing:0.06em; color:#7c8da3; font-weight:700; }
      .xa-kpi-val { font-family:ui-monospace,Consolas,monospace; font-variant-numeric:tabular-nums; font-size:21px; font-weight:700; color:#eef4fb; margin-top:4px; }
      .xa-kpi-sub { font-size:11px; color:#9aa6b5; margin-top:2px; }
      .xa-pos { color:#34d399 !important; }
      .xa-neg { color:#f87171 !important; }
      .xa-mono { font-family:ui-monospace,Consolas,monospace; font-variant-numeric:tabular-nums; }
      .xa-ladder-row {
        display:flex; justify-content:space-between; padding:8px 13px; margin-bottom:6px; font-size:12.5px;
        background: linear-gradient(155deg, rgba(28, 40, 62, 0.86), rgba(15, 22, 38, 0.90));
        border: 1px solid rgba(255, 255, 255, 0.08); border-radius: 13px;
        box-shadow: 6px 8px 18px -8px rgba(0,0,0,0.68), inset 1px 1px 2px rgba(255,255,255,0.10), inset -2px -2px 6px rgba(0,0,0,0.42);
        transition: transform 0.2s cubic-bezier(0.22,1,0.36,1);
      }
      .xa-ladder-row:hover { transform: translateX(4px); }
      .xa-proj-card {
        background: linear-gradient(155deg, rgba(30, 42, 66, 0.86), rgba(15, 22, 38, 0.90));
        border: 1px solid rgba(255, 255, 255, 0.09); border-radius: 18px;
        padding: 15px 17px; margin-bottom: 12px; min-height: 96px;
        box-shadow: 10px 14px 26px -12px rgba(0,0,0,0.72), inset 1.5px 1.5px 3px rgba(255,255,255,0.12), inset -3px -4px 8px rgba(0,0,0,0.46);
        transition: transform 0.24s cubic-bezier(0.22,1,0.36,1), border-color 0.2s ease;
      }
      .xa-proj-card:hover { transform: translateY(-4px); border-color: rgba(16,185,129,0.42); }
      .xa-proj-card a { color:#7dd3fc; font-weight:700; text-decoration:none; font-size:13.5px; }
      .xa-proj-card a:hover { color:#a7f3d0; text-decoration:underline; }
      .xa-proj-desc { color:#a6b4c8; font-size:12px; margin-top:5px; line-height:1.45; }
      .xa-sidebar-links a {
        display:block; padding:7px 11px; margin-bottom:6px; border-radius:12px;
        background: linear-gradient(155deg, rgba(28, 40, 62, 0.85), rgba(15, 22, 38, 0.92));
        border: 1px solid rgba(255, 255, 255, 0.08);
        box-shadow: 5px 7px 16px -8px rgba(0,0,0,0.65), inset 1px 1px 2px rgba(255,255,255,0.10), inset -2px -2px 5px rgba(0,0,0,0.42);
        color:#dbeafe; text-decoration:none; font-size:12px; font-weight:600;
        transition: transform 0.18s cubic-bezier(0.22,1,0.36,1), border-color 0.18s ease;
      }
      .xa-sidebar-links a:hover { transform: translateX(3px); border-color: rgba(56,189,248,0.45); color:#ffffff; }
      .xa-verdict-box {
        background: linear-gradient(145deg, rgba(28, 40, 64, 0.80), rgba(12, 18, 32, 0.78));
        backdrop-filter: blur(22px) saturate(155%);
        border: 1px solid rgba(148, 197, 255, 0.22);
        border-radius: 22px; padding: 16px 20px; display: flex; gap: 22px;
        align-items: center; flex-wrap: wrap; margin: 10px 0 14px;
        box-shadow: 0 22px 44px -18px rgba(0,0,0,0.78), inset 0 1px 0 rgba(255,255,255,0.15);
      }
      .xa-verdict-word {
        font-family:ui-monospace,Consolas,monospace; font-size:22px; font-weight:800;
        letter-spacing:0.08em; padding:7px 18px; border-radius:15px; display:inline-block;
        box-shadow: 6px 10px 20px -8px rgba(0,0,0,0.7), inset 1.5px 1.5px 3px rgba(255,255,255,0.18);
      }
      .xa-range-bar { width:100%; margin-top:6px; padding-top:10px; border-top:1px solid rgba(255,255,255,0.08); }
      .xa-range-track {
        position:relative; height:10px; border-radius:999px;
        background: linear-gradient(90deg, rgba(248,113,113,0.68), rgba(148,163,184,0.35), rgba(52,211,153,0.72));
        box-shadow: inset 2px 2px 5px rgba(0,0,0,0.55);
      }
      .xa-dot-last { position:absolute; top:50%; width:15px; height:15px; border-radius:50%; background:#f8fafc; border:3px solid #0ea5e9; transform:translate(-50%,-50%); box-shadow:0 2px 8px rgba(0,0,0,0.65); }
      .xa-dot-pred { position:absolute; top:50%; width:10px; height:10px; border-radius:50%; background:#10b981; border:2px solid #fff; transform:translate(-50%,-50%); }
      [data-testid="stTabs"] [role="tablist"] {
        background: linear-gradient(145deg, rgba(22,32,52,0.72), rgba(11,17,30,0.62));
        backdrop-filter: blur(18px); border: 1px solid rgba(255,255,255,0.09);
        border-radius: 18px; padding: 6px 10px; gap: 6px;
        box-shadow: 0 14px 28px -14px rgba(0,0,0,0.68), inset 0 1px 0 rgba(255,255,255,0.10);
      }
      .stButton > button[kind="primary"] {
        background: linear-gradient(135deg, #0ea5e9 0%, #10b981 100%) !important;
        border: 1px solid rgba(255,255,255,0.26) !important; border-radius: 14px !important;
        box-shadow: 0 10px 22px -8px rgba(14,165,233,0.55), inset 1.5px 1.5px 3px rgba(255,255,255,0.35) !important;
        transition: transform 0.2s cubic-bezier(0.22,1,0.36,1) !important;
      }
      .stButton > button[kind="primary"]:hover { transform: translateY(-2px) !important; }
      @media (prefers-reduced-motion: reduce) {
        *, *::before, *::after { animation-duration: 0.01ms !important; transition-duration: 0.01ms !important; }
      }
      /* === Full Mobile-Responsive Layout (360px - 768px) === */
      [data-testid="stTabs"] [role="tablist"] {
        overflow-x: auto !important;
        flex-wrap: nowrap !important;
        -webkit-overflow-scrolling: touch;
        scrollbar-width: none;
      }
      [data-testid="stTabs"] [role="tablist"]::-webkit-scrollbar { display: none; }
      [data-testid="stTabs"] button[role="tab"] {
        white-space: nowrap !important;
        flex-shrink: 0 !important;
        min-height: 40px !important;
      }
      [data-testid="stDataFrame"] {
        max-width: 100% !important;
        overflow-x: auto !important;
        -webkit-overflow-scrolling: touch;
      }
      @media (max-width: 768px) {
        [data-testid="stMainBlockContainer"],
        .main .block-container {
          padding-top: 2.3rem !important;
          padding-left: 0.85rem !important;
          padding-right: 0.85rem !important;
          padding-bottom: 1.5rem !important;
        }
        [data-testid="stHorizontalBlock"] {
          flex-wrap: wrap !important;
          gap: 0.65rem !important;
        }
        [data-testid="stHorizontalBlock"] > [data-testid="column"],
        [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {
          min-width: 100% !important;
          flex: 1 1 100% !important;
          width: 100% !important;
        }
        .xa-header {
          flex-direction: column;
          align-items: flex-start;
          gap: 10px;
          padding: 14px 15px;
          border-radius: 18px;
        }
        .xa-logo-wrap { width: 40px; height: 40px; border-radius: 12px; }
        .xa-title { font-size: 18px; line-height: 1.25; }
        .xa-sub { font-size: 13px; line-height: 1.4; }
        .xa-pill { font-size: 12px; padding: 5px 11px; margin-bottom: 4px; }
        .xa-card { padding: 13px 15px; border-radius: 16px; margin-bottom: 8px; }
        .xa-kpi-label { font-size: 11.5px; }
        .xa-kpi-val { font-size: 20px; }
        .xa-kpi-sub { font-size: 12.5px; }
        .xa-verdict-box {
          flex-direction: column;
          align-items: stretch;
          gap: 12px;
          padding: 14px 15px;
          border-radius: 18px;
        }
        .xa-verdict-word { font-size: 20px; padding: 6px 16px; }
        .xa-ladder-row {
          font-size: 13.5px;
          padding: 10px 13px;
          min-height: 44px;
          align-items: center;
        }
        .xa-proj-card { min-height: auto; padding: 13px 15px; }
        .xa-proj-card a { font-size: 14px; }
        .xa-proj-desc { font-size: 13px; }
        .xa-sidebar-links a { font-size: 13px; padding: 9px 12px; min-height: 40px; display: flex; align-items: center; }
        .stButton > button,
        .stDownloadButton > button,
        .stLinkButton > a {
          min-height: 44px !important;
          font-size: 14px !important;
        }
        input, select, textarea { font-size: 14px !important; }
      }
      @media (max-width: 480px) {
        .xa-title { font-size: 16.5px; }
        .xa-range-labels {
          flex-direction: column !important;
          gap: 3px !important;
          font-size: 12px !important;
        }
      }
    </style>
    """,
    unsafe_allow_html=True,
)


def _esc(val: Any) -> str:
    return html.escape("" if val is None else str(val))


def _fmt(val: Any, digits: int = 2) -> str:
    try:
        if val is None or val == "" or pd.isna(val):
            return "—"
        return f"{float(val):,.{digits}f}"
    except Exception:
        return "—"


def _verdict_cls(word: str) -> str:
    if word == "BUY":
        return "xa-pill-buy"
    if word == "SELL":
        return "xa-pill-sell"
    return "xa-pill-wait"


def _list_runs() -> List[Dict[str, Any]]:
    runs: List[Dict[str, Any]] = []
    if not DATA_RUNS_DIR.exists():
        return runs
    for child in sorted(DATA_RUNS_DIR.iterdir(), key=lambda p: p.name, reverse=True):
        mf = child / "manifest.json"
        if child.is_dir() and mf.exists():
            try:
                m = read_json(mf)
                m["_has_ui_bundle"] = (child / "ui_bundle.json").exists()
                m["_has_report"] = (REPORTS_RUNS_DIR / child.name / "report.html").exists()
                runs.append(m)
            except Exception:
                continue
    return runs


def _load_run_bundle(slug: str) -> Dict[str, Any]:
    run_dir = DATA_RUNS_DIR / slug
    manifest = read_json(run_dir / "manifest.json")
    summary_df = pd.read_csv(run_dir / "ticker_summary.csv") if (run_dir / "ticker_summary.csv").exists() else pd.DataFrame()
    oos_metrics = read_json(run_dir / "oos_metrics.json") if (run_dir / "oos_metrics.json").exists() else {}
    ui_bundle = read_json(run_dir / "ui_bundle.json") if (run_dir / "ui_bundle.json").exists() else {}
    after_hours_df = pd.read_csv(run_dir / "after_hours_snapshot.csv") if (run_dir / "after_hours_snapshot.csv").exists() else pd.DataFrame()
    rep_path = REPORTS_RUNS_DIR / slug / "report.html"
    return {
        "manifest": manifest,
        "summary_df": summary_df,
        "oos_metrics": oos_metrics,
        "ui_bundle": ui_bundle,
        "after_hours_df": after_hours_df,
        "report_path": rep_path if rep_path.exists() else None,
    }


def _enrich_verdicts(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    out = df.copy()
    verdicts, tilts, up_pcts, down_pcts, up_ccys, down_ccys = [], [], [], [], [], []
    for _, r in out.iterrows():
        v = compute_verdict_and_move_range(
            position=str(r.get("position", "Flat / No Trade")),
            last_close=float(r["last_close"]) if pd.notna(r.get("last_close")) else None,
            pred_close=float(r["pred_close"]) if pd.notna(r.get("pred_close")) else None,
            band_low=float(r["band_low"]) if pd.notna(r.get("band_low")) else None,
            band_high=float(r["band_high"]) if pd.notna(r.get("band_high")) else None,
            currency=str(r.get("currency", "")),
        )
        verdicts.append(v["verdict"])
        tilts.append(v["tilt"])
        up_pcts.append(v["upside_pct"])
        down_pcts.append(v["downside_pct"])
        up_ccys.append(v["upside_ccy"])
        down_ccys.append(v["downside_ccy"])
    out["verdict"] = verdicts
    out["model_tilt"] = tilts
    out["upside_pct"] = up_pcts
    out["downside_pct"] = down_pcts
    out["upside_ccy"] = up_ccys
    out["downside_ccy"] = down_ccys
    return out


def _horizon_label(interval: Any, horizon: Any) -> str:
    try:
        h = int(horizon)
    except Exception:
        h = 1
    unit = "d" if str(interval) == "1d" else "h"
    return f"+{h}{unit}"


def _forecast_step_ts(dates: pd.DatetimeIndex, interval: str, horizon: int) -> pd.Timestamp:
    last_ts = dates[-1]
    h = max(1, int(horizon))
    if interval == "1d":
        return last_ts + pd.tseries.offsets.BDay(h)
    step = (dates[-1] - dates[-2]) if len(dates) >= 2 else pd.Timedelta(hours=1)
    return last_ts + step * h


def _plot_price_chart(
    ohlcv_tail: List[Dict],
    oos_series: List[Dict],
    row: pd.Series,
    pivots: Dict[str, float],
    *,
    interval: str = "1d",
    horizon: int = 1,
) -> plt.Figure:
    h_lbl = _horizon_label(interval, horizon)
    fig, ax = plt.subplots(figsize=(8.6, 3.8))
    fig.patch.set_facecolor("#0a0e14")
    ax.set_facecolor("#10151d")
    ax.tick_params(colors="#9aa6b5", labelsize=8)
    ax.grid(True, color="#1d2633", linewidth=0.6)
    for sp in ax.spines.values():
        sp.set_color("#202a38")

    dates = pd.to_datetime([d["ts"] for d in ohlcv_tail], utc=True)
    closes = [float(d["close"]) for d in ohlcv_tail]
    ax.plot(dates, closes, color="#3b82f6", linewidth=1.6, label=f"Close ({row.get('currency', '')})")

    if oos_series:
        od = pd.to_datetime([p["ts"] for p in oos_series], utc=True)
        oc = [p["pred_close_best"] for p in oos_series]
        mask = od >= dates.min()
        if mask.any():
            ax.plot(od[mask], np.array(oc)[mask], color="#d29922", linestyle="--", linewidth=1.1, label=f"OOS {row.get('best_reg_model', '')}")

    nxt = _forecast_step_ts(dates, interval=interval, horizon=horizon)
    ax.scatter([nxt], [float(row["pred_close"])], color="#e6edf3", edgecolor="#3b82f6", s=44, zorder=5, label=f"n{h_lbl} Forecast")
    ax.vlines(nxt, float(row["band_low"]), float(row["band_high"]), color="#6aa9f7", linewidth=2.4, alpha=0.75, label="±1×OOS RMSE")

    if pivots.get("R1"):
        ax.axhline(float(pivots["R1"]), color="#d94141", linestyle=":", linewidth=0.9, alpha=0.7, label=f"R1 {_fmt(pivots['R1'])}")
    if pivots.get("S1"):
        ax.axhline(float(pivots["S1"]), color="#2ea043", linestyle=":", linewidth=0.9, alpha=0.7, label=f"S1 {_fmt(pivots['S1'])}")

    ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m-%d"))
    fig.autofmt_xdate(rotation=18)
    ax.legend(loc="upper left", fontsize=7.5, facecolor="#0a0e14", edgecolor="#202a38", labelcolor="#c9d6e5", ncol=3)
    ax.set_title(f"{row['ticker']} — Price, OOS Overlay & {h_lbl} Forecast", color="#e6edf3", fontsize=10, pad=8)
    return fig


def _plot_bars(df: pd.DataFrame, col: str, zero: float, lower_better: bool, title: str, suffix: str) -> plt.Figure:
    fig, ax = plt.subplots(figsize=(5.5, 3.0))
    fig.patch.set_facecolor("#0a0e14")
    ax.set_facecolor("#10151d")
    ax.tick_params(colors="#9aa6b5", labelsize=8)
    ax.grid(True, axis="y", color="#1d2633", linewidth=0.6)
    for sp in ax.spines.values():
        sp.set_color("#202a38")
    vals = df[col].astype(float).to_numpy()
    colors = [("#2ea043" if (v < zero if lower_better else v > zero + 0.02) else "#d94141") for v in vals]
    ax.bar(df["ticker"].astype(str), vals, color=colors, alpha=0.85)
    ax.axhline(zero, color="#657283", linestyle="--", linewidth=0.9)
    ax.set_title(title, color="#e6edf3", fontsize=9.5)
    ax.tick_params(axis="x", rotation=20)
    if suffix:
        ax.set_ylabel(suffix, color="#8b949e", fontsize=8)
    return fig


def _plot_sentiment(ohlcv_tail: List[Dict]) -> plt.Figure:
    fig, ax = plt.subplots(figsize=(5.5, 2.7))
    fig.patch.set_facecolor("#0a0e14")
    ax.set_facecolor("#10151d")
    ax.tick_params(colors="#9aa6b5", labelsize=8)
    ax.grid(True, axis="y", color="#1d2633", linewidth=0.6)
    for sp in ax.spines.values():
        sp.set_color("#202a38")
    tail = ohlcv_tail[-60:]
    dates = pd.to_datetime([d["ts"] for d in tail], utc=True)
    vals = np.array([float(d.get("sent_roll_6b") or 0.0) for d in tail])
    colors = np.where(vals >= 0, "#2ea043", "#d94141")
    ax.bar(dates, vals, color=colors, alpha=0.8, width=0.85)
    ax.axhline(0.0, color="#657283", linewidth=0.8)
    ax.set_ylim(-1.05, 1.05)
    ax.set_title("Rolling 6-Bar Sentiment (-1 to +1)", color="#e6edf3", fontsize=9.5)
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%m-%d"))
    return fig


def _cache_summary() -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for sub in ("prices", "news_free", "apify"):
        d = CACHE_DIR / sub
        if not d.exists():
            out[sub] = (0, 0.0)
            continue
        files = [f for f in d.rglob("*") if f.is_file()]
        out[sub] = (len(files), round(sum(f.stat().st_size for f in files) / 1024.0, 1))
    return out


# --- Sidebar: Brand, Author Links, Run Selector & Safe Pipeline Runner ---
base_settings = Settings.from_env()
install_log_redaction_filter((base_settings.apify_token, base_settings.exa_api_key))
secret_status = mask_secret_status(("APIFY_TOKEN", "APIFY_ACTOR_ID", "EXA_API_KEY"))
logo_svg = load_logo_svg()

with st.sidebar:
    st.markdown(
        f"""
        <div class="xa-sidebar-brand">
          <div class="xa-logo">{logo_svg}</div>
          <div>
            <div class="xa-sidebar-brand-name">{_esc(BRAND_NAME)}</div>
            <div class="xa-sidebar-brand-meta">v{_esc(__version__)} · CPU-first</div>
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    st.markdown(
        '<div class="xa-sidebar-links">'
        + "".join(
            f'<a href="{html.escape(url)}" target="_blank" rel="noopener noreferrer">{html.escape(label)}</a>'
            for label, url in AUTHOR_LINKS.items()
        )
        + "</div>",
        unsafe_allow_html=True,
    )
    st.divider()

    runs = _list_runs()
    if runs:
        slug_options = [r["run_slug"] for r in runs]
        selected_slug = st.selectbox("Saved Run Snapshot", slug_options, index=0)
    else:
        selected_slug = None
        st.info("No saved runs yet. Execute a free run below.")

    st.divider()
    st.markdown("### Run Analysis (Safe / Free Default)")
    preset_pick = st.selectbox("Preset Universe", ["custom"] + sorted(PRESETS.keys()), index=0)
    default_tks = ", ".join(PRESETS[preset_pick]) if preset_pick != "custom" else "RELIANCE.NS, AAPL"
    tickers_input = st.text_input("Tickers / Company Names", value=default_tks)
    c1, c2 = st.columns(2)
    interval = c1.selectbox("Data Interval", ["1d", "1h"], index=0)
    horizon_unit_lbl = "trading days" if interval == "1d" else "1h bars"
    horizon_preset = c2.selectbox(
        "Horizon Preset",
        ["1", "3", "5", "7", "10", "14", "20", "Custom"],
        index=0,
    )
    if horizon_preset == "Custom":
        horizon = st.slider(
            f"Forecast Horizon ({horizon_unit_lbl})",
            min_value=1,
            max_value=20,
            value=5,
            step=1,
        )
    else:
        horizon = int(horizon_preset)
    st.caption(f"Selected horizon: **`n+{horizon}{'d' if interval == '1d' else 'h'}`** ({horizon} {horizon_unit_lbl} · zero-leakage purge gap = {horizon + max(2, horizon)} bars)")
    mode = st.selectbox("Mode", ["live", "cached"], index=0)

    if _HAS_HF_STACK:
        skip_sent = st.checkbox("Skip HF Sentiment (faster)", value=False)
    else:
        skip_sent = True
        st.caption("HF/PyTorch not installed in this lean runtime — running fast price+news mode (`--skip-sentiment`).")

    byok_apify = ""
    byok_actor_id = ""
    byok_exa = ""
    with st.expander("Optional Session Keys (In-Memory Only)", expanded=False):
        st.caption("Keys entered here stay strictly in memory for this session — never saved to disk, env, logs, or reports.")
        byok_apify = st.text_input("APIFY_TOKEN", value="", type="password", autocomplete="off")
        byok_actor_id = st.text_input("APIFY_ACTOR_ID (optional)", value="", type="password", autocomplete="off")
        byok_exa = st.text_input("EXA_API_KEY", value="", type="password", autocomplete="off")

    ephemeral_overrides = {
        k: v for k, v in (
            ("APIFY_TOKEN", byok_apify),
            ("APIFY_ACTOR_ID", byok_actor_id),
            ("EXA_API_KEY", byok_exa),
        )
        if v and v.strip()
    }
    run_settings = Settings.from_env(overrides=ephemeral_overrides) if ephemeral_overrides else base_settings

    apify_ready = bool(run_settings.apify_token and run_settings.apify_actor_id)
    exa_ready = bool(run_settings.exa_api_key)
    allow_credits = st.checkbox("Allow optional paid/credit APIs (Apify/Exa)", value=False)
    use_apify = st.checkbox("Use Apify Actor", value=False, disabled=not (allow_credits and apify_ready))
    use_exa = st.checkbox("Use Exa.ai", value=False, disabled=not (allow_credits and exa_ready))
    st.caption(
        "Runtime keys — "
        + " · ".join(
            f"`{k}`: {'set' if info['available'] else 'unset'} ({info['source']})"
            for k, info in secret_status.items()
        )
        + f" · Proxy: `{run_settings.apify_proxy_group}`"
    )
    if ephemeral_overrides:
        st.caption("Session override active in memory only (not persisted).")

    if st.button("Run Analysis", type="primary", use_container_width=True):
        parsed = [t.strip() for t in tickers_input.split(",") if t.strip()]
        if not parsed:
            st.error("Enter at least one ticker or company name.")
        else:
            with st.spinner("Running leak-free pipeline..."):
                try:
                    from src.pipeline import run_pipeline

                    res = run_pipeline(
                        parsed,
                        interval=interval,
                        horizon=int(horizon),
                        mode=mode,
                        skip_sentiment=skip_sent,
                        use_apify=use_apify,
                        use_exa=use_exa,
                        settings=run_settings,
                    )
                    st.success(f"Completed: `{res['manifest']['run_slug']}`")
                    st.rerun()
                except Exception as exc:
                    safe_err = redact_sensitive_text(
                        f"{type(exc).__name__}: {exc}",
                        (run_settings.apify_token, run_settings.exa_api_key, byok_apify, byok_exa),
                    )
                    st.error(f"Run failed: {safe_err}")

# --- Main Brand Header ---
run_bundle = _load_run_bundle(selected_slug) if selected_slug else None
tier_text = run_bundle["manifest"].get("source_tier", "No Run") if run_bundle else "No Run Loaded"
tier_cls = "xa-pill-social" if tier_text == "Social+News" else "xa-pill-free"

st.markdown(
    f"""
    <div class="xa-header">
      <div class="xa-logo-wrap">{logo_svg}<span class="xa-live-dot"></span></div>
      <div style="flex:1;">
        <h1 class="xa-title">{_esc(BRAND_NAME)}</h1>
        <p class="xa-sub">{_esc(BRAND_TAGLINE)}</p>
      </div>
      <div>
        <span class="xa-pill {tier_cls}">{_esc(tier_text)}</span>
        <span class="xa-pill xa-pill-wait">{"CPU+HF Ready" if _HAS_HF_STACK else "Lean Cloud Runtime"}</span>
      </div>
    </div>
    """,
    unsafe_allow_html=True,
)

if not _HAS_HF_STACK:
    st.info(
        "Lean CPU runtime detected (no PyTorch/Transformers baked in). Precomputed sentiment runs display fully; "
        "new runs execute cleanly in fast `--skip-sentiment` or `cached` mode to stay within free-tier RAM limits."
    )

tabs = st.tabs([
    "Overview",
    "Ticker Detail",
    "Diagnostics",
    "Research",
    "History & Cache",
    "Portfolio & Live Projects",
])

# --- TAB 1: OVERVIEW ---
with tabs[0]:
    if not run_bundle or run_bundle["summary_df"].empty:
        st.warning("No completed runs loaded. Use the sidebar to execute a free analysis run.")
    else:
        mf = run_bundle["manifest"]
        sdf = _enrich_verdicts(run_bundle["summary_df"])
        run_interval = str(mf.get("interval", "1d"))
        run_horizon = int(mf.get("horizon", 1))
        h_lbl = _horizon_label(run_interval, run_horizon)

        # Honest warning if any ticker lacked enough history for the chosen horizon
        for tk_key, oos_info in (run_bundle.get("oos_metrics") or {}).items():
            st_code = oos_info.get("status", "ok")
            if st_code != "ok":
                st.warning(f"**{tk_key}** (`{st_code}`): {oos_info.get('status_message') or 'Insufficient history for requested horizon.'}")

        deltas = pd.to_numeric(sdf["oos_delta_rmse_vs_naive_pct"], errors="coerce").dropna()
        rmses = pd.to_numeric(sdf["oos_price_rmse_pct"], errors="coerce").dropna()
        ics = pd.to_numeric(sdf["oos_spearman_ic"], errors="coerce").dropna()
        aucs = pd.to_numeric(sdf["oos_roc_auc"], errors="coerce").dropna()
        actionable = int((sdf["position"].isin(["Long", "Short"])).sum())

        k1, k2, k3, k4, k5 = st.columns(5)
        k1.markdown(f'<div class="xa-card"><div class="xa-kpi-label">Median Price RMSE%</div><div class="xa-kpi-val">{rmses.median():.3f}%</div><div class="xa-kpi-sub">{len(sdf)} asset(s) · {run_interval} {h_lbl}</div></div>', unsafe_allow_html=True)
        bd = deltas.min() if len(deltas) else 0.0
        k2.markdown(f'<div class="xa-card"><div class="xa-kpi-label">Best ΔRMSE vs Naive</div><div class="xa-kpi-val {"xa-pos" if bd < 0 else "xa-neg"}">{bd:+.3f}%</div><div class="xa-kpi-sub">&lt; 0% beats naive_persistence</div></div>', unsafe_allow_html=True)
        k3.markdown(f'<div class="xa-card"><div class="xa-kpi-label">Median Spearman IC</div><div class="xa-kpi-val">{ics.median():+.3f}</div><div class="xa-kpi-sub">Predicted vs realized rank</div></div>', unsafe_allow_html=True)
        ma = aucs.median() if len(aucs) else 0.5
        k4.markdown(f'<div class="xa-card"><div class="xa-kpi-label">Median ROC-AUC</div><div class="xa-kpi-val {"xa-pos" if ma >= 0.53 else ""}">{ma:.3f}</div><div class="xa-kpi-sub">0.500 = coin flip</div></div>', unsafe_allow_html=True)
        k5.markdown(f'<div class="xa-card"><div class="xa-kpi-label">OOS Gate / Items</div><div class="xa-kpi-val">{actionable}/{len(sdf)} Active</div><div class="xa-kpi-sub">{mf.get("validation_stats", {}).get("valid_count", 0)} validated items</div></div>', unsafe_allow_html=True)

        st.caption(
            "Native currencies are never summed across exchanges. **Verdict (`BUY`/`SELL`/`WAIT`)** is strictly OOS-gated. "
            "**Upside / Downside %** reflects the `±1×OOS RMSE` uncertainty band relative to Last Close — **NOT** guaranteed profit or loss. "
            "`1-MAPE%` is a price-scale sanity check only."
        )

        # Quick filter controls
        fc1, fc2 = st.columns([2, 1])
        search_q = fc1.text_input("Filter ticker / company", "", placeholder="RELIANCE, AAPL, 0700.HK...")
        ex_opts = ["All Exchanges"] + sorted(sdf["exchange_label"].dropna().unique().tolist())
        ex_pick = fc2.selectbox("Exchange", ex_opts)

        fdf = sdf.copy()
        if ex_pick != "All Exchanges":
            fdf = fdf[fdf["exchange_label"] == ex_pick]
        if search_q.strip():
            ql = search_q.strip().lower()
            fdf = fdf[
                fdf["ticker"].str.lower().str.contains(ql)
                | fdf["asset_name"].str.lower().str.contains(ql)
            ]

        display_cols = [
            "ticker",
            "currency",
            "verdict",
            "last_close",
            "pred_close",
            "pred_ret_pct",
            "upside_pct",
            "downside_pct",
            "oos_delta_rmse_vs_naive_pct",
            "oos_mae_native",
            "oos_roc_auc",
            "oos_balanced_acc",
            "oos_spearman_ic",
            "oos_scale_sanity_1_minus_mape_pct",
            "sent_coverage_pct",
            "position",
        ]
        for ex_lbl, grp in fdf.groupby("exchange_label", sort=True):
            st.markdown(f"#### {_esc(ex_lbl)} — native currency preserved ({len(grp)} row(s))")
            cols_present = [c for c in display_cols if c in grp.columns]
            st.dataframe(
                grp[cols_present].rename(columns={
                    "pred_ret_pct": "exp_ret_%",
                    "upside_pct": "max_up_1σ_%",
                    "downside_pct": "max_dn_1σ_%",
                    "oos_delta_rmse_vs_naive_pct": "ΔRMSE_%",
                    "oos_mae_native": "MAE_native",
                    "oos_roc_auc": "ROC_AUC",
                    "oos_balanced_acc": "Bal_Acc",
                    "oos_spearman_ic": "IC",
                    "oos_scale_sanity_1_minus_mape_pct": "1-MAPE*_%",
                    "sent_coverage_pct": "Sent_Cov_%",
                }),
                use_container_width=True,
                hide_index=True,
            )

# --- TAB 2: TICKER DETAIL ---
with tabs[1]:
    if not run_bundle or run_bundle["summary_df"].empty:
        st.info("Load a run first.")
    else:
        sdf = _enrich_verdicts(run_bundle["summary_df"])
        tk_pick = st.selectbox("Select Ticker", sdf["ticker"].tolist())
        row = sdf[sdf["ticker"] == tk_pick].iloc[0]
        art = run_bundle["ui_bundle"].get(tk_pick, {})
        an = art.get("analytics", {})
        pivots = an.get("pivots") or {k: row.get(k, 0.0) for k in ("S2", "S1", "P", "R1", "R2")}
        oos_meta = run_bundle["oos_metrics"].get(tk_pick, {})

        mf_dt = run_bundle["manifest"]
        dt_interval = str(mf_dt.get("interval", "1d"))
        dt_horizon = int(row.get("horizon_bars") if pd.notna(row.get("horizon_bars")) else mf_dt.get("horizon", 1))
        dt_hlbl = _horizon_label(dt_interval, dt_horizon)
        if oos_meta.get("status", "ok") != "ok":
            st.warning(f"**{tk_pick}** (`{oos_meta.get('status')}`): {oos_meta.get('status_message') or 'Insufficient history for requested horizon.'}")
        vd = compute_verdict_and_move_range(
            position=str(row.get("position", "Flat / No Trade")),
            last_close=float(row["last_close"]),
            pred_close=float(row["pred_close"]),
            band_low=float(row["band_low"]),
            band_high=float(row["band_high"]),
            currency=str(row["currency"]),
        )
        ccy = row["currency"]
        r_lo = float(row["band_low"])
        r_hi = float(row["band_high"])
        r_span = max(r_hi - r_lo, 1e-6)
        last_pct = max(2.0, min(98.0, (float(row["last_close"]) - r_lo) / r_span * 100.0))
        pred_pct = max(2.0, min(98.0, (float(row["pred_close"]) - r_lo) / r_span * 100.0))
        st.markdown(
            f"""
            <div class="xa-verdict-box">
              <div>
                <div class="xa-kpi-label">One-Word Verdict ({_esc(dt_hlbl)})</div>
                <span class="xa-verdict-word {_verdict_cls(vd['verdict'])}">{vd['verdict']}</span>
              </div>
              <div>
                <div class="xa-kpi-label">Expected Move ({_esc(dt_hlbl)} Point)</div>
                <div class="xa-mono" style="font-size:16px;font-weight:700;">{vd['expected_change_ccy']:+.2f} {_esc(ccy)} ({vd['expected_change_pct']:+.2f}%) · {_esc(vd['tilt'])}</div>
              </div>
              <div>
                <div class="xa-kpi-label">Kitna Badhega (+1<span style="text-transform:none;">σ</span> Band)</div>
                <div class="xa-mono xa-pos" style="font-size:16px;font-weight:700;">+{vd['upside_ccy']:.2f} {_esc(ccy)} (+{vd['upside_pct']:.2f}%)</div>
              </div>
              <div>
                <div class="xa-kpi-label">Kitna Girega (−1<span style="text-transform:none;">σ</span> Band)</div>
                <div class="xa-mono xa-neg" style="font-size:16px;font-weight:700;">{vd['downside_ccy']:.2f} {_esc(ccy)} ({vd['downside_pct']:.2f}%)</div>
              </div>
              <div class="xa-range-bar">
                <div style="display:flex;justify-content:space-between;font-size:10.5px;color:#9aa6b5;margin-bottom:5px;" class="xa-mono xa-range-labels">
                  <span>−1σ Low: {_fmt(r_lo)}</span>
                  <span>Last (white): {_fmt(row['last_close'])} · n{dt_hlbl} (emerald): {_fmt(row['pred_close'])}</span>
                  <span>+1σ High: {_fmt(r_hi)}</span>
                </div>
                <div class="xa-range-track">
                  <div class="xa-dot-last" style="left:{last_pct:.1f}%;"></div>
                  <div class="xa-dot-pred" style="left:{pred_pct:.1f}%;"></div>
                </div>
              </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        st.caption(f"{vd['caveat']} | Horizon: `{dt_hlbl}` ({dt_horizon} {'trading day(s)' if dt_interval == '1d' else '1h bar(s)'}) | Gate: {row.get('position_reason', '—')} | Benchmark: `{row.get('benchmark_index')}`")

        left, right = st.columns([1.6, 1.0])
        with left:
            ohlcv_tail = art.get("ohlcv_tail") or []
            if ohlcv_tail:
                fig = _plot_price_chart(
                    ohlcv_tail,
                    art.get("oos_series") or [],
                    row,
                    pivots,
                    interval=dt_interval,
                    horizon=dt_horizon,
                )
                st.pyplot(fig, use_container_width=True)
                plt.close(fig)
            else:
                st.info("Legacy run without `ui_bundle.json` price tail. Re-run to render interactive price chart.")
        with right:
            st.markdown(f"#### Support / Resistance Ladder ({_esc(ccy)})")
            ladder = [
                ("Resistance R2", pivots.get("R2"), "#d94141"),
                ("Resistance R1", pivots.get("R1"), "#d94141"),
                ("Classic Pivot P", pivots.get("P"), "#d29922"),
                (f"n{dt_hlbl} Forecast ({row['pred_ret_pct']:+.2f}%)", row.get("pred_close"), "#6aa9f7"),
                ("Last Close", row.get("last_close"), "#3b82f6"),
                ("Support S1", pivots.get("S1"), "#2ea043"),
                ("Support S2", pivots.get("S2"), "#2ea043"),
            ]
            st.markdown(
                "".join(
                    f'<div class="xa-ladder-row" style="border-left:3px solid {color};">'
                    f'<span>{_esc(lbl)}</span><strong class="xa-mono">{_fmt(val)}</strong></div>'
                    for lbl, val, color in ladder
                ),
                unsafe_allow_html=True,
            )
            st.markdown(
                f"**RSI-14:** `{_fmt(row.get('rsi_14'), 1)}` ({_esc(row.get('rsi_regime', '—'))})  \n"
                f"**ATR-14%:** `{_fmt(row.get('atr_14_pct'), 2)}%`  \n"
                f"**Divergence:** {_esc(row.get('divergence_badge', '—'))}  \n"
                f"**Sent Coverage:** `{_fmt(row.get('sent_coverage_pct'), 2)}%`"
            )

        ah_items = art.get("after_hours_items") or []
        with st.expander(f"Post-Close After-Hours Snapshot — {len(ah_items)} item(s) isolated from training"):
            if ah_items:
                st.dataframe(pd.DataFrame(ah_items)[["published_utc", "source", "sentiment", "title"]], use_container_width=True, hide_index=True)
            else:
                st.write("No post-close items after latest completed session close.")

        c1, c2 = st.columns(2)
        with c1:
            st.markdown("#### Top Real Bullish Catalysts")
            bulls = an.get("top_bullish_catalysts") or []
            if bulls:
                for it in bulls:
                    u = sanitize_http_url(it.get("url"))
                    t = f"[{it['title']}]({u})" if u else it["title"]
                    st.markdown(f"- `{it['sentiment']:+.2f}` {t} *({it.get('publisher', '')}, {it.get('published_utc', '')} UTC)*")
            else:
                st.caption("No scored bullish headlines/posts.")
        with c2:
            st.markdown("#### Top Real Bearish Catalysts")
            bears = an.get("top_bearish_catalysts") or []
            if bears:
                for it in bears:
                    u = sanitize_http_url(it.get("url"))
                    t = f"[{it['title']}]({u})" if u else it["title"]
                    st.markdown(f"- `{it['sentiment']:+.2f}` {t} *({it.get('publisher', '')}, {it.get('published_utc', '')} UTC)*")
            else:
                st.caption("No scored bearish headlines/posts.")

        st.markdown("#### OOS Diagnostics (Purged Walk-Forward CV)")
        dc1, dc2 = st.columns(2)
        if oos_meta.get("regression_metrics"):
            dc1.dataframe(pd.DataFrame(oos_meta["regression_metrics"]), use_container_width=True, hide_index=True)
        if oos_meta.get("classification_metrics"):
            clf_clean = [
                {k: (v.get("calibration_gap") if k == "calibration" and isinstance(v, dict) else v) for k, v in m.items()}
                for m in oos_meta["classification_metrics"]
            ]
            dc2.dataframe(pd.DataFrame(clf_clean), use_container_width=True, hide_index=True)

# --- TAB 3: DIAGNOSTICS ---
with tabs[2]:
    if not run_bundle or run_bundle["summary_df"].empty:
        st.info("Load a run first.")
    else:
        sdf = run_bundle["summary_df"]
        c1, c2 = st.columns(2)
        f1 = _plot_bars(sdf, "oos_delta_rmse_vs_naive_pct", 0.0, True, "ΔRMSE% vs naive_persistence (< 0% beats naive)", "%")
        c1.pyplot(f1)
        plt.close(f1)
        f2 = _plot_bars(sdf, "oos_roc_auc", 0.50, False, "OOS Directional ROC-AUC (0.50 = coin flip)", "AUC")
        c2.pyplot(f2)
        plt.close(f2)

        tk_diag = st.selectbox("Sentiment Timeline Ticker", sdf["ticker"].tolist(), key="diag_tk")
        tail = (run_bundle["ui_bundle"].get(tk_diag) or {}).get("ohlcv_tail") or []
        if tail:
            fs = _plot_sentiment(tail)
            st.pyplot(fs)
            plt.close(fs)

        if run_bundle["report_path"]:
            rep_bytes = run_bundle["report_path"].read_bytes()
            st.download_button("Download Standalone report.html", data=rep_bytes, file_name=f"{selected_slug}_report.html", mime="text/html")

# --- TAB 4: RESEARCH ---
with tabs[3]:
    res = get_structured_research()
    st.markdown(f"### 1. Source Coverage & Tier Matrix *(Audit {res['audit_date']})*")
    st.dataframe(pd.DataFrame(res["source_matrix"]), use_container_width=True, hide_index=True)
    st.markdown("### 2. Field Availability Table *(Unavailable fields strictly `N/A`)*")
    st.dataframe(pd.DataFrame(res["field_availability"]), use_container_width=True, hide_index=True)
    rc1, rc2 = st.columns(2)
    with rc1:
        st.markdown("### 3. Anti-Leakage & Validation Controls")
        for n in res["anti_leakage_notes"]:
            st.markdown(f"**{n['control']}**  \n{n['rule']}")
    with rc2:
        st.markdown("### 4. Model & Regime Findings")
        for n in res["model_findings"]:
            st.markdown(f"**{n['topic']}**  \n{n['detail']}")
    st.markdown("### 5. Custom Apify Actor & Plug-In Architecture")
    pa = res["plugin_architecture"]
    st.markdown(
        f"- **Actor Slug:** `{pa['actor_id']}` ([GitHub repo]({pa['repo']}))  \n"
        f"- **Proxy Policy:** {pa['proxy_policy']}  \n"
        f"- **State / Cache:** {pa['state_cursor']}  \n"
        f"- **Cached Mode Safety:** {pa['cached_mode_safety']}"
    )

# --- TAB 5: HISTORY & CACHE ---
with tabs[4]:
    cs = _cache_summary()
    c1, c2, c3 = st.columns(3)
    c1.metric("OHLCV Price Cache", f"{cs['prices'][0]} files", f"{cs['prices'][1]} KB")
    c2.metric("Free News Cache", f"{cs['news_free'][0]} files", f"{cs['news_free'][1]} KB")
    c3.metric("Apify Cumulative Cache", f"{cs['apify'][0]} files", f"{cs['apify'][1]} KB")

    if runs:
        hist_rows = [
            {
                "run_slug": r["run_slug"],
                "generated_utc": r.get("generated_utc"),
                "tickers": ", ".join(r.get("tickers_resolved", [])),
                "interval": r.get("interval"),
                "horizon": _horizon_label(r.get("interval", "1d"), r.get("horizon", 1)),
                "mode": r.get("mode"),
                "source_tier": r.get("source_tier"),
            }
            for r in runs
        ]
        st.dataframe(pd.DataFrame(hist_rows), use_container_width=True, hide_index=True)

    legacy_html = REPORTS_DIR / "report.html"
    if legacy_html.exists():
        st.download_button("Download reports/report.html", data=legacy_html.read_bytes(), file_name="report.html", mime="text/html")

# --- TAB 6: PORTFOLIO & LIVE PROJECTS ---
with tabs[5]:
    st.markdown("### Author & Portfolio")
    cols_auth = st.columns(len(AUTHOR_LINKS))
    for col, (lbl, url) in zip(cols_auth, AUTHOR_LINKS.items()):
        col.link_button(lbl, url, use_container_width=True)

    st.markdown("### Live AI Projects by X-Estal Nitish")
    proj_cols = st.columns(2)
    for idx, proj in enumerate(LIVE_PROJECTS):
        with proj_cols[idx % 2]:
            st.markdown(
                f"""
                <div class="xa-proj-card">
                  <a href="{html.escape(proj['url'])}" target="_blank" rel="noopener noreferrer">{html.escape(proj['name'])} →</a>
                  <div class="xa-proj-desc">{html.escape(proj['description'])}</div>
                </div>
                """,
                unsafe_allow_html=True,
            )

st.divider()
st.caption(
    "Xestal Global Alpha · Research & educational analytics only — not financial advice. "
    "Built by Nitish Kumar (`XestalNitish`). Zero fabricated counts or guaranteed return claims."
)
