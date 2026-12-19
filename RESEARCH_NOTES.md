# Phase 0 & Phase 2: Structured Research Notes

**Audit Date:** 2026-12-19  
**Environment:** Windows (PowerShell), `uv 0.12.1`, Python `3.12` (`.venv`), `FastAPI` + `Uvicorn`  
**Hardware:** Intel Core i5-10400 (6C / 12T @ 2.90 GHz), 15.87 GB RAM, NVIDIA GeForce GT 710 (2 GB VRAM, Kepler — incompatible with modern PyTorch CUDA; **CPU-only PyTorch** pinned via `pytorch-cpu` index in `pyproject.toml`).

> All status codes, latencies, payload schemas, and engagement fields were measured directly from live probes and live Apify Actor runs. Unavailable metrics remain strictly `N/A` / `null`.

---

## 1. Source Coverage & Tier Matrix

| Source | Tier | Category | Endpoint / Interface | Status | Freshness | Rate Limits & Operational Notes |
| --- | --- | --- | --- | :---: | --- | --- |
| Yahoo Finance Chart v8 / `yfinance` | `Free News-Only` (Core) | Prices & Benchmarks | `query1.finance.yahoo.com/v8/finance/chart/{sym}` | `200 OK` | Up to `2y` (`1d`) / `60d` (`1h`) | Unofficial IP caps (~360–2,000 req/hr); retries + backoff + local cache. Preserves UK pence (`GBp`) explicitly. |
| Yahoo Finance Search v1 | `Free News-Only` (Core) | Symbol Resolver | `query2.finance.yahoo.com/v1/finance/search` | `200 OK` | Live lookup | Resolves plain company names & ambiguous symbols with alternative listing notes. |
| `yfinance` `Ticker.news` | `Free News-Only` (Core) | News | Dual flat + nested `content` schema | `200 OK` | Days | Shared Yahoo Finance quota; strongest on US & crypto. |
| Yahoo Finance RSS | `Free News-Only` (Core) | News | `feeds.finance.yahoo.com/rss/2.0/headline?s={sym}` | `200 OK` | Recent (~17 items/ticker) | RFC-2822 UTC `pubDate`. |
| Google News RSS | `Free News-Only` (Core) | Localized News | `news.google.com/rss/search?q=...&hl=...&gl=...&ceid=...` | `200 OK` | Recent (12–25/query) | Burst-sensitive (`429` seen without pacing); mitigated with `0.9s` inter-query delay and `en-US` query for `.HK`. Boilerplate suffix stripped. |
| SEC EDGAR Submissions | `Free News-Only` (Core) | US Filings | `data.sec.gov/submissions/CIK{cik}.json` | `200 OK` | Real-time `8-K`/`10-Q`/`10-K`/`6-K`/`20-F` | Custom `User-Agent` required (0 keys). Uses exact UTC `acceptanceDateTime`, else `+24h` shift on date-only `filingDate`. |
| HKEXnews Regulatory RSS | `Free News-Only` (Core) | HK Filings | `hkex.com.hk/Services/RSS-Feeds/regulatory-announcements` | `200 OK` | Recent (~33–60 filings) | Single shared request per run; matched by 5-digit/4-digit HK code or issuer name. |
| Cointelegraph RSS | `Free News-Only` (Core) | Crypto News | `cointelegraph.com/rss` | `200 OK` | Recent (12–40 items) | Single shared request per run; filtered to requested crypto tickers. |
| Stocktwits Public Stream | `Social+News` (Apify Actor) | Retail Social | `api.stocktwits.com/api/2/streams/symbol/{sym}.json` | `200 OK` (US/Crypto) / `404` (`.NS`/`.HK`) | Live (~25–30 latest posts) | Undocumented limits; paced inside Actor. Verified live on Apify Cloud (`AAPL`, `BTC-USD`). |
| Telegram Public Preview | `Social+News` (Apify Actor) | Crypto / Macro Social | `t.me/s/{channel}` | `200 OK` | Live (15–18 posts/channel) | No bot token needed. Exact UTC ISO timestamps + native `views`. Verified live (`cointelegraph`, `WatcherGuru`). |
| Naver Mobile Stock News | `Social+News` (Apify Actor) | Korea News | `m.stock.naver.com/api/news/stock/{6-digit}` | `200 OK` | Live (~20 articles) | Mobile `User-Agent` + `Referer`. KST `YYYYMMDDHHMM` → UTC. Legacy discuss API returns `404`; `board.naver` is JS-gated SPA. |
| AAStocks EN & TC News | `Social+News` (Apify Actor) | HK News | `aastocks.com/{en,tc}/stocks/analysis/stock-aafn/{5-digit}/0/all/1` | `200 OK` | Live (20 EN + 20 TC) | Parses inline `ConvertToLocalTime({dt:'...'})` `<script>` HKT timestamps → UTC + native `Recommend`/`Positive`/`Negative` crowd counts. `getmorenews.ashx` returns literal `"1"`. |
| Reddit Public JSON | Excluded | Retail Social | `reddit.com/r/stocks/new.json` | `403 Blocked` | `N/A` | Requires OAuth credentials; excluded from free pipeline. |
| CoinDesk RSS | Excluded | Crypto News | `coindesk.com/arc/outboundfeeds/rss/` | `429 Too Many Requests` | `N/A` | Immediate `429`; replaced by Cointelegraph RSS. |
| GDELT Doc 2.0 | Excluded | Global Events | `api.gdeltproject.org/api/v2/doc/doc` | SSL Timeout (>10.9s) | `N/A` | Unreachable from local network. |
| Daum Finance News | Excluded / Cloud Probe | Korea News | `finance.daum.net/api/news/list` | DNS fail local / `404` cloud | `N/A` | Non-fatal cloud probe reached DNS cleanly but legacy endpoint returned `404`. |

