"""Self-contained interactive HTML report with base64 Matplotlib charts & per-exchange leaderboards."""

from __future__ import annotations

import base64
import html
import io
from collections import defaultdict
from pathlib import Path
from typing import Dict, List

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from src.branding import AUTHOR_LINKS, LIVE_PROJECTS, compute_verdict_and_move_range, load_logo_svg
from src.utils import sanitize_http_url


def _fig_to_b64(fig: plt.Figure) -> str:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=115, bbox_inches="tight", facecolor="#0f172a")
    plt.close(fig)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _horizon_label(interval: str, horizon: int) -> str:
    return f"+{int(horizon)}{'d' if str(interval) == '1d' else 'h'}"


def _render_ticker_chart(
    ticker: str,
    currency: str,
    ohlcv: pd.DataFrame,
    feat_df: pd.DataFrame,
    model_result: Dict,
    analytics: Dict,
    *,
    interval: str = "1d",
    horizon: int = 1,
) -> str:
    h_lbl = _horizon_label(interval, horizon)
    tail = ohlcv.tail(90)
    fig, (ax1, ax2) = plt.subplots(
        2, 1, figsize=(8.2, 4.4), gridspec_kw={"height_ratios": [3.0, 1.15]}, sharex=True
    )
    fig.patch.set_facecolor("#0f172a")
    for ax in (ax1, ax2):
        ax.set_facecolor("#111827")
        ax.tick_params(colors="#cbd5e1", labelsize=8)
        ax.grid(True, color="#1f2937", linewidth=0.6, alpha=0.8)
        for sp in ax.spines.values():
            sp.set_color("#334155")

    ax1.plot(tail.index, tail["Close"], color="#38bdf8", linewidth=1.6, label=f"Close ({currency})")

    oos = model_result.get("oos_predictions")
    if isinstance(oos, pd.DataFrame) and not oos.empty:
        oos_sub = oos.copy()
        oos_sub["ts"] = pd.to_datetime(oos_sub["timestamp_utc"], utc=True)
        oos_sub = oos_sub[oos_sub["ts"] >= tail.index.min()]
        if not oos_sub.empty:
            ax1.plot(
                oos_sub["ts"],
                oos_sub["pred_close_best"],
                color="#f59e0b",
                linewidth=1.1,
                linestyle="--",
                alpha=0.85,
                label=f"OOS {model_result['next_forecast']['best_reg_model']}",
            )

    # Horizon forecast marker & ±1×OOS RMSE band
    nf = model_result["next_forecast"]
    if interval == "1d":
        next_ts = tail.index[-1] + pd.tseries.offsets.BDay(max(1, int(horizon)))
    else:
        step = (tail.index[-1] - tail.index[-2]) if len(tail.index) >= 2 else pd.Timedelta(hours=1)
        next_ts = tail.index[-1] + step * max(1, int(horizon))
    ax1.scatter([next_ts], [nf["pred_close"]], color="#22c55e", s=45, zorder=5, label=f"n{h_lbl} forecast")
    ax1.vlines(next_ts, nf["band_low"], nf["band_high"], color="#22c55e", linewidth=2.0, alpha=0.65)

    piv = analytics["pivots"]
    ax1.axhline(piv["R1"], color="#ef4444", linestyle=":", linewidth=0.9, alpha=0.7, label=f"R1 {piv['R1']:.2f}")
    ax1.axhline(piv["S1"], color="#10b981", linestyle=":", linewidth=0.9, alpha=0.7, label=f"S1 {piv['S1']:.2f}")

    ax1.set_title(
        f"{ticker}  |  Last: {nf['last_close']:.2f} {currency}  |  n{h_lbl}: {nf['pred_close']:.2f} ({nf['pred_ret_pct']:+.2f}%)  |  {analytics['position']}",
        color="#f8fafc",
        fontsize=10,
        pad=8,
    )
    ax1.legend(loc="upper left", fontsize=7.5, facecolor="#0f172a", edgecolor="#334155", labelcolor="#e2e8f0", ncol=3)

    if feat_df is not None and not feat_df.empty and "sent_roll_6b" in feat_df.columns:
        stail = feat_df.reindex(tail.index)
        vals = stail["sent_roll_6b"].fillna(0.0)
        colors = np.where(vals >= 0, "#22c55e", "#ef4444")
        ax2.bar(stail.index, vals, color=colors, alpha=0.75, width=0.8)
    ax2.axhline(0.0, color="#64748b", linewidth=0.8)
    ax2.set_ylim(-1.05, 1.05)
    ax2.set_ylabel("Sent 6b", color="#94a3b8", fontsize=8)
    ax2.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m-%d"))
    fig.autofmt_xdate(rotation=20)
    return _fig_to_b64(fig)


