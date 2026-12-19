<p align="left">
  <img src="assets/logo.svg" alt="X-Estal Logo" width="56" height="56" align="absmiddle">
  &nbsp;&nbsp;<strong>Xestal Global Alpha</strong>
</p>

# Xestal Global Alpha

A production-grade, **100% free-first** (zero mandatory paid APIs) global equity, ETF, and crypto multilingual sentiment + leak-free `n+1` forecasting platform with **two UI entrypoints** (lean **Streamlit Community Cloud / Docker** app `app.py` + local **FastAPI institutional terminal** `main.py --serve`), purged walk-forward validation, and an optional custom Apify Actor (`apify_actor/`).

**Portfolio:** https://xestal-nitish-portfolio.streamlit.app  
**GitHub:** https://github.com/XestalNitish · **LinkedIn:** https://www.linkedin.com/in/nitish-kumar-ai · **Instagram:** https://www.instagram.com/x_estal_nitish

---

## One-Word Verdict & Honest Move Range

Every asset outputs:
- **One-Word Verdict** (strictly OOS-gated): **`BUY`** (`Long`), **`SELL`** (`Short`), or **`WAIT`** (`Flat / No Trade` when OOS edge is unmet).
- **Expected Point Move** (`pred_close - last_close`, native currency + `%`).
- **Max Upside (`+1σ` OOS band) & Max Downside (`−1σ` OOS band)** — *kitna badh / gir sakta hai*, derived mathematically from `±1×OOS RMSE` around `pred_close` relative to `last_close`. Always labeled as an uncertainty band, **NOT** guaranteed profit or loss.

---

## Quick Launch

### 1. Streamlit App (Recommended for Docker & Streamlit Cloud)
```powershell
uv sync --extra dev
uv run streamlit run app.py --server.address=0.0.0.0 --server.port=8501
```

### 2. FastAPI Institutional Terminal (Localhost Only)
```powershell
uv run python main.py --serve --port 8000
# Open http://127.0.0.1:8000
```

### 3. CLI Pipeline
```powershell
uv run python main.py --tickers "AAPL,RELIANCE.NS,0700.HK,005930.KS,BTC-USD" --interval 1d --horizon 1
uv run python main.py --preset india_nifty --interval 1d --horizon 3
uv run python main.py --preset global_mix --interval 1d --horizon 1 --use-apify
uv run python main.py --preset us_tech --skip-sentiment
```

---

## Docker Hub & Streamlit Community Cloud

Full Windows PowerShell runbook: [DEPLOY_DOCKER_STREAMLIT.md](DEPLOY_DOCKER_STREAMLIT.md).

```powershell
# Lean CPU-first build (~600-800 MB, no PyTorch/CUDA bloat)
docker build -t xestalnitish/xestal-global-alpha:latest .
docker compose config

# Local smoke test (secrets passed via .env, never baked in!)
docker run --rm -p 8501:8501 --env-file .env `
  -v "${PWD}\data:/app/data" `
  -v "${PWD}\reports:/app/reports" `
  xestalnitish/xestal-global-alpha:latest

