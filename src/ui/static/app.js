/* Xestal Global Alpha — Institutional Terminal Client (Vanilla JS, Zero Build Step) */
(() => {
  "use strict";

  const state = {
    health: null,
    research: null,
    runs: [],
    cache: null,
    activeRun: null,        // full /api/runs/{slug} payload
    activeTicker: null,
    activeTab: "overview",
    sortState: {},          // exchange -> { col, asc }
    filters: { search: "", exchange: "", position: "" },
    researchTierFilter: "",
    activeJobId: null,
    pollTimer: null,
  };

  // --- Safe DOM helpers ---
  function esc(val) {
    return String(val ?? "").replace(/[&<>"']/g, (ch) => (
      { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]
    ));
  }

  function safeUrl(raw) {
    if (!raw) return "";
    const s = String(raw).trim();
    return /^https?:\/\//i.test(s) ? s : "";
  }

  function fmtNum(val, digits = 2) {
    if (val === null || val === undefined || val === "" || Number.isNaN(Number(val))) return "—";
    return Number(val).toLocaleString("en-US", {
      minimumFractionDigits: digits,
      maximumFractionDigits: digits,
    });
  }

  function fmtPct(val, digits = 2, signed = true) {
    if (val === null || val === undefined || val === "" || Number.isNaN(Number(val))) return "—";
    const n = Number(val);
    const sign = signed && n > 0 ? "+" : "";
    return `${sign}${n.toFixed(digits)}%`;
  }

  function fmtCount(val) {
    if (val === null || val === undefined || val === "" || Number.isNaN(Number(val))) return "—";
    return Math.round(Number(val)).toLocaleString("en-US");
  }

  function fmtCcy(val, ccy, digits = 2) {
    if (val === null || val === undefined || val === "" || Number.isNaN(Number(val))) return "—";
    return `${fmtNum(val, digits)} ${esc(ccy || "")}`;
  }

  function posPillClass(pos) {
    if (pos === "Long") return "pill-long";
    if (pos === "Short") return "pill-short";
    return "pill-flat";
  }

  function tierPillClass(tier) {
    return tier === "Social+News" ? "pill-social" : "pill-free";
  }

  function el(id) {
    return document.getElementById(id);
  }

  // --- API helpers ---
  async function apiGet(path) {
    const r = await fetch(path, { cache: "no-store" });
    if (!r.ok) {
      let detail = `HTTP ${r.status}`;
      try {
        const j = await r.json();
        if (j && j.detail) detail = j.detail;
      } catch (_) {}
      throw new Error(detail);
    }
    return r.json();
  }

  // --- Tabs ---
  function switchTab(tabName) {
    state.activeTab = tabName;
    document.querySelectorAll(".tab").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.tab === tabName);
    });
    document.querySelectorAll(".view").forEach((v) => {
      v.classList.toggle("active", v.id === `view-${tabName}`);
    });
    if (tabName === "research" && !state.research) loadResearch();
    if (tabName === "history") loadRunsList(false);
    if (tabName === "detail") renderDetail();
    if (tabName === "diagnostics") renderDiagnostics();
  }

  // --- Initialization ---
  async function init() {
    document.querySelectorAll(".tab").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    });

    el("toggle-log-btn").addEventListener("click", () => el("log-drawer").classList.toggle("hidden"));
    el("close-log-btn").addEventListener("click", () => el("log-drawer").classList.add("hidden"));

    el("run-form").addEventListener("submit", handleRunSubmit);
    el("filter-search").addEventListener("input", (e) => {
      state.filters.search = e.target.value.trim().toLowerCase();
      renderLeaderboards();
    });
    el("filter-exchange").addEventListener("change", (e) => {
      state.filters.exchange = e.target.value;
      renderLeaderboards();
    });
    el("filter-position").addEventListener("change", (e) => {
      state.filters.position = e.target.value;
      renderLeaderboards();
    });

    try {
      state.health = await apiGet("/api/health");
      renderHealth();
    } catch (err) {
      showError(`Health check failed: ${err.message}`);
    }

    await loadRunsList(true);
    await loadResearch();
  }

  function renderHealth() {
    const h = state.health;
    if (!h) return;
    el("runtime-pill").textContent = h.runtime || "CPU-only";

    const chips = el("preset-chips");
    chips.innerHTML = Object.entries(h.presets || {})
      .map(([name, list]) => `<button type="button" class="chip" data-preset="${esc(name)}" title="${esc(list.join(", "))}">${esc(name)}</button>`)
      .join("");
    chips.querySelectorAll(".chip").forEach((btn) => {
      btn.addEventListener("click", () => {
        const list = (h.presets || {})[btn.dataset.preset] || [];
        el("input-tickers").value = list.join(", ");
      });
    });

    const p = h.plugins || {};
    const chkApify = el("chk-apify");
    const lblApify = el("lbl-apify");
    if (!p.apify_token_set) {
      chkApify.disabled = true;
      chkApify.checked = false;
      lblApify.classList.add("disabled");
      lblApify.title = "APIFY_TOKEN is unset in local .env";
    }
    const chkExa = el("chk-exa");
    const lblExa = el("lbl-exa");
    if (!p.exa_configured) {
      chkExa.disabled = true;
      chkExa.checked = false;
      lblExa.classList.add("disabled");
      lblExa.title = "EXA_API_KEY is unset in local .env";
    }

    const parts = [];
    parts.push(`Apify: ${p.apify_configured ? `ready (custom actor, proxy=${p.apify_proxy_group || "NONE"})` : (p.apify_token_set ? "token set / no actor id" : "unset")}`);
    parts.push(`Exa: ${p.exa_configured ? "ready" : "unset"}`);
    el("plugin-status-line").textContent = parts.join(" · ");

    renderProjectsAndLinks();
  }

  function renderProjectsAndLinks() {
    const h = state.health || {};
    const links = h.author_links || {};
    const projs = h.live_projects || [];

    const fl = el("footer-links");
    if (fl) {
      fl.innerHTML = Object.entries(links)
        .map(([lbl, u]) => `<a href="${esc(safeUrl(u))}" target="_blank" rel="noopener noreferrer">${esc(lbl)}</a>`)
        .join("");
    }

    const pc = el("projects-content");
    if (pc) {
      const authBtns = Object.entries(links)
        .map(([lbl, u]) => `<a class="btn btn-ghost btn-sm" href="${esc(safeUrl(u))}" target="_blank" rel="noopener noreferrer">${esc(lbl)} ↗</a>`)
        .join(" ");
      const cards = projs
        .map((p) => `
          <div class="project-card">
            <div class="project-card-title"><a href="${esc(safeUrl(p.url))}" target="_blank" rel="noopener noreferrer">${esc(p.name)} ↗</a></div>
            <div class="project-card-desc">${esc(p.description)}</div>
          </div>`)
        .join("");
      pc.innerHTML = `
        <section class="panel">
          <div class="panel-head">
            <h2>Author &amp; Portfolio — X-Estal Nitish</h2>
            <div style="display:flex;gap:8px;flex-wrap:wrap;">${authBtns}</div>
          </div>
          <h3>Live AI Projects</h3>
          <div class="project-grid">${cards}</div>
        </section>
      `;
    }
  }

  function showError(msg) {
    const b = el("error-banner");
    if (!msg) {
      b.classList.add("hidden");
      b.textContent = "";
      return;
    }
    b.textContent = msg;
    b.classList.remove("hidden");
  }

  // --- Run loading (strict state reset -> zero cross-run bleed) ---
  async function loadRunsList(autoLoadFirst) {
    try {
      const data = await apiGet("/api/runs");
      state.runs = data.runs || [];
      state.cache = data.cache || null;
      renderHistory();
      if (autoLoadFirst && state.runs.length > 0 && !state.activeRun) {
        // Prefer latest run that has a full ui_bundle if available
        const best = state.runs.find((r) => r.has_ui_bundle) || state.runs[0];
        await loadRun(best.run_slug);
      } else if (autoLoadFirst && state.runs.length === 0) {
        renderEmptyOverview();
      }
    } catch (err) {
      showError(`Failed to load run history: ${err.message}`);
    }
  }

  async function loadRun(slug) {
    showError("");
    // Strictly clear prior run data before fetching new run (zero cross-run bleed!)
    state.activeRun = null;
    state.activeTicker = null;
    state.sortState = {};
    state.filters = { search: "", exchange: "", position: "" };
    el("filter-search").value = "";
    el("filter-position").value = "";

    const data = await apiGet(`/api/runs/${encodeURIComponent(slug)}`);
    state.activeRun = data;
    const summary = data.summary || [];
    state.activeTicker = summary.length > 0 ? summary[0].ticker : null;

    const mf = data.manifest || {};
    const tierBadge = el("active-tier-badge");
    tierBadge.textContent = mf.source_tier || "Free News-Only";
    tierBadge.className = `pill ${tierPillClass(mf.source_tier)}`;
    el("loaded-run-meta").textContent = `${mf.run_slug} · ${mf.interval} h${mf.horizon} · ${mf.mode}`;

    // Populate exchange filter dropdown dynamically for THIS run only
    const exchanges = [...new Set(summary.map((r) => r.exchange_label).filter(Boolean))].sort();
    el("filter-exchange").innerHTML =
      `<option value="">All Exchanges</option>` +
      exchanges.map((x) => `<option value="${esc(x)}">${esc(x)}</option>`).join("");

    renderKpiStrip();
    renderLeaderboards();
    renderDetail();
    renderDiagnostics();
    renderHistory();
  }

  function renderEmptyOverview() {
    el("kpi-strip").innerHTML = "";
    el("leaderboards-container").innerHTML = `<div class="empty-state">No runs available yet. Enter one or more tickers above and click <strong>Run Analysis</strong>.</div>`;
  }

  // --- Executive KPI Strip ---
  function horizonTag(mfOrRow, mfFallback) {
    const h = Number((mfOrRow && (mfOrRow.horizon_bars ?? mfOrRow.horizon)) ?? (mfFallback && mfFallback.horizon) ?? 1) || 1;
    const iv = String((mfOrRow && mfOrRow.interval) ?? (mfFallback && mfFallback.interval) ?? "1d");
    return `+${h}${iv === "1d" ? "d" : "h"}`;
  }

  function renderKpiStrip() {
    const run = state.activeRun;
    if (!run || !run.summary || !run.summary.length) {
      el("kpi-strip").innerHTML = "";
      return;
    }
    const rows = run.summary;
    const mf = run.manifest || {};
    const rmses = rows.map((r) => Number(r.oos_price_rmse_pct)).filter((n) => !Number.isNaN(n));
    const deltas = rows.map((r) => Number(r.oos_delta_rmse_vs_naive_pct)).filter((n) => !Number.isNaN(n));
    const ics = rows.map((r) => Number(r.oos_spearman_ic)).filter((n) => !Number.isNaN(n));
    const aucs = rows.map((r) => Number(r.oos_roc_auc)).filter((n) => !Number.isNaN(n));
    const median = (arr) => {
      if (!arr.length) return null;
      const s = [...arr].sort((a, b) => a - b);
      const mid = Math.floor(s.length / 2);
      return s.length % 2 ? s[mid] : (s[mid - 1] + s[mid]) / 2;
    };
    const bestDelta = deltas.length ? Math.min(...deltas) : null;
    const medRmse = median(rmses);
    const medIc = median(ics);
    const medAuc = median(aucs);
    const actionable = rows.filter((r) => r.position === "Long" || r.position === "Short").length;
    const vs = mf.validation_stats || {};

    el("kpi-strip").innerHTML = `
      <div class="kpi-card">
        <div class="kpi-label">${rows.length === 1 ? "OOS Price RMSE%" : "Median Price RMSE%"}</div>
        <div class="kpi-val">${medRmse !== null ? `${medRmse.toFixed(3)}%` : "—"}</div>
        <div class="kpi-sub">${rows.length} asset(s) · ${esc(mf.interval)} ${esc(horizonTag(mf))}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">${rows.length === 1 ? "ΔRMSE% vs Naive" : "Best ΔRMSE% vs Naive"}</div>
        <div class="kpi-val ${bestDelta !== null && bestDelta < 0 ? "val-pos" : "val-neg"}">${bestDelta !== null ? fmtPct(bestDelta, 3) : "—"}</div>
        <div class="kpi-sub">&lt; 0% beats naive_persistence</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">${rows.length === 1 ? "Spearman IC" : "Median Spearman IC"}</div>
        <div class="kpi-val">${medIc !== null ? `${medIc >= 0 ? "+" : ""}${medIc.toFixed(3)}` : "—"}</div>
        <div class="kpi-sub">Rank corr (pred vs realized)</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">${rows.length === 1 ? "OOS ROC-AUC" : "Median ROC-AUC"}</div>
        <div class="kpi-val ${medAuc !== null && medAuc >= 0.53 ? "val-pos" : ""}">${medAuc !== null ? medAuc.toFixed(3) : "—"}</div>
        <div class="kpi-sub">0.500 = coin flip baseline</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">OOS Gate / Tier</div>
        <div class="kpi-val">${actionable}/${rows.length} Actionable</div>
        <div class="kpi-sub">${esc(mf.source_tier || "Free News-Only")} · ${fmtCount(vs.valid_count)} items</div>
      </div>
    `;
  }

  // --- Per-Exchange Sortable Leaderboards ---
  function renderLeaderboards() {
    const run = state.activeRun;
    const container = el("leaderboards-container");
    if (!run || !run.summary || !run.summary.length) {
      renderEmptyOverview();
      return;
    }

    const q = state.filters.search;
    const exF = state.filters.exchange;
    const posF = state.filters.position;
    const filtered = run.summary.filter((r) => {
      if (exF && r.exchange_label !== exF) return false;
      if (posF && r.position !== posF) return false;
      if (q) {
        const hay = `${r.ticker || ""} ${r.asset_name || ""} ${r.exchange_label || ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    if (!filtered.length) {
      container.innerHTML = `<div class="empty-state">No rows match the active filters.</div>`;
      return;
    }

    const byExch = {};
    filtered.forEach((r) => {
      const k = r.exchange_label || "Unknown Exchange";
      (byExch[k] = byExch[k] || []).push(r);
    });

    const cols = [
      { key: "ticker", label: "Ticker", num: false },
      { key: "currency", label: "CCY", num: false },
      { key: "verdict", label: "Verdict", num: false },
      { key: "last_close", label: "Last", num: true },
      { key: "pred_close", label: "Forecast (±1σ)", num: true },
      { key: "upside_pct", label: "Up(+1σ)", num: true },
      { key: "downside_pct", label: "Dn(-1σ)", num: true },
      { key: "oos_delta_rmse_vs_naive_pct", label: "ΔRMSE", num: true },
      { key: "oos_mae_native", label: "MAE", num: true },
      { key: "oos_roc_auc", label: "AUC", num: true },
      { key: "oos_spearman_ic", label: "IC", num: true },
      { key: "oos_scale_sanity_1_minus_mape_pct", label: "1-MAPE*", num: true },
      { key: "sent_coverage_pct", label: "Sent%", num: true },
    ];

    container.innerHTML = Object.entries(byExch).map(([exLabel, rows], exIdx) => {
      const st = state.sortState[exLabel];
      const sorted = [...rows];
      if (st) {
        const colDef = cols.find((c) => c.key === st.key);
        sorted.sort((a, b) => {
          const va = a[st.key];
          const vb = b[st.key];
          if (colDef && colDef.num) {
            return st.asc ? (Number(va ?? -1e18) - Number(vb ?? -1e18)) : (Number(vb ?? -1e18) - Number(va ?? -1e18));
          }
          return st.asc ? String(va ?? "").localeCompare(String(vb ?? "")) : String(vb ?? "").localeCompare(String(va ?? ""));
        });
      }

      const ths = cols.map((c) => {
        const mark = st && st.key === c.key ? (st.asc ? " ▲" : " ▼") : "";
        return `<th class="sortable ${c.num ? "num" : ""}" data-ex="${esc(exLabel)}" data-key="${esc(c.key)}">${esc(c.label).replace(/σ/g, '<span class="keep-case">σ</span>')}${mark}</th>`;
      }).join("");

      const trs = sorted.map((r) => {
        const delta = Number(r.oos_delta_rmse_vs_naive_pct);
        const deltaCls = !Number.isNaN(delta) && delta < 0 ? "val-pos" : "val-neg";
        const vWord = r.verdict || (r.position === "Long" ? "BUY" : (r.position === "Short" ? "SELL" : "WAIT"));
        const vCls = vWord === "BUY" ? "pill-long" : (vWord === "SELL" ? "pill-short" : "pill-flat");
        return `
          <tr class="clickable" data-open-ticker="${esc(r.ticker)}">
            <td>
              <div class="ticker-cell-sym">${esc(r.ticker)}</div>
              <div class="ticker-cell-name" title="${esc(r.asset_name)}">${esc(r.asset_name)}</div>
            </td>
            <td class="mono">${esc(r.currency)}</td>
            <td><span class="pill ${vCls}">${esc(vWord)}</span></td>
            <td class="num">${fmtNum(r.last_close, 2)}</td>
            <td class="num">${fmtNum(r.pred_close, 2)}<div class="sub-range">[${fmtNum(r.band_low, 2)}–${fmtNum(r.band_high, 2)}]</div></td>
            <td class="num val-pos">${r.upside_pct != null ? `+${Number(r.upside_pct).toFixed(2)}%` : "—"}</td>
            <td class="num val-neg">${r.downside_pct != null ? `${Number(r.downside_pct).toFixed(2)}%` : "—"}</td>
            <td class="num ${deltaCls}">${fmtPct(r.oos_delta_rmse_vs_naive_pct, 3)}</td>
            <td class="num">${fmtCcy(r.oos_mae_native, r.currency, 2)}</td>
            <td class="num">${fmtNum(r.oos_roc_auc, 3)}</td>
            <td class="num">${r.oos_spearman_ic !== null ? `${Number(r.oos_spearman_ic) >= 0 ? "+" : ""}${Number(r.oos_spearman_ic).toFixed(3)}` : "—"}</td>
            <td class="num">${r.oos_scale_sanity_1_minus_mape_pct !== null ? `${Number(r.oos_scale_sanity_1_minus_mape_pct).toFixed(2)}%` : "—"}</td>
            <td class="num">${r.sent_coverage_pct !== null ? `${Number(r.sent_coverage_pct).toFixed(1)}%` : "—"}</td>
          </tr>
        `;
      }).join("");

      return `
        <section class="panel" id="lb-${exIdx}">
          <div class="panel-head">
            <h2>${esc(exLabel)} <span class="muted">· native currency preserved · ${sorted.length} row(s)</span></h2>
            <span class="pill ${tierPillClass((run.manifest || {}).source_tier)}">${esc((run.manifest || {}).source_tier || "Free News-Only")}</span>
          </div>
          <div class="table-wrap">
            <table>
              <thead><tr>${ths}</tr></thead>
              <tbody>${trs}</tbody>
            </table>
          </div>
        </section>
      `;
    }).join("");

    container.querySelectorAll("th.sortable").forEach((th) => {
      th.addEventListener("click", () => {
        const ex = th.dataset.ex;
        const key = th.dataset.key;
        const prev = state.sortState[ex];
        state.sortState[ex] = { key, asc: prev && prev.key === key ? !prev.asc : true };
        renderLeaderboards();
      });
    });

    container.querySelectorAll("tr[data-open-ticker]").forEach((tr) => {
      tr.addEventListener("click", () => {
        state.activeTicker = tr.dataset.openTicker;
        switchTab("detail");
      });
    });
  }

  // --- SVG Chart Builders (Crisp Institutional Terminal Vectors) ---
  function buildPriceSvg(ohlcv, oosSeries, row, pivots) {
    if (!ohlcv || ohlcv.length < 2) {
      return `<div class="muted">Price tail unavailable for this legacy run. Run a fresh analysis to render interactive SVG price &amp; forecast bands.</div>`;
    }
    const W = 760, H = 300, P_L = 64, P_R = 24, P_T = 18, P_B = 34;
    const plotW = W - P_L - P_R;
    const plotH = H - P_T - P_B;
    const tail = ohlcv.slice(-90);
    const n = tail.length;
    const vals = tail.map((d) => Number(d.close)).filter((v) => !Number.isNaN(v));
    if (row.band_low != null) vals.push(Number(row.band_low));
    if (row.band_high != null) vals.push(Number(row.band_high));
    if (pivots && pivots.R1) vals.push(Number(pivots.R1));
    if (pivots && pivots.S1) vals.push(Number(pivots.S1));
    const minY = Math.min(...vals) * 0.992;
    const maxY = Math.max(...vals) * 1.008;
    const spanY = Math.max(maxY - minY, 1e-6);

    const xOf = (i) => P_L + (i / (n + 1)) * plotW;
    const yOf = (v) => P_T + (1 - (v - minY) / spanY) * plotH;

    // Grid lines
    let grid = "";
    for (let g = 0; g <= 4; g++) {
      const yv = minY + (g / 4) * spanY;
      const yp = yOf(yv);
      grid += `<line x1="${P_L}" x2="${W - P_R}" y1="${yp.toFixed(1)}" y2="${yp.toFixed(1)}" stroke="#1b2432" stroke-width="1"/>`;
      grid += `<text x="${P_L - 8}" y="${(yp + 4).toFixed(1)}" fill="#657283" font-size="10.5" font-family="monospace" text-anchor="end">${fmtNum(yv, yv >= 1000 ? 0 : 2)}</text>`;
    }

    // X-axis ticks (5 evenly spaced)
    let xTicks = "";
    for (let k = 0; k < 5; k++) {
      const idx = Math.min(n - 1, Math.round((k / 4) * (n - 1)));
      const xp = xOf(idx);
      const lbl = String(tail[idx].ts || "").slice(0, 10);
      xTicks += `<text x="${xp.toFixed(1)}" y="${H - 12}" fill="#657283" font-size="10.5" font-family="monospace" text-anchor="middle">${esc(lbl)}</text>`;
    }

    // Pivots R1 / S1 / P
    let pivLines = "";
    if (pivots && pivots.R1) {
      pivLines += `<line x1="${P_L}" x2="${W - P_R}" y1="${yOf(pivots.R1).toFixed(1)}" y2="${yOf(pivots.R1).toFixed(1)}" stroke="#d94141" stroke-dasharray="3 4" stroke-width="1" opacity="0.65"/>`;
    }
    if (pivots && pivots.S1) {
      pivLines += `<line x1="${P_L}" x2="${W - P_R}" y1="${yOf(pivots.S1).toFixed(1)}" y2="${yOf(pivots.S1).toFixed(1)}" stroke="#2ea043" stroke-dasharray="3 4" stroke-width="1" opacity="0.65"/>`;
    }

    // Close line
    const closePath = tail.map((d, i) => `${i === 0 ? "M" : "L"}${xOf(i).toFixed(1)},${yOf(d.close).toFixed(1)}`).join(" ");

    // OOS forecast overlay aligned by date
    const tsIdx = {};
    tail.forEach((d, i) => { tsIdx[String(d.ts).slice(0, 13)] = i; });
    const oosPts = (oosSeries || []).filter((p) => tsIdx[String(p.ts).slice(0, 13)] !== undefined && p.pred_close_best != null);
    const oosPath = oosPts.map((p, k) => `${k === 0 ? "M" : "L"}${xOf(tsIdx[String(p.ts).slice(0, 13)]).toFixed(1)},${yOf(p.pred_close_best).toFixed(1)}`).join(" ");

    // Next-bar forecast point + ±1x OOS RMSE band
    const fx = xOf(n + 0.5);
    const fClose = Number(row.pred_close);
    const fLo = Number(row.band_low);
    const fHi = Number(row.band_high);
    const fcstSvg = (!Number.isNaN(fClose)) ? `
      <line x1="${fx.toFixed(1)}" x2="${fx.toFixed(1)}" y1="${yOf(fHi).toFixed(1)}" y2="${yOf(fLo).toFixed(1)}" stroke="#34d399" stroke-width="3.2" opacity="0.8"/>
      <line x1="${(fx - 5).toFixed(1)}" x2="${(fx + 5).toFixed(1)}" y1="${yOf(fHi).toFixed(1)}" y2="${yOf(fHi).toFixed(1)}" stroke="#34d399" stroke-width="1.8"/>
      <line x1="${(fx - 5).toFixed(1)}" x2="${(fx + 5).toFixed(1)}" y1="${yOf(fLo).toFixed(1)}" y2="${yOf(fLo).toFixed(1)}" stroke="#34d399" stroke-width="1.8"/>
      <circle cx="${fx.toFixed(1)}" cy="${yOf(fClose).toFixed(1)}" r="4.8" fill="#10b981" stroke="#f8fafc" stroke-width="2"/>
    ` : "";

    const hTag = horizonTag(row, state.activeRun && state.activeRun.manifest);
    return `
      <div class="chart-legend">
        <span><span class="legend-dot" style="background:#38bdf8"></span>Close (${esc(row.currency)})</span>
        <span><span class="legend-dot" style="background:#fbbf24"></span>OOS Pred (${esc(row.best_reg_model)})</span>
        <span><span class="legend-dot" style="background:#10b981"></span>n${esc(hTag)} Forecast (±1×RMSE)</span>
        <span><span class="legend-dot" style="background:#f87171"></span>R1</span>
        <span><span class="legend-dot" style="background:#34d399"></span>S1</span>
      </div>
      <svg viewBox="0 0 ${W} ${H}" data-chart="price">
        ${grid}${pivLines}${xTicks}
        <path data-anim="line" d="${closePath}" fill="none" stroke="#38bdf8" stroke-width="2.1"/>
        ${oosPath ? `<path data-anim="line" d="${oosPath}" fill="none" stroke="#fbbf24" stroke-width="1.35" stroke-dasharray="4 3" opacity="0.9"/>` : ""}
        ${fcstSvg}
      </svg>
    `;
  }

  function buildBarComparisonSvg(items, valueKey, zeroLine, isLowerBetter, title, unit) {
    if (!items.length) return `<div class="muted">No diagnostic series available.</div>`;
    const W = 540, H = 220, P_L = 52, P_R = 16, P_T = 22, P_B = 46;
    const plotW = W - P_L - P_R;
    const plotH = H - P_T - P_B;
    const vals = items.map((d) => Number(d[valueKey] ?? 0));
    const lo = Math.min(zeroLine, ...vals);
    const hi = Math.max(zeroLine, ...vals);
    const pad = Math.max((hi - lo) * 0.18, unit === "%" ? 0.25 : 0.05);
    const minY = lo - pad, maxY = hi + pad;
    const yOf = (v) => P_T + (1 - (v - minY) / (maxY - minY)) * plotH;
    const zeroY = yOf(zeroLine);
    const slotW = plotW / items.length;
    const barW = Math.min(46, slotW * 0.56);

    let svg = `<text x="${P_L}" y="14" fill="#9aa6b5" font-size="11" font-weight="600">${esc(title)}</text>`;
    svg += `<line x1="${P_L}" x2="${W - P_R}" y1="${zeroY.toFixed(1)}" y2="${zeroY.toFixed(1)}" stroke="#4f5d70" stroke-width="1.2" stroke-dasharray="3 3"/>`;
    svg += `<text x="${P_L - 6}" y="${(zeroY + 4).toFixed(1)}" fill="#657283" font-size="10" font-family="monospace" text-anchor="end">${zeroLine.toFixed(2)}</text>`;

    items.forEach((d, i) => {
      const v = Number(d[valueKey] ?? 0);
      const cx = P_L + (i + 0.5) * slotW;
      const yTop = Math.min(yOf(v), zeroY);
      const h = Math.max(2, Math.abs(yOf(v) - zeroY));
      const good = isLowerBetter ? v < zeroLine : v > zeroLine + 0.02;
      const color = good ? "#2ea043" : (isLowerBetter ? "#d94141" : "#657283");
      svg += `<rect data-anim="bar" x="${(cx - barW / 2).toFixed(1)}" y="${yTop.toFixed(1)}" width="${barW.toFixed(1)}" height="${h.toFixed(1)}" fill="${color}" opacity="0.88" rx="6"/>`;
      svg += `<text x="${cx.toFixed(1)}" y="${(v >= zeroLine ? yTop - 4 : yTop + h + 11).toFixed(1)}" fill="#e6edf3" font-size="9.5" font-family="monospace" text-anchor="middle">${v.toFixed(unit === "%" ? 2 : 3)}${unit}</text>`;
      svg += `<text x="${cx.toFixed(1)}" y="${H - 18}" fill="#9aa6b5" font-size="9.5" font-family="monospace" text-anchor="middle">${esc(String(d.ticker).slice(0, 14))}</text>`;
    });

    return `<svg viewBox="0 0 ${W} ${H}">${svg}</svg>`;
  }

  function buildSentimentSvg(ohlcv) {
    if (!ohlcv || !ohlcv.length) return `<div class="muted">Sentiment history unavailable.</div>`;
    const tail = ohlcv.slice(-60);
    const W = 540, H = 190, P_L = 44, P_R = 16, P_T = 20, P_B = 34;
    const plotW = W - P_L - P_R;
    const plotH = H - P_T - P_B;
    const yOf = (v) => P_T + (1 - (v + 1) / 2) * plotH;
    const zY = yOf(0);
    const slotW = plotW / tail.length;
    const bw = Math.max(2, slotW * 0.72);
    let bars = `<text x="${P_L}" y="13" fill="#9aa6b5" font-size="11" font-weight="600">Rolling 6-Bar Sentiment (-1 to +1)</text>`;
    bars += `<line x1="${P_L}" x2="${W - P_R}" y1="${zY}" y2="${zY}" stroke="#4f5d70" stroke-width="1"/>`;
    bars += `<text x="${P_L - 6}" y="${yOf(1) + 4}" fill="#657283" font-size="9.5" font-family="monospace" text-anchor="end">+1</text>`;
    bars += `<text x="${P_L - 6}" y="${zY + 3}" fill="#657283" font-size="9.5" font-family="monospace" text-anchor="end">0</text>`;
    bars += `<text x="${P_L - 6}" y="${yOf(-1) + 2}" fill="#657283" font-size="9.5" font-family="monospace" text-anchor="end">-1</text>`;
    tail.forEach((d, i) => {
      const v = Number(d.sent_roll_6b || 0);
      if (Math.abs(v) < 0.001) return;
      const xp = P_L + i * slotW;
      const yt = Math.min(yOf(v), zY);
      const bh = Math.max(2, Math.abs(yOf(v) - zY));
      bars += `<rect x="${xp.toFixed(1)}" y="${yt.toFixed(1)}" width="${bw.toFixed(1)}" height="${bh.toFixed(1)}" fill="${v >= 0 ? "#2ea043" : "#d94141"}" opacity="0.8"/>`;
    });
    const first = String(tail[0].ts || "").slice(0, 10);
    const last = String(tail[tail.length - 1].ts || "").slice(0, 10);
    bars += `<text x="${P_L}" y="${H - 12}" fill="#657283" font-size="9.5" font-family="monospace">${esc(first)}</text>`;
    bars += `<text x="${W - P_R}" y="${H - 12}" fill="#657283" font-size="9.5" font-family="monospace" text-anchor="end">${esc(last)}</text>`;
    return `<svg viewBox="0 0 ${W} ${H}">${bars}</svg>`;
  }

  function buildScatterSvg(oosSeries) {
    if (!oosSeries || oosSeries.length < 5) return `<div class="muted">Insufficient OOS points for scatter plot.</div>`;
    const W = 540, H = 220, P_L = 52, P_R = 16, P_T = 22, P_B = 34;
    const plotW = W - P_L - P_R;
    const plotH = H - P_T - P_B;
    const xs = oosSeries.map((d) => Number(d.pred_ret_best || 0) * 100);
    const ys = oosSeries.map((d) => Number(d.actual_ret || 0) * 100);
    const maxAbsX = Math.max(0.5, ...xs.map(Math.abs)) * 1.15;
    const maxAbsY = Math.max(1.0, ...ys.map(Math.abs)) * 1.15;
    const xOf = (x) => P_L + ((x + maxAbsX) / (2 * maxAbsX)) * plotW;
    const yOf = (y) => P_T + (1 - (y + maxAbsY) / (2 * maxAbsY)) * plotH;
    let s = `<text x="${P_L}" y="14" fill="#9aa6b5" font-size="11" font-weight="600">OOS Predicted vs Realized Return (%)</text>`;
    s += `<line x1="${P_L}" x2="${W - P_R}" y1="${yOf(0)}" y2="${yOf(0)}" stroke="#2e3b4e" stroke-width="1"/>`;
    s += `<line x1="${xOf(0)}" x2="${xOf(0)}" y1="${P_T}" y2="${H - P_B}" stroke="#2e3b4e" stroke-width="1"/>`;
    oosSeries.forEach((d, i) => {
      const hit = (xs[i] >= 0 && ys[i] >= 0) || (xs[i] < 0 && ys[i] < 0);
      s += `<circle cx="${xOf(xs[i]).toFixed(1)}" cy="${yOf(ys[i]).toFixed(1)}" r="2.7" fill="${hit ? "#2ea043" : "#657283"}" opacity="0.72"/>`;
    });
    s += `<text x="${W / 2}" y="${H - 10}" fill="#657283" font-size="9.5" font-family="monospace" text-anchor="middle">Predicted % (±${maxAbsX.toFixed(2)}%)</text>`;
    s += `<text x="12" y="${H / 2}" fill="#657283" font-size="9.5" font-family="monospace" text-anchor="middle" transform="rotate(-90 12 ${H / 2})">Realized %</text>`;
    return `<svg viewBox="0 0 ${W} ${H}">${s}</svg>`;
  }

  // --- Ticker Detail View ---
  function renderDetail() {
    const run = state.activeRun;
    const bar = el("detail-ticker-bar");
    const box = el("detail-content");
    if (!run || !run.summary || !run.summary.length) {
      bar.innerHTML = "";
      box.innerHTML = `<div class="empty-state">Load or execute a run first to inspect ticker details.</div>`;
      return;
    }

    const summary = run.summary;
    if (!state.activeTicker || !summary.some((r) => r.ticker === state.activeTicker)) {
      state.activeTicker = summary[0].ticker;
    }
    const row = summary.find((r) => r.ticker === state.activeTicker);
    const art = (run.ticker_artifacts || {})[row.ticker] || {};
    const an = art.analytics || {};
    const pivots = an.pivots || { S2: row.S2, S1: row.S1, P: row.P, R1: row.R1, R2: row.R2 };
    const swings = an.swings || { swing_low: row.swing_low, swing_high: row.swing_high };
    const oosMeta = (run.oos_metrics || {})[row.ticker] || {};

    bar.innerHTML = summary.map((r) =>
      `<button type="button" class="ticker-pill ${r.ticker === row.ticker ? "active" : ""}" data-tk="${esc(r.ticker)}">${esc(r.ticker)} <span class="muted">${esc(r.currency)}</span></button>`
    ).join("");
    bar.querySelectorAll(".ticker-pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.activeTicker = btn.dataset.tk;
        renderDetail();
      });
    });

    const catTable = (items, emptyMsg) => {
      if (!items || !items.length) return `<div class="muted">${esc(emptyMsg)}</div>`;
      return `<div class="table-wrap"><table>
        <thead><tr><th>Score</th><th>Headline</th><th>Source / UTC</th><th>Engagement</th></tr></thead>
        <tbody>${items.map((it) => {
          const url = safeUrl(it.url);
          const ttl = url ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(it.title)}</a>` : esc(it.title);
          const eng = [];
          if (it.likes != null) eng.push(`L:${fmtCount(it.likes)}`);
          if (it.views != null) eng.push(`V:${fmtCount(it.views)}`);
          if (it.author_followers != null) eng.push(`F:${fmtCount(it.author_followers)}`);
          const sc = it.sentiment != null ? `${Number(it.sentiment) >= 0 ? "+" : ""}${Number(it.sentiment).toFixed(2)}` : "—";
          return `<tr>
            <td class="num mono">${sc}</td>
            <td>${ttl}</td>
            <td class="sec">${esc(it.publisher || it.source)}<div class="muted mono">${esc(it.published_utc)}</div></td>
            <td class="mono sec">${eng.length ? eng.join(" ") : "—"}</td>
          </tr>`;
        }).join("")}</tbody></table></div>`;
    };

    const regRows = (oosMeta.regression_metrics || []).map((m) => `
      <tr>
        <td class="mono">${esc(m.model)}</td>
        <td>${esc(m.target_kind)}</td>
        <td class="num">${fmtNum(m.price_rmse_pct, 3)}%</td>
        <td class="num ${Number(m.delta_rmse_vs_naive_pct) < 0 ? "val-pos" : (m.delta_rmse_vs_naive_pct > 0 ? "val-neg" : "")}">${fmtPct(m.delta_rmse_vs_naive_pct, 3)}</td>
        <td class="num">${fmtCcy(m.mae_native, row.currency, 2)}</td>
        <td class="num">${Number(m.spearman_ic) >= 0 ? "+" : ""}${fmtNum(m.spearman_ic, 3)}</td>
        <td class="num">${fmtNum(m.scale_sanity_1_minus_mape_pct, 2)}%</td>
      </tr>
    `).join("");

    const clfRows = (oosMeta.classification_metrics || []).map((m) => `
      <tr>
        <td class="mono">${esc(m.model)}</td>
        <td>${esc(m.target_kind)}</td>
        <td class="num">${fmtNum(m.roc_auc, 3)}</td>
        <td class="num">${fmtNum(m.balanced_accuracy, 3)}</td>
        <td class="num">${fmtNum(m.brier, 4)}</td>
        <td class="num">${fmtNum(m.log_loss, 4)}</td>
        <td class="num">${fmtNum((m.calibration || {}).calibration_gap, 3)}</td>
      </tr>
    `).join("");

    const foldRows = (oosMeta.fold_bounds || []).map((f) => `
      <tr>
        <td class="mono">#${f.fold}</td>
        <td class="mono sec">${esc(String(f.train_start).slice(0, 10))} → ${esc(String(f.train_end).slice(0, 10))}</td>
        <td class="num">${f.gap_bars}b</td>
        <td class="mono sec">${esc(String(f.test_start).slice(0, 10))} → ${esc(String(f.test_end).slice(0, 10))}</td>
        <td class="num">${f.n_train} / ${f.n_test}</td>
      </tr>
    `).join("");

    const ahItems = art.after_hours_items || [];
    const dtHTag = horizonTag(row, state.activeRun && state.activeRun.manifest);
    const ladderRows = [
      { cls: "is-res", label: "Resistance R2", val: pivots.R2 },
      { cls: "is-res", label: "Resistance R1", val: pivots.R1 },
      { cls: "is-pivot", label: "Classic Pivot P", val: pivots.P },
      { cls: "is-fcst", label: `n${dtHTag} Forecast (${fmtPct(row.pred_ret_pct, 2)})`, val: row.pred_close },
      { cls: "is-curr", label: "Last Close", val: row.last_close },
      { cls: "is-sup", label: "Support S1", val: pivots.S1 },
      { cls: "is-sup", label: "Support S2", val: pivots.S2 },
    ];

    const vWord = row.verdict || (row.position === "Long" ? "BUY" : (row.position === "Short" ? "SELL" : "WAIT"));
    const vCls = vWord === "BUY" ? "pill-long" : (vWord === "SELL" ? "pill-short" : "pill-flat");
    const rLow = Number(row.band_low ?? row.last_close);
    const rHigh = Number(row.band_high ?? row.last_close);
    const rSpan = Math.max(rHigh - rLow, 1e-6);
    const lastPos = Math.max(2, Math.min(98, ((Number(row.last_close) - rLow) / rSpan) * 100));
    const predPos = Math.max(2, Math.min(98, ((Number(row.pred_close) - rLow) / rSpan) * 100));
    box.innerHTML = `
      <div class="verdict-strip">
        <div>
          <div class="kpi-label">One-Word Verdict</div>
          <span class="verdict-word ${vCls}">${esc(vWord)}</span>
        </div>
        <div>
          <div class="kpi-label">Expected Move (Point)</div>
          <div class="kpi-val" style="font-size:17px;">${fmtPct(row.pred_ret_pct, 2)}</div>
          <div class="kpi-sub">${esc(row.model_tilt || "Neutral")} · ${esc(row.position)}</div>
        </div>
        <div>
          <div class="kpi-label">Kitna Badhega (+1<span class="keep-case">σ</span> OOS)</div>
          <div class="kpi-val val-pos" style="font-size:17px;">+${fmtNum(row.upside_ccy, 2)} ${esc(row.currency)}</div>
          <div class="kpi-sub">+${fmtNum(row.upside_pct, 2)}% (uncertainty band)</div>
        </div>
        <div>
          <div class="kpi-label">Kitna Girega (−1<span class="keep-case">σ</span> OOS)</div>
          <div class="kpi-val val-neg" style="font-size:17px;">${fmtNum(row.downside_ccy, 2)} ${esc(row.currency)}</div>
          <div class="kpi-sub">${fmtNum(row.downside_pct, 2)}% (uncertainty band)</div>
        </div>
        <div class="range-visual">
          <div class="range-visual-labels">
            <span>−1σ Low: ${fmtNum(rLow, 2)}</span>
            <span>Last: ${fmtNum(row.last_close, 2)} (white) · Forecast: ${fmtNum(row.pred_close, 2)} (emerald)</span>
            <span>+1σ High: ${fmtNum(rHigh, 2)}</span>
          </div>
          <div class="range-track">
            <div class="range-marker" style="left:${lastPos.toFixed(1)}%;" title="Last Close"></div>
            <div class="range-marker range-marker-pred" style="left:${predPos.toFixed(1)}%;" title="n${esc(dtHTag)} Forecast"></div>
          </div>
        </div>
      </div>

      <section class="panel">
        <div class="panel-head">
          <div>
            <h2>${esc(row.ticker)} — ${esc(row.asset_name)}</h2>
            <div class="muted">${esc(row.exchange_label)} · Benchmark: <code>${esc(row.benchmark_index)}</code> · TZ: <code>${esc(row.timezone)}</code> · Resolution: <code>${esc(row.resolution_note || "resolved")}</code></div>
          </div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
            <span class="pill ${tierPillClass(row.source_tier)}">${esc(row.source_tier)}</span>
            <span class="pill pill-neutral">${esc(row.divergence_badge || "Neutral / Mixed")}</span>
            <span class="pill ${posPillClass(row.position)}">${esc(row.position)}</span>
          </div>
        </div>
        <div class="sec">${esc(row.position_reason || "")}</div>
      </section>

      <div class="grid-detail">
        <section class="panel">
          <h3>Price History, OOS Forecast Overlay &amp; n${esc(dtHTag)} Band (±1×OOS RMSE)</h3>
          <div class="chart-box">${buildPriceSvg(art.ohlcv_tail || [], art.oos_series || [], row, pivots)}</div>
          <div class="kv-list" style="margin-top:12px;">
            <div class="kv-item"><span>Forecast Band (±1×RMSE)</span><strong>${fmtNum(row.band_low, 2)} – ${fmtNum(row.band_high, 2)} ${esc(row.currency)}</strong></div>
            <div class="kv-item"><span>Best Reg / Clf (OOS)</span><strong>${esc(row.best_reg_model)} / ${esc(row.best_clf_model)}</strong></div>
            <div class="kv-item"><span>Benchmark Excess ΔRMSE%</span><strong>${fmtPct(row.excess_delta_rmse_pct, 3)}</strong></div>
            <div class="kv-item"><span>Benchmark Excess ROC-AUC</span><strong>${fmtNum(row.excess_roc_auc, 3)}</strong></div>
          </div>
        </section>

        <section class="panel">
          <h3>Support / Resistance Ladder (${esc(row.currency)})</h3>
          <div class="ladder">
            ${ladderRows.map((l) => `<div class="ladder-row ${l.cls}"><span class="ladder-label">${esc(l.label)}</span><span class="ladder-price">${fmtNum(l.val, 2)}</span></div>`).join("")}
          </div>
          <h4>Regime &amp; Technicals</h4>
          <div class="kv-list">
            <div class="kv-item"><span>RSI-14</span><strong>${fmtNum(an.rsi_14 ?? row.rsi_14, 1)}</strong></div>
            <div class="kv-item"><span>ATR-14%</span><strong>${fmtNum(an.atr_14_pct ?? row.atr_14_pct, 2)}%</strong></div>
            <div class="kv-item"><span>Swing Low (40b)</span><strong>${fmtNum(swings.swing_low, 2)}</strong></div>
            <div class="kv-item"><span>Swing High (40b)</span><strong>${fmtNum(swings.swing_high, 2)}</strong></div>
          </div>
          <div class="muted" style="margin-top:8px;">RSI regime: ${esc(an.rsi_regime || row.rsi_regime || "—")} · Bars: ${fmtCount(row.bars_clean)} · Sent coverage: ${fmtNum(row.sent_coverage_pct, 2)}%</div>
        </section>
      </div>

      <section class="panel">
        <div class="panel-head">
          <h3>Post-Close After-Hours Snapshot (Isolated from Training Features)</h3>
          <span class="pill pill-warn">${fmtCount(ahItems.length || row.after_hours_count)} item(s) · mean sent ${row.after_hours_mean_sent != null ? fmtNum(row.after_hours_mean_sent, 3) : "—"}</span>
        </div>
        ${catTable(ahItems, "No items published after the last completed session close.")}
      </section>

      <div class="grid-2">
        <section class="panel">
          <h3>Top Real Bullish Catalysts</h3>
          ${catTable(an.top_bullish_catalysts || [], "No scored bullish headlines/posts.")}
        </section>
        <section class="panel">
          <h3>Top Real Bearish Catalysts</h3>
          ${catTable(an.top_bearish_catalysts || [], "No scored bearish headlines/posts.")}
        </section>
      </div>

      <div class="grid-2">
        <section class="panel">
          <h3>OOS Regression Diagnostics</h3>
          <div class="table-wrap"><table>
            <thead><tr><th>Model</th><th>Target</th><th class="num">RMSE%</th><th class="num">ΔRMSE%</th><th class="num">MAE</th><th class="num">IC</th><th class="num">1-MAPE%*</th></tr></thead>
            <tbody>${regRows || `<tr><td colspan="7" class="muted">Insufficient history for CV.</td></tr>`}</tbody>
          </table></div>
          <div class="muted" style="margin-top:6px;">*1-MAPE% is a scale sanity check only — not directional skill.</div>
        </section>
        <section class="panel">
          <h3>OOS Classification Diagnostics</h3>
          <div class="table-wrap"><table>
            <thead><tr><th>Model</th><th>Target</th><th class="num">AUC</th><th class="num">BalAcc</th><th class="num">Brier</th><th class="num">LogLoss</th><th class="num">CalGap</th></tr></thead>
            <tbody>${clfRows || `<tr><td colspan="7" class="muted">Insufficient history for CV.</td></tr>`}</tbody>
          </table></div>
        </section>
      </div>

      <section class="panel">
        <h3>Purged Chronological Walk-Forward Fold Bounds (Zero Target Overlap)</h3>
        <div class="table-wrap"><table>
          <thead><tr><th>Fold</th><th>Train Window (UTC)</th><th class="num">Purge+Embargo</th><th>Test Window (UTC)</th><th class="num">n_train / n_test</th></tr></thead>
          <tbody>${foldRows || `<tr><td colspan="5" class="muted">No CV folds.</td></tr>`}</tbody>
        </table></div>
      </section>
    `;
  }

  // --- Diagnostic Charts Tab ---
  function renderDiagnostics() {
    const run = state.activeRun;
    const box = el("diagnostics-content");
    if (!run || !run.summary || !run.summary.length) {
      box.innerHTML = `<div class="empty-state">Load or execute a run first to view diagnostics.</div>`;
      return;
    }
    const slug = (run.manifest || {}).run_slug;
    const rows = run.summary;
    const activeRow = rows.find((r) => r.ticker === state.activeTicker) || rows[0];
    const art = (run.ticker_artifacts || {})[activeRow.ticker] || {};
    const oosMeta = (run.oos_metrics || {})[activeRow.ticker] || {};
    const bestClf = (oosMeta.classification_metrics || []).find((m) => m.model === activeRow.best_clf_model);
    const buckets = (bestClf && bestClf.calibration && bestClf.calibration.buckets) || [];

    box.innerHTML = `
      <section class="panel">
        <div class="panel-head">
          <h2>Out-of-Sample Diagnostic Charts — <code>${esc(slug)}</code></h2>
          <div style="display:flex;gap:8px;flex-wrap:wrap;">
            <a class="btn btn-ghost btn-sm" href="/api/runs/${encodeURIComponent(slug)}/report" target="_blank" rel="noopener">Open Standalone report.html</a>
            <a class="btn btn-ghost btn-sm" href="/api/runs/${encodeURIComponent(slug)}/csv/ticker_summary">Download Summary CSV</a>
          </div>
        </div>
        <div class="grid-2">
          <div class="chart-box">${buildBarComparisonSvg(rows, "oos_delta_rmse_vs_naive_pct", 0.0, true, "ΔRMSE% vs naive_persistence (< 0% beats naive)", "%")}</div>
          <div class="chart-box">${buildBarComparisonSvg(rows, "oos_roc_auc", 0.50, false, "OOS Directional ROC-AUC (0.50 = coin flip)", "")}</div>
        </div>
      </section>

      <div class="grid-2">
        <section class="panel">
          <h3>Active Ticker Return Calibration — <code>${esc(activeRow.ticker)}</code></h3>
          <div class="chart-box">${buildScatterSvg(art.oos_series || [])}</div>
        </section>
        <section class="panel">
          <h3>Sentiment 6-Bar Timeline — <code>${esc(activeRow.ticker)}</code></h3>
          <div class="chart-box">${buildSentimentSvg(art.ohlcv_tail || [])}</div>
        </section>
      </div>

      <section class="panel">
        <h3>Probability Reliability Buckets (${esc(activeRow.ticker)} · ${esc(activeRow.best_clf_model)})</h3>
        <div class="table-wrap"><table>
          <thead><tr><th>Predicted Range</th><th class="num">Samples</th><th class="num">Mean Pred P(Up)</th><th class="num">Observed Up Rate</th></tr></thead>
          <tbody>${buckets.length ? buckets.map((b) => `
            <tr>
              <td class="mono">${esc(b.range)}</td>
              <td class="num">${b.n}</td>
              <td class="num">${fmtNum(b.pred_mean, 3)}</td>
              <td class="num">${fmtNum(b.obs_rate, 3)}</td>
            </tr>`).join("") : `<tr><td colspan="4" class="muted">No reliability buckets with ≥3 samples.</td></tr>`}
          </tbody>
        </table></div>
      </section>
    `;
  }

  // --- Structured Research Tab (Phase 2 — zero raw dumps!) ---
  async function loadResearch() {
    try {
      state.research = await apiGet("/api/research");
      renderResearch();
    } catch (err) {
      el("research-content").innerHTML = `<div class="error-banner">Failed to load research metadata: ${esc(err.message)}</div>`;
    }
  }

  function renderResearch() {
    const res = state.research;
    if (!res) return;
    const tiers = [...new Set((res.source_matrix || []).map((s) => s.tier))];
    const filtered = (res.source_matrix || []).filter((s) => !state.researchTierFilter || s.tier === state.researchTierFilter);

    const statusBadge = (st) => {
      const s = String(st || "");
      if (s.startsWith("200")) return `<span class="pill pill-long">${esc(s)}</span>`;
      if (/403|429|Timeout|fail/i.test(s)) return `<span class="pill pill-short">${esc(s)}</span>`;
      return `<span class="pill pill-neutral">${esc(s)}</span>`;
    };

    el("research-content").innerHTML = `
      <section class="panel">
        <div class="panel-head">
          <h2>1. Source Coverage &amp; Tier Matrix <span class="muted">· Verified ${esc(res.audit_date)}</span></h2>
          <select id="research-tier-filter">
            <option value="">All Tiers</option>
            ${tiers.map((t) => `<option value="${esc(t)}" ${t === state.researchTierFilter ? "selected" : ""}>${esc(t)}</option>`).join("")}
          </select>
        </div>
        <div class="table-wrap"><table>
          <thead><tr><th>Source</th><th>Tier</th><th>Category</th><th>Status</th><th>Freshness</th><th>Rate Limits &amp; Operational Notes</th></tr></thead>
          <tbody>${filtered.map((s) => `
            <tr>
              <td><strong>${esc(s.source)}</strong><div class="muted mono">${esc(s.endpoint)}</div></td>
              <td class="sec">${esc(s.tier)}</td>
              <td class="sec">${esc(s.category)}</td>
              <td>${statusBadge(s.status)}</td>
              <td class="sec">${esc(s.freshness)}</td>
              <td class="sec">${esc(s.rate_limit)}<div class="muted">${esc(s.notes)}</div></td>
            </tr>`).join("")}
          </tbody>
        </table></div>
      </section>

      <section class="panel">
        <h2>2. Field Availability Table <span class="muted">· Unavailable fields remain strictly N/A (never fabricated)</span></h2>
        <div class="table-wrap" style="margin-top:8px;"><table>
          <thead><tr><th>Source Group</th><th>Timestamps (UTC)</th><th>Text</th><th>Likes</th><th>Reposts</th><th>Views</th><th>Comments</th><th>Author Followers</th><th>Crowd Tag</th></tr></thead>
          <tbody>${(res.field_availability || []).map((f) => `
            <tr>
              <td><strong>${esc(f.source)}</strong></td>
              <td class="mono sec">${esc(f.timestamps_utc)}</td>
              <td class="sec">${esc(f.text)}</td>
              <td class="mono sec">${esc(f.likes)}</td>
              <td class="mono sec">${esc(f.reposts)}</td>
              <td class="mono sec">${esc(f.views)}</td>
              <td class="mono sec">${esc(f.comments)}</td>
              <td class="mono sec">${esc(f.author_followers)}</td>
              <td class="sec">${esc(f.crowd_tag)}</td>
            </tr>`).join("")}
          </tbody>
        </table></div>
      </section>

      <div class="grid-2">
        <section class="panel">
          <h2>3. Anti-Leakage &amp; Validation Architecture</h2>
          <div class="note-list" style="margin-top:8px;">
            ${(res.anti_leakage_notes || []).map((n) => `
              <div class="note-row">
                <div class="note-row-title">${esc(n.control)}</div>
                <div class="note-row-body">${esc(n.rule)}</div>
              </div>`).join("")}
          </div>
        </section>

        <section class="panel">
          <h2>4. Model &amp; Regime Findings</h2>
          <div class="note-list" style="margin-top:8px;">
            ${(res.model_findings || []).map((n) => `
              <div class="note-row">
                <div class="note-row-title">${esc(n.topic)}</div>
                <div class="note-row-body">${esc(n.detail)}</div>
              </div>`).join("")}
          </div>
        </section>
      </div>

      <section class="panel">
        <h2>5. Custom Apify Actor &amp; Plug-In Notes</h2>
        <div class="kv-list" style="margin-top:8px;">
          <div class="kv-item"><span>Actor Slug</span><strong>${esc(res.plugin_architecture.actor_id)}</strong></div>
          <div class="kv-item"><span>GitHub Repository</span><strong><a href="${esc(safeUrl(res.plugin_architecture.repo))}" target="_blank" rel="noopener noreferrer">${esc(res.plugin_architecture.repo)}</a></strong></div>
          <div class="kv-item"><span>Proxy Policy</span><strong>${esc(res.plugin_architecture.proxy_policy)}</strong></div>
          <div class="kv-item"><span>Cached Mode Safety</span><strong>${esc(res.plugin_architecture.cached_mode_safety)}</strong></div>
        </div>
        <div class="note-row" style="margin-top:8px;">
          <div class="note-row-title">Cursor / Incremental Dedup State &amp; Security</div>
          <div class="note-row-body">${esc(res.plugin_architecture.state_cursor)} ${esc(res.plugin_architecture.security)}</div>
        </div>
        <h4>Verified Multilingual Hugging Face Models (Sequential CPU Loading)</h4>
        <div class="table-wrap"><table>
          <thead><tr><th>Bucket</th><th>Repository</th><th>Verified id2label Mapping</th></tr></thead>
          <tbody>${(res.environment.hf_models || []).map((m) => `
            <tr><td>${esc(m.bucket)}</td><td class="mono">${esc(m.model)}</td><td class="mono sec">${esc(m.id2label)}</td></tr>`).join("")}
          </tbody>
        </table></div>
      </section>
    `;

    const sel = el("research-tier-filter");
    if (sel) {
      sel.addEventListener("change", (e) => {
        state.researchTierFilter = e.target.value;
        renderResearch();
      });
    }
  }

  // --- History & Cache Tab ---
  function renderHistory() {
    const box = el("history-content");
    const runs = state.runs || [];
    const c = state.cache || {};
    const apifyBySrc = (c.apify && c.apify.by_source)
      ? Object.entries(c.apify.by_source).map(([k, v]) => `${k}: ${v}`).join(" · ")
      : "—";

    const activeSlug = state.activeRun ? (state.activeRun.manifest || {}).run_slug : "";

    box.innerHTML = `
      <section class="panel">
        <h2>Local Cache Inspector</h2>
        <div class="kv-list" style="margin-top:8px;">
          <div class="kv-item"><span>OHLCV Price Cache</span><strong>${fmtCount((c.prices || {}).files)} file(s) · ${fmtNum((c.prices || {}).size_kb, 1)} KB</strong></div>
          <div class="kv-item"><span>Free News Cache</span><strong>${fmtCount((c.news_free || {}).files)} file(s) · ${fmtNum((c.news_free || {}).size_kb, 1)} KB</strong></div>
          <div class="kv-item"><span>Cumulative Apify Archive</span><strong>${fmtCount((c.apify || {}).items || 0)} item(s) · ${fmtNum((c.apify || {}).size_kb, 1)} KB</strong><div class="muted">${esc(apifyBySrc)}</div></div>
          <div class="kv-item"><span>SEC CIK Map Cache</span><strong>${(c.sec_tickers || {}).exists ? `present (${fmtNum(c.sec_tickers.size_kb, 1)} KB)` : "not cached"}</strong></div>
        </div>
      </section>

      <section class="panel">
        <h2>Isolated Run History (${runs.length})</h2>
        <div class="table-wrap" style="margin-top:8px;"><table>
          <thead><tr><th>Run Slug</th><th>Generated (UTC)</th><th>Tickers</th><th>Config</th><th>Tier</th><th>Actions</th></tr></thead>
          <tbody>${runs.length ? runs.map((r) => `
            <tr ${r.run_slug === activeSlug ? 'style="background:var(--accent-dim);"' : ""}>
              <td class="mono slug-cell">${esc(r.run_slug)}</td>
              <td class="mono sec">${esc(r.generated_utc)}</td>
              <td class="mono">${esc((r.tickers_resolved || []).join(", "))}</td>
              <td class="mono sec">${esc(r.interval)} h${r.horizon} · ${esc(r.mode)}${r.skip_sentiment ? " · no-hf" : ""}</td>
              <td><span class="pill ${tierPillClass(r.source_tier)}">${esc(r.source_tier)}</span></td>
              <td style="white-space:nowrap;">
                <button type="button" class="btn btn-ghost btn-sm" data-load-run="${esc(r.run_slug)}">${r.run_slug === activeSlug ? "Loaded" : "Load"}</button>
                ${r.has_report ? `<a class="btn btn-ghost btn-sm" href="/api/runs/${encodeURIComponent(r.run_slug)}/report" target="_blank" rel="noopener">HTML</a>` : ""}
                <a class="btn btn-ghost btn-sm" href="/api/runs/${encodeURIComponent(r.run_slug)}/csv/next_bar_forecast">CSV</a>
              </td>
            </tr>`).join("") : `<tr><td colspan="6" class="muted">No saved runs found.</td></tr>`}
          </tbody>
        </table></div>
      </section>
    `;

    box.querySelectorAll("button[data-load-run]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          el("progress-strip").classList.add("hidden");
          await loadRun(btn.dataset.loadRun);
          switchTab("overview");
        } catch (err) {
          showError(`Failed to load run: ${err.message}`);
        }
      });
    });
  }

  // --- Job Submission & Live Progress Polling ---
  async function handleRunSubmit(e) {
    e.preventDefault();
    showError("");
    const tickers = el("input-tickers").value.trim();
    if (!tickers) return;

    const horizonVal = Math.max(1, Math.min(20, Math.round(Number(el("input-horizon").value) || 1)));
    el("input-horizon").value = String(horizonVal);
    const payload = {
      tickers,
      interval: el("input-interval").value,
      horizon: horizonVal,
      mode: el("input-mode").value,
      skip_sentiment: !el("chk-sentiment").checked,
      use_apify: el("chk-apify").checked && !el("chk-apify").disabled,
      use_exa: el("chk-exa").checked && !el("chk-exa").disabled,
    };

    const runBtn = el("run-btn");
    runBtn.disabled = true;
    runBtn.textContent = "Running...";
    el("progress-strip").classList.remove("hidden");
    el("progress-stage").textContent = "submitting";
    el("progress-msg").textContent = "Launching pipeline job...";
    el("progress-pct").textContent = "0%";
    el("progress-fill").style.width = "2%";

    try {
      const r = await fetch("/api/jobs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const body = await r.json();
      if (!r.ok) throw new Error(body.detail || `HTTP ${r.status}`);
      state.activeJobId = body.job_id;
      pollJob(body.job_id);
    } catch (err) {
      runBtn.disabled = false;
      runBtn.textContent = "Run Analysis";
      el("progress-strip").classList.add("hidden");
      showError(err.message);
    }
  }

  async function pollJob(jobId) {
    if (state.pollTimer) clearTimeout(state.pollTimer);
    try {
      const job = await apiGet(`/api/jobs/${encodeURIComponent(jobId)}`);
      el("progress-stage").textContent = job.stage || job.status;
      el("progress-msg").textContent = job.message || "";
      el("progress-pct").textContent = `${job.pct || 0}%`;
      el("progress-fill").style.width = `${job.pct || 0}%`;

      const logs = job.logs || [];
      el("log-count").textContent = String(logs.length);
      el("log-drawer-meta").textContent = `Job ${job.job_id} · ${job.status} · ${job.stage}`;
      el("log-entries").innerHTML = logs
        .map((l) => `<div class="log-line log-lvl-${esc(l.level)}">[${esc(l.ts)}] ${esc(l.msg)}</div>`)
        .join("");

      if (job.status === "completed") {
        el("run-btn").disabled = false;
        el("run-btn").textContent = "Run Analysis";
        await loadRunsList(false);
        if (job.run_slug) {
          await loadRun(job.run_slug);
        }
        return;
      }
      if (job.status === "failed") {
        el("run-btn").disabled = false;
        el("run-btn").textContent = "Run Analysis";
        showError(job.error || "Pipeline job failed.");
        return;
      }
      state.pollTimer = setTimeout(() => pollJob(jobId), 1200);
    } catch (err) {
      el("run-btn").disabled = false;
      el("run-btn").textContent = "Run Analysis";
      showError(`Job polling error: ${err.message}`);
    }
  }

  document.addEventListener("DOMContentLoaded", init);
})();