def _render_skill_chart(summary_rows: List[Dict]) -> str:
    if not summary_rows:
        return ""
    tickers = [r["ticker"] for r in summary_rows]
    deltas = [float(r["oos_delta_rmse_vs_naive_pct"]) for r in summary_rows]
    aucs = [float(r["oos_roc_auc"]) for r in summary_rows]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.2, 3.3))
    fig.patch.set_facecolor("#0f172a")
    for ax in (ax1, ax2):
        ax.set_facecolor("#111827")
        ax.tick_params(colors="#cbd5e1", labelsize=8)
        ax.grid(True, axis="y", color="#1f2937", linewidth=0.6)
        for sp in ax.spines.values():
            sp.set_color("#334155")

    c1 = ["#22c55e" if d < 0 else "#ef4444" for d in deltas]
    ax1.bar(tickers, deltas, color=c1, alpha=0.85)
    ax1.axhline(0.0, color="#94a3b8", linewidth=1.0)
    ax1.set_title("ΔRMSE% vs naive_persistence (< 0% beats naive)", color="#f8fafc", fontsize=9.5)
    ax1.tick_params(axis="x", rotation=25)

    c2 = ["#38bdf8" if a > 0.52 else "#94a3b8" for a in aucs]
    ax2.bar(tickers, aucs, color=c2, alpha=0.85)
    ax2.axhline(0.5, color="#f59e0b", linestyle="--", linewidth=1.0, label="Coin flip (0.50)")
    ax2.set_ylim(0.3, 0.75)
    ax2.set_title("OOS Directional ROC-AUC", color="#f8fafc", fontsize=9.5)
    ax2.tick_params(axis="x", rotation=25)
    ax2.legend(fontsize=7.5, facecolor="#0f172a", edgecolor="#334155", labelcolor="#e2e8f0")

    return _fig_to_b64(fig)