# Optional full NLP CPU image (adds torch CPU + transformers)
docker build --build-arg INSTALL_TORCH=true -t xestalnitish/xestal-global-alpha:ml .
```

**Streamlit Community Cloud Secrets UI (do NOT commit `.streamlit/secrets.toml`):**
```toml
# Paste inside App Settings -> Secrets on share.streamlit.io ONLY if enabling optional APIs:
# APIFY_TOKEN = "your-apify-token"
# APIFY_ACTOR_ID = "x_estal/xestal-global-alpha-collector"
# APIFY_PROXY_GROUP = "NONE"
# EXA_API_KEY = ""
# SEC_USER_AGENT = "XestalGlobalAlpha/0.1 (your-email@example.com)"
```

---

## Architecture, Free/Optional Sources & Anti-Leakage

- **Default (`Free News-Only`, \$0 / ₹0, 0 keys):** `yfinance` prices & benchmarks (`^GSPC`, `^NSEI`, `^HSI`, `^KS11`, `^N225`, `^FTSE`, `^GDAXI`), `yfinance` `Ticker.news`, `Yahoo Finance RSS`, localized `Google News RSS`, `SEC EDGAR`, `HKEXnews RSS`, `Cointelegraph RSS`.
- **Optional (`Social+News`, custom Apify Actor):** `x_estal/xestal-global-alpha-collector` ([standalone repo](https://github.com/XestalNitish/xestal-global-alpha-collector)) adds `Stocktwits` (US/Crypto), `Telegram t.me/s/` (native `views`), `Naver Mobile Stock News` (`KST → UTC`), and `AAStocks EN/TC` (`HKT → UTC` + native `Recommend`/`Positive`/`Negative` crowd counts) with persistent KV dedup state and **\$0 proxy default (`NONE`)**.
- **Anti-Leakage:** `datetime64[ns, UTC]` normalization, conservative `+24h` shift for date-only/midnight timestamps, causal `merge_asof(direction="forward")` news alignment vs `direction="backward"` cross-timezone benchmarks, isolated `after_hours_snapshot.csv`, and purged walk-forward CV with embargo + inner-CV tuning.
- **Honest Metrics:** `1 - MAPE%` is explicitly marked as *scale sanity only*; real skill uses `ΔRMSE% vs naive_persistence`, `ROC-AUC`, `Balanced Accuracy`, `Spearman IC`, `Brier`, `LogLoss`, calibration buckets, and benchmark-relative excess returns.
- See [RESEARCH_NOTES.md](RESEARCH_NOTES.md) for the complete Source Coverage Matrix, Field Availability Table (`N/A` where absent), and verified Hugging Face `id2label` mappings.

---

## Verified End-to-End Test Runs (Honest Metrics)

| Test | Ticker | Run Slug | Exchange / CCY / Benchmark | Verdict | Last Close | n+1 Forecast (`±1σ` Band) | `ΔRMSE% vs Naive` | `ROC-AUC` | `IC` | `1-MAPE%*` |
| --- | --- | --- | --- | :---: | ---: | --- | ---: | ---: | ---: | ---: |
| **Test 1 (India)** | `RELIANCE.NS` | `20261219_182611Z_1d_h1_RELIANCE_6b63` | NSE India / `INR` / `^NSEI` | `WAIT` | `1,246.00` | `1,245.67` `[1,225.51–1,265.82]` | `+0.211%` | `0.533` | `+0.079` | `98.93%` |
| **Test 2 (US/Global)** | `AAPL` | `20261219_183154Z_1d_h1_AAPL_63a3` | NASDAQ/NYSE / `USD` / `^GSPC` | `WAIT` | `337.76` | `338.07` `[333.31–342.82]` | `+0.008%` | `0.532` | `-0.044` | `98.85%` |

*\*`1-MAPE%` is scale sanity only.*

---

## More Live AI Projects by X-Estal Nitish

| Project | Description | Live App |
| --- | --- | --- |
| **Ultimate Coding Agent** | Autonomous multi-step coding assistant for planning, generating, and debugging code. | [Open App](https://ultimate-coding-agent-by-x-estal-nitish.streamlit.app) |
| **X-Estal Enterprise Hybrid RAG Engine** | Hybrid dense + lexical retrieval engine for grounded enterprise Q&A over documents. | [Open App](https://xestal-enterprise-rag-engine-by-x-estal-nitish.streamlit.app) |
| **Invoice & Document Processing Agent** | Structured extraction and validation pipeline for invoices and business documents. | [Open App](https://invoice-processing-agent-by-x-estal-nitish.streamlit.app) |
| **X-Estal Research Agent** | Automated research synthesis agent producing structured, cited briefs. | [Open App](https://xestal-research-agent-by-x-estal-nitish.streamlit.app) |
| **Code Dev Agent** | Focused developer workflow agent for rapid prototyping and code reviews. | [Open App](https://code-dev-agent-by-x-estal-nitish.streamlit.app) |
| **Brain Tumor Classifier** | Medical imaging classification app for MRI brain tumor screening research. | [Open App](https://brain-tumor-classifier-by-x-estal-nitish.streamlit.app) |
| **Bitcoin Close Price Predictor** | BTC next-bar close forecasting research app with honest baseline comparisons. | [Open App](https://x-estal-nitish-bit-coin-price-predictor.streamlit.app) |

---

## Security Notes

- `.env`, `.streamlit/secrets.toml`, `data/runs/*`, `data/cache/*`, `reports/runs/*`, `hub/`, and `.agent_harnesses.json` are excluded in `.gitignore` and `.dockerignore`.
- Never hardcode or paste API tokens into source files, Dockerfiles, or commits.
- Setup guide for optional Apify/Exa plug-ins: [SETUP_AND_CONNECT.md](SETUP_AND_CONNECT.md).

> **Disclaimer:** Research and educational analytics only — not financial advice.