---

## 2. Field Availability Table

| Source Group | Timestamps (UTC) | Text | Likes | Reposts | Views | Comments | Author Followers | Crowd Tag |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `yfinance` / Yahoo RSS / Google News RSS | Yes (exact) | Title (+ summary) | `N/A` | `N/A` | `N/A` | `N/A` | `N/A` | `N/A` |
| SEC EDGAR Filings | Yes (exact or `+24h`) | Form + description | `N/A` | `N/A` | `N/A` | `N/A` | `N/A` | `N/A` |
| HKEXnews / Cointelegraph RSS | Yes (exact) | Title + summary | `N/A` | `N/A` | `N/A` | `N/A` | `N/A` | `N/A` |
| Stocktwits (Apify Actor) | Yes (ISO UTC) | Full post body | Nullable (`>0`) | `N/A` | `N/A` | `N/A` | Yes (native) | Nullable (`Bullish`/`Bearish`) |
| Telegram `t.me/s/` (Apify Actor) | Yes (ISO UTC) | Full message text | `N/A` | `N/A` | Yes (native) | `N/A` | `N/A` | `N/A` |
| Naver Mobile News (Apify Actor) | Yes (`KST → UTC`) | Title + snippet | `N/A` | `N/A` | `N/A` | `N/A` | `N/A` | `N/A` |
| AAStocks EN/TC (Apify Actor) | Yes (`HKT → UTC`) | Title + excerpt | Yes (`Recommend`) | `N/A` | `N/A` | `N/A` | `N/A` | Derived (`Pos`/`Neg` votes) |
| Exa.ai (Optional Plug-in) | Yes (`+24h` if date/`00:00`) | Title + snippet | `N/A` | `N/A` | `N/A` | `N/A` | `N/A` | `N/A` |

---

## 3. Anti-Leakage & Validation Controls