def generate_html_report(
    out_path: Path,
    *,
    manifest: Dict,
    summary_rows: List[Dict],
    bundle_by_ticker: Dict[str, Dict],
) -> None:
    """Write a completely self-contained HTML dashboard with per-exchange sortable tables."""
    grouped: Dict[str, List[Dict]] = defaultdict(list)
    for row in summary_rows:
        grouped[row["exchange_label"]].append(row)

    skill_b64 = _render_skill_chart(summary_rows)
    esc = html.escape

    run_interval = str(manifest.get("interval", "1d"))
    run_horizon = int(manifest.get("horizon", 1))
    run_hlbl = manifest.get("horizon_label") or _horizon_label(run_interval, run_horizon)
    tier = esc(str(manifest.get("source_tier", "Free News-Only")))
    tier_cls = "badge-social" if tier == "Social+News" else "badge-free"
    logo_svg = load_logo_svg()
    auth_links_html = " · ".join(
        f'<a href="{esc(u)}" target="_blank" rel="noopener noreferrer" style="color:#7dd3fc;">{esc(k)}</a>'
        for k, u in AUTHOR_LINKS.items()
    )
    projects_html = " · ".join(
        f'<a href="{esc(p["url"])}" target="_blank" rel="noopener noreferrer" style="color:#7dd3fc;">{esc(p["name"])}</a>'
        for p in LIVE_PROJECTS
    )

    # Build one sortable leaderboard per detected exchange (NEVER mixing native currencies!)
    tables_html: List[str] = []
    for exch_idx, (exch_label, rows) in enumerate(grouped.items()):
        table_id = f"tbl_{exch_idx}"
        trs = []
        for r in rows:
            vd = compute_verdict_and_move_range(
                position=str(r.get("position", "Flat / No Trade")),
                last_close=r.get("last_close"),
                pred_close=r.get("pred_close"),
                band_low=r.get("band_low"),
                band_high=r.get("band_high"),
                currency=str(r.get("currency", "")),
            )
            pos_cls = "pos-long" if vd["verdict"] == "BUY" else ("pos-short" if vd["verdict"] == "SELL" else "pos-flat")
            delta_cls = "good" if float(r["oos_delta_rmse_vs_naive_pct"]) < 0 else "bad"
            trs.append(
                f"""<tr>
                    <td><strong>{esc(r['ticker'])}</strong><br><span class="muted">{esc(r['asset_name'][:32])}</span></td>
                    <td>{esc(r['currency'])}</td>
                    <td><span class="badge {pos_cls}">{esc(vd['verdict'])}</span></td>
                    <td data-num="{r['last_close']}">{r['last_close']:,.2f}</td>
                    <td data-num="{r['pred_close']}">{r['pred_close']:,.2f}<br><span class="muted">[{r['band_low']:,.2f} – {r['band_high']:,.2f}]</span></td>
                    <td data-num="{vd['upside_pct']}" class="good">+{vd['upside_pct']:.2f}%</td>
                    <td data-num="{vd['downside_pct']}" class="bad">{vd['downside_pct']:.2f}%</td>
                    <td data-num="{r['pred_ret_pct']}">{r['pred_ret_pct']:+.2f}%</td>
                    <td data-num="{r['prob_up']}">{r['prob_up']:.1%}</td>
                    <td data-num="{r['oos_delta_rmse_vs_naive_pct']}" class="{delta_cls}">{r['oos_delta_rmse_vs_naive_pct']:+.2f}%</td>
                    <td data-num="{r['oos_mae_native']}">{r['oos_mae_native']:,.2f} {esc(r['currency'])}</td>
                    <td data-num="{r['oos_roc_auc']}">{r['oos_roc_auc']:.3f}</td>
                    <td data-num="{r['oos_balanced_acc']}">{r['oos_balanced_acc']:.3f}</td>
                    <td data-num="{r['oos_spearman_ic']}">{r['oos_spearman_ic']:+.3f}</td>
                    <td data-num="{r['oos_scale_sanity_1_minus_mape_pct']}">{r['oos_scale_sanity_1_minus_mape_pct']:.2f}%</td>
                    <td data-num="{r['sent_coverage_pct']}">{r['sent_coverage_pct']:.1f}%</td>
                </tr>"""
            )
        tables_html.append(
            f"""<section class="card">
                <h2>Exchange Leaderboard — {esc(exch_label)} <span class="muted">(native currency preserved)</span></h2>
                <div class="table-wrap">
                  <table id="{table_id}" class="sortable">
                    <thead><tr>
                      <th onclick="sortTable('{table_id}',0,false)">Ticker</th>
                      <th onclick="sortTable('{table_id}',1,false)">CCY</th>
                      <th onclick="sortTable('{table_id}',2,false)">Verdict</th>
                      <th onclick="sortTable('{table_id}',3,true)">Last</th>
                      <th onclick="sortTable('{table_id}',4,true)">n{esc(run_hlbl)} Forecast (±1×RMSE)</th>
                      <th onclick="sortTable('{table_id}',5,true)">Max Up (+1σ)</th>
                      <th onclick="sortTable('{table_id}',6,true)">Max Dn (-1σ)</th>
                      <th onclick="sortTable('{table_id}',7,true)">Pred Ret</th>
                      <th onclick="sortTable('{table_id}',8,true)">P(Up)</th>
                      <th onclick="sortTable('{table_id}',9,true)">ΔRMSE vs Naive</th>
                      <th onclick="sortTable('{table_id}',10,true)">MAE (Native)</th>
                      <th onclick="sortTable('{table_id}',11,true)">ROC-AUC</th>
                      <th onclick="sortTable('{table_id}',12,true)">Bal Acc</th>
                      <th onclick="sortTable('{table_id}',13,true)">Spearman IC</th>
                      <th onclick="sortTable('{table_id}',14,true)">1-MAPE% (Sanity)</th>
                      <th onclick="sortTable('{table_id}',15,true)">Sent Cov%</th>
                    </tr></thead>
                    <tbody>{''.join(trs)}</tbody>
                  </table>
                </div>
            </section>"""
        )

    # Detailed per-ticker cards with charts, S/R levels, catalysts & after-hours isolation
    detail_cards: List[str] = []
    for row in summary_rows:
        tk = row["ticker"]
        b = bundle_by_ticker[tk]
        an = b["analytics"]
        mr = b["model"]
        chart_b64 = _render_ticker_chart(
            tk, row["currency"], b["ohlcv"], b["feat_df"], mr, an, interval=run_interval, horizon=run_horizon
        )

        def _cat_list(items: List[Dict], empty_msg: str) -> str:
            if not items:
                return f"<li class='muted'>{esc(empty_msg)}</li>"
            out = []
            for it in items:
                ttl = esc(it["title"])
                safe_url = sanitize_http_url(it.get("url"))
                link = f'<a href="{esc(safe_url)}" target="_blank" rel="noopener noreferrer">{ttl}</a>' if safe_url else ttl
                out.append(
                    f"<li><span class='pill'>{it['sentiment']:+.2f}</span> {link} "
                    f"<span class='muted'>({esc(it['publisher'])}, {esc(it['published_utc'])} UTC)</span></li>"
                )
            return "".join(out)

        reg_rows = "".join(
            f"<tr><td>{esc(m['model'])}</td><td>{esc(m['target_kind'])}</td>"
            f"<td>{m['price_rmse_pct']:.3f}%</td><td>{m['delta_rmse_vs_naive_pct']:+.2f}%</td>"
            f"<td>{m['mae_native']:,.2f}</td><td>{m['spearman_ic']:+.3f}</td>"
            f"<td>{m['scale_sanity_1_minus_mape_pct']:.2f}%</td></tr>"
            for m in mr.get("regression_metrics", [])
        )
        clf_rows = "".join(
            f"<tr><td>{esc(m['model'])}</td><td>{esc(m['target_kind'])}</td>"
            f"<td>{m['roc_auc']:.3f}</td><td>{m['balanced_accuracy']:.3f}</td>"
            f"<td>{m['brier']:.4f}</td><td>{m['log_loss']:.4f}</td>"
            f"<td>{m['calibration']['calibration_gap']:+.3f}</td></tr>"
            for m in mr.get("classification_metrics", [])
        )

        ah_note = (
            f"{an['after_hours_count']} post-close item(s) isolated (mean sent: {an['after_hours_mean_sent']})"
            if an["after_hours_count"] > 0
            else "0 post-close items after last completed bar"
        )
        piv = an["pivots"]
        sw = an["swings"]
        detail_cards.append(
            f"""<section class="card">
                <div class="card-head">
                  <div>
                    <h3>{esc(tk)} — {esc(row['asset_name'])}</h3>
                    <span class="muted">{esc(row['exchange_label'])} · Benchmark: {esc(row['benchmark_index'])} · TZ: {esc(row['timezone'])}</span>
                  </div>
                  <div class="badges">
                    <span class="badge badge-info">{esc(an['divergence_badge'])}</span>
                    <span class="badge {'pos-long' if an['position']=='Long' else ('pos-short' if an['position']=='Short' else 'pos-flat')}">{esc(an['position'])}</span>
                  </div>
                </div>
                <p class="muted">{esc(an['position_reason'])} | After-hours snapshot: {esc(ah_note)}</p>
                <div class="grid-2">
                  <div><img class="chart" src="data:image/png;base64,{chart_b64}" alt="{esc(tk)} chart"></div>
                  <div class="meta-box">
                    <h4>Technical &amp; Pivot Levels ({esc(row['currency'])})</h4>
                    <div class="kv-grid">
                      <div><span>S2 / S1</span><strong>{piv['S2']:,.2f} / {piv['S1']:,.2f}</strong></div>
                      <div><span>Pivot P</span><strong>{piv['P']:,.2f}</strong></div>
                      <div><span>R1 / R2</span><strong>{piv['R1']:,.2f} / {piv['R2']:,.2f}</strong></div>
                      <div><span>Swing L / H (40b)</span><strong>{sw['swing_low']} / {sw['swing_high']}</strong></div>
                      <div><span>RSI-14</span><strong>{an['rsi_14']:.1f} ({esc(an['rsi_regime'])})</strong></div>
                      <div><span>ATR-14%</span><strong>{an['atr_14_pct']:.2f}%</strong></div>
                    </div>
                    <h4>Top Real Bullish Catalysts</h4>
                    <ul class="cat-list">{_cat_list(an['top_bullish_catalysts'], 'No scored bullish headlines.')}</ul>
                    <h4>Top Real Bearish Catalysts</h4>
                    <ul class="cat-list">{_cat_list(an['top_bearish_catalysts'], 'No scored bearish headlines.')}</ul>
                  </div>
                </div>
                <div class="grid-2 mini-tables">
                  <div class="table-wrap">
                    <h4>OOS Regression Diagnostics (Purged Walk-Forward)</h4>
                    <table><thead><tr><th>Model</th><th>Target</th><th>RMSE%</th><th>ΔRMSE%</th><th>MAE</th><th>IC</th><th>1-MAPE%*</th></tr></thead>
                    <tbody>{reg_rows}</tbody></table>
                  </div>
                  <div class="table-wrap">
                    <h4>OOS Classification Diagnostics (Purged Walk-Forward)</h4>
                    <table><thead><tr><th>Model</th><th>Target</th><th>AUC</th><th>BalAcc</th><th>Brier</th><th>LogLoss</th><th>CalGap</th></tr></thead>
                    <tbody>{clf_rows}</tbody></table>
                  </div>
                </div>
            </section>"""
        )

    doc = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Xestal Global Alpha — {esc(manifest['run_slug'])}</title>
