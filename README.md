# Xestal Global Alpha

A production-grade, **100% free-first** (zero mandatory paid APIs) global equity, ETF, and crypto multilingual sentiment + leak-free `n+1` forecasting platform with an **institutional slate-dark web terminal UI**, purged walk-forward validation, and an optional custom Apify Actor (`apify_actor/`).

---

## Architecture & End-to-End Pipeline

```text
UI / CLI Input (tickers or company names, presets, 1d/1h, horizon 1/3/5, live/cached)
  └─> src/resolver.py              Yahoo search + HK/KR normalization + GBp preservation + real benchmark mapping
        └─> src/ingestion/
              ├── prices.py         yfinance OHLCV + regional benchmark (^GSPC, ^NSEI, ^HSI, ^KS11, ^N225, ^FTSE, ^GDAXI)
              ├── news_free.py      0-key yfinance news, Yahoo RSS, localized Google News RSS, SEC EDGAR, HKEXnews, Cointelegraph
              └── social_optional.py Optional custom Apify Actor / cheerio fallback / Exa.ai (obeys mode='cached', 0 credits)
                    └─> src/validator.py    Pydantic v2 UTC check, +24h date-only shift, spam/flood/dedup, nullable engagement
                          └─> src/sentiment.py   Sequential CPU HF (ProsusAI/finbert, KR-FinBert-SC, twitter-xlm-roberta)
                                └─> src/features.py   Causal merge_asof(forward/backward), post-close isolation, scale-free math
                                      └─> src/model.py     Purged walk-forward CV + embargo, inner-CV tuning, naive/majority/excess
                                            └─> src/analytics.py  Classic pivots (S2..R2), swing levels, divergence, OOS-gated stance
                                                  └─> data/runs/<slug>/ & reports/runs/<slug>/report.html + ui_bundle.json
                                                        └─> src/server.py + src/ui/static/  Interactive Institutional Terminal UI
```

---

## Free vs Optional Data Sources