- **UTC Normalization (`datetime64[ns, UTC]`):** Uniform nanosecond UTC timestamps prevent `pandas 3.x` mixed-resolution `merge_asof` errors. Naver `KST` (`UTC+9`) and AAStocks `HKT` (`UTC+8`) are converted explicitly prior to alignment.
- **Conservative `+24h` Shift:** Pure date-only (`YYYY-MM-DD`) values and midnight placeholders (`00:00:00Z` from Exa.ai) shift forward `+24h`.
- **Causal Alignment:** News/social items map to the *first* bar whose conservative exchange session close (`decision_time_utc`) satisfies `bar_close >= published_utc` (`merge_asof(direction="forward")`). Cross-timezone benchmark indices align with `merge_asof(direction="backward")` so earlier-closing Asian exchanges never see unclosed US sessions.
- **Post-Close Isolation:** Items published strictly after the latest completed bar close go into `after_hours_snapshot.csv` (displayed as context only; never fed into training).
- **Purged Walk-Forward CV + Embargo:** Expanding chronological splits enforce `gap >= horizon + max(2, horizon)` between `train_end` and `test_start`. Regularization hyperparameters are tuned strictly via inner purged chronological CV inside each outer training fold.
- **Missing Benchmark Integrity:** When a benchmark fetch fails, `bench_available = 0` and `target_excess_ret = NaN` so raw returns never masquerade as excess returns.

---

## 4. Model, Multilingual NLP & Regime Findings

### Verified Hugging Face `id2label` Mappings (Sequential CPU Loading)

| Language Bucket | Model | Verified `id2label` |
| --- | --- | --- |
| English (`en`) | `ProsusAI/finbert` | `{0: "positive", 1: "negative", 2: "neutral"}` |
| Korean (`ko`) | `snunlp/KR-FinBert-SC` | `{0: "negative", 1: "neutral", 2: "positive"}` |
| Multilingual (`multi`) | `cardiffnlp/twitter-xlm-roberta-base-sentiment` | `{0: "negative", 1: "neutral", 2: "positive"}` |

### Empirical Regime Findings

- **`1 - MAPE%` vs Real Skill:** `1 - MAPE%` reads `96–99%` on daily prices purely because price(t+1) tracks price(t). It is strictly labeled as a *scale sanity check*. True skill is measured by `ΔRMSE% vs naive_persistence`, `ROC-AUC`, `Balanced Accuracy`, `Spearman IC`, `Brier`, `LogLoss`, and calibration gap.
- **Efficient Daily Baseline Reality:** Across real purged walk-forward runs (`AAPL`, `RELIANCE.NS`, `0700.HK`, `005930.KS`, `BTC-USD`), raw 1-day `ΔRMSE% vs naive_persistence` ranged `+0.008%` to `+0.731%` and `ROC-AUC` ranged `0.489–0.533`, with Brier/LogLoss slightly above `majority_class` — honestly gated to **`Flat / No Trade`**.
- **Market-Neutral Excess Returns:** Early runs show modest pockets (`AAPL` `Ridge_excess` `-0.196%` ΔRMSE; `005930.KS` `Logistic_excess` `0.569` AUC) alongside noise — tracked transparently alongside raw return metrics.
- **Free News Sparsity:** Free RSS and social endpoints return recent items only (not 2y archives), giving `0.7%–8.3%` bar sentiment coverage over 2y daily bars (`has_sent` + `Ridge_price_only` ablation included).

---

## 5. Custom Apify Actor & Plug-In Notes

- **Actor:** `x_estal/xestal-global-alpha-collector` (standalone repo: https://github.com/XestalNitish/xestal-global-alpha-collector)
- **Proxy Safety:** Default `useProxy: false` / `APIFY_PROXY_GROUP=NONE` (**\$0 proxy cost**). Optional `DATACENTER` only; no paid residential proxies.
- **Persistent State & Cumulative Local Archive:** Named Apify KV Store (`xestal-global-alpha-state`) tracks bounded `seen_ids` (last 5,000) and `LAST_RUN_SUMMARY`. Local `data/cache/apify/cumulative_items.json` preserves previously fetched items across delta runs, and `mode="cached"` reads strictly offline (**0 network calls / 0 credits**).
- **Security:** Tokens remain strictly in gitignored `.env`; the FastAPI server exposes only `configured`/`unset` status and redacts secrets from all streamed logs.