<style>
  :root {{ --bg:#0b1120; --card:#0f172a; --line:#1e293b; --txt:#e2e8f0; --muted:#94a3b8; --accent:#38bdf8; --good:#22c55e; --bad:#ef4444; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; font-family:Inter,system-ui,-apple-system,Segoe UI,Roboto,sans-serif; background:var(--bg); color:var(--txt); padding:24px; line-height:1.45; }}
  .wrap {{ max-width:1420px; margin:0 auto; }}
  header {{ display:flex; justify-content:space-between; align-items:flex-start; gap:16px; flex-wrap:wrap; margin-bottom:18px; border-bottom:1px solid var(--line); padding-bottom:14px; }}
  h1 {{ margin:0; font-size:24px; color:#f8fafc; }}
  h2 {{ margin:0 0 10px; font-size:16px; color:#f8fafc; }}
  h3 {{ margin:0; font-size:16px; color:#f8fafc; }}
  h4 {{ margin:12px 0 6px; font-size:12.5px; text-transform:uppercase; letter-spacing:.04em; color:#cbd5e1; }}
  .muted {{ color:var(--muted); font-size:12px; }}
  .card {{ background:var(--card); border:1px solid var(--line); border-radius:12px; padding:16px 18px; margin-bottom:16px; }}
  .card-head {{ display:flex; justify-content:space-between; align-items:center; gap:12px; flex-wrap:wrap; margin-bottom:6px; }}
  .badge {{ display:inline-block; padding:3px 9px; border-radius:999px; font-size:11.5px; font-weight:600; }}
  .badge-free {{ background:#1e293b; color:#38bdf8; border:1px solid #334155; }}
  .badge-social {{ background:#064e3b; color:#6ee7b7; border:1px solid #047857; }}
  .badge-info {{ background:#172554; color:#93c5fd; border:1px solid #1d4ed8; }}
  .pos-long {{ background:#052e16; color:#4ade80; border:1px solid #166534; }}
  .pos-short {{ background:#450a0a; color:#f87171; border:1px solid #991b1b; }}
  .pos-flat {{ background:#1e293b; color:#cbd5e1; border:1px solid #334155; }}
  .table-wrap {{ overflow-x:auto; }}
  table {{ width:100%; border-collapse:collapse; font-size:12.5px; }}
  th, td {{ padding:7px 9px; border-bottom:1px solid var(--line); text-align:left; vertical-align:top; }}
  th {{ color:#cbd5e1; background:#111827; font-size:11.5px; cursor:pointer; user-select:none; white-space:nowrap; }}
  .good {{ color:var(--good); font-weight:600; }}
  .bad {{ color:var(--bad); font-weight:600; }}
  .grid-2 {{ display:grid; grid-template-columns:1.25fr 1fr; gap:16px; align-items:start; }}
  @media (max-width:960px) {{ .grid-2 {{ grid-template-columns:1fr; }} }}
  @media (max-width:640px) {{
    body {{ padding:12px; font-size:13.5px; }}
    header {{ flex-direction:column; align-items:stretch; gap:10px; }}
    h1 {{ font-size:19px; }}
    h2 {{ font-size:15px; }}
    .card {{ padding:13px 13px; border-radius:10px; }}
    .table-wrap {{ -webkit-overflow-scrolling:touch; }}
    table {{ font-size:13px; }}
    th, td {{ padding:8px 8px; }}
    .kv-grid {{ grid-template-columns:1fr; }}
    .kv-grid div {{ font-size:13px; padding:9px 11px; }}
    .cat-list {{ font-size:13px; }}
  }}
  .chart {{ width:100%; border-radius:8px; border:1px solid var(--line); background:#0f172a; }}
  .kv-grid {{ display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:8px; }}
  .kv-grid div {{ background:#111827; border:1px solid var(--line); border-radius:8px; padding:7px 10px; display:flex; flex-direction:column; gap:2px; font-size:12px; }}
  .kv-grid span {{ color:var(--muted); font-size:11px; }}
  .cat-list {{ margin:4px 0 0; padding-left:16px; font-size:12px; }}
  .cat-list li {{ margin-bottom:5px; }}
  .cat-list a {{ color:#7dd3fc; text-decoration:none; }}
  .pill {{ display:inline-block; padding:1px 6px; border-radius:6px; background:#1e293b; font-family:monospace; font-size:11px; margin-right:4px; }}
  .notice {{ background:#172554; border:1px solid #1e40af; border-radius:10px; padding:10px 14px; font-size:12px; color:#dbeafe; margin-bottom:16px; }}
  .mini-tables {{ margin-top:10px; }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div style="display:flex;align-items:center;gap:12px;">
      <div style="width:40px;height:40px;flex-shrink:0;">{logo_svg}</div>
      <div>
        <h1>Xestal Global Alpha</h1>
        <div class="muted">Run: <code>{esc(manifest['run_slug'])}</code> · Generated: {esc(manifest['generated_utc'])} · Interval: <code>{esc(manifest['interval'])}</code> · Horizon: <code>{esc(run_hlbl)}</code> · Mode: <code>{esc(manifest['mode'])}</code></div>
        <div class="muted" style="margin-top:2px;">{auth_links_html}</div>
      </div>
    </div>
    <div>
      <span class="badge {tier_cls}">{tier}</span>
    </div>
  </header>

  <div class="notice">
    <strong>Honest Evaluation Disclaimer:</strong> <code>1 - MAPE%</code> is reported strictly as a <em>price-scale sanity check</em> (it naturally reads 96–99% on daily equity/crypto prices because price ≈ previous close). True predictive skill is measured out-of-sample via <code>ΔRMSE% vs naive_persistence</code>, <code>ROC-AUC</code>, <code>Balanced Accuracy</code>, <code>Spearman IC</code>, <code>Brier</code>, and <code>LogLoss</code> under purged chronological walk-forward CV with embargo and inner-CV tuning. Free news/RSS covers recent history only; historical bars without news are marked <code>has_sent = 0</code>.
  </div>

  {'<section class="card"><h2>OOS Predictive Skill Summary vs Baselines</h2><img class="chart" src="data:image/png;base64,' + skill_b64 + '" alt="Skill chart"></section>' if skill_b64 else ''}

  {''.join(tables_html)}

  {''.join(detail_cards)}

  <footer class="muted" style="text-align:center;margin-top:20px;">
    <div><strong>Live AI Projects by X-Estal Nitish:</strong> {projects_html}</div>
    <div style="margin-top:6px;">Xestal Global Alpha v0.1.0 · Research &amp; educational analytics only — not financial advice. No fabricated counts, fake accuracy claims, or guaranteed returns.</div>
  </footer>
</div>
<script>
function sortTable(id, col, isNum) {{
  const tbl = document.getElementById(id);
  const tbody = tbl.tBodies[0];
  const rows = Array.from(tbody.rows);
  const asc = tbl.dataset.sortCol === String(col) && tbl.dataset.sortDir === 'asc' ? false : true;
  tbl.dataset.sortCol = String(col);
  tbl.dataset.sortDir = asc ? 'asc' : 'desc';
  rows.sort((a, b) => {{
    const ca = a.cells[col], cb = b.cells[col];
    const va = isNum ? parseFloat(ca.dataset.num || ca.textContent) : ca.textContent.trim();
    const vb = isNum ? parseFloat(cb.dataset.num || cb.textContent) : cb.textContent.trim();
    if (isNum) return asc ? (va - vb) : (vb - va);
    return asc ? String(va).localeCompare(String(vb)) : String(vb).localeCompare(String(va));
  }});
  rows.forEach(r => tbody.appendChild(r));
}}
</script>
</body>
</html>
"""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(doc, encoding="utf-8")