- **Default (`Free News-Only`, \$0 / ₹0, 0 keys):** `yfinance` prices & benchmarks, `yfinance` `Ticker.news`, `Yahoo Finance RSS`, localized `Google News RSS` (`0.9s` pacing), `SEC EDGAR` US filings (`8-K`/`10-Q`/`10-K`), `HKEXnews Regulatory RSS`, `Cointelegraph RSS`.
- **Optional (`Social+News`, custom Apify Actor):** `x_estal/xestal-global-alpha-collector` ([standalone repo](https://github.com/XestalNitish/xestal-global-alpha-collector)) adds `Stocktwits` (US/Crypto, native `likes`/`author_followers`/`crowd_sentiment`), `Telegram t.me/s/` (native `views`), `Naver Mobile Stock News` (`KST → UTC`), and `AAStocks EN/TC` (`ConvertToLocalTime` `HKT → UTC` + native `Recommend`/`Positive`/`Negative` crowd votes) with persistent KV dedup state and **\$0 proxy default (`NONE`)**.
- **Excluded (blocked / unstable):** `Reddit` JSON (`403`), `CoinDesk RSS` (`429`), `GDELT Doc 2.0` (SSL timeout), `Daum Finance` (DNS fail locally / `404` cloud).

See [RESEARCH_NOTES.md](RESEARCH_NOTES.md) for the full Source Coverage Matrix, Field Availability Table (`N/A` where unavailable), Anti-Leakage notes, and verified Hugging Face `id2label` mappings.

---

## Anti-Leakage & Honest Accuracy Guarantees

- **Strict UTC (`datetime64[ns, UTC]`):** Explicit regional conversion (`KST`/`HKT` → `UTC`) and nanosecond resolution safety for `pandas 3.x`.
- **Conservative `+24h` Shift:** Date-only (`YYYY-MM-DD`) and midnight placeholders (`00:00:00Z` from Exa.ai) shift forward `+24h`.
- **Causal `merge_asof`:** News/social aligns `direction="forward"` against conservative session close (`decision_time_utc`). Cross-timezone benchmarks align `direction="backward"` so Asian markets never peek at unclosed US sessions.
- **After-Hours Isolation:** Post-close items save strictly to `after_hours_snapshot.csv` and never enter training features.
- **Purged Walk-Forward CV:** Chronological expanding folds enforce `gap >= horizon + max(2, horizon)`, with inner purged CV tuning inside each training fold.
- **Honest Metrics:** `1 - MAPE%` is explicitly marked as *scale sanity only* (naturally reads `96–99%` on daily prices). True skill uses `ΔRMSE% vs naive_persistence`, `ROC-AUC`, `Balanced Accuracy`, `Spearman IC`, `Brier`, `LogLoss`, calibration buckets, and benchmark-relative excess returns (`Ridge_excess` / `Logistic_excess`). Positions default to **`Flat / No Trade`** when OOS skill gates are unmet.

---

## Institutional Web Terminal UI

Launch locally (binds strictly to `127.0.0.1:8000`):

```powershell
uv sync --extra dev
uv run python main.py --serve --port 8000
```

Views:
1. **Overview:** Executive KPI strip, search/exchange/stance filters, sortable **per-exchange leaderboards** preserving native currencies (`INR`, `USD`, `HKD`, `KRW`, `GBp`, etc.), and `source_tier` badges.
2. **Ticker Detail:** Interactive SVG price chart with OOS forecast overlay & `±1×OOS RMSE` band, Support/Resistance ladder (`R2, R1, P, Last, Forecast, S1, S2`), RSI/ATR/swing regime, isolated post-close snapshot, sanitized catalysts, regression/classification diagnostics, and purged CV fold bounds.
3. **Diagnostics:** `ΔRMSE% vs Naive` and `ROC-AUC` comparison bars, predicted-vs-realized return scatter, rolling 6-bar sentiment timeline, reliability buckets, and links to standalone `report.html` + CSV downloads.
4. **Research:** Structured 5-part research audit (Source Matrix with tier filter, Field Availability Table with `N/A`, Anti-Leakage notes, Model & Regime Findings, Apify Actor notes).
5. **History & Cache:** Isolated run switcher (zero cross-run state bleed) + local cache inspector (`prices`, `news_free`, cumulative `apify` archive, `sec_tickers`).
6. **Execution Log Drawer:** Real pipeline stages (`resolve → prices → news_free → optional → validate → sentiment → modeling → report → done`) with timestamped secret-redacted logs.

---

## Verified End-to-End UI Test Runs (Honest Metrics)

Both runs executed directly through the live UI (`1d`, `+1 bar`, `live`, HF Sentiment enabled, `Free News-Only`, `0` console errors):

| Test | Ticker | Run Slug | Exchange / CCY / Benchmark | Last Close | n+1 Forecast (±1×RMSE) | `ΔRMSE% vs Naive` | `ROC-AUC` | `Bal Acc` | `IC` | `1-MAPE%*` | Sent Cov% | Stance |
| --- | --- | --- | --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| **Test 1 (India)** | `RELIANCE.NS` | `20261219_182611Z_1d_h1_RELIANCE_6b63` | NSE India / `INR` / `^NSEI` | `1,246.00` | `1,245.67` `[1,225.51–1,265.82]` | `+0.211%` | `0.533` | `0.530` | `+0.079` | `98.93%` | `4.44%` | `Flat / No Trade` |
| **Test 2 (US/Global)** | `AAPL` | `20261219_183154Z_1d_h1_AAPL_63a3` | NASDAQ/NYSE / `USD` / `^GSPC` | `337.76` | `338.07` `[333.31–342.82]` | `+0.008%` | `0.532` | `0.525` | `-0.044` | `98.85%` | `2.00%` | `Flat / No Trade` |

*\*`1-MAPE%` is scale sanity only. Test 2 confirmed zero cross-run bleed (`AAPL`/`USD` only), and History & Cache `Load` cleanly switched back to `RELIANCE.NS` (`INR`). Note: `AAPL` showed `19` isolated post-close items (mean sentiment `+0.141`) and `excess_delta_rmse_pct = -0.196%`.*

---

## CLI Usage (`uv`)

```powershell
# Run full unit, anti-leakage, API, and local Actor fixture tests
uv run pytest

# Launch interactive Institutional Web UI
uv run python main.py --serve --port 8000

# Free 0-key CLI run
uv run python main.py --tickers "AAPL,RELIANCE.NS,0700.HK,005930.KS,BTC-USD" --interval 1d --horizon 1

# Built-in presets: global_mix | us_tech | india_nifty | hkex_krx | crypto_core
uv run python main.py --preset india_nifty --interval 1d --horizon 3

# Optional custom Apify Actor (reads local .env; zero credits in --mode cached)
uv run python main.py --preset global_mix --interval 1d --horizon 1 --use-apify

# Fast technical-only iteration (skip HF sentiment)
uv run python main.py --preset us_tech --skip-sentiment
```

---

## Security & Credentials Notes

- `.env`, `data/runs/*`, `data/cache/*`, `reports/runs/*`, `hub/`, and `.agent_harnesses.json` are excluded by `.gitignore`.
- Copy [.env.example](.env.example) → `.env` locally to configure optional `APIFY_TOKEN`, `APIFY_ACTOR_ID`, `APIFY_PROXY_GROUP=NONE`, `EXA_API_KEY`, or `SEC_USER_AGENT`.
- The FastAPI server binds to `127.0.0.1` only, validates slugs against path traversal, sanitizes catalyst URLs (`http://`/`https://` only), exposes only `configured`/`unset` status (never token values), and redacts secret patterns from all streamed logs.
- Optional Apify setup guide: [SETUP_AND_CONNECT.md](SETUP_AND_CONNECT.md).

> **Disclaimer:** Research and educational analytics only. Not financial advice.
